# apps/tracer/engine.py
"""
Kodo's trace engine.

Executes a submitted Python snippet and records, for every executed line,
which line ran, what the local variables looked like right after that line
finished, and anything print() wrote during that line. Capturing happens
"post-execution" (buffer the pending line, flush it on the next line event
or on return/exception) so the very last line in a function — including a
bare `return` — gets its own correctly-timed step instead of being missed.

SECURITY NOTE — read before changing what traced code can reach:
This runs user-submitted code with exec(), so it is guarded in layers:
  1. check_source() rejects code that reaches for Python internals
     (dunder attributes like __class__/__globals__/__subclasses__, frame
     and generator internals like gi_frame/f_back, str.format field lookups,
     dunder names like __builtins__). Those are the known ways out of the
     restricted builtins below.
  2. The restricted builtins (no open/getattr/type/eval) and ALLOWED_MODULES
     (curated copies, not the real modules).
  3. The step cap and time cap below, for ordinary infinite loops.
  4. In the web app, views call sandbox.run_isolated(), which runs this in a
     separate Python process with no environment variables (so no database
     password or Supabase key), memory/CPU limits and a hard kill timeout.
Layers 1-3 alone are not a real sandbox; keep layer 4 in production.
"""

import ast
import collections
import json
import math
import queue as _queue
import sys
import threading
import time
import types


MAX_STEPS = 500
MAX_SECONDS = 3
MAX_OUTPUT_CHARS = 10000
MAX_SOURCE_CHARS = 20000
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
# Binary tree nodes have both of these; a wrapper class (BST) holds the tree in `root`.
TREE_CHILD_ATTRS = ("left", "right")
TREE_ROOT_ATTRS = ("root",)
# attributes that never hold a node's value (skipped when guessing the payload)
LINK_ATTRS = NEXT_ATTRS + TREE_CHILD_ATTRS + ("prev", "parent")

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


class TraceLimitExceeded(BaseException):
    """BaseException so a student's `except Exception:` can't swallow it.
    (If anything does catch it, Python switches tracing off and the loop runs
    on unchecked; sandbox.run_isolated's kill timeout covers that case.)"""


# ---- stable node ids --------------------------------------------------------
# Every node gets one id ("n1", "n2" ...) for the whole run, so the page can
# tell a node that moved from a node that was replaced and animate it. The
# objects are kept alive until the run ends, so Python never hands a freed
# node's id() to a new one. Thread-local because the dev server is threaded.

_run_ids = threading.local()


def _reset_ids():
    _run_ids.map = {}
    _run_ids.keep = []


def _node_id(obj):
    if not hasattr(_run_ids, "map"):
        _reset_ids()
    key = id(obj)
    nid = _run_ids.map.get(key)
    if nid is None:
        nid = f"n{len(_run_ids.map) + 1}"
        _run_ids.map[key] = nid
        _run_ids.keep.append(obj)
    return nid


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
    # public names only: the real module's __loader__/__spec__ can load os
    "math": _module("math", **{k: v for k, v in vars(math).items() if not k.startswith("_")}),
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


# ---- source check -----------------------------------------------------------
# The restricted builtins only hide names. Python's object model still lets
# code walk from any object to the interpreter internals through attributes:
# ().__class__.__base__.__subclasses__() finds os._wrap_close, a function's
# __globals__ holds a module's namespace, a generator's gi_frame.f_back
# reaches the caller's frame, and "{0.__init__.__globals__}".format(obj)
# does the same lookups inside a format string. check_source() rejects all
# of these before anything runs.

# Dunder attributes a student may use: calling and defining ordinary methods.
SAFE_DUNDERS = frozenset({
    "__init__", "__name__", "__doc__", "__str__", "__repr__", "__len__",
    "__iter__", "__next__", "__contains__", "__getitem__", "__setitem__",
    "__delitem__", "__eq__", "__ne__", "__lt__", "__le__", "__gt__",
    "__ge__", "__hash__", "__bool__", "__add__", "__sub__", "__mul__",
})
# Frame, code, traceback, generator and coroutine internals.
BLOCKED_ATTR_PREFIXES = ("f_", "tb_", "co_", "gi_", "cr_", "ag_")
# str.format / format_map look attributes up by name from inside the string.
BLOCKED_ATTRS = frozenset({"format", "format_map"})
SAFE_DUNDER_NAMES = frozenset({"__name__"})  # if __name__ == "__main__":


class UnsafeCode(Exception):
    pass


def _is_dunder(name):
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def _check_attr(name, lineno):
    if (_is_dunder(name) and name not in SAFE_DUNDERS) \
            or name.startswith(BLOCKED_ATTR_PREFIXES) or name in BLOCKED_ATTRS:
        raise UnsafeCode(
            f"Line {lineno}: Kodo doesn't allow .{name} "
            "(it reaches into Python's internals)."
        )


def _check_name(name, lineno):
    if name and _is_dunder(name) and name not in SAFE_DUNDER_NAMES:
        raise UnsafeCode(f"Line {lineno}: Kodo doesn't allow the name {name}.")


def check_source(source_code):
    """Parse source_code and return its AST, or raise SyntaxError/UnsafeCode."""
    if len(source_code) > MAX_SOURCE_CHARS:
        raise UnsafeCode(f"Code is too long (over {MAX_SOURCE_CHARS:,} characters).")
    tree = ast.parse(source_code, TRACE_FILENAME, "exec")
    for node in ast.walk(tree):
        line = getattr(node, "lineno", "?")
        if isinstance(node, ast.Attribute):
            _check_attr(node.attr, line)
        elif isinstance(node, ast.Name):
            _check_name(node.id, line)
        elif isinstance(node, ast.alias):  # import x as y / from x import y as z
            _check_name(node.name.rpartition(".")[2], line)
            _check_name(node.asname, line)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                _check_name(name, line)
        elif isinstance(node, ast.MatchClass):
            # case C(attr=x) looks attr up on the subject, like x.attr
            for name in node.kwd_attrs:
                _check_attr(name, line)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)):
            _check_name(node.name, line)
        elif isinstance(node, ast.MatchMapping):
            _check_name(node.rest, line)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            pass  # defining __init__/__str__/... is fine; using them is checked above
        elif isinstance(node, ast.arg):
            _check_name(node.arg, line)
    return tree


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


def _is_tree_node(obj):
    """True for a binary tree node: it has left and right (or its class's
    __init__ sets them, so a half-built node already counts)."""
    if obj is None or isinstance(obj, _NOT_NODES) or _next_attr(obj) is not None:
        return False
    if all(hasattr(obj, name) for name in TREE_CHILD_ATTRS):
        return True
    if _is_user_instance(obj):
        code = getattr(getattr(type(obj), "__init__", None), "__code__", None)
        return code is not None and all(name in code.co_names for name in TREE_CHILD_ATTRS)
    return False


def _is_node(obj):
    return _next_attr(obj) is not None or _is_tree_node(obj)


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
            if key not in LINK_ATTRS:
                raw = val
                break
    if _is_node(raw):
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
        elif _is_node(val):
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
    if _is_node(value):
        return {"__ptr__": _node_value(value), "cls": type(value).__name__, "id": _node_id(value)}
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
            if _is_user_instance(val) and not _is_node(val):
                visit(f"{path}.{attr}", val, depth + 1, on_path | {id(val)})

    for key, value in locals_dict.items():
        if key.startswith("__"):
            continue
        if _is_user_instance(value) and not _is_node(value):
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
            items.append({"v": _node_value(node), "ptrs": ptrs.get(nid, []), "id": _node_id(node)})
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


def _frame_chain(frame):
    """The running frame and its callers inside the traced snippet, innermost first."""
    chain = []
    while frame is not None and frame.f_code.co_filename == TRACE_FILENAME:
        chain.append(frame)
        frame = frame.f_back
    return chain


def _stack_locals(frame, chain=None):
    """Locals of the running frame merged with those of every caller inside
    the traced snippet (outermost first, inner frames win on a name clash).
    This keeps a list visible while execution is inside a helper such as a
    node's __init__, instead of the diagram blinking in and out."""
    if chain is None:
        chain = _frame_chain(frame)
    merged = {}
    for f in reversed(chain):
        merged.update(dict(f.f_locals))
    return merged


# ---- binary trees -----------------------------------------------------------

def _tree_value_key(value):
    """Comparable form of a node value / list item, for matching them up."""
    try:
        return json.dumps(_json_safe(value), sort_keys=True)
    except (TypeError, ValueError):
        return repr(value)


class _TreeState:
    """What the tree drawing remembers between steps of one run: the search
    path and the traversal order inside the current top-level call, and the
    lengths of the lists seen last step (a list that grew by one node value
    means that node was just visited)."""

    def __init__(self):
        self.op = None
        self.path = []
        self.visit = []
        self.lens = {}

    def start(self, op_id):
        if op_id != self.op:
            self.op = op_id
            self.path = []
            self.visit = []


def _tree_snapshot(chain, state, op_id, output_text, allow_empty=False, returning=None):
    """Returns {label: tree snapshot, ...} when the call stack holds a binary
    tree (a node with left/right, or a wrapper whose `root` is one or None),
    else None.

    Pointers are read frame by frame instead of from the merged locals: in a
    recursive insert(root, key) every frame has its own `root`, and the
    innermost one (a subtree) must not be mistaken for the real root.
      - the real root: a wrapper's root (self.root, t.root) seen from the
        outermost frame, else a tree-node variable of the outermost frame
      - ptrs: the running frame's variables (node, cur, parent ...) plus the
        root label, so the page can show where the code is looking
      - loose: nodes reachable from some frame but not from the root: a node
        built but not linked in yet, or one just unlinked by delete. A node
        being returned (return TreeNode(key)) counts as held, so it doesn't
        vanish for the one step between its return and its assignment.
    The snapshot:
      {"kind": "tree", "root": id | None, "nodes": {id: {"v", "l", "r", "ptrs"}},
       "loose": [id, ...], "focus": [id, ...], "path": [id, ...],
       "visit": [id, ...], "null_ptrs": [name, ...], "truncated": bool}
    """
    if not chain:
        return None
    inner = chain[0]
    frames = list(reversed(chain))  # outermost first
    root_label, root_node, have_root = None, None, False
    seen_wrappers = set()
    inner_ptrs = []    # (name, node) in the running frame
    held = []          # nodes any frame holds, outermost first
    null_ptrs = []

    for depth, f in enumerate(frames):
        local = dict(f.f_locals)
        outermost = depth == 0
        for path, obj in _reachable_objects(local):
            if id(obj) in seen_wrappers:
                continue
            for attr in TREE_ROOT_ATTRS:
                value = obj.__dict__.get(attr, _MISSING)
                if value is _MISSING or not (value is None or _is_tree_node(value)):
                    continue
                seen_wrappers.add(id(obj))
                if not have_root:
                    root_label, root_node, have_root = f"{path}.{attr}", value, True
                elif value is not None:
                    held.append(value)
        for key, value in local.items():
            if key.startswith("__"):
                continue
            if _is_tree_node(value):
                held.append(value)
                if f is inner:
                    inner_ptrs.append((key, value))
            elif value is None and f is inner:
                null_ptrs.append(key)
        if outermost and not have_root:
            # free-form code: a variable of the outermost frame is the tree
            named = [(k, v) for k, v in local.items()
                     if not k.startswith("__") and (_is_tree_node(v) or
                                                    (v is None and k in ("root", "tree")))]
            named.sort(key=lambda kv: kv[0] not in ("root", "tree"))
            if named:
                root_label, root_node, have_root = named[0][0], named[0][1], True

    if _is_tree_node(returning):
        held.append(returning)
    # the running frame's own `root` (a recursive call's subtree) is renamed
    # so it can't be confused with the real root's label
    if root_label and len(frames) > 1:
        fn = inner.f_code.co_name
        inner_ptrs = [(f"{k} ({fn})" if k == root_label else k, v) for k, v in inner_ptrs]
        null_ptrs = [f"{k} ({fn})" if k == root_label else k for k in null_ptrs]
    if not have_root and not held:
        return None
    if not held and root_node is None and not allow_empty:
        return None
    if root_node is None and have_root and root_label not in null_ptrs:
        null_ptrs.insert(0, root_label)

    nodes = {}
    truncated = [False]

    def add_tree(start):
        """Walk a (sub)tree, iteratively so a long chain can't hit the recursion limit."""
        stack = [start]
        while stack:
            node = stack.pop()
            nid = _node_id(node)
            if nid in nodes:
                continue
            if len(nodes) >= MAX_NODES:
                truncated[0] = True
                continue
            children = []
            entry = {"v": _node_value(node), "l": None, "r": None, "ptrs": []}
            for attr, side in (("left", "l"), ("right", "r")):
                child = getattr(node, attr, None)
                if _is_tree_node(child):
                    entry[side] = _node_id(child)
                    children.append(child)
            nodes[nid] = entry
            stack.extend(reversed(children))

    root_id = None
    if root_node is not None:
        root_id = _node_id(root_node)
        add_tree(root_node)
    in_tree = set(nodes)
    loose = []
    for node in held:
        nid = _node_id(node)
        if nid not in nodes:
            add_tree(node)
            if nid in nodes:
                loose.append(nid)
    # a loose node that is the child of another loose node isn't its own tree
    children = {c for n in nodes.values() for c in (n["l"], n["r"]) if c}
    loose = [nid for nid in loose if nid not in children]

    if root_id is not None and root_id in nodes:
        nodes[root_id]["ptrs"].append(root_label)
    focus = []
    for name, node in inner_ptrs:
        nid = _node_id(node)
        if nid in nodes:
            if name not in nodes[nid]["ptrs"]:
                nodes[nid]["ptrs"].append(name)
            if nid not in focus:
                focus.append(nid)

    # search path and traversal order within the current call; top-level
    # code isn't one call, so there the path is just where it looks now
    state.start(op_id)
    if op_id is None:
        state.path = []
    for nid in focus:
        # only nodes already in the tree: a new node joins the path once linked
        if nid in in_tree and nid not in state.path:
            state.path.append(nid)
    by_value = {}
    for nid, n in nodes.items():
        by_value.setdefault(_tree_value_key(n["v"]), []).append(nid)

    def visited(value_key):
        candidates = by_value.get(value_key, [])
        pick = next((n for n in focus if n in candidates), None)
        if pick is None:
            pick = next((n for n in candidates if n not in state.visit), None)
        if pick is not None:
            state.visit.append(pick)

    for lst in _watched_lists(chain):
        size = len(lst)
        before = state.lens.get(id(lst))
        state.lens[id(lst)] = size
        if before is None:
            _run_ids.keep.append(lst)  # keep its id() from being reused
        elif size == before + 1:
            visited(_tree_value_key(lst[-1]))
    for token in output_text.split():
        for nid in focus:
            if str(nodes[nid]["v"]) == token:
                visited(_tree_value_key(nodes[nid]["v"]))
                break

    label = root_label or (inner_ptrs[0][0] if inner_ptrs else "tree")
    return {label: {
        "kind": "tree",
        "root": root_id,
        "nodes": nodes,
        "loose": loose,
        "focus": focus,
        "path": [n for n in state.path if n in nodes],
        "visit": [n for n in state.visit if n in nodes],
        "null_ptrs": null_ptrs,
        "truncated": truncated[0],
    }}


_MISSING = object()


def _watched_lists(chain):
    """Lists the traversal might be collecting values in: list variables in
    any traced frame and list attributes of the objects they reach
    (self.result). Lists of nodes (a BFS queue) are skipped."""
    found, seen = [], set()

    def consider(value):
        if isinstance(value, (list, collections.deque)) and id(value) not in seen:
            seen.add(id(value))
            if not any(_is_node(v) for v in value):
                found.append(value)

    for f in chain:
        local = dict(f.f_locals)
        for key, value in local.items():
            if not key.startswith("__"):
                consider(value)
        for _, obj in _reachable_objects(local, max_depth=1):
            for attr, value in obj.__dict__.items():
                if not attr.startswith("__"):
                    consider(value)
    return found


def _tree_frontier(frame_locals):
    """{name: [node, ...]} for lists/deques of tree nodes in the running frame,
    e.g. the queue of a level-order walk or the stack of an iterative DFS.
    An empty one is kept when its name says it is a queue or stack."""
    result = {}
    for key, value in frame_locals.items():
        if key.startswith("__"):
            continue
        items = _seq_items(value)
        if items is None:
            continue
        if items and all(_is_tree_node(v) for v in items):
            result[key] = [_json_safe(v) for v in items[:MAX_NODES]]
        elif not items:
            short = key.lower()
            if short in SEQ_NAMES["queue"] + SEQ_NAMES["stack"] or "queue" in short or "stack" in short:
                result[key] = []
    return result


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


def _guess_structure_snapshot(frame_locals, stack_locals, previous=None, hint="",
                              chain=None, tree_state=None, op_id=None, output_text="",
                              returning=None):
    """A binary tree (when the dropdown says tree, or nothing linear is
    around) or a linked structure, looked for across the whole call stack,
    wins; otherwise an array/list in the running frame; otherwise keep
    showing the last structure so the panel doesn't go blank between frames."""
    tree = None
    if chain is not None and tree_state is not None:
        tree = _tree_snapshot(chain, tree_state, op_id, output_text,
                              allow_empty=hint == "tree", returning=returning)
    if tree is not None and hint == "tree":
        return {**tree, **_tree_frontier(frame_locals)}
    linked = _linked_list_snapshot(
        stack_locals, allow_empty=hint in ("linked_list", "stack", "queue")
    )
    if isinstance(linked, dict):   # several wrappers, already one entry each
        return linked
    if linked is not None:
        label, snapshot = linked
        return {label: snapshot}
    if tree is not None:
        return {**tree, **_tree_frontier(frame_locals)}
    array = _array_snapshot(frame_locals, stack_locals, hint)
    if array is not None:
        return array
    if previous is not None and (
        hint in ("linked_list", "stack", "queue", "tree")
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


def _starts_operation(frame):
    """True for a function call made from outside the student's functions:
    from Kodo's driver (t.insert(50)) or from top-level code. Everything that
    runs until it returns belongs to that operation (helpers, recursion)."""
    code = frame.f_code
    if not code.co_flags & 0x01 or code.co_name.startswith("<"):
        return False
    back = frame.f_back
    return not (
        back is not None
        and back.f_code.co_filename == TRACE_FILENAME
        and back.f_code.co_name != "<module>"
        and back.f_code.co_flags & 0x01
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
    ops = {}                # id(frame) -> the top-level call it starts: {"id", "fn", "args"}
    op_counter = [0]
    tree_state = _TreeState()
    _reset_ids()

    def captured_print(*args, **kwargs):
        sep = kwargs.get("sep", " ")
        end = kwargs.get("end", "\n")
        text = sep.join(str(a) for a in args) + end
        output_total_len[0] += len(text)
        if output_total_len[0] > MAX_OUTPUT_CHARS:
            raise TraceLimitExceeded("Too much output printed — stopped to avoid overload.")
        output_buffer.append(text)

    def flush(frame, returning=None):
        line = pending.pop(id(frame), None)
        if line is not None:
            output_text = "".join(output_buffer)
            output_buffer.clear()
            chain = _frame_chain(frame)
            op = next((ops[id(f)] for f in reversed(chain) if id(f) in ops), None)
            structure = _guess_structure_snapshot(
                frame.f_locals, _stack_locals(frame, chain), last_linked[0], data_structure,
                chain=chain, tree_state=tree_state,
                op_id=op["id"] if op else None, output_text=output_text,
                returning=returning,
            )
            if structure:
                last_linked[0] = structure
            variables = {**_snapshot_variables(frame.f_locals), "__frame__": _frame_label(frame)}
            if op is not None:
                variables["__call__"] = op
            step = {
                "line_number": line,
                "variables": variables,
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
            if _starts_operation(frame):
                op_counter[0] += 1
                ops[id(frame)] = {
                    "id": op_counter[0],
                    "fn": getattr(frame.f_code, "co_qualname", frame.f_code.co_name),
                    "args": {
                        key: _cap(_json_safe(value), 120)
                        for key, value in frame.f_locals.items()
                        if not key.startswith("__") and key not in ("self", "cls")
                    },
                }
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
            flushed = flush(frame, arg if id(frame) not in raised else None)
            ops.pop(id(frame), None)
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
        compiled = compile(check_source(source_code), TRACE_FILENAME, "exec")
        driver_compiled = compile(driver, DRIVER_FILENAME, "exec") if driver else None
        sys.settrace(trace_calls)
        exec(compiled, exec_globals)
        if driver_compiled is not None:
            exec(driver_compiled, exec_globals)
    except (TraceLimitExceeded, UnsafeCode) as e:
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
        _reset_ids()  # let the run's objects go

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