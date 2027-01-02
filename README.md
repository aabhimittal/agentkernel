# agentkernel

Runs a plan of coding-agent tasks with hard limits. The planner and the agents propose; plain code decides. Every
decision goes into an append-only log, so a run survives `kill -9` and can explain itself afterwards.

**Status: M4.** One task at a time, using the Claude Agent SDK. You write the plan; there is no planner yet.

See it work in a minute, with scripted agents and no model: `demo/demo.sh` (needs Docker).

## Use

    pip install 'agentkernel[sdk] @ git+https://github.com/aabhimittal/agentkernel'

You need two things:

- **A committed `.claude/workflow/eval.json`,** the same file [loopgraph](https://github.com/aabhimittal/loopgraph) uses.
- **A Docker image with your tools and dependencies,** because checks have no network and cannot install anything. It
  needs `sh` and `tar`. For a Python project:

      printf 'FROM python:3.13-slim\nCOPY requirements.txt .\nRUN pip install -r requirements.txt\n' > Dockerfile.checks
      docker build -t my-checks -f Dockerfile.checks .

`plan.json`:

    {"tasks": [{
      "id": "rate-limit", "deps": [], "goal": "Add a token bucket to src/middleware",
      "caps": [{"op": "fs:write", "scope": "/w/src/middleware"}],
      "accept": ["unit"], "risk": "high", "budget_micro_usd": 600000
    }]}

`/w` is the repo root. `accept` lists check ids from `eval.json`, never commands.

    agentkernel run plan.json --ceiling-usd 2 --image my-checks   # prints the run id
    agentkernel explain RUN                                       # why each task ran and how it ended
    agentkernel top                                               # watch the latest run live
    agentkernel kill RUN
    agentkernel resume RUN                                        # after a crash, a kill or a budget stop

Verified work lands on the branch `agentkernel/RUN`. Your checkout is never touched. To try a plan without a model, add
`--script calls.json`, where the file maps task ids to tool calls:
`{"rate-limit": [["fs:write", "/w/src/middleware/bucket.py", {"content": "..."}]]}`.

## Racing agents

`--race 3` lets three agents try each task at once, each in its own process and worktree. The first whose work passes
every check wins, and the others are stopped. Each agent gets the task's full budget, so the plan may cost three times
as much. Use it for tasks that often fail, not by default.

## The behaviour diff

A fix can pass its tests and still break other callers. With `"behaviour_diff": true` in `eval.json`, the kernel calls
every public function in each changed Python file with about 70 kinds of input (lists, generators, dict views, empty
values and so on), on the old and the new code.

- **A call that worked and now crashes** fails the task, and the agent is told which call broke.
- **A different result, or an error the code raises on purpose,** is listed by `explain` and does not fail the task.

It needs `--image` with `python3` in it. No model is involved. Over 108 commits of
[boltons](https://github.com/mahmoud/boltons) it flagged two: one that broke a whole module, and one false alarm. With
38 commits that mention a fix or bug undone, it flagged three, so treat a clean result as weak evidence. It does not
call methods, pass optional arguments or make up objects your code defines. Like any test, it runs the code it judges, so
it catches mistakes, not an agent that sets out to fool it.

## The sandbox

A check runs code the agent wrote, so it runs in a container with no network, no root, no credentials, a read-only
system, and limits of 4 GB memory, 2 GB of files and 512 processes. None of your folders are mounted. The files are
copied in, and only the exit code and output come back.

- **Checks cannot change files.** A formatter that rewrites code has no effect; use its check mode.
- **There is no `.git` inside,** so a check that calls git fails.
- **The image is fixed when a run starts.** After rebuilding it, start a new run.
- **A container shares your kernel.** It stops ordinary and careless code, not someone with a kernel exploit.

`--no-sandbox` runs checks as you, on your machine, with your files and network. Only use it where you would accept that.

## What is enforced

- The whole plan is refused if any part is bad: cycles, unknown checks, overlapping parallel writes, budgets over 85%
  of the ceiling.
- Every check is first run on the untouched code, before any agent starts. The run stops if a check already fails and
  several tasks would each have to fix it alone. It also says which tasks' checks already pass, since those prove nothing.
- Agents get five tools (read, search, write, edit, check) and no shell. The kernel performs each action after checking it.
- Only files inside a task's write scopes are committed. Changing an existing protected test fails the task.
- Each check runs in its own clean checkout of the commit, not in the agent's folder.
- The budget is held before a task starts. If a crash hides the real cost, the full hold is charged.
- Two tries per task, and one kernel per run. A task that failed twice stays failed: fix the plan and start a new run.

## Known limits

- `risk` is recorded but changes nothing until model verifiers exist (M5).
- No agent tool has an external effect yet. If one is added, a task it leaves in `NEEDS_HUMAN` has no command to clear it.
- State lives in `~/.agentkernel` (or `AGENTKERNEL_HOME`). Finished runs are never cleaned up.
- The whole log is re-read for each decision: fine for thousands of events, slow for millions.

## A real kernel, to learn from

[`os/`](os) is a separate side project: a small bootable x86 kernel built on the same ideas.

## Develop

    pip install pytest && python3 -m pytest -q

The design is in the [spec](https://github.com/aabhimittal/loopgraph/blob/main/SPEC.md), Part B.
