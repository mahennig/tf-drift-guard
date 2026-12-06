"""Revert mode: apply the code state, but only after review (or opt-in auto-apply).

Flow:
  1. Detection finds drift. `remediate` writes a revert marker
     (.drift-guard/revert/<stack>.json) and a PR body. The workflow opens a PR.
  2. A reviewer approves and merges the PR.
  3. The push to the default branch triggers the apply workflow. It plans
     with -target for every address in the marker, runs `verify` against that
     plan and applies exactly that saved plan file.

`verify` is the safety net: the plan must only touch the reviewed addresses
with the reviewed actions, and the marker must not be stale.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .plan import PlannedChange, is_safe_address, planned_changes

MARKER_DIR = Path(".drift-guard/revert")
MARKER_VERSION = 1


def marker_path(repo_root: str | Path, stack: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in stack)
    return Path(repo_root) / MARKER_DIR / f"{safe}.json"


def build_marker(
    stack: str,
    workdir: str,
    targets: list[str],
    apply_plan: dict | None,
    max_severity: str,
    run_url: str | None = None,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    expected = None
    if apply_plan is not None:
        expected = {c.address: c.actions for c in planned_changes(apply_plan)}
    return {
        "version": MARKER_VERSION,
        "stack": stack,
        "workdir": workdir,
        "created_at": now.replace(microsecond=0).isoformat(),
        "max_severity": max_severity,
        "targets": sorted(targets),
        # Actions of the targeted plan shown in the PR. None = not captured,
        # then verify only allows in-place updates and creates.
        "expected_actions": expected,
        "run_url": run_url,
    }


def write_marker(repo_root: str | Path, marker: dict) -> Path:
    p = marker_path(repo_root, marker["stack"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(marker, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return p


@dataclass
class VerifyResult:
    ok: bool
    problems: list[str] = field(default_factory=list)
    changes: list[PlannedChange] = field(default_factory=list)


SAFE_DEFAULT_ACTIONS = (["update"], ["create"])


def verify(
    plan: dict,
    targets: list[str],
    expected_actions: dict[str, list[str]] | None = None,
    allowed_actions: tuple = SAFE_DEFAULT_ACTIONS,
    created_at: str | None = None,
    max_age_hours: int | None = None,
    now: datetime | None = None,
) -> VerifyResult:
    problems = []
    now = now or datetime.now(timezone.utc)
    if created_at and max_age_hours is not None:
        age = now - datetime.fromisoformat(created_at)
        if age > timedelta(hours=max_age_hours):
            problems.append(f"marker is {age} old, limit is {max_age_hours}h: run detection again")
    for t in targets:
        if not is_safe_address(t):
            problems.append(f"unsafe target address {t!r}")
    tset = set(targets)
    changes = planned_changes(plan)
    for c in changes:
        if c.address not in tset:
            problems.append(f"{c.address}: change outside the reviewed targets ({c.actions})")
            continue
        if expected_actions is not None:
            exp = expected_actions.get(c.address)
            if exp != c.actions:
                problems.append(f"{c.address}: actions {c.actions} differ from reviewed {exp}")
        elif c.actions not in [list(a) for a in allowed_actions]:
            problems.append(f"{c.address}: action {c.actions} not allowed without a reviewed plan")
    return VerifyResult(ok=not problems, problems=problems, changes=changes)


def verify_marker(plan: dict, marker: dict, max_age_hours: int, now: datetime | None = None) -> VerifyResult:
    return verify(
        plan,
        marker["targets"],
        expected_actions=marker.get("expected_actions"),
        created_at=marker.get("created_at"),
        max_age_hours=max_age_hours,
        now=now,
    )


def verify_auto_apply(plan: dict, targets: list[str]) -> VerifyResult:
    """Auto-apply: only in-place updates on the drifted addresses."""
    return verify(plan, targets, allowed_actions=(["update"],))


def target_args(targets: list[str]) -> list[str]:
    bad = [t for t in targets if not is_safe_address(t)]
    if bad:
        raise ValueError(f"unsafe target addresses: {bad}")
    return [f"-target={t}" for t in targets]
