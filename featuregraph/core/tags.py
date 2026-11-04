"""Shared tag regexes used by all language parsers.

Keeping them in one place prevents drift between the Python, TypeScript/JS,
and generic parsers, all of which honour the same @feature / @depends syntax.
"""

from __future__ import annotations

import re

FEATURE_TAG_REGEX = re.compile(r"@feature\s+\[([A-Za-z0-9_\-]+)\](?:\s+(.*))?", re.IGNORECASE)
DEPENDS_TAG_REGEX = re.compile(r"@depends(?:_on)?\s+\[([A-Za-z0-9_\-,\s]+)\]", re.IGNORECASE)
