"""Read drift out of `terraform show -json` output.

Works with refresh-only plans (drift is in `resource_drift`) and with normal
plans (drift in `resource_drift`, pending changes in `resource_changes`).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

IGNORED_ACTIONS = {("no-op",), ("read",)}


@dataclass
class DriftedResource:
    address: str
    type: str
    name: str
    provider: str
    actions: list[str]
    before: Any  # last known state
    after: Any  # real infrastructure
    module_address: str | None = None
    index: Any = None
    changed_attributes: list[str] = field(default_factory=list)

    @property
    def is_root_module(self) -> bool:
        return not self.module_address

    @property
    def deleted(self) -> bool:
        return "delete" in self.actions and self.after is None


@dataclass
class PlannedChange:
    address: str
    actions: list[str]


def _provider_short(name: str) -> str:
    # "registry.terraform.io/hashicorp/aws" -> "aws", "azurerm" stays
    return name.rsplit("/", 1)[-1] if name else ""


def changed_top_level_attributes(before: Any, after: Any) -> list[str]:
    if not isinstance(before, dict) or not isinstance(after, dict):
        return []
    keys = set(before) | set(after)
    return sorted(k for k in keys if before.get(k) != after.get(k))


def load_plan(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def drifted_resources(plan: dict) -> list[DriftedResource]:
    out = []
    for rc in plan.get("resource_drift", []) or []:
        if rc.get("mode", "managed") != "managed":
            continue
        change = rc.get("change", {}) or {}
        actions = list(change.get("actions", []))
        if tuple(actions) in IGNORED_ACTIONS:
            continue
        before, after = change.get("before"), change.get("after")
        out.append(
            DriftedResource(
                address=rc["address"],
                type=rc.get("type", ""),
                name=rc.get("name", ""),
                provider=_provider_short(rc.get("provider_name", "")),
                actions=actions,
                before=before,
                after=after,
                module_address=rc.get("module_address"),
                index=rc.get("index"),
                changed_attributes=changed_top_level_attributes(before, after),
            )
        )
    return out


def planned_changes(plan: dict) -> list[PlannedChange]:
    """Changes a normal `terraform plan` would make (empty for refresh-only plans)."""
    out = []
    for rc in plan.get("resource_changes", []) or []:
        actions = list((rc.get("change") or {}).get("actions", []))
        if tuple(actions) in IGNORED_ACTIONS or not actions:
            continue
        out.append(PlannedChange(address=rc["address"], actions=actions))
    return out


# Resource address grammar: dotted identifiers, each optionally followed by a numeric or
# quoted instance key. for_each keys may hold anything printable (CIDRs, paths, e-mail
# addresses); quotes and backslashes must be escaped, as Terraform prints them.
_IDENT = r"[A-Za-z_][A-Za-z0-9_-]*"
_INDEX = r"""\[(?:\d+|"(?:[^"\\\x00-\x1f\x7f]|\\.)*")\]"""
_ADDR_SAFE = re.compile(rf"{_IDENT}(?:{_INDEX})?(?:\.{_IDENT}(?:{_INDEX})?)+")


def is_safe_address(address: str) -> bool:
    """Accept only real resource addresses before they become `-target=` arguments."""
    return bool(_ADDR_SAFE.fullmatch(address))
