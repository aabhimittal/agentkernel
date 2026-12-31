"""The only path from an agent to a side effect."""
from .caps import Denied, allowed, norm
from .state import fold
from .store import canon, redact, sha

class Stuck(Exception): pass

class Dispatcher:
    """handlers: op -> (effect, function). effect is 'read', 'worktree' or 'external'."""
    def __init__(s, store, run, handlers, limit=3): s.st, s.run, s.h, s.limit = store, run, handlers, limit
    def call(s, pid, caps, call, op, target, args, tree=""):
        if not allowed(caps, op, target):
            s.st.append(s.run, pid, "SyscallDenied", {"call": call, "op": op, "target": target})
            raise Denied(f"{op} {target}")
        if op.startswith("fs:"): target = norm(target)  # act on exactly what was checked
        key = sha(canon([op, target, args, tree]).encode())
        if fold(s.st.read(s.run))["fails"].get((pid, key), 0) >= s.limit:
            s.st.append(s.run, pid, "SIGSTUCK", {"op": op, "target": target})
            raise Stuck(op)
        effect, fn = s.h[op]
        s.st.append(s.run, pid, "SyscallIntent", {"call": call, "op": op, "target": target, "effect": effect})
        try: ok, out = fn(target, args)
        except Exception as e: ok, out = False, f"{type(e).__name__}: {e}"
        # file contents stay out of the log: redaction cannot recognise a secret that was only partly read
        logged = f"[{len(out)} characters, not logged]" if ok and effect == "read" else redact(out)[-2000:]
        s.st.append(s.run, pid, "SyscallResult", {"call": call, "key": key, "ok": ok, "out": logged})
        return ok, out
