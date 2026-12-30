import sqlite3, json, hashlib, pathlib, posixpath, time

class Denied(Exception): pass
class Stuck(Exception): pass
class OverBudget(Exception): pass

def canon(o): return json.dumps(o, sort_keys=True, separators=(",", ":"))
def sha(b): return hashlib.sha256(b).hexdigest()

class CAS:
    def __init__(s, root): s.root = pathlib.Path(root); s.root.mkdir(parents=True, exist_ok=True)
    def put(s, data):
        h = sha(data); p = s.root / h
        if not p.exists():
            t = p.with_suffix(".tmp"); t.write_bytes(data); t.replace(p)
        return h
    def get(s, h):
        d = (s.root / h).read_bytes()
        if sha(d) != h: raise IOError("CAS corruption " + h)
        return d

class EventStore:
    def __init__(s, path):
        s.db = sqlite3.connect(path, isolation_level=None)
        s.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS events(
          seq INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT NOT NULL, pid TEXT NOT NULL,
          type TEXT NOT NULL, body TEXT NOT NULL, ts REAL NOT NULL);
        CREATE TRIGGER IF NOT EXISTS no_upd BEFORE UPDATE ON events
          BEGIN SELECT RAISE(ABORT,'append-only'); END;
        CREATE TRIGGER IF NOT EXISTS no_del BEFORE DELETE ON events
          BEGIN SELECT RAISE(ABORT,'append-only'); END;""")
    def append(s, run, pid, type, body):
        return s.db.execute("INSERT INTO events(run,pid,type,body,ts) VALUES(?,?,?,?,?)",
                            (run, pid, type, canon(body), time.time())).lastrowid
    def read(s, run):
        return [(q, p, t, json.loads(b)) for q, p, t, b in s.db.execute(
            "SELECT seq,pid,type,body FROM events WHERE run=? ORDER BY seq", (run,))]

def fold(events):
    """Pure function: events -> state. No clock, no I/O."""
    st = {"tasks": {}, "reserved": {}, "spent": 0, "open_calls": {}, "fails": {}, "external": set()}
    for _, pid, t, b in events:
        if t == "TaskAdded": st["tasks"][b["id"]] = {**b, "status": "PENDING", "tries": 0}
        elif t == "Reserved": st["reserved"][pid] = b["micro_usd"]
        elif t == "Settled": st["reserved"].pop(pid, None); st["spent"] += b["micro_usd"]
        elif t == "TaskStatus":
            task = st["tasks"][b["id"]]; task["status"] = b["status"]
            if b["status"] == "RUNNING": task["pid"] = pid; task["tries"] += 1
        elif t == "SyscallIntent":
            st["open_calls"][b["call"]] = {**b, "pid": pid}
            if b["effect"] == "external": st["external"].add(pid)
        elif t == "SyscallResult":
            st["open_calls"].pop(b["call"], None)
            k = (pid, b["key"]); st["fails"][k] = 0 if b["ok"] else st["fails"].get(k, 0) + 1
        elif t == "CallAbandoned": st["open_calls"].pop(b["call"], None)
    return st

def ready(st):
    T = st["tasks"]
    return sorted(i for i, t in T.items() if t["status"] == "PENDING"
                  and all(T[d]["status"] == "VERIFIED" for d in t["deps"]))

def check_dag(tasks):
    ids = {t["id"] for t in tasks}; deps = {t["id"]: set(t["deps"]) for t in tasks}
    for t in tasks:
        if t["deps"] and not set(t["deps"]) <= ids: raise ValueError("unknown dep in " + t["id"])
    while deps:
        free = [i for i, d in deps.items() if not d]
        if not free: raise ValueError("cycle: " + ",".join(sorted(deps)))
        for i in free: del deps[i]
        for d in deps.values(): d.difference_update(free)

def reserve(store, run, pid, micro_usd, ceiling):
    db = store.db; db.execute("BEGIN IMMEDIATE")
    try:
        st = fold(store.read(run))
        if st["spent"] + sum(st["reserved"].values()) + micro_usd > ceiling: raise OverBudget(pid)
        store.append(run, pid, "Reserved", {"micro_usd": micro_usd}); db.execute("COMMIT")
    except BaseException: db.execute("ROLLBACK"); raise

def allowed(caps, op, target):
    if op.startswith("fs:"):
        target = posixpath.normpath(target)
        return any(c["op"] == op and (target == c["scope"] or target.startswith(c["scope"].rstrip("/") + "/")) for c in caps)
    return any(c["op"] == op and c["scope"] == target for c in caps)

def attenuate(parent, child):
    for c in child:
        if not allowed(parent, c["op"], c["scope"]): raise Denied("escalation " + canon(c))
    return child

def check_overlap(tasks):
    """Reject parallel tasks whose write scopes overlap."""
    deps = {t["id"]: set(t["deps"]) for t in tasks}
    def upstream(i):
        seen, todo = set(), list(deps[i])
        while todo:
            d = todo.pop()
            if d not in seen: seen.add(d); todo += deps[d]
        return seen
    up = {i: upstream(i) for i in deps}
    writes = {t["id"]: [c for c in t["caps"] if c["op"] == "fs:write"] for t in tasks}
    for a in deps:
        for b in deps:
            if a < b and a not in up[b] and b not in up[a]:
                for x in writes[a]:
                    for y in writes[b]:
                        if allowed([x], "fs:write", y["scope"]) or allowed([y], "fs:write", x["scope"]):
                            raise ValueError(f"write overlap: {a}, {b}")

class Dispatcher:
    """handlers: op -> (effect, function). effect is 'read', 'worktree' or 'external'."""
    def __init__(s, store, run, handlers, limit=3): s.st, s.run, s.h, s.limit = store, run, handlers, limit
    def call(s, pid, caps, call, op, target, args, tree=""):
        if not allowed(caps, op, target):
            s.st.append(s.run, pid, "SyscallDenied", {"call": call, "op": op, "target": target})
            raise Denied(f"{op} {target}")
        key = sha(canon([op, target, args, tree]).encode())
        if fold(s.st.read(s.run))["fails"].get((pid, key), 0) >= s.limit:
            s.st.append(s.run, pid, "SIGSTUCK", {"op": op, "target": target})
            raise Stuck(op)
        effect, fn = s.h[op]
        s.st.append(s.run, pid, "SyscallIntent", {"call": call, "op": op, "target": target, "effect": effect})
        ok, out = fn(target, args)
        s.st.append(s.run, pid, "SyscallResult", {"call": call, "key": key, "ok": ok, "out": out})
        return ok, out

def recover(store, run):
    """Run once at startup, before scheduling. Safe to run again."""
    st = fold(store.read(run))
    for cid, c in st["open_calls"].items():
        store.append(run, c["pid"], "CallAbandoned", {"call": cid, "effect": c["effect"]})
    for t in st["tasks"].values():
        if t["status"] in ("RUNNING", "DONE"):
            status = "NEEDS_HUMAN" if t["pid"] in st["external"] else "PENDING"
            store.append(run, t["pid"], "TaskStatus", {"id": t["id"], "status": status})
    for pid, amount in st["reserved"].items():  # real spend is unknown: charge the full hold
        store.append(run, pid, "Settled", {"micro_usd": amount, "reason": "crash"})

def run_loop(store, run, driver, verify, ceiling, max_tries=2):
    """Sequential reference scheduler. M5 replaces the for-loop with a worker pool."""
    recover(store, run)
    while True:
        st = fold(store.read(run)); todo = ready(st)
        if not todo: return st
        for tid in todo:
            t = st["tasks"][tid]; pid = f"{tid}.{t['tries'] + 1}"
            if t["tries"] >= max_tries:
                store.append(run, pid, "TaskStatus", {"id": tid, "status": "FAILED"}); continue
            reserve(store, run, pid, t["budget_micro_usd"], ceiling)
            store.append(run, pid, "TaskStatus", {"id": tid, "status": "RUNNING"})
            cost = driver(pid, t)
            store.append(run, pid, "TaskStatus", {"id": tid, "status": "DONE"})
            ok = verify(t)
            store.append(run, pid, "Settled", {"micro_usd": cost})
            left_mark = pid in fold(store.read(run))["external"]  # a retry would repeat the effect
            status = "VERIFIED" if ok else "NEEDS_HUMAN" if left_mark else "PENDING"
            store.append(run, pid, "TaskStatus", {"id": tid, "status": status})
