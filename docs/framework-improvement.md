# OpenCollab Framework Fix & Same-Condition Before/After Evaluation

Patch file: `patches/opencollab-decoy-workspace-and-empty-adopt.patch` (based on `RISE-X-Lab/OpenCollab` commit `0d041fa`, local branch `fix/docker-session-decoy-workspace-and-empty-adopt`, commit `8539c2b`).

## 1. Root Cause Recap

1. **`opencollab/adapters/docker_isolation.py` (`DockerIsolationPool._create_owner`)**:
   Created the container owner with `DockerEnvironment(options=self._options, init_process=True)`, which defaults `workspace="/workspace"`. `_import_snapshot()` then populated `/workspace` with the full git repository before `owner.pool.acquire()` created the tracked candidate worktree under `/tmp/opencollab-candidate-<uuid>`. Agents executing `bash` commands in `/workspace` silently edited an untracked decoy copy.
2. **`opencollab/application/_scheduler_team.py` (`_append_worktree_diff` and `adopt_agent`)**:
   Reported `[Completed coder aid=X; adopt_agent can apply these changes]` and `"Adopted coder aid=X. Spawn a fresh tester to verify the delivery workspace."` even when the captured diff was completely empty (`""`).

## 2. Minimal Scoped Patch (4 files, +58 / -2 lines)

- **`opencollab/adapters/docker_isolation.py`**:
  Pass `workspace=f"/tmp/opencollab-backing-{uuid.uuid4().hex}", exec_workdir="/"` when instantiating the internal owner `DockerEnvironment`, matching the existing pattern in `_import_source()` (`/tmp/opencollab-import-<uuid>`). Eliminates `/workspace` as a writable decoy for both `scope="session"` and `scope="group"` containers.
- **`opencollab/application/_scheduler_team.py`**:
  - In `_append_worktree_diff()`, if `not shared and not diff.strip()`, emit an explicit `WARNING: no worktree changes were captured (0-byte diff)` notice.
  - In `adopt_agent()`, track `applied_nonempty`; if `adopted is None and not applied_nonempty`, return an explicit diagnostic stating that 0 bytes were applied and instructing the Analyst to spawn a fresh Coder editing its active `pwd` rather than spawning a Tester.
- **Regression tests added**:
  - `tests/runtime/test_docker_isolation.py::test_docker_isolation_backing_repo_does_not_leave_decoy_slash_workspace`
  - `tests/workflows/test_team_agent_adoption.py::test_empty_coder_diff_warns_and_does_not_claim_adoption`

## 3. Quality Gates & Zero-API Deterministic Verification

### 3.1 OpenCollab Test Suite & Lint
- `ruff check` on all 4 modified files: **All checks passed**
- `OPENCOLLAB_DOCKER_TEST_IMAGE=oc-py311-pytest:1 pytest -q tests/runtime/test_docker_isolation.py tests/workflows/test_team_agent_adoption.py tests/interfaces/test_sdk_default_team_delivery.py`:
  **61 passed in 106.62s (0 failures, 0 skipped)**

### 3.2 Zero-API Deterministic Before vs After Check

Reproducible via `python reproductions/verify_fix_offline.py` (`results/verify_before_fix.json` vs `results/verify_after_fix.json`):

| Check | Before Fix (`0d041fa`) | After Fix (`8539c2b`) |
|---|---|---|
| Backing container workspace path | `/workspace` (**decoy repo**) | `/tmp/opencollab-backing-<uuid>` |
| `test -e /workspace/solution.py` inside coder container | **`PRESENT`** | **`ABSENT`** |
| `cd /workspace && ... > solution.py` exit code | **`0` (silent decoy write!)** | **`1` (fail fast)** |
| Tracked `pwd` write captured in `env.get_diff()` | `true` | `true` |
| `_append_worktree_diff` notice on 0-byte coder | `adopt_agent can apply these changes` | `WARNING: no worktree changes were captured (0-byte diff)` |
| `adopt_agent(0, 1)` reply on 0-byte coder | `Adopted coder aid=1. Spawn a fresh tester...` | `Coder aid=1 produced no worktree changes (0-byte diff); nothing was applied...` |

## 4. End-to-End LLM Same-Condition Before vs After Evaluation (18 vs 18 Runs)

Identical unmodified Gen-0 default Team (`configs/seed/`), identical 6 held-out Polyglot tasks × 3 independent repetitions, identical `deepseek-flash` (`temperature=0.2`), identical `250,000` token budget, identical Docker image `oc-py311-pytest:1`. Only the OpenCollab git checkout changed (`0d041fa` vs `8539c2b`).

Ledgers: `results/heldout.jsonl` (`arm == "team_gen0"`) vs `results/after_fix_team_gen0.jsonl`.

| Metric | Before Fix (`0d041fa`) | After Fix (`8539c2b`) | Delta |
|---|---:|---:|---:|
| **Full-Task Pass Rate (3-rep Mean ± SD)** | **2/18 (11.1% ± 19.2%)** | **9/18 (50.0% ± 0.0%)** | **+38.9 pp (4.5×)** |
| **Mean Hidden Subtest Pass Rate** | **27.1%** | **87.0%** | **+59.9 pp** |
| **Silent Empty `adopt_agent` Calls** | **23/30 (76.7%)** | **0/17 (0.0%)** | **-76.7 pp (eliminated)** |
| **Mean Tokens / Run** | 205,079 | 195,076 | -4.9% |
| **Mean Wall-Clock Time / Run** | 112.2 s | 92.6 s | **-17.5%** |

### Per-Task Recovery (`team_gen0`, 3 Repetitions Each)

| Task | Before Fix (`0d041fa`) | After Fix (`8539c2b`) | Representative Trajectory |
|---|---:|---:|---|
| `affine-cipher` | 1/3 | **3/3** | — |
| `book-store` | 0/3 (0/20) | **3/3 (20/20)** | `failure_team_gen0_decoy_workspace_book_store.json` vs `success_after_fix_team_gen0_book_store.json` |
| `grep` | 1/3 | **3/3** | — |
| `connect` | 0/3 (0/10) | 0/3 (6/10, 9/10, 9/10) | Subtests jumped from 0/10 to 8/10 avg |
| `scale-generator` | 0/3 (0/17) | 0/3 (16/17, 12/17, 0/17) | Subtests jumped from 0/17 to 16/17 peak |
| `phone-number` | 0/3 | 0/3 (18/21, 19/21, 18/21) | Reaches single-agent model ceiling (~19/21) |
