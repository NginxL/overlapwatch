#!/usr/bin/env bash
# Builds a throwaway repo with three worktrees ("agents") and shows overlapwatch catching a collision live.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
CW="python3 -m overlapwatch"; export PYTHONPATH="$HERE"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
cd "$T" && mkdir repo && cd repo
git init -q -b main && git config user.email d@d && git config user.name demo
cat > billing.py <<'PY'
def total(items):
    return sum(i.price for i in items)


def tax(amount):
    return amount * 0.2


def invoice(items):
    return {"total": total(items)}
PY
echo "{}" > package-lock.json
git add -A && git commit -qm init
for n in agent-auth agent-billing agent-docs; do git worktree add -q -b $n ../$n; done
say() { printf '\n\033[1m$ %s\033[0m\n' "$*"; }
say "# three agents start. Nothing changed yet:"; say "overlapwatch status"; $CW status
echo "# agent-billing edits total()"
sed -i 's/sum(i.price for i in items)/sum(i.price * i.qty for i in items)/' ../agent-billing/billing.py
echo "# agent-docs writes a new report that calls total()"; printf "from billing import total\n\nprint(total([]))\n" > ../agent-docs/report.py
say "overlapwatch status"; $CW status
echo "# agent-auth now also edits total() (different line of the same function)"
python3 - <<'PY'
import re
p="../agent-auth/billing.py"; s=open(p).read()
s=s.replace("def total(items):\n","def total(items):\n    items = [i for i in items if i.active]\n"); open(p,"w").write(s)
PY
say "overlapwatch status --min medium"; $CW status --min medium
say "overlapwatch order"; $CW order
say "# what an agent hook sees (exit code 2 feeds this text back to the agent):"
say "cd ../agent-auth && overlapwatch check --exit-code"; (cd ../agent-auth && { $CW check --exit-code; echo "exit code: $?"; }) 2>&1 || true
