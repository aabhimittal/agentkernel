"""Budget holds, crash recovery and the scheduler."""
from .state import fold, ready

class OverBudget(Exception): pass

def reserve(store, run, pid, micro_usd, ceiling):
    if type(micro_usd) is not int or micro_usd <= 0: raise ValueError(f"hold must be a positive integer: {micro_usd!r}")
    db = store.db; db.execute("BEGIN IMMEDIATE")
    try:
        st = fold(store.read(run))
        if st["spent"] + sum(st["reserved"].values()) + micro_usd > ceiling: raise OverBudget(pid)
        store.append(run, pid, "Reserved", {"micro_usd": micro_usd}); db.execute("COMMIT")
    except BaseException: db.execute("ROLLBACK"); raise

def acted(st, pid):
    """Did this try, or any agent racing in it ("a.1b" in "a.1"), change something outside the worktree?"""
    return any(p.rstrip("abcdefgh") == pid for p in st["external"])

def recover(store, run):
    """Run once at startup, before scheduling. Safe to run again."""
    st = fold(store.read(run))
    for cid, c in st["open_calls"].items():
        store.append(run, c["pid"], "CallAbandoned", {"call": cid, "effect": c["effect"]})
    for t in st["tasks"].values():
        if t["status"] in ("RUNNING", "DONE"):
            status = "NEEDS_HUMAN" if acted(st, t["pid"]) else "PENDING"
            store.append(run, t["pid"], "TaskStatus", {"id": t["id"], "status": status})
    for pid, amount in st["reserved"].items():  # real spend is unknown: charge the full hold
        store.append(run, pid, "Settled", {"micro_usd": amount, "reason": "crash"})

def run_loop(store, run, driver, verify, ceiling, max_tries=2, race=1):
    """Sequential scheduler. driver(pid, task) returns its cost; an exception from it fails that try only."""
    recover(store, run)
    unaffordable = set()
    while True:
        st = fold(store.read(run)); todo = [i for i in ready(st) if i not in unaffordable]
        if not todo: return st
        for tid in todo:
            t = st["tasks"][tid]; pid = f"{tid}.{t['tries'] + 1}"; hold = race * t["budget_micro_usd"]
            if t["tries"] >= max_tries:
                store.append(run, pid, "TaskStatus", {"id": tid, "status": "FAILED"}); continue
            try: reserve(store, run, pid, hold, ceiling)
            except OverBudget:  # stays PENDING, so a resume with a higher ceiling can still run it
                store.append(run, pid, "OverBudget", {"id": tid, "micro_usd": hold}); unaffordable.add(tid); continue
            store.append(run, pid, "TaskStatus", {"id": tid, "status": "RUNNING"})
            ok, why = False, None
            try:
                cost = hold  # charged if the driver raises without saying what it spent
                cost = driver(pid, t)
                store.append(run, pid, "TaskStatus", {"id": tid, "status": "DONE"})
                ok = verify(t)
            except Exception as e:
                cost, why = getattr(e, "cost_micro_usd", cost), f"{type(e).__name__}: {e}"
            if type(cost) is not int or cost < 0: cost = hold
            store.append(run, pid, "Settled", {"micro_usd": cost})
            left_mark = acted(fold(store.read(run)), pid)  # a retry would repeat the effect
            status = "VERIFIED" if ok else "NEEDS_HUMAN" if left_mark else "PENDING"
            store.append(run, pid, "TaskStatus", {"id": tid, "status": status, **({"reason": why} if why else {})})
