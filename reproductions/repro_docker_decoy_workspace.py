"""Minimal zero-API offline reproduction of the docker-session decoy /workspace bug.

Demonstrates that in OpenCollab 0.9.6 (`0d041fa`):
1. `DockerIsolationPool(scope="session")` imports the snapshot into `/workspace`
   inside the container, then creates the agent's tracked worktree under
   `/tmp/opencollab-candidate-<id>`.
2. The container still contains a full, writable, git-initialized decoy copy of the
   repo at `/workspace` (the exact conventional path used by standalone `DockerEnvironment`).
3. If an agent edits `/workspace/solution.py` via `bash` (e.g., `cd /workspace && ...`),
   pytest passes in `/workspace`, while `file_read("solution.py")` still reads the
   unchanged stub in `/tmp/opencollab-candidate-<id>`, `env.get_diff()` returns `""`,
   and `adopt_agent` silently reports `"Adopted coder aid=..."` with zero files changed.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
import tempfile

from opencollab.adapters.docker_isolation import DockerIsolationPool
from opencollab.environments import DockerOptions


async def main() -> None:
    with tempfile.TemporaryDirectory(prefix="oc-repro-decoy-") as tmp:
        ws = Path(tmp)
        (ws / "solution.py").write_text("def answer():\n    return 0\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=ws, check=True)
        subprocess.run(["git", "config", "user.name", "repro"], cwd=ws, check=True)
        subprocess.run(["git", "config", "user.email", "repro@local"], cwd=ws, check=True)
        subprocess.run(["git", "add", "."], cwd=ws, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=ws, check=True)

        pool = DockerIsolationPool(
            str(ws),
            scope="session",
            options=DockerOptions(image="oc-py311-pytest:1", cpus=1, memory="512m"),
            enable_adoption=True,
        )
        try:
            env = await pool.acquire("coder")
            r_pwd = await env.exec_cmd("pwd")
            r_decoy = await env.exec_cmd("test -f /workspace/solution.py && echo EXISTS || echo ABSENT")
            # Write to /workspace/solution.py via bash (no error; /workspace is writable)
            r_write = await env.exec_cmd(
                'python -c "open(\'/workspace/solution.py\', \'w\').write(\'def answer():\\n    return 42\\n\')"'
            )
            r_cat_decoy = await env.exec_cmd("cat /workspace/solution.py")
            read_via_tool = await env.read_file("solution.py")
            captured_diff = await env.get_diff()

            report = {
                "tracked_workspace": env.workspace,
                "source_workspace_inside_container": env.source_workspace,
                "bash_initial_pwd": r_pwd.stdout.strip(),
                "decoy_slash_workspace_solution": r_decoy.stdout.strip(),
                "write_to_decoy_exit_code": r_write.returncode,
                "decoy_contents_after_write": r_cat_decoy.stdout,
                "tracked_file_read_contents": read_via_tool,
                "captured_diff_len": len(captured_diff),
                "captured_diff": captured_diff,
            }
            print(json.dumps(report, indent=2))
        finally:
            await pool.release()


if __name__ == "__main__":
    asyncio.run(main())
