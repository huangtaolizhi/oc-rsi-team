"""Parse OpenCollab trajectory.jsonl into compact diagnostics for GEPA reflection."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def summarize_trajectory(artifacts_dir: Path) -> dict[str, Any]:
    """Summarize OpenCollab trajectory.jsonl: per-role tokens, steps, terminal reasons, tool errors, handoffs."""
    traj_path = artifacts_dir / "trajectory.jsonl"
    if not traj_path.exists():
        return {
            "exists": False,
            "total_tokens": 0,
            "llm_calls": 0,
            "role_tokens": {},
            "sessions": [],
            "handoffs": [],
            "tool_errors": [],
            "tester_verdicts": [],
        }

    sessions: list[dict[str, Any]] = []
    handoffs: list[str] = []
    tool_errors: list[str] = []
    tester_verdicts: list[str] = []
    worktree_changes: list[dict[str, Any]] = []
    coder_tool_stats: dict[str, int] = {}
    coder_bash_samples: list[str] = []
    role_tokens: dict[str, int] = {}
    llm_calls = 0
    total_tokens_from_llm = 0
    last_llm_content_by_aid: dict[int, str] = {}

    for raw in traj_path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            continue
        etype = ev.get("type")
        role = ev.get("role") or "system"
        payload = ev.get("payload") or {}
        metrics = ev.get("metrics") or {}

        if etype == "llm_call":
            llm_calls += 1
            tok = int(metrics.get("tokens") or 0)
            total_tokens_from_llm += tok
            role_tokens[role] = role_tokens.get(role, 0) + tok
            aid = payload.get("aid")
            content = (payload.get("content") or "").strip()
            if isinstance(aid, int) and content:
                last_llm_content_by_aid[aid] = content

        elif etype == "tool_exec":
            tool = payload.get("tool", "")
            result = str(payload.get("result", ""))
            args = payload.get("args") or {}
            if role == "coder":
                coder_tool_stats[tool] = coder_tool_stats.get(tool, 0) + 1
                if tool == "bash" and len(coder_bash_samples) < 4:
                    cmd_arg = args.get("command")
                    if isinstance(cmd_arg, dict):
                        cmd_str = str(cmd_arg.get("preview", ""))
                    else:
                        cmd_str = str(cmd_arg or "")
                    coder_bash_samples.append(cmd_str.replace("\n", " ")[:120])
            if tool in ("spawn_agent", "adopt_agent"):
                if tool == "spawn_agent":
                    target_role = args.get("role", "?")
                    task_snippet = str(args.get("task", ""))[:100]
                    handoffs.append(f"{role}->spawn({target_role}, task={task_snippet})")
                else:
                    aid_arg = args.get("aid")
                    handoffs.append(f"{role}->adopt(aid={aid_arg}) => {result[:120]}")
            if any(marker in result for marker in ("Error:", "Traceback", "Permission denied", "refused", "conflict")):
                tool_errors.append(f"{role}.{tool}: {result[:180]}")

        elif etype == "worktree_changes":
            worktree_changes.append({
                "aid": payload.get("aid"),
                "role": payload.get("role"),
                "files": [f.get("path") for f in (payload.get("files") or []) if isinstance(f, dict)],
                "diff_chars": int(payload.get("diff_chars") or 0),
            })

        elif etype == "session_terminal":
            aid = payload.get("aid")
            used = int(payload.get("used_tokens") or 0)
            s_role = payload.get("role") or role
            sessions.append({
                "aid": aid,
                "role": s_role,
                "phase": payload.get("phase"),
                "terminal_reason": payload.get("terminal_reason"),
                "steps": payload.get("step_count"),
                "used_tokens": used,
                "max_budget_tokens": payload.get("max_budget_tokens"),
            })
            if s_role == "tester" and isinstance(aid, int):
                last_txt = last_llm_content_by_aid.get(aid, "")
                first_line = last_txt.splitlines()[0].strip() if last_txt else ""
                tester_verdicts.append(f"aid={aid}: {first_line[:140]}")

    total_tokens_from_sessions = sum(s["used_tokens"] for s in sessions)
    total_tokens = max(total_tokens_from_sessions, total_tokens_from_llm)

    return {
        "exists": True,
        "total_tokens": total_tokens,
        "llm_calls": llm_calls,
        "role_tokens": role_tokens,
        "sessions": sessions,
        "worktree_changes": worktree_changes[:12],
        "coder_tool_stats": coder_tool_stats,
        "coder_bash_samples": coder_bash_samples,
        "handoffs": handoffs[:12],
        "tool_errors": tool_errors[:8],
        "tester_verdicts": tester_verdicts[:6],
    }
