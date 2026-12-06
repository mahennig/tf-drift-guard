"""Self-healing for Terraform drift.

Modes:
  revert  Code is the source of truth. Opens a PR with a revert marker; merging
          the PR triggers an apply of the code state (scoped to drifted resources).
  accept  Reality is the source of truth. Opens a PR that changes the HCL so the
          code matches the real infrastructure.
  report  No remediation, only reporting.

Auto-apply (no PR) is opt-in and only allowed for drift with max severity "low".
"""

SEVERITY_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}

# Hard cap: auto-apply never runs above this severity, regardless of config.
AUTO_APPLY_MAX_SEVERITY = "low"
