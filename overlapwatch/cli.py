import argparse
import json
import os
import subprocess
import sys
import time

from . import __version__, analyze, gitx, mcp

COL = {"high": "\033[31m", "medium": "\033[33m", "info": "\033[2m", "end": "\033[0m"}
TAG = {"high": "HIGH  ", "medium": "MEDIUM", "info": "info  "}


def _c(sev, text, color):
    return COL[sev] + text + COL["end"] if color else text


def fmt_finding(f, color):
    return "%s %s  [%s vs %s]  %s" % (_c(f.severity, TAG[f.severity], color), f.path, f.a, f.b, f.detail)


def _filter(findings, min_sev, me=None):
    return [f for f in findings if analyze.SEV[f.severity] >= analyze.SEV[min_sev] and (me is None or me in (f.a, f.b))]


def _current_branch(cwd):
    b = gitx.git(cwd, "rev-parse", "--abbrev-ref", "HEAD", check=False).strip()
    return b


def cmd_status(a):
    base, feet, findings = analyze.scan(a.path, a.base, a.ignore, disable=a.disable)
    shown = _filter(findings, a.min)
    if a.json:
        print(json.dumps({"base": base, "worktrees": {k: sorted(v) for k, v in feet.items()},
                          "collisions": [f._asdict() for f in shown]}, indent=2))
        return 1 if any(f.severity == "high" for f in shown) and a.exit_code else 0
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    print("base: %s   worktrees: %d" % (base, len(feet)))
    for k in sorted(feet):
        print("  %-28s %d changed file(s)" % (k, len(feet[k])))
    if not shown:
        print("\nno collisions at level '%s' or above" % a.min)
        return 0
    print()
    for f in shown:
        print(fmt_finding(f, color))
    names = sorted(feet)
    if len(names) > 1:
        worst = analyze.matrix(names, findings)
        w = max(len(n) for n in names)
        print("\nmatrix (worst level per pair):")
        for n in names:
            cells = []
            for m in names:
                k = (n, m) if (n, m) in worst else (m, n)
                cells.append("-" if n == m else (worst.get(k) or "ok"))
            print("  %d %-*s  %s" % (names.index(n) + 1, w, n, "  ".join("%-6s" % c for c in cells)))
        print("  " + " " * (w + 2) + "  " + "  ".join("%-6d" % (i + 1) for i in range(len(names))))
    return 1 if a.exit_code and any(f.severity == "high" for f in shown) else 0


def _files_from_stdin():
    """Agent hooks pass JSON on stdin; take tool_input.file_path (or path)."""
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return []
    ti = data.get("tool_input") or {}
    p = ti.get("file_path") or ti.get("path") or data.get("file_path")
    return [p] if p else []


def cmd_check(a):
    """For agent hooks: only look at the current worktree. Exit 2 + stderr when it collides."""
    me = _current_branch(a.path)
    root = os.path.realpath(gitx.toplevel(a.path))
    files = list(a.files) + (_files_from_stdin() if a.stdin else [])
    files = {os.path.relpath(os.path.realpath(f if os.path.isabs(f) else os.path.join(root, f)), root) for f in files}
    base, feet, findings = analyze.scan(a.path, a.base, a.ignore, only=me, disable=a.disable)
    shown = _filter(findings, a.min, me)
    if files:
        shown = [f for f in shown if f.path in files or os.path.dirname(f.path) in files]
    if a.json:
        print(json.dumps({"worktree": me, "collisions": [f._asdict() for f in shown]}, indent=2))
        return 2 if shown and a.exit_code else 0
    if not shown:
        if not a.quiet:
            print("overlapwatch: no collisions for %s" % me)
        return 0
    lines = ["overlapwatch: %s overlaps with other worktrees:" % me] + ["  " + fmt_finding(f, False) for f in shown[:15]]
    lines.append("Coordinate with the other worktree or pick different files/functions before continuing.")
    print("\n".join(lines), file=sys.stderr if a.exit_code else sys.stdout)
    return 2 if a.exit_code else 0


def cmd_order(a):
    base, feet, findings = analyze.scan(a.path, a.base, a.ignore, disable=a.disable)
    order, score = analyze.merge_order(feet, findings)
    if not order:
        print("no worktrees")
        return 0
    print("suggested merge order (fewest collisions first):")
    for i, n in enumerate(order, 1):
        h, m, files = score[n]
        print("  %d. %-28s %d high, %d medium, %d file(s)" % (i, n, h, m, files))
    return 0


def _hook_text(path):
    try:
        return open(path, encoding="utf-8").read()
    except OSError:
        return ""


def cmd_doctor(a):
    ok = True

    def line(good, msg):
        nonlocal ok
        ok = ok and good
        print("%s %s" % ("ok  " if good else "FAIL", msg))
    try:
        ver = gitx.git(".", "--version").split()[-1]
        line(True, "git %s" % ver)
        root = gitx.toplevel(a.path)
        line(True, "repo %s" % root)
        wts = gitx.worktrees(root)
        line(len(wts) > 1, "%d worktrees (need 2+ to compare)" % len(wts))
        base = a.base or gitx.default_branch(root)
        line(True, "base branch %s" % base)
    except gitx.GitError as e:
        line(False, str(e))
        return 1
    wt = _hook_text(os.path.join(root, ".config", "wt.toml"))
    cl = _hook_text(os.path.join(root, ".claude", "settings.json"))
    print("%s worktrunk hook in .config/wt.toml (optional)" % ("ok  " if "overlapwatch" in wt else "--  "))
    print("%s Claude Code hook in .claude/settings.json (optional)" % ("ok  " if "overlapwatch" in cl else "--  "))
    return 0 if ok else 1


def cmd_mcp(a):
    mcp.serve(a.path)
    return 0


def cmd_watch(a):
    seen = {}
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    while True:
        try:
            _, _, findings = analyze.scan(a.path, a.base, a.ignore, disable=a.disable)
        except gitx.GitError as e:
            print("overlapwatch: %s" % e, file=sys.stderr)
            findings = []
        cur = {(f.a, f.b, f.path, f.kind, f.detail): f for f in _filter(findings, a.min)}
        for k, f in cur.items():
            if k not in seen:
                print("%s NEW  %s" % (time.strftime("%H:%M:%S"), fmt_finding(f, color)), flush=True)
                if a.notify:
                    subprocess.run(a.notify, shell=True, env=dict(os.environ, OVERLAPWATCH_MESSAGE=fmt_finding(f, False)))
        for k in seen:
            if k not in cur:
                print("%s GONE %s [%s vs %s] %s" % (time.strftime("%H:%M:%S"), k[2], k[0], k[1], k[3]), flush=True)
        seen = cur
        if a.once:
            return 0
        time.sleep(a.interval)


WT_TOML = """# .config/wt.toml  (worktrunk project hooks)
# Warn after every commit made through worktrunk:
post-commit = "overlapwatch check --min medium"
# Refuse to merge while another worktree edits the same lines or functions:
pre-merge = "overlapwatch check --min high --exit-code"
"""

CLAUDE_JSON = """{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Edit|Write|MultiEdit",
        "hooks": [{ "type": "command", "command": "overlapwatch check --stdin --min high --quiet --exit-code" }]
      }
    ]
  }
}"""

MCP_JSON = """{ "mcpServers": { "overlapwatch": { "command": "overlapwatch", "args": ["mcp"] } } }"""


def cmd_init(a):
    print("Add to worktrunk (project file .config/wt.toml):\n")
    print(WT_TOML)
    print("Add to Claude Code (.claude/settings.json). Runs after each edit; exit 2 sends the warning to the agent.")
    print("It warns and never blocks the edit. Use the PreToolUse event instead to check before the edit:\n")
    print(CLAUDE_JSON)
    print("\nAny MCP client (Cursor, Claude Code, ...). Tools: check_files, list_collisions:\n")
    print(MCP_JSON)
    print("\nOther agents: put `overlapwatch check --min high --exit-code` in a hook or in the agent instructions.")
    print("Nothing here is written to disk. Run `overlapwatch doctor` to see what is wired.")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="overlapwatch",
                                description="Early warning when parallel agents in git worktrees touch the same code.")
    p.add_argument("--version", action="version", version="overlapwatch " + __version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, default_min):
        sp.add_argument("-C", dest="path", default=".", help="any path inside the repo (default: .)")
        sp.add_argument("--base", help="base branch (default: origin/HEAD, main, master)")
        sp.add_argument("--min", choices=["info", "medium", "high"], default=default_min)
        sp.add_argument("--ignore", action="append", default=[], help="glob to ignore, repeatable")
        sp.add_argument("--exit-code", action="store_true", help="non-zero exit when collisions are found")
        sp.add_argument("--disable", action="append", default=[], choices=list(analyze.LAYERS),
                        help="turn off a layer: dependency, assets")

    s = sub.add_parser("status", help="one-shot report over all worktrees")
    common(s, "info")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)
    c = sub.add_parser("check", help="check only the current worktree (for agent hooks)")
    common(c, "high")
    c.add_argument("files", nargs="*", help="only report collisions on these files")
    c.add_argument("--stdin", action="store_true", help="read the edited file path from an agent hook's JSON on stdin")
    c.add_argument("--json", action="store_true")
    c.add_argument("--quiet", action="store_true", help="print nothing when clean")
    c.set_defaults(fn=cmd_check)
    w = sub.add_parser("watch", help="poll and print collisions as they appear")
    common(w, "medium")
    w.add_argument("--interval", type=float, default=3.0)
    w.add_argument("--once", action="store_true")
    w.add_argument("--notify", help="shell command run per new collision, message in $OVERLAPWATCH_MESSAGE")
    w.set_defaults(fn=cmd_watch)
    o = sub.add_parser("order", help="suggest which worktree to merge first")
    common(o, "info")
    o.set_defaults(fn=cmd_order)
    d = sub.add_parser("doctor", help="check git, worktrees, base branch and hook wiring")
    d.add_argument("-C", dest="path", default=".")
    d.add_argument("--base")
    d.set_defaults(fn=cmd_doctor)
    m = sub.add_parser("mcp", help="run as an MCP server over stdio")
    m.add_argument("-C", dest="path", default=".")
    m.set_defaults(fn=cmd_mcp)
    i = sub.add_parser("init", help="print hook snippets for worktrunk and Claude Code")
    i.set_defaults(fn=cmd_init)
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except gitx.GitError as e:
        print("overlapwatch: %s" % e, file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
