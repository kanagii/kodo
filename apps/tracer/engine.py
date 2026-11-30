# apps/tracer/engine.py
"""
Kodo's trace engine.

Executes a submitted Python snippet and records, for every executed line,
which line ran, what the local variables looked like right after that line
finished, and anything print() wrote during that line. Capturing happens
"post-execution" (buffer the pending line, flush it on the next line event
or on return/exception) so the very last line in a function — including a
bare `return` — gets its own correctly-timed step instead of being missed.

SECURITY NOTE — read before exposing this anywhere beyond your own machine:
This runs user-submitted code with exec(). The restricted builtins list
below blocks the obvious dangerous calls (no open, no os/sys access; imports
are limited to the small modules in ALLOWED_MODULES), and a step cap + time
cap stop runaway infinite loops from hanging
the server. This is a reasonable safeguard for trusted, small-scale use
(you, plus a couple of classmates testing locally) — it is NOT a real
sandbox. Do not deploy this as a public-facing endpoint without running
traced code in an isolated subprocess or container instead.
"""

import ast
import collections
import json
import math
import queue as _queue
import sys
import time
import types


MAX_STEPS = 500
MAX_SECONDS = 3
MAX_OUTPUT_CHARS = 10000
TRACE_FILENAME = "<kodo_trace>"
DRIVER_FILENAME = "<kodo_driver>"  # starter-template driver: runs, but is never traced
MAX_NODES = 50  # cap on nodes recorded per step so snapshots stay small

# Attribute names students commonly use for a node's link and payload.
NEXT_ATTRS = ("next", "nxt", "link")
VALUE_ATTRS = ("value", "val", "data", "key", "item", "element")
# Attributes a wrapper class uses to hold its nodes: LinkedList.head,
# LinkedStack.top, LinkedQueue.front/rear ...
ENTRY_ATTRS = ("head", "top", "front", "rear", "tail", "first", "last")
CHAIN_START_ATTRS = ("head", "top", "front", "first")  # pointers a chain is drawn from

_NOT_NODES = (
    type, types.FunctionType, types.BuiltinFunctionType, types.ModuleType,
    str, bytes, int, float, bool, list, tuple, dict, set,
    collections.deque, _queue.Queue,
)

# Variable names that usually hold a stack or a queue; used to pick the right
# list when a frame holds several.
SEQ_NAMES = {
    "stack": ("stack", "stk", "st", "s"),
    "queue": ("queue", "que", "q", "dq", "deque"),
}


class TraceLimitExceeded(Exception):
    pass


# ---- allowed imports --------------------------------------------------------
# A traced snippet may import only these. Each is a small module object that
# exposes just the names students need, not the real module (the real
# `collections` carries a reference to `sys`).

class _NonBlocking:
    """queue.Queue.get() on an empty queue waits forever for another thread,
    which would hang the server. Here it raises queue.Empty instead (and put()
    on a full queue raises queue.Full)."""

    def get(self, block=True, timeout=None):
        return super().get(block=False)

    def put(self, item, block=True, timeout=None):
        return super().put(item, block=False)


class _SafeQueue(_NonBlocking, _queue.Queue):
    pass


class _SafeLifoQueue(_NonBlocking, _queue.LifoQueue):
    pass


class _SafePriorityQueue(_NonBlocking, _queue.PriorityQueue):
    pass


for _cls, _name in ((_SafeQueue, "Queue"), (_SafeLifoQueue, "LifoQueue"),
                    (_SafePriorityQueue, "PriorityQueue")):
    _cls.__name__ = _cls.__qualname__ = _name


def _module(name, **attrs):
    mod = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    return mod


ALLOWED_MODULES = {
    "collections": _module(
        "collections",
        deque=collections.deque,
        defaultdict=collections.defaultdict,
        OrderedDict=collections.OrderedDict,
    ),
    "queue": _module(
        "queue",
        Queue=_SafeQueue, LifoQueue=_SafeLifoQueue, PriorityQueue=_SafePriorityQueue,
        Empty=_queue.Empty, Full=_queue.Full,
    ),
    "math": math,
}


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    module = ALLOWED_MODULES.get(name) if level == 0 else None
    if module is None:
        allowed = ", ".join(sorted(ALLOWED_MODULES))
        raise ImportError(f"Kodo can only import {allowed} (not {name}).")
    for attr in fromlist or ():
        if not hasattr(module, attr):
            raise ImportError(f"cannot import name {attr!r} from {name!r} in Kodo")
    return module


def _seq_items(value):
    """Items of a list-like container, front/bottom first, or None.
    Covers list, tuple, collections.deque and queue.Queue/LifoQueue/PriorityQueue."""
    if isinstance(value, (list, tuple, collections.deque)):
        return list(value)
    if isinstance(value, _queue.PriorityQueue):
        try:
            return sorted(value.queue)  # the heap's order isn't the order items leave in
        except TypeError:
            return list(value.queue)
    if isinstance(value, _queue.Queue):
        return list(value.queue)
    return None


class Node:
    """Starter class made available to every traced snippet, matching
    Kodo's linked-list/tree exercises — no import needed in user code."""

    def __init__(self, value=None, next=None):
        self.value = value
        self.next = next

    def __repr__(self):
        return f"Node({self.value!r})"


def _is_user_instance(obj):
    return (
        obj is not None
        and not isinstance(obj, _NOT_NODES)
        and isinstance(getattr(obj, "__dict__", None), dict)
    )


def _init_next_name(cls):
    """If the class's __init__ mentions a next-like attribute, return its name.
    Lets a half-built node (inside __init__, before self.next is set) already
    count as a node."""
    code = getattr(getattr(cls, "__init__", None), "__code__", None)
    if code is None:
        return None
    for name in NEXT_ATTRS:
        if name in code.co_names:
            return name
    return None


def _next_attr(obj):
    """Name of the attribute that links to the next node, or None if obj
    isn't node-like (works for the provided Node and student-written ones)."""
    if obj is None or isinstance(obj, _NOT_NODES):
        return None
    for name in NEXT_ATTRS:
        if hasattr(obj, name):
            return name
    if _is_user_instance(obj):
        return _init_next_name(type(obj))
    return None


def _walk(start, limit=MAX_NODES):
    """Yield nodes from start along the next links; stops at None, at a
    cycle, or at the limit."""
    seen = set()
    node = start
    while node is not None and id(node) not in seen and len(seen) < limit:
        attr = _next_attr(node)
        if attr is None:
            break
        seen.add(id(node))
        yield node
        node = getattr(node, attr, None)


def _node_value(node):
    for name in VALUE_ATTRS:
        if hasattr(node, name):
            raw = getattr(node, name)
            break
    else:
        raw = None
        for key, val in getattr(node, "__dict__", {}).items():
            if key not in NEXT_ATTRS:
                raw = val
                break
    if _next_attr(raw) is not None:
        return repr(raw)
    return _json_safe(raw)


def _list_entries(obj):
    """For wrapper classes (LinkedList.head, LinkedStack.top, LinkedQueue.front/rear):
    [(attr, node_or_None), ...] for the entry attributes it has, else []."""
    if obj is None or isinstance(obj, _NOT_NODES) or _next_attr(obj) is not None:
        return []
    attrs = getattr(obj, "__dict__", None)
    if not isinstance(attrs, dict):
        return []
    found = []
    for name in ENTRY_ATTRS:
        if name in attrs:
            value = attrs[name]
            if value is None or _next_attr(value) is not None:
                found.append((name, value))
    return found


def _short(value):
    text = repr(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _object_text(obj, depth=0):
    """Readable one-liner for a student's object: ListNode(val=3, next=-> ListNode).
    Objects inside it are spelled out one level deep, so
    BrowserHistory(back_stack=PageStack(top=-> PageNode)) instead of
    <__main__.PageStack object at 0x...>; deeper ones show as PageStack(...)."""
    parts = []
    for key, val in getattr(obj, "__dict__", {}).items():
        if key.startswith("__"):
            continue
        if val is None or isinstance(val, (int, float, str, bool)):
            shown = repr(val)
        elif _next_attr(val) is not None:
            shown = "\u2192 " + type(val).__name__
        elif isinstance(val, (collections.deque, _queue.Queue)):
            text = f"{type(val).__name__}({_seq_items(val)!r})"
            shown = text if len(text) <= 40 else text[:37] + "..."
        elif _is_user_instance(val):
            shown = _object_text(val, depth + 1) if depth < 1 else type(val).__name__ + "(\u2026)"
        else:
            shown = _short(val)
        parts.append(f"{key}={shown}")
    return f"{type(obj).__name__}({', '.join(parts)})"


def _json_safe(value, depth=0):
    """JSON-friendly copy of a value. Nodes become {"__ptr__": value, "cls": name}
    and other student objects become {"__obj__": "text"} so the page can show
    them readably instead of a raw repr."""
    try:
        # round-trip so lists/dicts are copied: the snapshot must keep the
        # values as they were at this step, not follow later mutations
        return json.loads(json.dumps(value))
    except (TypeError, ValueError):
        pass
    if depth > 4:
        return repr(value)
    if isinstance(value, (collections.deque, _queue.Queue)):
        return [_json_safe(v, depth + 1) for v in _seq_items(value)]
    if _next_attr(value) is not None:
        return {"__ptr__": _node_value(value), "cls": type(value).__name__}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v, depth + 1) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_safe(v, depth + 1) for k, v in value.items()}
    if _is_user_instance(value):
        return {"__obj__": _object_text(value)}
    return repr(value)


def _hidden(value):
    """Classes, functions and modules are clutter in the variables panel."""
    return isinstance(value, (type, types.FunctionType, types.ModuleType))


def _variable_value(value):
    """Like _json_safe, but a deque or queue.Queue keeps its type name for the
    variables panel: {"__seq__": "deque", "items": [...]}."""
    if isinstance(value, (collections.deque, _queue.Queue)):
        return {"__seq__": type(value).__name__, "items": _json_safe(value)}
    return _json_safe(value)


def _snapshot_variables(locals_dict):
    return {
        key: _variable_value(value)
        for key, value in locals_dict.items()
        if not key.startswith("__") and not _hidden(value)
    }


MAX_OBJECT_DEPTH = 3  # how deep _reachable_objects looks: bh.back_stack.top is depth 1


def _reachable_objects(locals_dict, max_depth=MAX_OBJECT_DEPTH):
    """(path, obj) for every student object (not a node) reachable from the
    variables through attributes: bh, bh.back_stack, bh.forward_stack ...
    Variables are visited in order and each object's attributes right after
    it, so the same object reached by two names (self and bh.back_stack)
    yields both paths."""
    found = []

    def visit(path, obj, depth, on_path):
        found.append((path, obj))
        if depth >= max_depth:
            return
        for attr, val in obj.__dict__.items():
            if attr.startswith("__") or id(val) in on_path:
                continue
            if _is_user_instance(val) and _next_attr(val) is None:
                visit(f"{path}.{attr}", val, depth + 1, on_path | {id(val)})

    for key, value in locals_dict.items():
        if key.startswith("__"):
            continue
        if _is_user_instance(value) and _next_attr(value) is None:
            visit(key, value, 0, {id(value)})
    return found


def _linked_list_snapshot(locals_dict, allow_empty=False):
    """Returns (label, snapshot) when any local is a node (or a wrapper that
    holds one), else None. The snapshot lists every chain of nodes, which
    variable points at which node, and which variables are None. With
    allow_empty, a wrapper whose entry pointers are all None (an empty
    stack/queue/list) is still reported, with no chains."""
    named = []       # (variable label, node)
    null_ptrs = []
    wrapper_label = None
    # wrappers (objects with head/top/front ...), by id: their paths, in order
    wrappers = {}
    nested = {}
    for path, obj in _reachable_objects(locals_dict):
        nested.setdefault(path.split(".")[0], []).append((path, obj))
    for key, value in locals_dict.items():
        if key.startswith("__"):
            continue
        if _next_attr(value) is not None:
            named.append((key, value))
            continue
        if value is None:
            null_ptrs.append(key)
            continue
        for path, obj in nested.get(key, ()):
            entries = _list_entries(obj)
            if not entries:
                continue
            wrappers.setdefault(id(obj), []).append(path)
            for attr, node in entries:
                if node is None:
                    null_ptrs.append(f"{path}.{attr}")
                else:
                    named.append((f"{path}.{attr}", node))
            if wrapper_label is None:
                wrapper_label = f"{path}.{entries[0][0]}"
    if not named:
        if len(wrappers) > 1:
            return _split_by_wrapper(wrappers, named, null_ptrs, [])
        if allow_empty and wrapper_label is not None:
            return wrapper_label, {"kind": "linked_list", "chains": [], "null_ptrs": null_ptrs}
        return None

    ptrs = {}
    for name, node in named:
        ptrs.setdefault(id(node), []).append(name)

    nodes = {}  # every node reachable from a variable, in discovery order
    for _, node in named:
        for n in _walk(node):
            if len(nodes) >= MAX_NODES:
                break
            nodes.setdefault(id(n), n)

    pointed_to = set()
    for n in nodes.values():
        nxt = getattr(n, _next_attr(n), None)
        if nxt is not None and id(nxt) in nodes:
            pointed_to.add(id(nxt))

    chains = []
    visited = set()

    def build_chain(start):
        items, index = [], {}
        tail, cycle_to = "none", None
        node = start
        while node is not None:
            nid = id(node)
            if nid in index:
                tail, cycle_to = "cycle", index[nid]
                break
            if nid in visited:
                tail = "shared"
                break
            attr = _next_attr(node)
            if attr is None:
                break
            if len(items) >= MAX_NODES:
                tail = "truncated"
                break
            index[nid] = len(items)
            visited.add(nid)
            items.append({"v": _node_value(node), "ptrs": ptrs.get(nid, [])})
            node = getattr(node, attr, None)
        chains.append({"nodes": items, "tail": tail, "cycle_to": cycle_to})

    # 1) chains start where head/top/front point, so a node that was removed
    #    (and still points back into the list) is shown apart, not on top of it
    for name, node in named:
        if name.split(".")[-1] in CHAIN_START_ATTRS and id(node) not in visited:
            build_chain(node)
    # 2) then any node nothing points to
    for nid, n in nodes.items():
        if nid not in pointed_to and nid not in visited:
            build_chain(n)
    # 3) then whatever is left (pure cycles)
    for nid, n in nodes.items():
        if nid not in visited:
            build_chain(n)

    if len(wrappers) > 1:
        return _split_by_wrapper(wrappers, named, null_ptrs, chains)

    names = [name for name, _ in named]
    # name the drawing after the structure (s.top, q.front), even while the
    # only node around is a new one that isn't linked in yet
    label = next((n for n in names if n.split(".")[-1] in CHAIN_START_ATTRS), wrapper_label or names[0])
    return label, {"kind": "linked_list", "chains": chains, "null_ptrs": null_ptrs}


LOOSE_LABEL = "other nodes"


def _split_by_wrapper(wrappers, named, null_ptrs, chains):
    """Several stacks/queues/lists at once (bh.back_stack and bh.forward_stack):
    one drawing per wrapper object instead of everything merged under one
    label. Returns {label: snapshot, ...} in the order the wrappers were found.
    A chain goes to the first wrapper whose head/top/front/rear points into
    it; chains no wrapper points into (a node still being built, a node that
    was just removed) go to an extra "other nodes" drawing marked "loose"."""
    groups = []  # (label, prefixes, snapshot)
    for paths in wrappers.values():
        prefixes = tuple(p + "." for p in paths)
        ptrs = [n for n, _ in named if n.startswith(prefixes)] + \
               [n for n in null_ptrs if n.startswith(prefixes)]
        first = next((n for n in ptrs if n.split(".")[-1] in CHAIN_START_ATTRS), ptrs[0])
        label = paths[0] + "." + first.split(".")[-1]
        groups.append((label, prefixes, {
            "kind": "linked_list",
            "chains": [],
            "null_ptrs": [n for n in null_ptrs if n.startswith(prefixes)],
        }))
    loose = []
    for chain in chains:
        names = [p for node in chain["nodes"] for p in node["ptrs"]]
        owner = next((g for g in groups if any(n.startswith(g[1]) for n in names)), None)
        (owner[2]["chains"] if owner else loose).append(chain)
    result = {label: snap for label, _, snap in groups}
    if loose:
        result[LOOSE_LABEL] = {"kind": "linked_list", "chains": loose, "null_ptrs": [], "loose": True}
    return result


def _stack_locals(frame):
    """Locals of the running frame merged with those of every caller inside
    the traced snippet (outermost first, inner frames win on a name clash).
    This keeps a list visible while execution is inside a helper such as a
    node's __init__, instead of the diagram blinking in and out."""
    chain = []
    while frame is not None and frame.f_code.co_filename == TRACE_FILENAME:
        chain.append(frame)
        frame = frame.f_back
    merged = {}
    for f in reversed(chain):
        merged.update(dict(f.f_locals))
    return merged


def _array_snapshot(frame_locals, stack_locals=None, hint=""):
    """{label: [items], ...} for the list(s) the page should draw, or None.

    Without a stack/queue hint: the first list, tuple, deque or queue.Queue in
    the running frame (one drawing).

    With one, list-like values anywhere in the call stack are candidates,
    ranked: a deque/queue.Queue, then a name such as `queue` or `stack`, then
    a list kept in an object's attribute (self.items), then any other list.
      - Plain variables give one drawing, the best one (on a tie the running
        frame wins), so a helper list like `seen = []` isn't drawn as the queue.
      - Every object, including objects inside objects (bh.back_stack.items),
        gives its own drawing: its best list attribute, or all of them when
        several are named like the structure (a queue built from two stacks:
        self.in_stack and self.out_stack).
    Plain variables are dropped when an object holds the structure and they
    aren't clearly named as one."""
    if hint not in ("stack", "queue"):
        for key, value in frame_locals.items():
            if not key.startswith("__") and _seq_items(value) is not None:
                return {key: _json_safe(_seq_items(value))}
        return None

    names = SEQ_NAMES[hint]
    builtin_kinds = (
        (collections.deque, _queue.Queue) if hint == "queue"
        else (collections.deque, _queue.LifoQueue)
    )

    def score(name, value):
        if isinstance(value, builtin_kinds):
            return 4
        short = name.split(".")[-1].lower()
        if short in names or "stack" in short or "queue" in short:
            return 3
        return 2 if "." in name else 1

    scope = dict(stack_locals or frame_locals)
    ordered = list(frame_locals.items()) + [
        (k, v) for k, v in scope.items() if k not in frame_locals
    ]

    # 1) plain variables: the single best one
    plain = None  # (score, label, value)
    for key, value in ordered:
        if key.startswith("__") or _seq_items(value) is None:
            continue
        sc = score(key, value)
        if plain is None or sc > plain[0]:
            plain = (sc, key, value)

    # 2) lists kept inside objects, one or more per object
    held = []          # (label, value)
    seen_objects = {}  # id(obj) -> True, so self and bh.back_stack count once
    seen_lists = set()
    # outermost frame first, so a stack keeps the same name and place on
    # every step (h.back.items, not self.items while inside its own push())
    for path, obj in _reachable_objects(scope):
        if id(obj) in seen_objects:
            continue
        seen_objects[id(obj)] = True
        attrs = [
            (f"{path}.{attr}", item) for attr, item in obj.__dict__.items()
            if not attr.startswith("__") and _seq_items(item) is not None
            and id(item) not in seen_lists
        ]
        if not attrs:
            continue
        top = max(score(label, item) for label, item in attrs)
        picked = [a for a in attrs if score(*a) == top] if top >= 3 else [attrs[0]]
        for label, item in picked:
            seen_lists.add(id(item))
            held.append((label, item))

    result = {}
    if plain is not None and (not held or plain[0] >= 3) and id(plain[2]) not in seen_lists:
        result[plain[1]] = _json_safe(_seq_items(plain[2]))
    for label, item in held:
        result[label] = _json_safe(_seq_items(item))
    return result or None


def _guess_structure_snapshot(frame_locals, stack_locals, previous=None, hint=""):
    """Linked structure (looked for across the whole call stack) wins; otherwise
    an array/list in the running frame; otherwise keep showing the last
    structure so the panel doesn't go blank between frames."""
    linked = _linked_list_snapshot(
        stack_locals, allow_empty=hint in ("linked_list", "stack", "queue")
    )
    if isinstance(linked, dict):   # several wrappers, already one entry each
        return linked
    if linked is not None:
        label, snapshot = linked
        return {label: snapshot}
    array = _array_snapshot(frame_locals, stack_locals, hint)
    if array is not None:
        return array
    if previous is not None and (
        hint in ("linked_list", "stack", "queue")
        or isinstance(next(iter(previous.values())), dict)
    ):
        return previous
    return None


def _frame_label(frame):
    """'top level', 'class ListNode' or 'ListNode.__init__()' -- shown above the
    variables panel so it's clear which scope the variables belong to."""
    code = frame.f_code
    if code.co_name == "<module>":
        return "top level"
    if not code.co_flags & 0x01:  # CO_OPTIMIZED is set for functions, not class bodies
        return "class " + code.co_name
    return getattr(code, "co_qualname", code.co_name) + "()"


_GENERATOR_FLAGS = 0x20 | 0x80 | 0x100 | 0x200  # generator / coroutine / async-generator code


def _tracks_returns(code):
    """Plain functions and methods only. Skips the module body, class bodies,
    lambdas/comprehensions, generators (their 'return' events are yields) and
    __init__ (it always returns None)."""
    return (
        bool(code.co_flags & 0x01)
        and not code.co_flags & _GENERATOR_FLAGS
        and not code.co_name.startswith("<")
        and code.co_name != "__init__"
    )


def _cap(value, limit=600):
    """Keep one recorded argument/return value from bloating the stored trace."""
    try:
        text = json.dumps(value)
    except (TypeError, ValueError):
        return value
    if len(text) > limit:
        return {"__obj__": text[:120] + " \u2026"}
    return value


def run_traced_code(source_code, data_structure="", driver=None):
    """
    Runs source_code and returns (steps, error_message). data_structure is the
    editor's dropdown value ("stack", "queue", ...) and only helps pick what to draw.
    driver is optional code run right after source_code, in the same namespace,
    to create the student's object and call their methods (see starters.py).
    Its own lines are not recorded; the student's code it calls is.
    steps: list of {"line_number": int, "variables": {...}, "structure": {...} | None, "output": str}
    error_message: None on a clean run, else a short description.
    """
    steps = []
    start_time = time.time()
    pending = {}        # id(frame) -> line number whose post-state we're waiting to capture
    output_buffer = []  # text printed since the last flush, across all frames
    output_total_len = [0]  # mutable counter (list so the closure below can update it)
    last_linked = [None]    # most recent structure snapshot, reused when a frame has none
    call_args = {}          # id(frame) -> arguments the function was called with
    raised = set()          # frames currently unwinding because of an exception

    def captured_print(*args, **kwargs):
        sep = kwargs.get("sep", " ")
        end = kwargs.get("end", "\n")
        text = sep.join(str(a) for a in args) + end
        output_total_len[0] += len(text)
        if output_total_len[0] > MAX_OUTPUT_CHARS:
            raise TraceLimitExceeded("Too much output printed — stopped to avoid overload.")
        output_buffer.append(text)

    def flush(frame):
        line = pending.pop(id(frame), None)
        if line is not None:
            output_text = "".join(output_buffer)
            output_buffer.clear()
            structure = _guess_structure_snapshot(
                frame.f_locals, _stack_locals(frame), last_linked[0], data_structure
            )
            if structure:
                last_linked[0] = structure
            step = {
                "line_number": line,
                "variables": {**_snapshot_variables(frame.f_locals),
                              "__frame__": _frame_label(frame)},
                "structure": structure,
                "output": output_text,
            }
            steps.append(step)
            return step
        return None

    safe_builtins = {
        "range": range, "len": len, "int": int, "float": float,
        "str": str, "list": list, "dict": dict, "set": set,
        "tuple": tuple, "bool": bool, "min": min, "max": max,
        "sum": sum, "sorted": sorted, "enumerate": enumerate,
        "zip": zip, "abs": abs, "isinstance": isinstance,
        "reversed": reversed, "any": any, "all": all, "round": round,
        "iter": iter, "next": next, "map": map, "filter": filter,
        "repr": repr, "hasattr": hasattr,
        "print": captured_print,
        "True": True, "False": False, "None": None,
        # needed so students can write their own `class Node:` / `class LinkedList:`
        "__build_class__": __build_class__, "object": object, "super": super,
        # `import` / `from ... import` of the modules in ALLOWED_MODULES only
        "__import__": _safe_import,
        "Exception": Exception, "ValueError": ValueError, "IndexError": IndexError,
        "KeyError": KeyError, "TypeError": TypeError,
        "AttributeError": AttributeError, "RuntimeError": RuntimeError,
        "StopIteration": StopIteration, "ZeroDivisionError": ZeroDivisionError,
        "NotImplementedError": NotImplementedError,
    }

    # One shared namespace (not separate globals/locals) so functions and
    # classes defined in the snippet can see each other, e.g. a student's own
    # Node used inside their own append() function.
    exec_globals = {"__builtins__": safe_builtins, "__name__": "__main__", "Node": Node}

    def trace_calls(frame, event, arg):
        if frame.f_code.co_filename != TRACE_FILENAME:
            return None

        if event == "call":
            if _tracks_returns(frame.f_code):
                call_args[id(frame)] = {
                    key: _cap(_json_safe(value))
                    for key, value in frame.f_locals.items()
                    if not key.startswith("__")
                }
            return trace_calls

        if event == "line":
            raised.discard(id(frame))  # execution continued, so the exception was handled
            if len(steps) >= MAX_STEPS:
                raise TraceLimitExceeded(
                    f"Stopped after {MAX_STEPS} steps — likely an infinite loop."
                )
            if time.time() - start_time > MAX_SECONDS:
                raise TraceLimitExceeded(
                    f"Stopped after {MAX_SECONDS}s — likely an infinite loop."
                )
            flush(frame)
            pending[id(frame)] = frame.f_lineno

        elif event == "exception":
            flush(frame)
            raised.add(id(frame))

        elif event == "return":
            flushed = flush(frame)
            args_at_call = call_args.pop(id(frame), None)
            unwinding = id(frame) in raised
            raised.discard(id(frame))
            if args_at_call is not None and flushed is not None and not unwinding:
                flushed["variables"]["__return__"] = {
                    "fn": getattr(frame.f_code, "co_qualname", frame.f_code.co_name),
                    "args": args_at_call,
                    "value": _cap(_json_safe(arg)),
                }

        return trace_calls

    error_message = None
    try:
        compiled = compile(source_code, TRACE_FILENAME, "exec")
        driver_compiled = compile(driver, DRIVER_FILENAME, "exec") if driver else None
        sys.settrace(trace_calls)
        exec(compiled, exec_globals)
        if driver_compiled is not None:
            exec(driver_compiled, exec_globals)
    except TraceLimitExceeded as e:
        error_message = str(e)
    except SyntaxError as e:
        # "invalid syntax (<kodo_trace>, line 4)" -> "SyntaxError on line 4: invalid syntax"
        where = f" on line {e.lineno}" if e.lineno else ""
        error_message = f"{type(e).__name__}{where}: {e.msg}"
    except _queue.Empty:
        # raised by our non-blocking queue.Queue.get(); its message is empty
        error_message = "queue.Empty: get() was called on an empty queue."
    except Exception as e:
        error_message = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
    finally:
        sys.settrace(None)

    return steps, error_message

def uncalled_hint(source_code, steps):
    """Plain-English hint when the snippet defines functions but none of them
    ever ran, so the trace only shows the definitions. `steps` are the stored
    step dicts (each with "variables" holding "__frame__"). Returns None when
    something did run inside a function, or when it can't tell (old sessions
    recorded before __frame__ existed)."""
    frames = [(s.get("variables") or {}).get("__frame__") for s in steps]
    if not frames or any(f is None for f in frames):
        return None
    if any(f.endswith("()") for f in frames):
        return None
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return None
    functions = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if not functions:
        return None

    # The usual cause: the call meant to start the program is indented, so it
    # ended up as the last line inside the function it calls.
    for fn in functions:
        last = fn.body[-1]
        if (
            isinstance(last, ast.Expr)
            and isinstance(last.value, ast.Call)
            and isinstance(last.value.func, ast.Name)
            and last.value.func.id == fn.name
        ):
            return (
                f"Nothing ran inside {fn.name}(). The call {fn.name}() on line "
                f"{last.lineno} is indented, so it is part of {fn.name}() itself "
                f"and never runs. Remove the indentation so it starts at the "
                f"beginning of the line, then trace again."
            )

    names = ", ".join(f"{fn.name}()" for fn in functions[:3])
    return (
        f"Nothing ran inside your functions ({names}). The code only defines "
        f"them, so the trace stops after the definitions. Add a call such as "
        f"{functions[0].name}() at the end, with no indentation, then trace again."
    )