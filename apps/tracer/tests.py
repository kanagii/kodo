# apps/tracer/tests.py
import json

import os
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import sandbox
from .engine import run_traced_code
from .models import Code, TraceSession
from .starters import STARTERS, driver_for

SOURCE = "class Stack:\r\n    def push(self, x):\r\n\tpass  # tab kept\r\n\r\n\r\nflag = True\r\n"


class CopyCodeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ana", password="pass12345!")
        code = Code.objects.create(user=self.user, title="t", source_code=SOURCE, data_structure="stack")
        self.session = TraceSession.objects.create(code=code)
        self.url = reverse("tracer_session_detail", args=[self.session.id])

    def test_copy_button_and_exact_source_on_page(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertContains(response, 'id="copy-code"')
        html = response.content.decode()
        start = html.index('<script id="source-code-data" type="application/json">')
        start = html.index(">", start) + 1
        end = html.index("</script>", start)
        self.assertEqual(json.loads(html[start:end]), SOURCE)

    def test_copy_works_without_recorded_steps(self):
        # no TraceStep rows: the visualizer is hidden but copy must still work
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertContains(response, "No steps were recorded")
        self.assertContains(response, 'id="copy-code"')

    def test_source_with_script_tag_cannot_break_out(self):
        self.session.code.source_code = 'print("</script><b>x</b>")'
        self.session.code.save()
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertNotContains(response, "</script><b>x</b>")

    def test_other_users_cannot_view_or_copy(self):
        other = User.objects.create_user("bo", password="pass12345!")
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code, 404)


class NavTests(TestCase):
    def test_active_item_marked(self):
        user = User.objects.create_user("ana", password="pass12345!")
        self.client.force_login(user)
        response = self.client.get(reverse("tracer_history"))
        self.assertContains(response, 'href="/tracer/history/" data-tooltip="History" aria-current="page"')
        self.assertContains(response, 'aria-label="Settings"')
        self.assertContains(response, 'aria-label="Log out"')


class CodeThemeEndpointTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ana", password="pass12345!")
        self.client.force_login(self.user)
        self.url = reverse("tracer_code_theme")

    def test_pick_and_return_to_matching(self):
        response = self.client.post(self.url, {"code_theme": "monokai"})
        self.assertEqual(response.json(), {"code_theme": "monokai", "matching": False, "active": "monokai", "label": "Monokai"})
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.code_theme, "monokai")
        self.assertEqual(self.user.profile.theme, "kodo-dark")  # general theme untouched

        response = self.client.post(self.url, {"code_theme": ""})
        self.assertEqual(response.json()["active"], "kodo")
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.code_theme, "")

    def test_unknown_key_rejected(self):
        response = self.client.post(self.url, {"code_theme": "nope"})
        self.assertEqual(response.status_code, 400)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.code_theme, "")

    def test_needs_login_and_post(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.logout()
        response = self.client.post(self.url, {"code_theme": "monokai"})
        self.assertEqual(response.status_code, 302)

    def test_selector_only_on_tracer_editor(self):
        response = self.client.get(reverse("tracer_editor"))
        self.assertContains(response, 'id="codebox-theme-menu"')
        self.assertContains(response, 'data-value="tokyo-storm"')
        for name in ["dashboard", "profile", "settings", "tracer_history"]:
            self.assertNotContains(self.client.get(reverse(name)), "codebox-theme__menu")

    def test_tracer_shows_saved_choice_after_reopening(self):
        self.client.post(self.url, {"code_theme": "night-owl"})
        response = self.client.get(reverse("tracer_editor"))
        self.assertContains(response, 'data-code-theme="night-owl"')
        self.assertContains(response, 'data-choice="night-owl"')


BST_SOLUTION = """\
class TreeNode:
    def __init__(self, key):
        self.key = key
        self.left = None
        self.right = None


class BST:
    def __init__(self):
        self.root = None

    def insert(self, key):
        new = TreeNode(key)
        if self.root is None:
            self.root = new
            return True
        node = self.root
        while True:
            if key == node.key:
                return False
            if key < node.key:
                if node.left is None:
                    node.left = new
                    return True
                node = node.left
            else:
                if node.right is None:
                    node.right = new
                    return True
                node = node.right

    def search(self, key):
        node = self.root
        while node is not None:
            if key == node.key:
                return True
            node = node.left if key < node.key else node.right
        return False

    def delete(self, key):
        self.root = self._delete(self.root, key)

    def _delete(self, node, key):
        if node is None:
            return None
        if key < node.key:
            node.left = self._delete(node.left, key)
        elif key > node.key:
            node.right = self._delete(node.right, key)
        else:
            if node.left is None:
                return node.right
            if node.right is None:
                return node.left
            succ = node.right
            while succ.left is not None:
                succ = succ.left
            node.key = succ.key
            node.right = self._delete(node.right, succ.key)
        return node

    def inorder(self):
        out = []
        self._inorder(self.root, out)
        return out

    def _inorder(self, node, out):
        if node is None:
            return
        self._inorder(node.left, out)
        out.append(node.key)
        self._inorder(node.right, out)

    def preorder(self):
        out = []
        self._preorder(self.root, out)
        return out

    def _preorder(self, node, out):
        if node is None:
            return
        out.append(node.key)
        self._preorder(node.left, out)
        self._preorder(node.right, out)

    def postorder(self):
        out = []
        self._postorder(self.root, out)
        return out

    def _postorder(self, node, out):
        if node is None:
            return
        self._postorder(node.left, out)
        self._postorder(node.right, out)
        out.append(node.key)

    def level_order(self):
        from collections import deque
        out = []
        if self.root is None:
            return out
        queue = deque([self.root])
        while queue:
            node = queue.popleft()
            out.append(node.key)
            if node.left:
                queue.append(node.left)
            if node.right:
                queue.append(node.right)
        return out
"""

RECURSIVE_INSERT = """\
class TreeNode:
    def __init__(self, key):
        self.key = key
        self.left = None
        self.right = None


def insert(root, key):
    if root is None:
        return TreeNode(key)
    if key < root.key:
        root.left = insert(root.left, key)
    else:
        root.right = insert(root.right, key)
    return root


root = None
for k in [5, 3, 8, 4]:
    root = insert(root, k)
"""


def _tree(step):
    """The tree drawing in a step, or None."""
    for value in (step["structure"] or {}).values():
        if isinstance(value, dict) and value.get("kind") == "tree":
            return value
    return None


def _inorder(tree, nid=None, top=True):
    nid = tree["root"] if top else nid
    if nid is None:
        return []
    node = tree["nodes"][nid]
    return _inorder(tree, node["l"], False) + [node["v"]] + _inorder(tree, node["r"], False)


def _call_ends(steps):
    """{call text: last step of that call}, e.g. "insert(40)#2" for the 2nd insert(40)."""
    ends, counts = {}, {}
    for i, step in enumerate(steps):
        call = step["variables"].get("__call__")
        nxt = steps[i + 1]["variables"].get("__call__") if i + 1 < len(steps) else None
        if call and (nxt is None or nxt["id"] != call["id"]):
            name = call["fn"].split(".")[-1] + "(" + ",".join(map(str, call["args"].values())) + ")"
            counts[name] = counts.get(name, 0) + 1
            ends[f"{name}#{counts[name]}"] = step
    return ends


class TreeEngineTests(TestCase):
    """The BST starter's driver run against a full solution."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        driver = driver_for(BST_SOLUTION, "tree")
        cls.steps, cls.error = run_traced_code(BST_SOLUTION, "tree", driver)
        cls.ends = _call_ends(cls.steps)

    def values(self, tree, ids):
        return [tree["nodes"][i]["v"] for i in ids]

    def test_runs_cleanly_within_the_step_cap(self):
        self.assertIsNone(self.error)
        self.assertLess(len(self.steps), 450)

    def test_empty_tree_is_drawn(self):
        tree = _tree(self.ends["search(10)#1"])
        self.assertEqual(tree["nodes"], {})
        self.assertIsNone(tree["root"])
        self.assertIn("self.root", tree["null_ptrs"])

    def test_inserts_build_a_bst_with_search_paths(self):
        tree = _tree(self.ends["insert(60)#1"])
        self.assertEqual(_inorder(tree), [20, 30, 40, 50, 60, 70])
        self.assertEqual(self.values(tree, tree["path"]), [50, 70, 60])
        self.assertEqual(tree["loose"], [])

    def test_duplicate_is_rejected_and_shown_as_loose(self):
        end = self.ends["insert(40)#2"]
        tree = _tree(end)
        self.assertEqual(_inorder(tree), [20, 30, 40, 50, 60, 70])
        self.assertEqual(end["variables"]["__return__"]["value"], False)
        self.assertEqual(self.values(tree, tree["loose"]), [40])   # the unused new node
        self.assertEqual(self.values(tree, tree["path"]), [50, 30, 40])

    def test_search_paths_found_and_missing(self):
        found = _tree(self.ends["search(60)#1"])
        self.assertEqual(self.values(found, found["path"]), [50, 70, 60])
        missing = self.ends["search(65)#1"]
        tree = _tree(missing)
        self.assertEqual(self.values(tree, tree["path"]), [50, 70, 60])
        self.assertEqual(missing["variables"]["__return__"]["value"], False)

    def test_traversal_orders(self):
        expected = {
            "inorder()#1": [20, 30, 40, 50, 60, 70],
            "preorder()#1": [50, 30, 20, 40, 70, 60],
            "postorder()#1": [20, 40, 30, 60, 70, 50],
            "level_order()#1": [50, 30, 70, 20, 40, 60],
        }
        for call, order in expected.items():
            tree = _tree(self.ends[call])
            self.assertEqual(self.values(tree, tree["visit"]), order, call)

    def test_level_order_shows_its_queue(self):
        queues = [s["structure"].get("queue") for s in self.steps
                  if s["variables"].get("__call__", {}).get("fn") == "BST.level_order"
                  and "queue" in (s["structure"] or {})]
        self.assertTrue(queues)
        self.assertEqual(queues[0][0]["__ptr__"], 50)

    def test_deletes_leaf_one_child_root_and_missing(self):
        self.assertEqual(_inorder(_tree(self.ends["delete(20)#1"])), [30, 40, 50, 60, 70])
        self.assertEqual(_inorder(_tree(self.ends["delete(30)#1"])), [40, 50, 60, 70])
        root_delete = _tree(self.ends["delete(50)#1"])
        self.assertEqual(_inorder(root_delete), [40, 60, 70])
        self.assertEqual(root_delete["nodes"][root_delete["root"]]["v"], 60)
        self.assertEqual(_inorder(_tree(self.ends["delete(99)#1"])), [40, 60, 70])

    def test_node_ids_are_stable(self):
        first = _tree(self.ends["insert(50)#1"])["root"]
        self.assertEqual(_tree(self.ends["delete(30)#1"])["root"], first)


class TreeRecursionTests(TestCase):
    def test_recursive_root_parameter_does_not_hide_the_real_root(self):
        steps, error = run_traced_code(RECURSIVE_INSERT, "tree")
        self.assertIsNone(error)
        for step in steps:
            tree = _tree(step)
            if tree and tree["root"]:
                self.assertEqual(tree["nodes"][tree["root"]]["v"], 5)
        self.assertEqual(_inorder(_tree(steps[-1])), [3, 4, 5, 8])
        # inside the recursion the inner `root` is named after its function
        names = {p for s in steps if _tree(s) for n in _tree(s)["nodes"].values() for p in n["ptrs"]}
        self.assertIn("root (insert)", names)

    def test_new_node_never_blinks_out_before_it_is_linked(self):
        steps, _ = run_traced_code(RECURSIVE_INSERT, "tree")
        counts = [len(_tree(s)["nodes"]) for s in steps if _tree(s)]
        self.assertEqual(counts, sorted(counts))


class TreeStarterTests(TestCase):
    def test_template_runs_and_draws_an_empty_tree(self):
        code = STARTERS["tree"]["code"]
        steps, error = run_traced_code(code, "tree", driver_for(code, "tree"))
        self.assertIsNone(error)
        self.assertEqual(_tree(steps[-1])["nodes"], {})

    def test_picker_offers_tree_and_session_page_loads_motion(self):
        user = User.objects.create_user("ana", password="pass12345!")
        self.client.force_login(user)
        self.assertContains(self.client.get(reverse("tracer_editor")), 'value="tree"')
        code = Code.objects.create(user=user, title="t", source_code="x = 1\n", data_structure="tree")
        session = TraceSession.objects.create(code=code)
        response = self.client.get(reverse("tracer_session_detail", args=[session.id]))
        self.assertContains(response, "js/shared/motion.js")


class LinkedNodeIdTests(TestCase):
    def test_linked_list_nodes_keep_their_id_across_steps(self):
        code = "head = Node(1, Node(2))\nhead = Node(0, head)\n"
        steps, _ = run_traced_code(code, "linked_list")
        first = steps[0]["structure"]["head"]["chains"][0]["nodes"]
        last = steps[-1]["structure"]["head"]["chains"][0]["nodes"]
        self.assertEqual([n["id"] for n in last[1:]], [n["id"] for n in first])


# ---- sandbox ----------------------------------------------------------------
# Known ways out of the restricted builtins. Each must be refused before it runs.
ESCAPES = {
    "format_lookup": 'print("{0.__init__.__globals__[sys]}".format(Node))',
    "format_alias": 'f = "{0.__init__}".format\nprint(f(Node))',
    "format_map": 'print("{x.__init__}".format_map({"x": Node}))',
    "subclasses": "print(().__class__.__base__.__subclasses__())",
    "function_globals": "print(Node.__init__.__globals__)",
    "generator_frame": "def g():\n    yield 1\nprint(g().gi_frame.f_back)",
    "traceback_frame": "try:\n    1 / 0\nexcept Exception as e:\n    print(e.__traceback__.tb_frame)",
    "builtins_name": "print(__builtins__)",
    "import_loader": "from math import __loader__",
    "module_dict": "import math\nprint(math.__dict__)",
    "match_class_attr": "match Node:\n    case object(__class__=c):\n        pass",
    "match_format": 'match "":\n    case str(format=f):\n        pass',
    "getattribute": 'print(Node.__getattribute__(Node, "__init__"))',
    "fstring": 'print(f"{Node.__init__.__globals__}")',
    "fullwidth_letters": "print(Node.__init__.__\uff47lobals__)",
    "coroutine_frame": "async def a():\n    pass\nprint(a().cr_frame)",
    "class_cell": "class A:\n    def m(self):\n        return __class__",
    # case F(f) reads F.__match_args__ names off the subject: here str.format
    "match_args": (
        "class F(str):\n    __match_args__ = ('format',)\n"
        "match F('{0.__init__}'):\n    case F(f):\n        print(f(Node))"
    ),
}


class SourceCheckTests(TestCase):
    def test_escapes_are_refused_before_running(self):
        for name, code in ESCAPES.items():
            with self.subTest(name):
                steps, error = run_traced_code(code)
                self.assertEqual(steps, [])
                self.assertIn("Kodo doesn't allow", error)

    def test_ordinary_student_code_still_runs(self):
        code = (
            "class Base:\n"
            "    def __init__(self):\n"
            "        self.__items = []\n"
            "class Stack(Base):\n"
            "    def __init__(self):\n"
            "        super().__init__()\n"
            "        self._size = 0\n"
            "    def __len__(self):\n"
            "        return self._size\n"
            "    def __repr__(self):\n"
            "        return 'Stack'\n"
            "if __name__ == '__main__':\n"
            "    s = Stack()\n"
            "    print(len(s), repr(s), Stack.__name__)\n"
        )
        steps, error = run_traced_code(code)
        self.assertIsNone(error)
        self.assertEqual("".join(step["output"] for step in steps), "0 Stack Stack\n")

    def test_math_has_no_private_names(self):
        steps, error = run_traced_code("import math\nprint(math.sqrt(16), math.pi > 3)")
        self.assertIsNone(error)
        steps, error = run_traced_code("from math import _x")
        self.assertIn("cannot import", error)

    def test_starter_templates_pass_the_check(self):
        for key, starter in STARTERS.items():
            with self.subTest(key):
                code = starter["code"] if isinstance(starter, dict) else starter
                _, error = run_traced_code(code, key, driver_for(code, key))
                self.assertNotIn("Kodo doesn't allow", error or "")

    def test_long_code_refused(self):
        _, error = run_traced_code("x = 1\n" * 5000)
        self.assertIn("too long", error)


class IsolatedRunTests(TestCase):
    def test_same_result_as_in_process(self):
        code = "items = [3, 1, 2]\nitems.sort()\nprint(items)\n"
        self.assertEqual(sandbox.run_isolated(code, "array"), run_traced_code(code, "array"))

    def test_child_gets_no_environment(self):
        with mock.patch.dict(os.environ, {"DB_PASSWORD": "not-for-children"}):
            env = sandbox._child_env()
        self.assertNotIn("DB_PASSWORD", env)
        self.assertLessEqual(set(env), {"SYSTEMROOT"})

    def test_hang_in_c_code_is_killed(self):
        # a lock that waits forever: the engine's own time check never runs
        code = "import queue\nq = queue.Queue()\nq.mutex.acquire()\nq.mutex.acquire()\n"
        with mock.patch.object(sandbox, "HARD_TIMEOUT", 2):
            steps, error = sandbox.run_isolated(code)
        self.assertEqual(steps, [])
        self.assertIn("took too long", error)


    def test_swallowed_step_limit_is_killed(self):
        # once the engine's limit exception is swallowed, Python turns tracing
        # off and the loop runs unchecked; only the kill timeout stops it
        code = (
            "while True:\n"
            "    try:\n"
            "        while True:\n"
            "            pass\n"
            "    except:\n"
            "        pass\n"
        )
        with mock.patch.object(sandbox, "HARD_TIMEOUT", 2):
            steps, error = sandbox.run_isolated(code)
        self.assertIn("took too long", error)

    def test_except_exception_does_not_swallow_the_limit(self):
        code = "while True:\n    try:\n        while True:\n            pass\n    except Exception:\n        pass\n"
        _, error = run_traced_code(code)
        self.assertIn("Stopped after", error)


class TraceThrottleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ana", password="pass12345!")
        self.client.force_login(self.user)

    def test_eleventh_trace_in_a_minute_is_refused(self):
        code = Code.objects.create(user=self.user, title="t", source_code="x = 1", data_structure="array")
        for _ in range(10):
            TraceSession.objects.create(code=code)
        response = self.client.post(reverse("tracer_editor"), {
            "code": "x = 1", "data_structure": "array",
        })
        self.assertContains(response, "a lot of traces")
        self.assertEqual(TraceSession.objects.count(), 10)

    def test_trace_runs_through_the_sandbox(self):
        with mock.patch("apps.tracer.views.run_isolated", wraps=sandbox.run_isolated) as run:
            response = self.client.post(reverse("tracer_editor"), {
                "code": "x = 1\n", "data_structure": "array",
            })
        self.assertEqual(response.status_code, 302)
        run.assert_called_once()
