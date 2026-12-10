# oc-rsi-team: Recursive Self-Improvement for OpenCollab Multi-Agent Coding Teams

An end-to-end multi-agent engineering and controlled evaluation project built on [`RISE-X-Lab/OpenCollab`](https://github.com/RISE-X-Lab/OpenCollab) (v0.9.6), integrating the open-source reflective evolution engine [`gepa==0.1.4`](https://github.com/gepa-ai/gepa) and Python coding exercises from [`Aider-AI/polyglot-benchmark`](https://github.com/Aider-AI/polyglot-benchmark).

## Overview

### Architecture & Role Separation

1. **Modular Target Team (`configs/seed/`)**:
   OpenCollab's default three-role software engineering team is decomposed into independently evolvable files compiled and schema-validated into `team.yaml` (`src/oc_rsi/config_compiler.py`):
   - `prompts/analyst.md` — Entry planner (`isolation: shared`, `file_read`, `grep`, `spawn_agent`, `adopt_agent`); decomposes tasks, dispatches Coders, adopts diffs, and orchestrates verification.
   - `prompts/coder.md` — Isolated implementer (`docker-session` worktree); implements edits and runs public smoke tests.
   - `prompts/tester.md` — Independent verifier (`docker-session` worktree); verifies imports, runs tests, checks uncovered edge cases, and returns strict `PASS`/`FAIL`.
   - `team_meta.yaml` — Topology, tool allowlists, isolation mode, and context policy.
2. **GEPA Recursive Self-Improvement Loop (`src/oc_rsi/gepa_rsi.py`, `src/oc_rsi/evolution.py`)**:
   - **Improver role (`prompts/improver.md`)**: Implemented as a custom `ProposalFn` plugged into `gepa.optimize()` (`GEPAAdapter` + `pareto` candidate selection + `MaxCandidateProposalsStopper` + `InstructionProposalSignature.output_extractor`).
   - Reads sanitized training trajectories (`worktree_changes`, `coder_tool_stats`, `coder_bash_samples`, `handoffs`, `tool_errors`, `tester_verdicts`) plus hidden-test diagnostic summaries (error classes and failing test names only — never hidden test source).
   - Enforces strict schema validation, tool-permission bounds, and anti-hardcoding checks before evaluation; keeps candidate updates only when training composite score improves.
3. **Controlled Self-Referential Ablation**:
   - **`target_only` (`allow_self_edit=False`)**: Improver may edit `{analyst.md, coder.md, tester.md, team_meta.yaml}`; `improver.md` is locked read-only.
   - **`self_ref` (`allow_self_edit=True`)**: Improver may also edit its own `improver.md` based on meta-feedback from prior acceptance/rollback rounds.

### Why Multi-Agent?

Independent separation between **planning (`Analyst`)**, **implementation (`Coder`)**, and **adversarial verification (`Tester`)** inside isolated Docker worktrees prevents a single agent from rubber-stamping its own implementation, while **outer-loop reflection (`Improver`)** diagnoses systematic cross-task collaboration breakdowns that no single-task session can observe. Our controlled evaluation also documents honestly where multi-agent overhead does *not* pay off (simple single-file tasks where a single agent solves in ~62k tokens vs ~166k tokens for a team).

---

## Key Results (Held-Out Unseen Test Set)

Evaluated on **6 unseen Polyglot Python tasks** (`phone-number`, `affine-cipher`, `book-store`, `scale-generator`, `grep`, `connect`) × **3 repetitions** under fixed conditions (`deepseek-flash`, `temperature=0.2`, `250,000` token budget, network-disabled Docker `oc-py311-pytest:1`).

| Arm | Clean Runs (Non-402) | Pass Rate (Rep Mean ± SD) | Subtest Mean | Mean Tokens | Mean Time (s) | Decoy `/ws` Hits | Empty Adopts |
|---|---:|---:|---:|---:|---:|---:|---:|
| `single` (Single-Agent Baseline) | 17 | 10/17 (58.9% ± 8.4%) | 91.2% | 62,081 | 15.0 | 0 | 0/0 |
| `team_gen0` (Default OpenCollab Team) | 17 | 2/17 (11.1% ± 19.2%) | 28.6% | 213,846 | 115.8 | **15** | **22/29** |
| `rsi_target_only` (GEPA 3-round, locked Improver) | 16 | **9/16 (55.6% ± 9.6%)** | 82.7% | 166,148 | 75.8 | 2 | **0/14** |
| `rsi_self_ref` (GEPA 3-round, self-editing Improver) | 16 | **9/16 (55.6% ± 9.6%)** | **84.1%** | 169,608 | 93.0 | 2 | **0/15** |

*(All 72 raw rows — including 6 final rows interrupted by DeepSeek HTTP 402 Insufficient Balance — are preserved in `results/heldout.jsonl` and reported alongside clean runs in `docs/experimental-protocol.md`.)*

---

## Confirmed OpenCollab Framework Bug & Patch

While investigating why `team_gen0` collapsed to 11.1% pass rate under `docker-session` isolation, trajectory forensics uncovered two compounding runtime bugs in OpenCollab v0.9.6 (`0d041fa`):

1. **Writable decoy `/workspace` repo (`opencollab/adapters/docker_isolation.py:78-88`)**: `DockerIsolationPool._create_owner` imports the backing git snapshot into `/workspace` (the default of `DockerEnvironment`) while creating each agent's tracked worktree under `/tmp/opencollab-candidate-<uuid>`. Coders running `cd /workspace && ...` silently edit the decoy copy and produce **0-byte** `worktree_changes` diffs (observed in **15/17** clean held-out `team_gen0` runs).
2. **Silent empty adoption (`opencollab/application/_scheduler_team.py:573, 639-658`)**: `adopt_agent` skips `if patch.strip():` as a no-op yet still returns `"Adopted coder aid=X. Spawn a fresh tester to verify the delivery workspace."` (**22/29** adoptions in `team_gen0` held-out runs).

- **Zero-API offline reproduction**: `reproductions/repro_docker_decoy_workspace.py` and `reproductions/verify_fix_offline.py`
- **Scoped patch**: `patches/opencollab-decoy-workspace-and-empty-adopt.patch` (4 files, +58/-2 lines, `ruff check` clean, **61/61** OpenCollab real-Docker & adoption tests passing)
- **Full bug report draft**: `docs/issue-report.md`
- **Before/After verification details**: `docs/framework-improvement.md`

---

## Repository Layout

```text
oc-rsi-team/
├── configs/
│   ├── seed/                    # Gen-0 modular prompts & team_meta.yaml
│   ├── evolved_target_only/     # Best GEPA candidate (improver.md locked)
│   └── evolved_self_ref/        # Best GEPA candidate (improver.md self-edited)
├── src/oc_rsi/
│   ├── benchmark.py             # Polyglot workspace prep & Docker hidden-test grader
│   ├── config_compiler.py       # Modular YAML compiler, schema & anti-hardcoding guard
│   ├── trace_analyzer.py        # Trajectory forensics (tokens, worktree diffs, handoffs)
│   ├── runner.py                # OpenCollab SDK single/team runner with Docker isolation
│   ├── gepa_rsi.py              # GEPA GEPAAdapter & RecursiveImproverProposer
│   └── evolution.py             # GEPA optimize driver (Pareto selection, Gen-0 cache)
├── scripts/
│   ├── preflight.py             # Offline 12-task benchmark verification
│   ├── run_experiment.py        # CLI for pilot, evolve, and eval (dry-run by default)
│   └── analyze_results.py       # Zero-API deterministic stats generator
├── reproductions/
│   ├── repro_docker_decoy_workspace.py  # Minimal zero-API bug repro
│   └── verify_fix_offline.py            # Zero-API Before/After patch verifier
├── patches/
│   └── opencollab-decoy-workspace-and-empty-adopt.patch
├── examples/trajectories/       # Sanitized representative success & failure traces
├── results/                     # Raw JSONL ledgers, evolution summaries, verify JSONs
├── docs/
│   ├── experimental-protocol.md
│   ├── failure-analysis.md
│   ├── framework-improvement.md
│   └── issue-report.md
└── tests/
    └── test_oc_rsi.py           # Offline unit + end-to-end mock GEPA ablation tests
```

## Quick Start (Zero-API Verification)

```bash
# 1. Run offline unit & mock GEPA ablation tests
PYTHONPATH=src .venv/bin/pytest -q tests/test_oc_rsi.py

# 2. Reproduce all tables from saved raw JSONL ledgers (zero API calls)
.venv/bin/python scripts/analyze_results.py

# 3. Verify the OpenCollab framework bug / fix offline (requires Docker image oc-py311-pytest:1)
.venv/bin/python reproductions/verify_fix_offline.py

# 4. Dry-run experiment commands (omit --execute to inspect plan without spending API tokens)
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py evolve --mode self_ref --rounds 3
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py eval --arms single team_gen0 rsi_target_only rsi_self_ref --reps 3
```
