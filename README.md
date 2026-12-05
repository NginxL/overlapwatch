# overlapwatch

![demo](docs/demo.gif)

*Real output of `overlapwatch` on a throwaway repo with two worktrees, replayed as an animation (the typing is simulated, the output is not). Reproduce it with `bash demo.sh`.*

Early warning when several coding agents, each in its own git worktree, start editing the same code.

You run Claude Code, Codex and friends in parallel worktrees. Worktrees stop agents from overwriting each other's files. They do nothing to stop two agents rewriting the same function. You find out at merge time, after both agents are done. `overlapwatch` tells you (and optionally the agents) while they are still working.

```
$ overlapwatch status --min medium
base: main   worktrees: 3
  agent-auth      1 changed file(s)
  agent-billing   1 changed file(s)
  agent-docs      1 changed file(s)

HIGH   billing.py  [agent-auth vs agent-billing]  both change total
```

Zero dependencies. Python 3.8+ and git 2.30+. Read-only: it never writes to your repo. MIT.

## What it does

- Finds every worktree of the repo (`git worktree list`, so it sees the ones worktrunk creates).
- Measures each worktree against the merge-base with your base branch. Committed, uncommitted and untracked files all count, so it works while an agent is mid-task.
- Compares each pair and reports, from loudest to quietest:

| Level | Kind | Meaning |
|---|---|---|
| high | `same-lines` | edits overlap the same lines of the base file (shows which lines) |
| high | `same-symbol` | both change the same function/class, even on different lines |
| high | `same-new-symbol` | both add a function/class with the same name |
| high | `both-add-file` | both created the same new path |
| high | `delete-vs-edit`, `delete-or-rename-vs-edit` | one deletes or renames a file the other edits |
| high | `migration-race` | both add a new migration in the same folder (numbering clashes) |
| high | `critical-asset` | both touch a migration or a file you marked `critical:` |
| medium | `dependent-edit` | one side changes a function, the other side's new code uses that name |
| medium | `adjacent-lines` | edits within 5 lines of each other |
| medium | `shared-lockfile`, `shared-config` | both touch a lockfile, package.json, pyproject.toml, .env, Dockerfile, ... |
| info | `same-file` | same file, different places. Usually merges fine |

Symbols: real `ast` for Python. Line patterns for TypeScript/JavaScript, Go, Rust, Java/Kotlin, Ruby, C#, PHP and Swift (a symbol runs until the next definition, so this is a heuristic). Other file types get line and file level checks only. `dependent-edit` is a word match on identifiers, so it can be wrong in both directions.

## Commands

```
overlapwatch status [--min info|medium|high] [--json] [--exit-code]   report + matrix of worst level per pair
overlapwatch watch  [--interval 3] [--notify CMD]                     print collisions as they appear and clear
overlapwatch check  [FILE...] [--stdin] [--exit-code] [--json]        only the current worktree, for agent hooks
overlapwatch order                                                    which worktree to merge first
overlapwatch doctor                                                   git, worktrees, base, hook wiring
overlapwatch init                                                     print hook and MCP snippets (writes nothing)
overlapwatch mcp                                                      MCP server over stdio
```

`check --exit-code` prints to stderr and exits 2 when the current worktree collides. `--stdin` reads the edited file path from an agent hook's JSON, so only collisions on that file are reported. Put it in an agent hook and the agent reads the warning mid-task. It warns. It never blocks an edit unless you wire it to a blocking hook yourself.

MCP tools: `check_files` (before editing) and `list_collisions`. Both read-only.

Config, optional: `--ignore 'glob'`, `--disable dependency|assets`, or a `.overlapwatchignore` file at the repo root (one glob per line; `critical: GLOB` marks files two agents must never both edit).

## Use with worktrunk

Worktrunk lists and manages the worktrees, and overlapwatch watches them. Run `overlapwatch init`. It prints project hooks for `.config/wt.toml`:

```toml
post-commit = "overlapwatch check --min medium"
pre-merge = "overlapwatch check --min high --exit-code"
```

Hook names come from worktrunk's hook docs (https://worktrunk.dev/hook/). I did not run these against a real worktrunk install. `pre-merge` blocks a merge while another worktree edits the same code, so use `--min high` only if you want that.

## Use with Claude Code

```json
{ "hooks": { "PostToolUse": [ { "matcher": "Edit|Write|MultiEdit",
  "hooks": [ { "type": "command", "command": "overlapwatch check --min high --quiet --exit-code" } ] } ] } }
```

Not tested inside a live Claude Code session. See the hooks docs for how exit code 2 and stderr are handled in your version.

## Install

```
pip install .          # from this folder
python3 -m overlapwatch status   # or run without installing
```

## What came from where

Read from each project's README and issues, December 2026. Stars are GitHub numbers at that time.

| Tool | Took from it | Left out, and why |
|---|---|---|
| [clash](https://github.com/clash-sh/clash) (66 stars) | per-file `check` that reads the hook's stdin, pair matrix, `order` (its open issue #6), line ranges in the message (its issue #3) | `git merge-tree` simulation (blind to uncommitted work), curl-pipe-sh installer, hook "ask" prompt (its reason text is not shown in Claude Code, per its own README) |
| [grove](https://github.com/NathanDrake2406/grove) (13 stars) | dependency layer, schema-ish files (migrations, manifests, env), `--disable` layers, one-line `check` output | background daemon and sockets, TUI, GitHub Action |
| [moire](https://github.com/jamescazzetta/moire) (11 stars) | works on uncommitted work, warn-only by default, strictly read-only, `doctor`, no install step | the "dress rehearsal" merge in a temp tree plus compiler/test checks (heavy, needs git 2.38, writes objects), agent claim registry |
| [wt-radar](https://github.com/rxxusp/wt-radar) (0 stars) | critical assets that outrank normal edits (migrations, lockfiles), user-defined critical globs, MCP server with `check_files` / `list_collisions` | tree-sitter ASTs (native dependency), gRPC hub, Prometheus/Grafana, Docker, team sync |
| [worktrunk](https://github.com/max-sixty/worktrunk) (12.8k stars) | its hooks (`post-commit`, `pre-merge`) as the integration point | n/a. It is a worktree manager, not a detector |
| dmux, parallel-code, grit | nothing. They launch agents or review after the work | n/a |

Flaws avoided on purpose: no daemon to crash or forget to stop, no network, no hub, no install script, no write to your repo or index (a test hashes every file before and after a scan), advisory by default, and a real test suite (clash's own issue #1 asks for one).

Where it is still weaker: no real parser outside Python (grove and wt-radar go deeper), no team-wide sync, no TUI, no compile or test rehearsal (moire's strongest idea).

## Scope: finished on purpose

overlapwatch does one job: tell parallel agents in git worktrees that they are about to collide, and say how bad it is. The scope is closed. It will not get a daemon, a hub, a UI, a plugin system, a registry of agent claims or merge automation. Fixes and new language patterns are the only changes it needs. A licence cannot stop anyone from forking an MIT project, so "closed" here is a design decision written down, not a lock.

## Limits

- Overlap is a warning, not proof. Two edits to one function can merge fine.
- Symbols outside Python are found by patterns, not parsers. Nested or unusual definitions can be missed or merged.
- The base is the branch you give with `--base`, otherwise `origin/HEAD`, `main` or `master`. Worktrees with other bases (stacked branches) are compared against that one base.
- Polling in `watch`, not file events.

## Related

[agent-fence-permits](https://github.com/ahmedeidmansy/agent-fence-permits) is a sibling tool by the same author. It turns one permission policy into the native config of Claude Code, Cursor CLI, Codex CLI and Gemini CLI. overlapwatch warns about agents colliding; gatepost limits what each agent may do.

## Tests

```
python3 -m unittest discover -s tests -t .
```

## Demo

`bash demo.sh` builds a temporary repo with three worktrees and shows a collision appear.

## Licence

MIT
