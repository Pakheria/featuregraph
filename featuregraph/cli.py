import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NoReturn

# Support running as a standalone script or installed module
if __name__ == "__main__" and __package__ is None:
    file_path = Path(__file__).resolve()
    sys.path.insert(0, str(file_path.parent.parent))
    __package__ = "featuregraph"

from featuregraph import __version__
from featuregraph.core.annotator import (
    _comment_prefix,
    apply_suggestions,
    collect_suggestions,
)
from featuregraph.core.dependency_resolver import build_symbol_aliases
from featuregraph.core.scanner import WorkspaceScanner
from featuregraph.core.stats import (
    StatsError,
    compute_stats,
    is_endpoint,
    is_guarded_endpoint,
    load_index,
    render_text,
)
from featuregraph.formatters.json_formatter import JSONFormatter
from featuregraph.formatters.markdown_formatter import MarkdownFormatter
from featuregraph.hooks.git_hook import GitHookManager
from featuregraph.skills.skill_manager import SkillManager


def _fail(msg: str, as_json: bool = False, stderr: bool = False) -> NoReturn:
    """Print a plain or JSON error and exit 1."""
    if as_json:
        print(json.dumps({"error": msg}, indent=2))
    else:
        print(msg, file=sys.stderr if stderr else sys.stdout)
    sys.exit(1)


def _guard_fresh(root: Path, index_file: Path, force: bool, as_json: bool = False) -> None:
    """Refuse stale results; the recorded stat fingerprint must match the current tree."""
    if force or not index_file.is_file():
        return
    try:
        meta = json.loads(index_file.read_text(encoding="utf-8")).get("_meta", {})
    except OSError as exc:
        _fail(f"Error: cannot read index {index_file}: {exc}", as_json, stderr=True)
    except ValueError as exc:
        _fail(f"Error: corrupt index {index_file}: {exc}. Run 'featuregraph scan'.", as_json, stderr=True)
    recorded = meta.get("tree_hash")
    if not recorded:
        return  # ponytail: indexes that predate fingerprints skip the check
    if WorkspaceScanner(root).tree_hash() != recorded:
        _fail("index is stale (tree changed since scan); run: featuregraph scan", as_json, stderr=True)

def _print_ambiguous(query: str, candidates, as_json: bool):
    if as_json:
        print(json.dumps({
            "error": "ambiguous",
            "query": query,
            "candidates": [
                {"id": symbol_id, "feature_id": feature_id, "file": file_path}
                for symbol_id, feature_id, file_path in candidates
            ],
        }, indent=2))
    else:
        print(f"Ambiguous name '{query}' — {len(candidates)} candidates:")
        for symbol_id, feature_id, file_path in candidates:
            print(f"  {symbol_id} -> {feature_id} ({file_path})")
        print("Use a qualified ID.")
    sys.exit(1)


def _category_matches(category: str, args: argparse.Namespace) -> bool:
    name = category.casefold()
    return (not args.category or name in args.category) and name not in args.exclude_category


def _filter_index(features: dict, args: argparse.Namespace) -> tuple[dict, dict]:
    """Use the same categories as scan, even when only the unified index is available."""
    selected = {}
    categories = {}
    for category, group in JSONFormatter.split_by_category(features).items():
        if _category_matches(category, args):
            selected.update(group)
            categories.update(dict.fromkeys(group, category))
    return selected, categories


def _lookup_feature(features: dict, query: str, as_json: bool):
    """Feature ID, qualified symbol ID, or unambiguous bare symbol -> (id, feature)."""
    feat_id = query.upper()
    if feat_id in features:
        return feat_id, features[feat_id]
    by_id, by_symbol = build_symbol_aliases(features)
    target = by_id.get(query.casefold())
    if target:
        return target, features.get(target)
    candidates = by_symbol.get(query.casefold(), [])
    if len(candidates) > 1:
        _print_ambiguous(query, candidates, as_json)
    if candidates:
        target = candidates[0][1]
        return target, features.get(target)
    return None, None


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _git_changed_lines(root: Path, staged: bool, base: str | None = None) -> list[tuple[str, int, int]]:
    """(file relative to root, start, end) for every changed hunk in the selected Git diff."""
    cmd = ["git", "-C", str(root), "diff", "--unified=0", "--no-color"]
    if staged:
        cmd.append("--cached")
    elif base:
        cmd.extend([f"{base}...HEAD", "--"])
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "git diff failed")
    prefix_proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--show-prefix"],
        capture_output=True, text=True,
    )
    prefix = prefix_proc.stdout.strip() if prefix_proc.returncode == 0 else ""

    changed: list[tuple[str, int, int]] = []
    current = None
    for line in proc.stdout.splitlines():
        if line.startswith("+++ b/"):
            current = line[len("+++ b/"):]
            if prefix and current.startswith(prefix):
                current = current[len(prefix):]
        elif line.startswith("+++ "):
            current = None
        else:
            match = _HUNK_RE.match(line)
            if match and current:
                # --base uses an index scanned at HEAD, including newly added files.
                if base:
                    start = int(match.group(3))
                    count = int(match.group(4) or 1)
                    changed.append((current, start, start + max(count, 1) - 1))
                    continue
                # Pre-edit range: pure deletions have new_count == 0 but still own old lines.
                old_start = int(match.group(1))
                old_count = int(match.group(2) or 1)
                if old_count == 0:
                    changed.append((current, old_start, old_start))
                else:
                    changed.append((current, old_start, old_start + old_count - 1))
    return changed


def _features_touching(features: dict, changed: list[tuple[str, int, int]]) -> set[str]:
    touched: set[str] = set()
    for feat_id, feat in features.items():
        for loc in feat.get("locations", []):
            lines = loc.get("lines") or [loc.get("start_line", 1), loc.get("end_line", 1)]
            for rel_path, start, end in changed:
                if loc.get("file") != rel_path:
                    continue
                if end < lines[0] or start > lines[1]:
                    continue
                touched.add(feat_id)
    return touched


def _called_by_closure(features: dict, seeds: set[str]) -> set[str]:
    seen = set(seeds)
    queue = list(seeds)
    while queue:
        node = queue.pop()
        for caller in features.get(node, {}).get("called_by", []):
            if caller not in seen:
                seen.add(caller)
                queue.append(caller)
    return seen


def _collect_tag_values(features: dict, key: str, feat_ids) -> list[str]:
    values: list[str] = []
    for feat_id in feat_ids:
        for value in features.get(feat_id, {}).get(key, []):
            if value not in values:
                values.append(value)
    return values


def _build_impact(features: dict, seeds: set[str]) -> dict:
    closure = _called_by_closure(features, seeds)
    touched = sorted(seeds)
    downstream = sorted(closure - set(seeds))
    affected_endpoints = sorted(
        feat_id
        for feat_id in closure
        if feat_id.startswith("ROUTE-")
        or any(
            loc.get("type") == "endpoint"
            for loc in features.get(feat_id, {}).get("locations", [])
        )
    )
    return {
        "touched": touched,
        "downstream": downstream,
        "affected_endpoints": affected_endpoints,
        "boundaries": _collect_tag_values(features, "boundaries", touched),
        "invariants": _collect_tag_values(features, "invariants", touched + downstream),
        "tests": _collect_tag_values(features, "tests", touched + downstream),
    }


_MD_MAX_ITEMS = 10


def _md_cell(items: list[str], *, code: bool = True, sep: str = ", ") -> str:
    """Items for a Markdown table cell, capped at _MD_MAX_ITEMS."""
    if not items:
        return "_none_"
    shown = []
    for item in items[:_MD_MAX_ITEMS]:
        text = str(item).replace("\r", " ").replace("\n", " ").replace("|", "\\|")
        shown.append(f"`{text}`" if code else text)
    cell = sep.join(shown)
    hidden = len(items) - _MD_MAX_ITEMS
    if hidden > 0:
        cell += f" (+{hidden} more)"
    return cell


def _render_impact_markdown(report: dict) -> str:
    """Render an impact report as a compact Markdown summary for PR comments."""

    lines = ["### FeatureGraph Impact", ""]
    if not report["touched"]:
        lines.append("No indexed features affected.")
        return "\n".join(lines)

    boundaries = _md_cell(report["boundaries"])
    invariants = _md_cell(report["invariants"], code=False, sep="; ")
    lines += [
        "| Category | Items |",
        "| --- | --- |",
        f"| Touched features | {_md_cell(report['touched'])} |",
        f"| Transitive callers | {_md_cell(report['downstream'])} |",
        f"| Affected endpoints | {_md_cell(report['affected_endpoints'])} |",
        f"| Boundaries / Invariants | **Boundaries:** {boundaries}<br>**Invariants:** {invariants} |",
        f"| Recommended tests | {_md_cell(report['tests'])} |",
    ]
    return "\n".join(lines)


def _unguarded_endpoints(features: dict) -> list[str]:
    return sorted(
        feat_id
        for feat_id, feat in features.items()
        if is_endpoint(feat_id, feat) and not is_guarded_endpoint(feat, features)
    )


# @feature [CLI-01] Main
def main():
    parser = argparse.ArgumentParser(
        prog="featuregraph",
        description="Token-efficient AST-indexed feature topology map for AI coding agents."
    )
    subparsers = parser.add_subparsers(dest="command", help="Command to run")
    parser.add_argument("--version", action="version", version=f"featuregraph {__version__}")

    # Command: scan
    scan_parser = subparsers.add_parser("scan", help="Scan codebase and generate feature graph files")
    scan_parser.add_argument("--dir", default=".", help="Root directory to scan (default: .)")
    scan_parser.add_argument("--json", default=None, help="Write an extra copy of the JSON index to this path")
    scan_parser.add_argument("--md", default=None, help="Output Markdown path (default: .featuregraph/graph.md)")
    scan_parser.add_argument("--quiet", action="store_true", help="Suppress console output")

    # Command: init
    subparsers.add_parser("init", help="Initialize FeatureGraph in current repository with pre-commit hook")

    # Command: query
    query_parser = subparsers.add_parser("query", help="Query a feature ID or symbol ID and print its exact line ranges and dependencies")
    query_parser.add_argument("feature_id", help="Feature ID, qualified symbol ID, or unambiguous symbol (e.g. AUTH-01 or web.app.layout)")
    query_parser.add_argument("--dir", default=".", help="Project root containing .featuregraph/ (default: .)")
    query_parser.add_argument("--json", action="store_true", help="Machine-readable JSON output (for agents/CI)")
    query_parser.add_argument("--force", action="store_true", help="Return results even if the tree changed since scan")

    # Command: search
    search_parser = subparsers.add_parser("search", help="Search features by symbol ID, name, or keyword")
    search_parser.add_argument("query", help="Symbol ID, unambiguous symbol, or search terms (e.g. 'web.app.layout', 'parser')")
    search_parser.add_argument("--dir", default=".", help="Project root containing .featuregraph/ (default: .)")
    search_parser.add_argument("--json", action="store_true", help="Machine-readable JSON output (for agents/CI)")
    search_parser.add_argument("--force", action="store_true", help="Return results even if the tree changed since scan")

    for lookup in (query_parser, search_parser):
        lookup.add_argument(
            "--category", action="append", type=str.casefold, default=[],
            help="Include only this category (case-insensitive, repeatable)",
        )
        lookup.add_argument(
            "--exclude-category", action="append", type=str.casefold, default=[], metavar="CATEGORY",
            help="Exclude this category, overriding --category (case-insensitive, repeatable)",
        )

    # Command: impact
    impact_parser = subparsers.add_parser(
        "impact",
        help="Blast radius for a feature/symbol ID or for the current git diff (transitive callers)"
    )
    impact_parser.add_argument("target", nargs="?", default=None, help="Feature ID or symbol ID (e.g. AUTH-01)")
    impact_parser.add_argument("--dir", default=".", help="Project root containing .featuregraph/ (default: .)")
    impact_parser.add_argument("--diff", action="store_true", help="Use changed lines from `git diff` as the target")
    impact_parser.add_argument("--staged", action="store_true", help="Use changed lines from `git diff --cached`")
    impact_parser.add_argument("--base", help="Compare the merge base of this Git ref with HEAD (requires --diff)")
    impact_parser.add_argument("--json", action="store_true", help="Machine-readable JSON output (for agents/CI)")
    impact_parser.add_argument("--markdown", action="store_true", help="Markdown summary for PR comments")

    # Command: check
    check_parser = subparsers.add_parser(
        "check",
        help="Enforcement gate: index freshness, parse/depends/duplicate health, optional strict contract rules"
    )
    check_parser.add_argument("--dir", default=".", help="Project root containing .featuregraph/ (default: .)")
    check_parser.add_argument("--strict", action="store_true", help="Also fail on cycles and unguarded API endpoints")
    check_parser.add_argument("--rescan", action="store_true", help="Run a fresh scan before checking")
    check_parser.add_argument("--json", action="store_true", help="Machine-readable JSON output (for agents/CI)")

    # Command: stats
    stats_parser = subparsers.add_parser(
        "stats",
        help="Graph health summary from the existing index (no rescan)"
    )
    stats_parser.add_argument("--dir", default=".", help="Project root containing .featuregraph/ (default: .)")
    stats_parser.add_argument("--json", action="store_true", help="Machine-readable JSON output (for agents/CI)")

    # Command: hook
    hook_parser = subparsers.add_parser("hook", help="Install or remove git pre-commit hook")
    hook_parser.add_argument("--install", action="store_true", help="Install git pre-commit hook")
    hook_parser.add_argument("--uninstall", action="store_true", help="Uninstall git pre-commit hook")

    # Command: annotate
    ann_parser = subparsers.add_parser(
        "annotate",
        help="Auto-suggest @feature tags for un-annotated symbols (dry-run by default)"
    )
    ann_parser.add_argument("--dir", default=".", help="Root directory to annotate (default: .)")
    ann_parser.add_argument(
        "--dry-run", action="store_true", default=False,
        help="Preview suggestions without writing to files (default unless --yes)"
    )
    ann_parser.add_argument(
        "--yes", "-y", action="store_true", default=False,
        help="Write @feature tags to files without prompting"
    )
    ann_parser.add_argument(
        "--limit", type=int, default=0,
        help="Limit suggestions to first N symbols (0 = all)"
    )

    # Command: skill
    skill_parser = subparsers.add_parser(
        "skill",
        help="Install or display the FeatureGraph skill for AI coding agents"
    )
    skill_parser.add_argument("--install", action="store_true", help="Install workspace skill in .agents/skills/featuregraph")
    skill_parser.add_argument("--global", dest="is_global", action="store_true", help="Install globally across agent configs (~/.gemini, ~/.claude, ~/.cursor)")
    skill_parser.add_argument("--show", action="store_true", help="Print SKILL.md definition to stdout")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    if args.command == "scan":
        root = Path(getattr(args, "dir", ".")).resolve()
        quiet = getattr(args, "quiet", False)

        scanner = WorkspaceScanner(root)
        fg_dir = root / ".featuregraph"
        try:
            fg_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=fg_dir):
                pass
        except OSError as exc:
            print(f"Error: cannot write .featuregraph in {root}: {exc}. Check directory permissions.", file=sys.stderr)
            sys.exit(1)

        if not quiet:
            subprojects = scanner.detect_subprojects()
            if subprojects:
                print(f"⚡ [FeatureGraph] Multi-Project Workspace detected ({len(subprojects)} projects: {', '.join(subprojects)})")
            print(f"⚡ [FeatureGraph] Scanning codebase in {root}...")

        graph = scanner.scan(quiet=quiet)
        graph_dict = graph.to_dict()

        fg_dir = root / ".featuregraph"
        fg_dir.mkdir(parents=True, exist_ok=True)
        meta = scanner.scan_meta()
        JSONFormatter.write_unindexed(scanner.unindexed, fg_dir)

        JSONFormatter.write_all(graph_dict, fg_dir, root, meta=meta)
        if getattr(args, "json", None):
            JSONFormatter.write_to_file(graph_dict, root / args.json, root, meta=meta)

        md_out = root / args.md if getattr(args, "md", None) else fg_dir / "graph.md"
        MarkdownFormatter.write_to_file(graph_dict, md_out, root)

        if not quiet:
            categories = JSONFormatter.split_by_category(graph_dict)
            if not graph_dict:
                print("⚠ No features found — the index is empty. Add @feature tags or run 'featuregraph annotate'.")
            else:
                print(f"✓ Mapped {len(graph_dict)} features across {len(categories)} domain categories.")
            print("✓ Created 2-Tier Manifest: .featuregraph/manifest.json")
            print(f"✓ Created Category Chunks: .featuregraph/categories/ ({len(categories)} files)")
            print(f"✓ Created markdown graph:  {md_out.relative_to(root) if md_out.is_relative_to(root) else md_out}")

    elif args.command == "init":
        root = Path(".").resolve()
        hook_status = GitHookManager.install(root)
        if hook_status == "installed":
            print("✓ Installed git pre-commit hook.")
        elif hook_status == "upgraded":
            print("✓ Upgraded legacy FeatureGraph pre-commit hook.")
        elif hook_status == "foreign-hook":
            print("ℹ Skipped git hook: existing pre-commit hook found (not overwritten).")
        else:
            print("ℹ Skipped git hook (no .git directory found).")

        scanner = WorkspaceScanner(root)
        graph = scanner.scan()
        graph_dict = graph.to_dict()
        meta = scanner.scan_meta()

        fg_dir = root / ".featuregraph"
        fg_dir.mkdir(parents=True, exist_ok=True)
        JSONFormatter.write_all(graph_dict, fg_dir, root, meta=meta)
        JSONFormatter.write_unindexed(scanner.unindexed, fg_dir)
        md_out = fg_dir / "graph.md"
        MarkdownFormatter.write_to_file(graph_dict, md_out, root)

        # Generate or append AGENTS.md Circuit-Breaker Directive
        agents_md = root / "AGENTS.md"
        directive = """# AI AGENT SHORT-CIRCUIT CONSTITUTION

> 🛑 **MANDATORY SHORT-CIRCUIT DIRECTIVE:**
> When asked about features, architecture, onboarding, or where code lives:
> 1. **READ `.featuregraph/manifest.json`** to identify the domain category, feature IDs, and symbol IDs. Symbol IDs are bare when unique and path-qualified on collision (e.g. `web.app.layout` vs `web.app.docs.layout`); an ambiguous bare name exits 1 with candidates.
> 2. **READ `.featuregraph/categories/<category>.json`** to get exact line spans (`#Lstart-Lend`).
> 3. Read **ONLY** the specific lines required for the task.
> 4. `_meta.status != ok` is only broken when `unparsed_syntax_errors > 0` — fix the syntax error, then rescan. Files indexed at file granularity (`FILE-*`, tests/scripts/config) do not invalidate the manifest; they are counted in `_meta.file_level_files`.
> 5. `_meta.file_level_files` counts files indexed only at file granularity (data/shell/config or no named symbols); query them by `FILE-...` ID.
> 6. If `query` refuses as stale, run `featuregraph scan`.
> 7. Before editing shared code: run `featuregraph impact <feature_id>` for its callers, endpoints, `boundaries`, `invariants`, and `tests`. After editing: run `featuregraph impact --diff` to verify the blast radius, then `featuregraph check --strict`.
> 8. Declare contracts on comment lines: `@boundary [auth, tenant]`, `@invariant <rule>` (repeatable), `@test <path>::<nodeid>`.
> 9. Before reporting a task complete: run the reported tests and `featuregraph check --strict`.
> Do NOT execute recursive ListDir sweeps or multi-file exploratory reads.
"""
        if not agents_md.exists():
            agents_md.write_text(directive, encoding="utf-8")
            print("✓ Generated AI Agent Constitution: AGENTS.md")
        elif "SHORT-CIRCUIT DIRECTIVE" not in agents_md.read_text(encoding="utf-8", errors="ignore"):
            with open(agents_md, "a", encoding="utf-8") as f:
                f.write("\n" + directive)
            print("✓ Appended Short-Circuit Directive to existing AGENTS.md")

        # Install workspace skill
        skill_file = SkillManager.install_workspace_skill(root)
        print(f"✓ Installed workspace AI agent skill: {skill_file.relative_to(root)}")

        categories = JSONFormatter.split_by_category(graph_dict)
        if not graph_dict:
            print("⚠ No features found — the index is empty. Add @feature tags or run 'featuregraph annotate'.")
        else:
            print(f"✓ Initialized 2-Tier Index: {len(graph_dict)} features in {len(categories)} categories.")

    elif args.command == "query":
        root = Path(args.dir).resolve()
        idx_file = root / ".featuregraph" / "index.json"
        if not idx_file.exists():
            idx_file = root / "FEATURE_INDEX.json"
        if not idx_file.exists():
            _fail(
                f"Error: Feature index not found under {root}. Run 'featuregraph scan' first.",
                args.json,
            )

        _guard_fresh(root, idx_file, args.force, as_json=args.json)
        try:
            data = json.loads(idx_file.read_text(encoding="utf-8"))
        except OSError as exc:
            _fail(f"Error: cannot read index {idx_file}: {exc}", args.json, stderr=True)
        except ValueError as exc:
            _fail(f"Error: corrupt index {idx_file}: {exc}. Run 'featuregraph scan'.", args.json, stderr=True)
        features = data.get("features", {})
        if args.category or args.exclude_category:
            features, _ = _filter_index(features, args)
        feat_id, feat = _lookup_feature(features, args.feature_id, args.json)
        if not feat:
            scope = "the selected categories" if args.category or args.exclude_category else "index"
            _fail(f"Feature '{args.feature_id.upper()}' not found in {scope}.", args.json)

        if args.json:
            print(json.dumps({"id": feat_id, **feat}, indent=2))
        else:
            print("\n=======================================================")
            print(f"  FEATURE: [{feat_id}] {feat.get('name', '')}")
            print("=======================================================")
            print(f"Description : {feat.get('description', 'N/A')}")
            print(f"Depends On  : {', '.join(feat.get('depends_on', [])) or 'None'}")
            print(f"Called By   : {', '.join(feat.get('called_by', [])) or 'None'}")
            print("\nExact Line Locations:")
            for loc in feat.get("locations", []):
                lines = loc.get("lines") or [loc.get("start_line", 1), loc.get("end_line", 1)]
                print(f"  • {loc['file']} #L{lines[0]}-L{lines[1]} ({loc.get('symbol', 'module')})")
            print("=======================================================\n")

    elif args.command == "search":
        root = Path(args.dir).resolve()
        manifest_file = root / ".featuregraph" / "manifest.json"
        idx_file = root / ".featuregraph" / "index.json"

        if not manifest_file.exists() and not idx_file.exists():
            _fail(
                f"Error: No .featuregraph index found under {root}. Run 'featuregraph scan' first.",
                args.json,
            )

        _guard_fresh(
            root, idx_file if idx_file.exists() else manifest_file, args.force,
            as_json=args.json,
        )
        query_text = args.query
        q_lower = query_text.lower()
        q_words = set(q_lower.split())

        features = {}
        categories = {}
        cats_dir = root / ".featuregraph" / "categories"
        if cats_dir.is_dir():
            for cat_json in cats_dir.glob("*.json"):
                cat_name = cat_json.stem
                if not _category_matches(cat_name, args):
                    continue
                try:
                    cat_data = json.loads(cat_json.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    _fail(
                        f"Error: corrupt category file {cat_json}: {exc}. Run 'featuregraph scan'.",
                        args.json,
                        stderr=True,
                    )
                for fid, fmeta in cat_data.items():
                    features[fid] = fmeta
                    categories[fid] = cat_name
        elif idx_file.exists():
            try:
                idx_data = json.loads(idx_file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                _fail(
                    f"Error: corrupt index {idx_file}: {exc}. Run 'featuregraph scan'.",
                    args.json,
                    stderr=True,
                )
            features = idx_data.get("features", {})
            if args.category or args.exclude_category:
                features, categories = _filter_index(features, args)
            else:
                categories = {fid: fmeta.get("category", "core") for fid, fmeta in features.items()}

        matched_features = []
        target = query_text.upper() if query_text.upper() in features else None
        if not target:
            by_id, by_symbol = build_symbol_aliases(features)
            target = by_id.get(query_text.casefold())
            if not target:
                candidates = by_symbol.get(query_text.casefold(), [])
                if len(candidates) > 1:
                    _print_ambiguous(query_text, candidates, args.json)
                if candidates:
                    target = candidates[0][1]

        if target:
            matched_features.append((categories.get(target, "core"), target, features[target]))
        else:
            for fid, fmeta in features.items():
                cat_name = categories.get(fid, fmeta.get("category", "core"))
                name = fmeta.get("name", "").lower()
                desc = fmeta.get("description", "").lower()
                locs = " ".join(loc.get("symbol", "").lower() for loc in fmeta.get("locations", []))
                text = f"{cat_name.lower()} {fid.lower()} {name} {desc} {locs}"
                if any(w in text for w in q_words) or q_lower in text:
                    matched_features.append((cat_name, fid, fmeta))

        if args.json:
            print(json.dumps(
                [{"id": fid, "category": cat, **fmeta} for cat, fid, fmeta in matched_features],
                indent=2,
            ))
        elif matched_features:
            by_cat = {}
            for cat, fid, fmeta in matched_features:
                by_cat.setdefault(cat, []).append((fid, fmeta))
            print(f"\n⚡ [FeatureGraph] Match for '{query_text}':")
            for cat, feats in sorted(by_cat.items()):
                print(f"  Category '{cat}':")
                for fid, fmeta in feats:
                    print(f"    [{fid}] {fmeta.get('name', '')} ({fmeta.get('description', '')})")
                    for loc in fmeta.get("locations", []):
                        lines = loc.get("lines") or [loc.get("start_line", 1), loc.get("end_line", 1)]
                        print(f"      • {loc['file']} #L{lines[0]}-L{lines[1]} ({loc.get('symbol', 'module')})")
            print()
        elif args.category or args.exclude_category:
            print(f"No match for '{query_text}' in the selected categories.")
        else:
            print(f"No match for '{query_text}'. Try 'featuregraph scan' or inspect .featuregraph/graph.md.")

    elif args.command == "impact":
        if args.base is not None and (not args.base or args.base.startswith("-") or not args.diff or args.staged):
            _fail("Error: --base requires --diff, a valid ref, and no --staged.", args.json, stderr=True)
        if args.json and args.markdown:
            _fail("Error: --json and --markdown cannot be combined. Choose one output format.", stderr=True)
        root = Path(args.dir).resolve()
        idx_file = root / ".featuregraph" / "index.json"
        if not idx_file.exists():
            idx_file = root / "FEATURE_INDEX.json"
        if not idx_file.exists():
            _fail(
                f"Error: Feature index not found under {root}. Run 'featuregraph scan' first.",
                args.json,
            )
        try:
            data = json.loads(idx_file.read_text(encoding="utf-8"))
        except OSError as exc:
            _fail(f"Error: cannot read index {idx_file}: {exc}", args.json, stderr=True)
        except ValueError as exc:
            _fail(f"Error: corrupt index {idx_file}: {exc}. Run 'featuregraph scan'.", args.json, stderr=True)
        features = data.get("features", {})

        if not args.target and not (args.diff or args.staged):
            _fail("Error: pass a feature/symbol ID, or --diff/--staged.", args.json, stderr=True)

        # No freshness guard: --diff exists precisely because the tree moved past the index.
        seeds: set[str] = set()
        if args.target:
            feat_id, feat = _lookup_feature(features, args.target, args.json)
            if not feat:
                _fail(f"Feature '{args.target.upper()}' not found in index.", args.json)
            seeds.add(feat_id)
        if args.diff or args.staged:
            try:
                changed = _git_changed_lines(root, args.staged, args.base)
            except (OSError, RuntimeError) as exc:
                _fail(f"Error: cannot read git diff in {root}: {exc}", args.json, stderr=True)
            seeds |= _features_touching(features, changed)

        report = _build_impact(features, seeds)
        if args.json:
            print(json.dumps(report, indent=2))
        elif args.markdown:
            print(_render_impact_markdown(report))
        else:
            print("\n=======================================================")
            print("  IMPACT — transitive blast radius")
            print("=======================================================")
            print(f"Touched     : {', '.join(report['touched']) or 'None'}")
            print(f"Downstream  : {', '.join(report['downstream']) or 'None'}")
            print(f"Endpoints   : {', '.join(report['affected_endpoints']) or 'None'}")
            print(f"Boundaries  : {', '.join(report['boundaries']) or 'None'}")
            print("Invariants  :")
            for invariant in report["invariants"] or ["None"]:
                print(f"  • {invariant}")
            print("Tests       :")
            for test in report["tests"] or ["None"]:
                print(f"  • {test}")
            print("=======================================================\n")

    elif args.command == "check":
        root = Path(args.dir).resolve()
        idx_file = root / ".featuregraph" / "index.json"
        errors: list[str] = []
        warnings: list[str] = []
        features: dict = {}
        meta: dict = {}

        if args.rescan:
            scanner = WorkspaceScanner(root)
            features = scanner.scan().to_dict()
            meta = scanner.scan_meta()
        elif not idx_file.is_file():
            if args.json:
                _fail(f"index missing at {idx_file}; run 'featuregraph scan'", True)
            errors.append(f"index missing at {idx_file}; run 'featuregraph scan'")
        else:
            try:
                data = json.loads(idx_file.read_text(encoding="utf-8"))
            except OSError as exc:
                if args.json:
                    _fail(f"cannot read index {idx_file}: {exc}", True)
                errors.append(f"cannot read index {idx_file}: {exc}")
            except ValueError as exc:
                if args.json:
                    _fail(f"corrupt index {idx_file}: {exc}; run 'featuregraph scan'", True)
                errors.append(f"corrupt index {idx_file}: {exc}; run 'featuregraph scan'")
            else:
                meta = data.get("_meta", {}) or {}
                features = data.get("features", {}) or {}
                recorded = meta.get("tree_hash")
                if not recorded:
                    errors.append("index has no tree_hash fingerprint; run 'featuregraph scan'")
                elif WorkspaceScanner(root).tree_hash() != recorded:
                    msg = "index is stale (tree changed since scan); run 'featuregraph scan'"
                    if args.json:
                        _fail(msg, True)
                    errors.append(msg)

        def _count(key: str) -> int:
            value = meta.get(key)
            return value if isinstance(value, int) else 0

        if _count("unparsed_syntax_errors"):
            errors.append(f"{_count('unparsed_syntax_errors')} file(s) failed to parse (syntax errors)")
        if _count("unresolved_depends"):
            errors.append(f"{_count('unresolved_depends')} unresolved @depends reference(s)")
        if _count("duplicate_ids"):
            errors.append(f"{_count('duplicate_ids')} duplicate feature ID(s)")
        if _count("file_level_files"):
            warnings.append(
                f"{_count('file_level_files')} file(s) indexed at file granularity only (FILE-*); not an error"
            )
        if args.strict:
            if _count("cycles"):
                errors.append(f"{_count('cycles')} dependency cycle(s)")
            for feat_id in _unguarded_endpoints(features):
                errors.append(
                    f"unguarded endpoint [{feat_id}] — tag @boundary [auth] (or [public]) "
                    "or depend on an auth/admin/tenant/internal guarded feature"
                )

        ok = not errors
        if args.json:
            print(json.dumps({"ok": ok, "errors": errors, "warnings": warnings}, indent=2))
        elif ok:
            print(f"✓ featuregraph check passed ({len(features)} features){' [strict]' if args.strict else ''}.")
            for warning in warnings:
                print(f"  ℹ {warning}")
        else:
            print(f"✗ featuregraph check failed ({len(errors)} error(s)):")
            for error in errors:
                print(f"  • {error}")
            for warning in warnings:
                print(f"  ℹ {warning}")
        if not ok:
            sys.exit(1)

    elif args.command == "stats":
        root = Path(args.dir).resolve()
        try:
            stats = compute_stats(load_index(root))
        except StatsError as exc:
            _fail(f"Error: {exc}", args.json, stderr=True)

        if args.json:
            print(json.dumps(stats, indent=2, sort_keys=True))
        else:
            print(render_text(stats))

    elif args.command == "hook":
        root = Path(".").resolve()
        if args.uninstall:
            if GitHookManager.uninstall(root):
                print("✓ Git pre-commit hook uninstalled.")
            else:
                print("ℹ No featuregraph-managed pre-commit hook found.")
        else:
            status = GitHookManager.install(root)
            if status == "installed":
                print("✓ Git pre-commit hook installed.")
            elif status == "upgraded":
                print("✓ Upgraded legacy FeatureGraph pre-commit hook.")
            elif status == "foreign-hook":
                print("ℹ Existing pre-commit hook found — not overwritten.")
            else:
                print("ℹ No .git directory found.")

    elif args.command == "annotate":
        root = Path(getattr(args, "dir", ".")).resolve()
        dry_run = getattr(args, "dry_run", False)
        auto_yes = getattr(args, "yes", False)
        limit = getattr(args, "limit", 0)

        print(f"⚡ [FeatureGraph] Scanning for un-annotated symbols in {root}...")
        suggestions = collect_suggestions(root)

        if not suggestions:
            print("✓ All symbols are already annotated — nothing to do.")
            sys.exit(0)

        if limit > 0:
            suggestions = suggestions[:limit]

        # ── Pretty preview ──────────────────────────────────────────────────
        total = len(suggestions)
        files_hit = len({s.file for s in suggestions})
        print(f"\n{'─'*60}")
        print(f"  Found {total} un-annotated symbol(s) across {files_hit} file(s)")
        print(f"{'─'*60}\n")

        current_file = None
        for sg in sorted(suggestions, key=lambda s: (s.file, s.line)):
            rel = sg.file.relative_to(root)
            if sg.file != current_file:
                print(f"  📄 {rel}")
                current_file = sg.file
            prefix = _comment_prefix(sg.lang)
            print(f"      L{sg.line:>4}  {sg.indent}{prefix} @feature [{sg.feature_id}] {sg.name}")

        print(f"\n{'─'*60}")

        # ── Write decision ──────────────────────────────────────────────────
        if dry_run or not auto_yes:
            print("  ℹ  Dry-run mode. Run with --yes to write these tags.")
            print(f"{'─'*60}\n")
            sys.exit(0)

        written = apply_suggestions(suggestions)
        tag_count = sum(written.values())
        print(f"\n✓ Wrote {tag_count} @feature tag(s) across {len(written)} file(s).")
        print("  Run 'featuregraph scan' to rebuild the index.\n")

    elif args.command == "skill":
        root = Path(".").resolve()
        if getattr(args, "show", False):
            print(SkillManager.get_skill_content())
        elif getattr(args, "is_global", False):
            installed = SkillManager.install_global_skills()
            for p in installed:
                print(f"✓ Installed global AI agent skill: {p}")
            if not installed:
                print("ℹ No global skill directories could be written.")
        elif getattr(args, "install", False):
            skill_file = SkillManager.install_workspace_skill(root)
            print(f"✓ Installed workspace AI agent skill: {skill_file}")
        else:
            # Default: install workspace + global
            skill_file = SkillManager.install_workspace_skill(root)
            print(f"✓ Installed workspace AI agent skill: {skill_file}")
            installed = SkillManager.install_global_skills()
            for p in installed:
                print(f"✓ Installed global AI agent skill: {p}")

if __name__ == "__main__":
    main()
