# OpenCollab Framework Fix & Verification

Patch file: `patches/opencollab-decoy-workspace-and-empty-adopt.patch` (based on `RISE-X-Lab/OpenCollab` commit `0d041fa`, local branch `fix/docker-session-decoy-workspace-and-empty-adopt`, commit `8539c2b`).

## 1. Root Cause Recap

1. **`opencollab/adapters/docker_isolation.py` (`DockerIsolationPool._create_owner`)**:
   Created the container owner with `DockerEnvironment(options=self._options, init_process=True)`, which defaults `workspace="/workspace"`. `_import_snapshot()` then populated `/workspace` with the full git repository before `owner.pool.acquire()` created the tracked candidate worktree under `/tmp/opencollab-candidate-<uuid>`. Agents executing `bash` commands in `/workspace` silently edited an untracked decoy copy.
2. **`opencollab/application/_scheduler_team.py` (`_append_worktree_diff` and `adopt_agent`)**:
   Reported `[Completed coder aid=X; adopt_agent can apply these changes]` and `"Adopted coder aid=X. Spawn a fresh tester to verify the delivery workspace."` even when the captured diff was completely empty (`""`).

## 2. Minimal Scoped Patch (4 files, +58 / -2 lines)

- **`opencollab/adapters/docker_isolation.py`**:
  Pass `workspace=f"/tmp/opencollab-backing-{uuid.uuid4().hex}", exec_workdir="/"` when instantiating the internal owner `DockerEnvironment`, matching the existing pattern in `_import_source()` (`/tmp/opencollab-import-<uuid>`). This removes `/workspace` as a writable decoy for both `scope="session"` and `scope="group"` containers.
- **`opencollab/application/_scheduler_team.py`**:
  - In `_append_worktree_diff()`, if `not shared and not diff.strip()`, emit an explicit `WARNING: no worktree changes were captured (0-byte diff)` notice.
  - In `adopt_agent()`, track `applied_nonempty`; if `adopted is None and not applied_nonempty`, return an explicit diagnostic stating that 0 bytes were applied and instructing the Analyst to spawn a fresh Coder editing its active `pwd` rather than spawning a Tester.
- **Regression tests added**:
  - `tests/runtime/test_docker_isolation.py::test_docker_isolation_backing_repo_does_not_leave_decoy_slash_workspace`
  - `tests/workflows/test_team_agent_adoption.py::test_empty_coder_diff_warns_and_does_not_claim_adoption`

## 3. Quality Gates & Offline Before/After Verification

### 3.1 OpenCollab Test Suite & Lint
- `ruff check` on all 4 modified files: **All checks passed**
- `OPENCOLLAB_DOCKER_TEST_IMAGE=oc-py311-pytest:1 pytest -q tests/runtime/test_docker_isolation.py tests/workflows/test_team_agent_adoption.py tests/interfaces/test_sdk_default_team_delivery.py`:
  **61 passed in 106.62s (0 failures, 0 skipped)**

### 3.2 Zero-API Deterministic Before vs After Verification

Reproducible via `python reproductions/verify_fix_offline.py` (saved outputs: `results/verify_before_fix.json` and `results/verify_after_fix.json`):

| Check | Before Fix (`0d041fa`) | After Fix (`8539c2b`) |
|---|---|---|
| Backing container workspace path | `/workspace` (**decoy repo**) | `/tmp/opencollab-backing-<uuid>` |
| `test -e /workspace/solution.py` inside coder container | **`PRESENT`** | **`ABSENT`** |
| `cd /workspace && ... > solution.py` exit code | **`0` (silent decoy write!)** | **`1` (fail fast)** |
| Tracked `pwd` write captured in `env.get_diff()` | `true` | `true` |
| `_append_worktree_diff` notice on 0-byte coder | `adopt_agent can apply these changes` | `WARNING: no worktree changes were captured (0-byte diff)` |
| `adopt_agent(0, 1)` reply on 0-byte coder | `Adopted coder aid=1. Spawn a fresh tester...` | `Coder aid=1 produced no worktree changes (0-byte diff); nothing was applied...` |

### 3.3 End-to-End LLM Before/After Note
To run the full 18-run end-to-end LLM comparison on the patched branch under identical conditions (`team_gen0`, 6 held-out tasks × 3 reps, budget 250k):
```bash
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py eval \
  --arms team_gen0 --reps 3 --budget 250000 \
  --run-subdir after_fix_team_gen0 \
  --ledger results/after_fix_team_gen0.jsonl --execute
```
*(In our server session, the DeepSeek API balance reached HTTP 402 right after completing 66/72 held-out runs; once API balance is topped up, this single command produces the live LLM `after_fix_team_gen0.jsonl` ledger to pair directly with the existing unpatched `team_gen0` baseline in `results/heldout.jsonl`.)*
