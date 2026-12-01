from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import lexmask
from .tags import (
    DEPENDS_TAG_REGEX,
    FEATURE_TAG_REGEX,
    extract_contract_tags,
)

# Tags are only honoured on comment lines; the comment mask rejects string/template text
COMMENT_LINE_REGEX = re.compile(r"^\s*(?://|/\*|\*|#)")

# Declarations for symbol extraction
C_STYLE_DECL_REGEX = re.compile(
    r"(?:(?:public|private|protected|static|async|fn|func|function|def|class|struct|interface|impl|enum|type)\s+)+([A-Za-z0-9_]+)",
    re.IGNORECASE
)

# Go receiver methods: func (s *Server) Handle(...) -> Handle
GO_RECEIVER_REGEX = re.compile(r"^\s*func\s+\([^)]*\)\s*([A-Za-z0-9_]+)")

# Route patterns across frameworks
GENERIC_ROUTE_REGEX = re.compile(
    r"(?:@(?:Get|Post|Put|Delete|Patch|Request)Mapping|"
    r"\[(?:Http|Route)[A-Za-z0-9_\(\)\"\s/]+\]|"
    r"#\[(?:get|post|put|delete|patch|route)\(|"
    r"(?:Route|router|r|e|http)\.(?:get|post|put|delete|patch|HandleFunc|Handle)\(|"
    r"(?:get|post|put|delete|patch)\s+['\"]/)",
    re.IGNORECASE
)

SUPPORTED_EXTENSIONS = {
    # Go
    ".go": "go",
    # Rust
    ".rs": "rust",
    # Java / Kotlin
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    # C# / .NET
    ".cs": "csharp",
    # C / C++
    ".c": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".h": "c_header",
    ".hpp": "cpp_header",
    # PHP
    ".php": "php",
    # Ruby
    ".rb": "ruby",
    # Swift / Dart
    ".swift": "swift",
    ".dart": "dart",
    # Shell
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
}


# @feature [PARSER_GENERIC-01] Generic Feature Parser
class GenericFeatureParser:
    """Universal parser for Go, Rust, Java, C#, C/C++, PHP, Ruby, Swift, Dart, and Shell."""

    @staticmethod
    def is_supported(file_path: Path) -> bool:
        return file_path.suffix.lower() in SUPPORTED_EXTENSIONS

    @staticmethod
    def _decl_match(code_line: str):
        """Go receiver methods first, then the generic C-family declaration pattern."""
        return GO_RECEIVER_REGEX.search(code_line) or C_STYLE_DECL_REGEX.search(code_line)

    @staticmethod
    def parse_file(file_path: Path) -> list[dict[str, Any]]:
        if not file_path.exists() or not file_path.is_file():
            return []

        results: list[dict[str, Any]] = []
        try:
            content = file_path.read_text(encoding="utf-8", errors="replace")
            lines = content.splitlines()
        except (UnicodeDecodeError, OSError):
            return []

        ext = file_path.suffix.lower()
        lang = SUPPORTED_EXTENSIONS.get(ext, "generic")
        code_lines = lexmask.code_only(content, lang).splitlines()
        comment_lines = lexmask.comment_only(content, lang).splitlines()
        cls = lexmask.classify(content, lang)
        starts = [0]
        for raw_line in content.splitlines(keepends=True):
            starts.append(starts[-1] + len(raw_line))

        for idx, line in enumerate(lines, 1):
            feat_match = (
                FEATURE_TAG_REGEX.search(comment_lines[idx - 1])
                if COMMENT_LINE_REGEX.match(line)
                else None
            )
            if not feat_match:
                # Also check for web framework route annotations/decorators
                route_match = GENERIC_ROUTE_REGEX.search(line)
                route_pos = starts[idx - 1] + route_match.start() if route_match else 0
                if route_match and route_pos < len(cls) and cls[route_pos] == lexmask.CODE:
                    # Look forward 1-3 lines for function declaration
                    symbol_name = ""
                    start_line = idx
                    end_line = idx + 15
                    for forward_i in range(idx - 1, min(len(lines), idx + 3)):
                        decl_match = GenericFeatureParser._decl_match(code_lines[forward_i])
                        if decl_match:
                            symbol_name = decl_match.group(1)
                            start_line = forward_i + 1
                            end_line = GenericFeatureParser._find_block_end(
                                lines, forward_i, lang, code_lines
                            )
                            break
                    if symbol_name:
                        results.append({
                            "feature_id": f"ROUTE-{symbol_name.upper()}",
                            "name": f"API Endpoint `{symbol_name}` ({route_match.group(0)})",
                            "symbol": symbol_name,
                            "type": "endpoint",
                            "start_line": start_line,
                            "end_line": end_line,
                            "depends_on": [],
                            "file": str(file_path),
                        })
                continue

            feat_id = feat_match.group(1).upper()
            desc = (feat_match.group(2) or "").strip() or f"{lang.capitalize()} Feature"

            # Check surrounding lines for @depends
            context_chunk = "\n".join(comment_lines[max(0, idx - 3): min(len(lines), idx + 3)])
            dep_match = DEPENDS_TAG_REGEX.search(context_chunk)
            deps = []
            if dep_match:
                deps = [d.strip().strip("[]") for d in dep_match.group(1).split(",") if d.strip()]
            contract = extract_contract_tags(context_chunk)

            # Look forward up to 6 lines to find symbol and block end
            symbol_name = file_path.stem
            symbol_type = "module"
            start_line = idx
            end_line = min(idx + 25, len(lines))

            for forward_i in range(idx, min(len(lines), idx + 6)):
                decl_match = GenericFeatureParser._decl_match(code_lines[forward_i])
                if decl_match:
                    symbol_name = decl_match.group(1)
                    decl_line_str = code_lines[forward_i].lower()
                    if any(kw in decl_line_str for kw in ["class", "struct", "interface", "type", "impl"]):
                        symbol_type = "class"
                    else:
                        symbol_type = "function"
                    start_line = forward_i + 1
                    end_line = GenericFeatureParser._find_block_end(
                        lines, forward_i, lang, code_lines
                    )
                    break

            results.append({
                "feature_id": feat_id,
                "name": desc,
                "symbol": symbol_name,
                "type": symbol_type,
                "start_line": start_line,
                "end_line": end_line,
                "depends_on": deps,
                "file": str(file_path),
                **contract,
            })

        return results

    @staticmethod
    def _find_block_end(
        lines: list[str], start_idx: int, lang: str, code_lines: list[str] | None = None
    ) -> int:
        """Finds the ending line number (1-indexed) of a block.

        *code_lines* is the lexmask code-only view: strings and comments are blanked,
        so braces inside them never affect depth.
        """
        total_lines = len(lines)
        if start_idx >= total_lines:
            return total_lines
        scan = code_lines if code_lines is not None else lines

        # Ruby block tracking (def/class/module ... end)
        if lang == "ruby":
            open_count = 0
            found_start = False
            for i in range(start_idx, total_lines):
                line = scan[i].strip()
                if not line:
                    continue
                if re.match(r"^(?:def|class|module|if|unless|do)\b", line):
                    open_count += 1
                    found_start = True
                if line == "end" or line.endswith(" end"):
                    open_count -= 1
                    if found_start and open_count <= 0:
                        return i + 1
            return min(start_idx + 30, total_lines)

        # Brace matching for C-family languages (Go, Rust, Java, C#, C/C++, PHP, Swift, Dart, Shell)
        brace_count = 0
        found_open = False

        for i in range(start_idx, total_lines):
            line = scan[i]
            open_braces = line.count("{")
            close_braces = line.count("}")

            if open_braces > 0:
                found_open = True

            brace_count += open_braces - close_braces

            if found_open and brace_count <= 0:
                return i + 1

        return min(start_idx + 30, total_lines)
