# FastAPI + React FeatureGraph Demo

A self-contained, pre-indexed demo showing `featuregraph impact` and `featuregraph check --strict` across a Python backend (`api/`) and React frontend (`web/`).

- Pre-generated Tier-1 manifest: [`.featuregraph/manifest.json`](.featuregraph/manifest.json)
- Pre-generated dependency graph: [`.featuregraph/graph.md`](.featuregraph/graph.md)

## Try it in 10 seconds

```bash
pip install featuregraph-cli
cd examples/fastapi-react-demo

# 1. Inspect blast radius before editing auth (callers, endpoints, boundaries, invariants, tests)
featuregraph impact DEMO-AUTH

# 2. Run the strict security gate (passes)
featuregraph check --strict

# 3. Run the tests linked by @test tags
pytest
```

## Trigger a strict gate failure

Remove `admin=Depends(require_admin)` from `export_users` in `api/routes.py`, then run:

```bash
featuregraph check --rescan --strict
```

FeatureGraph exits `1` and flags `DEMO-EXPORT-ROUTE` as an unguarded endpoint with no `@boundary` and no auth dependency.
