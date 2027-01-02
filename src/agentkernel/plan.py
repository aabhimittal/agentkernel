"""Plan checks. They run before any money is spent."""
import re

from .caps import Denied, allowed, attenuate, norm
from .store import redact

def check_dag(tasks):
    ids = {t["id"] for t in tasks}; deps = {t["id"]: set(t["deps"]) for t in tasks}
    for t in tasks:
        if t["deps"] and not set(t["deps"]) <= ids: raise ValueError("unknown dep in " + t["id"])
    while deps:
        free = [i for i, d in deps.items() if not d]
        if not free: raise ValueError("cycle: " + ",".join(sorted(deps)))
        for i in free: del deps[i]
        for d in deps.values(): d.difference_update(free)

def upstreams(tasks):
    """Task id -> every task that must finish before it."""
    deps = {t["id"]: set(t["deps"]) for t in tasks}
    def upstream(i):
        seen, todo = set(), list(deps[i])
        while todo:
            d = todo.pop()
            if d not in seen: seen.add(d); todo += deps[d]
        return seen
    return {i: upstream(i) for i in deps}

def check_overlap(tasks):
    """Reject parallel tasks whose write scopes overlap."""
    up = upstreams(tasks)
    writes = {t["id"]: [c for c in t["caps"] if c["op"] == "fs:write"] for t in tasks}
    for a in up:
        for b in up:
            if a < b and a not in up[b] and b not in up[a]:
                for x in writes[a]:
                    for y in writes[b]:
                        if allowed([x], "fs:write", y["scope"]) or allowed([y], "fs:write", x["scope"]):
                            raise ValueError(f"write overlap: {a}, {b}")

def impossible_checks(tasks, failing):
    """Failing checks that several tasks would each have to fix alone, as {check: task ids}."""
    up, needs = upstreams(tasks), {t["id"]: t["accept"] for t in tasks}
    first = {c: sorted(i for i in needs if c in needs[i] and not any(c in needs[u] for u in up[i])) for c in failing}
    return {c: ids for c, ids in first.items() if len(ids) > 1}

FIELDS = {"id": str, "deps": list, "goal": str, "caps": list, "accept": list, "risk": str, "budget_micro_usd": int}

def task_problems(t, grant, checks):
    bad = [f"unknown field {f}" for f in sorted(set(t) - set(FIELDS))]
    wrong = [f for f, kind in FIELDS.items() if type(t.get(f)) is not kind]
    if wrong: return bad + [f"{f} is missing or not {FIELDS[f].__name__}" for f in wrong]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", t["id"]): bad.append("id must be short kebab-case")
    if not t["goal"].strip(): bad.append("goal is empty")
    if redact(t["goal"]) != t["goal"]: bad.append("goal looks like it contains a secret; reword it")
    if t["risk"] not in ("low", "high"): bad.append("risk must be low or high")
    if t["budget_micro_usd"] <= 0: bad.append("budget_micro_usd must be positive")
    if not all(isinstance(d, str) for d in t["deps"]): bad.append("deps must be task ids")
    if not t["accept"]: bad.append("accept needs at least one check id")
    bad += [f"accept: unknown check {a!r}, not in eval.json" for a in t["accept"] if not isinstance(a, str) or a not in checks]
    for c in t["caps"]:
        if not isinstance(c, dict) or set(c) != {"op", "scope"} or not all(isinstance(v, str) for v in c.values()):
            bad.append("caps entries must be {op, scope} strings"); continue
        if c["op"].startswith("fs:") and norm(c["scope"]) != c["scope"]:
            bad.append(f"scope {c['scope']!r} must be absolute with no '..' or trailing slash")
        try: attenuate(grant, [c])
        except Denied as e: bad.append(str(e))
    return bad

def plan_problems(tasks, grant, checks, ceiling, race=1):
    """Every reason to refuse the plan. Empty means it may run. The plan is untrusted input."""
    if not isinstance(tasks, list) or not tasks or not all(isinstance(t, dict) for t in tasks):
        return ["plan must be a non-empty list of tasks"]
    bad = [f"task {t.get('id')!r}: {p}" for t in tasks for p in task_problems(t, grant, checks)]
    if bad: return bad
    ids = [t["id"] for t in tasks]
    if len(set(ids)) != len(ids): return ["duplicate task ids: " + ", ".join(sorted({i for i in ids if ids.count(i) > 1}))]
    try: check_dag(tasks); check_overlap(tasks)
    except ValueError as e: return [str(e)]
    total = race * sum(t["budget_micro_usd"] for t in tasks)  # a worker can overshoot its hold, so keep 15% spare
    return [f"task budgets total {total}, over 85% of the ceiling {ceiling}"] if total > ceiling * 0.85 else []
