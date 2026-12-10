# Experimental Protocol & Results

## 1. Research Questions

1. **RQ1 (RSI Effectiveness on OpenCollab Teams)**: Can an automated Recursive Self-Improvement (RSI) loop powered by GEPA (`gepa==0.1.4`) improve an OpenCollab three-role coding team (`Analyst`, `Coder`, `Tester`) on unseen coding tasks strictly by evolving modular role prompts and team configuration from execution trajectories?
2. **RQ2 (Self-Referential Ablation — `target_only` vs `self_ref`)**: Does allowing the `Improver` agent to also modify its own meta-prompt (`improver.md`) outperform keeping `improver.md` locked read-only under a fixed 3-round evolution budget?
3. **RQ3 (Decomposing Multi-Agent Failures — Framework Bug vs Prompt Coordination vs Model Limit)**: Why does the default OpenCollab Team (`team_gen0`) collapse to 11.1% under `docker-session` isolation, and how much is recovered by a scoped framework fix vs RSI prompt evolution?

## 2. Benchmark & Data Split

Source: [`Aider-AI/polyglot-benchmark`](https://github.com/Aider-AI/polyglot-benchmark) Python subset (commit `7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f`), verified offline via `scripts/preflight.py` (`results/preflight.json`: 12/12 starter stubs fail, 12/12 reference solutions pass 100% inside network-disabled Docker `oc-py311-pytest:1`).

Each task workspace provides `TASK.md`, the starter Python stub (`<module>.py`), and 2 public smoke tests (`test_<module>_public.py`). Deterministic grading runs the full hidden Exercism `pytest` suite inside `--network none` Docker and rejects any run that edits `test_<module>_public.py`.

| Split | Count | Exercises |
|---|---:|---|
| **Training (Evolution)** | 6 | `sgf-parsing`, `wordy`, `variable-length-quantity`, `dominoes`, `rest-api`, `go-counting` |
| **Held-Out Test (Unseen)** | 6 | `phone-number`, `affine-cipher`, `book-store`, `scale-generator`, `grep`, `connect` |

## 3. Controlled Configuration

- **Framework**: `RISE-X-Lab/OpenCollab` v0.9.6 (`0d041fa` baseline; `8539c2b` patched branch for After-Fix evaluation)
- **RSI Engine**: `gepa==0.1.4` (`gepa.optimize`, `GEPAAdapter`, `pareto` candidate selection, `MaxCandidateProposalsStopper(3)`, `InstructionProposalSignature.output_extractor`)
- **Model & Provider**: `deepseek-flash` (`temperature=0.2`, OpenAI-compatible DeepSeek API)
- **Per-task token budget**: `250,000` tokens across all arms
- **Execution environment**: Docker `oc-py311-pytest:1` (`--network none`, 1 CPU, 768 MiB RAM, 256 PIDs), sequential concurrency (`1`)
- **Anti-hardcoding & Schema Guard (`src/oc_rsi/config_compiler.py`)**: Rejects any proposal that mentions training task names/module names, grants disallowed tools, drops required tools, or violates OpenCollab `load_team_config` / dynamic-spawn budget contracts.

## 4. Pilot Screening (12 Tasks × 2 Arms = 24 Runs)

Raw ledger: `results/pilot.jsonl`

| Arm | Runs | Pass Rate | Subtest Mean | Mean Tokens | Mean Time (s) | Decoy `/workspace` Hits | Empty Adopts |
|---|---:|---:|---:|---:|---:|---:|---:|
| `single` | 12 | 9/12 (75.0%) | 92.3% | 35,758 | 11.8 | 0 | 0/0 |
| `team_gen0` | 12 | 2/12 (16.7%) | 25.5% | 159,764 | 84.0 | 8/12 | 12/16 (75.0%) |

## 5. GEPA RSI Evolution Curves (Training Set, 3 Rounds)

Composite objective: `0.65 * full_pass + 0.35 * subtest_pass_rate`. Gen-0 scores reused from `results/pilot.jsonl` cache (`0.3564`, 2/6 passed).

| Mode | Self-Edit `improver.md` | Gen-0 | Accepted Candidates (Val Score) | Best Train Pass | Changed Components | Notes |
|---|---|---:|---|---:|---|---|
| `target_only` | Locked (`False`) | 0.3564 (2/6) | `0.3564 -> 0.4601 -> 0.7121` | **4/6** (`go-counting` 10/11) | `analyst.md`, `coder.md`, `tester.md`, `team_meta.yaml` | Round 3 blocked by anti-hardcoding guard (mentioned training task names); rolled back cleanly to Gen-2 |
| `self_ref` | Enabled (`True`) | 0.3564 (2/6) | `0.3564 -> 0.6667 -> 0.5000` | **4/6** (Gen-1 solved `go-counting` 11/11; Gen-2 solved `sgf-parsing` 23/23) | `analyst.md`, `coder.md`, `tester.md`, `team_meta.yaml`, **`improver.md`** | All 3 rounds passed schema + anti-hardcoding checks and genuinely refined `improver.md`; Round 3 regressed (`0.1897`) and was rejected by GEPA |

## 6. Held-Out Test Set Evaluation (6 Unseen Tasks × 3 Repetitions = 72 + 18 = 90 Clean Runs)

Raw ledgers: `results/heldout.jsonl` (72/72 clean runs on unmodified `0d041fa`) and `results/after_fix_team_gen0.jsonl` (18/18 clean runs on patched `8539c2b`). Reproducible zero-API stats via `python scripts/analyze_results.py`.

### 6.1 Summary Table Across All Arms

| Arm | OpenCollab Commit | Runs | Pass Rate (Rep Mean ± SD) | Subtest Mean | Mean Tokens | Mean Time (s) | Decoy `/ws` Hits | Empty Adopts |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `single` | `0d041fa` | 18 | 10/18 (55.6% ± 9.6%) | 91.1% | 72,156 | 15.8 | 0 | 0/0 |
| `team_gen0` (Before Fix) | `0d041fa` | 18 | 2/18 (11.1% ± 19.2%) | 27.1% | 205,079 | 112.2 | **16** | **23/30 (76.7%)** |
| `team_gen0` (After Fix) | `8539c2b` | 18 | **9/18 (50.0% ± 0.0%)** | **87.0%** | 195,076 | 92.6 | 4* | **0/17 (0.0%)** |
| `rsi_target_only` | `0d041fa` | 18 | **11/18 (61.1% ± 9.6%)** | 84.6% | 171,655 | 77.2 | 2 | **0/16 (0.0%)** |
| `rsi_self_ref` | `0d041fa` | 18 | **10/18 (55.6% ± 9.6%)** | 85.3% | 175,791 | 90.8 | 2 | **0/17 (0.0%)** |

*\*Note on `Decoy /ws Hits` in `after_fix_team_gen0`: our heuristic flags any run where a Coder's bash log mentions `/workspace` AND any Coder session in the run produced 0-byte diff. After the fix, `/workspace` no longer contains a decoy repo, so `cd /workspace` fails fast with exit code 1 and the Coder immediately falls back to its real `pwd`, resulting in **0/17** empty adoptions and **50.0% ± 0.0%** deterministic pass rate.*

### 6.2 Per-Task Pass Breakdown (Held-Out Test Set, 3 Independent Repetitions)

| Task | `single` | `team_gen0` (Before Fix) | `team_gen0` (After Fix) | `rsi_target_only` | `rsi_self_ref` |
|---|---:|---:|---:|---:|---:|
| `affine-cipher` | 3/3 | 1/3 | **3/3** | **3/3** | **3/3** |
| `book-store` | 3/3 | 0/3 | **3/3** | **3/3** | **3/3** |
| `grep` | 3/3 | 1/3 | **3/3** | **3/3** | **3/3** |
| `connect` | 0/3 | 0/3 | 0/3 | **2/3** | **1/3** |
| `scale-generator` | 1/3 | 0/3 | 0/3 | 0/3 | 0/3 |
| `phone-number` | 0/3 | 0/3 | 0/3 | 0/3 | 0/3 |
| **Total** | **10/18 (55.6%)** | **2/18 (11.1%)** | **9/18 (50.0%)** | **11/18 (61.1%)** | **10/18 (55.6%)** |

## 7. Key Takeaways & Limitations

1. **Two-Layer Performance Decomposition (`11.1% -> 50.0% -> 61.1%`)**:
   - **Layer 1 (OpenCollab Framework Fix alone)**: Removing the writable `/workspace` decoy and reporting empty `adopt_agent` diffs lifts unmodified `team_gen0` from **11.1% ± 19.2% to 50.0% ± 0.0%** (**+38.9 pp**, subtest mean **27.1% → 87.0%**, empty adopts **76.7% → 0.0%**, latency **-17.5%**).
   - **Layer 2 (GEPA RSI Prompt/Config Evolution)**: Even on top of unpatched OpenCollab, `rsi_target_only` reaches **61.1% ± 9.6%**, beating both `team_gen0 (After Fix)` (**50.0%**) and the `single` baseline (**55.6%**) by solving `connect` **2/3** (where `single` and un-evolved teams both scored **0/3**) while further lowering mean tokens to 171.7k and latency to 77.2s.
2. **Self-Referential (`self_ref`) vs Target-Only (`target_only`)**: Under a short 3-round horizon, `target_only` led slightly on full-task pass rate (**61.1% vs 55.6%**, driven by `connect` 2/3 vs 1/3) while `self_ref` edged ahead slightly on subtest pass rate (**85.3% vs 84.6%**) and genuinely evolved its own `improver.md` diagnostic taxonomy. Jointly optimizing meta-prompts over only 3 rounds introduces higher exploration variance (Round 3 regressed to 0.1897 on training before GEPA rejected it).
3. **Honest Boundaries**:
   - On simple single-file tasks (`affine-cipher`, `book-store`, `grep`), `single` uses ~2.4× fewer tokens (72k vs 172k) and ~5× less wall-clock time (15.8s vs 77.2s).
   - On `phone-number`, all 5 configurations failed **0/3** (hovering around 18–19/21 subtests due to exact legacy Exercism error-string wording)—a clear **model capability / spec-recall limit**, not an orchestration defect.
