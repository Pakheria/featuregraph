# FastAPI + React FeatureGraph Demo

Try FeatureGraph in 10 seconds inside this directory:

```bash
cd examples/fastapi-react-demo

# 1. Scan & build .featuregraph/
featuregraph scan

# 2. Inspect blast radius before editing auth
featuregraph impact DEMO-AUTH

# 3. Run the strict security gate (passes)
featuregraph check --strict
```

To see `--strict` catch an unguarded endpoint: remove `admin=Depends(require_admin)` from `export_users` in `api/routes.py`, run `featuregraph scan`, and re-run `featuregraph check --strict` — it exits `1` flagging `DEMO-EXPORT-ROUTE`.
