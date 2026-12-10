"""Compile modular candidate components into a validated OpenCollab team YAML."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re
import tempfile
import yaml

from opencollab.teams import load_team_config

TARGET_COMPONENTS = ("analyst.md", "coder.md", "tester.md", "team_meta.yaml")
ALL_COMPONENTS = ("analyst.md", "coder.md", "tester.md", "team_meta.yaml", "improver.md")

ALLOWED_TOOLS_BY_ROLE = {
    "analyst": {"adopt_agent", "ask_user", "file_read", "grep", "spawn_agent", "use_skill"},
    "coder": {"apply_patch", "bash", "file_read", "file_write", "git_diff", "grep"},
    "tester": {"bash", "file_read", "git_diff", "grep"},
}
REQUIRED_TOOLS_BY_ROLE = {
    "analyst": {"adopt_agent", "spawn_agent"},
    "coder": {"bash", "file_read"},
    "tester": {"bash", "file_read"},
}
MAX_PROMPT_CHARS = 8000


def load_seed_candidate(seed_dir: Path) -> dict[str, str]:
    """Load the Gen-0 candidate dictionary from a seed directory."""
    prompts_dir = seed_dir / "prompts"
    return {
        "analyst.md": (prompts_dir / "analyst.md").read_text(encoding="utf-8"),
        "coder.md": (prompts_dir / "coder.md").read_text(encoding="utf-8"),
        "tester.md": (prompts_dir / "tester.md").read_text(encoding="utf-8"),
        "team_meta.yaml": (seed_dir / "team_meta.yaml").read_text(encoding="utf-8"),
        "improver.md": (prompts_dir / "improver.md").read_text(encoding="utf-8"),
    }


def save_candidate(candidate: Mapping[str, str], out_dir: Path) -> Path:
    """Persist modular candidate files and the compiled OpenCollab team.yaml."""
    prompts_dir = out_dir / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    for key in ("analyst.md", "coder.md", "tester.md", "improver.md"):
        if key in candidate:
            (prompts_dir / key).write_text(candidate[key], encoding="utf-8")
    (out_dir / "team_meta.yaml").write_text(candidate["team_meta.yaml"], encoding="utf-8")
    compiled_yaml = compile_team_yaml(candidate)
    team_yaml_path = out_dir / "team.yaml"
    team_yaml_path.write_text(compiled_yaml, encoding="utf-8")
    return team_yaml_path


def validate_candidate(
    candidate: Mapping[str, str],
    *,
    forbidden_terms: tuple[str, ...] = (),
    expected_total_budget: int | None = None,
) -> list[str]:
    """Validate candidate structure, safety constraints, and OpenCollab team schema."""
    errors: list[str] = []
    for key in ALL_COMPONENTS:
        val = candidate.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"Missing or empty component: {key}")
            continue
        if key.endswith(".md") and len(val) > MAX_PROMPT_CHARS:
            errors.append(f"Prompt {key} exceeds max length ({len(val)} > {MAX_PROMPT_CHARS})")

    if errors:
        return errors

    # Anti-hardcoding check against training task identifiers.
    if forbidden_terms:
        combined_lower = "\n".join(candidate[k] for k in ALL_COMPONENTS).lower()
        for term in forbidden_terms:
            t = term.strip().lower()
            if len(t) >= 5 and re.search(rf"\b{re.escape(t)}\b", combined_lower):
                errors.append(f"Potential task-specific hardcoding detected: {term!r}")

    # Validate team_meta.yaml structure and tool/role safety boundaries.
    try:
        meta = yaml.safe_load(candidate["team_meta.yaml"])
    except Exception as exc:
        return [f"Invalid YAML in team_meta.yaml: {exc}"]

    if not isinstance(meta, dict):
        return ["team_meta.yaml must parse to a YAML mapping"]

    if meta.get("entry") != "analyst":
        errors.append("team_meta.yaml entry role must remain 'analyst'")
    if meta.get("isolation") != "docker-session":
        errors.append("team_meta.yaml isolation must remain 'docker-session'")

    roles = meta.get("roles")
    if not isinstance(roles, dict) or set(roles.keys()) != {"analyst", "coder", "tester"}:
        errors.append("team_meta.yaml roles must be exactly {analyst, coder, tester}")
    else:
        for role_name, role_cfg in roles.items():
            if not isinstance(role_cfg, dict):
                errors.append(f"Role {role_name} must be a mapping")
                continue
            tools = role_cfg.get("tools", [])
            if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
                errors.append(f"Role {role_name} tools must be a list of strings")
                continue
            tool_set = set(tools)
            disallowed = tool_set - ALLOWED_TOOLS_BY_ROLE[role_name]
            if disallowed:
                errors.append(f"Role {role_name} has disallowed tools: {sorted(disallowed)}")
            missing_req = REQUIRED_TOOLS_BY_ROLE[role_name] - tool_set
            if missing_req:
                errors.append(f"Role {role_name} missing required tools: {sorted(missing_req)}")
            if role_name == "analyst" and role_cfg.get("isolation") != "shared":
                errors.append("Analyst role must keep isolation: shared")
            if "budget" in role_cfg and role_cfg["budget"] is not None:
                errors.append(
                    f"Role {role_name} must NOT declare per-role budget in dynamic-spawn teams "
                    f"(OpenCollab requires prebuild_team=True for role budgets, which forbids dynamic spawn_agent); "
                    f"use shared team budget ({expected_total_budget or 'default'}) by omitting role budget."
                )

    if errors:
        return errors

    # Compile and verify via OpenCollab native loader.
    try:
        compiled = compile_team_yaml(candidate)
        with tempfile.TemporaryDirectory(prefix="oc-rsi-validate-") as tmp:
            p = Path(tmp) / "team.yaml"
            p.write_text(compiled, encoding="utf-8")
            load_team_config(path=p)
    except Exception as exc:
        errors.append(f"OpenCollab load_team_config rejected compiled YAML: {exc}")

    return errors


def compile_team_yaml(candidate: Mapping[str, str]) -> str:
    """Merge modular role prompts into team_meta.yaml and serialize to YAML."""
    meta = yaml.safe_load(candidate["team_meta.yaml"])
    if not isinstance(meta, dict):
        raise ValueError("team_meta.yaml must be a mapping")
    roles = meta.get("roles")
    if not isinstance(roles, dict):
        raise ValueError("team_meta.yaml missing roles mapping")
    for role_name in ("analyst", "coder", "tester"):
        if role_name not in roles or not isinstance(roles[role_name], dict):
            raise ValueError(f"team_meta.yaml missing role {role_name}")
        roles[role_name]["prompt"] = candidate[f"{role_name}.md"].rstrip() + "\n"
    return yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=100)
