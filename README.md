# agentkernel

A Python supervisor core for running many agents: an append-only event log, budget holds, capability checks, stuck
detection and crash recovery. The planner proposes; plain code decides.

**Status: M0, reference code.** It is sequential, re-reads the whole log for each decision, and has no agent driver,
sandbox or CLI yet. It cannot run a real agent. The container described in the spec is the real security boundary, and
it does not exist yet.

Before building further, read section B1 of the [spec](https://github.com/aabhimittal/loopgraph/blob/main/SPEC.md):
continue only if [loopgraph](https://github.com/aabhimittal/loopgraph) has hit a limit you can name.

## Develop

Needs Python 3.10+ and pytest. No other dependencies.

    python3 -m pytest -q

`test_kill9` kills a run with `kill -9` at 50 random points and asserts that no external effect is duplicated.
