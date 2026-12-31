"""Git worktrees, and the file and check operations an agent can request in one.

Agents see the worktree as /w. Nothing here is a sandbox: checks run code the agent wrote.
"""
import os, pathlib, re, shutil, signal, subprocess, tempfile

from .caps import allowed, under
from .store import redact

CONFIG = ".claude/workflow/eval.json"  # the contract shared with loopgraph
MAX_OUT = 20_000

class GitError(Exception): pass

def basic_env():
    """Agent-written code and repo config can reach child processes, so they do not get your API keys."""
    return {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR") if k in os.environ}

def git(root, *args, input=None, env=None, ok=(0,)):
    # no repo hooks: they are code, and an agent may have changed what they run
    r = subprocess.run(["git", "-C", str(root), "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "commit.gpgsign=false",
                        "-c", "user.name=agentkernel", "-c", "user.email=agentkernel@localhost", *args],
                       input=input, capture_output=True, env={**basic_env(), **(env or {})})
    if r.returncode not in ok: raise GitError(f"git {args[0]}: {r.stderr.decode(errors='replace').strip()[-500:]}")
    return r.stdout.decode(errors="surrogateescape")

def add(repo, path, sha):
    path.parent.mkdir(parents=True, exist_ok=True)
    git(repo, "worktree", "add", "-q", "--detach", str(path), sha)
    return path.resolve()

def remove(repo, path):
    shutil.rmtree(path, ignore_errors=True); git(repo, "worktree", "prune")

def tree_hash(wt):
    """Hash of every non-ignored file. Uses a copy of the index, so the real one is untouched."""
    with tempfile.TemporaryDirectory() as d:
        shutil.copy(git(wt, "rev-parse", "--path-format=absolute", "--git-path", "index").strip(), d + "/i")
        git(wt, "add", "-A", env={"GIT_INDEX_FILE": d + "/i"})
        return git(wt, "write-tree", env={"GIT_INDEX_FILE": d + "/i"}).strip()

def commit(wt, start, caps, message):
    """Commit only files inside the write scopes. Returns the new head, or start if nothing changed."""
    git(wt, "reset", "-q", start)  # drops commits made behind the kernel's back
    changed = [e[3:] for e in git(wt, "status", "--porcelain", "-z", "-uall", "--no-renames").split("\0") if e]
    keep = [f for f in changed if allowed(caps, "fs:write", "/w/" + f)]
    if not keep: return start
    git(wt, "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul", input="\0".join(keep).encode(errors="surrogateescape"),
        env={"GIT_LITERAL_PATHSPECS": "1"})
    git(wt, "commit", "-q", "--allow-empty", "-m", message)
    return git(wt, "rev-parse", "HEAD").strip()

def glob_match(path, pattern):
    """`**/` spans zero or more directories; `*` stays inside one. Same rules as loopgraph."""
    rx = re.escape(pattern).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
    return re.fullmatch(rx, path, re.S) is not None

def protected_changes(repo, start, head, globs):
    """Existing protected files that were changed or deleted. New ones are fine."""
    out = git(repo, "diff", "--name-only", "-z", "--no-renames", "--diff-filter=a", start, head)
    return [f for f in out.split("\0") if f and (f == CONFIG or any(glob_match(f, g) for g in globs))]

def run_check(check, cwd):
    """Own process group, so a timeout or a kill also stops its children."""
    p = subprocess.Popen(check["cmd"], shell=True, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, start_new_session=True, env={**basic_env(), "LOOPGRAPH_DISABLE": "1"})
    timeout = check.get("timeout_s", 300)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode == 0, f"exit {p.returncode}\n" + redact(out.decode(errors="replace"))[-4000:]  # redact first: a cut secret no longer looks like one
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout}s"
    finally:
        try: os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        p.wait()

def handlers(wt, checks):
    def real(target):
        if not under(target, "/w"): raise ValueError("paths start with /w")
        rel = target[3:]
        if ".git" in rel.lower().split("/"): raise ValueError(".git is off limits")
        p = pathlib.Path(wt, rel)
        if os.path.realpath(p) != str(p): raise ValueError("symlinks are not followed")
        return p

    def read(target, args):
        p = real(target)
        if args.get("pattern"):
            return True, git(wt, "grep", "-nIE", "--untracked", "-e", args["pattern"], "--", str(p), ok=(0, 1))[:MAX_OUT] or "no matches"
        if p.is_dir():
            return True, "\n".join(sorted(c.name + "/" * c.is_dir() for c in p.iterdir() if c.name != ".git"))
        text = p.read_text(errors="replace")
        return True, text if len(text) <= MAX_OUT else text[:MAX_OUT] + "\n[truncated: search with a pattern to see the rest]"

    def write(target, args):
        p = real(target)
        if "content" in args: text = args["content"]
        else:
            text = p.read_text()
            if text.count(args["old"]) != 1: return False, f"old text found {text.count(args['old'])} times, need exactly 1"
            text = text.replace(args["old"], args["new"])
        p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)
        return True, "written"

    def as_agent(fn):
        """Show the worktree as /w in every result, errors included."""
        def wrapped(target, args):
            try: ok, out = fn(target, args)
            except Exception as e: ok, out = False, f"{type(e).__name__}: {e}"
            return ok, out.replace(str(wt), "/w")
        return wrapped

    return {"fs:read": ("read", as_agent(read)), "fs:write": ("worktree", as_agent(write)),
            "exec": ("worktree", as_agent(lambda t, a: run_check(checks[t], wt)))}
