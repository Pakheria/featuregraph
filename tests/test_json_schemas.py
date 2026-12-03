import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource

from featuregraph.core.scanner import WorkspaceScanner
from featuregraph.formatters.json_formatter import JSONFormatter

ROOT = Path(__file__).resolve().parents[1]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def validators():
    schema_dir = ROOT / "schemas" / "v1"
    names = ("manifest", "index", "category")
    for name in names:
        assert (schema_dir / f"{name}.schema.json").is_file(), f"Missing {name} schema"
    schemas = {name: read_json(schema_dir / f"{name}.schema.json") for name in names}
    registry = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in schemas.values()
    )
    for schema in schemas.values():
        Draft202012Validator.check_schema(schema)
    return {
        name: Draft202012Validator(schema, registry=registry)
        for name, schema in schemas.items()
    }


def write_index(root, output):
    scanner = WorkspaceScanner(root)
    graph = scanner.scan(quiet=True)
    JSONFormatter.write_all(graph.to_dict(), output, root, meta=scanner.scan_meta())


@pytest.fixture(scope="module")
def generated_index(tmp_path_factory):
    output = tmp_path_factory.mktemp("self-index") / ".featuregraph"
    write_index(ROOT, output)
    return output


def validate_artifacts(output, validators):
    for name in ("manifest", "index"):
        validators[name].validate(read_json(output / f"{name}.json"))
    category_files = sorted((output / "categories").glob("*.json"))
    assert category_files, f"No category files in {output}"
    for path in category_files:
        validators["category"].validate(read_json(path))


def test_schemas_validate_fresh_self_index(generated_index, validators):
    manifest = read_json(generated_index / "manifest.json")
    assert {p.stem for p in (generated_index / "categories").glob("*.json")} == set(
        manifest["categories"]
    )
    validate_artifacts(generated_index, validators)


def test_schema_accepts_legacy_location_and_metadata(validators):
    index = {
        "_meta": {
            "generator": "featuregraph",
            "version": "0.1.0",
            "total_features": 1,
            "instruction": "Inspect locations.",
        },
        "features": {
            "A-01": {
                "name": "Example",
                "locations": [{
                    "file": "example.py",
                    "symbol": "example",
                    "type": "function",
                    "start_line": 1,
                    "end_line": 3,
                    "ref": "example.py#L1-L3",
                }],
            },
        },
    }
    validators["index"].validate(index)


def test_schemas_reject_invalid_artifact_shapes(generated_index, validators):
    manifest = read_json(generated_index / "manifest.json")
    manifest["_meta"]["total_features"] = -1
    with pytest.raises(ValidationError) as error:
        validators["manifest"].validate(manifest)
    assert list(error.value.absolute_path) == ["_meta", "total_features"]

    index = read_json(generated_index / "index.json")
    del index["features"]
    with pytest.raises(ValidationError, match="'features' is a required property"):
        validators["index"].validate(index)

    category_path = sorted((generated_index / "categories").glob("*.json"))[0]
    category = read_json(category_path)
    feature_id = next(iter(category))
    category[feature_id]["locations"][0]["lines"] = [1, 2, 3]
    with pytest.raises(ValidationError) as error:
        validators["category"].validate(category)
    assert list(error.value.absolute_path)[:3] == [feature_id, "locations", 0]


def test_schemas_validate_scan_with_diagnostics(tmp_path, validators):
    (tmp_path / "sample.py").write_text(
        "# @feature [A-01] First\n# @depends [MISSING-01]\ndef first(): pass\n",
        encoding="utf-8",
    )
    output = tmp_path / ".featuregraph"
    write_index(tmp_path, output)
    assert read_json(output / "manifest.json")["_meta"]["diagnostics"][
        "unresolved_depends"
    ] == [["A-01", "MISSING-01"]]
    validate_artifacts(output, validators)
