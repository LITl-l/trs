"""`@tag value` metadata inside Quint docstrings (ADR 0002)."""

import re

_TAG = re.compile(r"@(\w+)[ \t]*([^@\n]*)")


def parse_tags(doc: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for m in _TAG.finditer(doc):
        out.setdefault(m.group(1), []).append(m.group(2).strip())
    return out
