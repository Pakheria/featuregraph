# Contributing to FeatureGraph

Thanks for your interest in contributing to **FeatureGraph**! We welcome bug reports, parser improvements, CI integrations, documentation fixes, and feature requests.

## Quick Development Setup

FeatureGraph requires Python 3.10+ and has **zero runtime dependencies** (keep it that way for core CLI functionality).

```bash
git clone https://github.com/Pakheria/featuregraph.git
cd featuregraph
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Verification Gates (Run Before Opening a PR)

Every pull request must pass all four local checks:

```bash
# 1. Lint
ruff check featuregraph tests

# 2. Core test suite
python -m pytest -q

# 3. Demo app tests
python -m pytest examples/fastapi-react-demo -q

# 4. FeatureGraph self-validation gate
featuregraph check --rescan --strict
```

## Good Places to Start

Look for issues tagged [`good first issue`](https://github.com/Pakheria/featuregraph/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) or [`help wanted`](https://github.com/Pakheria/featuregraph/issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22). High-impact areas include:

- **Language parsers:** Improving AST/symbol extraction and call-edge inference for TypeScript, Rust, Go, Java, and C#.
- **CI & security formats:** SARIF output for GitHub Code Scanning, PR diff summaries, and pre-commit integrations.
- **Agent ergonomics:** Improving JSON output schemas and `/featuregraph` skill instructions for Claude Code, Cursor, and OpenCode.

## Pull Request Guidelines

1. Keep PRs focused on one logical change.
2. Add or update unit tests under `tests/` for any behavioral change.
3. Run `featuregraph scan` if you add or move `@feature` tags so `.featuregraph/` stays in sync.
4. Keep core `dependencies = []` in `pyproject.toml` — zero runtime dependencies is a core design constraint.
