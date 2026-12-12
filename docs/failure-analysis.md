# Failure Attribution & Trajectory Analysis

A core goal of this study is rigorously separating **framework bugs**, **model capability limits**, and **user/configuration errors** using raw OpenCollab trajectories (`trajectory.jsonl`) and deterministic grading logs.

## 1. Taxonomy of Observed Failures

| Category | Root Cause | Evidence in Our Experiments | Fixable via Prompt/RSI? | True Fix Layer |
|---|---|---|---|---|
| **Framework Bug #1 (Primary)** | `DockerIsolationPool._create_owner` creates a writable decoy repo at `/workspace` while tracking `/tmp/opencollab-candidate-*` | **8/12** pilot `team_gen0` runs and **16/18** held-out `team_gen0` runs had Coders edit `/workspace` via `bash` and yield 0-byte `worktree_changes` | Partially mitigated (RSI gave Coder `file_write` & explicit `apply_patch` habits, dropping empty adopts from 23/30 to 0/16, though 2/18 runs still touched `/workspace`) | **Framework patch** (`docker_isolation.py`) |
| **Framework Bug #2 (Compounding)** | `_scheduler_team.py` `adopt_agent()` silently returns `"Adopted coder aid=X. Spawn a fresh tester..."` when diff is 0 bytes | **12/16 (75.0%)** pilot and **23/30 (76.7%)** held-out `team_gen0` adoptions applied 0 bytes and triggered futile Coder->Tester retry loops until 250k budget exhaustion | No (Analyst trusts framework tool output) | **Framework patch** (`_scheduler_team.py`) |
| **Framework Limitation #3 (Secondary)** | `session_run.py:784` immediately stops a session on `finish_reason="length"` (`output truncated`) with zero retry (unlike `empty_stop`) | Observed on `dominoes` and `sgf-parsing` where Analyst produced 0 handoffs and terminated at step 2–3 (`examples/trajectories/failure_team_gen0_analyst_truncation_dominoes.json`) | Mitigated via RSI concise-planning & early-spawn instructions | Framework retry/recovery option |
| **Configuration Error (Caught & Fixed During Development)** | Improver v1 added per-role `budget: {tokens: ...}` in `team_meta.yaml` while runner passed SDK `budget=250000` with `prebuild_team=False` | Eval #5 & #7 in archived `runs/evolve_target_only_v1_budget_err` crashed in 0.02s with `ValueError: the team file declares per-role token budgets...` | N/A (harness/validator gap) | **Project validator** (`config_compiler.py`) |
| **Model Capability Limit** | `deepseek-flash` misses subtle domain edge cases or exact legacy error strings even with full visibility | `phone-number` failed **0/3** across all 4 arms (including `single` at 19/21 subtests); `scale-generator` failed 0/3 on teams and 2/3 on `single` | Marginal | Stronger base model or richer test spec |

## 2. Walkthrough of Representative Sanitized Trajectories

All five sanitized trajectories are saved under `examples/trajectories/`:

1. **Framework Bug Failure — `failure_team_gen0_decoy_workspace_book_store.json`** (`team_gen0`, `book-store`, `0/20`, 246,355 tokens):
   - Analyst spawns Coder (`aid=1`).
   - Coder uses `bash` (`cd /workspace && ...`), writes a working solution to `/workspace/book_store.py`, runs `pytest` inside `/workspace` and reports tests passing.
   - `worktree_changes` records `aid=1, files=[], diff_chars=0` because OpenCollab tracks `/tmp/opencollab-candidate-*`.
   - Analyst calls `adopt_agent(1)` -> OpenCollab replies `"Adopted coder aid=1. Spawn a fresh tester to verify the delivery workspace."`
   - Tester (`aid=2`) inspects the unchanged stub in delivery workspace -> `FAIL` (`NotImplementedError`).
   - Cycle repeats across 3 Coders and 2 Testers until the 250k budget is exhausted.

2. **RSI Recovery on the Same Task — `success_rsi_target_only_book_store.json`** (`rsi_target_only`, `book-store`, `20/20`, 199,155 tokens):
   - Evolved `team_meta.yaml` granted Coder `file_write` and `git_diff` (within allowed tool bounds), and evolved `analyst.md`/`coder.md` enforced fast delegation, workspace-local edits (`apply_patch`/`file_write`), and mandatory public test verification.
   - Coder edits the tracked worktree directly, `adopt_agent` delivers a non-empty patch, Tester verifies cleanly, and hidden tests pass `20/20`.

3. **Multi-Agent Advantage Case — `success_rsi_self_ref_connect_r2.json`** (`rsi_self_ref`, `connect`, `10/10`, 171,831 tokens):
   - Single-agent baseline failed `0/3` held-out runs on `connect`.
   - In `rsi_self_ref`, Analyst decomposed the specification cleanly, Coder implemented hex-grid BFS, and Tester explicitly checked board edge/corner connectivity before issuing `PASS`, achieving `10/10` on hidden tests.

4. **Analyst Output-Truncation Failure — `failure_team_gen0_analyst_truncation_dominoes.json`** (`team_gen0`, `dominoes`, `6/13` starter baseline, 13,227 tokens):
   - Analyst hit `output truncated: provider reached its generation limit` on step 2 before any `spawn_agent` call (`handoffs=[]`, `worktree_changes=[]`).
   - The reflective RSI loop specifically identified this failure bucket in both `target_only` and `self_ref` and resolved it by enforcing short recon turns and immediate Coder delegation.

5. **Same-Condition After-Fix Recovery — `success_after_fix_team_gen0_book_store.json`** (`team_gen0` on patched `8539c2b`, `book-store`, `20/20`):
   - Same unmodified Gen-0 prompt where `0d041fa` scored `0/20`.
   - When Coder probes `/workspace`, it fails fast because the decoy repo no longer exists; Coder immediately edits its real `pwd`, `adopt_agent` delivers the real diff (`0` empty adopts), and hidden tests pass `20/20`.
