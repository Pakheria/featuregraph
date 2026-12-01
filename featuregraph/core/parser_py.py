import ast
import re
from pathlib import Path
from typing import Any

from . import lexmask
from .tags import (
    DEPENDS_TAG_REGEX,
    FEATURE_TAG_REGEX,
    extract_contract_tags,
)

# Django model bases. Used only for untagged files: a class outside models.py
# still becomes a MODEL feature when its base names a Django model/mixin.
MODEL_BASE_REGEX = re.compile(
    r"\b(?:models\.)?(?:Model|AbstractUser|AbstractBaseUser|TenantMixin|DomainMixin|PermissionsMixin)\b"
)
SETTING_NAME_REGEX = re.compile(r"^[A-Z][A-Z0-9_]*$")
SENSITIVE_SETTING_REGEX = re.compile(
    r"(SECRET|PASSWORD|TOKEN|API_KEY|PRIVATE_KEY|DATABASE_URL|CREDENTIAL)"
)

# Route decorator detection: only framework receivers, never generic calls like @cache.get().
_ROUTE_RECEIVERS = {"app", "router", "bp", "blueprint", "api", "routes"}
_ROUTE_METHODS = {
    "get", "post", "put", "delete", "patch", "head", "options",
    "route", "api_route", "websocket",
}
_ROUTE_BARE_NAMES = {"route", "api_route"}


def _is_route_decorator(dec: ast.expr) -> bool:
    """True only for framework route decorators (app/router/bp/api), never generic calls."""
    if not isinstance(dec, ast.Call):
        return False
    func = dec.func
    if isinstance(func, ast.Name):
        return func.id.lower() in _ROUTE_BARE_NAMES
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        receiver = func.value.id.lower()
        if receiver in _ROUTE_RECEIVERS or receiver.endswith(("_router", "_app", "_bp")):
            return func.attr.lower() in _ROUTE_METHODS
    return False


def _model_bases(node: ast.ClassDef) -> str:
    try:
        return " ".join(ast.unparse(base) for base in node.bases)
    except Exception:
        return ""


def _auto_model_items(file_path: Path, tree: ast.Module) -> list[dict[str, Any]]:
    """Top-level model classes in an untagged models module (or with a Django base)."""
    items: list[dict[str, Any]] = []
    models_module = file_path.name == "models.py" or "models" in file_path.parts[:-1]
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        if not models_module and not MODEL_BASE_REGEX.search(_model_bases(node)):
            continue
        docstring = ast.get_docstring(node) or ""
        items.append({
            "feature_id": "",
            "name": docstring.split("\n")[0] if docstring else f"{node.name} model",
            "symbol": node.name,
            "qualname": node.name,
            "type": "model",
            "start_line": node.lineno,
            "end_line": node.end_lineno,
            "depends_on": [],
            "file": str(file_path),
            "auto": True,
        })
    return items


def _auto_config_items(file_path: Path, tree: ast.Module) -> list[dict[str, Any]]:
    """Top-level UPPER_CASE assignments in an untagged Django settings module."""
    items: list[dict[str, Any]] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
        else:
            continue
        for name in targets:
            if not SETTING_NAME_REGEX.match(name):
                continue
            item = {
                "feature_id": "",
                "name": f"Setting {name}",
                "symbol": name,
                "qualname": name,
                "type": "config",
                "start_line": node.lineno,
                "end_line": node.end_lineno,
                "depends_on": [],
                "file": str(file_path),
                "auto": True,
            }
            if SENSITIVE_SETTING_REGEX.search(name):
                # Keep the key as the symbol (needed for a stable ID) but never emit values.
                item["sensitive"] = True
                item["name"] = "Setting (redacted)"
                item["category"] = "sensitive"
            items.append(item)
    return items


def _auto_python_items(file_path: Path, tree: ast.Module) -> list[dict[str, Any]]:
    if file_path.name == "models.py" or "models" in file_path.parts[:-1]:
        return _auto_model_items(file_path, tree)
    if file_path.name == "settings.py":
        return _auto_config_items(file_path, tree)
    return _auto_model_items(file_path, tree)


# @feature [PARSER_PY-01] Python feature parser
class PythonFeatureParser:
    """Parses Python source code with AST to extract feature tags, routes, classes, and exact line spans."""

    @staticmethod
    # @feature [PARSER_PY-02] Parse file
    def parse_file(file_path: Path) -> list[dict[str, Any]]:
        if not file_path.exists() or not file_path.is_file():
            return []

        results = []
        try:
            source = file_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(file_path))
            lines = source.splitlines()
            comment_lines = lexmask.comment_only(source, "python").splitlines()

            # Map method nodes to their enclosing class path (for qualified symbol resolution)
            parent_class: dict[int, str] = {}

            def visit(node, prefix: str):
                for child in ast.iter_child_nodes(node):
                    if isinstance(child, ast.ClassDef):
                        visit(child, f"{prefix}{child.name}.")
                    elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if prefix:
                            parent_class[id(child)] = prefix.rstrip(".")
                        visit(child, "")  # nested defs inside methods are not methods
                    else:
                        visit(child, prefix)

            visit(tree, "")

            # 1. AST Node Traversal
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue

                docstring = ast.get_docstring(node) or ""

                # Check for explicit feature comments above node
                start_line = node.lineno
                end_line = node.end_lineno

                # Look upwards in preceding lines for comment tags (closest first)
                feat_match = None
                dep_match = None
                comment_window: list[str] = []

                for i in range(start_line - 2, max(-1, start_line - 8), -1):
                    if i < len(lines):
                        line_str = lines[i].strip()
                        comment_line = comment_lines[i].strip()
                        # Only real comment lines count — string literals must not create features
                        if comment_line.startswith("#") and line_str.startswith("#"):
                            comment_window.append(comment_line)
                            if not feat_match:
                                feat_match = FEATURE_TAG_REGEX.search(comment_line)
                            if not dep_match:
                                dep_match = DEPENDS_TAG_REGEX.search(comment_line)
                        if line_str and not line_str.startswith("#") and not line_str.startswith("@"):
                            break

                node_name = getattr(node, "name", "")
                node_qual = f"{parent_class[id(node)]}.{node_name}" if id(node) in parent_class else node_name
                deps = []
                if dep_match:
                    raw_deps = dep_match.group(1).split(",")
                    deps = [d.strip().strip("[]") for d in raw_deps if d.strip()]
                contract = extract_contract_tags("\n".join(reversed(comment_window)))

                # If tagged explicitly
                if feat_match:
                    feat_id = feat_match.group(1).upper()
                    desc = feat_match.group(2) or (docstring.split("\n")[0] if docstring else node_name)
                    is_endpoint = any(
                        _is_route_decorator(d)
                        for d in getattr(node, "decorator_list", ())
                    )
                    if isinstance(node, ast.ClassDef):
                        node_type = "class"
                    elif is_endpoint:
                        node_type = "endpoint"
                    else:
                        node_type = "function"
                    results.append({
                        "feature_id": feat_id,
                        "name": desc,
                        "symbol": node_name,
                        "qualname": node_qual,
                        "type": node_type,
                        "start_line": start_line,
                        "end_line": end_line,
                        "depends_on": deps,
                        "file": str(file_path),
                        **contract,
                    })
                # Also discover FastAPI / Flask route handlers automatically
                elif getattr(node, "decorator_list", None):
                    for dec in node.decorator_list:
                        if not _is_route_decorator(dec):
                            continue
                        dec_src = ast.unparse(dec)
                        results.append({
                            "feature_id": f"ROUTE-{node_name.upper()}",
                            "name": f"API Endpoint `{node_name}` ({dec_src})",
                            "symbol": node_name,
                            "qualname": node_qual,
                            "type": "endpoint",
                            "start_line": start_line,
                            "end_line": end_line,
                            "depends_on": [],
                            "file": str(file_path),
                            **contract,
                        })
                        break

            if not results:
                results.extend(_auto_python_items(file_path, tree))

        except (SyntaxError, UnicodeDecodeError, ValueError, OSError):
            pass

        return results
