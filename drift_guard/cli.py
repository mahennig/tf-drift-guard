"""CLI: python -m drift_guard <befehl>."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

from . import classify as cls
from .report import render_markdown

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_THRESHOLD = 2  # --fail-on erreicht


def _add_classify(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "classify",
        help="Plan-JSON (terraform show -json) nach Schweregrad einstufen",
    )
    p.add_argument("--plan", required=True, help="Pfad zur Ausgabe von 'terraform show -json <planfile>'")
    p.add_argument("--stack", required=True, help="Name des Stacks, z. B. aws/prod-network")
    p.add_argument("--output", default="drift-report.json", help="Pfad für den JSON-Report")
    p.add_argument("--markdown", help="Optional: Markdown-Report zusätzlich in diese Datei schreiben")
    p.add_argument(
        "--source",
        choices=("changes", "drift", "both"),
        default="changes",
        help="resource_changes (Default), resource_drift (-refresh-only) oder beides",
    )
    p.add_argument("--extra-high-type", action="append", default=[], help="Weiterer Ressourcentyp (Glob) als high")
    p.add_argument("--extra-high-attr", action="append", default=[], help="Weiteres Attribut als high")
    p.add_argument("--github-issue", action="store_true", help="Issue des Stacks anlegen/aktualisieren/schließen")
    p.add_argument(
        "--fail-on",
        choices=("low", "medium", "high"),
        help=f"Exit-Code {EXIT_THRESHOLD}, wenn max_severity diese Stufe erreicht",
    )
    p.set_defaults(func=_run_classify)


def _write_github_output(values: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for k, v in values.items():
            fh.write(f"{k}={v}\n")


def _run_classify(args: argparse.Namespace) -> int:
    plan = cls.load_plan(args.plan)
    result = cls.classify_plan(
        plan,
        args.stack,
        source=args.source,
        extra_high_types=args.extra_high_type,
        extra_high_attrs=args.extra_high_attr,
    )

    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(result.to_dict(), fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    from .github_issue import run_url_from_env

    run_url = run_url_from_env()
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    md = render_markdown(result, run_url=run_url, timestamp=timestamp)
    if args.markdown:
        with open(args.markdown, "w", encoding="utf-8") as fh:
            fh.write(md)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md + "\n")

    _write_github_output(
        {
            "drift-detected": "true" if result.has_drift else "false",
            "max-severity": result.max_severity,
            "report-path": args.output,
        }
    )
    print(
        f"[{args.stack}] drift={str(result.has_drift).lower()} "
        f"max_severity={result.max_severity} findings={len(result.findings)}"
    )

    if args.github_issue:
        from .github_issue import client_from_env, sync_issue

        client, repo = client_from_env()
        action, number = sync_issue(client, repo, result, run_url=run_url, timestamp=timestamp)
        print(f"[{args.stack}] issue: {action}" + (f" #{number}" if number else ""))
        _write_github_output({"issue-number": str(number or "")})

    if args.fail_on and cls._RANK[result.max_severity] >= cls._RANK[args.fail_on]:
        return EXIT_THRESHOLD
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="drift_guard", description="Terraform/OpenTofu Drift Guard")
    sub = parser.add_subparsers(dest="command", required=True)
    _add_classify(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError, RuntimeError) as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return EXIT_ERROR
