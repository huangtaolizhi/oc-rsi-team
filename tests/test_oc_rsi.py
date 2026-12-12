"""Offline unit and end-to-end mock tests for oc-rsi-team (zero API cost)."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from oc_rsi.config_compiler import (
    ALL_COMPONENTS,
    TARGET_COMPONENTS,
    compile_team_yaml,
    load_seed_candidate,
    validate_candidate,
)
from oc_rsi.evolution import run_rsi_evolution
from oc_rsi.gepa_rsi import compute_composite_score, extract_json_proposal

SEED_DIR = Path(__file__).resolve().parent.parent / "configs" / "seed"


def test_seed_candidate_valid_and_compiles():
    cand = load_seed_candidate(SEED_DIR)
    assert set(cand.keys()) == set(ALL_COMPONENTS)
    assert validate_candidate(cand) == []
    compiled = compile_team_yaml(cand)
    assert "analyst:" in compiled and "coder:" in compiled and "tester:" in compiled


def test_validator_blocks_hardcoding_and_disallowed_tools():
    cand = load_seed_candidate(SEED_DIR)
    bad_hc = dict(cand)
    bad_hc["coder.md"] += "\nSpecial rule for sgf_parsing: return X.\n"
    errs = validate_candidate(bad_hc, forbidden_terms=("sgf-parsing", "sgf_parsing"))
    assert any("hardcoding" in e.lower() for e in errs)

    bad_tool = dict(cand)
    bad_tool["team_meta.yaml"] = bad_tool["team_meta.yaml"].replace(
        "  tester:\n    tools:\n", "  tester:\n    tools:\n      - file_write\n"
    )
    errs2 = validate_candidate(bad_tool)
    assert any("disallowed tools" in e.lower() for e in errs2)

    bad_budget = dict(cand)
    bad_budget["team_meta.yaml"] = bad_budget["team_meta.yaml"].replace(
        "  coder:\n    tools:\n", "  coder:\n    budget:\n      tokens: 60000\n    tools:\n"
    )
    errs3 = validate_candidate(bad_budget)
    assert any("per-role budget" in e.lower() for e in errs3)


def test_extract_json_proposal_reuses_gepa_fence_parser():
    raw = 'Analysis...\n```json\n{"rationale": "check edge cases", "updates": {"coder.md": "new"}}\n```\n'
    obj = extract_json_proposal(raw)
    assert obj["rationale"] == "check edge cases"
    assert obj["updates"]["coder.md"] == "new"


def test_composite_score_ordering():
    full = compute_composite_score({"passed": True, "pass_rate": 1.0})
    high_partial = compute_composite_score({"passed": False, "pass_rate": 0.95})
    low_partial = compute_composite_score({"passed": False, "pass_rate": 0.2})
    assert full > high_partial > low_partial


def test_gepa_rsi_ablation_target_only_vs_self_ref_offline(tmp_path: Path):
    """End-to-end offline GEPA optimization verifying both target-only lock and self-ref evolution."""

    def mock_eval(item, candidate, task_dir):
        # Simulate that adding EDGE_CHECKLIST improves coder, and self-refined improver adds TESTER_BOUNDARY.
        has_edge = "EDGE_CHECKLIST" in candidate["coder.md"]
        has_tester = "TESTER_BOUNDARY" in candidate["tester.md"]
        if has_edge and has_tester:
            passed, rate = True, 1.0
        elif has_edge:
            passed = item.task_id == "t1"
            rate = 1.0 if passed else 0.6
        else:
            passed, rate = False, 0.2
        return {
            "task_id": item.task_id,
            "passed": passed,
            "passed_count": int(rate * 10),
            "total_count": 10,
            "pass_rate": rate,
            "total_tokens": 20_000,
            "elapsed_s": 1.0,
            "status": "completed",
            "failed_tests": [] if passed else ["test_edge_case"],
            "error_summary": "" if passed else "AssertionError on boundary input",
            "sessions": [],
            "handoffs": [],
            "tool_errors": [],
            "tester_verdicts": [],
        }

    def mock_proposer(round_idx, candidate, records, allow_self_edit):
        # Round 1: tries to edit coder.md AND improver.md (target-only must strip improver.md!).
        if round_idx == 1:
            updates = {
                "coder.md": candidate["coder.md"] + "\n# EDGE_CHECKLIST: verify boundary cases.\n",
                "improver.md": candidate["improver.md"] + "\n# META_RULE: also audit tester coverage.\n",
            }
            return "```json\n" + json.dumps({"rationale": "r1", "updates": updates}) + "\n```", 100
        # Round 2+: if improver.md evolved with META_RULE, it also upgrades tester.md!
        if "META_RULE" in candidate["improver.md"]:
            updates = {
                "tester.md": candidate["tester.md"] + "\n# TESTER_BOUNDARY: check error paths.\n",
            }
            return "```json\n" + json.dumps({"rationale": "r2-selfref", "updates": updates}) + "\n```", 100
        return "```json\n" + json.dumps({"rationale": "r2-noop", "updates": {}}) + "\n```", 100

    res_target = run_rsi_evolution(
        seed_dir=SEED_DIR,
        run_dir=tmp_path / "target_only",
        allow_self_edit=False,
        rounds=3,
        train_tasks=("t1", "t2"),
        mock_evaluator=mock_eval,
        mock_proposer_fn=mock_proposer,
    )
    assert res_target["improver_changed"] is False
    assert "coder.md" in res_target["changed_components"]
    assert res_target["val_aggregate_scores"][-1] > res_target["val_aggregate_scores"][0]

    res_self = run_rsi_evolution(
        seed_dir=SEED_DIR,
        run_dir=tmp_path / "self_ref",
        allow_self_edit=True,
        rounds=3,
        train_tasks=("t1", "t2"),
        mock_evaluator=mock_eval,
        mock_proposer_fn=mock_proposer,
    )
    assert res_self["improver_changed"] is True
    assert "tester.md" in res_self["changed_components"]
    assert max(res_self["val_aggregate_scores"]) == 1.0
    assert max(res_self["val_aggregate_scores"]) > max(res_target["val_aggregate_scores"])
