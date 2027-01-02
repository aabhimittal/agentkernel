"""agentkernel run|resume|explain|kill"""
import argparse, contextlib, fcntl, json, os, pathlib, re, secrets, shutil, signal, sys, tempfile, time

from . import sandbox, worktree
from .plan import impossible_checks, plan_problems
from .runner import RACERS, Runner, script_agent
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

def plain(s):
    """Agents choose paths and print output. Without this, one could send codes that clear or rewrite your terminal."""
    return "".join(c if c.isprintable() or c in "\n\t" else "?" for c in s)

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
        cfg = json.loads(text); checks = [c["id"] for c in cfg["criteria"] if isinstance(c["cmd"], str)]
    except worktree.GitError as e: raise UserError(f"need a git repository with a committed {worktree.CONFIG} ({e})") from None
    except (ValueError, KeyError, TypeError) as e: raise UserError(f"{worktree.CONFIG} is invalid: {e!r}") from None
    tasks = plan.get("tasks") if isinstance(plan, dict) else plan
    grant = [{"op": "fs:write", "scope": "/w"}, {"op": "fs:read", "scope": "/w"}] + [{"op": "exec", "scope": c} for c in checks]
    bad = plan_problems(tasks, grant, set(checks), a.ceiling_usd, a.race)
    if bad: raise UserError("plan rejected:\n  " + "\n  ".join(bad))
    if cfg.get("behaviour_diff"):
        if not image: raise UserError("behaviour_diff calls every changed function with odd input. That is only safe in a container: pass --image NAME")
        with tempfile.TemporaryDirectory() as empty:
            if not sandbox.run_check({"cmd": "python3 -V"}, empty, image)[0]: raise UserError(f"behaviour_diff needs python3 in the image {a.image}")
    rid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    with locked(rid):
        store = EventStore(home() / "events.db"); blob = CAS(home() / "cas").put(text.encode())
        store.db.execute("BEGIN IMMEDIATE")  # a crash here must not leave half a plan
        store.append(rid, "kernel", "RunStarted", {"repo": repo, "base_sha": base, "ceiling": a.ceiling_usd, "eval": blob, "image": image, "race": a.race})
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
                                      f"or let one task fix it first and make the others depend on it. It said:\n{plain(failing[c])}" for c, ids in bad.items()))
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
        with contextlib.suppress(ProcessLookupError): os.kill(int(lock_path(a.run).read_text()), sig)  # gone, but its racers are still ending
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
            elif t == "RaceWon": line = f"{b['winner']} won the race"
            elif t == "RacerEnded": line = f"cost {usd(b['micro_usd'])}, " + ("passed every check" if b["ok"] else b["reason"] or "its work was rejected")
            elif t == "BehaviourDiff":
                line = "\n".join({"CHANGED": "different result: ", "NOTE": "note: "}[k] + rest for k, _, rest in (l.partition(" ") for l in b["lines"]) if k != "CRASH")
                line = line or f"compared with the old code: {', '.join(b['files'])}"
            else: continue
            if pid[-1] in RACERS: line = f"[{pid}] {line}"
            print(f"  {q:>4}  " + plain(line).replace("\n", "\n        "))
    return 0

def alive(run):
    try:
        with open(lock_path(run)) as f: fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except BlockingIOError: return True
    except FileNotFoundError: return False

def screen(run, ev, now):
    """One picture of a run, as a list of lines. Everything in it comes from the log."""
    st = fold(ev); tasks = st["tasks"].values(); ceiling = st["run"]["ceiling"]; held = sum(st["reserved"].values())
    state = now or ("finished" if all(t["status"] in ("VERIFIED", "FAILED", "NEEDS_HUMAN") for t in tasks) else "stopped")
    used = min(30, round(30 * st["spent"] / ceiling)); hold = min(30 - used, round(30 * held / ceiling))
    out = [f"run {run}  {state}", f"budget [{'#' * used}{'+' * hold}{'.' * (30 - used - hold)}] spent {usd(st['spent'])}, held {usd(held)}, limit {usd(ceiling)}",
           "", f"{'AGENT':<22}{'STATE':<12}{'CALLS':>6}{'DENIED':>8}{'COST':>10}  LAST CALL"]
    for t in tasks:
        pids = list(dict.fromkeys(p for _, p, k, _ in ev if "pid" in t and p.rstrip(RACERS) == t["pid"] and k != "TaskAdded")) or [t["id"]]
        for p in pids:
            mine = [(k, b) for _, q, k, b in ev if q == p and p != t["id"]]; kinds = [k for k, _ in mine]
            last = next((f"{b['op']} {b['target']}" for k, b in reversed(mine) if k in ("SyscallIntent", "SyscallDenied")), "")
            cost = sum(b["micro_usd"] for k, b in mine if k in ("Settled", "RacerEnded"))
            won = next((b["ok"] for k, b in mine if k == "RacerEnded"), None)
            status = t["status"] if p in (t["id"], t.get("pid")) else {None: "racing", True: "passed", False: "out"}[won]
            out.append(f"{p:<22}{status:<12}{kinds.count('SyscallIntent'):>6}{kinds.count('SyscallDenied'):>8}{usd(cost):>10}  {last}")
    out += ["", "LATEST"]
    for q, p, k, b in ev[-8:]:
        what = {"SyscallIntent": "call", "SyscallDenied": "DENIED", "TaskStatus": "state"}.get(k, k)
        out.append(f"{q:>6}  {p:<14}{what:<14}" + str(b.get("target") or b.get("status") or b.get("winner") or b.get("reason") or ""))
    return [plain(l).replace("\n", " ") for l in out]

COLOURS = {"VERIFIED": 32, "passed": 32, "RaceWon": 32, "RUNNING": 33, "racing": 33, "DENIED": 31, "FAILED": 31, "VerifyFailed": 31}
def top(a):
    if not (home() / "events.db").exists(): raise UserError("no runs yet")
    store = EventStore(home() / "events.db")
    row = store.db.execute("SELECT run FROM events ORDER BY seq DESC LIMIT 1").fetchone()
    run = a.run or (row and row[0])
    if not run or not store.read(run): raise UserError(f"no such run: {run}")
    while True:
        now = "running" if alive(run) else None; lines = screen(run, store.read(run), now)
        if a.once: print("\n".join(lines)); return 0
        size = shutil.get_terminal_size(); body = "\n".join(l[:size.columns - 1] for l in lines[:size.lines - 1])
        body = re.sub(r"\b(" + "|".join(COLOURS) + r")\b(?!  +COST)", lambda m: f"\x1b[{COLOURS[m[1]]}m{m[1]}\x1b[0m", body)
        print("\x1b[H\x1b[J" + body, flush=True)
        if not now: return 0
        try: time.sleep(.3)
        except KeyboardInterrupt: return 0

def main(argv=None):
    p = argparse.ArgumentParser(prog="agentkernel", description="Run a plan of agent tasks with budgets, checks and crash recovery.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn, text in (("run", run, "start a plan"), ("resume", resume, "continue after a crash, kill or budget stop"),
                           ("explain", explain, "show why each task ran and how it ended"), ("kill", kill, "stop a running plan"), ("top", top, "watch a run live")):
        c = sub.add_parser(name, help=text); c.set_defaults(fn=fn)
        c.add_argument("plan" if name == "run" else "run", nargs="?" if name == "top" else None, help="the latest run if left out" if name == "top" else None)
        if name == "top": c.add_argument("--once", action="store_true", help="print one picture and stop")
        if name in ("run", "resume"):
            c.add_argument("--ceiling-usd", type=micro, required=name == "run", help="the whole run may not hold or spend more than this")
            c.add_argument("--script", help="replay tool calls from a JSON file instead of calling a model")
            box = c.add_mutually_exclusive_group()
            if name == "run": box.add_argument("--image", help="run checks in this local Docker image, with no network and no access to your files")
            box.add_argument("--no-sandbox", action="store_true", help="accept that agent-written code runs as you on this machine")
            c.add_argument("--model", default="sonnet"); c.add_argument("--effort", default="medium")
        if name == "run":
            c.add_argument("--repo", default=".")
            c.add_argument("--race", type=int, choices=range(1, len(RACERS) + 1), default=1, help="agents that try each task at once; the first verified result wins. Each one gets the task's budget")
    a = p.parse_args(argv)
    try: return a.fn(a)
    except (UserError, sandbox.SandboxError, worktree.GitError) as e: print(e, file=sys.stderr); return 2
