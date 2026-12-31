"""Runs one task with the Claude Agent SDK. Only this file needs the SDK installed.

Built-in tools are switched off. The agent gets five tools, and each one goes through the
dispatcher, so the kernel performs every action itself instead of approving someone else's.
"""
import asyncio, math, tempfile

from .caps import Denied
from .dispatch import Stuck

MAX_TURNS = 60

class AgentFailed(Exception):
    def __init__(self, why, cost=None):
        super().__init__(why)
        if cost is not None: self.cost_micro_usd = cost

STR, INT = {"type": "string"}, {"type": "integer"}
OPTIONAL = {"start", "end"}
TOOLS = {  # name: (kernel op, argument that is the target, description, properties)
    "read": ("fs:read", "path", "Read a file, or list a directory. Paths start with /w. start and end are the first and last line to show. A long file comes in parts.", {"path": STR, "start": INT, "end": INT}),
    "search": ("fs:read", "path", "Search files under a path with an extended regular expression.", {"path": STR, "pattern": STR}),
    "write": ("fs:write", "path", "Create or replace a whole file.", {"path": STR, "content": STR}),
    "edit": ("fs:write", "path", "Replace text that occurs exactly once in a file.", {"path": STR, "old": STR, "new": STR}),
    "check": ("exec", "id", "Run one acceptance check by id and return its output.", {"id": STR}),
}

def use_tool(call, name, args):
    op, key, _, _ = TOOLS[name]
    try: ok, out = call(op, args[key], {k: v for k, v in args.items() if k != key})
    except Denied as e: ok, out = False, f"denied: {e} is outside this task's permissions"
    return {"content": [{"type": "text", "text": out}], "is_error": not ok}

def prompt(task):
    writes = ", ".join(c["scope"] for c in task["caps"] if c["op"] == "fs:write") or "nothing"
    p = (f"TASK\n{task['goal']}\n\nThe repository is at /w. You may write only under: {writes}\n"
         f"Finished means these checks pass: {', '.join(task['accept'])}. Run them before you stop.\n"
         "Existing tests are read-only: a change to one fails the task. The kernel commits your work.")
    if task.get("previous_failure"):
        p += "\n\nAn earlier try was rejected, and its changes were discarded. Reasons:\n" + "\n".join(task["previous_failure"])
    return p

def outcome(m):
    """Cost of a successful run. Anything else is a failure, never an empty success."""
    if m is None: raise AgentFailed("the agent ended without a result")
    cost = None if m.total_cost_usd is None else math.ceil(m.total_cost_usd * 1e6)
    if m.stop_reason == "refusal": raise AgentFailed("the model refused the task", cost)
    if m.is_error or m.subtype != "success": raise AgentFailed(f"{m.subtype}: {'; '.join(m.errors or []) or m.result or ''}"[:500], cost)
    if cost is None: raise AgentFailed("the agent reported no cost")
    return cost

def sdk_agent(model, effort):
    try: import claude_agent_sdk as sdk
    except ImportError: raise SystemExit("the Agent SDK is not installed: pip install 'agentkernel[sdk]'") from None

    def agent(pid, task, caps, max_usd, call):
        stuck = []
        def make(name):
            _, _, text, props = TOOLS[name]
            @sdk.tool(name, text, {"type": "object", "properties": props, "required": [p for p in props if p not in OPTIONAL]})
            async def run(args):
                # blocks the event loop on purpose: tool calls run one at a time, in log order
                try: return use_tool(call, name, args)
                except Stuck as e: stuck.append(e); return {"content": [{"type": "text", "text": "stuck: stopping"}], "is_error": True}
            return run

        async def main():
            last, stopping = None, False
            with tempfile.TemporaryDirectory() as empty:  # nothing from the repo or the user configures the agent
                opts = sdk.ClaudeAgentOptions(
                    tools=[], allowed_tools=[f"mcp__kernel__{n}" for n in TOOLS], permission_mode="dontAsk", setting_sources=[],
                    mcp_servers={"kernel": sdk.create_sdk_mcp_server("kernel", tools=[make(n) for n in TOOLS])}, strict_mcp_config=True,
                    system_prompt="You are a careful software engineer working on one task. Make the smallest change that completes it.",
                    model=model, effort=effort, max_budget_usd=max_usd, max_turns=MAX_TURNS, cwd=empty, env={"LOOPGRAPH_DISABLE": "1"})
                async with sdk.ClaudeSDKClient(opts) as client:
                    await client.query(prompt(task))
                    async for m in client.receive_response():
                        if isinstance(m, sdk.ResultMessage): last = m
                        elif stuck and not stopping: stopping = True; await client.interrupt()
            return last
        last = asyncio.run(main())
        if stuck:
            cost = last and last.total_cost_usd
            raise AgentFailed(f"Stuck: {stuck[0]} kept failing with no change in between", None if cost is None else math.ceil(cost * 1e6))
        return outcome(last)
    return agent
