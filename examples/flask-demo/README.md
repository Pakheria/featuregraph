# Flask + SQLite FeatureGraph demo

A small local reading list. The Flask routes and the SQLite write are tagged
with `@feature`; the index connects the add route to the storage feature and
surfaces the invariants and test IDs.

From the repository root, install FeatureGraph and the example dependencies:

```bash
python -m pip install -e ".[dev]" Flask
```

Use the checked-in index or regenerate it after editing the example:

```bash
featuregraph check --dir examples/flask-demo --strict
featuregraph impact FLASK-DEMO-STORE --dir examples/flask-demo
featuregraph query FLASK-DEMO-ADD --dir examples/flask-demo
featuregraph scan --dir examples/flask-demo
python -m pytest -q examples/flask-demo
```

The impact report names `FLASK-DEMO-ADD` as a caller and includes the
persistence test. The example tests use Flask's test client and temporary
SQLite files, so they don't need a running server.

To try the app manually:

```bash
cd examples/flask-demo
python -m flask --app reading_list run --host 127.0.0.1
```

In another terminal:

```bash
curl -X POST http://127.0.0.1:5000/books \
  -H 'Content-Type: application/json' \
  -d '{"title": "Local Maps"}'
curl http://127.0.0.1:5000/books
```

A valid title is trimmed, stored in `instance/books.sqlite3`, and listed
in insertion order. The app is a local example; its dependencies do not
change FeatureGraph's core installation.
