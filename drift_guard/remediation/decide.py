"""Decide how a drift gets remediated."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from . import AUTO_APPLY_MAX_SEVERITY, SEVERITY_ORDER
from .config import StackPolicy
from .plan import DriftedResource, is_safe_address

# Unknown or missing severity is treated as high (fail-safe).
UNKNOWN_SEVERITY = "high"


@dataclass
class Decision:
    stack: str
    mode: str
    action: str  # none | report | auto_apply | revert_pr | accept_pr
    max_severity: str
    targets: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def severity_by_address(report: dict | None) -> dict[str, str]:
    """Accepts the classifier report (`findings`, alternatively `resources`)."""
    if not report:
        return {}
    items = report.get("findings") or report.get("resources") or []
    return {i["address"]: i.get("severity", UNKNOWN_SEVERITY) for i in items if "address" in i}


def _max(sevs: list[str]) -> str:
    if not sevs:
        return "none"
    return max(sevs, key=lambda s: SEVERITY_ORDER.get(s, SEVERITY_ORDER[UNKNOWN_SEVERITY]))


def decide(policy: StackPolicy, drift: list[DriftedResource], report: dict | None) -> Decision:
    sev = severity_by_address(report)
    per_resource = {d.address: sev.get(d.address, UNKNOWN_SEVERITY) for d in drift}
    max_sev = _max(list(per_resource.values()))
    if report and report.get("max_severity") in SEVERITY_ORDER:
        # Never go below what the classifier reported.
        max_sev = _max([max_sev, report["max_severity"]])

    targets = sorted(per_resource)
    d = Decision(stack=policy.stack, mode=policy.mode, action="none", max_severity=max_sev, targets=targets)

    if not drift:
        d.max_severity = "none"
        d.reasons.append("no drift detected")
        return d

    if policy.mode == "report":
        d.action = "report"
        d.reasons.append("mode 'report': no remediation")
        return d

    if policy.mode == "accept":
        d.action = "accept_pr"
        d.reasons.append("mode 'accept': PR adapts the code to the real infrastructure")
        if policy.auto_apply:
            d.reasons.append("auto_apply ignored in accept mode (an apply would undo the accepted change)")
        return d

    # mode == revert
    blockers = auto_apply_blockers(policy, drift, per_resource, max_sev)
    if not blockers:
        d.action = "auto_apply"
        d.reasons.append("auto_apply opt-in, all drift low severity, update-only")
    else:
        d.action = "revert_pr"
        d.reasons.append("mode 'revert': PR approval triggers apply of the code state")
        if policy.auto_apply:
            d.reasons.extend(f"auto_apply skipped: {b}" for b in blockers)
    return d


def auto_apply_blockers(
    policy: StackPolicy, drift: list[DriftedResource], per_resource: dict[str, str], max_sev: str
) -> list[str]:
    blockers = []
    if not policy.auto_apply:
        blockers.append("not enabled (opt-in)")
        return blockers
    cap = SEVERITY_ORDER[AUTO_APPLY_MAX_SEVERITY]
    if SEVERITY_ORDER.get(max_sev, 99) > cap:
        blockers.append(f"max severity {max_sev!r} above {AUTO_APPLY_MAX_SEVERITY!r}")
    for addr, s in sorted(per_resource.items()):
        if SEVERITY_ORDER.get(s, 99) > cap:
            blockers.append(f"{addr} has severity {s!r}")
    for r in drift:
        if r.actions != ["update"]:
            blockers.append(f"{r.address} drift action {r.actions} is not a plain update")
        if not is_safe_address(r.address):
            blockers.append(f"{r.address} has an unexpected address format")
    return blockers
