import pytest
from agentkernel import *

GRANT = [{"op": "fs:write", "scope": "/w"}]
def task(**kw):
    return {"id": "a", "deps": [], "goal": "do it", "caps": [{"op": "fs:write", "scope": "/w/a"}], "accept": ["unit"],
            "risk": "low", "budget_micro_usd": 1000, **kw}
def problems(*tasks, ceiling=100_000, checks=("unit", "lint")): return plan_problems(list(tasks), GRANT, set(checks), ceiling)

def test_good_plan_has_no_problems():
    assert problems(task(), task(id="b", deps=["a"])) == []

@pytest.mark.parametrize("change,says", [
    ({"id": "../x"}, "id"), ({"goal": ""}, "goal"), ({"goal": 5}, "goal"), ({"risk": "medium"}, "risk"),
    ({"accept": []}, "accept"), ({"accept": ["rm -rf /"]}, "unknown check"), ({"deps": [["x"]]}, "deps"), ({"deps": ["z"]}, "unknown dep"),
    ({"deps": ["a"]}, "cycle"), ({"budget_micro_usd": -5}, "budget"), ({"budget_micro_usd": True}, "budget"),
    ({"budget_micro_usd": 90_000}, "85%"), ({"caps": [{"op": "fs:write", "scope": "/etc"}]}, "escalation"),
    ({"caps": [{"op": "push", "scope": "main"}]}, "escalation"), ({"caps": [{"op": "fs:write", "scope": "/w/a/"}]}, "scope"),
    ({"caps": [{"op": "fs:write"}]}, "caps"), ({"caps": ["x"]}, "caps"), ({"sudo": True}, "unknown field"),
    ({"goal": "use password=hunter2"}, "secret"),
])
def test_bad_plan_is_rejected_with_a_clear_reason(change, says):
    found = problems(task(**change)); assert found and says in " ".join(found) and "a" in found[0]

@pytest.mark.parametrize("plan", [None, [], {}, "x", [1]])
def test_plan_that_is_not_a_task_list(plan): assert plan_problems(plan, GRANT, {"unit"}, 1000)
def test_missing_field(): t = task(); del t["accept"]; assert "accept" in problems(t)[0]
def test_duplicate_ids(): assert "duplicate" in problems(task(), task())[0]
def test_parallel_overlap(): assert "overlap" in problems(task(), task(id="b"))[0]
def test_all_problems_are_reported_together(): assert len(problems(task(goal=""), task(id="b", risk="x"))) == 2

def test_secrets_never_reach_the_log(tmp_path):
    s = EventStore(tmp_path / "e.db"); k = "sk-" + "a" * 30
    s.append("r", "p", "X", {"out": f"key {k}", "deep": [{"t": "AKIAABCDEFGHIJKLMNOP"}], "api_key": "plain", "n": 3, "ok": "fine"})
    raw = s.db.execute("SELECT body FROM events").fetchone()[0]
    assert k not in raw and "AKIAABCD" not in raw and "plain" not in raw
    assert s.read("r")[0][3]["ok"] == "fine" and s.read("r")[0][3]["n"] == 3
