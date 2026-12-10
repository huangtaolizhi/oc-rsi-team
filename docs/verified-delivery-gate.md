# Verified Delivery Gate: A Runtime Collaboration Protocol for OpenCollab

## 1. Motivation: The "Trust-on-Self-Report" Flaw in Multi-Agent Coding Teams

In OpenCollab's default `Team` orchestration (`Analyst -> Coder -> adopt_agent -> Tester`), adoption follows an **adopt-first, verify-later** flow driven by implicit trust in agent self-reports:
1. A Coder finishes in an isolated worktree and writes a text claim (`"All tests passed"`).
2. The Analyst calls `adopt_agent(aid)` **before** any independent check, immediately mutating the team's delivery workspace.
3. Only afterward is a Tester spawned to inspect the already-mutated delivery workspace.

In real runs, this architecture exposes four systemic failure modes:
- **Silent 0-byte no-op delivery**: Coder edits an untracked path (e.g., `/workspace` decoy) and reports success; `adopt_agent` silently applies 0 bytes and sends Tester to verify an unchanged stub (`23/30 = 76.7%` of adoptions in unpatched `team_gen0`).
- **Protected-file tampering**: Coder weakens or modifies public test files to make checks pass, and `adopt_agent` merges the tampered test straight into the delivery workspace.
- **Unverified broken merges**: Defective implementations land in the delivery workspace; if the team later runs out of budget or stops, the host repository is left corrupted (**8/17** mutated workspaces in `team_gen0` after-fix and **5/16** in `rsi_target_only` left failing code on disk).
- **TOCTOU / stale verification**: A Coder modifies files after an earlier check, yet no cryptographic binding invalidates the stale approval.

## 2. Protocol Design (`Verified Delivery Gate`)

Rather than relying on fragile prompt reminders, **Verified Delivery Gate** elevates delivery integrity into a first-class OpenCollab runtime state machine (`patches/opencollab-verified-delivery-gate.patch`, commits `8539c2b` + `2fde11a`).

### 2.1 Native `team.yaml` Declaration (100% Backward Compatible)

```yaml
delivery_gate:
  mode: verified          # off (default) | receipt | verified
  verifier_role: tester   # independent role authorized to issue PASS/FAIL
  protected_paths:        # glob patterns forbidden in Coder diffs
    - "test_*_public.py"
```

### 2.2 Three Runtime Enforcement Gates

1. **Gate 1 — Structural `DeliveryReceipt` (`opencollab/domain/delivery_gate.py`)**:
   Whenever a direct Coder completes, `Scheduler._append_worktree_diff()` computes an immutable `DeliveryReceipt(coder_aid, step_count, diff_sha256, diff_chars, changed_files, protected_violations, non_empty)` and logs a `delivery_receipt` trace event.
   - Empty 0-byte diffs or edits matching `protected_paths` are immediately rejected by `adopt_agent` with `PermissionError` and traced via `delivery_gate_blocked`.
2. **Gate 2 — Isolated Pre-Adoption Candidate Verification (`spawn_agent(..., verify_aid=...)`)**:
   In `mode: verified`, `adopt_agent(coder_aid)` is blocked until an independent verifier evaluates that candidate.
   When the Analyst spawns the verifier with `verify_aid=<coder_aid>` (or omits it, triggering automatic binding to the latest unadopted structurally valid Coder), `Scheduler.spawn()` passes `source=coder_env` into `worktree_pool.acquire(role, source=source)`. The Tester executes inside an **isolated snapshot of the Coder's candidate worktree** — the delivery workspace remains completely untouched.
3. **Gate 3 — SHA-256 Receipt-Bound Atomic Adoption**:
   When the verifier finishes, the Scheduler parses its strict line-1 verdict (`PASS` / `FAIL` / `UNKNOWN`) and records a `VerificationAttestation` keyed by `(coder_aid, diff_sha256)`, emitting `delivery_gate_verdict`.
   - `adopt_agent(coder_aid)` succeeds **only** if `(coder_aid, current_receipt.diff_sha256)` has `passed=True`, emitting `delivery_gate_adopted`.
   - Any subsequent edit by the Coder changes `diff_sha256`, automatically invalidating prior `PASS` attestations.

## 3. Clean Architecture & Quality Gates

- New pure-stdlib domain module `opencollab/domain/delivery_gate.py` (168 lines)
- Config & scheduler wiring across 7 existing modules + dedicated test suite `tests/workflows/test_delivery_gate.py` (266 lines)
- **`ruff check`**: 0 errors across all modified files
- **`lint-imports` (OpenCollab Clean Architecture contracts)**: **4 kept, 0 broken** (`bootstrap > adapters > application > domain`, `domain-stdlib-only`, `public-surface`, `no-sibling-cycles`)
- **Pytest (including real Docker isolation)**: **65 passed in 110.28s (0 failed, 0 skipped)**

## 4. Two-Tier Empirical Evaluation

### 4.1 Zero-API Adversarial Evaluation (4 Trust-Failure Scenarios)

Script: `reproductions/verify_delivery_gate_adversarial.py` -> `results/verify_delivery_gate_adversarial.json`.

| Scenario | Legacy OpenCollab (`mode="off"`) | Verified Delivery Gate (`mode="verified"`) |
|---|---|---|
| `S1`: 0-byte no-op claimed success | Not blocked | **Hard-blocked (`PermissionError`)** |
| `S2`: Protected test file tampered | **Mutated delivery workspace** | **Hard-blocked (0 mutation)** |
| `S3`: Unverified broken candidate adopted | **Mutated delivery workspace** | **Hard-blocked (0 mutation)** |
| `S4`: Post-PASS mutation (TOCTOU) | **Mutated delivery workspace** | **Hard-blocked (stale SHA invalidated)** |
| **Total Delivery Corruptions** | **3 / 4** | **0 / 4 (100% prevented)** |

### 4.2 Live LLM End-to-End Evaluation (6 Held-Out Polyglot Tasks, `deepseek-flash`, 250k Budget)

Ledger: `results/verified_gate_live.jsonl` (config: `configs/verified_gate_team/team.yaml`).

| Metric / Configuration | Mutated Delivery Workspaces | Passed Hidden Tests | **Delivery Precision** | Broken / Unverified Deliveries Landed |
|---|---:|---:|---:|---:|
| `team_gen0` (Before Fix, unpatched `0d041fa`) | 6 / 18 | 2 | 33.3% | **4 broken deliveries** |
| `team_gen0` (After Fix, no gate, `8539c2b`) | 17 / 18 | 9 | 52.9% | **8 broken deliveries** |
| `rsi_target_only` (GEPA evolved, no gate) | 16 / 18 | 11 | 68.8% | **5 broken deliveries** |
| **`verified_gate_team` (Runtime Gate, `2fde11a`)** | **2 / 6** | **2** | **100.0% (2/2)** | **0 broken deliveries** |

**Live Runtime Evidence (Sanitized Trajectories)**:
- **`examples/trajectories/verified_gate_live_pass_affine_cipher.json`** (`16/16`, 38.1s, 112.6k tokens): Full runtime chain `delivery_receipt (sha=2e5f8dacd6d2)` -> isolated `tester` `delivery_gate_verdict (PASS)` -> `delivery_gate_adopted`.
- **`examples/trajectories/verified_gate_live_blocked_book_store.json`**: Coder `aid=1` failed isolated Tester check (`delivery_gate_verdict: FAIL`); when the Analyst later attempted to force-merge `adopt_agent(aid=1)` under budget pressure, the runtime gate fired **`delivery_gate_blocked`** (`Permission denied: verifier aid=2 returned FAIL for sha=31e61d9c6835`), preserving a clean delivery workspace.

### 4.3 Explicit Trade-Offs (Precision vs Recall Under Tight Budgets)

Moving verification *before* adoption intentionally trades **higher delivery precision (100%, zero broken merges)** against **stricter recall under a tight 250k token budget**: when a candidate needs a second revision and the second Tester exhausts budget before issuing `PASS` (as happened on `book-store`), the gate refuses to merge an unverified revision rather than gambling on an unverified patch. For high-stakes repositories or automated CI agents where broken commits are costly, this fail-closed guarantee is strictly preferable; for exploratory prototyping, `delivery_gate.mode: receipt` offers structural & protected-path checks without the extra pre-adoption verifier turn.
