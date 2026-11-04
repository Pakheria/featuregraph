"""Structural contract shared by every language parser.

A parser is anything with a ``parse_file`` callable taking a ``Path`` and
returning a list of feature dicts. Keeping this as a Protocol (rather than a
base class) avoids forcing inheritance on parsers that are currently static
method collections.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Protocol, runtime_checkable


@runtime_checkable
class FeatureParser(Protocol):
    def parse_file(self, file_path: Path) -> List[Dict[str, Any]]:  # pragma: no cover - protocol
        ...
