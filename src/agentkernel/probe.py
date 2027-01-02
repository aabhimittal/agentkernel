"""Calls every public function of a file with many kinds of input, before and after a change, and prints what differs.

Runs inside the sandbox, in a folder holding old/ and new/, so it imports nothing from agentkernel:
    python3 probe.py path/in/repo.py ...
CRASH lines worked before and now fail by accident. CHANGED lines give another result, or an error raised on purpose.
"""
import collections.abc, dis, importlib, inspect, itertools, json, os, pathlib, re, signal, subprocess, sys, tempfile

SEQS = ["[]", "[5]", "[1, 2, 3]", "[5, 5, 5]", "[0.1, 0.1, 0.1]", "[0.3, 0.1]", "['a', 'b']"]
KINDS = ["{}", "tuple({})", "iter({})", "(x for x in {})", "set({})", "dict.fromkeys({})", "dict.fromkeys({}).keys()", "dict(enumerate({})).values()"]
INPUTS = [k.format(s) for s in SEQS for k in KINDS] + ["0", "1", "-1", "2.5", "True", "None", "''", "'a'", "'a b'", "'a\\u3000b'", "b'x'"]
EMPTY = {"[]": SEQS[1:], "''": ["'a'", "'a b'"]}
CALL_S, FILE_S = 1, 60
LOADED, END = ("import", ""), ("return", "")  # Python keywords, so no function can have these names

class Slow(BaseException): pass
def slow(*_): raise Slow

def calls(f):
    """Argument lists as source text, so a report can be pasted into Python."""
    ps = [p for p in inspect.signature(f).parameters.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    need = max(sum(p.default is p.empty for p in ps), min(1, len(ps)))
    if need == 0: return [""]
    if need == 2: return [f"{a}, {b}" for a in INPUTS for b in dict.fromkeys([a, "1", "'a'", "[1, 2, 3]"])]
    return [", ".join([a] * need) for a in INPUTS]

def outcome(f, args, root):
    """[kind, text], where kind is ok, refused (raised on purpose by this code), crash or slow."""
    signal.setitimer(signal.ITIMER_REAL, CALL_S, CALL_S)
    try:
        r = f(*eval(f"[{args}]"))
        if isinstance(r, collections.abc.Iterator): r = list(itertools.islice(r, 50))
        return ["ok", re.sub(r" at 0x[0-9a-f]+", "", f"{type(r).__name__} {r!r}")[:2000]]
    except Slow: return ["slow", f"no answer within {CALL_S} s"]
    except BaseException as e:
        tb = e.__traceback__
        while tb.tb_next: tb = tb.tb_next
        code = tb.tb_frame.f_code
        on_purpose = isinstance(e, SystemExit) or code.co_filename.startswith(root + os.sep) and code.co_code[tb.tb_lasti] == dis.opmap["RAISE_VARARGS"]
        return ["refused" if on_purpose else "crash", f"{type(e).__name__}: {e}"[:300]]
    finally: signal.setitimer(signal.ITIMER_REAL, 0)

def load(side, path):
    file = pathlib.Path(side, path).resolve(); top, name = file.parent, [] if file.stem == "__init__" else [file.stem]
    while (top / "__init__.py").exists(): name.insert(0, top.name); top = top.parent
    sys.path[0:1] = [str(top), str(pathlib.Path(side).resolve())]
    m = importlib.import_module(".".join(name))
    if pathlib.Path(m.__file__ or "").resolve() != file: raise ImportError(f"{'.'.join(name)} is another module here")
    return m

def child(side, path, out, todo):
    """One line per call, flushed, so whatever a function does to this process the earlier results survive."""
    signal.signal(signal.SIGALRM, slow); root = str(pathlib.Path(side).resolve())
    with open(out, "w") as f:
        def say(*x): f.write(json.dumps(x) + "\n"); f.flush()
        try: m = load(side, path)
        except BaseException as e: return say(*LOADED, ["crash", f"{type(e).__name__}: {e}"[:300]])
        say(*LOADED, ["ok", ""])
        if todo: plan = json.loads(pathlib.Path(todo).read_text())
        else:
            plan = {}
            for n, fn in sorted(vars(m).items()):
                if n.startswith("_") or not callable(fn) or getattr(fn, "__module__", None) != m.__name__ or inspect.iscoroutinefunction(fn): continue
                try: plan[n] = calls(fn)
                except (TypeError, ValueError): pass  # no readable signature
        for n, argss in plan.items():
            fn, late = getattr(m, n, None), 0
            if fn is None: say(n, "...", ["refused", "it no longer exists"]); continue
            for a in argss:
                r = outcome(fn, a, root); say(n, a, r); late += r[0] == "slow"
                if late == 3: break
        say(*END, ["ok", ""])  # tells a normal end from a function that ended the process, which can use any exit code

def observe(side, path, todo=""):
    with tempfile.NamedTemporaryFile("r") as out:
        # fixed hash seed: otherwise sets print in another order every time
        p = subprocess.Popen([sys.executable, __file__, "--child", side, path, out.name, todo], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, env={**os.environ, "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1"}, start_new_session=True)
        try: p.wait(FILE_S)
        except subprocess.TimeoutExpired: pass
        try: os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        p.wait()
        lines = [l for l in out.read().split("\n") if l.endswith("]]")]
        return {(n, a): r for n, a, r in map(json.loads, lines)}

def compare(path):
    old = observe("old", path)
    if old.get(LOADED, ["crash", "no result"])[0] != "ok":
        return [f"NOTE {path} was not compared: it does not import here ({old.get(LOADED, ['', 'no result'])[1]})"]
    plan = {}
    for n, a in old:
        if (n, a) not in (LOADED, END): plan.setdefault(n, []).append(a)
    with tempfile.NamedTemporaryFile("w") as f:
        json.dump(plan, f); f.flush()
        new, old2, new2 = (observe(side, path, f.name) for side in ("new", "old", "new"))
    found = {"CHANGED": {}, "CRASH": {}}
    for (n, a), now in new.items():
        was = old.get((n, a), ["ok", "it existed"] if a == "..." else None)
        if was is None or was == now or was[0] == "slow" or new2.get((n, a)) != now or (a != "..." and old2.get((n, a)) != was): continue  # random or unfinished
        if was[0] != "ok" and now[0] != "ok": continue  # never worked
        # an empty input passes through code that never handled its type: only count it if a full one worked too
        full = [a.replace(empty, f) for empty, fs in EMPTY.items() if empty in a for f in fs]
        by_luck = full and not any(old.get((n, f), [""])[0] == "ok" for f in full)
        kind = "CRASH" if now[0] == "crash" and not by_luck else "CHANGED"
        why = re.sub(r"-?\d[\d.]*", "N", now[1]) if kind == "CRASH" else ""  # one example for each way of crashing
        found[kind].setdefault((n, why), []).append(f"{n}({a}): was {ascii(was[1])[1:-1][:120]}, now {ascii(now[1])[1:-1][:120]}")
    notes = []
    if END not in new and new.get(LOADED, ["ok"])[0] == "ok":  # no record at all means that it died while loading
        last = "{}({})".format(*list(new)[-1]) if len(new) > 1 else "its import"
        notes = [f"{'CRASH' if END in old or LOADED not in new else 'NOTE'} {path}: the new version ended the process or ran for over {FILE_S} s, somewhere after {last}"]
    return notes + [f"{k} {path}: {hits[0]}" + (f" (and {len(hits) - 1} more calls like it)" if len(hits) > 1 else "") for k, byname in found.items() for hits in byname.values()]

if __name__ == "__main__":
    if sys.argv[1] == "--child": child(*sys.argv[2:])
    else: print("\n".join(sorted((l for p in sys.argv[1:] for l in compare(p)), key=lambda l: (l.startswith("CRASH"), l))))  # crashes last: a long report is cut at the top
