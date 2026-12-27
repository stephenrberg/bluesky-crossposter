import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]


class PreviewLoggingTests(unittest.TestCase):
    def test_worker_does_not_create_or_rotate_log_files(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings.log_level = "INFO"
        settings_package.settings = settings
        auth = types.ModuleType("settings.auth")
        paths = types.ModuleType("settings.paths")
        paths.log_path = "unused"
        loguru = types.ModuleType("loguru")
        loguru.logger = MagicMock()
        modules = {
            "settings": settings_package, "settings.settings": settings,
            "settings.auth": auth, "settings.paths": paths, "loguru": loguru,
        }
        with patch.dict(sys.modules, modules), patch.dict(os.environ, {"CROSSPOSTER_PREVIEW_WORKER": "1"}):
            spec = importlib.util.spec_from_file_location("test_preview_functions", ROOT / "main/functions.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        loguru.logger.add.assert_called_once()
        self.assertIs(loguru.logger.add.call_args.args[0], sys.stdout)


if __name__ == "__main__":
    unittest.main()
