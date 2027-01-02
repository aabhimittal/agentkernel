"""Connects the scheduler to worktrees: one fresh worktree per try, one clean checkout per check."""
import json, os, pathlib, shlex, shutil, signal, threading, time

from . import sandbox, worktree
from .dispatch import Dispatcher, Stuck
from .loop import run_loop
from .state import fold
from .store import CAS, redact

PROBE = pathlib.Path(__file__).with_name("probe.py")
RACERS = "abcdefgh"
GRACE = 10  # seconds a stopped agent gets to report what it spent, before it is charged its full budget

class Lost(Stuck):
    """Another agent won the race. A kind of Stuck, so an agent that is talking to a model ends its session."""

class Runner:
    """agent(pid, task, caps, max_usd, call) -> cost in micro-USD. It raises on failure, and call() is its only way to act."""
    def __init__(self, store, run, home, agent):
        self.store, self.run, self.agent = store, run, agent
        self.meta = fold(store.read(run))["run"]; self.repo = self.meta["repo"]
        cfg = json.loads(CAS(home / "cas").get(self.meta["eval"]))  # as it was at the start, whatever happens to the file
        self.checks = {c["id"]: c for c in cfg["criteria"]}; self.globs = cfg.get("protected_globs", [])
        self.dir = home / "worktrees" / run; self.diff = cfg.get("behaviour_diff") is True
        self.racers = self.meta.get("race", 1); self.winner = None; self.lost = self.checking = False

    def check(self, cid, wt): return self.run_check(self.checks[cid], wt)

    def run_check(self, check, wt):
        if self.lost: raise Lost()
        self.checking = True
        try: return sandbox.run_check(check, wt, self.meta.get("image"), self.run)
        finally: self.checking = False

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
            if self.racers == 1: return run_loop(self.store, self.run, self.drive, self.verify, self.meta["ceiling"])
            return run_loop(self.store, self.run, self.race, lambda task: self.winner, self.meta["ceiling"], race=self.racers)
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
            if self.lost: raise Lost()
            r = d.call(pid, caps, f"{pid}/{n}", op, target, args, "" if op == "fs:read" else worktree.tree_hash(wt))
            if self.lost: raise Lost()
            return r
        cost = self.agent(pid, {**task, "previous_failure": self.last_failure(task["id"])}, caps, task["budget_micro_usd"] / 1e6, call)
        head = worktree.commit(wt, start, task["caps"], f"agentkernel: {task['id']}")
        self.store.append(self.run, pid, "Committed", {"id": task["id"], "start_sha": start, "head_sha": head})
        return cost

    def race(self, pid, task):
        """One process per agent. The first whose work passes every check wins, and the others are stopped."""
        self.winner, kernel, left = None, os.getpid(), {}
        self.store.db.close()  # an SQLite connection must not be carried through a fork
        try:
            for c in RACERS[:self.racers]:
                if child := os.fork(): left[child] = pid + c
                else: self.racer(pid + c, task, kernel)
            self.store.open()
            while left and not self.winner: self.winner = self.reap(left); time.sleep(.05)
        finally: self.stop(left)  # also when the kernel itself is told to stop
        log = self.store.read(self.run)
        if self.winner:
            self.store.append(self.run, pid, "RaceWon", {"id": task["id"], "winner": self.winner})
            self.store.append(self.run, pid, "Committed", next(b for _, p, t, b in log if p == self.winner and t == "Committed"))
        spent = {p: b["micro_usd"] for _, p, t, b in log if t == "RacerEnded"}
        return sum(spent.get(pid + c, task["budget_micro_usd"]) for c in RACERS[:self.racers])

    def reap(self, left):
        """Forgets the racers that have ended. Returns one that succeeded, if any."""
        for child in list(left):
            done, status = os.waitpid(child, os.WNOHANG)
            if done:
                p = left.pop(child)
                if status == 0: return p

    def stop(self, left):
        for child in left: os.kill(child, signal.SIGTERM)
        end = time.monotonic() + GRACE
        while left and time.monotonic() < end: self.reap(left); time.sleep(.05)
        for child in left: os.kill(child, signal.SIGKILL); os.waitpid(child, 0)

    def racer(self, pid, task, kernel):
        """The whole life of a racing process. It holds the run's lock too, so nothing can resume the run while it is alive."""
        code = 1
        try:
            def lose(*_):
                self.lost = True
                if self.checking: raise Lost()
            signal.signal(signal.SIGTERM, lose)
            def outlived():
                while os.getppid() == kernel: time.sleep(.2)
                os.kill(os.getpid(), signal.SIGTERM); time.sleep(GRACE); os._exit(1)
            threading.Thread(target=outlived, daemon=True).start()
            self.store.open(); hold = cost = task["budget_micro_usd"]; ok, why = False, None
            try: cost = self.drive(pid, task); ok = self.verify(task, pid)
            except Exception as e: cost, why = getattr(e, "cost_micro_usd", cost), f"{type(e).__name__}: {e}"
            if self.lost: ok, why = False, "stopped: another agent finished first" if os.getppid() == kernel else "stopped: the kernel died"
            if type(cost) is not int or cost < 0: cost = hold
            self.store.append(self.run, pid, "RacerEnded", {"id": task["id"], "micro_usd": cost, "ok": ok, "reason": why})
            code = 0 if ok else 1
        finally: os._exit(code)  # never return into the kernel's own code

    def last_failure(self, tid):
        for _, _, t, b in reversed(self.store.read(self.run)):
            if t == "VerifyFailed" and b["id"] == tid: return b["problems"]
            if t == "TaskStatus" and b["id"] == tid and b.get("reason"): return [b["reason"]]

    def verify(self, task, racer=None):
        pid, body = next((p, b) for _, p, t, b in reversed(self.store.read(self.run)) if t == "Committed" and b["id"] == task["id"] and racer in (None, p))
        hit = worktree.protected_changes(self.repo, body["start_sha"], body["head_sha"], self.globs)
        bad = ["protected files changed or deleted: " + ", ".join(hit[:5])] if hit else []
        if not bad:
            for n, a in enumerate(task["accept"]):  # a fresh checkout each, so one check cannot set up the next
                wt = worktree.add(self.repo, self.dir / f"verify-{pid}-{n}", body["head_sha"])
                ok, out = self.check(a, wt)
                if not ok: bad.append(f"check {a} failed: " + "\n".join(out.strip().splitlines()[-15:]))
        if not bad and self.diff: bad = self.broken_calls(pid, body)
        if bad: self.store.append(self.run, pid, "VerifyFailed", {"id": task["id"], "problems": bad})
        return not bad

    def broken_calls(self, pid, body):
        """Compares each changed Python file with its old version. New crashes fail the task; other differences are only logged."""
        files = worktree.git(self.repo, "diff", "--name-only", "-z", "--no-renames", "--diff-filter=M", body["start_sha"], body["head_sha"], "--", "*.py").split("\0")[:-1]
        if not files: return []
        d = self.dir / f"diff-{pid}"
        worktree.add(self.repo, d / "old", body["start_sha"]); worktree.add(self.repo, d / "new", body["head_sha"]); shutil.copy(PROBE, d)
        ok, out = self.run_check({"cmd": "python3 probe.py " + " ".join(shlex.quote("./" + f) for f in files), "timeout_s": 300}, d)
        lines = [l for l in out.splitlines() if l.startswith(("CRASH ", "CHANGED ", "NOTE "))]
        if not ok: lines.append("CRASH the comparison did not finish: " + out[-300:])  # a gate that broke has not been passed
        self.store.append(self.run, pid, "BehaviourDiff", {"id": body["id"], "files": files, "lines": lines})
        crashes = [l[6:] for l in lines if l.startswith("CRASH ")]
        return ["these calls worked before the change and now crash. Make them work, or raise a clear error on purpose if such input must be refused:\n" + "\n".join(crashes)] if crashes else []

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
