import json
import tempfile
import unittest
from pathlib import Path

from featuregraph.core.parser_py import PythonFeatureParser
from featuregraph.core.scanner import WorkspaceScanner


class TestPythonAutoCoverage(unittest.TestCase):
    def test_untagged_models_module_indexes_top_level_models(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "tenants" / "models.py"
            src.parent.mkdir(parents=True)
            src.write_text(
                "class Organization(TenantMixin):\n"
                "    name = models.CharField(max_length=255)\n"
                "\n"
                "class Domain(DomainMixin):\n"
                "    pass\n"
            )
            items = PythonFeatureParser.parse_file(src)
            self.assertEqual([item["symbol"] for item in items], ["Organization", "Domain"])
            self.assertTrue(all(item["type"] == "model" for item in items))
            self.assertTrue(all(item["auto"] for item in items))
            org = items[0]
            self.assertEqual((org["start_line"], org["end_line"]), (1, 2))
            domain = items[1]
            self.assertEqual((domain["start_line"], domain["end_line"]), (4, 5))

    def test_nested_classes_are_not_indexed_as_models(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "core" / "models.py"
            src.parent.mkdir(parents=True)
            src.write_text(
                "class User(AbstractUser):\n"
                "    class Meta:\n"
                "        db_table = 'users'\n"
            )
            items = PythonFeatureParser.parse_file(src)
            self.assertEqual([item["symbol"] for item in items], ["User"])

    def test_non_model_class_outside_models_module_is_not_indexed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "services.py"
            src.write_text("class Helper:\n    pass\n")
            self.assertEqual(PythonFeatureParser.parse_file(src), [])

    def test_django_model_base_outside_models_module_is_indexed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "accounts" / "entities.py"
            src.parent.mkdir(parents=True)
            src.write_text(
                "class Profile(models.Model):\n"
                "    name = models.CharField(max_length=100)\n"
                "\n"
                "class Helper:\n"
                "    pass\n"
            )
            items = PythonFeatureParser.parse_file(src)
            self.assertEqual([item["symbol"] for item in items], ["Profile"])
            self.assertEqual(items[0]["type"], "model")

    def test_untagged_settings_module_indexes_upper_case_assignments(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "config" / "settings.py"
            src.parent.mkdir(parents=True)
            src.write_text(
                "SECRET_KEY = 'x'\n"
                "DATABASES = {\n"
                "    'default': {},\n"
                "}\n"
                "lower = 1\n"
            )
            items = PythonFeatureParser.parse_file(src)
            self.assertEqual([item["symbol"] for item in items], ["SECRET_KEY", "DATABASES"])
            self.assertTrue(all(item["type"] == "config" for item in items))
            self.assertEqual((items[1]["start_line"], items[1]["end_line"]), (2, 4))

    def test_tagged_models_module_keeps_tag_only_behavior(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "tenants" / "models.py"
            src.parent.mkdir(parents=True)
            src.write_text(
                "# @feature [TENANT-ORG] Organization\n"
                "class Organization(TenantMixin):\n"
                "    pass\n"
                "\n"
                "class Domain(DomainMixin):\n"
                "    pass\n"
            )
            items = PythonFeatureParser.parse_file(src)
            self.assertEqual([item["feature_id"] for item in items], ["TENANT-ORG"])
            self.assertNotIn("auto", items[0])

    def test_scan_assigns_model_and_config_ids(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            tenants = root / "tenants"
            tenants.mkdir()
            (tenants / "models.py").write_text(
                "class Organization(TenantMixin):\n"
                "    pass\n"
                "\n"
                "class Domain(DomainMixin):\n"
                "    pass\n"
            )
            config = root / "config"
            config.mkdir()
            (config / "settings.py").write_text("TENANT_MODEL = 'tenants.Organization'\n")

            scanner = WorkspaceScanner(root)
            graph = scanner.scan()
            features = graph.to_dict()

            self.assertIn("MODEL-TENANTS-ORGANIZATION", features)
            self.assertIn("MODEL-TENANTS-DOMAIN", features)
            self.assertIn("CONFIG-CONFIG-TENANT-MODEL", features)
            self.assertEqual(
                features["MODEL-TENANTS-ORGANIZATION"]["locations"][0]["lines"],
                [1, 2],
            )
            meta = scanner.scan_meta()
            self.assertEqual(meta["status"], "ok")
            self.assertEqual(meta["file_level_files"], 0)


class TestParserHardening(unittest.TestCase):
    def test_docstring_tags_are_not_features(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "svc.py"
            src.write_text(
                "def helper():\n"
                '    """@feature [DOC-01] Nope\n'
                "    @depends [GHOST-01]\n"
                '    """\n'
                "    pass\n"
            )
            self.assertEqual(PythonFeatureParser.parse_file(src), [])

    def test_route_decorators_are_detected(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "api.py"
            src.write_text(
                "from fastapi import FastAPI\n"
                "app = FastAPI()\n"
                "@app.get('/users')\n"
                "def list_users(): pass\n"
                "@router.post('/items')\n"
                "def create_item(): pass\n"
            )
            items = PythonFeatureParser.parse_file(src)
            self.assertEqual(
                [item["feature_id"] for item in items if item["type"] == "endpoint"],
                ["ROUTE-LIST_USERS", "ROUTE-CREATE_ITEM"],
            )

    def test_non_route_decorators_are_not_routes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "widgets.py"
            src.write_text(
                "def widget():\n"
                "    return lambda fn: fn\n"
                "\n"
                "@widget()\n"
                "def target(): pass\n"
                "\n"
                "@cache.get('key')\n"
                "def cached(): pass\n"
            )
            items = PythonFeatureParser.parse_file(src)
            self.assertFalse(any(item["type"] == "endpoint" for item in items))

    def test_sensitive_settings_are_flagged_and_redacted(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "config" / "settings.py"
            src.parent.mkdir(parents=True)
            src.write_text(
                "SECRET_KEY = 'super-secret-value'\n"
                "DEBUG = True\n"
            )
            items = PythonFeatureParser.parse_file(src)
            secret = next(item for item in items if item["symbol"] == "SECRET_KEY")
            self.assertTrue(secret["sensitive"])
            self.assertEqual(secret["name"], "Setting (redacted)")
            self.assertEqual(secret["category"], "sensitive")
            self.assertNotIn("super-secret-value", json.dumps(items))
            debug = next(item for item in items if item["symbol"] == "DEBUG")
            self.assertNotIn("sensitive", debug)


class TestAutoIdDisambiguation(unittest.TestCase):
    def test_slash_vs_underscore_file_ids_do_not_collide(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "src" / "foo").mkdir(parents=True)
            (root / "src" / "foo" / "bar.sh").write_text("echo one\n")
            (root / "src" / "foo_bar.sh").write_text("echo two\n")

            ids = [fid for fid in WorkspaceScanner(root).scan().to_dict() if fid.startswith("FILE-")]
            self.assertEqual(len(ids), 2)
            self.assertNotEqual(ids[0], ids[1])
            self.assertTrue(all(fid.startswith("FILE-SRC-FOO-BAR-SH-") for fid in ids), ids)

            # Deterministic across rescans
            self.assertEqual(sorted(ids), sorted(WorkspaceScanner(root).scan().to_dict()))


if __name__ == "__main__":
    unittest.main()
