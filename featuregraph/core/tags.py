"""Shared tag regexes used by all language parsers.

Keeping them in one place prevents drift between the Python, TypeScript/JS,
and generic parsers, all of which honour the same @feature / @depends syntax.
"""

from __future__ import annotations

import re

FEATURE_TAG_REGEX = re.compile(r"@feature\s+\[([A-Za-z0-9_\-]+)\](?:\s+(.*))?", re.IGNORECASE)
DEPENDS_TAG_REGEX = re.compile(r"@depends(?:_on)?\s+\[([A-Za-z0-9_\-,\s]+)\]", re.IGNORECASE)

# Contract/security tags. Only comment text is ever scanned for these, so a tag
# inside a string literal or template cannot declare a boundary or a test.
BOUNDARY_TAG_REGEX = re.compile(r"@boundary\s+\[([A-Za-z0-9_\-,\s]+)\]", re.IGNORECASE)
INVARIANT_TAG_REGEX = re.compile(r"@invariant\s+(.+)", re.IGNORECASE)
TEST_TAG_REGEX = re.compile(r"@test\s+(.+)", re.IGNORECASE)


def _split_values(raw: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,\s]+", raw) if part.strip()]


def extract_contract_tags(text: str) -> dict[str, list[str]]:
    """boundaries / invariants / tests from one comment-only window.

    Empty results are omitted so callers can splice the dict straight into the
    feature record and keep the JSON compact.
    """
    tags: dict[str, list[str]] = {}
    boundaries: list[str] = []
    for match in BOUNDARY_TAG_REGEX.findall(text):
        for name in _split_values(match):
            normalised = name.lower()
            if normalised not in boundaries:
                boundaries.append(normalised)
    if boundaries:
        tags["boundaries"] = boundaries
    invariants = [value.strip() for value in INVARIANT_TAG_REGEX.findall(text) if value.strip()]
    if invariants:
        tags["invariants"] = invariants
    tests: list[str] = []
    for match in TEST_TAG_REGEX.findall(text):
        for value in _split_values(match):
            if value not in tests:
                tests.append(value)
    if tests:
        tags["tests"] = tests
    return tags

