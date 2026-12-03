# Changelog

All notable changes to `featuregraph-cli` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `featuregraph stats` command for a deterministic graph health summary from the existing index, with `--json` output.
- Composite GitHub Action (`action.yml`) for drop-in CI gating with `featuregraph check`.
- Pre-commit hook definitions (`.pre-commit-hooks.yaml`) for `featuregraph-check` and `featuregraph-check-strict`.
- OSS governance and contributor onboarding files (`CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, GitHub issue/PR templates).

## [0.1.1] - 2026-12-01

### Added
- Pre-indexed runnable FastAPI + React demo under `examples/fastapi-react-demo/`.
- CI strict gate workflow and PyPI package metadata.

### Fixed
- Converted PyPI README links and demo GIF URLs to absolute GitHub URLs.
- Fixed tagged Python endpoints, Rust lifetimes, impact deletions, and JSON error reporting.

## [0.1.0] - 2026-12-01

### Added
- Initial public release of `featuregraph-cli` on PyPI (zero runtime dependencies, Python 3.10+).
- Core CLI commands: `scan`, `init`, `query`, `search`, `impact`, `check`, `hook`, `annotate`, and `skill`.
