import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO

from overlapwatch import analyze, cli, symbols

PY = '''import os


def alpha(x):
    return x + 1


def beta(x):
    return x * 2


class Box:
    def size(self):
        return 3

    def color(self):
        return "red"
'''


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.main = os.path.join(self.tmp.name, "repo")
        os.mkdir(self.main)
        sh(self.main, "git", "init", "-q", "-b", "main")
        sh(self.main, "git", "config", "user.email", "t@t")
        sh(self.main, "git", "config", "user.name", "t")
        self.write(self.main, "app.py", PY)
        self.write(self.main, "util.js", "export function a() {\n  return 1;\n}\n\nexport function b() {\n  return 2;\n}\n")
        self.write(self.main, "package-lock.json", "{}\n")
        sh(self.main, "git", "add", "-A")
        sh(self.main, "git", "commit", "-qm", "init")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, root, name, text):
        with open(os.path.join(root, name), "w") as f:
            f.write(text)

    def wt(self, name):
        p = os.path.join(self.tmp.name, name)
        sh(self.main, "git", "worktree", "add", "-q", "-b", name, p)
        return p

    def findings(self, **kw):
        return analyze.scan(self.main, **kw)[2]

    def kinds(self, **kw):
        return {(f.kind, f.path) for f in self.findings(**kw)}

    def assert_same_symbol(self, filename, base, left, right, old="return x + 1"):
        self.write(self.main, filename, base)
        sh(self.main, "git", "add", filename)
        sh(self.main, "git", "commit", "-qm", f"add {filename}")
        a, b = self.wt("a-" + filename.replace(".", "-")), self.wt("b-" + filename.replace(".", "-"))
        self.assertIn(old, base)
        self.write(a, filename, base.replace(old, left))
        self.write(b, filename, base.replace(old, right))
        self.assertIn(("same-symbol", filename), self.kinds())


class TestSymbols(unittest.TestCase):
    def test_python_ast(self):
        names = [s[0] for s in symbols.symbols("a.py", PY)]
        self.assertEqual(names, ["alpha", "beta", "Box", "Box.size", "Box.color"])

    def test_touching_innermost(self):
        s = symbols.symbols("a.py", PY)
        self.assertEqual(symbols.touching(s, 14, 1), ["Box.size"])

    def test_js_and_go_and_rust(self):
        self.assertEqual([s[0] for s in symbols.symbols("a.ts", "export async function foo() {}\nconst bar = (x) => x\nclass Baz {}\n")],
                         ["foo", "bar", "Baz"])
        self.assertEqual([s[0] for s in symbols.symbols("a.go", "func (s *S) Run() {}\ntype T struct{}\n")], ["Run", "T"])
        self.assertEqual([s[0] for s in symbols.symbols("a.rs", "pub fn go() {}\nstruct A;\n")], ["go", "A"])


class TestScan(Repo):
    def test_no_collision_when_apart(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "app.py", PY.replace("x + 1", "x + 10"))
        self.write(b, "util.js", "export function a() {\n  return 1;\n}\n\nexport function b() {\n  return 3;\n}\n")
        self.assertEqual(self.findings(), [])

    def test_same_symbol_different_lines_is_high(self):
        a, b = self.wt("a"), self.wt("b")
        two = PY.replace("def alpha(x):\n    return x + 1", "def alpha(x):\n    y = 1\n    return x + 1")
        self.write(a, "app.py", two)
        self.write(b, "app.py", PY.replace("def alpha(x):\n    return x + 1", "def alpha(x):\n    return x + 1  # note\n    # more"))
        k = self.kinds()
        self.assertIn(("same-symbol", "app.py"), k)

    def test_csharp_same_function(self):
        base = "public class Calculator {\n    public int Add(int x) {\n        return x + 1;\n    }\n}\n"
        self.assert_same_symbol("Calculator.cs", base, "return x + 2;", "return x + 3;")

    def test_php_same_function(self):
        base = "<?php\nclass Calculator {\n    public function add($x) {\n        return $x + 1;\n    }\n}\n"
        self.assert_same_symbol("calculator.php", base, "return $x + 2;", "return $x + 3;", old="return $x + 1;")

    def test_swift_same_function(self):
        base = "struct Calculator {\n    func add(_ x: Int) -> Int {\n        return x + 1\n    }\n}\n"
        self.assert_same_symbol("Calculator.swift", base, "return x + 2", "return x + 3")

    def test_same_file_different_functions_is_info_only(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "app.py", PY.replace("x + 1", "x + 5"))
        self.write(b, "app.py", PY.replace('"red"', '"blue"'))
        fs = self.findings()
        self.assertEqual([f.severity for f in fs], ["info"])
        self.assertEqual(fs[0].kind, "same-file")

    def test_uncommitted_vs_committed(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "app.py", PY.replace("x * 2", "x * 3"))
        sh(a, "git", "commit", "-qam", "a")
        self.write(b, "app.py", PY.replace("x * 2", "x * 4"))  # uncommitted
        self.assertIn(("same-lines", "app.py"), self.kinds())

    def test_both_add_same_file_and_same_new_symbol(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "new.py", "def helper():\n    return 1\n")
        self.write(b, "new.py", "def helper():\n    return 2\n")
        self.write(a, "app.py", PY + "\n\ndef parse():\n    pass\n")
        self.write(b, "app.py", PY + "\n\ndef parse():\n    return 1\n")
        k = self.kinds()
        self.assertIn(("both-add-file", "new.py"), k)
        self.assertIn(("same-new-symbol", "app.py"), k)

    def test_delete_vs_edit(self):
        a, b = self.wt("a"), self.wt("b")
        os.remove(os.path.join(a, "util.js"))
        self.write(b, "util.js", "export function a() {\n  return 9;\n}\n")
        self.assertIn(("delete-vs-edit", "util.js"), self.kinds())

    def test_rename_vs_edit(self):
        a, b = self.wt("a"), self.wt("b")
        sh(a, "git", "mv", "util.js", "helpers.js")
        self.write(b, "util.js", "export function a() {\n  return 9;\n}\n\nexport function b() {\n  return 2;\n}\n")
        self.assertTrue(any(k[0] == "delete-or-rename-vs-edit" for k in self.kinds()))

    def test_lockfile_is_medium(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "package-lock.json", '{"a":1}\n')
        self.write(b, "package-lock.json", '{"b":1}\n')
        fs = [f for f in self.findings() if f.path == "package-lock.json"]
        self.assertTrue(fs)
        self.assertNotEqual(fs[0].severity, "info")

    def test_ignore_file_and_flag(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "package-lock.json", '{"a":1}\n')
        self.write(b, "package-lock.json", '{"b":1}\n')
        self.assertEqual(self.findings(ignore_extra=["*.json"]), [])

    def test_three_worktrees_pairs(self):
        a, b, c = self.wt("a"), self.wt("b"), self.wt("c")
        for p, v in ((a, "5"), (b, "6"), (c, "7")):
            self.write(p, "app.py", PY.replace("x * 2", "x * " + v))
        pairs = {(f.a, f.b) for f in self.findings() if f.severity == "high"}
        self.assertEqual(pairs, {("a", "b"), ("a", "c"), ("b", "c")})


class TestCli(Repo):
    def run_cli(self, *argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def setup_clash(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "app.py", PY.replace("x * 2", "x * 3"))
        self.write(b, "app.py", PY.replace("x * 2", "x * 4"))
        return a, b

    def test_status_json_and_exit_code(self):
        self.setup_clash()
        code, out, _ = self.run_cli("status", "-C", self.main, "--json", "--exit-code")
        import json
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertTrue(any(c["kind"] == "same-lines" for c in data["collisions"]))

    def test_check_exit_2_only_for_current_worktree(self):
        a, b = self.setup_clash()
        c = self.wt("c")
        code, out, err = self.run_cli("check", "-C", a, "--exit-code")
        self.assertEqual(code, 2)
        self.assertIn("b", err)
        code, out, err = self.run_cli("check", "-C", c, "--exit-code")
        self.assertEqual(code, 0)

    def test_watch_once_prints_new(self):
        self.setup_clash()
        code, out, _ = self.run_cli("watch", "-C", self.main, "--once")
        self.assertIn("NEW", out)

    def test_clean_repo(self):
        self.wt("a")
        code, out, _ = self.run_cli("status", "-C", self.main)
        self.assertEqual(code, 0)
        self.assertIn("no collisions", out)

    def test_init_prints_hooks(self):
        code, out, _ = self.run_cli("init")
        self.assertIn("pre-merge", out)
        self.assertIn("PostToolUse", out)


class TestMerged(Repo):
    """Features folded in from clash, grove, moire and wt-radar."""

    def run_cli(self, *argv, stdin=""):
        import sys
        out, err = StringIO(), StringIO()
        old = sys.stdin
        sys.stdin = StringIO(stdin)
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(list(argv))
        finally:
            sys.stdin = old
        return code, out.getvalue(), err.getvalue()

    def test_migration_race(self):
        a, b = self.wt("a"), self.wt("b")
        for p, n in ((a, "0002_users.sql"), (b, "0002_orders.sql")):
            os.makedirs(os.path.join(p, "db", "migrations"), exist_ok=True)
            self.write(p, "db/migrations/" + n, "select 1;\n")
        self.assertIn(("migration-race", "db/migrations"), self.kinds())

    def test_critical_glob_from_config(self):
        self.write(self.main, ".overlapwatchignore", "critical: app.py\n")
        sh(self.main, "git", "add", "-A"); sh(self.main, "git", "commit", "-qm", "cfg")
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "app.py", PY.replace("x + 1", "x + 5"))
        self.write(b, "app.py", PY.replace('"red"', '"blue"'))
        self.assertIn(("critical-asset", "app.py"), self.kinds())

    def test_dependency_layer_and_disable(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "app.py", PY.replace("def alpha(x):\n    return x + 1", "def alpha(x, y):\n    return x + y"))
        self.write(b, "other.py", "from app import alpha\n\nvalue = alpha(1)\n")
        sh(b, "git", "add", "other.py")
        self.assertIn(("dependent-edit", "app.py"), self.kinds())
        self.assertNotIn(("dependent-edit", "app.py"), self.kinds(disable=["dependency"]))

    def test_config_files_medium(self):
        base_pkg = "".join('"k%d": %d,\n' % (i, i) for i in range(30))
        self.write(self.main, "package.json", base_pkg)
        sh(self.main, "git", "add", "-A"); sh(self.main, "git", "commit", "-qm", "pkg")
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "package.json", base_pkg.replace('"k2": 2', '"k2": 99'))
        self.write(b, "package.json", base_pkg.replace('"k25": 25', '"k25": 99'))
        self.assertIn(("shared-config", "package.json"), self.kinds())

    @staticmethod
    def _read(p):
        with open(p, "rb") as f:
            return f.read()

    def test_scan_is_read_only(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "app.py", PY.replace("x * 2", "x * 3"))
        self.write(b, "app.py", PY.replace("x * 2", "x * 4"))
        import hashlib
        def snap():
            out = []
            for root, _, files in os.walk(self.tmp.name):
                for f in sorted(files):
                    p = os.path.join(root, f)
                    out.append((p, hashlib.md5(self._read(p)).hexdigest(), os.stat(p).st_mtime_ns))
            return sorted(out)
        before = snap()
        self.findings()
        self.assertEqual(before, snap())

    def test_check_with_file_filter_and_stdin(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "app.py", PY.replace("x * 2", "x * 3"))
        self.write(a, "util.js", "export function a() {\n  return 7;\n}\n\nexport function b() {\n  return 2;\n}\n")
        self.write(b, "app.py", PY.replace("x * 2", "x * 4"))
        self.write(b, "util.js", "export function a() {\n  return 8;\n}\n\nexport function b() {\n  return 2;\n}\n")
        code, out, err = self.run_cli("check", "-C", a, "--exit-code", "util.js")
        self.assertEqual(code, 2)
        self.assertIn("util.js", err)
        self.assertNotIn("app.py", err)
        payload = '{"tool_name":"Edit","tool_input":{"file_path":"%s/app.py"}}' % a
        code, out, err = self.run_cli("check", "-C", a, "--exit-code", "--stdin", stdin=payload)
        self.assertEqual(code, 2)
        self.assertIn("app.py", err)
        self.assertNotIn("util.js", err)
        code, out, err = self.run_cli("check", "-C", a, "--exit-code", "--stdin", stdin='{"tool_input":{"file_path":"zzz.py"}}')
        self.assertEqual(code, 0)

    def test_matrix_and_order(self):
        a, b, c = self.wt("a"), self.wt("b"), self.wt("c")
        self.write(a, "app.py", PY.replace("x * 2", "x * 3"))
        self.write(b, "app.py", PY.replace("x * 2", "x * 4"))
        self.write(c, "other.txt", "hi\n")
        code, out, _ = self.run_cli("status", "-C", self.main)
        self.assertIn("matrix", out)
        code, out, _ = self.run_cli("order", "-C", self.main)
        self.assertIn("1. c", out)

    def test_doctor(self):
        self.wt("a")
        code, out, _ = self.run_cli("doctor", "-C", self.main)
        self.assertEqual(code, 0)
        self.assertIn("base branch main", out)

    def test_linked_worktree_resolves_own_branch(self):
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "app.py", PY.replace("x * 2", "x * 3"))
        self.write(b, "app.py", PY.replace("x * 2", "x * 4"))
        code, out, err = self.run_cli("check", "-C", b, "--exit-code", "--json")
        import json
        self.assertEqual(json.loads(out)["worktree"], "b")
        self.assertEqual(code, 2)


class TestMcp(Repo):
    def test_handshake_and_tools(self):
        import json, sys
        a, b = self.wt("a"), self.wt("b")
        self.write(a, "app.py", PY.replace("x * 2", "x * 3"))
        self.write(b, "app.py", PY.replace("x * 2", "x * 4"))
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "check_files", "arguments": {"files": ["app.py"]}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_collisions", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 5, "method": "nope"}]
        env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        p = subprocess.run([sys.executable, "-m", "overlapwatch", "mcp", "-C", a], input="\n".join(json.dumps(m) for m in msgs) + "\n",
                           capture_output=True, text=True, env=env, timeout=30)
        rs = [json.loads(l) for l in p.stdout.splitlines()]
        self.assertEqual([r["id"] for r in rs], [1, 2, 3, 4, 5])  # the notification gets no reply
        self.assertEqual(rs[0]["result"]["serverInfo"]["name"], "overlapwatch")
        self.assertEqual({t["name"] for t in rs[1]["result"]["tools"]}, {"check_files", "list_collisions"})
        self.assertIn("app.py", rs[2]["result"]["content"][0]["text"])
        self.assertIn("HIGH", rs[3]["result"]["content"][0]["text"])
        self.assertEqual(rs[4]["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
