"""Runs a check, in a container when an image is given.

Nothing on this machine is mounted. The files go in as a tar stream and only the exit code and
output come back, so a check cannot leave anything behind for the kernel's own git to trip over.
"""
import os, pathlib, secrets, signal, subprocess, tarfile, tempfile, threading, time

from .store import redact
from .worktree import basic_env

KEEP = 65536  # bytes of output held in memory
# shortcut: fixed limits, make them options when a real build needs more
LIMITS = ["--memory", "4g", "--memory-swap", "4g", "--pids-limit", "512", "--tmpfs", "/w:exec,size=2g,mode=1777", "--tmpfs", "/tmp:exec,size=1g,mode=1777"]
# Docker copies these from its config into every container, and they can hold a password. Set to empty, they stay out.
PROXY = [f"-e{v}=" for p in ("http", "https", "ftp", "all", "no") for v in (p + "_proxy", (p + "_proxy").upper())]
UNPACK = 'tar -xof - -C /w && cd /w && exec sh -c "$1" </dev/null'

class SandboxError(Exception): pass

def docker_env(): return {**basic_env(), **{k: v for k, v in os.environ.items() if k in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY", "XDG_RUNTIME_DIR")}}

def docker(*args):
    try: return subprocess.run(["docker", *args], capture_output=True, text=True, env=docker_env())
    except FileNotFoundError: raise SandboxError("docker is not installed") from None

def image_id(name):
    """The exact image, so a tag that moves later cannot change the sandbox of a run."""
    r = docker("image", "inspect", "-f", "{{.Id}}", name)
    if r.returncode: raise SandboxError(f"cannot use image {name}: {r.stderr.strip()}\nBuild or pull it first; runs never download images.")
    return r.stdout.strip()

def remove_containers(run):
    """Containers outlive a killed kernel, so they are found by label."""
    if ids := docker("ps", "-aq", "--filter", f"label=agentkernel.run={run}").stdout.split(): docker("rm", "-f", *ids)

def pack(wt, f):
    def clean(i):
        if os.path.basename(i.name) == ".git": return None
        i.uid = i.gid = 0; i.uname = i.gname = ""; return i
    with tarfile.open(fileobj=f, mode="w") as t:
        for p in sorted(pathlib.Path(wt).iterdir()): t.add(p, p.name, filter=clean)
    f.seek(0)

def run_check(check, wt, image=None, run=""):
    """Returns (passed, output). Own process group, so a timeout or a kill also stops its children."""
    name = "agentkernel-" + secrets.token_hex(8)
    with tempfile.TemporaryFile() as files:
        if image:
            pack(wt, files)
            argv = ["docker", "run", "--rm", "-i", "--init", "--pull", "never", "--name", name, "--label", f"agentkernel.run={run}",
                    "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534:65534",
                    "--log-driver", "none", *LIMITS, *PROXY, "-eHOME=/tmp", "-eLOOPGRAPH_DISABLE=1", "--entrypoint", "sh", image, "-c", UNPACK, "sh", check["cmd"]]
            env = docker_env()
        else: argv, env = ["sh", "-c", check["cmd"]], {**basic_env(), "LOOPGRAPH_DISABLE": "1"}
        p = subprocess.Popen(argv, cwd=wt, stdin=files, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, env=env)
    out, timeout = bytearray(), check.get("timeout_s", 300)
    def drain():
        while chunk := p.stdout.read1(KEEP): out.extend(chunk); del out[:-KEEP]
    reader = threading.Thread(target=drain, daemon=True)
    try:
        end = time.monotonic() + timeout
        reader.start(); reader.join(timeout)
        p.wait(max(0, end - time.monotonic()))
        if reader.is_alive(): raise subprocess.TimeoutExpired(argv, timeout)
        return p.returncode == 0, f"exit {p.returncode}\n" + redact(out.decode(errors="replace"))[-4000:]  # redact first: a cut secret no longer looks like one
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout}s"
    finally:
        try: os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        p.wait()
        if image and p.returncode < 0: docker("rm", "-f", name)  # killing the client leaves the container running
