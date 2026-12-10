"""Offline deterministic Before/After verification for the OpenCollab docker-session + empty-adopt bug.

Runs with ZERO LLM API calls against a real Docker container (default image `oc-py311-pytest:1`).
Verifies both parts of the fix:
1. `DockerIsolationPool(scope="session")` no longer leaves a writable decoy copy of the repo at `/workspace`.
2. `Scheduler.adopt_agent()` and `_append_worktree_diff()` explicitly report 0-byte diffs instead of
   silently returning "Adopted coder aid=X. Spawn a fresh tester to verify the delivery workspace."
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

from opencollab.adapters.docker_isolation import DockerIsolationPool
from opencollab.application.scheduler import Scheduler
from opencollab.domain.docker import DockerOptions
from opencollab.domain.scheduler import SessionControlBlock
from opencollab.domain.session import SessionPhase, SessionState


async def verify_docker_decoy(image: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="oc-repro-verify-") as tmp:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "--quiet"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
        (repo / "solution.py").write_text("def answer():\n    return 0\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "init"], check=True)

        pool = DockerIsolationPool(str(repo), scope="session", options=DockerOptions(image=image))
        try:
            env = await pool.acquire("coder")
            decoy_probe = await env.exec_cmd("test -e /workspace/solution.py && echo PRESENT || echo ABSENT")
            write_decoy = await env.exec_cmd(
                "cd /workspace && printf 'def answer():\n    return 42\n' > solution.py"
            )
            tracked_write = await env.exec_cmd(
                "printf 'def answer():\n    return 42\n' > solution.py"
            )
            diff = await env.get_diff()
            return {
                "tracked_workspace": env.workspace,
                "backing_workspace": pool._owners[0].container.workspace,
                "decoy_slash_workspace_solution": decoy_probe.stdout.strip(),
                "cd_slash_workspace_write_exit": write_decoy.returncode,
                "tracked_workspace_write_exit": tracked_write.returncode,
                "captured_diff_contains_42": "+    return 42" in diff,
            }
        finally:
            await pool.release()


async def verify_empty_adopt() -> dict:
    applied: list[str] = []

    async def adopt(patch: str) -> None:
        applied.append(patch)

    async def persist(_aid: int, _role: str, _patch: str) -> str:
        return "/tmp/candidate.patch"

    class _EmptyEnv:
        workspace = "/tmp/opencollab-candidate-empty"

        async def get_diff(self) -> str:
            return ""

    scheduler = Scheduler(
        session_factory=object(),
        worktree_pool=SimpleNamespace(adopt=adopt),
        event_sink=object(),
        candidate_diff_writer=persist,
    )
    for aid, parent, role in ((0, None, "analyst"), (1, 0, "coder")):
        state = SessionState(messages=[])
        state.set_phase(SessionPhase.EXECUTING_TOOLS if aid == 0 else SessionPhase.DONE)
        tools = [SimpleNamespace(name="adopt_agent")] if aid == 0 else []
        scheduler.table.add(SessionControlBlock(aid, parent, SimpleNamespace(name=role, tools=tools), state))
    scheduler._turn_started_at[0] = 1.0
    env = _EmptyEnv()
    scheduler._sessions[1] = SimpleNamespace(env=env)

    completion_notice = await scheduler._append_worktree_diff(env, "done", aid=1, role="coder")
    adopt_response = await scheduler.adopt_agent(0, 1)
    return {
        "completion_notice": completion_notice.strip(),
        "adopt_response": adopt_response,
        "applied_patches": applied,
    }


async def main() -> None:
    image = os.environ.get("OPENCOLLAB_DOCKER_TEST_IMAGE", "oc-py311-pytest:1")
    out = {
        "docker_decoy_check": await verify_docker_decoy(image),
        "empty_adopt_check": await verify_empty_adopt(),
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
