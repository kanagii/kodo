# apps/tracer/complexity.py
"""
Kodo's Big-O estimator.

Reads the *structure* of a submitted snippet (loops, recursion, allocations)
and returns an estimate: (time_label, space_label), e.g. ("O(n^2)", "O(1)").

This is a heuristic, not a proof. It cannot know what `n` is, what type a
variable holds, or how often a function is called, so treat the result as
"what the code's shape suggests". Space means *extra* space the code
allocates, not the input itself. Anything it cannot parse returns ("", "").

analyze_complexity() returns the same estimate plus a short plain-English
reason for each part, which the trace page shows. Calls to functions and
methods defined in the same snippet are costed too, so a loop that calls an
O(n) method such as LinkedList.append() is reported as O(n^2).
"""

import ast

# A "context" is (deg, logs): a statement runs about n**deg * (log n)**logs times.
# A "cost" is (exp, deg, logs); exp=1 means exponential and beats any polynomial.
NONE = (0, 0, 0)
ZERO = (0, 0)

GROW_CALLS = {"append", "add", "appendleft", "push"}
EXTEND_CALLS = {"extend", "update"}
SEARCH_CALLS = {"index", "count", "remove", "insert"}
LINEAR_BUILTINS = {"sum", "min", "max", "any", "all", "list", "set", "tuple", "dict", "reversed"}
COPY_BUILTINS = {"list", "set", "tuple", "dict", "sorted", "reversed"}


# --- small helpers ----------------------------------------------------------

def _ctx_add(ctx, deg=0, logs=0):
    return (ctx[0] + deg, ctx[1] + logs)


def _num(node):
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
    )


def _label(cost):
    exp, deg, logs = cost
    if exp:
        return "O(2^n)"
    if deg == 0 and logs == 0:
        return "O(1)"
    parts = []
    if deg == 1:
        parts.append("n")
    elif deg > 1:
        parts.append(f"n^{deg}")
    if logs == 1:
        parts.append("log n")
    elif logs > 1:
        parts.append(f"log^{logs} n")
    return "O(" + " ".join(parts) + ")"


def _scales(node):
    """Does this expression halve, double or otherwise scale a value?"""
    for n in ast.walk(node):
        if not (isinstance(n, ast.BinOp) and isinstance(n.op, (ast.FloorDiv, ast.Div, ast.RShift, ast.LShift, ast.Mult))):
            continue
        if isinstance(n.op, (ast.RShift, ast.LShift)):
            if _num(n.right) and n.right.value >= 1:
                return True
        elif isinstance(n.op, ast.Mult):
            if any(_num(side) and side.value >= 2 for side in (n.left, n.right)):
                return True
        elif _num(n.right) and n.right.value >= 2:
            return True
    return False


def _aug_scales(node):
    if not _num(node.value):
        return False
    if isinstance(node.op, (ast.RShift, ast.LShift)):
        return node.value.value >= 1
    if isinstance(node.op, (ast.FloorDiv, ast.Div, ast.Mult)):
        return node.value.value >= 2
    return False


def _while_is_log(node):
    """True for loops that halve/double their way to the end (binary search,
    `while n > 0: n //= 2`, `while i < n: i *= 2`)."""
    test_names = {n.id for n in ast.walk(node.test) if isinstance(n, ast.Name)}
    scaled = set()
    for stmt in node.body:
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.AugAssign) and isinstance(sub.target, ast.Name) and _aug_scales(sub):
                scaled.add(sub.target.id)
            elif isinstance(sub, ast.Assign) and _scales(sub.value):
                scaled.update(t.id for t in sub.targets if isinstance(t, ast.Name))
    if scaled & test_names:
        return True
    # binary-search shape: lo/hi are moved using a halved value such as mid
    for stmt in node.body:
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Assign):
                targets = {t.id for t in sub.targets if isinstance(t, ast.Name)}
                used = {n.id for n in ast.walk(sub.value) if isinstance(n, ast.Name)}
                if targets & test_names and used & scaled:
                    return True
    return False


def _for_adds_n(node):
    it = node.iter
    if isinstance(it, (ast.List, ast.Tuple, ast.Set, ast.Constant)):
        return False
    if (
        isinstance(it, ast.Call)
        and isinstance(it.func, ast.Name)
        and it.func.id == "range"
        and it.args
        and all(isinstance(a, ast.Constant) for a in it.args)
    ):
        return False
    return True


def _comp_depth(node):
    """Nesting depth of comprehensions / generator expressions (time)."""
    best = max((_comp_depth(c) for c in ast.iter_child_nodes(node)), default=0)
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        return len(node.generators) + best
    return best


def _alloc_depth(node):
    """How many n-sized layers of new memory this expression builds (space)."""
    best = max((_alloc_depth(c) for c in ast.iter_child_nodes(node)), default=0)
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp)):
        return len(node.generators) + best
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
        sides = (node.left, node.right)
        if any(isinstance(s, ast.List) for s in sides) and not all(isinstance(s, (ast.List, ast.Constant)) for s in sides):
            return 1 + best
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
        return 1 + best
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in COPY_BUILTINS | {"sorted"}
        and node.args
        and not isinstance(node.args[0], ast.Constant)
    ):
        return 1 + best
    return best


# --- recursion --------------------------------------------------------------

def _is_self_call(call, name):
    f = call.func
    if isinstance(f, ast.Name):
        return f.id == name
    return (
        isinstance(f, ast.Attribute)
        and f.attr == name
        and isinstance(f.value, ast.Name)
        and f.value.id in ("self", "cls")
    )


def _self_calls(fn):
    return [n for n in ast.walk(fn) if isinstance(n, ast.Call) and _is_self_call(n, fn.name)]


def _count_expr(node, name):
    return sum(1 for n in ast.walk(node) if isinstance(n, ast.Call) and _is_self_call(n, name))


def _terminates(body):
    return bool(body) and isinstance(body[-1], (ast.Return, ast.Raise))


def _count_block(stmts, name):
    total = 0
    for i, s in enumerate(stmts):
        if isinstance(s, ast.If) and _terminates(s.body):
            # when the if-branch returns, the code after it is the "else" path
            rest = _count_block(s.orelse, name) + _count_block(stmts[i + 1:], name)
            return total + _count_expr(s.test, name) + max(_count_block(s.body, name), rest)
        total += _count_stmt(s, name)
    return total


def _count_stmt(s, name):
    """Recursive calls made per invocation: only one branch of an if runs,
    and a call inside a loop runs repeatedly."""
    if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return 0
    if isinstance(s, ast.If):
        return _count_expr(s.test, name) + max(_count_block(s.body, name), _count_block(s.orelse, name))
    if isinstance(s, (ast.For, ast.While)):
        head = s.iter if isinstance(s, ast.For) else s.test
        return _count_expr(head, name) + (2 if _count_block(s.body, name) else 0) + _count_block(s.orelse, name)
    if isinstance(s, ast.Try):
        handlers = sum(_count_block(h.body, name) for h in s.handlers)
        return _count_block(s.body, name) + handlers + _count_block(s.orelse, name) + _count_block(s.finalbody, name)
    if isinstance(s, ast.With):
        return sum(_count_expr(i.context_expr, name) for i in s.items) + _count_block(s.body, name)
    return _count_expr(s, name)


def _args_of(call):
    return list(call.args) + [k.value for k in call.keywords]


def _call_halves(call):
    for a in _args_of(call):
        if _scales(a):
            return True
        for n in ast.walk(a):
            if isinstance(n, ast.Name) and ("mid" in n.id.lower() or "half" in n.id.lower()):
                return True
    return False


def _has_attribute_arg(call):
    return any(isinstance(n, ast.Attribute) for a in _args_of(call) for n in ast.walk(a))


def _has_arithmetic_arg(call):
    return any(isinstance(n, ast.BinOp) for a in _args_of(call) for n in ast.walk(a))


def _calls_in_collection_loops(fn):
    """Recursive calls made once per item of a collection (graph/tree walks)."""
    found = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.For):
            it = n.iter
            is_range = isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "range"
            if not is_range:
                for sub in ast.walk(n):
                    if isinstance(sub, ast.Call) and _is_self_call(sub, fn.name):
                        found.add(id(sub))
    return found


def _recursion(fn, memoised):
    """Returns (time, space, plain_linear, kind, calls_per_invocation) or None."""
    calls = _self_calls(fn)
    if not calls:
        return None
    count = max(1, _count_block(fn.body, fn.name))
    in_loops = _calls_in_collection_loops(fn)
    structural = all(id(c) in in_loops or _has_attribute_arg(c) for c in calls)
    halving = any(_call_halves(c) for c in calls)
    divide = count >= 2 and not any(_has_arithmetic_arg(c) or _has_attribute_arg(c) for c in calls)

    plain_linear = False
    if structural:
        time, space, kind = (0, 1, 0), (0, 1, 0), "structural"
    elif count == 1:
        if halving:
            time, space, kind = (0, 0, 1), (0, 0, 1), "halving"
        else:
            time, space, kind, plain_linear = (0, 1, 0), (0, 1, 0), "linear", True
    elif halving or divide:
        time, space, kind = (0, 1, 1), (0, 1, 0), "divide"
    elif memoised:
        time, space, kind = (0, 1, 0), (0, 1, 0), "memo"
    else:
        time, space, kind = (1, 0, 0), (0, 1, 0), "exponential"
    return time, space, plain_linear, kind, count


def _recursion_reasons(fn, kind, count):
    line = _self_calls(fn)[0].lineno
    name = fn.name
    if kind == "structural":
        return (
            f"{name}() reaches every element or child through recursion (line {line}), so it does about n steps.",
            "The call stack can get as deep as the structure is tall, up to n levels.",
        )
    if kind == "halving":
        return (
            f"{name}() calls itself on about half of the input each time (line {line}), so it goes about log n levels deep.",
            "The call stack is about log n levels deep.",
        )
    if kind == "linear":
        return (
            f"{name}() calls itself once per level (line {line}), so it makes about n calls.",
            "The call stack grows to about n levels deep.",
        )
    if kind == "divide":
        return (
            f"{name}() splits the input and calls itself on each part (line {line}): about n work per level over log n levels.",
            "The pieces at each level together hold about n items.",
        )
    if kind == "memo":
        return (
            f"{name}() calls itself several times, but a memo table means each subproblem is solved once, so about n calls.",
            "The memo table and the call stack both grow with n.",
        )
    return (
        f"{name}() calls itself {count} times per call with no memo table, so the number of calls roughly doubles each level.",
        "The call stack grows to about n levels deep.",
    )


# --- shared knowledge about the whole snippet ------------------------------

BUILTIN_CONTAINER_CALLS = {"list", "sorted", "dict", "defaultdict", "Counter", "set", "deque"}


def _recv_key(node):
    """'name' for a variable, 'self.attr' for an attribute of self, else None."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"):
        return "self." + node.attr
    return None


class _Shared:
    """Everything the analyzers need to know about the snippet as a whole:
    which functions/classes exist, what kind of container each variable
    holds, and a cache of per-function costs."""

    def __init__(self, tree):
        # `Node` is always available to snippets (the tracer provides it)
        self.classes = {"Node"} | {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
        self.funcs = {}          # name -> [(FunctionDef, class name or None)]
        self.dicts = set()       # plain names known to hold a dict
        self.lists = set()       # keys known to hold a list
        self.sets = set()
        self.other_containers = set()
        self.var_class = {}      # key -> user class it was built from
        self.cache = {}
        self.visiting = set()

        method_class = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        method_class[id(item)] = node.name
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.funcs.setdefault(node.name, []).append((node, method_class.get(id(node))))

        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            v = node.value
            call_name = v.func.id if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) else None
            for t in node.targets:
                key = _recv_key(t)
                if key is None:
                    continue
                if isinstance(v, (ast.List, ast.ListComp)) or call_name in ("list", "sorted"):
                    self.lists.add(key)
                elif isinstance(v, (ast.Dict, ast.DictComp)) or call_name in ("dict", "defaultdict", "Counter"):
                    self.other_containers.add(key)
                    if isinstance(t, ast.Name):
                        self.dicts.add(key)
                elif isinstance(v, (ast.Set, ast.SetComp)) or call_name == "set":
                    self.sets.add(key)
                elif call_name == "deque":
                    self.other_containers.add(key)
                if call_name in self.classes:
                    self.var_class[key] = call_name
        # a name that is also a set/dict somewhere is too ambiguous to call a list
        self.lists -= (self.sets | self.other_containers)
        self.builtin_vars = self.lists | self.sets | self.other_containers

    def cost_of(self, fn, cls):
        """(time, space, persistent, time_why, space_why) for one function on
        its own, or None while that function is already being analyzed
        (recursion is handled separately by _recursion)."""
        key = id(fn)
        if key in self.cache:
            return self.cache[key]
        if key in self.visiting:
            return None
        self.visiting.add(key)
        try:
            a = fn.args
            positional = a.posonlyargs + a.args
            for arg, default in zip(positional[len(positional) - len(a.defaults):], a.defaults):
                if isinstance(default, ast.Dict):
                    self.dicts.add(arg.arg)   # memo={} style default

            params = {x.arg for x in positional + a.kwonlyargs}
            sub = _Analyzer(self, cls=cls, params=params)
            sub.prepare(fn.body)
            sub.block(fn.body, ZERO)
            time, space, twhy, swhy = sub.time, sub.space, sub.twhy, sub.swhy

            memoised = any(isinstance(n, ast.Name) and n.id in self.dicts for n in ast.walk(fn))
            rec = _recursion(fn, memoised)
            if rec:
                rec_time, rec_space, plain_linear, kind, count = rec
                rec_twhy, rec_swhy = _recursion_reasons(fn, kind, count)
                if plain_linear and time[0] == 0:
                    # linear recursion that also loops: the loop runs once per level
                    rec_time = (0, rec_time[1] + time[1], rec_time[2] + time[2])
                    if time != NONE:
                        rec_twhy += " It also loops on every level, which multiplies the work."
                if rec_time > time:
                    time, twhy = rec_time, rec_twhy
                if rec_space > space:
                    space, swhy = rec_space, rec_swhy

            result = (time, space, sub.persistent, twhy, swhy)
        finally:
            self.visiting.discard(key)
        self.cache[key] = result
        return result


# --- the analyzer -----------------------------------------------------------

class _Analyzer:
    def __init__(self, shared, cls=None, params=()):
        self.shared = shared
        self.cls = cls
        self.params = set(params)
        self.time = NONE
        self.space = NONE
        self.twhy = ""
        self.swhy = ""
        self.persistent = False   # does it leave something behind that outlives the call?
        self.loops = []           # [(line, "n" | "log")] for the loops we are inside
        self.ctor_names = set()   # names holding a freshly built object (e.g. n = Node(v))

    # -- recording results (strictly greater wins, so the earliest reason is kept)

    def _t(self, ctx, why=""):
        cand = (0, ctx[0], ctx[1])
        if cand > self.time:
            self.time, self.twhy = cand, why

    def _t_cost(self, cost, why=""):
        if cost > self.time:
            self.time, self.twhy = cost, why

    def _s(self, ctx, why=""):
        cand = (0, ctx[0], ctx[1])
        if cand > self.space:
            self.space, self.swhy = cand, why

    # -- plain-English reasons

    def _loop_reason(self):
        if not self.loops:
            return ""
        if len(self.loops) == 1:
            line, kind = self.loops[0]
            if kind == "log":
                return f"The loop on line {line} halves (or doubles) its range each pass, so it runs about log n times."
            return f"The loop on line {line} runs once per item of the input."
        lines = ", ".join(str(l) for l, _ in self.loops)
        note = " One of them halves its range, which adds a log n factor." if any(k == "log" for _, k in self.loops) else ""
        return f"Nested loops on lines {lines} multiply: the inner loop runs again for every pass of the outer one.{note}"

    def _where(self, base, lineno):
        text = f"{base} (line {lineno})"
        if not self.loops:
            return text
        if len(self.loops) == 1:
            return f"{text}, inside the loop on line {self.loops[0][0]}"
        return f"{text}, inside nested loops on lines {', '.join(str(l) for l, _ in self.loops)}"

    # -- setup

    def prepare(self, body):
        """Remember names bound to freshly built objects, e.g. `n = Node(v)`."""
        for stmt in body:
            for n in ast.walk(stmt):
                if isinstance(n, ast.Assign) and self._is_ctor(n.value):
                    self.ctor_names.update(t.id for t in n.targets if isinstance(t, ast.Name))

    def _is_ctor(self, node):
        return (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in self.shared.classes
        )

    # -- walking statements

    def block(self, stmts, ctx):
        for s in stmts:
            self.stmt(s, ctx)

    def stmt(self, s, ctx):
        if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self.function(s)
        elif isinstance(s, ast.ClassDef):
            saved, self.cls = self.cls, s.name
            self.block(s.body, ZERO)
            self.cls = saved
        elif isinstance(s, ast.For):
            self.scan(s.iter, ctx)
            adds = _for_adds_n(s)
            inner = _ctx_add(ctx, 1) if adds else ctx
            if adds:
                self.loops.append((s.lineno, "n"))
            self._t(inner, self._loop_reason())
            self.block(s.body, inner)
            if adds:
                self.loops.pop()
            self.block(s.orelse, ctx)
        elif isinstance(s, ast.While):
            self.scan(s.test, ctx)
            is_log = _while_is_log(s)
            inner = _ctx_add(ctx, 0, 1) if is_log else _ctx_add(ctx, 1)
            self.loops.append((s.lineno, "log" if is_log else "n"))
            self._t(inner, self._loop_reason())
            self.block(s.body, inner)
            self.loops.pop()
            self.block(s.orelse, ctx)
        elif isinstance(s, ast.If):
            self.scan(s.test, ctx)
            self.block(s.body, ctx)
            self.block(s.orelse, ctx)
        elif isinstance(s, ast.Try):
            self.block(s.body, ctx)
            for h in s.handlers:
                self.block(h.body, ctx)
            self.block(s.orelse, ctx)
            self.block(s.finalbody, ctx)
        elif isinstance(s, ast.With):
            self.block(s.body, ctx)
        else:
            self.scan(s, ctx)

    # -- calls to functions defined in the snippet

    def _callees(self, call):
        sh = self.shared
        f = call.func
        if isinstance(f, ast.Name):
            if f.id in sh.classes:
                return [(fn, c) for fn, c in sh.funcs.get("__init__", []) if c == f.id]
            return [(fn, c) for fn, c in sh.funcs.get(f.id, []) if c is None]
        if not isinstance(f, ast.Attribute):
            return []
        candidates = sh.funcs.get(f.attr, [])
        if not candidates:
            return []
        key = _recv_key(f.value)
        if key in ("self", "cls"):
            return [(fn, c) for fn, c in candidates if c == self.cls]
        if isinstance(f.value, ast.Name) and f.value.id in sh.classes:
            return [(fn, c) for fn, c in candidates if c == f.value.id]
        cls = sh.var_class.get(key) if key else None
        if cls:
            return [(fn, c) for fn, c in candidates if c == cls]
        if key in sh.builtin_vars:
            return []                      # a list/dict/set/deque method, not ours
        return [(fn, c) for fn, c in candidates if c is not None]

    def _compose(self, call, callees, ctx):
        """Add the cost of calling a function/method defined in this snippet."""
        for fn, cls in callees:
            cost = self.shared.cost_of(fn, cls)
            if cost is None:
                continue
            ctime, cspace, persistent, _, _ = cost
            label = f"{cls}.{fn.name}()" if cls else f"{fn.name}()"
            if ctime[0]:
                self._t_cost((1, 0, 0), self._where(f"It calls {label}, which grows exponentially", call.lineno))
            else:
                self._t((ctx[0] + ctime[1], ctx[1] + ctime[2]),
                        self._where(f"It calls {label}, which is {_label(ctime)}", call.lineno))
            if persistent:
                self.persistent = True
                self._s((ctx[0] + cspace[1], ctx[1] + cspace[2]),
                        self._where(f"{label} adds to something that stays alive after the call", call.lineno))

    # -- one statement or expression

    def scan(self, node, ctx):
        sh = self.shared
        line = getattr(node, "lineno", 0)

        # remember dict-like names so later d[k] = v counts as growth
        for n in ast.walk(node):
            if isinstance(n, ast.Assign) and (
                isinstance(n.value, (ast.Dict, ast.DictComp))
                or (isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) and n.value.func.id == "dict")
            ):
                sh.dicts.update(t.id for t in n.targets if isinstance(t, ast.Name))

        # ---- time: comprehensions ----
        depth = _comp_depth(node)
        if depth:
            self._t(_ctx_add(ctx, depth), self._where("A comprehension loops over its input", line))

        # ---- space: new lists, copies, slices ----
        alloc = _alloc_depth(node)
        if alloc:
            self._s(_ctx_add(ctx, alloc), self._where("It builds a new list or copy", line))

        for n in ast.walk(node):
            nline = getattr(n, "lineno", line)

            if isinstance(n, ast.Call):
                callees = self._callees(n)
                if callees:
                    self._compose(n, callees, ctx)
                    continue
                name = n.func.id if isinstance(n.func, ast.Name) else None
                attr = n.func.attr if isinstance(n.func, ast.Attribute) else None
                if attr == "sort" or name == "sorted":
                    self._t(_ctx_add(ctx, 1, 1), self._where(f"{attr or name}() sorts, which takes n log n steps", nline))
                elif name in LINEAR_BUILTINS and len(n.args) == 1 and not isinstance(n.args[0], ast.Constant):
                    self._t(_ctx_add(ctx, 1), self._where(f"{name}() goes through its whole argument", nline))
                elif attr in SEARCH_CALLS:
                    self._t(_ctx_add(ctx, 1), self._where(f".{attr}() scans through the list", nline))
                elif attr == "pop" and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == 0:
                    self._t(_ctx_add(ctx, 1), self._where(".pop(0) shifts every remaining item", nline))
                if isinstance(n.func, ast.Attribute):
                    if attr in GROW_CALLS or attr == "insert":
                        self._s(ctx, self._where(f".{attr}() adds an item each time it runs", nline))
                        self._mark_persistent(n.func.value)
                    elif attr in EXTEND_CALLS:
                        self._s(_ctx_add(ctx, 1), self._where(f".{attr}() adds many items at once", nline))
                        self._mark_persistent(n.func.value)

            elif isinstance(n, ast.Compare):
                # `x in some_list` walks the list; sets and dicts are O(1)
                for op, right in zip(n.ops, n.comparators):
                    if isinstance(op, (ast.In, ast.NotIn)) and _recv_key(right) in sh.lists:
                        self._t(_ctx_add(ctx, 1), self._where("An `in` test on a list checks item after item", nline))

            elif isinstance(n, ast.Delete):
                for tg in n.targets:
                    if isinstance(tg, ast.Subscript) and isinstance(tg.slice, ast.Constant) and tg.slice.value == 0:
                        self._t(_ctx_add(ctx, 1), self._where("`del a[0]` shifts every remaining item", nline))

            elif isinstance(n, (ast.Assign, ast.AugAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                value = n.value

                for tg in targets:
                    # d[k] = v on a dict grows memory; on self/params it also outlives the call
                    if isinstance(tg, ast.Subscript):
                        base = tg.value
                        if isinstance(base, ast.Name) and base.id in sh.dicts:
                            self._s(ctx, self._where("Storing into a dict adds an entry each time", nline))
                        self._mark_persistent(base)

                if isinstance(n, ast.Assign):
                    # res = res + [x] copies the whole list every time
                    if (isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add)
                            and any(isinstance(side, ast.List) for side in (value.left, value.right))):
                        used = {x.id for x in ast.walk(value) if isinstance(x, ast.Name)}
                        if any(isinstance(t, ast.Name) and t.id in used for t in targets):
                            self._t(_ctx_add(ctx, 1), self._where("`list = list + [x]` copies the whole list each time", nline))
                            self._s(ctx, self._where("`list = list + [x]` keeps growing the list", nline))

                    # a new object that gets linked into / stored in something
                    ctor = self._is_ctor(value) or (isinstance(value, ast.Name) and value.id in self.ctor_names)
                    stores = any(isinstance(t, (ast.Attribute, ast.Subscript)) for t in targets)
                    chain = False
                    if self._is_ctor(value):
                        arg_names = {x.id for a in value.args for x in ast.walk(a) if isinstance(x, ast.Name)}
                        chain = any(isinstance(t, ast.Name) and t.id in arg_names for t in targets)  # head = Node(i, head)
                    if ctor and (stores or chain):
                        cname = value.func.id if self._is_ctor(value) else "node"
                        self._s(ctx, self._where(f"Each pass stores a new {cname} object", nline))
                        self.persistent = True

    def _mark_persistent(self, receiver):
        key = _recv_key(receiver)
        if key is None:
            return
        if key.startswith("self.") or key in self.params:
            self.persistent = True

    def function(self, fn):
        cost = self.shared.cost_of(fn, self.cls)
        if cost is None:
            return
        time, space, _, twhy, swhy = cost
        if time > self.time:
            self.time, self.twhy = time, twhy
        if space > self.space:
            self.space, self.swhy = space, swhy


def _endless_recursion(fn):
    """Line of a call where fn calls itself unconditionally (a statement of its
    own body, with no return or raise before it that could end the call first),
    else None. Such a function never finishes; the usual cause is a call meant
    to start the program that got indented into the function it calls."""
    for i, stmt in enumerate(fn.body):
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        calls = [
            n for n in ast.walk(stmt)
            if isinstance(n, ast.Call) and _is_self_call(n, fn.name)
        ]
        direct = isinstance(stmt, (ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Return))
        if calls and direct and not isinstance(getattr(stmt, "value", None), (ast.IfExp, ast.BoolOp, ast.Lambda)):
            earlier_exit = any(
                isinstance(n, (ast.Return, ast.Raise))
                for s in fn.body[:i]
                for n in ast.walk(s)
            )
            if not earlier_exit:
                return calls[0].lineno
    return None


def analyze_complexity(source_code):
    """Return {"time", "space", "time_why", "space_why"}; the labels are ""
    if the code can't be read, or if a function calls itself with nothing to
    stop it (it would never finish, so there is no Big-O to give)."""
    try:
        tree = ast.parse(source_code)
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                line = _endless_recursion(fn)
                if line is not None:
                    return {
                        "time": "",
                        "space": "",
                        "time_why": (
                            f"{fn.name}() calls itself on line {line} every time it runs, "
                            f"and nothing before that call can end it, so it would never "
                            f"finish. Kodo can't give a Big-O for code that never ends. "
                            f"If line {line} was meant to start the program, remove its "
                            f"indentation."
                        ),
                        "space_why": (
                            "Each call would stay on the call stack until Python runs out "
                            "of room and stops it with a RecursionError."
                        ),
                    }
        shared = _Shared(tree)
        analyzer = _Analyzer(shared)
        analyzer.prepare(tree.body)
        analyzer.block(tree.body, ZERO)
    except (SyntaxError, ValueError, RecursionError):
        return {"time": "", "space": "", "time_why": "", "space_why": ""}
    return {
        "time": _label(analyzer.time),
        "space": _label(analyzer.space),
        "time_why": analyzer.twhy or "No loop or recursion depends on the input size, so the number of steps stays about the same.",
        "space_why": analyzer.swhy or "Nothing it creates grows with the input, so the extra memory stays about the same.",
    }


def estimate_complexity(source_code):
    """Return (time_label, space_label), or ("", "") if the code can't be read."""
    result = analyze_complexity(source_code)
    return result["time"], result["space"]