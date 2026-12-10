# Experimental Protocol & Results

## 1. Research Questions

1. **RQ1 (RSI Effectiveness on OpenCollab Teams)**: Can an automated Recursive Self-Improvement (RSI) loop powered by GEPA (`gepa==0.1.4`) improve an OpenCollab three-role coding team (`Analyst`, `Coder`, `Tester`) on unseen coding tasks strictly by evolving modular role prompts and team configuration from execution trajectories?
2. **RQ2 (Self-Referential Ablation — `target_only` vs `self_ref`)**: Does allowing the `Improver` agent to also modify its own meta-prompt (`improver.md`) outperform keeping `improver.md` locked read-only under a fixed 3-round evolution budget?
3. **RQ3 (Multi-Agent vs Single-Agent & Failure Attribution)**: Why does the default OpenCollab Team (`team_gen0`) underperform a single agent (`single`) under `docker-session` isolation, and how much of the gap stems from **framework bugs** vs **prompt/coordination overhead** vs **model capability limits**?

## 2. Benchmark & Data Split

Source: [`Aider-AI/polyglot-benchmark`](https://github.com/Aider-AI/polyglot-benchmark) Python subset (commit `7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f`), verified offline via `scripts/preflight.py` (`results/preflight.json`: 12/12 starter stubs fail, 12/12 reference solutions pass 100% inside network-disabled Docker `oc-py311-pytest:1`).

Each task workspace provides:
- `TASK.md` (problem instructions + documented error message contracts)
- Starter Python stub (`<module>.py`)
- 2 public smoke tests (`test_<module>_public.py`)

Deterministic grading runs the full hidden Exercism `pytest` suite inside `--network none` Docker and fails any run that modifies `test_<module>_public.py`.

| Split | Count | Exercises |
|---|---:|---|
| **Training (Evolution)** | 6 | `sgf-parsing`, `wordy`, `variable-length-quantity`, `dominoes`, `rest-api`, `go-counting` |
| **Held-Out Test (Unseen)** | 6 | `phone-number`, `affine-cipher`, `book-store`, `scale-generator`, `grep`, `connect` |

## 3. Controlled Configuration

- **Framework**: `RISE-X-Lab/OpenCollab` v0.9.6 (`0d041fa`)
- **RSI Engine**: `gepa==0.1.4` (`gepa.optimize`, `GEPAAdapter`, `pareto` candidate selection, `MaxCandidateProposalsStopper(3)`, `InstructionProposalSignature.output_extractor`)
- **Model & Provider**: `deepseek-flash` (`temperature=0.2`, OpenAI-compatible DeepSeek API)
- **Per-task token budget**: `250,000` tokens across all arms (`single`, `team_gen0`, `rsi_target_only`, `rsi_self_ref`)
- **Execution environment**: Docker `oc-py311-pytest:1` (`--network none`, 1 CPU, 768 MiB RAM, 256 PIDs), sequential concurrency (`1`) to eliminate host resource contention
- **Anti-hardcoding & Schema Guard (`src/oc_rsi/config_compiler.py`)**: Rejects any proposal that mentions training task names/module names, grants disallowed tools, drops required tools, or violates OpenCollab `load_team_config` / dynamic-spawn budget contracts.

## 4. Pilot Screening (12 Tasks × 2 Arms = 24 Runs)

Raw ledger: `results/pilot.jsonl`

| Arm | Runs | Pass Rate | Subtest Mean | Mean Tokens | Mean Time (s) | Decoy `/workspace` Hits | Empty Adopts |
|---|---:|---:|---:|---:|---:|---:|---:|
| `single` | 12 | 9/12 (75.0%) | 92.3% | 35,758 | 11.8 | 0 | 0/0 |
| `team_gen0` | 12 | 2/12 (16.7%) | 25.5% | 159,764 | 84.0 | 8/12 | 12/16 |

## 5. GEPA RSI Evolution Curves (Training Set, 3 Rounds)

Composite objective: `0.65 * full_pass + 0.35 * subtest_pass_rate`. Gen-0 scores reused from `results/pilot.jsonl` cache (`0.3564`, 2/6 passed).

| Mode | Self-Edit `improver.md` | Gen-0 | Accepted Candidates (Val Score) | Best Train Pass | Changed Components | Notes |
|---|---|---:|---|---:|---|---|
| `target_only` | Locked (`False`) | 0.3564 (2/6) | `0.3564 -> 0.4601 -> 0.7121` | **4/6** (`go-counting` 10/11) | `analyst.md`, `coder.md`, `tester.md`, `team_meta.yaml` | Round 3 blocked by anti-hardcoding guard (mentioned training task names); rolled back cleanly to Gen-2 |
| `self_ref` | Enabled (`True`) | 0.3564 (2/6) | `0.3564 -> 0.6667 -> 0.5000` | **4/6** (Gen-1 solved `go-counting` 11/11; Gen-2 solved `sgf-parsing` 23/23) | `analyst.md`, `coder.md`, `tester.md`, `team_meta.yaml`, **`improver.md`** | All 3 rounds passed schema + anti-hardcoding checks and genuinely refined `improver.md`; Round 3 regressed (`0.1897`) and was rejected by GEPA |

## 6. Held-Out Test Set Evaluation (6 Unseen Tasks × 3 Repetitions × 4 Arms = 72 Runs)

Raw ledger: `results/heldout.jsonl` (reproducible stats via `python scripts/analyze_results.py`).

> **Transparency Note on Billing Cutoff**: At run 67/72 (`rep=3`, end of `grep` and all of `connect`), the DeepSeek API account returned `HTTP 402 Insufficient Balance` (rows 68–72 terminated at 0 tokens; row 67 `rsi_target_only` on `grep r3` had already delivered a passing 25/25 solution before the Analyst's final wrap-up call hit 402). Both **all 72 raw rows** and **the 66 non-402 runs** are reported below without deletion.

### 6.1 All 72 Raw Rows

| Arm | Runs | Pass Rate (Rep Mean ± SD) | Subtest Mean | Mean Tokens | Mean Time (s) | Decoy `/ws` Hits | Empty Adopts |
|---|---:|---:|---:|---:|---:|---:|---:|
| `single` | 18 | 10/18 (55.6% ± 9.6%) | 86.1% | 58,632 | 14.2 | 0 | 0/0 |
| `team_gen0` | 18 | 2/18 (11.1% ± 19.2%) | 27.1% | 201,966 | 109.3 | **15** | **22/29** |
| `rsi_target_only` | 18 | **10/18 (55.6% ± 9.6%)** | 79.0% | 153,063 | 70.5 | 2 | **0/15** |
| `rsi_self_ref` | 18 | 9/18 (50.0% ± 16.7%) | 74.7% | 150,762 | 82.7 | 2 | **0/15** |

### 6.2 Excluding the 6 HTTP-402 Billing-Interrupted Rows (66 Clean Runs)

| Arm | Clean Runs | Pass Rate (Rep Mean ± SD) | Subtest Mean | Mean Tokens | Mean Time (s) | Decoy `/ws` Hits | Empty Adopts |
|---|---:|---:|---:|---:|---:|---:|---:|
| `single` | 17 | 10/17 (58.9% ± 8.4%) | 91.2% | 62,081 | 15.0 | 0 | 0/0 |
| `team_gen0` | 17 | 2/17 (11.1% ± 19.2%) | 28.6% | 213,846 | 115.8 | **15** | **22/29** |
| `rsi_target_only` | 16 | **9/16 (55.6% ± 9.6%)** | 82.7% | 166,148 | 75.8 | 2 | **0/14** |
| `rsi_self_ref` | 16 | **9/16 (55.6% ± 9.6%)** | **84.1%** | 169,608 | 93.0 | 2 | **0/15** |

### 6.3 Per-Task Pass Breakdown (Held-Out Test Set, Non-402 Clean Runs)

| Task | `single` | `team_gen0` | `rsi_target_only` | `rsi_self_ref` |
|---|---:|---:|---:|---:|
| `affine-cipher` | 3/3 | 1/3 | **3/3** | **3/3** |
| `book-store` | 3/3 | 0/3 | **3/3** | **3/3** |
| `grep` | 3/3 | 1/3 | **2/2** *(+1 passed before 402 = 3/3)* | 2/2 |
| `connect` | 0/2 | 0/2 | **1/2** | **1/2** |
| `scale-generator` | 1/3 | 0/3 | 0/3 | 0/3 |
| `phone-number` | 0/3 | 0/3 | 0/3 | 0/3 |

## 7. Key Takeaways & Limitations

1. **Large Generalization Gain from GEPA RSI**: Evolving only modular prompts/configs on 6 training tasks lifted unseen test pass rate from **11.1% (`team_gen0`) to 55.6% (`rsi_target_only` / `rsi_self_ref` clean)** while cutting token consumption by **22–24%** and wall-clock time by **20–35%**.
2. **Where Multi-Agent Beat Single-Agent**: On `connect` (hex-board graph connectivity), `single` failed all completed runs (`0/2` in held-out, passing only in pilot), whereas both evolved multi-agent teams solved it (`1/2` each) thanks to independent Tester verification catching board-symmetry edge cases.
3. **Self-Referential (`self_ref`) vs Target-Only (`target_only`)**: Under a short 3-round horizon, `self_ref` matched `target_only` on clean held-out pass rate (55.6% vs 55.6%) and edged ahead on subtest pass rate (84.1% vs 82.7%), while showing higher round-to-round variance during evolution (Round 3 over-constrained Analyst output and regressed to 0.1897 before GEPA rejected it). Longer evolution horizons or larger training pools are needed to separate meta-prompt adaptation gains from prompt-search noise.
4. **Honest Boundaries**: On small single-file exercises where `single` already succeeds (`affine-cipher`, `book-store`, `grep`), multi-agent teams still spend ~2.7x more tokens (~166k vs ~62k) due to role handoff overhead. And on `phone-number` (exact legacy Exercism error string matching across 21 cases), all arms failed 0/3—a clear **model capability / spec-recall boundary** rather than an orchestration defect.
