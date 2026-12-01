from __future__ import annotations

import sys
from typing import Any


def _loc_key(loc: dict):
    return (loc.get("file"), tuple(loc.get("lines") or [loc.get("start_line", 1), loc.get("end_line", 1)]), loc.get("symbol"))

# @feature [GRAPH-01] Feature graph
class FeatureGraph:
    """Manages the feature dependency graph, reverse edges, and orphan detection."""

    def __init__(self):
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: dict[str, set[str]] = {} # node -> set(dependencies)
        self.reverse_edges: dict[str, set[str]] = {} # node -> set(dependents)
        # Reused IDs merged across locations: the warning is not lost after printing.
        self.duplicate_ids: list[dict[str, Any]] = []

    # @feature [GRAPH-02] Add feature
    def add_feature(self, feature_id: str, data: dict[str, Any]):
        feat_id = feature_id.upper()
        if feat_id not in self.nodes:
            self.nodes[feat_id] = data
            if feat_id not in self.edges:
                self.edges[feat_id] = set()
            if feat_id not in self.reverse_edges:
                self.reverse_edges[feat_id] = set()
        else:
            # Merge locations, but never silently: a reused ID across files is almost always a mistake
            existing_locs = self.nodes[feat_id].get("locations", [])
            new_locs = data.get("locations", [])
            existing_keys = {_loc_key(loc) for loc in existing_locs}
            added = [loc for loc in new_locs if _loc_key(loc) not in existing_keys]
            for loc in added:
                print(
                    f"⚠ Feature ID [{feat_id}] defined in multiple locations — merging: "
                    f"{loc.get('file')} (symbol: {loc.get('symbol')})",
                    file=sys.stderr,
                )
            if added:
                files = sorted({
                    str(loc.get("file"))
                    for loc in existing_locs + added
                    if loc.get("file")
                })
                self.duplicate_ids.append({"feature_id": feat_id, "files": files})
            self.nodes[feat_id]["locations"] = existing_locs + new_locs
            if not self.nodes[feat_id].get("name") and data.get("name"):
                self.nodes[feat_id]["name"] = data.get("name")

        for dep in data.get("depends_on", []):
            dep_clean = dep.strip().upper()
            if dep_clean:
                self.edges[feat_id].add(dep_clean)
                if dep_clean not in self.reverse_edges:
                    self.reverse_edges[dep_clean] = set()
                self.reverse_edges[dep_clean].add(feat_id)

        # Contract/security metadata: merged across duplicate locations, dropped when empty.
        for tag_key in ("boundaries", "invariants", "tests"):
            values = [value for value in (data.get(tag_key) or []) if value]
            if not values:
                continue
            bucket = self.nodes[feat_id].setdefault(tag_key, [])
            bucket.extend(value for value in values if value not in bucket)

    # @feature [GRAPH-05] Find dependency cycles
    def find_cycles(self) -> list[list[str]]:
        """Deterministic simple cycles as closed chains, e.g. ["A", "B", "A"]."""
        nodes = sorted(self.nodes)
        rank = {node: i for i, node in enumerate(nodes)}
        cycles: set[tuple[str, ...]] = set()
        for start in nodes:
            stack: list[tuple[str, list[str]]] = [(start, [start])]
            while stack:
                node, path = stack.pop()
                for dep in sorted(self.edges.get(node, ())):
                    if dep not in rank or rank[dep] < rank[start]:
                        continue
                    if dep == start:
                        cycles.add(tuple(path + [start]))
                    elif dep not in path:
                        stack.append((dep, path + [dep]))
        return [list(cycle) for cycle in sorted(cycles)]

    # @feature [GRAPH-03] Get orphans
    def get_orphans(self) -> list[str]:
        """Returns features that have no callers/dependents and are not root features."""
        orphans = []
        for feat_id in self.nodes:
            if not self.edges.get(feat_id) and not self.reverse_edges.get(feat_id):
                orphans.append(feat_id)
        return orphans

    # @feature [GRAPH-04] To dict
    def to_dict(self) -> dict[str, Any]:
        output = {}
        for feat_id, data in self.nodes.items():
            entry: dict[str, Any] = {
                "name": data.get("name", feat_id),
            }
            if data.get("category") and data.get("category") != "General":
                entry["category"] = data.get("category")
            if data.get("description"):
                entry["description"] = data.get("description")

            deps = sorted(list(self.edges.get(feat_id, set())))
            if deps:
                entry["depends_on"] = deps

            callers = sorted(list(self.reverse_edges.get(feat_id, set())))
            if callers:
                entry["called_by"] = callers

            for tag_key in ("boundaries", "invariants", "tests"):
                if data.get(tag_key):
                    entry[tag_key] = data[tag_key]

            entry["locations"] = data.get("locations", [])
            output[feat_id] = entry
        return output
