"""GEPA 0.1.4 adapter and recursive Improver proposer for OpenCollab teams.

Reuses GEPA's core optimization engine (`gepa.optimize`, `GEPAAdapter`,
`EvaluationBatch`, `ProposalFn`, `InstructionProposalSignature`) and extends it
with a self-referential Improver agent that can optionally revise its own
`improver.md` prompt (enabling the target-only vs self-referential ablation).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import difflib
import hashlib
import json
from pathlib import Path
import re
import tempfile
from typing import Any

from gepa.core.adapter import EvaluationBatch
from gepa.strategies.instruction_proposal import InstructionProposalSignature
from opencollab import OpenCollab

from oc_rsi.benchmark import DEFAULT_DOCKER_IMAGE
from oc_rsi.config_compiler import (
    ALLOWED_TOOLS_BY_ROLE,
    ALL_COMPONENTS,
    REQUIRED_TOOLS_BY_ROLE,
    TARGET_COMPONENTS,
    save_candidate,
    validate_candidate,
)
from oc_rsi.runner import run_single_task
from oc_rsi.trace_analyzer import summarize_trajectory


@dataclass(frozen=True)
class TaskItem:
    task_id: str
    split: str = "train"


def compute_composite_score(rec: Mapping[str, Any]) -> float:
    """Scalar score for GEPA: full pass dominates, subtest pass_rate provides smooth tie-breaking."""
    full_pass = 1.0 if rec.get("passed") else 0.0
    sub_rate = float(rec.get("pass_rate") or 0.0)
    # 0.7 * full_pass + 0.3 * sub_rate keeps strict ordering: any full pass (1.0) > any partial (<0.3)
    return round(0.7 * full_pass + 0.3 * sub_rate, 6)


def _summarize_diff(old_cand: Mapping[str, str], new_cand: Mapping[str, str]) -> dict[str, str]:
    diffs: dict[str, str] = {}
    for key in ALL_COMPONENTS:
        old_txt = old_cand.get(key, "")
        new_txt = new_cand.get(key, "")
        if old_txt != new_txt:
            lines = list(
                difflib.unified_diff(
                    old_txt.splitlines(),
                    new_txt.splitlines(),
                    fromfile=f"before/{key}",
                    tofile=f"after/{key}",
                    n=2,
                    lineterm="",
                )
            )
            diffs[key] = "\n".join(lines[:40])
    return diffs


def extract_json_proposal(raw_text: str) -> dict[str, Any]:
    """Parse Improver JSON output, reusing GEPA's InstructionProposalSignature fenced-block extractor."""
    extracted = InstructionProposalSignature.output_extractor(raw_text)
    candidates_to_try: list[str] = []
    if isinstance(extracted, dict) and extracted.get("new_instruction"):
        candidates_to_try.append(extracted["new_instruction"])
    # Also try extracting outermost {...} JSON block as fallback.
    m = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
    if m:
        candidates_to_try.append(m.group(0))

    last_err: Exception | None = None
    for blob in candidates_to_try:
        try:
            obj = json.loads(blob)
            if isinstance(obj, dict):
                return obj
        except Exception as exc:
            last_err = exc
    raise ValueError(f"Failed to parse JSON proposal from Improver output: {last_err}")


class OpenCollabTeamAdapter:
    """GEPA GEPAAdapter implementation that evaluates an OpenCollab Team candidate on coding tasks."""

    def __init__(
        self,
        *,
        work_root: Path,
        budget_per_task: int = 300_000,
        docker_image: str = DEFAULT_DOCKER_IMAGE,
        forbidden_terms: tuple[str, ...] = (),
        mock_evaluator: Any = None,
    ) -> None:
        self.work_root = work_root
        self.budget_per_task = budget_per_task
        self.docker_image = docker_image
        self.forbidden_terms = forbidden_terms
        self.mock_evaluator = mock_evaluator
        self.eval_counter = 0
        self.history: list[dict[str, Any]] = []
        # Cache (candidate_sha, task_id) -> record so GEPA's valset & parent re-evaluations
        # never redundantly re-run the exact same candidate on the exact same task.
        self._result_cache: dict[tuple[str, str], dict[str, Any]] = {}
        # Adapter does not own propose_new_texts; GEPA delegates to our custom_candidate_proposer.
        self.propose_new_texts = None

    @staticmethod
    def _candidate_key(candidate: Mapping[str, str]) -> str:
        payload = json.dumps(
            {k: candidate.get(k, "") for k in TARGET_COMPONENTS},
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def seed_cache_from_ledger(
        self,
        candidate: Mapping[str, str],
        ledger_path: Path,
        arm: str = "team_gen0",
    ) -> int:
        """Pre-populate cache for Gen-0 from an existing pilot ledger to avoid duplicate API calls."""
        if not ledger_path.exists():
            return 0
        cand_key = self._candidate_key(candidate)
        loaded = 0
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("arm") == arm and int(row.get("rep", 1)) == 1:
                self._result_cache[(cand_key, str(row["task_id"]))] = row
                loaded += 1
        return loaded

    def evaluate(
        self,
        batch: list[TaskItem],
        candidate: dict[str, str],
        capture_traces: bool = False,
    ) -> EvaluationBatch[dict[str, Any], dict[str, Any]]:
        self.eval_counter += 1
        eval_dir = self.work_root / f"eval_{self.eval_counter:03d}"
        eval_dir.mkdir(parents=True, exist_ok=True)

        val_errors = validate_candidate(
            candidate,
            forbidden_terms=self.forbidden_terms,
            expected_total_budget=self.budget_per_task,
        )
        if val_errors:
            invalid_out = [
                {
                    "task_id": item.task_id,
                    "passed": False,
                    "pass_rate": 0.0,
                    "total_tokens": 0,
                    "validation_errors": val_errors,
                }
                for item in batch
            ]
            return EvaluationBatch(
                outputs=invalid_out,
                scores=[0.0 for _ in batch],
                trajectories=invalid_out if capture_traces else None,
            )

        team_yaml = save_candidate(candidate, eval_dir / "candidate")
        cand_key = self._candidate_key(candidate)

        outputs: list[dict[str, Any]] = []
        scores: list[float] = []
        trajectories: list[dict[str, Any]] = []
        cache_hits = 0

        for item in batch:
            cached = self._result_cache.get((cand_key, item.task_id))
            if cached is not None:
                rec = cached
                cache_hits += 1
            else:
                task_run_dir = eval_dir / f"task_{item.task_id}"
                task_run_dir.mkdir(parents=True, exist_ok=True)
                if self.mock_evaluator is not None:
                    rec = self.mock_evaluator(item, candidate, task_run_dir)
                else:
                    print(
                        f"  [eval #{self.eval_counter} cand={cand_key[:8]}] running {item.task_id}...",
                        flush=True,
                    )
                    rec = run_single_task(
                        mode="team",
                        task_id=item.task_id,
                        run_dir=task_run_dir,
                        budget=self.budget_per_task,
                        team_yaml=team_yaml,
                        docker_image=self.docker_image,
                    )
                    print(
                        f"    -> passed={rec['passed']} ({rec['passed_count']}/{rec['total_count']}) "
                        f"status={rec['status']} tokens={rec['total_tokens']} elapsed={rec['elapsed_s']}s",
                        flush=True,
                    )
                self._result_cache[(cand_key, item.task_id)] = rec
            score = compute_composite_score(rec)
            outputs.append(rec)
            scores.append(score)
            if capture_traces:
                trajectories.append(rec)

        summary_entry = {
            "eval_id": self.eval_counter,
            "candidate_key": cand_key,
            "cache_hits": cache_hits,
            "tasks": [item.task_id for item in batch],
            "mean_score": round(sum(scores) / len(scores), 4) if scores else 0.0,
            "passed_tasks": sum(1 for o in outputs if o.get("passed")),
            "total_tasks": len(outputs),
            "total_tokens": sum(int(o.get("total_tokens") or 0) for o in outputs),
        }
        self.history.append(summary_entry)
        (eval_dir / "batch_summary.json").write_text(
            json.dumps(summary_entry, indent=2),
            encoding="utf-8",
        )
        return EvaluationBatch(
            outputs=outputs,
            scores=scores,
            trajectories=trajectories if capture_traces else None,
        )

    def make_reflective_dataset(
        self,
        candidate: dict[str, str],
        eval_batch: EvaluationBatch[dict[str, Any], dict[str, Any]],
        components_to_update: list[str],
    ) -> Mapping[str, Sequence[Mapping[str, Any]]]:
        """Build structured failure-trace feedback consumed by the Improver proposer."""
        records: list[dict[str, Any]] = []
        trajs = eval_batch.trajectories or eval_batch.outputs
        for out, score in zip(trajs, eval_batch.scores):
            records.append({
                "task_id": out.get("task_id"),
                "passed": out.get("passed"),
                "composite_score": score,
                "passed_count": out.get("passed_count"),
                "total_count": out.get("total_count"),
                "pass_rate": out.get("pass_rate"),
                "total_tokens": out.get("total_tokens"),
                "elapsed_s": out.get("elapsed_s"),
                "status": out.get("status"),
                "public_test_modified": out.get("public_test_modified"),
                "failed_tests": out.get("failed_tests", [])[:8],
                "error_summary": (out.get("error_summary") or "")[:600],
                "sessions": out.get("sessions", []),
                "worktree_changes": out.get("worktree_changes", []),
                "coder_tool_stats": out.get("coder_tool_stats", {}),
                "coder_bash_samples": out.get("coder_bash_samples", []),
                "handoffs": out.get("handoffs", [])[:8],
                "tool_errors": out.get("tool_errors", [])[:5],
                "tester_verdicts": out.get("tester_verdicts", [])[:4],
                "framework_error": out.get("framework_error", ""),
            })
        return {comp: records for comp in components_to_update}


class RecursiveImproverProposer:
    """GEPA ProposalFn backed by an OpenCollab Improver agent session.

    Supports two ablation modes:
    - allow_self_edit=False ('target_only'): `improver.md` is strictly locked.
    - allow_self_edit=True  ('self_ref'):    `improver.md` is editable alongside team files.
    """

    def __init__(
        self,
        *,
        work_root: Path,
        allow_self_edit: bool,
        budget_per_proposal: int = 80_000,
        expected_team_budget: int = 300_000,
        forbidden_terms: tuple[str, ...] = (),
        mock_proposer_fn: Any = None,
    ) -> None:
        self.work_root = work_root
        self.allow_self_edit = allow_self_edit
        self.budget_per_proposal = budget_per_proposal
        self.expected_team_budget = expected_team_budget
        self.forbidden_terms = forbidden_terms
        self.mock_proposer_fn = mock_proposer_fn
        self.round_idx = 0
        self.meta_history: list[dict[str, Any]] = []
        self._last_parent_candidate: dict[str, str] | None = None
        self._last_proposed_candidate: dict[str, str] | None = None
        self._last_rationale: str = ""
        self._last_validation_errors: list[str] = []

    @property
    def editable_components(self) -> tuple[str, ...]:
        return ALL_COMPONENTS if self.allow_self_edit else TARGET_COMPONENTS

    def _build_improver_prompt(
        self,
        candidate: dict[str, str],
        records: Sequence[Mapping[str, Any]],
    ) -> str:
        editable_list = list(self.editable_components)
        schema_constraints = {
            "entry": "analyst (must stay analyst)",
            "isolation": "docker-session (must stay docker-session; analyst keeps isolation: shared)",
            "allowed_tools_by_role": {k: sorted(v) for k, v in ALLOWED_TOOLS_BY_ROLE.items()},
            "required_tools_by_role": {k: sorted(v) for k, v in REQUIRED_TOOLS_BY_ROLE.items()},
            "role_budget_rule": (
                f"Do NOT declare per-role `budget:` in team_meta.yaml. Dynamic-spawn teams use the shared team "
                f"budget ({self.expected_team_budget} tokens); per-role budgets in OpenCollab require prebuild_team=True "
                f"which disables spawn_agent. Omit `budget` from all roles."
            ),
        }
        parts: list[str] = [
            f"# RSI Round {self.round_idx}",
            f"Editable components in this run: {json.dumps(editable_list)}",
            (
                "Self-modification of `improver.md` is ENABLED."
                if self.allow_self_edit
                else "Self-modification of `improver.md` is DISABLED (read-only)."
            ),
            "",
            "## Strict Schema Constraints for `team_meta.yaml`",
            json.dumps(schema_constraints, indent=2),
            "",
            "## Current Candidate Files",
        ]
        for key in ALL_COMPONENTS:
            if key == "improver.md" and not self.allow_self_edit:
                continue
            parts.append(f"### {key}\n```\n{candidate[key].rstrip()}\n```")

        parts.append("\n## Current Round Training Results & Failure Traces")
        parts.append(json.dumps(list(records), indent=2, ensure_ascii=False))

        if self.meta_history:
            parts.append("\n## Meta-Feedback from Previous Rounds")
            parts.append(json.dumps(self.meta_history[-3:], indent=2, ensure_ascii=False))

        parts.append(
            "\nPropose targeted, generalizable updates to the editable components as a single "
            "JSON object inside a ```json block with keys `rationale` and `updates`."
        )
        return "\n".join(parts)

    async def _call_improver_agent(
        self,
        system_prompt: str,
        user_prompt: str,
        artifacts_dir: Path,
    ) -> tuple[str, int]:
        with tempfile.TemporaryDirectory(prefix="oc-improver-ws-") as ws:
            client = OpenCollab(ws)
            res = await client.agent(
                user_prompt,
                tools=[],
                system_prompt=system_prompt,
                budget=self.budget_per_proposal,
                artifacts=str(artifacts_dir),
                trace=True,
                name="improver",
            )
            out = str(getattr(res, "output", "") or "")
            ts = summarize_trajectory(artifacts_dir)
            tokens = int(ts.get("total_tokens") or 0)
            return out, tokens

    def __call__(
        self,
        candidate: dict[str, str],
        reflective_dataset: Mapping[str, Sequence[Mapping[str, Any]]],
        components_to_update: list[str],
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, str]:
        self.round_idx += 1
        prop_dir = self.work_root / f"proposal_{self.round_idx:03d}"
        prop_dir.mkdir(parents=True, exist_ok=True)

        # Record meta-feedback comparing whether the previous proposal was accepted by GEPA.
        if self._last_proposed_candidate is not None and self._last_parent_candidate is not None:
            accepted = (
                not self._last_validation_errors
                and candidate == self._last_proposed_candidate
                and self._last_proposed_candidate != self._last_parent_candidate
            )
            self.meta_history.append({
                "round": self.round_idx - 1,
                "accepted_by_gepa": accepted,
                "validation_errors": self._last_validation_errors,
                "rationale": self._last_rationale,
                "changed_components": sorted(
                    k for k in ALL_COMPONENTS
                    if self._last_proposed_candidate.get(k) != self._last_parent_candidate.get(k)
                ),
                "diff_preview": _summarize_diff(
                    self._last_parent_candidate, self._last_proposed_candidate
                ),
            })

        # Take the shared task records from the reflective dataset.
        first_key = components_to_update[0] if components_to_update else next(iter(reflective_dataset))
        records = reflective_dataset.get(first_key, [])
        user_prompt = self._build_improver_prompt(candidate, records)
        system_prompt = candidate["improver.md"]

        if self.mock_proposer_fn is not None:
            raw_out, tokens = self.mock_proposer_fn(
                self.round_idx, candidate, records, self.allow_self_edit
            )
        else:
            raw_out, tokens = asyncio.run(
                self._call_improver_agent(system_prompt, user_prompt, prop_dir / "artifacts")
            )

        (prop_dir / "improver_raw.txt").write_text(raw_out, encoding="utf-8")

        rationale = ""
        updates: dict[str, str] = {}
        parse_error = ""
        try:
            obj = extract_json_proposal(raw_out)
            rationale = str(obj.get("rationale", ""))
            raw_updates = obj.get("updates", {})
            if isinstance(raw_updates, dict):
                for k, v in raw_updates.items():
                    if k in self.editable_components and isinstance(v, str) and v.strip():
                        updates[k] = v
        except Exception as exc:
            parse_error = str(exc)

        # Enforce hard permission isolation for target-only ablation.
        if not self.allow_self_edit:
            updates.pop("improver.md", None)

        merged = dict(candidate)
        merged.update(updates)
        val_errors = validate_candidate(
            merged,
            forbidden_terms=self.forbidden_terms,
            expected_total_budget=self.expected_team_budget,
        )
        if val_errors:
            # Reject invalid schema/hardcoding edits cleanly by falling back to unchanged candidate.
            merged = dict(candidate)
            updates = {}

        log_entry = {
            "round": self.round_idx,
            "allow_self_edit": self.allow_self_edit,
            "metadata": dict(metadata or {}),
            "tokens": tokens,
            "rationale": rationale,
            "parse_error": parse_error,
            "validation_errors": val_errors,
            "updated_components": sorted(updates.keys()),
            "diff": _summarize_diff(candidate, merged),
        }
        (prop_dir / "proposal_log.json").write_text(
            json.dumps(log_entry, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        self._last_parent_candidate = dict(candidate)
        self._last_proposed_candidate = dict(merged)
        self._last_rationale = rationale
        self._last_validation_errors = list(val_errors)

        # Return only the keys requested by GEPA's components_to_update that actually changed
        # (plus any unchanged requested keys so GEPA stays consistent).
        return {k: merged[k] for k in components_to_update if k in merged}
