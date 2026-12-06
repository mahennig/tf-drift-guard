"""Minimal HCL text editing: find resource blocks, replace literal attributes.

Not a full HCL parser. It understands enough structure (strings, comments,
heredocs, nested brackets) to locate a top-level attribute inside a resource
block and to tell literal values apart from expressions.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

_HEREDOC = re.compile(r"<<-?([A-Za-z_][A-Za-z0-9_]*)[ \t]*\n")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")  # keys with "-" get quoted
_OPEN = {"{": "}", "[": "]", "(": ")"}


def _skip_special(text: str, i: int) -> int | None:
    """If text[i] starts a string/comment/heredoc, return the index after it."""
    c = text[i]
    if c == '"':
        j = i + 1
        depth = 0  # template interpolation depth
        while j < len(text):
            ch = text[j]
            if ch == "\\":
                j += 2
                continue
            if text.startswith("${", j) or text.startswith("%{", j):
                depth += 1
                j += 2
                continue
            if ch == "}" and depth:
                depth -= 1
            elif ch == '"' and not depth:
                return j + 1
            j += 1
        return len(text)
    if c == "#" or text.startswith("//", i):
        nl = text.find("\n", i)
        return len(text) if nl == -1 else nl  # newline itself is not consumed
    if text.startswith("/*", i):
        end = text.find("*/", i + 2)
        return len(text) if end == -1 else end + 2
    if text.startswith("<<", i):
        m = _HEREDOC.match(text, i)
        if m:
            marker = m.group(1)
            end = re.compile(rf"^[ \t]*{re.escape(marker)}[ \t]*$", re.M).search(text, m.end())
            return len(text) if end is None else end.end()
    return None


def match_close(text: str, i: int) -> int:
    """Index of the bracket closing the one at text[i]."""
    stack = [_OPEN[text[i]]]
    j = i + 1
    while j < len(text):
        skip = _skip_special(text, j)
        if skip is not None:
            j = skip
            continue
        ch = text[j]
        if ch in _OPEN:
            stack.append(_OPEN[ch])
        elif stack and ch == stack[-1]:
            stack.pop()
            if not stack:
                return j
        j += 1
    raise ValueError("unbalanced brackets")


def expression_end(text: str, i: int) -> int:
    """End index (exclusive, without trailing whitespace/comment) of the expression at i."""
    j = i
    last = i
    while j < len(text):
        skip = _skip_special(text, j)
        if skip is not None:
            if text[j] in "#/" and not text.startswith("/*", j):
                break  # trailing line comment ends the expression
            j = skip
            last = j
            continue
        ch = text[j]
        if ch == "\n":
            break
        if ch in _OPEN:
            j = match_close(text, j) + 1
            last = j
            continue
        if not ch.isspace():
            last = j + 1
        j += 1
    return last


@dataclass
class Block:
    start: int  # index of the opening "{"
    end: int  # index of the closing "}"


def find_resource_block(text: str, rtype: str, name: str) -> Block | None:
    pat = re.compile(
        rf'^[ \t]*resource[ \t]+"{re.escape(rtype)}"[ \t]+"{re.escape(name)}"[ \t]*\{{', re.M
    )
    m = pat.search(text)
    if not m:
        return None
    open_idx = m.end() - 1
    return Block(start=open_idx, end=match_close(text, open_idx))


@dataclass
class Attribute:
    name: str
    line_start: int
    value_start: int
    value_end: int
    indent: str


def top_level_attributes(text: str, block: Block) -> dict[str, Attribute]:
    attrs: dict[str, Attribute] = {}
    attr_re = re.compile(r"([ \t]*)([A-Za-z_][A-Za-z0-9_-]*)[ \t]*=(?!=)[ \t]*")
    j = block.start + 1
    at_line_start = True
    while j < block.end:
        if at_line_start:
            m = attr_re.match(text, j)
            if m:
                vstart = m.end()
                vend = expression_end(text, vstart)
                attrs.setdefault(m.group(2), Attribute(m.group(2), j, vstart, vend, m.group(1)))
                j = vend
                at_line_start = False
                continue
        skip = _skip_special(text, j)
        if skip is not None:
            j = skip
            at_line_start = False
            continue
        ch = text[j]
        if ch in _OPEN:
            j = match_close(text, j) + 1  # nested block: skip completely
            at_line_start = False
            continue
        at_line_start = ch == "\n"
        j += 1
    return attrs


_ALLOWED_WORDS = {"true", "false", "null"}


def is_literal(expr: str) -> bool:
    """True if expr contains no references, function calls or interpolation."""
    out = []
    j = 0
    while j < len(expr):
        if expr[j] == '"':
            end = _skip_special(expr, j)
            s = expr[j:end]
            if "${" in s.replace("$${", "") or "%{" in s.replace("%%{", ""):
                return False
            out.append('""')
            j = end
            continue
        if expr[j] == "#" or expr.startswith("//", j) or expr.startswith("/*", j):
            j = _skip_special(expr, j)
            continue
        if expr.startswith("<<", j):
            return False
        out.append(expr[j])
        j += 1
    stripped = "".join(out)
    for m in re.finditer(r"[A-Za-z_][A-Za-z0-9_.-]*", stripped):
        word = m.group(0)
        if word in _ALLOWED_WORDS:
            continue
        rest = stripped[m.end():].lstrip()
        if rest[:1] in ("=", ":") and not rest.startswith("=="):
            continue  # map key
        return False
    return True


def _string(value: str) -> str:
    s = json.dumps(value, ensure_ascii=False)
    return s.replace("${", "$${").replace("%{", "%%{")


def render(value, indent: str = "", step: str = "  ") -> str:
    """Render a JSON value as an HCL literal."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, list):
        return "[" + ", ".join(render(v, indent, step) for v in value) + "]"
    if isinstance(value, dict):
        if not value:
            return "{}"
        inner = indent + step
        width = max(len(_key(k)) for k in value)
        lines = [f"{inner}{_key(k).ljust(width)} = {render(v, inner, step)}" for k, v in value.items()]
        return "{\n" + "\n".join(lines) + "\n" + indent + "}"
    raise TypeError(f"cannot render {type(value).__name__}")


def _key(k: str) -> str:
    return k if _IDENT.match(k) else _string(k)


def is_simple_value(value) -> bool:
    """Scalars, lists of scalars and (nested) maps of scalars."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return True
    if isinstance(value, list):
        return all(v is None or isinstance(v, (bool, int, float, str)) for v in value)
    if isinstance(value, dict):
        return all(is_simple_value(v) and not isinstance(v, list) for v in value.values())
    return False


def replace_attribute(text: str, attr: Attribute, value) -> str:
    return text[: attr.value_start] + render(value, attr.indent) + text[attr.value_end:]
