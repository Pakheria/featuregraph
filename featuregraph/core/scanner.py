import ast
import fnmatch
import hashlib
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import lexmask
from .dependency_resolver import DependencyResolver, assign_symbol_ids
from .graph import FeatureGraph
from .parser_generic import GenericFeatureParser
from .parser_protocol import FeatureParser
from .parser_py import PythonFeatureParser
from .parser_ts import TypeScriptFeatureParser

DEFAULT_IGNORE = {
    "venv", "node_modules", "dist", "build",
    "__pycache__", "logs", "coverage"
}


_CATEGORY_SKIP = {
    "lib", "bin", "src", "app", "components", "pages", "views",
    "tests", "test", "featuregraph", "__pycache__",
}


def _id_slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").upper()


def _parse_file(path: Path) -> list[dict[str, Any]]:
    """Dispatch to the right parser for *path* (single chokepoint for parser selection)."""
    parser: FeatureParser | None = None
    if path.suffix == ".py":
        parser = PythonFeatureParser
    elif path.suffix in (".ts", ".tsx", ".js", ".jsx"):
        parser = TypeScriptFeatureParser
    elif GenericFeatureParser.is_supported(path):
        parser = GenericFeatureParser
    return parser.parse_file(path) if parser is not None else []


def _has_syntax_error(path: Path) -> bool:
    """True when *path* is unreadable, fails Python AST parsing, or has unbalanced JS/TS braces."""
    try:
        source = path.read_bytes()
    except OSError:
        return True
    if path.suffix == ".py":
        try:
            ast.parse(source, filename=str(path))
        except (SyntaxError, ValueError):
            return True
        return False
    if path.suffix in (".ts", ".tsx", ".js", ".jsx"):
        code = lexmask.code_only(source.decode("utf-8", errors="replace"), "js")
        return code.count("{") != code.count("}")
    return False


def _category_for(rel_path: Path) -> str:
    parts = list(rel_path.parts)
    dirs = [p for p in parts[:-1] if p.lower() not in _CATEGORY_SKIP]
    token = dirs[-1] if dirs else rel_path.stem
    return re.sub(r"[^a-z0-9_]", "_", token.lower()).strip("_") or "general"


def _auto_feature_id(rel_path: Path, item: dict) -> str:
    kind = item.get("type")
    if kind == "file":
        return f"FILE-{_id_slug(rel_path.as_posix())}"
    stem = rel_path.with_suffix("")
    if kind in ("model", "config") and stem.name in ("models", "settings") and len(stem.parts) > 1:
        stem = Path(*stem.parts[:-1])
    path = _id_slug(stem.as_posix())
    symbol = _id_slug(str(item.get("symbol") or rel_path.stem))
    prefix = item.get("prefix") or {"model": "MODEL", "config": "CONFIG"}.get(kind, "CJS")
    return f"{prefix}-{path}-{symbol}"


def _file_level_item(path: Path, rel_path: Path) -> dict:
    try:
        line_count = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError:
        line_count = 1
    return {
        "feature_id": _auto_feature_id(rel_path, {"type": "file", "symbol": path.stem}),
        "name": f"File {rel_path.as_posix()}",
        "symbol": path.name,
        "qualname": path.name,
        "type": "file",
        "start_line": 1,
        "end_line": max(line_count, 1),
        "depends_on": [],
        "category": "file_index",
        "auto": True,
        "file": str(path),
        "rel_path": rel_path.as_posix(),
    }

class _GitignoreMatcher:
    """Minimal .gitignore support for scans outside a git repository.

    Last matching pattern wins; supports negation, dir-only and anchored patterns.
    ponytail: root .gitignore only; ``*`` may cross ``/``; no ``**`` rules. Inside a
    repo git itself supplies the exact list, so this fallback stays deliberately small.
    """

    def __init__(self, root_dir: Path):
        self.rules: list[tuple] = []
        ignore_file = root_dir / ".gitignore"
        if not ignore_file.exists():
            return
        try:
            lines = ignore_file.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return
        for raw in lines:
            line = raw.rstrip()
            if not line or line.startswith("#"):
                continue
            negated = line.startswith("!")
            if negated:
                line = line[1:]
            if not line:
                continue
            dir_only = line.endswith("/")
            pattern = line.rstrip("/")
            anchored = pattern.startswith("/") or "/" in pattern
            self.rules.append((pattern.lstrip("/"), negated, dir_only, anchored))

    def ignores(self, rel_path: str, is_dir: bool = False) -> bool:
        ignored = False
        for pattern, negated, dir_only, anchored in self.rules:
            if dir_only and not is_dir:
                continue
            if anchored:
                matched = fnmatch.fnmatch(rel_path, pattern)
            else:
                matched = any(fnmatch.fnmatch(part, pattern) for part in rel_path.split("/"))
            if matched:
                ignored = not negated
        return ignored


# @feature [SCANNER-01] Workspace scanner
class WorkspaceScanner:
    """Recursively scans codebase directories and parses feature tags into a FeatureGraph."""

    def __init__(self, root_dir: Path):
        self.root_dir = root_dir
        self.ignore_patterns = set(DEFAULT_IGNORE)
        self._load_ignore_file()
        # Filled by scan(); scan_meta() reads them without rescanning.
        self.cycles: list[list[str]] = []
        self.duplicate_ids: list[dict[str, Any]] = []
        self.unresolved_depends: list[tuple[str, str]] = []

    # @feature [SCANNER-02] Detect subprojects
    def detect_subprojects(self) -> list[str]:
        """Detects if current root is a multi-project workspace containing multiple repositories."""
        subprojects = []
        try:
            for child in self.root_dir.iterdir():
                if child.is_dir() and not self._should_ignore_dir(child.name):
                    if (child / ".git").exists() or (child / "pyproject.toml").exists() or (child / "package.json").exists():
                        subprojects.append(child.name)
        except (PermissionError, OSError):
            pass
        return sorted(subprojects)

    def _load_ignore_file(self):
        ignore_file = self.root_dir / ".featureignore"
        if ignore_file.exists():
            for line in ignore_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    self.ignore_patterns.add(line.rstrip("/"))

    def _should_ignore_dir(self, dir_name: str) -> bool:
        if dir_name.startswith(".") and dir_name not in [".", ".."]:
            return True
        return dir_name in self.ignore_patterns

    def _git_file_list(self) -> list[str] | None:
        """Tracked + untracked-but-not-ignored files via git, or None when git is unavailable."""
        try:
            proc = subprocess.run(
                ["git", "-C", str(self.root_dir), "ls-files", "-z",
                 "--cached", "--others", "--exclude-standard"],
                capture_output=True, text=True, timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        return [p for p in proc.stdout.split("\0") if p]

    def iter_files(self) -> Iterator[Path]:
        """
        Yields candidate source files. Inside a git repo uses git's file list so
        .gitignore'd trees (vendor, target, .next, …) are never scanned; elsewhere the
        walk is filtered by a minimal root-.gitignore matcher. Always honours
        .featureignore and hidden dirs.
        """
        git_files = self._git_file_list()
        if git_files is not None:
            for rel in sorted(git_files):
                parts = Path(rel).parts
                if any(p.startswith(".") or p in self.ignore_patterns for p in parts[:-1]):
                    continue
                if parts[-1].startswith("."):
                    continue
                path = self.root_dir / rel
                if path.is_file():
                    yield path
            return

        matcher = _GitignoreMatcher(self.root_dir)
        for root, dirs, files in os.walk(self.root_dir, topdown=True):
            dirs[:] = sorted(
                d for d in dirs
                if not self._should_ignore_dir(d)
                and not matcher.ignores(
                    (Path(root) / d).relative_to(self.root_dir).as_posix(), is_dir=True
                )
            )
            for file in sorted(files):
                if file.startswith("."):
                    continue
                rel = (Path(root) / file).relative_to(self.root_dir).as_posix()
                if not matcher.ignores(rel):
                    yield Path(root) / file

    def _source_files(self) -> Iterator[tuple[Path, Path, os.stat_result]]:
        """Exact file set scan parses: supported, non-empty, selected by iter_files."""
        for path in self.iter_files():
            try:
                st = path.stat()
            except OSError:
                continue
            if st.st_size == 0:
                continue  # empty files (e.g. __init__.py) are not "unparsed"
            if not (
                path.suffix == ".py"
                or path.suffix in (".ts", ".tsx", ".js", ".jsx")
                or GenericFeatureParser.is_supported(path)
            ):
                continue
            yield path, path.relative_to(self.root_dir), st

    def tree_hash(self) -> str:
        """sha256 over sorted (relpath, bytes) plus .featureignore content.

        Content hashing makes touch/checkout a no-op and catches same-size edits;
        .featuregraph is hidden, so iter_files skips it.
        """
        h = hashlib.sha256()
        ignore_file = self.root_dir / ".featureignore"
        if ignore_file.is_file():
            try:
                h.update(b".featureignore\0" + ignore_file.read_bytes() + b"\n")
            except OSError:
                pass
        for path, rel_path, _st in sorted(self._source_files(), key=lambda f: f[1].as_posix()):
            try:
                payload = path.read_bytes()
            except OSError:
                continue
            h.update(rel_path.as_posix().encode())
            h.update(b"\0")
            h.update(payload)
            h.update(b"\n")
        return h.hexdigest()

    @staticmethod
    def _disambiguate_auto_ids(items: list[dict[str, Any]]) -> None:
        """Suffix auto IDs whose slug collides across files (a/b.py vs a_b.py)."""
        owners: dict[str, set[str]] = {}
        for item in items:
            if item.get("auto"):
                owners.setdefault(item["feature_id"], set()).add(item["rel_path"])
        for item in items:
            if not item.get("auto"):
                continue
            feature_id = item["feature_id"]
            if len(owners.get(feature_id, ())) > 1:
                digest = hashlib.sha1(item["rel_path"].encode()).hexdigest()[:6].upper()
                item["feature_id"] = f"{feature_id}-{digest}"

    # @feature [SCANNER-03] Scan
    def scan(self, quiet: bool = False) -> FeatureGraph:
        graph = FeatureGraph()
        resolver = DependencyResolver()

        # Pass 1: Parse all files & index defined symbols
        scanned_files = []
        unparsed: list[str] = []
        syntax_errors: list[str] = []
        total_files = 0

        for path, rel_path, _st in sorted(self._source_files(), key=lambda f: f[1].as_posix()):
            total_files += 1

            parsed = _parse_file(path)

            if parsed:
                for item in parsed:
                    item["rel_path"] = rel_path.as_posix()
                    if not item.get("feature_id"):
                        item["feature_id"] = _auto_feature_id(rel_path, item)
                        item["category"] = item.get("category") or _category_for(rel_path)
                scanned_files.append((path, rel_path, parsed))
            else:
                unparsed.append(str(rel_path))
                if _has_syntax_error(path):
                    syntax_errors.append(str(rel_path))
                scanned_files.append((path, rel_path, [_file_level_item(path, rel_path)]))

        all_features = [item for _, _, parsed in scanned_files for item in parsed]
        self._disambiguate_auto_ids(all_features)

        if unparsed and not quiet:
            sample = ", ".join(unparsed[:3])
            suffix = f" (+{len(unparsed) - 3} more)" if len(unparsed) > 3 else ""
            print(
                f"⚠ {len(unparsed)} file(s) with no parseable features (untagged, unreadable, or syntax error): {sample}{suffix}",
                file=sys.stderr,
            )

        # Pass 2: Infer cross-feature dependencies & populate graph
        assign_symbol_ids(all_features)
        # Auto-indexed models/functions still own their symbols, so real callers wire
        # edges; FILE-* items are whole-file coverage, not call-graph nodes.
        resolver.register_feature_symbols(
            [item for item in all_features if item.get("type") != "file"], assign=False
        )

        for path, rel_path, parsed in scanned_files:
            real_items = [item for item in parsed if not item.get("auto")]
            inferred_deps = (
                resolver.resolve_file_dependencies(path, real_items) if real_items else {}
            )

            for item in parsed:
                feat_id = item["feature_id"]
                auto_deps = inferred_deps.get(feat_id, set())
                manual_deps = set(item.get("depends_on", []))
                all_deps = sorted(list(manual_deps | auto_deps))

                item_loc = [{
                    "file": str(rel_path),
                    "lines": [item["start_line"], item["end_line"]],
                    "symbol": item["symbol"],
                    "symbol_id": item.get("symbol_id", item["symbol"]),
                    "type": item["type"],
                }]
                data = {
                    "name": item["name"],
                    "depends_on": all_deps,
                    "locations": item_loc,
                }
                if item.get("category"):
                    data["category"] = item["category"]
                for tag_key in ("boundaries", "invariants", "tests"):
                    if item.get(tag_key):
                        data[tag_key] = item[tag_key]
                graph.add_feature(feat_id, data)

        # Explicit @depends tags may point at features that do not exist (typo, rename, deletion).
        # Inferred deps can't dangle — the resolver only knows registered feature IDs.
        unresolved = sorted({
            (feat_id, dep)
            for feat_id, deps in graph.edges.items()
            for dep in deps
            if dep not in graph.nodes
        })
        if unresolved and not quiet:
            sample = ", ".join(f"{feat} → {dep}" for feat, dep in unresolved[:3])
            suffix = "…" if len(unresolved) > 3 else ""
            print(
                f"⚠ {len(unresolved)} unresolved @depends reference(s) — no such feature: {sample}{suffix}",
                file=sys.stderr,
            )

        # Diagnostics survive the scan so scan_meta() can report them.
        self.cycles = graph.find_cycles()
        self.duplicate_ids = list(graph.duplicate_ids)
        self.unresolved_depends = unresolved

        # B4: truthful manifest fields; empty wins regardless of file counts.
        self.tree_hash_value = self.tree_hash()
        self.total_files = total_files
        self.indexed_files = len(scanned_files)
        self.unindexed = sorted(syntax_errors)
        self.unparsed_syntax_errors = sorted(syntax_errors)
        self.file_level = sorted(unparsed)
        self.status = (
            "empty" if not graph.nodes else "ok" if not unparsed else "partial"
        )

        return graph

    def scan_meta(self) -> dict:
        meta = {
            "tree_hash": self.tree_hash_value,
            "status": self.status,
            "total_files": self.total_files,
            "indexed_files": self.indexed_files,
            "unindexed_files": len(self.unindexed),
            "unparsed_syntax_errors": len(self.unparsed_syntax_errors),
            "file_level_files": len(self.file_level),
            "cycles": len(self.cycles),
            "duplicate_ids": len(self.duplicate_ids),
            "unresolved_depends": len(self.unresolved_depends),
        }
        if self.cycles or self.duplicate_ids or self.unresolved_depends:
            meta["diagnostics"] = {
                "cycles": self.cycles,
                "duplicate_ids": self.duplicate_ids,
                "unresolved_depends": [list(pair) for pair in self.unresolved_depends],
            }
        return meta

