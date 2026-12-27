import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]


class PreviewDatabaseTests(unittest.TestCase):
    def test_worker_does_not_backup_or_save_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database_file = root / "database.json"
            cache_file = root / "post.cache"
            database_file.write_text("", encoding="utf-8")
            cache_file.write_text("", encoding="utf-8")
            paths = types.ModuleType("settings.paths")
            paths.database_path = str(database_file)
            paths.backup_path = str(root / "database.bak")
            paths.post_cache_path = str(cache_file)
            settings_package = types.ModuleType("settings")
            settings_package.__path__ = []
            settings = types.ModuleType("settings.settings")
            settings.input_source = "bluesky"
            settings_package.settings = settings
            functions = types.ModuleType("main.functions")
            functions.logger = MagicMock()
            functions.get_outputs = lambda: ["twitter"]
            functions.count_lines = MagicMock()
            post = types.ModuleType("main.post")
            post.Post = MagicMock()
            modules = {
                "settings": settings_package,
                "settings.settings": settings,
                "settings.paths": paths,
                "main.functions": functions,
                "main.post": post,
            }
            before = {path.name: path.read_bytes() for path in root.iterdir()}
            with patch.dict(sys.modules, modules), patch.dict(os.environ, {"CROSSPOSTER_PREVIEW_WORKER": "1"}):
                spec = importlib.util.spec_from_file_location("test_preview_db", ROOT / "main/db.py")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                with self.assertRaisesRegex(RuntimeError, "Database writes are disabled"):
                    module.database.save()
                with self.assertRaisesRegex(RuntimeError, "Cache writes are disabled"):
                    module.database.save_cache()
            after = {path.name: path.read_bytes() for path in root.iterdir()}
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
