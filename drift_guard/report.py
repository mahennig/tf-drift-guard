"""Markdown-Bericht für Issue-Body und GitHub Step Summary."""

from __future__ import annotations

from .classify import Result

_ICON = {"none": "✅", "low": "🟢", "medium": "🟡", "high": "🔴"}


def issue_marker(stack: str) -> str:
    """Unsichtbarer Marker, über den das Issue eines Stacks wiedergefunden wird."""
    return f"<!-- drift-guard:stack={stack} -->"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(result: Result, *, run_url: str | None = None, timestamp: str | None = None) -> str:
    counts = {s: 0 for s in ("high", "medium", "low")}
    for f in result.findings:
        counts[f.severity] += 1

    lines = [
        issue_marker(result.stack),
        f"## {_ICON[result.max_severity]} Drift im Stack `{result.stack}`",
        "",
    ]
    if not result.has_drift:
        lines.append("Kein Drift erkannt.")
    else:
        lines.append(
            f"**Höchster Schweregrad: {result.max_severity}** · "
            f"high: {counts['high']} · medium: {counts['medium']} · low: {counts['low']}"
        )
        lines += [
            "",
            "| Schweregrad | Ressource | Aktion | Geänderte Attribute | Begründung |",
            "|---|---|---|---|---|",
        ]
        for f in result.findings:
            attrs = ", ".join(f"`{a}`" for a in f.changed_attributes) or "–"
            lines.append(
                f"| {_ICON[f.severity]} {f.severity} | `{_cell(f.address)}` | "
                f"{'/'.join(f.actions)} | {_cell(attrs)} | {_cell('; '.join(f.reasons))} |"
            )
    lines.append("")
    meta = []
    if timestamp:
        meta.append(f"Letzter Lauf: {timestamp}")
    if run_url:
        meta.append(f"[Workflow-Lauf]({run_url})")
    if meta:
        lines.append(" · ".join(meta))
        lines.append("")
    lines.append("_Dieses Issue wird von tf-drift-guard bei jedem Lauf aktualisiert._")
    return "\n".join(lines) + "\n"
