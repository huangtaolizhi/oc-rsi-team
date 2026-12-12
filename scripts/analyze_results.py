"""Offline deterministic experiment analyzer (zero API calls).

Reads append-only JSONL ledgers (`pilot.jsonl`, `heldout.jsonl`, `before_after.jsonl`)
and GEPA evolution summaries (`runs/evolve_*/evolution_summary.json`), computing:
- per-arm pass rates, subtest pass rates, token usage, elapsed time, and per-rep variance
- paired win/loss breakdowns across tasks
- OpenCollab framework bug attribution (decoy `/workspace` bash + empty worktree diff + silent `adopt_agent`)
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import statistics
from typing import Any


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _is_decoy_workspace_hit(row: dict[str, Any]) -> bool:
    """Detect Coder sessions that touched `/workspace` via bash while worktree diff stayed 0 bytes."""
    samples = row.get("coder_bash_samples") or []
    touched_decoy = any("/workspace" in str(s) for s in samples)
    wc = row.get("worktree_changes") or []
    zero_coder_diff = any(
        w.get("role") == "coder" and int(w.get("diff_chars", 0)) == 0
        for w in wc
    )
    return touched_decoy and zero_coder_diff


import re as _re

def _count_empty_adopts(row: dict[str, Any]) -> tuple[int, int]:
    """Return (empty_adopts, total_adopts) using trajectory handoffs + worktree_changes."""
    wc_by_aid = {
        int(w["aid"]): int(w.get("diff_chars", 0))
        for w in (row.get("worktree_changes") or [])
        if isinstance(w, dict) and "aid" in w
    }
    total = 0
    empty = 0
    for h in (row.get("handoffs") or []):
        if isinstance(h, str):
            m = _re.search(r"adopt\(aid=(\d+)\)\s*=>\s*(.*)", h)
            if not m:
                continue
            aid = int(m.group(1))
            msg = m.group(2)
            if "Adopted coder" in msg:
                total += 1
                if wc_by_aid.get(aid, 0) == 0:
                    empty += 1
        elif isinstance(h, dict) and h.get("tool") == "adopt_agent" and not h.get("is_error"):
            total += 1
            aid = h.get("aid")
            if aid is not None and wc_by_aid.get(int(aid), 0) == 0:
                empty += 1
    return empty, total


def _summarize_arm(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {}
    passed = sum(1 for r in rows if r.get("passed"))
    subtest_rates = [float(r.get("pass_rate", 0.0)) for r in rows]
    tokens = [int(r.get("total_tokens", 0)) for r in rows]
    elapsed = [float(r.get("elapsed_s", 0.0)) for r in rows]

    # Per-repetition pass rate for mean +/- std across independent runs.
    by_rep: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_rep[int(r.get("rep", 1))].append(r)
    rep_pass_rates = [
        sum(1 for x in grp if x.get("passed")) / len(grp)
        for _rep, grp in sorted(by_rep.items())
    ]
    rep_mean = statistics.mean(rep_pass_rates)
    rep_std = statistics.stdev(rep_pass_rates) if len(rep_pass_rates) > 1 else 0.0

    # Per-task pass count (k / reps).
    by_task: dict[str, list[bool]] = defaultdict(list)
    for r in rows:
        by_task[str(r["task_id"])].append(bool(r.get("passed")))

    decoy_hits = sum(1 for r in rows if _is_decoy_workspace_hit(r))
    empty_adopts = 0
    total_adopts = 0
    zero_handoff_runs = 0
    trunc_stops = 0
    budget_stops = 0
    for r in rows:
        ea, ta = _count_empty_adopts(r)
        empty_adopts += ea
        total_adopts += ta
        if not (r.get("handoffs") or []):
            zero_handoff_runs += 1
        for s in (r.get("sessions") or []):
            tr = str(s.get("terminal_reason") or "").lower()
            if s.get("role") == "analyst":
                if "output truncated" in tr:
                    trunc_stops += 1
                if "budget exhausted" in tr:
                    budget_stops += 1

    return {
        "runs": n,
        "reps": len(by_rep),
        "passed": passed,
        "pass_rate": round(passed / n, 4),
        "rep_pass_rates": [round(x, 4) for x in rep_pass_rates],
        "rep_pass_mean": round(rep_mean, 4),
        "rep_pass_std": round(rep_std, 4),
        "mean_subtest_rate": round(statistics.mean(subtest_rates), 4),
        "mean_tokens": round(statistics.mean(tokens), 1),
        "median_tokens": round(statistics.median(tokens), 1),
        "std_tokens": round(statistics.stdev(tokens), 1) if n > 1 else 0.0,
        "mean_elapsed_s": round(statistics.mean(elapsed), 2),
        "median_elapsed_s": round(statistics.median(elapsed), 2),
        "decoy_workspace_runs": decoy_hits,
        "empty_adopts": empty_adopts,
        "total_adopts": total_adopts,
        "zero_handoff_runs": zero_handoff_runs,
        "analyst_trunc_stops": trunc_stops,
        "analyst_budget_stops": budget_stops,
        "per_task_passes": {
            tid: f"{sum(vals)}/{len(vals)}" for tid, vals in sorted(by_task.items())
        },
    }


def _is_billing_interrupted(row: dict[str, Any]) -> bool:
    return "Insufficient Balance" in str(row)


def analyze_ledger(path: Path, *, exclude_billing_errors: bool = False) -> dict[str, Any]:
    rows = _load_jsonl(path)
    billing_rows = [r for r in rows if _is_billing_interrupted(r)]
    if exclude_billing_errors:
        rows = [r for r in rows if not _is_billing_interrupted(r)]
    by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_arm[str(r.get("arm", r.get("mode", "unknown")))].append(r)
    return {
        "ledger": str(path),
        "total_rows": len(rows),
        "billing_interrupted_rows": len(billing_rows),
        "arms": {arm: _summarize_arm(grp) for arm, grp in by_arm.items()},
    }


def _print_markdown_table(title: str, summary: dict[str, Any]) -> None:
    print(f"\n## {title} ({summary['total_rows']} runs)\n")
    if not summary["arms"]:
        print("(no data)")
        return
    print("| Arm | Runs | Pass Rate (Mean +/- SD) | Subtest Mean | Mean Tokens | Mean Time (s) | Decoy /ws Hits | Empty Adopts |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for arm, st in summary["arms"].items():
        pr = f"{st['passed']}/{st['runs']} ({st['rep_pass_mean']*100:.1f}% +/- {st['rep_pass_std']*100:.1f}%)"
        ad = f"{st['empty_adopts']}/{st['total_adopts']}" if st["total_adopts"] else "0/0"
        print(
            f"| `{arm}` | {st['runs']} | {pr} | {st['mean_subtest_rate']*100:.1f}% "
            f"| {st['mean_tokens']:,.0f} | {st['mean_elapsed_s']:.1f} | {st['decoy_workspace_runs']} | {ad} |"
        )
    print("\nPer-task pass counts:")
    for arm, st in summary["arms"].items():
        items = ", ".join(f"{k}={v}" for k, v in st["per_task_passes"].items())
        print(f"- `{arm}`: {items}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Zero-API analysis for oc-rsi-team experiments")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--json-out", help="Optional path to write full JSON summary")
    args = ap.parse_args()

    root = Path(args.root)
    report: dict[str, Any] = {}

    for name, rel in [
        ("pilot", "results/pilot.jsonl"),
        ("heldout", "results/heldout.jsonl"),
        ("after_fix_team_gen0", "results/after_fix_team_gen0.jsonl"),
        ("verified_gate_live", "results/verified_gate_live.jsonl"),
    ]:
        p = root / rel
        if p.exists():
            res = analyze_ledger(p, exclude_billing_errors=False)
            report[name] = res
            _print_markdown_table(f"{name.upper()} (ALL RAW ROWS)", res)
            if res.get("billing_interrupted_rows", 0) > 0:
                clean = analyze_ledger(p, exclude_billing_errors=True)
                report[f"{name}_non_402"] = clean
                _print_markdown_table(
                    f"{name.upper()} (EXCLUDING {res['billing_interrupted_rows']} HTTP-402 BALANCE ROWS)",
                    clean,
                )

    evo_out: dict[str, Any] = {}
    for mode in ("target_only", "self_ref"):
        ep = root / "runs" / f"evolve_{mode}" / "evolution_summary.json"
        if ep.exists():
            d = json.loads(ep.read_text(encoding="utf-8"))
            evo_out[mode] = {
                "num_candidates": d.get("num_candidates"),
                "best_idx": d.get("best_idx"),
                "val_aggregate_scores": d.get("val_aggregate_scores"),
                "improver_changed": d.get("improver_changed"),
                "changed_components": d.get("changed_components"),
            }
    if evo_out:
        report["evolution"] = evo_out
        print("\n## EVOLUTION SUMMARIES\n")
        for mode, d in evo_out.items():
            scores = [round(x, 4) for x in (d["val_aggregate_scores"] or [])]
            print(f"- `{mode}`: scores={scores} best_idx={d['best_idx']} improver_changed={d['improver_changed']} changed={d['changed_components']}")

    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nSaved JSON report to {out_p}")


if __name__ == "__main__":
    main()
