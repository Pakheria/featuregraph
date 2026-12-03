---
name: featuregraph
description: >-
  Runs featuregraph commands on the current project. Use when the user mentions
  featuregraph, wants to init a project, scan for features, annotate code,
  query a feature ID, measure the blast radius of a change (impact), gate a
  change (check), or generate a visual graph. Also pairs with ponytail: index first, then review.
license: MIT
---

# FeatureGraph Skill

FeatureGraph is a CLI tool that AST-scans a codebase and generates a 2-Tier Hierarchical topology index:
- `.featuregraph/manifest.json` — Tier-1 directory (one line per feature) of domains & feature summaries
- `.featuregraph/categories/<category>.json` — Tier-2 exact line maps (#Lstart-Lend) per domain
- `.featuregraph/graph.md` — markdown table + Mermaid dependency diagram
- `AGENTS.md` — AI circuit-breaker directive (read manifest first, stop scanning)
- `.git/hooks/pre-commit` — auto-syncs index on every commit

---

## Step 0: Always Check First (MANDATORY)

**Before doing anything with the feature index — whether the user asked for it or not — check if it exists:**

```bash
(test -f .featuregraph/manifest.json || test -f .featuregraph/index.json || test -f FEATURE_INDEX.json) && echo "EXISTS" || echo "MISSING"
```

### If MISSING → Auto-init without asking
Run `featuregraph init` immediately. Do not ask the user. Do not tell them to run it.
Just do it, then continue with their original request.

```bash
featuregraph init
```

### If EXISTS → 2-Tier Inspection Workflow (Max Token Efficiency)
1. **Turn 1:** Read `.featuregraph/manifest.json` to find which category owns the target feature.
2. **Turn 2:** Read only that domain's file: `.featuregraph/categories/<category>.json`.
3. **Turn 3:** Read and edit **ONLY** the exact line spans (`#Lstart-Lend`). Never do full-file exploratory reads.

### If EXISTS → Check status and freshness
Read `_meta` first:
- `_meta.status` is `ok` (everything parsed), `partial` (some files yielded no named symbols), or `empty` (no features). Only `partial` with `unparsed_syntax_errors > 0` means the manifest is actually broken: fix the syntax error, then rescan. Files indexed only at file granularity (tests, scripts, configs reported as `file_level_files`) do not invalidate the manifest.
- `query` and `search` refuse stale results (nonzero exit); run `featuregraph scan`. Use `--force` only to inspect an already-stale index.

---

## When to Activate

- User types `/featuregraph` or mentions featuregraph
- User asks to "init", "index", "scan", "annotate", or "map" a project
- User references `manifest.json` or a feature ID (e.g. AUTH-01)
- User is about to edit shared code (run `featuregraph impact --diff`) or finish a task (run `featuregraph check --strict`)
- User combines with `/ponytail` — index first, then review
- **Any time you are about to read `manifest.json` and it may not exist**

## Installation

This skill is installed automatically when you run `featuregraph init` or `featuregraph skill --global`.

To install manually:
```bash
pip install featuregraph-cli
featuregraph skill --global
```

Or copy this file to your agent's skill directory:
```bash
mkdir -p ~/.config/opencode/skills/featuregraph
cp SKILL.md ~/.config/opencode/skills/featuregraph/
```

---

## Commands

### Init (first time setup in repository)
```bash
featuregraph init
```
Generates `.featuregraph/manifest.json`, `.featuregraph/graph.md`, AGENTS.md, workspace skill, and pre-commit hook.

### Re-scan
```bash
featuregraph scan
featuregraph scan --quiet
featuregraph scan --dir ./src --json index.json --md GRAPH.md
```

### Auto-suggest & write feature tags
```bash
# Preview suggestions without modifying files (dry-run)
featuregraph annotate --dry-run
# Apply suggestions directly to un-annotated symbols
featuregraph annotate --yes
# Annotate specific directory with limit
featuregraph annotate --dir ./src --yes --limit 50
```

### Graph health summary
```bash
featuregraph stats
featuregraph stats --json
```
Reads the existing `.featuregraph/index.json` without rescanning or rewriting it. Reports feature/edge/category counts, node types, guarded and unguarded endpoints, file-level fallbacks, and the top five features by fan-in.

### Query a feature
```bash
featuregraph query AUTH-01
# Symbol IDs: bare when unique, path-qualified on collision
featuregraph query web.app.docs.layout
# Ambiguous bare name -> exit 1 + candidate qualified IDs
featuregraph query layout
```

### Impact (blast radius before editing shared code)
```bash
# Transitive callers of one feature
featuregraph impact AUTH-01
# Everything the current working-tree diff touches, plus its transitive callers
featuregraph impact --diff
featuregraph impact --staged
featuregraph impact --diff --json
```
Reports `touched`, `downstream` (transitive `called_by`), `affected_endpoints`, `boundaries` crossed, `invariants` to preserve, and `tests` to run. Run `featuregraph impact <feature_id>` **before** editing shared code so you know which callers and endpoints you can break; run `featuregraph impact --diff` after editing to verify the blast radius, then `featuregraph check --strict`.

### Check (enforcement gate, exit 0 = pass / 1 = fail)
```bash
featuregraph check              # index exists, is fresh, parses, no dangling @depends
featuregraph check --strict     # also fails on cycles and unguarded API endpoints
featuregraph check --rescan     # fresh in-memory scan, no index write
featuregraph check --strict --json
```
Always fails on syntax errors, unresolved `@depends`, and duplicate feature IDs. `--strict` also fails on dependency cycles and on any endpoint (`ROUTE-*` / `type: endpoint`) with no `@boundary` and no dependency on an `auth`/`admin`/`tenant`/`internal` guarded feature. Mark intentionally public routes `@boundary [public]`. Run `featuregraph check --strict` before reporting a task complete.

### Hook management
```bash
featuregraph hook --install
featuregraph hook --uninstall
```

---

## Pairing with Ponytail

When user invokes both `/featuregraph` and `/ponytail`:
1. Check/init index (Step 0 above)
2. Read `manifest.json` to understand what features exist
3. Run ponytail review on the changed files with feature context

---

## Annotating Code for Indexing

**Python:**
```python
# @feature [AUTH-01] JWT Cookie Session Gate
# @depends [FIREWALL-01], [RBAC-01]
async def get_current_user(...):
```

**TypeScript/React:**
```tsx
// @feature [DASH-01] Executive Analytics Widget
// @depends [AUTH-01]
export const AnalyticsWidget = () => { ... }
```

Feature IDs: `[A-Za-z0-9_-]+`, normalised to UPPER.

Symbol IDs are separate aliases. Each tagged location gets its bare symbol when unique, or a deterministic path-qualified ID on collision (e.g. `web.app.layout` vs `web.app.docs.layout`). `query`/`search` resolve feature IDs, qualified symbol IDs, and unambiguous bare symbols; an ambiguous bare name exits 1 with candidates. Inferred call edges use the same qualification with path affinity (same file > same directory > longest shared path); equally-near ties keep all candidate IDs rather than dropping the edge.

Tag rules:
- Tags must sit on a real comment line. Text inside strings, template literals, and Python docstrings is ignored by every parser. Real comment lines are honoured in every language, including `//`, `#`, and `/* ... */`.
- Python: place the tag within 6 lines above the `def`/`class`. Docstrings are not scanned.
- TypeScript/JS: place the tag above the export; the parser associates the export within 6 lines below it.
- Other languages: place the tag above the declaration; the parser looks 6 lines below.
- Untagged `.js` files are auto-indexed as `CJS-<path>-<symbol>` for classes, functions, arrow functions, class/prototype methods, and `exports`/`module.exports` members. Untagged `.ts`/`.tsx`/`.jsx` exports become `TS-<path>-<symbol>`. Untagged Django `models.py` gets `MODEL-*`, `settings.py` gets `CONFIG-*` (sensitive keys redacted). Tagged files keep tag-only behavior, so existing feature IDs and inferred edges do not churn.
- Files with no symbols still get a `FILE-<path>` file-level entry. They remain in the warning list but count as indexed (`unindexed_files: 0`) and are reported as `_meta.file_level_files`.
- `annotate --yes` refuses insertion points that are not code, writes atomically, and verifies each tag by re-parsing.

### Contract tags (`@boundary`, `@invariant`, `@test`)

Same rule: comment lines only, in the same comment window as `@feature`/`@depends`.

```python
# @feature [BILLING-CHARGE] Charge endpoint
# @boundary [auth, tenant]
# @invariant Amounts stay in integer cents; never charge twice for one idempotency key.
# @test tests/test_billing.py::test_charge_is_idempotent, tests/test_billing.py::test_amount_rounding
@router.post("/charge")
def charge(...):
    ...
```

- `@boundary [a, b]` declares the security boundary a feature sits behind (normalised lowercase, values stored as `boundaries`).
- `@invariant <text>` is repeatable and stores each line under `invariants`.
- `@test <path>::<nodeid>` (or a comma/space separated list) stores the tests that must run under `tests`.
- `featuregraph impact` reports these for everything the change touches; `featuregraph check --strict` blocks unguarded endpoints.

### Anti-slop workflow (use on every non-trivial change)

1. `featuregraph impact <feature_id>` before editing shared code: know the callers, endpoints, and contracts you can break. After editing, `featuregraph impact --diff` verifies the blast radius.
2. Read only the reported `#Lstart-Lend` spans; preserve listed `invariants`.
3. Tag new security-relevant entry points `@boundary`, repeatable `@invariant`, and `@test`.
4. Run the reported `tests`.
5. `featuregraph check --strict` before saying the task is done.

---

## After Running

Always show the user:
- How many features were indexed
- Whether AGENTS.md was created (first init only)
- If the project was auto-inited, tell them: "Project wasn't indexed yet — ran `featuregraph init` automatically."
