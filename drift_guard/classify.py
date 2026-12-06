"""Stuft Änderungen aus `terraform show -json <planfile>` nach Schweregrad ein.

Eingabe ist das JSON-Planformat von Terraform/OpenTofu (format_version 1.x).
Relevante Felder:

- ``resource_changes``: was ``terraform apply`` tun würde, um Code und Realität
  wieder anzugleichen. Bei einem Drift-Lauf (Code unverändert) ist das genau der
  Drift aus Sicht des Codes.
- ``resource_drift``: was Terraform beim Refresh als außerhalb von Terraform
  geändert erkannt hat. Wird mit ``source="drift"`` ausgewertet, z. B. bei
  ``terraform plan -refresh-only``.
"""

from __future__ import annotations

import fnmatch
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

SCHEMA_VERSION = 1

SEVERITIES = ("none", "low", "medium", "high")
_RANK = {s: i for i, s in enumerate(SEVERITIES)}

# Ressourcentypen, deren Änderung immer "high" ist (Netzwerk-Sicherheit, Identität).
# ANNAHME: Liste deckt die gängigen AWS-/Azure-Typen ab, ist aber nicht vollständig.
HIGH_RISK_TYPES: tuple[str, ...] = (
    # AWS Netzwerk-Sicherheit
    "aws_security_group",
    "aws_security_group_rule",
    "aws_vpc_security_group_ingress_rule",
    "aws_vpc_security_group_egress_rule",
    "aws_default_security_group",
    "aws_network_acl",
    "aws_network_acl_rule",
    "aws_default_network_acl",
    # AWS IAM und ressourcenbasierte Policies
    "aws_iam_*",
    "aws_s3_bucket_policy",
    "aws_s3_bucket_public_access_block",
    "aws_kms_key_policy",
    "aws_organizations_policy*",
    # Azure Netzwerk-Sicherheit
    "azurerm_network_security_group",
    "azurerm_network_security_rule",
    "azurerm_subnet_network_security_group_association",
    "azurerm_network_interface_security_group_association",
    "azurerm_firewall*",
    # Azure Identität und RBAC
    "azurerm_role_assignment",
    "azurerm_role_definition",
    "azurerm_user_assigned_identity",
    "azurerm_federated_identity_credential",
    "azurerm_key_vault_access_policy",
    "azuread_*",
)

# Attribute, die auch an "normalen" Ressourcen ein Sicherheitsrisiko sind.
# ANNAHME: Auswahl der häufigsten Fälle; per --extra-high-attr erweiterbar.
HIGH_RISK_ATTRIBUTES: tuple[str, ...] = (
    "vpc_security_group_ids",
    "security_groups",
    "security_group_ids",
    "ingress",
    "egress",
    "policy",
    "assume_role_policy",
    "iam_instance_profile",
    "publicly_accessible",
    "public_network_access_enabled",
    "network_rules",
    "security_rule",
    "network_security_group_id",
    "identity",
    "access_policy",
)

# Attribute, deren alleinige Änderung "low" ist.
LOW_RISK_ATTRIBUTES: tuple[str, ...] = ("tags", "tags_all")

# Aktionen ohne Wirkung.
_IGNORED_ACTIONS = ({"no-op"}, {"read"})


@dataclass
class Finding:
    address: str
    provider: str
    type: str
    actions: list[str]
    severity: str
    changed_attributes: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


@dataclass
class Result:
    stack: str
    max_severity: str
    findings: list[Finding]
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "stack": self.stack,
            "drift": self.has_drift,
            "max_severity": self.max_severity,
            "findings": [asdict(f) for f in self.findings],
        }

    @property
    def has_drift(self) -> bool:
        return bool(self.findings)


def max_severity(severities: Iterable[str]) -> str:
    best = "none"
    for s in severities:
        if _RANK[s] > _RANK[best]:
            best = s
    return best


def _short_provider(provider_name: str) -> str:
    """'registry.terraform.io/hashicorp/aws' -> 'aws'."""
    return provider_name.rsplit("/", 1)[-1] if provider_name else ""


def _matches(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def changed_attributes(change: dict[str, Any]) -> list[str]:
    """Top-Level-Attribute, die sich zwischen before und after unterscheiden.

    Attribute, die erst nach dem Apply bekannt sind (``after_unknown``), zählen
    als geändert.
    """
    before = change.get("before") or {}
    after = change.get("after") or {}
    unknown = change.get("after_unknown") or {}
    if not isinstance(before, dict) or not isinstance(after, dict):
        return []
    keys = set(before) | set(after)
    changed = {k for k in keys if before.get(k) != after.get(k)}
    if isinstance(unknown, dict):
        # after_unknown enthält true oder verschachtelte Strukturen mit true.
        changed |= {k for k, v in unknown.items() if _contains_true(v)}
    return sorted(changed)


def _contains_true(value: Any) -> bool:
    if value is True:
        return True
    if isinstance(value, dict):
        return any(_contains_true(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_true(v) for v in value)
    return False


def classify_change(
    rc: dict[str, Any],
    *,
    high_types: Iterable[str] = HIGH_RISK_TYPES,
    high_attrs: Iterable[str] = HIGH_RISK_ATTRIBUTES,
    low_attrs: Iterable[str] = LOW_RISK_ATTRIBUTES,
) -> Finding | None:
    """Stuft eine einzelne resource_change ein. None, wenn keine Änderung."""
    change = rc.get("change") or {}
    actions = list(change.get("actions") or [])
    if not actions or set(actions) in _IGNORED_ACTIONS:
        return None

    rtype = rc.get("type", "")
    attrs = changed_attributes(change)
    high_attrs = tuple(high_attrs)
    low_attrs = tuple(low_attrs)
    reasons: list[str] = []
    severity = "medium"

    if "delete" in actions:
        severity = "high"
        reasons.append(
            "Ressource wird ersetzt (delete+create)"
            if "create" in actions
            else "Ressource wird gelöscht"
        )
    elif actions == ["create"]:
        # ANNAHME: Im Drift-Lauf ist der Code unverändert. Ein geplantes "create"
        # heißt dann, dass die Ressource außerhalb von Terraform gelöscht wurde.
        severity = "high"
        reasons.append("Ressource fehlt in der Cloud (außerhalb von Terraform gelöscht?)")

    if _matches(rtype, high_types):
        severity = "high"
        reasons.append(f"Sicherheitsrelevanter Ressourcentyp {rtype}")

    risky = [a for a in attrs if a in high_attrs]
    if risky:
        severity = "high"
        reasons.append("Sicherheitsrelevante Attribute: " + ", ".join(risky))

    if severity == "medium" and actions == ["update"]:
        if attrs and all(a in low_attrs for a in attrs):
            severity = "low"
            reasons.append("Nur Tags geändert")
        else:
            reasons.append("Konfiguration geändert")

    return Finding(
        address=rc.get("address", ""),
        provider=_short_provider(rc.get("provider_name", "")),
        type=rtype,
        actions=actions,
        severity=severity,
        changed_attributes=attrs,
        reasons=reasons,
    )


def classify_plan(
    plan: dict[str, Any],
    stack: str,
    *,
    source: str = "changes",
    extra_high_types: Iterable[str] = (),
    extra_high_attrs: Iterable[str] = (),
) -> Result:
    """Stuft alle Änderungen eines Plans ein.

    source: "changes" (resource_changes), "drift" (resource_drift) oder "both".
    """
    if source not in ("changes", "drift", "both"):
        raise ValueError(f"unbekannte source: {source}")
    entries: list[dict[str, Any]] = []
    if source in ("changes", "both"):
        entries += plan.get("resource_changes") or []
    if source in ("drift", "both"):
        entries += plan.get("resource_drift") or []

    high_types = HIGH_RISK_TYPES + tuple(extra_high_types)
    high_attrs = HIGH_RISK_ATTRIBUTES + tuple(extra_high_attrs)

    findings: dict[str, Finding] = {}
    for rc in entries:
        f = classify_change(rc, high_types=high_types, high_attrs=high_attrs)
        if f is None:
            continue
        prev = findings.get(f.address)
        # Bei source="both" die schwerere Einstufung je Adresse behalten.
        if prev is None or _RANK[f.severity] > _RANK[prev.severity]:
            findings[f.address] = f

    ordered = sorted(findings.values(), key=lambda f: (-_RANK[f.severity], f.address))
    return Result(
        stack=stack,
        max_severity=max_severity(f.severity for f in ordered),
        findings=ordered,
    )


def load_plan(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        plan = json.load(fh)
    if not isinstance(plan, dict) or "format_version" not in plan:
        raise ValueError(
            f"{path} ist kein Terraform-Plan-JSON (erwartet Ausgabe von "
            "'terraform show -json <planfile>')"
        )
    return plan
