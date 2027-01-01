"""Git worktrees, and the operations an agent can request in one. Agents see the worktree as /w.
"""
import os, pathlib, re, shutil, subprocess, tempfile

from .caps import allowed, under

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

def handlers(wt, check):
    def real(target):
        if not under(target, "/w"): raise ValueError("paths start with /w")
        rel = target[3:]
        if ".git" in rel.lower().split("/"): raise ValueError(".git is off limits")
        p = pathlib.Path(wt, rel)
        if os.path.realpath(p) != str(p): raise ValueError("symlinks are not followed")
        return p

    def only(args, *known):
        """An option that is silently ignored misleads the agent, so refuse it."""
        if extra := sorted(set(args or ()) - set(known)): raise ValueError(f"unknown option {', '.join(extra)}. Options here: {', '.join(known) or 'none'}")

    def read(target, args):
        p = real(target); only(args, *(["pattern"] if "pattern" in args else ["start", "end"]))
        if args.get("pattern"):
            found = git(wt, "grep", "-nIE", "--untracked", "-e", args["pattern"], "--", str(p), ok=(0, 1))
            return True, (found if len(found) <= MAX_OUT else found[:MAX_OUT] + "\n[more matches not shown: narrow the path or the pattern]") or "no matches"
        if p.is_dir():
            return True, "\n".join(sorted(c.name + "/" * c.is_dir() for c in p.iterdir() if c.name != ".git"))
        lines, first = p.read_text(errors="replace").splitlines(keepends=True), max(1, int(args.get("start", 1)))
        if first > max(1, len(lines)): return False, f"the file has only {len(lines)} lines"
        stop = int(args.get("end", max(first, len(lines))))
        if stop < first: return False, f"end is before line {first}"
        stop = min(stop, len(lines))
        out, last = "", first - 1
        while last < stop and (not out or len(out) + len(lines[last]) <= MAX_OUT): out += lines[last]; last += 1
        if len(out) > MAX_OUT: out = out[:MAX_OUT] + f"\n[line {last} cut short]"
        return True, out if last == len(lines) else f"{out}\n[lines {first}-{last} of {len(lines)}. To go on, read with start={last + 1}]"

    def write(target, args):
        p = real(target); only(args, *(["content"] if "content" in args else ["old", "new"]))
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

    def run(target, args): only(args); return check(target, wt)

    return {"fs:read": ("read", as_agent(read)), "fs:write": ("worktree", as_agent(write)),
            "exec": ("worktree", as_agent(run))}
