"""State is derived from the log, never stored."""


def fold(events):
    """Pure function: events -> state. No clock, no I/O."""
    st = {"tasks": {}, "reserved": {}, "spent": 0, "open_calls": {}, "fails": {}, "external": set(),
          "run": None, "commits": {}, "head": None}
    for _, pid, t, b in events:
        if t == "RunStarted": st["run"] = b; st["head"] = b["base_sha"]
        elif t == "CeilingChanged": st["run"] = {**st["run"], "ceiling": b["ceiling"]}
        elif t == "Committed": st["commits"][pid] = b["head_sha"]
        elif t == "TaskAdded": st["tasks"][b["id"]] = {**b, "status": "PENDING", "tries": 0}
        elif t == "Reserved": st["reserved"][pid] = b["micro_usd"]
        elif t == "Settled": st["reserved"].pop(pid, None); st["spent"] += b["micro_usd"]
        elif t == "TaskStatus":
            task = st["tasks"][b["id"]]; task["status"] = b["status"]
            if b["status"] == "VERIFIED": st["head"] = st["commits"].get(pid, st["head"])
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
