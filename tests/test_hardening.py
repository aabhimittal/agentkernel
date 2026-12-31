"""Bugs found while reviewing the reference kernel."""
import json, pytest
from agentkernel import *

@pytest.fixture
def s(tmp_path): return EventStore(tmp_path / "e.db")
def T(i, deps=(), scope="/w", budget=100):
    return {"id": i, "deps": list(deps), "caps": [{"op": "fs:write", "scope": scope}], "budget_micro_usd": budget}
def status(st): return {i: t["status"] for i, t in st["tasks"].items()}

@pytest.mark.parametrize("a,b", [("/w/a/", "/w/a/"), ("//w/a", "/w/a"), ("/w/a/", "/w/a/b")])
def test_overlap_ignores_how_a_scope_is_spelled(a, b):
    with pytest.raises(ValueError): check_overlap([T("a", scope=a), T("b", scope=b)])

def test_relative_paths_and_scopes_match_nothing():
    assert not allowed([{"op": "fs:read", "scope": ""}], "fs:read", "/etc/passwd")
    assert not allowed([{"op": "fs:read", "scope": "w"}], "fs:read", "w/x")

@pytest.mark.parametrize("amount", [-1, 0, 1.5, True, None])
def test_hold_must_be_a_positive_integer(s, amount):
    with pytest.raises(ValueError): reserve(s, "r", "p", amount, 1000)

def test_handler_gets_the_path_that_was_checked(s):
    seen = []
    d = Dispatcher(s, "r", {"fs:read": ("read", lambda t, a: (seen.append(t), (True, ""))[1])})
    d.call("p", [{"op": "fs:read", "scope": "/w"}], "1", "fs:read", "/w/link/../x", [])
    assert seen == ["/w/x"]

def test_handler_that_raises_counts_as_a_failure(s):
    def boom(t, a): raise OSError("disk")
    d = Dispatcher(s, "r", {"exec": ("worktree", boom)}); caps = [{"op": "exec", "scope": "unit"}]
    for i in range(3): assert d.call("p", caps, str(i), "exec", "unit", []) == (False, "OSError: disk")
    with pytest.raises(Stuck): d.call("p", caps, "3", "exec", "unit", [])
    assert not fold(s.read("r"))["open_calls"]

def test_one_failing_driver_does_not_stop_other_tasks(s):
    for t in (T("a"), T("b")): s.append("r", "k", "TaskAdded", t)
    def drv(pid, t):
        if t["id"] == "a": raise Stuck("exec")
        return 10
    st = run_loop(s, "r", drv, lambda t: True, 1000)
    assert status(st) == {"a": "FAILED", "b": "VERIFIED"}
    assert st["spent"] == 210 and not st["reserved"]  # spend is unknown when a driver raises: charge the hold

def test_verifier_that_raises_is_not_a_pass(s):
    s.append("r", "k", "TaskAdded", T("a"))
    def verify(t): raise OSError("no disk")
    assert status(run_loop(s, "r", lambda p, t: 10, verify, 1000)) == {"a": "FAILED"}

def test_unaffordable_task_waits_and_smaller_ones_run(s):
    for t in (T("a", budget=900), T("b", budget=100)): s.append("r", "k", "TaskAdded", t)
    assert status(run_loop(s, "r", lambda p, t: 1, lambda t: True, 500)) == {"a": "PENDING", "b": "VERIFIED"}
    assert status(run_loop(s, "r", lambda p, t: 1, lambda t: True, 5000)) == {"a": "VERIFIED", "b": "VERIFIED"}

@pytest.mark.parametrize("cost", [-500, None, 1.5])
def test_nonsense_cost_charges_the_full_hold(s, cost):
    s.append("r", "k", "TaskAdded", T("a"))
    assert run_loop(s, "r", lambda p, t: cost, lambda t: True, 1000)["spent"] == 100

def test_failed_driver_after_external_effect_needs_a_human(s):
    s.append("r", "k", "TaskAdded", T("a"))
    d = Dispatcher(s, "r", {"push": ("external", lambda t, a: (True, "ok"))})
    def drv(pid, t):
        d.call(pid, [{"op": "push", "scope": "a"}], pid, "push", "a", []); raise OSError("network")
    assert status(run_loop(s, "r", drv, lambda t: True, 1000)) == {"a": "NEEDS_HUMAN"}

def test_file_contents_are_never_logged(tmp_path):
    """Redaction needs the BEGIN line of a key, and a partial read or a search can miss it."""
    from agentkernel.worktree import git, handlers
    body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC"
    wt = tmp_path / "wt"; wt.mkdir(); git(str(wt), "init", "-q")
    (wt / "id.pem").write_text(f"-----BEGIN PRIVATE KEY-----\n{body}\n-----END PRIVATE KEY-----\n")
    s = EventStore(tmp_path / "e.db"); d = Dispatcher(s, "r", handlers(str(wt), None)); caps = [{"op": "fs:read", "scope": "/w"}]
    for n, args in enumerate([{"start": 2}, {"pattern": "^MII"}]):
        ok, out = d.call("p", caps, str(n), "fs:read", "/w/id.pem", args)
        assert ok and body in out
    assert body not in json.dumps(s.read("r"))
    ok, _ = d.call("p", caps, "9", "fs:read", "/w/missing", {}); assert not ok and "missing" in s.read("r")[-1][3]["out"]
