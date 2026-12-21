import json
from typing import Any


def _quote(value: str) -> str:
    # Quote every ID, including DOT keywords. Double backslashes also keep
    # Graphviz from expanding label substitutions such as \N (node name).
    return json.dumps(value, ensure_ascii=False)


# @feature [DOT-01] Graphviz DOT export
def format_dot(graph: dict[str, Any]) -> str:
    """Render a directed edge from each feature to each dependency."""
    lines = ["digraph features {"]
    for feature_id, feature in sorted(graph.items()):
        name = feature.get("name")
        label = f"{feature_id}: {name}" if name else feature_id
        lines.append(f"  {_quote(feature_id)} [label={_quote(label)}];")
    for feature_id, feature in sorted(graph.items()):
        for dependency in sorted(set(feature.get("depends_on", []))):
            lines.append(f"  {_quote(feature_id)} -> {_quote(dependency)};")
    lines.append("}")
    return "\n".join(lines) + "\n"
