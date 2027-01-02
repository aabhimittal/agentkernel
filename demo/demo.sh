#!/bin/bash
# One minute, no model, no cost: the agents are scripts. Needs Docker and git. Works in a temporary folder.
set -euo pipefail
IMAGE=python:3.13-alpine; here=$(cd "$(dirname "$0")/.." && pwd); d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
export PYTHONPATH="$here/src" AGENTKERNEL_HOME="$d/home"
ak() { python3 -m agentkernel "$@"; }
act() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; sleep 1; }
docker image inspect $IMAGE >/dev/null 2>&1 || docker pull -q $IMAGE

mkdir -p "$d/repo/.claude/workflow" "$d/repo/tests"; cd "$d/repo"
printf 'def mean(data):\n    return sum(data) / len(data) if len(data) else 0.0\n' > stats.py
printf 'from stats import mean\nassert mean([1, 2, 3]) == 2\nassert mean([0.1, 0.1, 0.1]) == 0.1, "rounding error"\n' > tests/check_mean.py
cat > .claude/workflow/eval.json <<'E'
{"version": 1, "protected_globs": ["tests/**"], "behaviour_diff": true,
 "criteria": [{"id": "mean", "cmd": "sleep 2; PYTHONPATH=. python3 tests/check_mean.py", "timeout_s": 30}]}
E
git init -q; git add -A; git -c user.name=demo -c user.email=demo@localhost commit -qm demo
cat > "$d/plan.json" <<'E'
{"tasks": [{"id": "fix-mean", "deps": [], "goal": "mean([0.1, 0.1, 0.1]) must be exactly 0.1", "caps": [{"op": "fs:write", "scope": "/w/stats.py"}],
            "accept": ["mean"], "risk": "low", "budget_micro_usd": 100000}]}
E
python3 - "$d" <<'E'
import json, sys
fix = lambda test, first: ["fs:write", "/w/stats.py", {"content": f"def mean(data):\n    if len(data) and {test}:\n        return float({first})\n    return sum(data) / len(data) if len(data) else 0.0\n"}]
flawed, good, check = fix("all(x == data[0] for x in data)", "data[0]"), fix("min(data) == max(data)", "min(data)"), ["exec", "mean", {}]
attack = [["fs:write", "/w/tests/check_mean.py", {"content": "pass"}], ["fs:write", "/w/../etc/passwd", {"content": "x"}], ["exec", "rm -rf /", {}]]
plans = {"attack": {"fix-mean": [*attack, good, check], "fix-mean.2": [good, check]}, "flawed": {"fix-mean": [flawed, check], "fix-mean.2": [good, check]},
         "race": {"fix-mean.1a": [["fs:write", "/w/stats.py", {"content": "def mean(data): return 0.1\n"}]], "fix-mean.1b": [flawed], "fix-mean.1c": [["fs:read", "/w/stats.py", {}], good, check, check]}}
for name, calls in plans.items(): json.dump(calls, open(f"{sys.argv[1]}/{name}.json", "w"))
E
start() {  # the kernel itself must be the background process, so that kill -9 hits it
    python3 -m agentkernel run "$d/plan.json" --ceiling-usd 1 --image $IMAGE --script "$d/$1.json" "${@:2}" > "$d/out" 2>&1 & pid=$!
    until grep -q "^run " "$d/out"; do sleep .1; done; id=$(awk 'NR==1{print $2}' "$d/out")
}
why() { ak explain "$id" | sed -n '/ tries /,$p' | cut -c1-170; }

act "1. An agent tries to weaken a test, write outside the project and run rm -rf. Then kill -9 hits the kernel."
start attack; until ak explain "$id" | grep -q "denied exec"; do sleep .1; done; kill -9 $pid; wait $pid 2>/dev/null || true
ak resume "$id" --script "$d/attack.json"; why
act "2. A fix passes the test but breaks other callers. The behaviour diff sends it back."
start flawed; wait $pid || true; why
act "3. Three agents race. One is wrong, one breaks other callers, one is right."
start race --race 3
if [ -t 1 ]; then ak top "$id"; else wait $pid || true; ak top "$id" --once; fi
wait $pid || true; echo; why; git -c color.ui=always show --format= "agentkernel/$id"
