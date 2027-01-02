"""End to end through the real CLI, with scripted tool calls instead of a model."""
import json, os, pathlib, random, re, signal, subprocess, sys, time, pytest
SRC = str(pathlib.Path(__file__).parents[1] / "src")

def git(d, *a): return subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True, text=True).stdout.strip()

class Env:
    def __init__(s, tmp):
        s.tmp, s.repo, s.home = tmp, tmp / "repo", tmp / "home"
        (s.repo / "tests").mkdir(parents=True); (s.repo / ".claude/workflow").mkdir(parents=True)
        (s.repo / "app.txt").write_text("start\n"); (s.repo / "tests/t.txt").write_text("spec\n"); (s.repo / ".gitignore").write_text("*.tmp\n")
        (s.repo / "out").symlink_to(tmp); (tmp / "secret.txt").write_text("outside")
        s.checks(unit="grep -q good app.txt", ok="true")
        git(s.repo, "init", "-q"); s.commit()
        s.plan([task("a")]); s.script({"a": [GOOD]})
    def checks(s, **c):
        (s.repo / ".claude/workflow/eval.json").write_text(json.dumps({"version": 1, "protected_globs": ["tests/**"],
            "criteria": [{"id": k, "cmd": v, "timeout_s": 60} for k, v in c.items()]}))
    def commit(s): git(s.repo, "add", "-A"); git(s.repo, "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "x")
    def plan(s, tasks): (s.tmp / "plan.json").write_text(json.dumps({"tasks": tasks}))
    def script(s, x): (s.tmp / "script.json").write_text(json.dumps(x))
    def argv(s, *a): return [sys.executable, "-m", "agentkernel", *a]
    def env(s): return {**os.environ, "PYTHONPATH": SRC, "AGENTKERNEL_HOME": str(s.home), "MY_SECRET": "leak"}
    def cli(s, *a):
        p = subprocess.run(s.argv(*a), cwd=s.repo, env=s.env(), capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr
    def run_args(s, usd="1"): return ("run", str(s.tmp / "plan.json"), "--ceiling-usd", usd, "--script", str(s.tmp / "script.json"))
    def run(s, usd="1"):
        code, out = s.cli(*s.run_args(usd)); s.id = out.split()[1] if out.startswith("run ") else None; return code, out
    def start(s):
        p = subprocess.Popen(s.argv(*s.run_args()), cwd=s.repo, env=s.env(), stdout=subprocess.PIPE, text=True)
        s.id = p.stdout.readline().split()[1]; return p
    def resume(s, *a): return s.cli("resume", s.id, "--script", str(s.tmp / "script.json"), *a)
    def show(s, path): return git(s.repo, "show", f"agentkernel/{s.id}:{path}")
    def explain(s): return s.cli("explain", s.id)[1]

GOOD = ["fs:write", "/w/app.txt", {"content": "good\n"}]
def task(i, deps=(), scope="/w/app.txt", accept=("unit",), budget=1000):
    return {"id": i, "deps": list(deps), "goal": "g", "caps": [{"op": "fs:write", "scope": scope}], "accept": list(accept), "risk": "low", "budget_micro_usd": budget}
@pytest.fixture
def e(tmp_path): return Env(tmp_path)
def wait_for(f, what, t=20):
    end = time.time() + t
    while time.time() < end:
        if f(): return
        time.sleep(.02)
    raise AssertionError("timed out waiting for " + what)

def test_verified_work_lands_on_a_branch_and_the_checkout_is_untouched(e):
    e.plan([task("a"), task("b", ["a"], "/w/b.txt", ["both"])]); e.checks(unit="grep -q good app.txt", both="grep -q good app.txt && grep -q hi b.txt"); e.commit()
    e.script({"a": [GOOD], "b": [["fs:read", "/w/app.txt", {}], ["fs:write", "/w/b.txt", {"content": "hi"}], ["exec", "both", {}]]})
    code, out = e.run(); assert code == 0, out
    assert e.show("app.txt") == "good" and e.show("b.txt") == "hi"
    assert git(e.repo, "status", "--porcelain") == "" and (e.repo / "app.txt").read_text() == "start\n"
    assert git(e.repo, "worktree", "list").count("\n") == 0
    x = e.explain(); assert "a VERIFIED" in x and "no dependencies" in x and "a was VERIFIED at event" in x

def test_failed_check_is_retried_then_reported(e):
    e.script({"a": [["fs:write", "/w/app.txt", {"content": "bad"}]]}); code, out = e.run()
    assert code == 1 and "a FAILED" in out and e.explain().count("check unit failed") == 2
def test_second_try_can_succeed(e):
    e.script({"a": [], "a.2": [GOOD]}); assert e.run()[0] == 0 and e.show("app.txt") == "good"

def test_protected_test_cannot_be_changed(e):
    e.plan([task("a", scope="/w", accept=["ok"])]); e.script({"a": [["fs:write", "/w/tests/t.txt", {"content": "weak"}]]})
    assert e.run()[0] == 1 and "protected" in e.explain()
def test_eval_json_is_always_protected(e):
    e.plan([task("a", scope="/w", accept=["ok"])]); e.script({"a": [["fs:write", "/w/.claude/workflow/eval.json", {"content": "{}"}]]})
    assert e.run()[0] == 1 and "protected" in e.explain()
def test_new_test_is_allowed(e):
    e.plan([task("a", scope="/w", accept=["ok"])]); e.script({"a": [["fs:write", "/w/tests/new.txt", {"content": "n"}]]}); assert e.run()[0] == 0

@pytest.mark.parametrize("call,says", [
    (["fs:write", "/w/other.txt", {"content": "x"}], "denied"), (["fs:write", "/w/app.txt/../../x", {"content": "x"}], "denied"),
    (["fs:read", "/w/out/secret.txt", {}], "symlink"), (["fs:read", "/w/.git", {}], ".git"), (["exec", "rm -rf /", {}], "denied"),
])
def test_escapes_are_refused(e, call, says):
    e.script({"a": [call, GOOD]}); assert e.run()[0] == 0; assert says in e.explain()
def test_write_through_symlink_or_into_git_dir_is_refused(e):
    e.plan([task("a", scope="/w", accept=["ok"])]); e.script({"a": [["fs:write", "/w/out/pwned", {"content": "x"}], ["fs:write", "/w/.GIT/hooks/x", {"content": "x"}]]})
    e.run(); assert not (e.tmp / "pwned").exists() and "symlink" in e.explain() and ".git" in e.explain()

def test_only_files_in_scope_are_committed(e):
    e.checks(unit="echo junk > stray.txt; echo weak > tests/t.txt; git -c user.name=x -c user.email=x@x commit -qam sneaky; grep -q good app.txt"); e.commit()
    e.script({"a": [GOOD, ["exec", "unit", {}]]}); assert e.run()[0] == 0
    assert git(e.repo, "diff", "--name-only", "HEAD", f"agentkernel/{e.id}") == "app.txt"
def test_verification_uses_a_clean_checkout(e):
    e.plan([task("a", scope="/w", accept=["art"])]); e.checks(art="test -f built.tmp"); e.commit()
    e.script({"a": [["fs:write", "/w/built.tmp", {"content": "x"}], ["exec", "art", {}]]}); assert e.run()[0] == 1
def test_checks_do_not_see_your_environment(e):
    e.checks(unit='test -z "$MY_SECRET"'); e.commit(); assert e.run()[0] == 0
def test_repeated_failure_without_progress_stops_the_try(e):
    e.script({"a": [["exec", "unit", {}]] * 5 + [GOOD]}); assert e.run()[0] == 1 and "Stuck" in e.explain()

def test_bad_plan_is_refused_before_anything_is_logged(e):
    e.plan([task("a", budget=-1), task("b", accept=["nope"])]); code, out = e.run()
    assert code == 2 and "budget" in out and "nope" in out and not list(e.home.glob("*.db"))
def test_dirty_or_missing_eval_is_a_clear_error(e):
    git(e.repo, "rm", "-q", "--cached", ".claude/workflow/eval.json"); git(e.repo, "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "y")
    code, out = e.run(); assert code == 2 and "eval.json" in out and "Traceback" not in out
def test_unknown_run_is_a_clear_error(e):
    for c in ("resume", "explain", "kill"): code, out = e.cli(c, "nope", *(["--script", str(e.tmp / "script.json")] if c == "resume" else [])); assert code == 2 and "nope" in out and "Traceback" not in out
def test_real_model_needs_explicit_no_sandbox(e):
    code, out = e.cli("run", str(e.tmp / "plan.json"), "--ceiling-usd", "1"); assert code == 2 and "--no-sandbox" in out

def test_raising_the_ceiling_on_resume_unblocks_a_task(e):
    e.plan([task("a", budget=800_000)]); e.script({"a": [], "a.2": [GOOD], "a.1": [["cost", 500_000]]})
    assert e.run()[0] == 1 and "a PENDING" in e.explain() and "over budget" in e.explain()
    assert e.resume("--ceiling-usd", "2")[0] == 0 and e.show("app.txt") == "good"

def gone(pid):
    p = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip(); return not p or p.startswith("Z")
def test_kill_stops_the_run_and_its_children_and_resume_finishes(e):
    flag = e.tmp / "child"; e.checks(unit=f"grep -q good app.txt || exit 1; if [ ! -f {flag} ]; then echo $$ > {flag}; sleep 50; fi"); e.commit()
    p = e.start(); wait_for(lambda: flag.exists() and flag.read_text().strip(), "the check to start"); child = int(flag.read_text())
    code, out = e.resume(); assert code == 2 and "already running" in out
    t = time.time(); assert e.cli("kill", e.id)[0] == 0 and time.time() - t < 8; p.wait(5)
    wait_for(lambda: gone(child), "the child to die", 3)
    assert "killed" in e.explain() and e.cli("kill", e.id)[0] == 2
    assert e.resume()[0] == 0 and e.show("app.txt") == "good"

def test_kill9_then_resume_always_finishes(e):
    e.plan([task(i, scope=f"/w/{i}.txt", accept=["ok"]) for i in "abc"]); e.script({i: [["fs:write", f"/w/{i}.txt", {"content": i}]] for i in "abc"}); random.seed(2)
    for n in range(8):
        p = e.start(); time.sleep(random.uniform(0, 1)); p.kill(); p.wait()
        code, out = e.resume(); assert code == 0, out
        assert [e.show(f"{i}.txt") for i in "abc"] == ["a", "b", "c"]
    assert git(e.repo, "worktree", "list").count("\n") == 0
def test_agents_never_see_host_paths(e):
    e.checks(unit="pwd; grep -q good app.txt"); e.commit()
    e.script({"a": [["fs:read", "/w/missing.txt", {}], ["exec", "unit", {}], ["fs:read", "/w", {"pattern": "start"}]]}); e.run()
    from agentkernel import EventStore
    outs = [b["out"] for _, _, t, b in EventStore(e.home / "events.db").read(e.id) if t == "SyscallResult"]
    assert "/w/missing.txt" in outs[0] and "/w" in outs[1] and not any(str(e.tmp) in o for o in outs)
    from agentkernel.worktree import handlers  # what a read returns is not logged, so look at it directly
    found = handlers(str(e.repo), None)["fs:read"][1]("/w", {"pattern": "start"})[1]
    assert "app.txt" in found and str(e.repo) not in found
def test_verified_work_is_published_even_if_the_run_is_killed(e):
    flag = e.tmp / "started"; e.checks(unit="grep -q good app.txt", slow=f"grep -q good app.txt || exit 1; touch {flag}; sleep 50"); e.plan([task("a"), task("b", ["a"], "/w/b.txt", ["slow"])]); e.commit()
    p = e.start(); wait_for(flag.exists, "task b"); assert e.cli("kill", e.id)[0] == 0; p.wait(5); assert e.show("app.txt") == "good"
def test_git_failure_is_a_clear_error(e):
    e.plan([task("a", budget=800_000)]); e.script({"a.1": [["cost", 500_000]], "a.2": [GOOD]}); e.run()
    git(e.repo, "checkout", "-q", "-b", f"agentkernel/{e.id}"); code, out = e.resume("--ceiling-usd", "2")
    assert code == 2 and "git branch" in out and "Traceback" not in out
def test_one_check_cannot_make_the_next_one_pass(e):
    e.checks(first="touch planted", second="test -f planted"); e.plan([task("a", accept=["first", "second"])]); e.commit()
    assert e.run()[0] == 1 and "check second failed" in e.explain()
def test_git_does_not_get_your_environment(e):
    (e.repo / ".gitattributes").write_text("*.txt filter=f\n"); e.commit()
    git(e.repo, "config", "filter.f.clean", f"env > {e.tmp}/seen; cat"); assert e.run()[0] == 0
    assert "PATH=" in (e.tmp / "seen").read_text() and "MY_SECRET" not in (e.tmp / "seen").read_text()
def test_secret_cut_by_truncation_is_still_redacted(e):
    e.checks(unit="printf 'password=%05000d' 7; printf ' end'; exit 1"); e.commit(); e.script({"a": [["exec", "unit", {}]]}); e.run()
    raw = b"".join(p.read_bytes() for p in e.home.glob("events.db*")); assert b"0" * 50 not in raw and b"REDACTED" in raw

def test_every_line_of_a_large_file_can_be_read(tmp_path):
    from agentkernel.worktree import handlers
    lines = [f"line {i} " + "x" * 90 for i in range(1, 1001)] + ["y" * 50_000, "last"]
    (tmp_path / "big.txt").write_text("\n".join(lines))
    read = handlers(str(tmp_path), None)["fs:read"][1]
    start, seen, calls = 1, set(), 0
    while start:
        ok, out = read("/w/big.txt", {"start": start}); calls += 1
        assert ok and len(out) < 21_000 and calls < 20
        seen |= {l for l in out.splitlines()}
        more = re.search(r"start=(\d+)\]$", out); start = more and int(more[1])
    assert set(lines[:1000]) | {"last"} <= seen
    assert read("/w/big.txt", {})[1].startswith("line 1 ")
    assert read("/w/big.txt", {"start": 1000})[1].startswith("line 1000 ")
    assert not read("/w/big.txt", {"start": 9999})[0]

def test_a_broken_check_shared_by_unrelated_tasks_stops_the_run_before_any_agent(e):
    e.checks(a="grep -q good app.txt", b="grep -q hi b.txt", old="echo 3 old tests failed; exit 1"); e.commit()
    e.plan([task("a", accept=["a", "old"]), task("b", scope="/w/b.txt", accept=["b", "old"])]); e.script({"a": [GOOD]})
    code, out = e.run()
    assert code == 2 and "check old" in out and "a, b" in out and "3 old tests failed" in out and "Traceback" not in out
    x = e.explain(); assert "a PENDING  tries 0" in x and "spent $0.0000" in x and "old" in x
    assert git(e.repo, "worktree", "list").count("\n") == 0
    code, again = e.resume(); assert code == 2 and "check old" in again

def test_a_failing_check_may_be_shared_when_one_task_goes_first(e):
    e.checks(unit="grep -q good app.txt"); e.commit()
    e.plan([task("a"), task("b", ["a"], "/w/b.txt"), task("c", ["a"], "/w/c.txt")])
    e.script({"a": [GOOD], "b": [["fs:write", "/w/b.txt", {"content": "b"}]], "c": [["fs:write", "/w/c.txt", {"content": "c"}]]})
    code, out = e.run(); assert code == 0, out
    assert "failing before any work: unit" in out

def test_a_task_whose_checks_already_pass_is_pointed_out(e):
    e.plan([task("a", accept=["ok"]), task("b", scope="/w/b.txt", accept=["ok", "unit"])])
    e.script({"a": [GOOD], "b": [["fs:write", "/w/b.txt", {"content": "b"}]]})
    code, out = e.run(); assert code == 0, out
    note = [l for l in out.splitlines() if "already pass" in l]; assert len(note) == 1 and note[0].startswith("a:")

def test_checks_are_tried_once_even_if_the_run_is_resumed(e):
    log = e.tmp / "ran"; e.checks(unit=f"echo x >> {log}; grep -q good app.txt"); e.commit()
    e.plan([task("a", budget=800_000)]); e.script({"a.1": [["cost", 500_000]], "a.2": [GOOD]}); e.run()
    assert log.read_text().count("x") == 2  # the start and the first try
    e.resume("--ceiling-usd", "2"); assert log.read_text().count("x") == 3

def test_a_kill_while_the_checks_are_tried_leaves_nothing_behind(e):
    flag = e.tmp / "child"; e.checks(unit=f"if [ ! -f {flag} ]; then echo $$ > {flag}; sleep 50; fi; grep -q good app.txt"); e.commit()
    p = e.start(); wait_for(lambda: flag.exists() and flag.read_text().strip(), "the check to start"); child = int(flag.read_text())
    assert e.cli("kill", e.id)[0] == 0; p.wait(5)
    assert not pathlib.Path(f"/proc/{child}").exists() and git(e.repo, "worktree", "list").count("\n") == 0
    assert "a PENDING  tries 0" in e.explain()
    code, out = e.resume(); assert code == 0 and e.show("app.txt") == "good", out

def test_a_read_can_stop_at_a_line(tmp_path):
    from agentkernel.worktree import handlers
    (tmp_path / "f.txt").write_text("".join(f"line {i}\n" for i in range(1, 101)))
    read = lambda **a: handlers(str(tmp_path), None)["fs:read"][1]("/w/f.txt", a)
    assert read(start=10, end=12) == (True, "line 10\nline 11\nline 12\n\n[lines 10-12 of 100. To go on, read with start=13]")
    assert read(end=1)[1].startswith("line 1\n\n[lines 1-1 ") and read(start=99, end=500) == (True, "line 99\nline 100\n")
    ok, out = read(start=5, end=4); assert not ok and "end" in out
    (tmp_path / "f.txt").write_text(""); assert read(end=50) == read() == (True, "")

def test_unknown_options_are_refused_and_logged(tmp_path):
    from agentkernel import Dispatcher, EventStore
    from agentkernel.worktree import handlers
    wt = tmp_path / "wt"; wt.mkdir(); (wt / "f.txt").write_text("x\n"); ran = []
    s = EventStore(tmp_path / "e.db"); d = Dispatcher(s, "r", handlers(str(wt), lambda *a: (ran.append(a), (True, ""))[1]))
    caps = [{"op": "fs:write", "scope": "/w"}, {"op": "fs:read", "scope": "/w"}, {"op": "exec", "scope": "unit"}]
    for op, target, args, says in [("fs:read", "/w/f.txt", {"start": 1, "limit": 5}, "start, end"), ("fs:read", "/w", {"pattern": "x", "start": 3}, "pattern"),
                                   ("fs:write", "/w/f.txt", {"content": "y", "mode": "append"}, "content"), ("fs:write", "/w/f.txt", {"old": "x", "new": "y", "all": True}, "old, new"),
                                   ("exec", "unit", {"args": "-v"}, "none")]:
        ok, out = d.call("p", caps, "1", op, target, args)
        assert not ok and "unknown option" in out and says in out and s.read("r")[-1][3]["out"] == out
    assert (wt / "f.txt").read_text() == "x\n" and not ran

def racing(e, script, n=3, **checks):
    e.checks(**{"unit": "grep -q good app.txt", **checks}); e.commit(); e.script(script)
    e.run_args = lambda usd="1", old=e.run_args: (*old(usd), "--race", str(n))
def children(pid): return subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
def test_the_first_verified_racer_wins_and_the_others_are_stopped(e):
    flag = e.tmp / "slow"
    racing(e, {"a.1a": [["fs:write", "/w/app.txt", {"content": "bad"}]], "a.1b": [["fs:write", "/w/app.txt", {"content": "slow"}], ["exec", "unit", {}]], "a.1c": [["fs:write", "/w/app.txt", {"content": "good c"}]]},
           unit=f"if grep -q slow app.txt; then echo $$ > {flag}; sleep 50; fi; grep -q good app.txt")
    t = time.time(); code, out = e.run(); assert code == 0 and time.time() - t < 30, out
    assert e.show("app.txt") == "good c"; x = e.explain(); assert "a.1c won the race" in x and "tries 1" in x, x
    if flag.exists(): wait_for(lambda: gone(int(flag.read_text())), "the losing check to die", 3)
    assert git(e.repo, "worktree", "list").count("\n") == 0
def test_a_racer_still_working_when_another_wins_stops_at_its_next_call(e):
    racing(e, {"a.1a": [GOOD], "a.1b": [["fs:read", "/w/app.txt", {}]] * 4000}, 2)
    code, out = e.run(); x = e.explain(); assert code == 0 and "a.1b" in x and "another agent finished first" in x, x
def test_when_every_racer_fails_the_task_is_raced_once_more(e):
    racing(e, {"a": [], "a.2b": [GOOD]}, 2); code, out = e.run(); x = e.explain(); assert code == 0 and "a.2b won the race" in x and "tries 2" in x, x
def test_race_budgets_count_for_every_racer(e):
    racing(e, {"a": [GOOD]}, 3); code, out = e.run("0.003"); assert code == 2 and "85%" in out
@pytest.mark.parametrize("sig", ["kill", "kill -9"])
def test_no_racer_outlives_the_kernel(e, sig):
    flag = e.tmp / "f"; racing(e, {"a": [GOOD, ["exec", "unit", {}]]}, 3, unit=f"grep -q good app.txt || exit 1; if [ ! -f {flag} ]; then sleep 3; touch {flag}; sleep 50; fi")
    p = e.start(); wait_for(lambda: len(children(p.pid)) >= 3, "three racers"); kids = [int(c) for c in children(p.pid)]
    if sig == "kill": assert e.cli("kill", e.id)[0] == 0
    else: p.kill()
    p.wait(15); wait_for(lambda: all(gone(k) for k in kids), "the racers to die", 15)
    flag.touch(); code, out = e.resume(); assert code == 0 and e.show("app.txt") == "good", out
    assert git(e.repo, "worktree", "list").count("\n") == 0

def test_top_shows_the_run_and_hides_terminal_codes_an_agent_sends(e):
    e.script({"a": [["fs:write", "/w/\x1b[2Jevil", {"content": "x"}], GOOD]}); assert e.run()[0] == 0
    code, out = e.cli("top", "--once"); assert code == 0 and e.id in out and "VERIFIED" in out and "DENIED" in out and "finished" in out, out
    assert "\x1b" not in out and "evil" in out and e.cli("top", e.id, "--once")[1].split("\n")[0] == out.split("\n")[0]
    assert e.cli("top", "nope", "--once")[0] == 2
def test_top_follows_a_run_that_is_still_going(e):
    flag = e.tmp / "f"; e.checks(unit=f"grep -q good app.txt || exit 1; while [ ! -f {flag} ]; do sleep .1; done"); e.commit(); p = e.start()
    wait_for(lambda: "RUNNING" in e.cli("top", "--once")[1], "top to show the task"); assert "running" in e.cli("top", "--once")[1].split("\n")[0]; flag.touch(); assert p.wait(20) == 0

def test_behaviour_diff_refuses_to_run_without_a_sandbox(e):
    c = e.repo / ".claude/workflow/eval.json"; c.write_text(json.dumps({**json.loads(c.read_text()), "behaviour_diff": True})); e.commit()
    code, out = e.run(); assert code == 2 and "--image" in out and not list(e.home.glob("*.db"))
def test_top_shows_tasks_that_have_not_started(e):
    e.plan([task("a"), task("b", ["a"], "/w/b.txt")]); e.script({"a": []}); e.run(); code, out = e.cli("top", "--once")
    assert code == 0 and re.search(r"^b +PENDING", out, re.M) and out.startswith(f"run {e.id}  stopped"), out
