"""Accept mode: change the HCL so the code matches the real infrastructure."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import hcl
from .plan import DriftedResource

# Attributes that are computed by the provider and never belong into code.
IGNORED_ATTRIBUTES = {"tags_all", "id", "arn", "etag", "last_modified", "timeouts"}


@dataclass
class EditResult:
    address: str
    attribute: str | None
    status: str  # changed | manual
    note: str
    file: str | None = None


def _find_block(files: list[Path], texts: dict[Path, str], rtype: str, name: str):
    for f in files:
        block = hcl.find_resource_block(texts[f], rtype, name)
        if block:
            return f, block
    return None, None


def accept_drift(workdir: str | Path, drift: list[DriftedResource], write: bool = True) -> list[EditResult]:
    root = Path(workdir)
    files = sorted(root.glob("*.tf"))
    texts = {f: f.read_text(encoding="utf-8") for f in files}
    results: list[EditResult] = []

    for r in drift:
        if not r.is_root_module:
            results.append(EditResult(r.address, None, "manual", "resource in a module: v1 edits only the root module"))
            continue
        if r.index is not None:
            results.append(EditResult(r.address, None, "manual", "count/for_each instance: an edit would affect all instances"))
            continue
        if r.deleted:
            results.append(EditResult(
                r.address, None, "manual",
                "deleted outside Terraform: remove the block and add a `removed` block, or re-create via revert",
            ))
            continue
        f, block = _find_block(files, texts, r.type, r.name)
        if block is None:
            results.append(EditResult(r.address, None, "manual", f"resource block not found in {root}/*.tf"))
            continue

        before = r.before if isinstance(r.before, dict) else {}
        after = r.after if isinstance(r.after, dict) else {}
        # Edit attributes back-to-front so earlier offsets stay valid.
        attrs = hcl.top_level_attributes(texts[f], block)
        planned = []
        for name in r.changed_attributes:
            if name in IGNORED_ATTRIBUTES:
                continue
            real = after.get(name)
            attr = attrs.get(name)
            if attr is None:
                results.append(EditResult(r.address, name, "manual", "attribute not set in code (possibly computed), not added automatically", str(f)))
                continue
            current = texts[f][attr.value_start:attr.value_end]
            if not hcl.is_literal(current):
                results.append(EditResult(r.address, name, "manual", f"code uses an expression (`{current.strip()[:60]}`), adjust the source of the value", str(f)))
                continue
            if real is None:
                results.append(EditResult(r.address, name, "manual", "attribute is null in reality, remove it manually if intended", str(f)))
                continue
            if not hcl.is_simple_value(real):
                results.append(EditResult(r.address, name, "manual", "complex value (nested block/object list), not edited automatically", str(f)))
                continue
            planned.append((attr, name, real, before.get(name)))

        for attr, name, real, old in sorted(planned, key=lambda p: p[0].value_start, reverse=True):
            texts[f] = hcl.replace_attribute(texts[f], attr, real)
            results.append(EditResult(r.address, name, "changed", f"{_short(old)} -> {_short(real)}", str(f)))

    if write:
        for f in files:
            if texts[f] != f.read_text(encoding="utf-8"):
                f.write_text(texts[f], encoding="utf-8")
    return results


def _short(v) -> str:
    s = hcl.render(v).replace("\n", " ")
    s = " ".join(s.split())
    return s if len(s) <= 80 else s[:77] + "..."
