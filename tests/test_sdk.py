import asyncio, types, pytest
from agentkernel import Denied, Stuck
from agentkernel.sdk import AgentFailed, outcome, prompt, use_tool

def msg(**kw): return types.SimpleNamespace(**{"subtype": "success", "is_error": False, "stop_reason": "end_turn", "total_cost_usd": 0.0123456, "errors": None, "result": "ok", **kw})
def test_cost_is_rounded_up_to_whole_micro_usd(): assert outcome(msg()) == 12346
@pytest.mark.parametrize("kw,says", [({"stop_reason": "refusal"}, "refus"), ({"is_error": True, "subtype": "error_max_budget_usd"}, "max_budget"), ({"subtype": "error_max_turns"}, "max_turns")])
def test_refusals_and_errors_fail_the_try_but_still_cost(kw, says):
    with pytest.raises(AgentFailed, match=says) as e: outcome(msg(**kw))
    assert e.value.cost_micro_usd == 12346
def test_unknown_cost_is_left_to_the_scheduler():
    with pytest.raises(AgentFailed) as e: outcome(msg(total_cost_usd=None))
    assert not hasattr(e.value, "cost_micro_usd")
def test_no_result_is_a_failure():
    with pytest.raises(AgentFailed): outcome(None)

def test_every_tool_maps_to_a_kernel_call():
    seen = []; call = lambda op, target, args: (seen.append((op, target, args)), (True, "out"))[1]
    for name, args in [("read", {"path": "/w/a", "start": 7}), ("search", {"path": "/w", "pattern": "x"}), ("write", {"path": "/w/a", "content": "c"}),
                       ("edit", {"path": "/w/a", "old": "c", "new": "d"}), ("check", {"id": "unit"})]:
        assert use_tool(call, name, args) == {"content": [{"type": "text", "text": "out"}], "is_error": False}
    assert seen == [("fs:read", "/w/a", {"start": 7}), ("fs:read", "/w", {"pattern": "x"}), ("fs:write", "/w/a", {"content": "c"}),
                    ("fs:write", "/w/a", {"old": "c", "new": "d"}), ("exec", "unit", {})]
def test_denial_is_told_to_the_agent_but_stuck_ends_the_try():
    def denied(*a): raise Denied("fs:write /w/x")
    def stuck(*a): raise Stuck("exec")
    r = use_tool(denied, "read", {"path": "/w/x"}); assert r["is_error"] and "denied" in r["content"][0]["text"]
    with pytest.raises(Stuck): use_tool(stuck, "check", {"id": "u"})
def test_prompt_carries_scopes_checks_and_the_last_failure():
    t = {"goal": "GOAL", "caps": [{"op": "fs:write", "scope": "/w/src"}], "accept": ["unit"], "previous_failure": ["check unit failed: boom"]}
    p = prompt(t); assert all(x in p for x in ("GOAL", "/w/src", "unit", "boom"))
    assert "boom" not in prompt({**t, "previous_failure": None})
