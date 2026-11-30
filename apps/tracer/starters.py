# apps/tracer/starters.py
"""
Starter templates for the editor, one per data structure, plus the short
driver script Kodo runs after a template so students don't have to create
objects or call their own functions (like LeetCode's hidden test runner).

The driver runs only when the student's code still has the template's entry
point (the class with its methods, or solve()) and does not call anything at
the top level itself. Free-form snippets that make their own calls, and every
session traced before this existed, run exactly as before.
"""

import ast


ARRAY_CODE = '''\
def solve(arr):
    # Kodo calls solve(arr) for you with arr = [7, 3, 9, 1, 5].
    # Task: reverse arr in place (swap from both ends), then return it.
    # Want to try something else? Any code that works on arr is fine.

    # Write your code here

    return arr
'''

ARRAY_DRIVER = '''\
arr = [7, 3, 9, 1, 5]
solve(arr)
'''

LINKED_LIST_CODE = '''\
class ListNode:
    def __init__(self, val):
        self.val = val
        self.next = None


class LinkedList:
    def __init__(self):
        self.head = None

    def append(self, val):
        # Add a new node holding val at the end of the list.
        pass

    def prepend(self, val):
        # Add a new node holding val at the front of the list.
        pass

    def delete(self, val):
        # Remove the first node whose value is val (do nothing if none).
        pass

    def reverse(self):
        # Reverse the list in place, so the last node becomes the head.
        pass
'''

LINKED_LIST_DRIVER = '''\
ll = LinkedList()
ll.append(10)
ll.append(20)
ll.append(30)
ll.prepend(5)
ll.delete(20)
ll.reverse()
'''

STACK_CODE = '''\
class Stack:
    def __init__(self):
        self.items = []

    def push(self, value):
        # Put value on top of the stack.
        pass

    def pop(self):
        # Remove the top value and return it.
        pass

    def peek(self):
        # Return the top value without removing it.
        pass

    def is_empty(self):
        # Return True if the stack has no items, else False.
        pass
'''

STACK_DRIVER = '''\
s = Stack()
s.push(10)
s.push(20)
s.push(30)
s.peek()
s.pop()
s.push(40)
s.pop()
s.is_empty()
'''

QUEUE_CODE = '''\
class Queue:
    def __init__(self):
        self.items = []

    def enqueue(self, value):
        # Add value at the rear of the queue.
        pass

    def dequeue(self):
        # Remove the value at the front and return it.
        pass

    def peek(self):
        # Return the front value without removing it.
        pass

    def is_empty(self):
        # Return True if the queue has no items, else False.
        pass
'''

QUEUE_DRIVER = '''\
q = Queue()
q.enqueue(10)
q.enqueue(20)
q.enqueue(30)
q.peek()
q.dequeue()
q.enqueue(40)
q.dequeue()
q.is_empty()
'''

TREE_CODE = '''\
class TreeNode:
    def __init__(self, key):
        self.key = key
        self.left = None
        self.right = None


class BST:
    # Binary search tree: smaller keys go left, larger keys go right.
    # Duplicates are not stored: inserting a key that is already in the
    # tree changes nothing and returns False.
    def __init__(self):
        self.root = None

    def insert(self, key):
        # Add a new node for key in the right place. Return True if it was
        # added, False if key was already in the tree.
        pass

    def search(self, key):
        # Return True if key is in the tree, else False.
        pass

    def delete(self, key):
        # Remove the node holding key (do nothing if it isn't there).
        # A node with two children takes its inorder successor's key.
        pass

    def inorder(self):
        # Return the keys in left, node, right order (sorted for a BST).
        pass

    def preorder(self):
        # Return the keys in node, left, right order.
        pass

    def postorder(self):
        # Return the keys in left, right, node order.
        pass

    def level_order(self):
        # Return the keys level by level, left to right (use a queue).
        pass
'''

TREE_DRIVER = '''\
t = BST()
t.search(10)
for key in [50, 30, 70, 20, 40, 60]:
    t.insert(key)
t.insert(40)
t.search(60)
t.search(65)
t.inorder()
t.preorder()
t.postorder()
t.level_order()
t.delete(20)
t.delete(30)
t.delete(50)
t.delete(99)
'''

# key -> label, starter code, driver, and the entry point the driver needs:
# ("function", name, ()) or ("class", name, (method, ...)).
STARTERS = {
    "array": {
        "label": "Array",
        "code": ARRAY_CODE,
        "driver": ARRAY_DRIVER,
        "entry": ("function", "solve", ()),
    },
    "linked_list": {
        "label": "Linked List",
        "code": LINKED_LIST_CODE,
        "driver": LINKED_LIST_DRIVER,
        "entry": ("class", "LinkedList", ("append", "prepend", "delete", "reverse")),
    },
    "stack": {
        "label": "Stack",
        "code": STACK_CODE,
        "driver": STACK_DRIVER,
        "entry": ("class", "Stack", ("push", "pop", "peek", "is_empty")),
    },
    "queue": {
        "label": "Queue",
        "code": QUEUE_CODE,
        "driver": QUEUE_DRIVER,
        "entry": ("class", "Queue", ("enqueue", "dequeue", "peek", "is_empty")),
    },
    "tree": {
        "label": "Tree (BST)",
        "code": TREE_CODE,
        "driver": TREE_DRIVER,
        "entry": ("class", "BST", ("insert", "search", "delete", "inorder",
                                   "preorder", "postorder", "level_order")),
    },
}


def editor_starters():
    """{key: {"label", "code", "driver"}} for the editor page's JS."""
    return {
        key: {"label": s["label"], "code": s["code"], "driver": s["driver"]}
        for key, s in STARTERS.items()
    }


def _parse(source_code):
    try:
        return ast.parse(source_code)
    except (SyntaxError, ValueError):
        return None


def _is_docstring(stmt):
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)


def _runs_own_code(tree):
    """True when a top-level statement calls something, e.g. `s = Stack()`,
    `main()` or `if __name__ == "__main__": ...`. Definitions, imports and
    plain values such as `LIMIT = 10` don't count."""
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                             ast.Import, ast.ImportFrom, ast.Pass)):
            continue
        if _is_docstring(stmt):
            continue
        if any(isinstance(n, ast.Call) for n in ast.walk(stmt)):
            return True
    return False


def _indented_self_call(tree):
    """True when a function's last line calls the function itself, the usual
    sign of a start-up call that got indented by mistake."""
    for fn in tree.body:
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.body:
            last = fn.body[-1]
            if (
                isinstance(last, ast.Expr)
                and isinstance(last.value, ast.Call)
                and isinstance(last.value.func, ast.Name)
                and last.value.func.id == fn.name
            ):
                return True
    return False


def _missing(tree, entry):
    """Names the driver needs that the code doesn't define at the top level.
    The whole entry name when it's absent, else the missing methods."""
    kind, name, methods = entry
    if kind == "function":
        found = any(
            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
            for n in tree.body
        )
        return [] if found else [name]
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name]
    if not classes:
        return [name]
    defined = {
        item.name for item in classes[-1].body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    return [m for m in methods if m not in defined]


def driver_for(source_code, data_structure):
    """The driver script to run after source_code, or None when the code
    calls its own functions, has a syntax error, or lacks the entry point."""
    starter = STARTERS.get(data_structure)
    tree = _parse(source_code) if starter else None
    if tree is None or _runs_own_code(tree) or _missing(tree, starter["entry"]):
        return None
    return starter["driver"]


def driver_problem(source_code, data_structure):
    """Plain-English reason the driver didn't run, for code that only defines
    things (so nothing ran at all). None when the driver ran, when the code
    makes its own calls, or when nothing applies."""
    starter = STARTERS.get(data_structure)
    tree = _parse(source_code) if starter else None
    if tree is None or _runs_own_code(tree) or _indented_self_call(tree):
        return None  # engine.uncalled_hint() explains an indented self-call better
    missing = _missing(tree, starter["entry"])
    if not missing:
        return None
    kind, name, methods = starter["entry"]
    if kind == "class" and not any(isinstance(n, ast.ClassDef) for n in tree.body):
        return None  # free-form functions, not a template: keep the usual hint
    if kind == "function":
        return (
            f"Nothing ran. Kodo calls {name}(arr) for you, but your code has no "
            f"function named {name}. Rename your function to {name}, or call your "
            f"own function at the end (no indentation), then trace again."
        )
    needed = ", ".join(f"{m}()" for m in methods)
    if missing == [name]:
        return (
            f"Nothing ran. Kodo runs a {starter['label'].lower()} for you when your "
            f"code has a class named {name} with {needed}. Keep that class name, or "
            f"create your object and call its methods at the end (no indentation), "
            f"then trace again."
        )
    gone = ", ".join(f"{m}()" for m in missing)
    return (
        f"Nothing ran. Kodo calls {needed} on your {name} for you, but {gone} "
        f"{'is' if len(missing) == 1 else 'are'} missing. Add "
        f"{'it' if len(missing) == 1 else 'them'} back (an empty method with "
        f"`pass` is fine), or call your own code at the end, then trace again."
    )
