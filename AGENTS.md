# FeatureGraph Agent Notes

> 🛑 **MANDATORY SHORT-CIRCUIT DIRECTIVE:**
> When asked about features, architecture, onboarding, or where code lives:
> 1. **READ `.featuregraph/manifest.json`** to identify the domain category, feature IDs, and symbol IDs. Symbol IDs are bare when unique and path-qualified on collision; an ambiguous bare name exits 1 with candidates.
> 2. **READ `.featuregraph/categories/<category>.json`** to get exact line spans (`#Lstart-Lend`).
> 3. Read **ONLY** the specific lines required for the task.
> 4. `_meta.status != ok` is only broken when `unparsed_syntax_errors > 0` — fix the syntax error, then rescan. Files indexed at file granularity (`FILE-*`, tests/scripts/config) do not invalidate the manifest; they are counted in `_meta.file_level_files`.
> 5. `_meta.file_level_files` counts files indexed only at file granularity (data/shell/config or no named symbols); query them by `FILE-...` ID.
> 6. If `query` refuses as stale, run `featuregraph scan`.
> 7. Before editing shared code: run `featuregraph impact <feature_id>` for its callers, endpoints, `boundaries`, `invariants`, and `tests`. After editing: run `featuregraph impact --diff` to verify the blast radius, then `featuregraph check --strict`.
> 8. Declare contracts on comment lines: `@boundary [auth, tenant]`, `@invariant <rule>` (repeatable), `@test <path>::<nodeid>`.
> 9. Before reporting a task complete: run the reported tests and `featuregraph check --strict`.
> Do NOT execute recursive ListDir sweeps or multi-file exploratory reads.

## Project Conventions

- Tests: `python -m pytest -q`; lint: `ruff check featuregraph`.
- Keep `@feature` tags on public behavior; untagged `.js` files get auto `CJS-...` coverage, untagged `.ts`/`.tsx`/`.jsx` exports get `TS-...` coverage, untagged Django `models.py`/`settings.py` files get `MODEL-...`/`CONFIG-...` coverage, and symbol-less files get `FILE-...` coverage.
- Regenerate and commit `.featuregraph/` after changing tagged source.
- Do not qualify `CJS-...`/`FILE-...` entries for dependency inference; they are coverage entries, not call-graph nodes.
- Comments only: tags in docstrings, strings, or template literals are ignored by every parser.
- Security tags: `@boundary` (auth boundaries), `@invariant` (rules to preserve), `@test` (tests to run) are reported by `featuregraph impact` and enforced by `featuregraph check --strict`.
