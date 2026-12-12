"""CLI runner for pilot screening, GEPA RSI evolution (target-only & self-ref), and held-out evaluation.

All API-calling subcommands default to dry-run; pass `--execute` to actually invoke the LLM API.
Supports automatic resume via append-only JSONL ledgers (`results/*.jsonl`).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
from typing import Any

from oc_rsi.benchmark import (
    DEFAULT_DOCKER_IMAGE,
    DEFAULT_TEST_TASKS,
    DEFAULT_TRAIN_TASKS,
)
from oc_rsi.config_compiler import load_seed_candidate, save_candidate
from oc_rsi.evolution import run_rsi_evolution
from oc_rsi.runner import run_single_task

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SEED_DIR = PROJECT_ROOT / "configs" / "seed"


def _load_done_keys(ledger_path: Path) -> set[tuple[str, str, int]]:
    done: set[tuple[str, str, int]] = set()
    if not ledger_path.exists():
        return done
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            done.add((str(row["arm"]), str(row["task_id"]), int(row["rep"])))
        except Exception:
            continue
    return done


def _append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def cmd_pilot(args: argparse.Namespace) -> None:
    """Run a 1-rep difficulty screening of Single2 vs Default Team (Gen-0) on selected tasks."""
    tasks = tuple(args.tasks) if args.tasks else (DEFAULT_TRAIN_TASKS + DEFAULT_TEST_TASKS)
    arms = tuple(args.arms) if args.arms else ("single", "team_gen0")
    ledger = Path(args.ledger)
    done = _load_done_keys(ledger)

    seed_cand = load_seed_candidate(SEED_DIR)
    gen0_dir = PROJECT_ROOT / "runs" / "gen0_compiled"
    team_yaml = save_candidate(seed_cand, gen0_dir)

    plan: list[tuple[str, str, int]] = []
    for tid in tasks:
        for arm in arms:
            key = (arm, tid, 1)
            if key not in done:
                plan.append(key)

    print(f"[pilot] total_pending={len(plan)} budget={args.budget} ledger={ledger}")
    for arm, tid, rep in plan:
        print(f"  - arm={arm:12s} task={tid:26s} rep={rep}")
    if not args.execute:
        print("[pilot] Dry-run only. Re-run with --execute to invoke API.")
        return

    for idx, (arm, tid, rep) in enumerate(plan, start=1):
        run_dir = PROJECT_ROOT / "runs" / "pilot" / f"{arm}__{tid}__r{rep}"
        mode = "single" if arm == "single" else "team"
        print(f"[pilot {idx}/{len(plan)}] Running {arm} on {tid} (r{rep})...", flush=True)
        rec = run_single_task(
            mode=mode,
            task_id=tid,
            run_dir=run_dir,
            budget=args.budget,
            team_yaml=team_yaml if mode == "team" else None,
            docker_image=args.docker_image,
        )
        row = {"arm": arm, "rep": rep, "timestamp": time.time(), **rec}
        _append_jsonl(ledger, row)
        print(
            f"  -> passed={row['passed']} ({row['passed_count']}/{row['total_count']}) "
            f"status={row['status']} tokens={row['total_tokens']} elapsed={row['elapsed_s']}s "
            f"err={row['framework_error'][:80]}",
            flush=True,
        )


def cmd_evolve(args: argparse.Namespace) -> None:
    """Run 3-round GEPA RSI evolution in target_only or self_ref mode."""
    allow_self = args.mode == "self_ref"
    train_tasks = tuple(args.tasks) if args.tasks else DEFAULT_TRAIN_TASKS
    out_dir = Path(args.out_dir) if args.out_dir else (PROJECT_ROOT / "runs" / f"evolve_{args.mode}")
    print(
        f"[evolve] mode={args.mode} allow_self_edit={allow_self} rounds={args.rounds} "
        f"train_tasks={list(train_tasks)} budget_per_task={args.budget} out_dir={out_dir}"
    )
    if not args.execute:
        print("[evolve] Dry-run only. Re-run with --execute to invoke API.")
        return

    summary = run_rsi_evolution(
        seed_dir=SEED_DIR,
        run_dir=out_dir,
        allow_self_edit=allow_self,
        rounds=args.rounds,
        train_tasks=train_tasks,
        budget_per_task=args.budget,
        budget_per_proposal=args.proposal_budget,
        docker_image=args.docker_image,
        seed=args.seed,
        seed_ledger=Path(args.seed_ledger) if args.seed_ledger else None,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))


def cmd_eval(args: argparse.Namespace) -> None:
    """Run held-out test set evaluation (N reps per task) across Single2, Gen-0, TargetOnly, SelfRef."""
    test_tasks = tuple(args.tasks) if args.tasks else DEFAULT_TEST_TASKS
    reps = list(range(1, args.reps + 1))
    ledger = Path(args.ledger)
    done = _load_done_keys(ledger)

    arm_configs: dict[str, Path | None] = {}
    seed_cand = load_seed_candidate(SEED_DIR)
    gen0_yaml = save_candidate(seed_cand, PROJECT_ROOT / "runs" / "gen0_compiled")

    for arm in args.arms:
        if arm == "single":
            arm_configs[arm] = None
        elif arm == "team_gen0":
            arm_configs[arm] = gen0_yaml
        elif arm == "rsi_target_only":
            p = PROJECT_ROOT / "runs" / "evolve_target_only" / "best_candidate" / "team.yaml"
            if not p.exists():
                p = PROJECT_ROOT / "configs" / "evolved_target_only" / "team.yaml"
            arm_configs[arm] = p
        elif arm == "rsi_self_ref":
            p = PROJECT_ROOT / "runs" / "evolve_self_ref" / "best_candidate" / "team.yaml"
            if not p.exists():
                p = PROJECT_ROOT / "configs" / "evolved_self_ref" / "team.yaml"
            arm_configs[arm] = p
        elif arm in ("gate_off", "gate_verified"):
            p = PROJECT_ROOT / "configs" / "gate_ab" / arm.split("_")[1] / "team.yaml"
            arm_configs[arm] = p
        elif arm == "verified_gate_team":
            p = PROJECT_ROOT / "configs" / "verified_gate_team" / "team.yaml"
            arm_configs[arm] = p
        else:
            raise ValueError(f"Unknown arm: {arm}")

    plan: list[tuple[str, str, int]] = []
    for rep in reps:
        for tid in test_tasks:
            for arm in args.arms:
                key = (arm, tid, rep)
                if key not in done:
                    plan.append(key)

    print(f"[eval] pending={len(plan)} arms={args.arms} tasks={list(test_tasks)} reps={reps} budget={args.budget}")
    if not args.execute:
        for arm, tid, rep in plan[:24]:
            print(f"  - arm={arm:16s} task={tid:24s} rep={rep}")
        if len(plan) > 24:
            print(f"  ... ({len(plan) - 24} more)")
        print("[eval] Dry-run only. Re-run with --execute to invoke API.")
        return

    for idx, (arm, tid, rep) in enumerate(plan, start=1):
        team_yaml = arm_configs[arm]
        if arm != "single" and (team_yaml is None or not team_yaml.exists()):
            raise FileNotFoundError(f"Missing compiled team YAML for arm={arm}: {team_yaml}")
        run_dir = PROJECT_ROOT / "runs" / args.run_subdir / f"{arm}__{tid}__r{rep}"
        mode = "single" if arm == "single" else "team"
        print(f"[eval {idx}/{len(plan)}] {arm} | {tid} | r{rep} ...", flush=True)
        rec = run_single_task(
            mode=mode,
            task_id=tid,
            run_dir=run_dir,
            budget=args.budget,
            team_yaml=team_yaml,
            docker_image=args.docker_image,
        )
        row = {"arm": arm, "rep": rep, "timestamp": time.time(), **rec}
        _append_jsonl(ledger, row)
        print(
            f"  -> passed={row['passed']} ({row['passed_count']}/{row['total_count']}) "
            f"status={row['status']} tokens={row['total_tokens']} elapsed={row['elapsed_s']}s",
            flush=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="oc-rsi-team experiment CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pilot = sub.add_parser("pilot")
    p_pilot.add_argument("--tasks", nargs="*")
    p_pilot.add_argument("--arms", nargs="*", default=["single", "team_gen0"])
    p_pilot.add_argument("--budget", type=int, default=250_000)
    p_pilot.add_argument("--docker-image", default=DEFAULT_DOCKER_IMAGE)
    p_pilot.add_argument("--ledger", default=str(PROJECT_ROOT / "results" / "pilot.jsonl"))
    p_pilot.add_argument("--execute", action="store_true")
    p_pilot.set_defaults(func=cmd_pilot)

    p_evo = sub.add_parser("evolve")
    p_evo.add_argument("--mode", choices=["target_only", "self_ref"], required=True)
    p_evo.add_argument("--rounds", type=int, default=3)
    p_evo.add_argument("--tasks", nargs="*")
    p_evo.add_argument("--budget", type=int, default=250_000)
    p_evo.add_argument("--proposal-budget", type=int, default=80_000)
    p_evo.add_argument("--docker-image", default=DEFAULT_DOCKER_IMAGE)
    p_evo.add_argument("--out-dir")
    p_evo.add_argument("--seed", type=int, default=42)
    p_evo.add_argument("--seed-ledger", default=str(PROJECT_ROOT / "results" / "pilot.jsonl"))
    p_evo.add_argument("--execute", action="store_true")
    p_evo.set_defaults(func=cmd_evolve)

    p_eval = sub.add_parser("eval")
    p_eval.add_argument("--arms", nargs="+", default=["single", "team_gen0", "rsi_target_only", "rsi_self_ref"])
    p_eval.add_argument("--tasks", nargs="*")
    p_eval.add_argument("--reps", type=int, default=3)
    p_eval.add_argument("--budget", type=int, default=250_000)
    p_eval.add_argument("--docker-image", default=DEFAULT_DOCKER_IMAGE)
    p_eval.add_argument("--ledger", default=str(PROJECT_ROOT / "results" / "heldout.jsonl"))
    p_eval.add_argument("--run-subdir", default="heldout")
    p_eval.add_argument("--execute", action="store_true")
    p_eval.set_defaults(func=cmd_eval)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
