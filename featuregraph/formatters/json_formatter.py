import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

# Single source of truth so index output is identical whether run as a script or installed
from featuregraph import __version__ as _VERSION


# @feature [JSON_FORMATT-01] Jsonformatter
class JSONFormatter:
    """Formats feature graph into a 2-Tier Hierarchical (Manifest + Categories) token-efficient index."""

    @staticmethod
    def _extract_category(feat_id: str, data: dict[str, Any]) -> str:
        """Derives a clean lowercase category slug from category field, ID prefix, or file path."""
        cat = data.get("category")
        if cat and cat != "General":
            slug = re.sub(r"[^a-zA-Z0-9_]", "_", cat.lower()).strip("_")
            if slug:
                return slug

        # Extract from prefix before '-' (e.g. AUTH-01 -> auth, ROUTE-LOGIN -> api_routes)
        if "-" in feat_id:
            prefix = re.sub(r"[^a-z0-9_]", "_", feat_id.split("-")[0].lower()).strip("_")
            if prefix == "route":
                # Check file location if available
                locs = data.get("locations", [])
                if locs:
                    f = locs[0].get("file", "")
                    parts = Path(f).parts
                    if len(parts) > 1:
                        return re.sub(r"[^a-zA-Z0-9_]", "_", parts[-2].lower()).strip("_")
                return "routes"
            return prefix or "general"

        return "general"

    @staticmethod
    def split_by_category(graph_dict: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Splits the full feature graph dictionary into domain categories."""
        categories: dict[str, dict[str, Any]] = {}
        for feat_id, data in graph_dict.items():
            cat = JSONFormatter._extract_category(feat_id, data)
            categories.setdefault(cat, {})[feat_id] = data
        return categories

    @staticmethod
    def format_manifest(graph_dict: dict[str, Any], meta: dict[str, Any] = None) -> str:
        """
        Generates the Tier-1 manifest: one line per feature, grouped by category.
        Size scales linearly with feature count (~0.5 kB per 10 features).
        """
        categories = JSONFormatter.split_by_category(graph_dict)
        manifest_data = {
            "_meta": {
                "generator": "featuregraph",
                "version": _VERSION,
                "total_features": len(graph_dict),
                **(meta or {}),
                "total_categories": len(categories),
                "instruction": "Read this manifest to find the category, then read only .featuregraph/categories/<category>.json for exact lines (#Lstart-Lend)."
            },
            "categories": {
                cat: {fid: fdata.get("name", fid) for fid, fdata in sorted(features.items())}
                for cat, features in sorted(categories.items())
            }
        }
        return json.dumps(manifest_data, indent=2)

    @staticmethod
    # @feature [JSON_FORMATT-02] Format
    def format(graph_dict: dict[str, Any], root_dir: Path, meta: dict[str, Any] = None) -> str:
        data = {
            "_meta": {
                "generator": "featuregraph",
                "version": _VERSION,
                "total_features": len(graph_dict),
                **(meta or {}),
                "instruction": "Inspect [locations] for exact #Lstart-Lend before reading source code. Check [depends_on] to preserve cross-cutting invariants."
            },
            "features": graph_dict
        }
        return json.dumps(data, indent=2)

    @staticmethod
    # @feature [JSON_FORMATT-03] Write to file
    def write_to_file(graph_dict: dict[str, Any], output_path: Path, root_dir: Path, meta: dict[str, Any] = None):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        content = JSONFormatter.format(graph_dict, root_dir, meta)
        output_path.write_text(content, encoding="utf-8")

    @staticmethod
    def write_unindexed(unindexed: list, fg_dir: Path):
        (fg_dir / "unindexed.json").write_text(json.dumps(sorted(unindexed), indent=2), encoding="utf-8")

    @staticmethod
    def _atomic_write(path: Path, content: str) -> None:
        """Write *content* to *path* via a sibling temp file + os.replace."""
        tmp_path = None
        try:
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
            tmp_path = Path(tmp)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
            os.chmod(tmp_path, 0o644)
            os.replace(tmp_path, path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    @staticmethod
    def _replace_categories(cat_dir: Path, categories: dict[str, dict[str, Any]]) -> None:
        """Build the category tree in a temp dir, then swap it in with os.replace."""
        cat_dir.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(dir=cat_dir.parent, prefix=f".{cat_dir.name}."))
        try:
            for cat_name, cat_features in categories.items():
                (staging / f"{cat_name}.json").write_text(
                    json.dumps(cat_features, indent=2), encoding="utf-8"
                )
            if cat_dir.exists():
                retired = cat_dir.parent / f".{cat_dir.name}.old.{os.getpid()}"
                if retired.exists():
                    shutil.rmtree(retired)
                os.replace(cat_dir, retired)
                try:
                    os.replace(staging, cat_dir)
                except BaseException:
                    os.replace(retired, cat_dir)
                    raise
                shutil.rmtree(retired)
            else:
                os.replace(staging, cat_dir)
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    @staticmethod
    def write_all(graph_dict: dict[str, Any], fg_dir: Path, root_dir: Path, meta: dict[str, Any] = None):
        """Writes manifest.json, unified index.json, and all category files atomically."""
        fg_dir.mkdir(parents=True, exist_ok=True)

        # 1. Tier-1 Manifest
        JSONFormatter._atomic_write(
            fg_dir / "manifest.json", JSONFormatter.format_manifest(graph_dict, meta)
        )

        # 2. Unified index.json
        JSONFormatter._atomic_write(
            fg_dir / "index.json", JSONFormatter.format(graph_dict, root_dir, meta)
        )

        # 3. Tier-2 Category Chunks (directory swapped as one unit)
        JSONFormatter._replace_categories(
            fg_dir / "categories", JSONFormatter.split_by_category(graph_dict)
        )
