"""Minimal JSONC support: comments and trailing commas, nothing else.

The devcontainer CLI reads ``devcontainer.json`` with Microsoft's ``jsonc-parser``,
which accepts standard JSON plus ``//`` line comments, ``/* */`` block comments and
trailing commas. We accept exactly that superset (no JSON5 extras such as single
quotes or unquoted keys) so a file that loads here also loads in the reference CLI.
"""

import json
import re
from typing import Any

# Each pattern matches a whole string literal first, so comment markers and commas
# inside strings (e.g. "https://example.com") are kept as they are.
_STRING = r'"(?:\\.|[^"\\\n])*"'
_COMMENT_RE = re.compile(rf"({_STRING})|//[^\n]*|/\*.*?\*/", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(rf"({_STRING})|,(?=\s*[\]}}])")


def strip_jsonc(text: str) -> str:
    """Return ``text`` with comments and trailing commas removed."""
    text = _COMMENT_RE.sub(lambda m: m.group(1) or "", text)
    return _TRAILING_COMMA_RE.sub(lambda m: m.group(1) or "", text)


def loads_jsonc(text: str) -> Any:
    """Parse JSONC text into Python objects, like ``json.loads``."""
    return json.loads(strip_jsonc(text))
