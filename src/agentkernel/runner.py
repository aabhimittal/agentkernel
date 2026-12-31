"""Connects the scheduler to worktrees: one fresh worktree per try, one clean checkout per check."""
import json

from . import sandbox, worktree
from .dispatch import Dispatcher
from .loop import run_loop
from .state import fold
from .store import CAS, redact

class Runner:
    """agent(pid, task, caps, max_usd, call) -> cost in micro-USD. It raises on failure, and call() is its only way to act."""
    def __init__(self, store, run, home, agent):
        self.store, self.run, self.agent = store, run, agent
        self.meta = fold(store.read(run))["run"]; self.repo = self.meta["repo"]
        cfg = json.loads(CAS(home / "cas").get(self.meta["eval"]))  # as it was at the start, whatever happens to the file
        self.checks = {c["id"]: c for c in cfg["criteria"]}; self.globs = cfg.get("protected_globs", [])
        self.dir = home / "worktrees" / run

    def check(self, cid, wt): return sandbox.run_check(self.checks[cid], wt, self.meta.get("image"), self.run)

    def clean(self):
        if self.meta.get("image"): sandbox.remove_containers(self.run)
        worktree.remove(self.repo, self.dir)

    def preflight(self):
        """Runs every check on the untouched code. Returns {check: end of its output} for those that fail, or None once work has begun."""
        events = self.store.read(self.run); tasks = fold(events)["tasks"].values()
        if any(t["tries"] for t in tasks): return None
        for _, _, t, b in events:
            if t == "Preflight": return b["failing"]
        self.clean(); failing = {}
        try:
            for n, c in enumerate(sorted({c for t in tasks for c in t["accept"]})):
                ok, out = self.check(c, worktree.add(self.repo, self.dir / f"preflight-{n}", self.meta["base_sha"]))
                if not ok: failing[c] = redact("\n".join(out.strip().splitlines()[-5:]))
        finally: self.clean()
        self.store.append(self.run, "kernel", "Preflight", {"failing": failing})
        return failing

    def go(self):
        self.clean()  # left over from a crash
        try:
            return run_loop(self.store, self.run, self.drive, self.verify, self.meta["ceiling"])
        finally:  # also when killed, so work that is already verified is not stranded
            self.clean()
            head = fold(self.store.read(self.run))["head"]
            if head != self.meta["base_sha"]: worktree.git(self.repo, "branch", "-f", f"agentkernel/{self.run}", head)

    def drive(self, pid, task):
        start = fold(self.store.read(self.run))["head"]
        wt = worktree.add(self.repo, self.dir / pid, start)
        # shortcut: every task can read the whole worktree, add read scopes when a repo holds data tasks must not share
        caps = task["caps"] + [{"op": "fs:read", "scope": "/w"}] + [{"op": "exec", "scope": a} for a in task["accept"]]
        d, n = Dispatcher(self.store, self.run, worktree.handlers(wt, self.check)), 0
        def call(op, target, args):
            nonlocal n; n += 1
            return d.call(pid, caps, f"{pid}/{n}", op, target, args, "" if op == "fs:read" else worktree.tree_hash(wt))
        cost = self.agent(pid, {**task, "previous_failure": self.last_failure(task["id"])}, caps, task["budget_micro_usd"] / 1e6, call)
        head = worktree.commit(wt, start, task["caps"], f"agentkernel: {task['id']}")
        self.store.append(self.run, pid, "Committed", {"id": task["id"], "start_sha": start, "head_sha": head})
        return cost

    def last_failure(self, tid):
        for _, _, t, b in reversed(self.store.read(self.run)):
            if t == "VerifyFailed" and b["id"] == tid: return b["problems"]
            if t == "TaskStatus" and b["id"] == tid and b.get("reason"): return [b["reason"]]

    def verify(self, task):
        pid, body = next((p, b) for _, p, t, b in reversed(self.store.read(self.run)) if t == "Committed" and b["id"] == task["id"])
        hit = worktree.protected_changes(self.repo, body["start_sha"], body["head_sha"], self.globs)
        bad = ["protected files changed or deleted: " + ", ".join(hit[:5])] if hit else []
        if not bad:
            for n, a in enumerate(task["accept"]):  # a fresh checkout each, so one check cannot set up the next
                wt = worktree.add(self.repo, self.dir / f"verify-{pid}-{n}", body["head_sha"])
                ok, out = self.check(a, wt)
                if not ok: bad.append(f"check {a} failed: " + "\n".join(out.strip().splitlines()[-15:]))
        if bad: self.store.append(self.run, pid, "VerifyFailed", {"id": task["id"], "problems": bad})
        return not bad

def script_agent(script):
    """Replays tool calls from a dict instead of asking a model. Keys are a try ("a.2") or a task ("a")."""
    def agent(pid, task, caps, max_usd, call):
        from .caps import Denied
        cost = 1000
        for op, target, args in (c if len(c) == 3 else [*c, None] for c in script.get(pid, script.get(task["id"], []))):
            if op == "cost": cost = target; continue
            try: call(op, target, args)
            except Denied: pass
        return cost
    return agent
