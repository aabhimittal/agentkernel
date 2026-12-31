"""agentkernel run|resume|explain|kill"""
import argparse, contextlib, fcntl, json, os, pathlib, secrets, signal, sys, time

from . import sandbox, worktree
from .plan import impossible_checks, plan_problems
from .runner import Runner, script_agent
from .state import fold
from .store import CAS, EventStore

class UserError(Exception): pass

def home():
    d = pathlib.Path(os.environ.get("AGENTKERNEL_HOME", "~/.agentkernel")).expanduser().resolve(); d.mkdir(parents=True, exist_ok=True); return d

def lock_path(run): return home() / "locks" / run

@contextlib.contextmanager
def locked(run):
    """One kernel per run. The OS releases the lock when the process dies, even on kill -9."""
    lock_path(run).parent.mkdir(exist_ok=True)
    with open(lock_path(run), "a+") as f:
        try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise UserError(f"run {run} is already running") from None
        f.truncate(0); f.write(str(os.getpid())); f.flush()
        yield

def open_run(run):
    db = home() / "events.db"
    st = fold(EventStore(db).read(run)) if db.exists() else {"run": None}
    if not st["run"]: raise UserError(f"no such run: {run}")
    return EventStore(db), st

def make_agent(a, image):
    if a.script: return script_agent(read_json(a.script))
    if not image and not a.no_sandbox:
        raise UserError("checks run code the agent wrote. Pass --image NAME to run them in a container, "
                        "or --no-sandbox to accept that they run as you, on this machine.")
    from .sdk import sdk_agent
    return sdk_agent(a.model, a.effort)

def read_json(path):
    try: return json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError) as e: raise UserError(f"{path}: {e}") from None

def usd(x): return f"${x / 1e6:.4f}"

def micro(s):
    v = float(s)
    if not 0 < v < 1e6: raise argparse.ArgumentTypeError("must be a positive amount in dollars")
    return round(v * 1e6)

def run(a):
    image = a.image and sandbox.image_id(a.image)
    agent, plan = make_agent(a, image), read_json(a.plan)
    try:
        repo = worktree.git(a.repo, "rev-parse", "--show-toplevel").strip(); base = worktree.git(repo, "rev-parse", "HEAD").strip()
        text = worktree.git(repo, "show", f"{base}:{worktree.CONFIG}")
        checks = [c["id"] for c in json.loads(text)["criteria"] if isinstance(c["cmd"], str)]
    except worktree.GitError as e: raise UserError(f"need a git repository with a committed {worktree.CONFIG} ({e})") from None
    except (ValueError, KeyError, TypeError) as e: raise UserError(f"{worktree.CONFIG} is invalid: {e!r}") from None
    tasks = plan.get("tasks") if isinstance(plan, dict) else plan
    grant = [{"op": "fs:write", "scope": "/w"}, {"op": "fs:read", "scope": "/w"}] + [{"op": "exec", "scope": c} for c in checks]
    bad = plan_problems(tasks, grant, set(checks), a.ceiling_usd)
    if bad: raise UserError("plan rejected:\n  " + "\n  ".join(bad))
    rid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    with locked(rid):
        store = EventStore(home() / "events.db"); blob = CAS(home() / "cas").put(text.encode())
        store.db.execute("BEGIN IMMEDIATE")  # a crash here must not leave half a plan
        store.append(rid, "kernel", "RunStarted", {"repo": repo, "base_sha": base, "ceiling": a.ceiling_usd, "eval": blob, "image": image})
        for t in tasks: store.append(rid, "kernel", "TaskAdded", t)
        store.db.execute("COMMIT")
        print("run", rid, flush=True)
        return go(store, rid, agent)

def resume(a):
    store, st = open_run(a.run); image = st["run"].get("image")  # the sandbox is fixed when a run starts
    if image: sandbox.image_id(image)
    agent = make_agent(a, image)
    with locked(a.run):
        if a.ceiling_usd: store.append(a.run, "kernel", "CeilingChanged", {"ceiling": a.ceiling_usd})
        return go(store, a.run, agent)

def go(store, rid, agent):
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # unwinds, so child processes are stopped too
    runner = Runner(store, rid, home(), agent); failing = runner.preflight()
    if failing is not None:
        tasks = list(fold(store.read(rid))["tasks"].values())
        if failing: print("failing before any work: " + ", ".join(failing))
        for t in tasks:
            if not set(t["accept"]) & set(failing): print(f"{t['id']}: its checks already pass, so they cannot show that the work was done")
        if bad := impossible_checks(tasks, failing):
            raise UserError("\n".join(f"check {c} already fails, and {', '.join(ids)} would each have to fix it alone. Fix the check, "
                                      f"or let one task fix it first and make the others depend on it. It said:\n{failing[c]}" for c, ids in bad.items()))
    st = runner.go()
    for i, t in st["tasks"].items(): print(i, t["status"])
    print(f"spent {usd(st['spent'])} of {usd(st['run']['ceiling'])}")
    if st["head"] != st["run"]["base_sha"]: print(f"verified work is on branch agentkernel/{rid}")
    return 0 if all(t["status"] == "VERIFIED" for t in st["tasks"].values()) else 1

def kill(a):
    store, st = open_run(a.run)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            with locked(a.run): raise UserError(f"run {a.run} is not running")
        except UserError as e:
            if "already" not in str(e): raise
        os.kill(int(lock_path(a.run).read_text()), sig)
        for _ in range(150):  # an open model session takes several seconds to close
            time.sleep(.1)
            try:
                with locked(a.run):
                    if st["run"].get("image"): sandbox.remove_containers(a.run)
                    store.append(a.run, "kernel", "RunKilled", {"signal": sig.name}); print("killed", a.run); return 0
            except UserError: pass
    raise UserError(f"run {a.run} did not stop")

def explain(a):
    store, st = open_run(a.run); ev = store.read(a.run); m = st["run"]
    print(f"run {a.run}  repo {m['repo']}\nbase {m['base_sha'][:10]}  head {st['head'][:10]}  spent {usd(st['spent'])} of {usd(m['ceiling'])}\nsandbox {m.get('image') or 'none: checks ran as you, on this machine'}")
    for q, _, t, b in ev:
        if t == "Preflight" and b["failing"]: print(f"event {q}: failing before any work: " + ", ".join(b["failing"]))
        if t in ("RunKilled", "CeilingChanged"): print(f"event {q}: " + ("killed" if t == "RunKilled" else f"ceiling changed to {usd(b['ceiling'])}"))
    for tid, task in st["tasks"].items():
        print(f"\n{tid} {task['status']}  tries {task['tries']}")
        verified = {}
        for q, pid, t, b in ev:
            if t == "TaskStatus" and b["status"] == "VERIFIED": verified[b["id"]] = q
            if pid.rpartition(".")[0] != tid: continue
            if t == "TaskStatus" and b["status"] == "RUNNING":
                why = ", ".join(f"{d} was VERIFIED at event {verified[d]}" for d in task["deps"]) or "it has no dependencies"
                line = f"{pid} started because {why}"
            elif t == "TaskStatus": line = f"-> {b['status']}" + (f": {b['reason']}" if b.get("reason") else "")
            elif t == "SyscallDenied": line = f"denied {b['op']} {b['target']}"
            elif t == "SyscallResult" and not b["ok"]: line = "tool call failed: " + b["out"][:200]
            elif t == "VerifyFailed": line = "; ".join(b["problems"])
            elif t == "OverBudget": line = f"over budget: could not hold {usd(b['micro_usd'])}"
            elif t == "Settled": line = f"cost {usd(b['micro_usd'])}" + (" (full hold: it crashed)" if b.get("reason") else "")
            else: continue
            print(f"  {q:>4}  " + line.replace("\n", "\n        "))
    return 0

def main(argv=None):
    p = argparse.ArgumentParser(prog="agentkernel", description="Run a plan of agent tasks with budgets, checks and crash recovery.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn, text in (("run", run, "start a plan"), ("resume", resume, "continue after a crash, kill or budget stop"),
                           ("explain", explain, "show why each task ran and how it ended"), ("kill", kill, "stop a running plan")):
        c = sub.add_parser(name, help=text); c.set_defaults(fn=fn)
        c.add_argument("plan" if name == "run" else "run")
        if name in ("run", "resume"):
            c.add_argument("--ceiling-usd", type=micro, required=name == "run", help="the whole run may not hold or spend more than this")
            c.add_argument("--script", help="replay tool calls from a JSON file instead of calling a model")
            box = c.add_mutually_exclusive_group()
            if name == "run": box.add_argument("--image", help="run checks in this local Docker image, with no network and no access to your files")
            box.add_argument("--no-sandbox", action="store_true", help="accept that agent-written code runs as you on this machine")
            c.add_argument("--model", default="sonnet"); c.add_argument("--effort", default="medium")
        if name == "run": c.add_argument("--repo", default=".")
    a = p.parse_args(argv)
    try: return a.fn(a)
    except (UserError, sandbox.SandboxError, worktree.GitError) as e: print(e, file=sys.stderr); return 2
