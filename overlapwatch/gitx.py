"""Thin git helpers. Everything is read-only: overlapwatch never writes to your repo."""
import os
import re
import subprocess
from collections import namedtuple

Worktree = namedtuple("Worktree", "path branch head bare")


class GitError(RuntimeError):
    pass


def git(cwd, *args, check=True):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")  # never refresh the index: strictly read-only
    p = subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, env=env)
    out = p.stdout.decode("utf-8", "replace")
    if check and p.returncode != 0:
        raise GitError(p.stderr.decode("utf-8", "replace").strip() or "git failed")
    return out if p.returncode == 0 else ""


def toplevel(cwd):
    return git(cwd, "rev-parse", "--show-toplevel").strip()


def worktrees(cwd):
    """All worktrees of the repo that `cwd` belongs to (same list `wt list` shows)."""
    out = git(cwd, "worktree", "list", "--porcelain")
    res, cur = [], {}
    for line in out.splitlines() + [""]:
        if not line:
            if cur:
                res.append(Worktree(cur["worktree"], cur.get("branch", "").replace("refs/heads/", "") or "(detached)",
                                    cur.get("HEAD", ""), "bare" in cur))
            cur = {}
            continue
        k, _, v = line.partition(" ")
        cur[k] = v
    return [w for w in res if not w.bare]


def default_branch(cwd):
    ref = git(cwd, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False).strip()
    if ref:
        return ref.replace("refs/remotes/", "")
    for cand in ("main", "master", "trunk", "develop"):
        if git(cwd, "rev-parse", "--verify", "--quiet", cand, check=False).strip():
            return cand
    raise GitError("cannot find a default branch; pass --base")


def merge_base(cwd, base):
    return git(cwd, "merge-base", base, "HEAD").strip()


def changed_files(cwd, base_commit):
    """{path: (status, old_path)} for work tree vs base (committed + uncommitted + untracked)."""
    res = {}
    out = git(cwd, "diff", "--name-status", "-M", "-z", base_commit)
    parts = out.split("\0")
    i = 0
    while i < len(parts) and parts[i]:
        st = parts[i][0]
        if st in "RC":
            res[parts[i + 2]] = ("R", parts[i + 1])
            i += 3
        else:
            res[parts[i + 1]] = (st, parts[i + 1])
            i += 2
    for p in git(cwd, "ls-files", "-o", "--exclude-standard", "-z").split("\0"):
        if p:
            res[p] = ("A", p)
    return res


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def hunks(cwd, base_commit, *paths):
    """[(old_start, old_len, new_start, new_len)] for one file, zero context."""
    out = git(cwd, "diff", "-U0", "--no-color", "-M", base_commit, "--", *paths, check=False)
    res = []
    for line in out.splitlines():
        m = _HUNK.match(line)
        if m:
            a, b, c, d = m.groups()
            res.append((int(a), 1 if b is None else int(b), int(c), 1 if d is None else int(d)))
    return res


def show(cwd, rev, path):
    return git(cwd, "show", "%s:%s" % (rev, path), check=False)


def read_work(cwd, path):
    try:
        with open("%s/%s" % (cwd, path), "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def added_text(cwd, base_commit, path, status):
    """Text of the lines this worktree added to `path` (whole file when new)."""
    if status == "A":
        return read_work(cwd, path)
    out = git(cwd, "diff", "-U0", "--no-color", "-M", base_commit, "--", path, check=False)
    return "\n".join(l[1:] for l in out.splitlines() if l.startswith("+") and not l.startswith("+++"))
