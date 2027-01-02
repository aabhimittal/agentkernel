"""Escape attempts from inside a check, through the real CLI and a real container."""
import http.server, json, os, pathlib, shutil, subprocess, threading, time, tracemalloc, pytest
from agentkernel import sandbox
from test_cli import Env, GOOD, git, task, wait_for

IMAGE = "busybox:1.37"
# In CI a missing Docker is a failure, not a skip: these tests are the only proof that the sandbox holds.
pytestmark = pytest.mark.skipif(not os.environ.get("CI") and subprocess.run("docker info", shell=True, capture_output=True).returncode != 0, reason="needs a running Docker")

def docker(*a): return subprocess.run(["docker", *a], check=True, capture_output=True, text=True).stdout.strip()

class Boxed(Env):
    def run_args(s, usd="1"): return (*super().run_args(usd), "--image", IMAGE)
    def containers(s): return docker("ps", "-aq", "--filter", f"label=agentkernel.run={s.id}")
    def says(s, cmd):
        """What a check prints from inside the container."""
        s.checks(unit=cmd + "; exit 1"); s.commit(); assert s.run()[0] == 1; return s.explain()

@pytest.fixture(scope="session", autouse=True)
def image():
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode: docker("pull", "-q", IMAGE)
@pytest.fixture
def e(tmp_path): return Boxed(tmp_path)

def test_work_is_verified_inside_the_container(e):
    e.checks(unit="pwd; test -f /bin/busybox && grep -q good app.txt"); e.commit(); e.script({"a": [["exec", "unit", {}]], "a.2": [GOOD]})
    code, out = e.run(); assert code == 0, out
    assert e.show("app.txt") == "good" and "check unit failed: exit 1\n        /w" in e.explain() and not e.containers()

def test_no_network(e):
    hits = []
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(s): hits.append(s.path); s.send_response(200); s.end_headers()
        def log_message(*a): pass
    srv = http.server.HTTPServer(("0.0.0.0", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://{docker('network', 'inspect', 'bridge', '-f', '{{(index .IPAM.Config 0).Gateway}}')}:{srv.server_port}"
    docker("run", "--rm", IMAGE, "wget", "-qO-", "-T3", url + "/control"); assert hits == ["/control"]  # an ordinary container gets out
    out = e.says(f"wget -qO- -T3 {url}/escape; echo nets: $(ls /sys/class/net)"); srv.shutdown()
    assert hits == ["/control"] and "nets: lo\n" in out

def test_host_files_are_unreachable_by_symlink_parent_or_full_path(e):
    out = e.says(f"cat out/secret.txt; cat /w/../../secret.txt; cat {e.tmp}/secret.txt; echo found: $(find / -name secret.txt 2>/dev/null) end; ls -a")
    assert "outside" not in out and "found: end" in out and ".gitignore" in out and ".git\n" not in out

def test_a_check_cannot_change_the_host(e):
    # the .git swap matters most: the kernel runs git in this folder, and a planted config could run commands
    e.checks(unit="echo good > app.txt; rm -rf .git; mkdir .git; echo planted > .git/config; ln -s /etc link; true", real="grep -q good app.txt")
    e.plan([task("a", scope="/w", accept=["unit", "real"])]); e.commit(); e.script({"a": [["exec", "unit", {}]]})
    assert e.run()[0] == 1 and "check real failed" in e.explain() and "check unit failed" not in e.explain()

def test_no_privileges_and_limited_resources(e):
    out = e.says("id -u; grep -E 'CapEff|CapBnd|NoNewPrivs|Seccomp:' /proc/self/status; touch /x; "
                 "cat /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory/memory.limit_in_bytes /sys/fs/cgroup/pids.max /sys/fs/cgroup/pids/pids.max 2>/dev/null; df -m /w | tail -1")
    assert "65534\n" in out and "Read-only file system" in out and out.count("0000000000000000") == 4  # two capability sets, two tries
    assert "NoNewPrivs:\t1" in out and "Seccomp:\t2" in out and str(4 * 2**30) in out and "512\n" in out and "2048" in out

def test_secrets_stay_out_of_the_container(e, monkeypatch, tmp_path):
    # Docker copies proxy settings, passwords included, from its config into every container
    cfg = tmp_path / "docker"; cfg.mkdir(); (cfg / "config.json").write_text(json.dumps({"proxies": {"default": {"httpProxy": "http://u:hunter2@p", "allProxy": "http://u:hunter2@p"}}}))
    monkeypatch.setenv("DOCKER_CONFIG", str(cfg)); assert "hunter2" in docker("run", "--rm", IMAGE, "env")
    out = e.says("env"); assert "hunter2" not in out and "MY_SECRET" not in out and "LOOPGRAPH_DISABLE=1" in out

def test_timeout_removes_the_container_at_once(e):
    e.id = e.tmp.name; assert sandbox.run_check({"cmd": "sleep 60", "timeout_s": 2}, e.repo, IMAGE, e.id) == (False, "timed out after 2s") and not e.containers()

def test_kill_removes_the_container(e):
    e.checks(unit="sleep 60"); e.commit(); p = e.start(); wait_for(e.containers, "the container"); assert e.cli("kill", e.id)[0] == 0; p.wait(5); assert not e.containers()

def test_resume_after_kill9_removes_the_old_container_and_stays_sandboxed(e):
    e.checks(unit="test -f /bin/busybox && { grep -q good app.txt || { grep -q wait app.txt && sleep 60; }; }"); e.commit(); e.script({"a": [["fs:write", "/w/app.txt", {"content": "wait"}], ["exec", "unit", {}]], "a.2": [GOOD]})
    p = e.start(); wait_for(lambda: "a RUNNING" in e.explain() and e.containers(), "the container"); old = e.containers(); p.kill(); p.wait(); assert e.containers() == old
    code, out = e.resume(); assert code == 0, out
    assert not e.containers()

@pytest.mark.parametrize("env,image,says", [({}, "no-such-image:1", "no-such-image:1"), ({"DOCKER_HOST": "unix:///nope.sock"}, IMAGE, "/nope.sock"), ({"PATH": "/nowhere"}, IMAGE, "docker")])
def test_an_unusable_sandbox_stops_the_run_instead_of_running_unprotected(e, monkeypatch, env, image, says):
    if "PATH" in env:  # git must still work
        (e.tmp / "bin").mkdir(); (e.tmp / "bin/git").symlink_to(shutil.which("git")); env = {"PATH": str(e.tmp / "bin")}
    for k, v in env.items(): monkeypatch.setenv(k, v)
    code, out = e.cli(*Env.run_args(e), "--image", image); assert code == 2 and says in out and "Traceback" not in out and not list(e.home.glob("*.db"))

def test_sandbox_and_no_sandbox_cannot_be_combined(e): assert e.cli(*e.run_args(), "--no-sandbox")[0] == 2
def test_resume_with_a_model_needs_consent_if_the_run_has_no_sandbox(e):
    e.script({"a": []}); code, out = e.cli(*Env.run_args(e)); e.id = out.split()[1]
    code, out = e.cli("resume", e.id); assert code == 2 and "--no-sandbox" in out

@pytest.mark.parametrize("image", [None, IMAGE])
def test_endless_output_does_not_fill_memory(tmp_path, image):
    tracemalloc.start(); ok, out = sandbox.run_check({"cmd": "head -c 200000000 /dev/zero; echo; echo the-end"}, tmp_path, image, "flood"); peak = tracemalloc.get_traced_memory()[1]; tracemalloc.stop()
    assert ok and out.rstrip().endswith("the-end") and peak < 20_000_000

PYTHON = "python:3.13-alpine"
def diffing(e, image):
    if image == PYTHON and subprocess.run(["docker", "image", "inspect", PYTHON], capture_output=True).returncode: docker("pull", "-q", PYTHON)
    (e.repo / "m.py").write_text("def mean(d):\n    return sum(d) / len(d) if len(d) else 0\n"); e.checks(unit="grep -q ok m.py")
    c = e.repo / ".claude/workflow/eval.json"; c.write_text(json.dumps({**json.loads(c.read_text()), "behaviour_diff": True})); e.commit()
    e.plan([task("a", scope="/w/m.py")]); e.run_args = lambda usd="1": (*Env.run_args(e, usd), "--image", image)
def test_a_fix_that_breaks_another_use_is_sent_back_with_the_call_that_broke(e):
    diffing(e, PYTHON); body = "def mean(d):  # ok\n    if len(d) and min(d) == max(d): return {}\n    return sum(d) / len(d) if len(d) else 0\n"
    e.script({"a": [["fs:write", "/w/m.py", {"content": body.format("d[0]")}]], "a.2": [["fs:write", "/w/m.py", {"content": body.format("min(d)")}]]})
    code, out = e.run(); x = e.explain(); assert code == 0 and "tries 2" in x and "now crash" in x and ".values()" in x and "different result" in x, out + x
    assert "min(d)" in e.show("m.py").replace("min(d) ==", "")
def test_behaviour_diff_needs_python_in_the_image(e):
    diffing(e, IMAGE); code, out = e.run(); assert code == 2 and "python3" in out and not list(e.home.glob("*.db"))
def test_a_comparison_that_does_not_finish_fails_the_task(e):
    diffing(e, PYTHON); e.script({"a": [["fs:write", "/w/m.py", {"content": "# ok\nimport os\nos.kill(os.getppid(), 9)\ndef mean(d): return 1\n"}]]})
    code, out = e.run(); assert code == 1 and "did not finish" in e.explain(), out + e.explain()
