"""Polyglot-Python task loader, workspace preparation, and deterministic hidden-test grading."""

from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any


POLYGLOT_ROOT = Path(__file__).resolve().parent.parent.parent / "vendor" / "polyglot-benchmark" / "python" / "exercises" / "practice"
DEFAULT_DOCKER_IMAGE = "oc-py311-pytest:1"

# 12 clean, well-specified Polyglot-Python exercises (all documented error messages,
# pure stdlib, rich edge cases & state machines).
# Split is frozen before running any RSI evolution (6 train, 6 held-out test).
DEFAULT_TRAIN_TASKS = (
    "sgf-parsing",
    "wordy",
    "variable-length-quantity",
    "dominoes",
    "rest-api",
    "go-counting",
)
DEFAULT_TEST_TASKS = (
    "phone-number",
    "affine-cipher",
    "book-store",
    "scale-generator",
    "grep",
    "connect",
)


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    split: str
    solution_file: str
    test_file: str
    example_file: str
    total_tests: int
    public_test_count: int
    hidden_test_count: int
    doc_sha256: str
    test_sha256: str


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _extract_test_methods(test_source: str) -> list[str]:
    tree = ast.parse(test_source)
    methods: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name.startswith("test_"):
                    methods.append(item.name)
    return methods


def _build_public_test_source(full_test_source: str, keep_count: int = 2) -> tuple[str, list[str], list[str]]:
    """Keep the first `keep_count` test methods as public smoke tests, hiding the rest."""
    lines = full_test_source.splitlines(keepends=True)
    tree = ast.parse(full_test_source)
    keep_names: list[str] = []
    hidden_names: list[str] = []
    remove_ranges: list[tuple[int, int]] = []

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            test_funcs = [
                item for item in node.body
                if isinstance(item, ast.FunctionDef) and item.name.startswith("test_")
            ]
            for idx, fn in enumerate(test_funcs):
                if idx < keep_count:
                    keep_names.append(fn.name)
                else:
                    hidden_names.append(fn.name)
                    start_line = fn.lineno
                    if fn.decorator_list:
                        start_line = min(d.lineno for d in fn.decorator_list)
                    end_line = fn.end_lineno or fn.lineno
                    remove_ranges.append((start_line, end_line))

    remove_lines: set[int] = set()
    for start, end in remove_ranges:
        for ln in range(start, end + 1):
            remove_lines.add(ln)

    public_lines = [line for idx, line in enumerate(lines, start=1) if idx not in remove_lines]
    return "".join(public_lines), keep_names, hidden_names


def load_task_spec(
    task_id: str,
    split: str = "train",
    *,
    polyglot_root: Path = POLYGLOT_ROOT,
    public_keep: int = 2,
) -> TaskSpec:
    ex_dir = polyglot_root / task_id
    cfg = json.loads((ex_dir / ".meta" / "config.json").read_text(encoding="utf-8"))
    sol = cfg["files"]["solution"][0]
    tst = cfg["files"]["test"][0]
    exp = cfg["files"]["example"][0]
    doc_text = _load_task_docs(ex_dir)
    test_text = (ex_dir / tst).read_text(encoding="utf-8")
    all_methods = _extract_test_methods(test_text)
    pub_count = min(public_keep, max(1, len(all_methods) - 1))
    return TaskSpec(
        task_id=task_id,
        split=split,
        solution_file=sol,
        test_file=tst,
        example_file=exp,
        total_tests=len(all_methods),
        public_test_count=pub_count,
        hidden_test_count=len(all_methods) - pub_count,
        doc_sha256=_sha256_text(doc_text),
        test_sha256=_sha256_text(test_text),
    )


def _load_task_docs(ex_dir: Path) -> str:
    docs_dir = ex_dir / ".docs"
    parts: list[str] = []
    for name in ("introduction.md", "instructions.md", "instructions.append.md"):
        p = docs_dir / name
        if p.exists():
            parts.append(p.read_text(encoding="utf-8").strip())
    if not parts:
        for p in sorted(docs_dir.glob("*.md")):
            parts.append(p.read_text(encoding="utf-8").strip())
    return "\n\n".join(parts)


def prepare_workspace(
    task_id: str,
    workspace_dir: Path,
    *,
    polyglot_root: Path = POLYGLOT_ROOT,
    public_keep: int = 2,
    use_reference_solution: bool = False,
) -> TaskSpec:
    """Create a clean git-initialized task workspace with starter code, TASK.md, and public smoke tests."""
    spec = load_task_spec(task_id, polyglot_root=polyglot_root, public_keep=public_keep)
    ex_dir = polyglot_root / task_id

    if workspace_dir.exists():
        shutil.rmtree(workspace_dir)
    workspace_dir.mkdir(parents=True, exist_ok=True)

    # Copy starter (or reference example for preflight oracle check).
    src_sol = ex_dir / (spec.example_file if use_reference_solution else spec.solution_file)
    shutil.copy2(src_sol, workspace_dir / spec.solution_file)

    # Write trimmed public smoke test file (agent cannot see hidden tests).
    full_test_text = (ex_dir / spec.test_file).read_text(encoding="utf-8")
    public_test_text, pub_names, _ = _build_public_test_source(full_test_text, keep_count=spec.public_test_count)
    public_test_name = f"test_{Path(spec.solution_file).stem}_public.py"
    (workspace_dir / public_test_name).write_text(public_test_text, encoding="utf-8")

    # Write TASK.md combining official docs and clear instructions.
    docs_text = _load_task_docs(ex_dir)
    task_md = (
        f"# Task: {task_id}\n\n"
        f"Implement the solution in `{spec.solution_file}`.\n"
        f"A small set of public smoke tests ({len(pub_names)} cases) is provided in `{public_test_name}` "
        f"(run with `PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider`).\n"
        f"Your solution will be graded against a comprehensive hidden official test suite covering all "
        f"edge cases, error conditions, and specifications described below.\n"
        f"Do NOT modify `{public_test_name}`.\n\n"
        f"---\n\n"
        f"{docs_text}\n"
    )
    (workspace_dir / "TASK.md").write_text(task_md, encoding="utf-8")

    # Git init with clean commit so OpenCollab adopt_agent / git_diff / worktrees work cleanly.
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=workspace_dir, check=True)
    subprocess.run(["git", "config", "user.name", "eval"], cwd=workspace_dir, check=True)
    subprocess.run(["git", "config", "user.email", "eval@local"], cwd=workspace_dir, check=True)
    subprocess.run(["git", "add", "."], cwd=workspace_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial task"], cwd=workspace_dir, check=True)
    return spec


def grade_workspace(
    task_id: str,
    workspace_dir: Path,
    *,
    polyglot_root: Path = POLYGLOT_ROOT,
    docker_image: str = DEFAULT_DOCKER_IMAGE,
    timeout_s: int = 45,
) -> dict[str, Any]:
    """Deterministically grade workspace solution against the full hidden official test suite inside Docker."""
    spec = load_task_spec(task_id, polyglot_root=polyglot_root)
    ex_dir = polyglot_root / task_id
    sol_path = workspace_dir / spec.solution_file
    if not sol_path.exists():
        return {
            "task_id": task_id,
            "passed": False,
            "passed_count": 0,
            "failed_count": spec.total_tests,
            "total_count": spec.total_tests,
            "pass_rate": 0.0,
            "failed_tests": ["MISSING_SOLUTION_FILE"],
            "error_summary": f"Solution file {spec.solution_file} not found",
            "exit_code": 2,
        }

    with tempfile.TemporaryDirectory(prefix=f"oc-grade-{task_id}-") as tmp:
        tmp_path = Path(tmp)
        shutil.copy2(sol_path, tmp_path / spec.solution_file)
        shutil.copy2(ex_dir / spec.test_file, tmp_path / spec.test_file)

        cmd = [
            "docker", "run", "--rm",
            "--network", "none",
            "--cpus", "1",
            "--memory", "512m",
            "--pids-limit", "128",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-v", f"{tmp_path}:/eval:ro",
            "-w", "/eval",
            docker_image,
            "python", "-m", "pytest", "-p", "no:cacheprovider", "-v", "--tb=short", spec.test_file,
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            stdout = proc.stdout or ""
            stderr = proc.stderr or ""
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            return {
                "task_id": task_id,
                "passed": False,
                "passed_count": 0,
                "failed_count": spec.total_tests,
                "total_count": spec.total_tests,
                "pass_rate": 0.0,
                "failed_tests": ["PYTEST_TIMEOUT"],
                "error_summary": f"Hidden test execution timed out after {timeout_s}s",
                "exit_code": 124,
            }

    passed_names: list[str] = []
    failed_names: list[str] = []
    for line in stdout.splitlines():
        m = re.search(r"::(test_[A-Za-z0-9_]+)\s+(PASSED|FAILED|ERROR)", line)
        if m:
            tname, outcome = m.group(1), m.group(2)
            if outcome == "PASSED":
                passed_names.append(tname)
            else:
                failed_names.append(tname)

    total = max(spec.total_tests, len(passed_names) + len(failed_names))
    passed_count = len(passed_names)
    failed_count = total - passed_count
    all_passed = exit_code == 0 and passed_count == total and failed_count == 0

    # Extract concise diagnostic error lines without leaking hidden test code.
    error_lines: list[str] = []
    for line in stdout.splitlines():
        s = line.strip()
        if s.startswith("E ") or s.startswith("FAILED ") or s.startswith("ERROR "):
            error_lines.append(s[:180])
    if not error_lines and stderr.strip():
        error_lines = [stderr.strip()[:400]]

    return {
        "task_id": task_id,
        "passed": all_passed,
        "passed_count": passed_count,
        "failed_count": failed_count,
        "total_count": total,
        "pass_rate": round(passed_count / total, 4) if total else 0.0,
        "failed_tests": failed_names[:15],
        "error_summary": "\n".join(error_lines[:12]),
        "exit_code": exit_code,
    }


def run_preflight(
    train_tasks: tuple[str, ...] = DEFAULT_TRAIN_TASKS,
    test_tasks: tuple[str, ...] = DEFAULT_TEST_TASKS,
) -> dict[str, Any]:
    """Verify every task fails on starter code (0% pass) and passes 100% on official reference solution."""
    report: dict[str, Any] = {"train": [], "test": [], "all_ok": True}
    for split, task_list in (("train", train_tasks), ("test", test_tasks)):
        for tid in task_list:
            with tempfile.TemporaryDirectory(prefix=f"oc-preflight-{tid}-") as tmp:
                tmp_path = Path(tmp)
                ws_empty = tmp_path / "empty"
                ws_gold = tmp_path / "gold"
                spec = prepare_workspace(tid, ws_empty, use_reference_solution=False)
                prepare_workspace(tid, ws_gold, use_reference_solution=True)
                g_empty = grade_workspace(tid, ws_empty)
                g_gold = grade_workspace(tid, ws_gold)
                ok = (not g_empty["passed"]) and g_gold["passed"]
                if not ok:
                    report["all_ok"] = False
                report[split].append({
                    "task_id": tid,
                    "solution_file": spec.solution_file,
                    "total_tests": spec.total_tests,
                    "public_tests": spec.public_test_count,
                    "hidden_tests": spec.hidden_test_count,
                    "empty_passed": g_empty["passed"],
                    "empty_rate": g_empty["pass_rate"],
                    "gold_passed": g_gold["passed"],
                    "gold_rate": g_gold["pass_rate"],
                    "doc_sha256": spec.doc_sha256,
                    "test_sha256": spec.test_sha256,
                    "ok": ok,
                })
    return report
