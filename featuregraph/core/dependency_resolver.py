from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from . import lexmask

# Common keywords/builtins to ignore during dependency resolution
IGNORED_SYMBOLS = {
    # Python builtins & common keywords
    "str", "int", "float", "bool", "list", "dict", "set", "tuple", "len",
    "print", "range", "enumerate", "isinstance", "issubclass", "getattr",
    "setattr", "hasattr", "open", "super", "min", "max", "sum", "any", "all",
    "filter", "map", "sorted", "reversed", "zip", "type", "id", "self", "cls",
    "None", "True", "False", "Exception", "ValueError", "TypeError", "KeyError",
    "router", "app", "get", "post", "put", "delete", "patch", "response", "request",
    # JS/TS builtins
    "console", "log", "error", "warn", "info", "window", "document", "React",
    "useState", "useEffect", "useCallback", "useMemo", "useRef", "useContext",
    # Go / Rust / Java / C#
    "fmt", "println", "printf", "err", "ctx", "nil", "ok", "Vec", "String",
    "Option", "Result", "System", "out", "Console", "WriteLine", "Task",
}

# Dependency-injection wrappers: their arguments name the real dependency.
DI_WRAPPERS = {
    "Depends", "Security", "Body", "Header", "Cookie",
    "fastapi.Depends", "fastapi.Security",
}

# Non-Python extraction: only real references, never bare identifier tokens.
CALL_SITE_REGEX = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")
JSX_TAG_REGEX = re.compile(r"<([A-Z][A-Za-z0-9_]*)\b")
INHERIT_REGEX = re.compile(r"\b(?:extends|implements)\s+([A-Za-z_][A-Za-z0-9_]*)")
IMPORT_FROM_REGEX = re.compile(r"\bimport\s+(?:type\s+)?([^;'\"]+?)\s+from\s+['\"]")
REQUIRE_REGEX = re.compile(
    r"\b(?:const|let|var)\s+(\{[^}]*\}|[A-Za-z_$][\w$]*)\s*=\s*require\s*\("
)
NAMED_IMPORT_REGEX = re.compile(r"\{([^}]*)\}")


def _clean(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", part)


def _scope(feat: dict[str, Any], include_filename: bool = False) -> str:
    raw = str(feat.get("rel_path") or feat.get("file") or "")
    if not raw:
        return ""
    path = Path(raw)
    path = path.with_suffix("") if include_filename else path.parent
    parts = [p for p in path.as_posix().split("/") if p not in ("", ".")]
    return ".".join(_clean(p) for p in parts)


def _module_aliases(tree: ast.Module) -> dict[str, str]:
    """Local name -> imported name for `import X as Y` and `from M import A as B`."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                if local != alias.name:
                    aliases[local] = alias.name
    return aliases


def _canonical_name(name: str, aliases: dict[str, str]) -> str:
    seen: set[str] = set()
    while name in aliases and name not in seen:
        seen.add(name)
        name = aliases[name]
    return name


def _canonical_dotted(dotted: str, aliases: dict[str, str]) -> str:
    head, sep, tail = dotted.partition(".")
    return f"{_canonical_name(head, aliases)}{sep}{tail}" if sep else _canonical_name(dotted, aliases)


def assign_symbol_ids(features_data: list[dict[str, Any]]):
    """Bare symbol when unique; deterministic path qualification on collision."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for feat in features_data:
        symbol = str(feat.get("symbol", "")).strip()
        if symbol:
            groups[symbol.casefold()].append(feat)

    for group in groups.values():
        symbol = min(_clean(str(feat.get("symbol", ""))) for feat in group)
        if len(group) == 1:
            group[0]["symbol_id"] = symbol
            continue

        for feat in group:
            scope = _scope(feat)
            feat["_symbol_id"] = f"{scope}.{symbol}" if scope else symbol

        counts = Counter(f["_symbol_id"] for f in group)
        for feat in group:
            if counts[feat["_symbol_id"]] > 1:
                scope = _scope(feat, include_filename=True)
                feat["_symbol_id"] = f"{scope}.{symbol}" if scope else symbol

        counts = Counter(f["_symbol_id"] for f in group)
        for feat in group:
            if counts[feat["_symbol_id"]] > 1:
                fid = _clean(str(feat.get("feature_id", ""))).lower() or "feature"
                feat["_symbol_id"] = f"{feat['_symbol_id']}.{fid}"

        counts = Counter(f["_symbol_id"] for f in group)
        for feat in group:
            if counts[feat["_symbol_id"]] > 1:
                start = feat.get("start_line") or (feat.get("lines") or [0])[0]
                feat["_symbol_id"] = f"{feat['_symbol_id']}.{start}"

        for feat in group:
            feat["symbol_id"] = feat.pop("_symbol_id")

    used: set[str] = set()
    for feat in features_data:
        symbol_id = feat.get("symbol_id")
        if not symbol_id:
            continue
        base = symbol_id
        n = 2
        while symbol_id.casefold() in used:
            symbol_id = f"{base}_{n}"
            n += 1
        feat["symbol_id"] = symbol_id
        used.add(symbol_id.casefold())


def build_symbol_aliases(
    features: dict[str, dict[str, Any]]
) -> tuple[dict[str, str], dict[str, list[tuple[str, str, str]]]]:
    """Map persisted locations to symbol-id and bare-symbol aliases for CLI lookup."""
    records: list[dict[str, Any]] = []
    for feat_id, feat in features.items():
        for loc in feat.get("locations", []):
            lines = loc.get("lines") or [loc.get("start_line", 1), loc.get("end_line", 1)]
            records.append({
                "feature_id": feat_id,
                "symbol": loc.get("symbol", ""),
                "symbol_id": loc.get("symbol_id"),
                "rel_path": loc.get("file", ""),
                "start_line": lines[0] if lines else 1,
            })

    if not all(rec.get("symbol_id") for rec in records):
        assign_symbol_ids(records)
    by_id: dict[str, str] = {}
    by_symbol: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    for rec in records:
        symbol_id = rec.get("symbol_id")
        if not symbol_id:
            continue
        feat_id = rec["feature_id"]
        by_id[symbol_id.casefold()] = feat_id
        key = (symbol_id, feat_id)
        if key not in seen:
            seen.add(key)
            by_symbol[str(rec.get("symbol", "")).casefold()].append(
                (symbol_id, feat_id, rec["rel_path"])
            )

    for candidates in by_symbol.values():
        candidates.sort()
    return by_id, by_symbol


# @feature [DEP_RESOLVER-01] Dependency Resolver
class DependencyResolver:
    """Analyzes AST call-sites and token references to automatically infer cross-feature dependencies."""

    def __init__(self):
        # symbol_name -> feature_id (unique names only)
        self.symbol_to_feature: dict[str, str] = {}
        # "Class.method" -> feature_id (unique qualified names only)
        self.qualname_to_feature: dict[str, str] = {}
        # symbol_name -> [{symbol_id, feature_id, file}] for collision-aware resolution
        self.symbol_candidates: dict[str, list[dict[str, str]]] = {}
        self._qual_seen: dict[str, str] = {}

    # @feature [DEP_RESOLVER-02] Register symbols
    def register_feature_symbols(self, features_data: list[dict[str, Any]], assign: bool = True):
        """Registers all definitions after parsing so collisions can be qualified globally."""
        if assign:
            assign_symbol_ids(features_data)
        for feat in features_data:
            feat_id = feat.get("feature_id", "").upper()
            symbol = feat.get("symbol", "").strip()
            if not feat_id or not symbol or symbol in IGNORED_SYMBOLS:
                continue
            qual = feat.get("qualname") or symbol
            self.symbol_candidates.setdefault(symbol, []).append({
                "symbol_id": feat.get("symbol_id") or symbol,
                "feature_id": feat_id,
                "file": str(feat.get("file") or feat.get("rel_path") or ""),
            })
            self._register_qualname(qual, feat_id)

        for symbol, candidates in self.symbol_candidates.items():
            feature_ids = {c["feature_id"] for c in candidates}
            if len(feature_ids) == 1:
                self.symbol_to_feature[symbol] = next(iter(feature_ids))

    def _register_qualname(self, name: str, feat_id: str):
        """Qualified names stay unique; competing definitions resolve only by exact name."""
        if name in self._qual_seen:
            if self._qual_seen[name] != feat_id:
                self.qualname_to_feature.pop(name, None)
        else:
            self._qual_seen[name] = feat_id
            self.qualname_to_feature[name] = feat_id

    def _resolve_bare(self, symbol: str, caller_file: str) -> set[str]:
        """Resolve a bare name to the closest definitions; ties keep all, never dropped."""
        target = self.symbol_to_feature.get(symbol)
        if target:
            return {target}
        candidates = self.symbol_candidates.get(symbol)
        if not candidates:
            return set()

        caller = Path(caller_file)

        def rank(candidate: dict[str, str]) -> tuple[int, int]:
            candidate_file = Path(candidate["file"])
            if candidate_file == caller:
                return (2, 0)
            if candidate_file.parent == caller.parent:
                return (1, 0)
            common = 0
            for a, b in zip(candidate_file.parent.parts, caller.parent.parts, strict=False):
                if a != b:
                    break
                common += 1
            return (0, common)

        by_feature: dict[str, tuple[tuple[int, int], dict[str, str]]] = {}
        for candidate in candidates:
            feat_id = candidate["feature_id"]
            score = rank(candidate)
            existing = by_feature.get(feat_id)
            if existing is None or (score, candidate["symbol_id"]) > (existing[0], existing[1]["symbol_id"]):
                by_feature[feat_id] = (score, candidate)

        ranked = sorted(
            by_feature.values(),
            key=lambda item: (item[0], item[1]["symbol_id"]),
            reverse=True,
        )
        best_score = ranked[0][0]
        if best_score == (0, 0):
            return set()
        return {
            candidate["feature_id"]
            for score, candidate in ranked
            if score == best_score
        }

    @staticmethod
    def _dotted(node: ast.AST) -> str:
        """Builds the dotted name of an Attribute chain, e.g. Outer.Inner.method."""
        parts: list[str] = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if not isinstance(node, ast.Name):
            return ""
        parts.append(node.id)
        return ".".join(reversed(parts))

    # @feature [DEP_RESOLVER-03] Resolve dependencies for file
    def resolve_file_dependencies(
        self, file_path: Path, features_in_file: list[dict[str, Any]]
    ) -> dict[str, set[str]]:
        """
        Infers dependencies for each feature in the given file.
        Returns: {feature_id: set(dependent_feature_ids)}
        """
        if not features_in_file:
            return {}

        results: dict[str, set[str]] = {f["feature_id"]: set() for f in features_in_file}
        ext = file_path.suffix.lower()

        try:
            content = file_path.read_text(encoding="utf-8", errors="replace")
        except (UnicodeDecodeError, OSError):
            return results

        if ext == ".py":
            self._resolve_python(content, features_in_file, results, file_path)
        else:
            self._resolve_tokens(content, features_in_file, results, file_path, lexmask.lang_for_suffix(ext))

        self._drop_containment_edges(results, features_in_file)
        return results

    @staticmethod
    def _drop_containment_edges(
        results: dict[str, set[str]], features_in_file: list[dict[str, Any]]
    ) -> None:
        """Never wire a feature to the feature whose span encloses it (same file).

        A tagged method lives inside a tagged class body, so every call inside the
        method also falls inside the class span. Keeping those edges creates a fake
        class <-> method cycle that is pure span overlap, not a real dependency.
        """
        spans = {
            feat["feature_id"]: (feat["start_line"], feat["end_line"])
            for feat in features_in_file
        }
        for feat_id, deps in results.items():
            outer = spans.get(feat_id)
            if not outer:
                continue
            for dep in list(deps):
                inner = spans.get(dep)
                if not inner or inner == outer:
                    continue
                encloses = (
                    outer[0] <= inner[0] and inner[1] <= outer[1]
                ) or (
                    inner[0] <= outer[0] and outer[1] <= inner[1]
                )
                if encloses:
                    deps.discard(dep)

    def _resolve_python(
        self, content: str, features_in_file: list[dict[str, Any]], results: dict[str, set[str]],
        file_path: Path,
    ):
        """Uses Python AST to extract exact call-sites in a single pass."""
        try:
            tree = ast.parse(content)
        except Exception:
            # Fallback to token matching on syntax error; keep path affinity.
            self._resolve_tokens(content, features_in_file, results, file_path, "python")
            return

        aliases = _module_aliases(tree)
        # Single AST walk per file: (lineno, bare symbol, qualified symbol or "")
        line_symbols: list[tuple[int, str, str]] = []
        # Decorators sit above node.lineno, outside the parsed feature span.
        decorator_start: dict[int, int] = {}

        def add_ref(node: ast.AST, lineno: int | None):
            if lineno is None:
                return
            if isinstance(node, ast.Name):
                symbol = _canonical_name(node.id, aliases)
                if symbol and symbol not in IGNORED_SYMBOLS:
                    line_symbols.append((lineno, symbol, symbol))
            elif isinstance(node, ast.Attribute):
                dotted = _canonical_dotted(self._dotted(node), aliases)
                if dotted:
                    line_symbols.append((lineno, node.attr, dotted))
                root = node.value
                while isinstance(root, ast.Attribute):
                    root = root.value
                if isinstance(root, ast.Name):
                    symbol = _canonical_name(root.id, aliases)
                    if symbol and symbol not in IGNORED_SYMBOLS:
                        line_symbols.append((lineno, symbol, symbol))

        def callee_name(node: ast.AST) -> str:
            if isinstance(node, ast.Name):
                return _canonical_name(node.id, aliases)
            if isinstance(node, ast.Attribute):
                return _canonical_dotted(self._dotted(node), aliases)
            return ""

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.decorator_list:
                    first = getattr(node.decorator_list[0], "lineno", node.lineno)
                    decorator_start[node.lineno] = min(node.lineno, first)
                for dec in node.decorator_list:
                    target = dec.func if isinstance(dec, ast.Call) else dec
                    add_ref(target, getattr(dec, "lineno", None))
                if isinstance(node, ast.ClassDef):
                    for base in node.bases:
                        add_ref(base, getattr(base, "lineno", None))

            if not isinstance(node, ast.Call):
                continue
            lineno = getattr(node, "lineno", None)
            if lineno is None:
                continue
            add_ref(node.func, lineno)
            # Dependency injection: the argument names the real dependency.
            if callee_name(node.func) in DI_WRAPPERS:
                for arg in node.args:
                    add_ref(arg, lineno)

        for feat in features_in_file:
            feat_id = feat["feature_id"]
            start_line = feat["start_line"]
            end_line = feat["end_line"]
            span_start = min(start_line, decorator_start.get(start_line, start_line))

            for lineno, sym, qual in line_symbols:
                if span_start <= lineno <= end_line:
                    target_feat = self.qualname_to_feature.get(qual) if qual else None
                    targets = {target_feat} if target_feat else self._resolve_bare(sym, str(file_path))
                    results[feat_id].update(t for t in targets if t != feat_id)

    @staticmethod
    def _import_bindings(content: str) -> set[str]:
        """Local names bound by explicit ES imports or CommonJS require()."""
        bindings: set[str] = set()
        for match in IMPORT_FROM_REGEX.finditer(content):
            clause = match.group(1).strip()
            named = NAMED_IMPORT_REGEX.search(clause)
            if named:
                clause = clause[: named.start()]
                for part in named.group(1).split(","):
                    pieces = part.split()
                    if len(pieces) == 3 and pieces[1] == "as":
                        bindings.add(pieces[2])
                    elif len(pieces) == 1:
                        bindings.add(pieces[0])
            for part in clause.split(","):
                pieces = part.split()
                if len(pieces) == 1 and pieces[0] != "*":
                    bindings.add(pieces[0])
                elif len(pieces) == 3 and pieces[0] == "*" and pieces[1] == "as":
                    bindings.add(pieces[2])
        for match in REQUIRE_REGEX.finditer(content):
            target = match.group(1).strip()
            if target.startswith("{"):
                for part in target.strip("{}").split(","):
                    key = part.split(":")[0].strip()
                    if re.fullmatch(r"[A-Za-z_$][\w$]*", key):
                        bindings.add(key)
            else:
                bindings.add(target)
        return bindings

    def _resolve_tokens(
        self,
        content: str,
        features_in_file: list[dict[str, Any]],
        results: dict[str, set[str]],
        file_path: Path,
        lang: str = "other",
    ):
        """Extracts explicit references (calls, JSX, imports, inheritance) across languages."""
        lines = lexmask.code_only(content, lang).splitlines()
        # ponytail: bare identifier tokens minted edges from local variables and params;
        # only call-sites, JSX tags, explicit imports and inheritance count now.
        imported = self._import_bindings(content)

        for feat in features_in_file:
            feat_id = feat["feature_id"]
            start_idx = max(0, feat["start_line"] - 1)
            end_idx = min(len(lines), feat["end_line"])

            chunk = "\n".join(lines[start_idx:end_idx])
            tokens = set(CALL_SITE_REGEX.findall(chunk))
            tokens.update(JSX_TAG_REGEX.findall(chunk))
            tokens.update(INHERIT_REGEX.findall(chunk))
            tokens.update(name for name in imported if re.search(rf"\b{re.escape(name)}\b", chunk))

            for tok in tokens:
                targets = self._resolve_bare(tok, str(file_path))
                results[feat_id].update(t for t in targets if t != feat_id)
