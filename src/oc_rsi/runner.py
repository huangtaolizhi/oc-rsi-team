"""OpenCollab execution runner for Single2, Duo, and Team arms with Docker isolation."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any

from opencollab import OpenCollab
from opencollab.environments import (
    DockerOptions,
    docker_environment,
    docker_isolation_provider,
)

from oc_rsi.benchmark import DEFAULT_DOCKER_IMAGE, grade_workspace, prepare_workspace
from oc_rsi.trace_analyzer import summarize_trajectory

TASK_PROMPT = (
    "Read TASK.md and implement the required solution in the starter Python file. "
    "Do not modify the public test file. Verify your solution with pytest "
    "(use `PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider`)."
)


def _docker_options(image: str = DEFAULT_DOCKER_IMAGE) -> DockerOptions:
    return DockerOptions(
        image=image,
        cpus=1,
        memory="768m",
        pids_limit=256,
    )


def _cleanup_workspace_root_caches(workspace_dir: Path, image: str = DEFAULT_DOCKER_IMAGE) -> None:
    """Remove any root-owned cache directories created inside the mounted workspace by Docker."""
    caches = [p for p in workspace_dir.rglob("__pycache__")] + [
        p for p in workspace_dir.rglob(".pytest_cache")
    ]
    if not caches:
        return
    try:
        subprocess.run(
            [
                "docker", "run", "--rm", "--network", "none",
                "-v", f"{workspace_dir}:/ws",
                "-w", "/ws",
                image,
                "sh", "-c", "rm -rf __pycache__ .pytest_cache */__pycache__ */.pytest_cache",
            ],
            capture_output=True,
            timeout=15,
            check=False,
        )
    except Exception:
        pass


async def run_single_task_async(
    *,
    mode: str,
    task_id: str,
    run_dir: Path,
    budget: int = 300_000,
    team_yaml: Path | None = None,
    docker_image: str = DEFAULT_DOCKER_IMAGE,
) -> dict[str, Any]:
    """Run one task under 'single' or 'team' mode and grade deterministically."""
    workspace_dir = run_dir / "workspace"
    artifacts_dir = run_dir / "artifacts"
    if artifacts_dir.exists():
        shutil.rmtree(artifacts_dir)
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    spec = prepare_workspace(task_id, workspace_dir)
    opts = _docker_options(docker_image)

    started = time.time()
    status = "error"
    output_text = ""
    error_text = ""
    raw_metrics: dict[str, Any] = {}

    try:
        if mode == "single":
            env = docker_environment(docker_image, options=opts)
            await env.setup(mount_dir=str(workspace_dir))
            try:
                client = OpenCollab(str(workspace_dir), environment=env)
                res = await client.agent(
                    TASK_PROMPT,
                    budget=budget,
                    artifacts=str(artifacts_dir),
                    trace=True,
                )
            finally:
                await env.cleanup()
        elif mode == "team":
            if team_yaml is None:
                raise ValueError("team_yaml is required when mode='team'")
            client = OpenCollab(
                str(workspace_dir),
                environment_providers={
                    "docker-session": docker_isolation_provider(opts, scope="session"),
                },
            )
            res = await client.team(
                TASK_PROMPT,
                config=str(team_yaml),
                budget=budget,
                artifacts=str(artifacts_dir),
                trace=True,
            )
        else:
            raise ValueError(f"Unsupported mode: {mode}")

        status = str(getattr(res, "status", "unknown"))
        output_text = str(getattr(res, "output", "") or "")
        raw_metrics = dict(getattr(res, "metrics", None) or {})
    except Exception as exc:
        error_text = f"{type(exc).__name__}: {exc}"
    finally:
        _cleanup_workspace_root_caches(workspace_dir, docker_image)

    elapsed_s = round(time.time() - started, 2)
    grade = grade_workspace(task_id, workspace_dir, docker_image=docker_image)
    trace_summary = summarize_trajectory(artifacts_dir)

    # Check if the agent improperly modified the public test file.
    pub_test_name = f"test_{Path(spec.solution_file).stem}_public.py"
    diff_proc = subprocess.run(
        ["git", "diff", "--name-only", "HEAD", "--", pub_test_name],
        cwd=workspace_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    public_test_modified = bool((diff_proc.stdout or "").strip())

    # Capture concise solution git diff for forensics.
    sol_diff_proc = subprocess.run(
        ["git", "diff", "HEAD", "--", spec.solution_file],
        cwd=workspace_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    sol_diff = (sol_diff_proc.stdout or "")[:4000]

    record = {
        "mode": mode,
        "task_id": task_id,
        "status": status,
        "elapsed_s": elapsed_s,
        "budget": budget,
        "passed": bool(grade["passed"]) and not public_test_modified,
        "raw_passed": bool(grade["passed"]),
        "public_test_modified": public_test_modified,
        "passed_count": grade["passed_count"],
        "total_count": grade["total_count"],
        "pass_rate": grade["pass_rate"],
        "failed_tests": grade["failed_tests"],
        "error_summary": grade["error_summary"],
        "total_tokens": trace_summary["total_tokens"],
        "llm_calls": trace_summary["llm_calls"],
        "role_tokens": trace_summary["role_tokens"],
        "sessions": trace_summary["sessions"],
        "worktree_changes": trace_summary.get("worktree_changes", []),
        "coder_tool_stats": trace_summary.get("coder_tool_stats", {}),
        "coder_bash_samples": trace_summary.get("coder_bash_samples", []),
        "handoffs": trace_summary["handoffs"],
        "tool_errors": trace_summary["tool_errors"],
        "tester_verdicts": trace_summary["tester_verdicts"],
        "framework_error": error_text,
        "output_preview": output_text[:600],
        "solution_diff_len": len(sol_diff),
        "raw_metrics": {
            k: v for k, v in raw_metrics.items()
            if k in ("steps", "sessions", "total_tokens", "tokens")
        },
        "artifacts_dir": str(artifacts_dir),
    }
    (run_dir / "result.json").write_text(
        json.dumps(record, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return record


def run_single_task(**kwargs: Any) -> dict[str, Any]:
    return asyncio.run(run_single_task_async(**kwargs))
