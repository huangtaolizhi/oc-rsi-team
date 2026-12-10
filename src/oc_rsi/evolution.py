"""Top-level GEPA-driven RSI evolution loop and held-out benchmark evaluation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import gepa
from gepa.strategies.acceptance import StrictImprovementAcceptance
from gepa.utils import MaxCandidateProposalsStopper

from oc_rsi.benchmark import (
    DEFAULT_DOCKER_IMAGE,
    DEFAULT_TEST_TASKS,
    DEFAULT_TRAIN_TASKS,
)
from oc_rsi.config_compiler import (
    ALL_COMPONENTS,
    TARGET_COMPONENTS,
    load_seed_candidate,
    save_candidate,
)
from oc_rsi.gepa_rsi import (
    OpenCollabTeamAdapter,
    RecursiveImproverProposer,
    TaskItem,
)


def run_rsi_evolution(
    *,
    seed_dir: Path,
    run_dir: Path,
    allow_self_edit: bool,
    rounds: int = 3,
    train_tasks: tuple[str, ...] = DEFAULT_TRAIN_TASKS,
    budget_per_task: int = 300_000,
    budget_per_proposal: int = 80_000,
    docker_image: str = DEFAULT_DOCKER_IMAGE,
    seed: int = 42,
    seed_ledger: Path | None = None,
    mock_evaluator: Any = None,
    mock_proposer_fn: Any = None,
) -> dict[str, Any]:
    """Run N rounds of GEPA reflective evolution on the training tasks."""
    run_dir.mkdir(parents=True, exist_ok=True)
    seed_candidate = load_seed_candidate(seed_dir)
    trainset = [TaskItem(task_id=tid, split="train") for tid in train_tasks]

    # Forbidden hardcoding terms derived from train task IDs (normalized).
    forbidden_terms = tuple(
        sorted({tid for tid in train_tasks} | {tid.replace("-", "_") for tid in train_tasks})
    )

    adapter = OpenCollabTeamAdapter(
        work_root=run_dir / "evals",
        budget_per_task=budget_per_task,
        docker_image=docker_image,
        forbidden_terms=forbidden_terms,
        mock_evaluator=mock_evaluator,
    )
    if seed_ledger is not None and mock_evaluator is None:
        n_cached = adapter.seed_cache_from_ledger(seed_candidate, seed_ledger, arm="team_gen0")
        print(f"[evolve] Pre-cached {n_cached} Gen-0 results from {seed_ledger}", flush=True)
    proposer = RecursiveImproverProposer(
        work_root=run_dir / "proposals",
        allow_self_edit=allow_self_edit,
        budget_per_proposal=budget_per_proposal,
        expected_team_budget=budget_per_task,
        forbidden_terms=forbidden_terms,
        mock_proposer_fn=mock_proposer_fn,
    )

    class _ModeComponentSelector:
        """Select all editable components for the current ablation mode."""

        def __call__(self, state: Any, trajectories: Any, subsample_scores: Any, candidate_idx: int, candidate: dict[str, str]) -> list[str]:
            return list(ALL_COMPONENTS if allow_self_edit else TARGET_COMPONENTS)

    # Full training batch per reflection step so every round evaluates the full training set,
    # keeping candidate acceptance strictly comparable across rounds.
    result = gepa.optimize(
        seed_candidate=seed_candidate,
        trainset=trainset,
        valset=trainset,
        adapter=adapter,
        custom_candidate_proposer=proposer,
        module_selector=_ModeComponentSelector(),
        candidate_selection_strategy="pareto",
        reflection_minibatch_size=len(trainset),
        skip_perfect_score=True,
        perfect_score=1.0,
        cache_evaluation=True,
        stop_callbacks=MaxCandidateProposalsStopper(rounds),
        run_dir=str(run_dir / "gepa_run"),
        seed=seed,
        display_progress_bar=False,
    )

    best_cand = result.best_candidate
    best_dir = run_dir / "best_candidate"
    save_candidate(best_cand, best_dir)

    summary = {
        "mode": "self_ref" if allow_self_edit else "target_only",
        "allow_self_edit": allow_self_edit,
        "rounds_requested": rounds,
        "train_tasks": list(train_tasks),
        "num_candidates": len(result.candidates),
        "best_idx": result.best_idx,
        "val_aggregate_scores": list(result.val_aggregate_scores),
        "total_metric_calls": result.total_metric_calls,
        "eval_history": adapter.history,
        "improver_changed": best_cand["improver.md"] != seed_candidate["improver.md"],
        "changed_components": sorted(
            k for k in ALL_COMPONENTS if best_cand.get(k) != seed_candidate.get(k)
        ),
        "best_candidate_dir": str(best_dir),
    }
    (run_dir / "evolution_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return summary
