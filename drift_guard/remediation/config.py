"""Remediation policy loaded from .drift-guard.json (stdlib only, no YAML).

Example:
{
  "remediation": {
    "default_mode": "revert",
    "auto_apply": {"enabled": false},
    "revert": {"max_marker_age_hours": 72},
    "stacks": {
      "prod-aws":   {"mode": "revert"},
      "dev-azure":  {"mode": "accept", "auto_apply": {"enabled": true}}
    }
  }
}
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

MODES = ("revert", "accept", "report")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class StackPolicy:
    stack: str
    mode: str = "revert"
    auto_apply: bool = False
    max_marker_age_hours: int = 72


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def policy_from_dict(data: dict, stack: str) -> StackPolicy:
    rem = (data or {}).get("remediation", {}) or {}
    base = {
        "mode": rem.get("default_mode", "revert"),
        "auto_apply": rem.get("auto_apply", {}) or {},
        "revert": rem.get("revert", {}) or {},
    }
    stack_cfg = (rem.get("stacks", {}) or {}).get(stack, {}) or {}
    merged = _merge(base, stack_cfg)

    mode = merged.get("mode", "revert")
    if mode not in MODES:
        raise ConfigError(f"stack {stack!r}: unknown mode {mode!r}, expected one of {MODES}")
    auto = merged.get("auto_apply", {})
    if not isinstance(auto, dict):
        raise ConfigError(f"stack {stack!r}: auto_apply must be an object")
    enabled = auto.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ConfigError(f"stack {stack!r}: auto_apply.enabled must be true or false")
    if "max_severity" in auto and auto["max_severity"] != "low":
        # Deliberately not configurable: auto-apply is capped at "low".
        raise ConfigError("auto_apply.max_severity cannot be changed, auto-apply is limited to 'low'")
    age = int(merged.get("revert", {}).get("max_marker_age_hours", 72))
    return StackPolicy(stack=stack, mode=mode, auto_apply=enabled, max_marker_age_hours=age)


def load_policy(path: str | Path | None, stack: str) -> StackPolicy:
    if path is None:
        return policy_from_dict({}, stack)
    p = Path(path)
    if not p.exists():
        return policy_from_dict({}, stack)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{p}: invalid JSON: {exc}") from exc
    return policy_from_dict(data, stack)
