# GitHub Issue Draft — `RISE-X-Lab/OpenCollab`

> **Status**: Draft kept locally for author review prior to submission.
> **Upstream deduplication checked**: Searched all open/closed issues in `RISE-X-Lab/OpenCollab` (v0.9.6, commit `0d041fa`). Issue #277 / PR #279 addressed Duo candidate Bash sandbox isolation, but no issue reports the `DockerIsolationPool` decoy `/workspace` snapshot + silent empty `adopt_agent` failure in `docker-session` Team mode.

---

## Title
`[Bug] DockerIsolationPool(scope="session") leaves a writable decoy repo at /workspace while tracking /tmp/opencollab-candidate-*, and adopt_agent silently reports success on 0-byte diffs`

## Labels
`bug`

---

### What happened?

When running a Team with `isolation: docker-session` via the Python SDK (`OpenCollab(..., environment_providers={"docker-session": docker_isolation_provider(opts, scope="session")})`), two interacting runtime bugs cause a large fraction of Coder edits to be silently lost during delivery:

1. **Writable decoy repository at `/workspace` (`opencollab/adapters/docker_isolation.py:78-88`)**:
   In `DockerIsolationPool._create_owner()`, the backing owner container is constructed with default `DockerEnvironment(options=self._options, init_process=True)`, whose default `workspace` is `"/workspace"` (`opencollab/adapters/_env_docker.py:256`). `_import_snapshot()` copies the full git-initialized repository into `/workspace`, and then `owner.pool.acquire()` creates each agent's actual tracked git worktree at `/tmp/opencollab-candidate-<uuid>` (`opencollab/adapters/candidate_workspace.py:544`).
   Because `/workspace` remains a full, writable, git-initialized copy of the exact same repository inside the container (the standard path used by standalone `DockerEnvironment`), Coders running `bash` frequently execute `cd /workspace && ...`, write their solution there, and see `pytest` pass inside `/workspace`. Meanwhile, `file_read`, `apply_patch`, and `env.get_diff()` only inspect `/tmp/opencollab-candidate-<uuid>`, capturing **0 bytes** of changes.

2. **Silent empty adoption (`opencollab/application/_scheduler_team.py:573, 639-658`)**:
   When that Coder finishes with an empty diff (`""`), `_append_worktree_diff()` still appends:
   `[Completed coder aid=X; adopt_agent can apply these changes]`
   And when the Analyst calls `adopt_agent(X)`, `apply_completed_changes()` skips `if patch.strip():` as a no-op yet still returns:
   `"Adopted coder aid=X. Spawn a fresh tester to verify the delivery workspace."`
   The Analyst then spawns a Tester against the unchanged starter stub, triggering `FAIL` -> re-spawn Coder -> repeat until the shared token budget is exhausted.

**Expected behavior:**
1. `DockerIsolationPool._create_owner()` should import the backing snapshot into a private internal path (e.g. `/tmp/opencollab-backing-<uuid>`) rather than `/workspace`, so `/workspace` does not exist as a writable decoy copy of the repository.
2. When a non-shared Coder finishes with a 0-byte worktree diff, `_append_worktree_diff()` and `adopt_agent()` should explicitly warn/report that no worktree changes were captured instead of claiming adoption succeeded and instructing the Analyst to spawn a Tester.

**Empirical impact (controlled benchmark, `deepseek-flash`, 250k token budget):**
- Across 12 pilot runs of the default Team (`team_gen0`) on Polyglot Python tasks: **8/12 runs** triggered `/workspace` decoy edits, **12/16 (75.0%)** `adopt_agent` calls silently adopted 0-byte diffs, and pass rate collapsed to **2/12 (16.7%)** (vs. **9/12, 75.0%** for standalone single-agent `DockerEnvironment`).
- Across 18 held-out test runs of `team_gen0` (6 unseen Polyglot Python tasks × 3 repetitions): **16/18 (88.9%)** hit the `/workspace` decoy, **23/30 (76.7%)** `adopt_agent` calls were silent empty adoptions, and pass rate was **2/18 (11.1% ± 19.2%)** with **27.1%** mean subtest pass rate (vs. **10/18, 55.6%** for standalone single-agent).
- **Measured Before/After impact of the proposed patch** (exact same 18 runs of unmodified `team_gen0`): full-task pass rate jumped from **2/18 (11.1% ± 19.2%) to 9/18 (50.0% ± 0.0%)**, subtest pass rate jumped from **27.1% to 87.0%**, silent empty adoptions dropped from **23/30 (76.7%) to 0/17 (0.0%)**, and mean wall-clock time decreased by **17.5%** (112.2s -> 92.6s).

---

### Steps to reproduce

Zero-API, fully deterministic offline reproduction (requires Docker and any image with `git` + `python3`, e.g., `python:3.11-slim` with `git` installed):

```python
import asyncio, json, subprocess, tempfile
from pathlib import Path
from types import SimpleNamespace
from opencollab.adapters.docker_isolation import DockerIsolationPool
from opencollab.application.scheduler import Scheduler
from opencollab.domain.docker import DockerOptions
from opencollab.domain.scheduler import SessionControlBlock
from opencollab.domain.session import SessionPhase, SessionState

IMAGE = "oc-py311-pytest:1"  # python:3.11-slim + git + pytest

async def main():
    # Part 1: Decoy /workspace inside docker-session container
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "--quiet"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
        (repo / "solution.py").write_text("def answer():\n    return 0\n")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "init"], check=True)

        pool = DockerIsolationPool(str(repo), scope="session", options=DockerOptions(image=IMAGE))
        try:
            env = await pool.acquire("coder")
            probe = await env.exec_cmd("test -e /workspace/solution.py && echo PRESENT || echo ABSENT")
            write_decoy = await env.exec_cmd("cd /workspace && printf 'def answer():\n    return 42\n' > solution.py")
            diff = await env.get_diff()
            print("PART 1 (decoy /workspace):", json.dumps({
                "tracked_workspace": env.workspace,
                "backing_workspace": pool._owners[0].container.workspace,
                "decoy_slash_workspace_solution": probe.stdout.strip(),
                "cd_slash_workspace_write_exit": write_decoy.returncode,
                "tracked_file_read": await env.read_file("solution.py"),
                "captured_diff_len": len(diff),
            }, indent=2))
        finally:
            await pool.release()

    # Part 2: Silent empty adopt_agent
    class _EmptyEnv:
        workspace = "/tmp/opencollab-candidate-empty"
        async def get_diff(self): return ""

    applied = []
    async def adopt(patch): applied.append(patch)
    async def persist(_a, _r, _p): return "/tmp/p.patch"
    sched = Scheduler(object(), SimpleNamespace(adopt=adopt), object(), candidate_diff_writer=persist)
    for aid, parent, role in ((0, None, "analyst"), (1, 0, "coder")):
        st = SessionState(messages=[])
        st.set_phase(SessionPhase.EXECUTING_TOOLS if aid == 0 else SessionPhase.DONE)
        tools = [SimpleNamespace(name="adopt_agent")] if aid == 0 else []
        sched.table.add(SessionControlBlock(aid, parent, SimpleNamespace(name=role, tools=tools), st))
    sched._turn_started_at[0] = 1.0
    env = _EmptyEnv()
    sched._sessions[1] = SimpleNamespace(env=env)
    notice = await sched._append_worktree_diff(env, "done", aid=1, role="coder")
    reply = await sched.adopt_agent(0, 1)
    print("PART 2 (empty adopt):", json.dumps({"notice": notice, "adopt_reply": reply, "applied": applied}, indent=2))

asyncio.run(main())
```

---

### Orchestration mode
Team

### Interface
Python SDK

### Model & provider
Reproducible offline with zero LLM calls (observed in production with `deepseek-flash` via OpenAI-compatible DeepSeek API)

### Relevant logs

```text
# Unmodified OpenCollab 0.9.6 (commit 0d041fa):
PART 1 (decoy /workspace): {
  "tracked_workspace": "/tmp/opencollab-candidate-d510980c116d418fa71ac815448daff7",
  "backing_workspace": "/workspace",
  "decoy_slash_workspace_solution": "PRESENT",
  "cd_slash_workspace_write_exit": 0,
  "tracked_file_read": "def answer():
    return 0
",
  "captured_diff_len": 0
}
PART 2 (empty adopt): {
  "notice": "done

[Completed coder aid=1; adopt_agent can apply these changes]",
  "adopt_reply": "Adopted coder aid=1. Spawn a fresh tester to verify the delivery workspace.",
  "applied": []
}

# Sanitized real trajectory excerpt (team_gen0 on book-store):
# Coder (aid=1) ran: cd /workspace && ... && python -m pytest test_book_store_public.py -q -> 2 passed
# worktree_changes(aid=1, role=coder): files=[], diff_chars=0
# Analyst (aid=0) called: adopt_agent(aid=1) => "Adopted coder aid=1. Spawn a fresh tester to verify the delivery workspace."
# Tester (aid=2) ran pytest on delivery workspace -> FAIL (NotImplementedError from unchanged starter stub)
```

### OpenCollab version / commit
`0.9.6` (`0d041fa`, Python 3.10.12, Ubuntu 22.04, Docker 26.1.3)

---

### Proposed Fix, Expected Benefit, and Trade-offs

1. **`opencollab/adapters/docker_isolation.py` (`DockerIsolationPool._create_owner`)**:
   Import the backing snapshot into a private path `backing_workspace = f"/tmp/opencollab-backing-{uuid.uuid4().hex}"` with `exec_workdir="/"` instead of defaulting to `"/workspace"`.
   - *Benefit*: Eliminates the writable `/workspace` decoy completely (`cd /workspace` immediately fails with exit code 1 instead of silently swallowing edits).
   - *Trade-off*: Minimal. Backing snapshots are internal implementation details never exposed to agents (similar to `_import_source` which already uses `/tmp/opencollab-import-<uuid>`). Note that `/tmp` is already reserved in `DockerIsolationPool.__init__`.
   - *Alternative considered*: Bind-mounting or symlinking the active worktree to `/workspace` works for `scope="session"` (1 agent per container) but breaks `scope="group"` where multiple worktrees coexist in one container. Moving the backing snapshot out of `/workspace` works cleanly for both `session` and `group` scopes.

2. **`opencollab/application/_scheduler_team.py` (`_append_worktree_diff` & `adopt_agent`)**:
   - When `not shared and not diff.strip()`, append a clear warning in the completion notice instead of claiming `adopt_agent can apply these changes`.
   - When `adopt_agent()` sees an initial adoption with an empty patch (`adopted is None and not applied_nonempty`), return an explicit diagnostic (`"Coder aid=X produced no worktree changes (0-byte diff); nothing was applied to the delivery workspace..."`) instead of `"Adopted coder aid=X. Spawn a fresh tester..."`.
   - *Benefit*: Prevents silent no-op adoptions and wasted Tester verification turns whenever a Coder fails to produce tracked edits (for any reason).
   - *Trade-off*: Any caller/test asserting `"Adopted coder aid=X"` on an empty-diff coder would see the new diagnostic message; verified that all existing 59 tests across `test_docker_isolation.py`, `test_team_agent_adoption.py`, and `test_sdk_default_team_delivery.py` pass without modification, plus 2 new regression tests pass (61/61).
