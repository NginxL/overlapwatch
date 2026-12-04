"""Compute what each worktree is touching and where two worktrees collide."""
import fnmatch
import os
import re
from collections import namedtuple

from . import gitx, symbols

SEV = {"info": 0, "medium": 1, "high": 2}
LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock", "poetry.lock", "uv.lock",
             "Gemfile.lock", "go.sum", "composer.lock", "bun.lockb"}
MANIFESTS = {"package.json", "pyproject.toml", "Cargo.toml", "go.mod", "requirements.txt", "Gemfile", "pom.xml",
             "build.gradle", "composer.json", "Dockerfile", "docker-compose.yml"}
MIGRATION_DIRS = ("migrations", "migrate", "alembic/versions", "db/migrate")
LAYERS = ("dependency", "assets")
NEAR = 5  # lines
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
_COMMON = {"main", "init", "test", "self", "name", "data", "value", "this", "true", "false", "none", "null",
           "string", "list", "dict", "type", "args", "item", "items", "result", "return", "index", "size"}

Foot = namedtuple("Foot", "status old_path ranges touched added idents")
Finding = namedtuple("Finding", "a b path severity kind detail")


def load_config(repo_root):
    """`.overlapwatchignore`: one glob per line. `critical: GLOB` marks a file that must never be edited by two agents."""
    ignore, critical = [], []
    p = os.path.join(repo_root, ".overlapwatchignore")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("critical:"):
                critical.append(line[9:].strip())
            else:
                ignore.append(line)
    return ignore, critical


def _match(path, pats):
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(os.path.basename(path), p) for p in pats)


def asset(path, critical=()):
    """Kind of high-blast-radius file, or None."""
    base = os.path.basename(path)
    if _match(path, critical):
        return "critical"
    if any(("/" + path).find("/" + d + "/") >= 0 for d in MIGRATION_DIRS):
        return "migration"
    if base in LOCKFILES:
        return "lockfile"
    if base in MANIFESTS or base.startswith(".env"):
        return "config"
    return None


def footprint(wt_path, base_commit, ignore=()):
    """{path: Foot} for one worktree, measured against the shared base commit."""
    res = {}
    for path, (st, old) in gitx.changed_files(wt_path, base_commit).items():
        if _match(path, ignore):
            continue
        ranges, touched, added = [], set(), set()
        if st in "MR":
            hs = gitx.hunks(wt_path, base_commit, *sorted({old, path}))
            base_text = gitx.show(wt_path, base_commit, old) if symbols.supported(old) else ""
            new_text = gitx.read_work(wt_path, path) if symbols.supported(path) else ""
            bs, ns = symbols.symbols(old, base_text), symbols.symbols(path, new_text)
            base_names = {s[0] for s in bs}
            for a, b, c, d in hs:
                ranges.append((a, a + b - 1) if b > 0 else (a, a))
                touched.update(symbols.touching(bs, a, b if b > 0 else 1))
                if d > 0:
                    added.update(n for n in symbols.touching(ns, c, d) if n not in base_names)
        elif st == "A" and symbols.supported(path):
            added.update(s[0] for s in symbols.symbols(path, gitx.read_work(wt_path, path)))
        elif st == "D" and symbols.supported(old):
            touched.update(s[0] for s in symbols.symbols(old, gitx.show(wt_path, base_commit, old)))
        idents = frozenset(_IDENT.findall(gitx.added_text(wt_path, base_commit, path, st))) if st != "D" else frozenset()
        res[path] = Foot(st, old, ranges, touched, added, idents)
    return res


def _range_gap(r1, r2):
    """0 if the ranges overlap, else the number of lines between them."""
    if r1[0] <= r2[1] and r2[0] <= r1[1]:
        return 0
    return r2[0] - r1[1] if r1[1] < r2[0] else r1[0] - r2[1]


def _fmt(r):
    return "%d" % r[0] if r[0] == r[1] else "%d-%d" % r


def _closest(x, y):
    return min(((_range_gap(r1, r2), r1, r2) for r1 in x.ranges for r2 in y.ranges), key=lambda t: t[0])


def compare(na, fa, nb, fb, critical=(), layers=LAYERS):
    out = []
    add = lambda p, sev, kind, msg: out.append(Finding(na, nb, p, sev, kind, msg))
    by_old_b = {f.old_path: p for p, f in fb.items() if f.status in "RD"}
    for path, x in fa.items():
        y = fb.get(path)
        if y is None:
            if (x.status == "M" and x.old_path in by_old_b) or (x.status in "RD" and x.old_path in fb):
                add(path, "high", "delete-or-rename-vs-edit", "one side renamed/deleted this file while the other edits it")
            continue
        if x.status == "A" and y.status == "A":
            add(path, "high", "both-add-file", "both created the same new file")
            continue
        if (x.status == "D") != (y.status == "D"):
            add(path, "high", "delete-vs-edit", "one side deletes it, the other edits it")
            continue
        if x.status == "D":
            continue
        n0 = len(out)
        gap = _closest(x, y) if x.ranges and y.ranges else None
        sym, newsym = sorted(x.touched & y.touched), sorted(x.added & y.added)
        if gap is not None and gap[0] == 0:
            add(path, "high", "same-lines", "edits overlap: lines %s vs %s" % (_fmt(gap[1]), _fmt(gap[2])))
        if sym:
            add(path, "high", "same-symbol", "both change " + ", ".join(sym))
        if newsym:
            add(path, "high", "same-new-symbol", "both add " + ", ".join(newsym))
        if gap is not None and 0 < gap[0] <= NEAR and not sym:
            add(path, "medium", "adjacent-lines", "edits %d lines apart (%s vs %s)" % (gap[0], _fmt(gap[1]), _fmt(gap[2])))
        kind = asset(path, critical) if "assets" in layers else None
        if kind in ("critical", "migration") and len(out) == n0:
            add(path, "high", "critical-asset", "both change a %s file" % kind)
        elif kind in ("lockfile", "config") and len(out) == n0:
            add(path, "medium", "shared-" + kind, "both change a %s file" % kind)
        elif len(out) == n0:
            add(path, "info", "same-file", "same file, different places")
    if "assets" in layers:
        dirs_a = {os.path.dirname(p) for p, f in fa.items() if f.status == "A" and asset(p) == "migration"}
        dirs_b = {os.path.dirname(p) for p, f in fb.items() if f.status == "A" and asset(p) == "migration"}
        for d in sorted(dirs_a & dirs_b):
            add(d or ".", "high", "migration-race", "both add a new migration here: numbering/order will clash")
    if "dependency" in layers:
        for (n1, f1, n2, f2) in ((na, fa, nb, fb), (nb, fb, na, fa)):
            seen = set()
            for p1, x in f1.items():
                for full in x.touched:
                    name = full.split(".")[-1]
                    if len(name) < 4 or name.lower() in _COMMON or name in seen:
                        continue
                    users = sorted(p2 for p2, y in f2.items() if p2 != p1 and name in y.idents)
                    if users:
                        seen.add(name)
                        out.append(Finding(na, nb, p1, "medium", "dependent-edit",
                                           "%s changes %s, which %s's new code in %s uses" % (n1, name, n2, users[0])))
    return out


def scan(cwd, base=None, ignore_extra=(), only=None, disable=()):
    """Return (base_label, {branch: footprint}, findings)."""
    root = gitx.toplevel(cwd)
    base = base or gitx.default_branch(root)
    ignore, critical = load_config(root)
    ignore += list(ignore_extra)
    layers = tuple(l for l in LAYERS if l not in disable)
    feet = {}
    for wt in gitx.worktrees(root):
        if wt.branch == base or wt.branch == base.split("/")[-1]:
            continue  # the base branch itself is not an agent
        try:
            mb = gitx.merge_base(wt.path, base)
        except gitx.GitError:
            continue
        label = wt.branch if wt.branch != "(detached)" else os.path.basename(wt.path)
        feet[label] = (wt.path, footprint(wt.path, mb, ignore))
    names = sorted(feet)
    findings = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if only and only not in (a, b):
                continue
            findings += compare(a, feet[a][1], b, feet[b][1], critical, layers)
    findings.sort(key=lambda f: (-SEV[f.severity], f.path, f.a, f.b))
    return base, {k: v[1] for k, v in feet.items()}, findings


def matrix(names, findings):
    """{(a, b): worst severity} for every pair."""
    worst = {}
    for f in findings:
        k = (f.a, f.b)
        if SEV[f.severity] > SEV.get(worst.get(k), -1):
            worst[k] = f.severity
    return worst


def merge_order(feet, findings):
    """Suggest which worktree to merge first: fewest high/medium collisions with the others."""
    score = {n: [0, 0, len(f)] for n, f in feet.items()}
    for f in findings:
        for n in (f.a, f.b):
            if f.severity == "high":
                score[n][0] += 1
            elif f.severity == "medium":
                score[n][1] += 1
    return sorted(score, key=lambda n: (score[n][0], score[n][1], score[n][2], n)), score
