"""CLI: python -m drift_guard.remediation <decide|remediate|verify|targets>."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import accept, decide as decide_mod, render, revert
from .config import ConfigError, load_policy
from .plan import drifted_resources, load_plan


def _gh_output(**values) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for k, v in values.items():
            fh.write(f"{k}={v}\n")


def _load_json(path: str | None, optional: bool = False) -> dict | None:
    if not path:
        return None
    p = Path(path)
    if optional and not p.exists():
        # No classifier report: every resource counts as "high" (fail-safe).
        print(f"report {p} not found, severities treated as high", file=sys.stderr)
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--plan", required=True, help="terraform show -json of the drift (refresh-only) plan")
    p.add_argument("--report", help="drift-report.json from the classifier")
    p.add_argument("--stack", required=True)
    p.add_argument("--config", default=".drift-guard.json")
    p.add_argument("--out-dir", default="drift-guard-out")


def _decide(args):
    policy = load_policy(args.config, args.stack)
    drift = drifted_resources(load_plan(args.plan))
    report = _load_json(args.report, optional=True)
    decision = decide_mod.decide(policy, drift, report)
    return policy, drift, report, decision


def cmd_decide(args) -> int:
    _, _, _, decision = _decide(args)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "decision.json").write_text(json.dumps(decision.to_dict(), indent=2) + "\n", encoding="utf-8")
    (out / "targets.txt").write_text("".join(a + "\n" for a in revert.target_args(decision.targets)), encoding="utf-8")
    _gh_output(action=decision.action, **{"max-severity": decision.max_severity})
    print(json.dumps(decision.to_dict(), indent=2))
    return 0


def cmd_remediate(args) -> int:
    policy, drift, report, decision = _decide(args)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sev = decide_mod.severity_by_address(report)
    apply_plan = _load_json(args.apply_plan)
    edits = None
    changed = False

    if decision.action == "revert_pr":
        marker = revert.build_marker(
            policy.stack, args.workdir, decision.targets, apply_plan, decision.max_severity, args.run_url
        )
        path = revert.write_marker(args.repo_root, marker)
        print(f"wrote revert marker {path}")
        changed = True
    elif decision.action == "accept_pr":
        edits = accept.accept_drift(Path(args.repo_root) / args.workdir, drift)
        changed = any(e.status == "changed" for e in edits)
        (out / "edits.json").write_text(json.dumps([e.__dict__ for e in edits], indent=2) + "\n", encoding="utf-8")
        for e in edits:
            print(f"[{e.status}] {e.address} {e.attribute or ''}: {e.note}")
        # Even without automatic edits the PR is useful: it carries the manual checklist.
        changed = changed or bool(edits)

    (out / "decision.json").write_text(json.dumps(decision.to_dict(), indent=2) + "\n", encoding="utf-8")
    if decision.action in ("revert_pr", "accept_pr"):
        (out / "pr-title.txt").write_text(render.pr_title(decision) + "\n", encoding="utf-8")
        (out / "pr-body.md").write_text(
            render.pr_body(decision, drift, sev, edits, apply_plan, args.run_url), encoding="utf-8"
        )
    safe_stack = "".join(c if c.isalnum() or c in "-_" else "_" for c in policy.stack)
    _gh_output(
        action=decision.action,
        **{
            "max-severity": decision.max_severity,
            "branch": f"drift-guard/{decision.mode}/{safe_stack}",
            "has-changes": str(changed).lower(),
        },
    )
    print(f"action={decision.action} max_severity={decision.max_severity}")
    return 0


def cmd_verify(args) -> int:
    plan = load_plan(args.plan)
    if args.marker:
        marker = _load_json(args.marker)
        policy = load_policy(args.config, marker["stack"])
        result = revert.verify_marker(plan, marker, policy.max_marker_age_hours)
    else:
        decision = _load_json(args.decision)
        if decision["action"] != "auto_apply":
            print(f"decision is {decision['action']!r}, not auto_apply", file=sys.stderr)
            return 1
        result = revert.verify_auto_apply(plan, decision["targets"])
    for c in result.changes:
        print(f"plan: {c.address} {c.actions}")
    if not result.ok:
        for p in result.problems:
            print(f"::error::{p}", file=sys.stderr)
        return 1
    if not result.changes:
        print("nothing to apply")
    _gh_output(**{"has-changes": str(bool(result.changes)).lower()})
    print("verify ok")
    return 0


def cmd_targets(args) -> int:
    data = _load_json(args.marker or args.decision)
    for a in revert.target_args(data["targets"]):
        print(a)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m drift_guard.remediation")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("decide", help="decide the remediation action")
    _common(p)
    p.set_defaults(func=cmd_decide)

    p = sub.add_parser("remediate", help="write revert marker or accept edits plus PR body")
    _common(p)
    p.add_argument("--workdir", default=".", help="Terraform root module, relative to --repo-root")
    p.add_argument("--repo-root", default=".")
    p.add_argument("--apply-plan", help="terraform show -json of the targeted plan (revert PR preview)")
    p.add_argument("--run-url")
    p.set_defaults(func=cmd_remediate)

    p = sub.add_parser("verify", help="check a plan before apply")
    p.add_argument("--plan", required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--marker", help="revert marker (after PR merge)")
    g.add_argument("--decision", help="decision.json (auto-apply)")
    p.add_argument("--config", default=".drift-guard.json")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("targets", help="print -target arguments")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--marker")
    g.add_argument("--decision")
    p.set_defaults(func=cmd_targets)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, ValueError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
