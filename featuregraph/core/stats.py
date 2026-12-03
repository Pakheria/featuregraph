from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from featuregraph.formatters.json_formatter import JSONFormatter

# Boundaries that count as an explicit access guard for an endpoint.
GUARD_BOUNDARIES = frozenset({"auth", "admin", "tenant", "internal"})


class StatsError(Exception):
    """Raised when the existing index cannot be loaded or has an invalid shape."""


def _validated_features(index: dict[str, Any], label: str) -> dict[str, Any]:
    features = index.get("features", {})
    if not isinstance(features, dict):
        raise StatsError(
            f"{label}: 'features' must be an object. Run 'featuregraph scan'."
        )
    for feature_id, feature in features.items():
        if not isinstance(feature, dict):
            raise StatsError(
                f"{label}: feature '{feature_id}' must be an object. "
                "Run 'featuregraph scan'."
            )
    return features


# @feature [STATS-01] Load index
def load_index(root: Path) -> dict[str, Any]:
    """Load the existing unified index without scanning source files."""
    index_file = root / ".featuregraph" / "index.json"
    if not index_file.is_file():
        raise StatsError(
            f"Feature index not found at {index_file}. Run 'featuregraph scan' first."
        )
    try:
        data = json.loads(index_file.read_text(encoding="utf-8"))
    except OSError as exc:
        raise StatsError(f"cannot read index {index_file}: {exc}") from exc
    except ValueError as exc:
        raise StatsError(
            f"corrupt index {index_file}: {exc}. Run 'featuregraph scan'."
        ) from exc
    if not isinstance(data, dict):
        raise StatsError(
            f"invalid index {index_file}: expected a JSON object. Run 'featuregraph scan'."
        )
    _validated_features(data, f"invalid index {index_file}")
    return data


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _locations(feature: dict[str, Any]) -> list[dict[str, Any]]:
    value = feature.get("locations")
    if not isinstance(value, list):
        return []
    return [loc for loc in value if isinstance(loc, dict)]


# @feature [STATS-02] Endpoint helpers
def is_endpoint(feature_id: str, feature: dict[str, Any]) -> bool:
    """Match the existing ROUTE-*/type:endpoint definition used by `check`."""
    return (
        feature_id.startswith("ROUTE-")
        or feature.get("type") == "endpoint"
        or any(loc.get("type") == "endpoint" for loc in _locations(feature))
    )


def is_guarded_endpoint(feature: dict[str, Any], features: dict[str, Any]) -> bool:
    """An endpoint is guarded by its own boundaries or a guarded dependency."""
    if feature.get("boundaries"):
        return True
    for dep in _string_list(feature.get("depends_on")):
        dependency = features.get(dep)
        if not isinstance(dependency, dict):
            continue
        names = {
            str(name).lower() for name in _string_list(dependency.get("boundaries"))
        }
        if names & GUARD_BOUNDARIES:
            return True
    return False


def _feature_type(feature: dict[str, Any]) -> str:
    for loc in _locations(feature):
        value = loc.get("type")
        if isinstance(value, str) and value:
            return value
    value = feature.get("type")
    if isinstance(value, str) and value:
        return value
    return "unknown"


def _dependency_edges(features: dict[str, Any]) -> set[tuple[str, str]]:
    """Directed edges from both forward (`depends_on`) and reverse (`called_by`) data."""
    edges: set[tuple[str, str]] = set()
    for feature_id, feature in features.items():
        if not isinstance(feature_id, str) or not isinstance(feature, dict):
            continue
        for dep in _string_list(feature.get("depends_on")):
            edges.add((feature_id, dep))
        for caller in _string_list(feature.get("called_by")):
            edges.add((caller, feature_id))
    return edges


def _file_level_fallbacks(features: dict[str, Any], meta: dict[str, Any]) -> int:
    recorded = meta.get("file_level_files")
    if isinstance(recorded, int) and not isinstance(recorded, bool) and recorded >= 0:
        return recorded
    return sum(
        1
        for feature_id, feature in features.items()
        if isinstance(feature_id, str)
        and isinstance(feature, dict)
        and (feature_id.startswith("FILE-") or _feature_type(feature) == "file")
    )


# @feature [STATS-03] Compute statistics
def compute_stats(index: dict[str, Any]) -> dict[str, Any]:
    """Calculate deterministic graph health statistics from an already-loaded index."""
    features = _validated_features(index, "invalid index")
    raw_meta = index.get("_meta", {})
    meta = raw_meta if isinstance(raw_meta, dict) else {}

    category_groups = JSONFormatter.split_by_category(features)
    categories = {
        category: len(category_features)
        for category, category_features in sorted(category_groups.items())
    }

    type_counts: dict[str, int] = {}
    endpoints: list[str] = []
    unguarded: list[str] = []
    for feature_id, feature in features.items():
        feature_type = _feature_type(feature)
        type_counts[feature_type] = type_counts.get(feature_type, 0) + 1
        if is_endpoint(feature_id, feature):
            endpoints.append(feature_id)
            if not is_guarded_endpoint(feature, features):
                unguarded.append(feature_id)

    edges = _dependency_edges(features)
    fan_in = {feature_id: 0 for feature_id in features}
    for _source, target in edges:
        if target in fan_in:
            fan_in[target] += 1

    ranked = sorted(fan_in.items(), key=lambda item: (-item[1], item[0]))
    top_fan_in = [
        {"id": feature_id, "fan_in": count}
        for feature_id, count in ranked[:5]
        if count > 0
    ]

    return {
        "total_features": len(features),
        "total_edges": len(edges),
        "total_categories": len(categories),
        "categories": categories,
        "node_types": dict(sorted(type_counts.items())),
        "total_endpoints": len(endpoints),
        "guarded_endpoints": len(endpoints) - len(unguarded),
        "unguarded_endpoints": len(unguarded),
        "file_level_fallbacks": _file_level_fallbacks(features, meta),
        "top_fan_in": top_fan_in,
    }


# @feature [STATS-04] Render statistics
def render_text(stats: dict[str, Any]) -> str:
    """Render statistics as a readable terminal summary."""
    lines = [
        "=======================================================",
        "  FEATUREGRAPH STATS — graph health summary",
        "=======================================================",
        f"Features    : {stats['total_features']}",
        f"Edges       : {stats['total_edges']}",
        f"Categories  : {stats['total_categories']}",
    ]
    for category, count in stats["categories"].items():
        lines.append(f"  • {category}: {count}")

    lines.append("Node types  :")
    for feature_type, count in stats["node_types"].items():
        lines.append(f"  • {feature_type}: {count}")

    lines.extend(
        [
            f"Endpoints   : {stats['total_endpoints']} "
            f"({stats['guarded_endpoints']} guarded, {stats['unguarded_endpoints']} unguarded)",
            f"File-level fallbacks : {stats['file_level_fallbacks']}",
            "Top fan-in  :",
        ]
    )
    if stats["top_fan_in"]:
        for entry in stats["top_fan_in"]:
            lines.append(f"  • {entry['id']}: {entry['fan_in']}")
    else:
        lines.append("  None")
    lines.append("=======================================================")
    return "\n".join(lines)
