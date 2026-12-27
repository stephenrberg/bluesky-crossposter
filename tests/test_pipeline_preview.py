import importlib.util
import io
import os
import runpy
import sys
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PipelinePreviewTests(unittest.TestCase):
    def test_url_worker_dispatches_only_selected_platforms(self):
        fetch = types.ModuleType("input.fetch")
        fetch.get_posts = MagicMock(return_value={
            "twitter": ["x"], "mastodon": ["m"], "tumblr": ["t"],
        })
        preview = types.ModuleType("main.preview")
        preview.PreviewCollector = MagicMock(return_value=types.SimpleNamespace(items=[]))
        send = types.ModuleType("output.send")
        send.send_posts = MagicMock()
        modules = {"input.fetch": fetch, "main.preview": preview, "output.send": send}
        cases = [
            (["--platform", "twitter", "--platform", "tumblr"], {"twitter": ["x"], "tumblr": ["t"]}),
            (["--platform", "all"], {"twitter": ["x"], "mastodon": ["m"], "tumblr": ["t"]}),
        ]
        for arguments, expected in cases:
            with self.subTest(arguments=arguments), patch.dict(sys.modules, modules), \
                    patch.dict(os.environ), patch.object(sys, "argv", ["preview_worker.py", "--url", "post", *arguments]), \
                    patch.object(sys, "stdin", io.StringIO("{}")), patch.object(sys, "stdout", io.StringIO()):
                send.send_posts.reset_mock()
                runpy.run_path(str(ROOT / "preview_worker.py"), run_name="__main__")
                send.send_posts.assert_called_once_with(expected, preview=preview.PreviewCollector.return_value)

    def test_fetch_bypasses_seen_ids_limits_and_state_writes(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings.input_source = "bluesky"
        settings.max_per_hour = 1
        settings_package.settings = settings
        functions = types.ModuleType("main.functions")
        functions.logger = MagicMock()
        functions.get_outputs = lambda: ["twitter", "mastodon"]
        db_module = types.ModuleType("main.db")
        db_module.database = MagicMock()
        db_module.database.cache = {"previous": datetime.now(timezone.utc)}
        db_module.database.post_list = {}
        input_package = types.ModuleType("input")
        input_package.__path__ = []
        bluesky = types.ModuleType("input.bluesky")
        mastodon = types.ModuleType("input.mastodon")
        source_post = MagicMock()
        source_post.info = {
            "reply_id": None, "quote_id": None, "media": {"type": "image"},
            "repost": False, "created_at": datetime.now(timezone.utc),
        }
        source_post.post_toggle.side_effect = lambda service: service == "twitter"
        bluesky.get_posts = MagicMock(return_value={"source-id": source_post})
        input_package.bluesky = bluesky
        input_package.mastodon = mastodon
        modules = {
            "settings": settings_package,
            "settings.settings": settings,
            "main.functions": functions,
            "main.db": db_module,
            "input": input_package,
            "input.bluesky": bluesky,
            "input.mastodon": mastodon,
        }
        with patch.dict(sys.modules, modules):
            fetch = load_module("test_preview_fetch", "input/fetch.py")
            preview = types.SimpleNamespace(media_directory=Path("scratch"))
            queues = fetch.get_posts(preview=preview, count=7)

        bluesky.get_posts.assert_called_once_with(dry_run=True, count=7)
        source_post.get_media.assert_called_once_with(directory="scratch")
        db_module.database.posted.assert_not_called()
        db_module.database.skip.assert_not_called()
        db_module.database.save.assert_not_called()
        self.assertEqual(len(queues["twitter"]), 1)
        self.assertEqual(queues["mastodon"], [])

    def test_dispatch_does_not_process_deletions_in_preview(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings_package.settings = settings
        db_module = types.ModuleType("main.db")
        db_module.database = MagicMock()
        db_module.database.deleted = ["deleted-id"]
        output_package = types.ModuleType("output")
        output_package.__path__ = []
        modules = {"settings": settings_package, "settings.settings": settings,
                   "main.db": db_module, "output": output_package}
        services = {}
        for name in ("twitter", "mastodon", "bluesky", "meta", "tumblr"):
            service = types.ModuleType("output." + name)
            service.output = MagicMock()
            service.delete_post = MagicMock()
            setattr(output_package, name, service)
            modules["output." + name] = service
            services[name] = service
        with patch.dict(sys.modules, modules):
            send = load_module("test_preview_dispatch", "output/send.py")
            collector = object()
            send.send_posts({"twitter": [{"id": "source-id"}], "threads": [{"id": "source-id"}]},
                            preview=collector)
            with patch.dict(os.environ, {"CROSSPOSTER_PREVIEW_WORKER": "1"}):
                with self.assertRaisesRegex(RuntimeError, "cannot dispatch without a collector"):
                    send.send_posts({"twitter": [{"id": "source-id"}]})

        services["twitter"].output.assert_called_once_with([{"id": "source-id"}], preview=collector)
        services["meta"].output.assert_called_once_with("threads", [{"id": "source-id"}], preview=collector)
        for service in services.values():
            service.delete_post.assert_not_called()
        db_module.database.remove.assert_not_called()


if __name__ == "__main__":
    unittest.main()
