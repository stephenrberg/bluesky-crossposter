import importlib.util
import json
import sys
import tempfile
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


class TwitterPreviewTests(unittest.TestCase):
    def test_preview_identity_uses_source_profile_and_platform_overrides(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings.input_source = "bluesky"
        settings_package.settings = settings
        auth = types.ModuleType("settings.auth")
        modules = {"settings": settings_package, "settings.settings": settings, "settings.auth": auth}
        with patch.dict(sys.modules, modules), patch.dict("os.environ", {}, clear=True):
            preview = load_module("test_identity_collector", "main/preview.py")
            with tempfile.TemporaryDirectory() as directory:
                collector = preview.PreviewCollector(directory)
                post = types.SimpleNamespace(info={
                    "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
                    "preview_author": {"handle": "me.bsky.social", "display_name": "Source Name",
                                       "avatar": "https://example.com/source.jpg"},
                })
                item = {"id": "1", "post": post}
                collector.add("twitter", item, "Text", None, [], {})
                self.assertEqual(collector.items[-1]["display_name"], "Source Name")
                self.assertEqual(collector.items[-1]["avatar"], "https://example.com/source.jpg")
                self.assertEqual(collector.items[-1]["handle"], "")
                auth.PREVIEW_TWITTER_HANDLE = "target"
                with patch.dict("os.environ", {
                    "PREVIEW_TWITTER_HANDLE": "ignored",
                    "PREVIEW_TWITTER_DISPLAY_NAME": "Target Name",
                    "PREVIEW_TWITTER_AVATAR": "https://example.com/target.jpg",
                }):
                    collector.add("twitter", item, "Text", None, [], {})
                self.assertEqual(collector.items[-1]["handle"], "target")
                self.assertEqual(collector.items[-1]["display_name"], "Target Name")
                self.assertEqual(collector.items[-1]["avatar"], "https://example.com/target.jpg")
                collector.add("twitter", item, "Text", None, [], {"username": "payload"})
                self.assertEqual(collector.items[-1]["handle"], "payload")

    def test_preview_formats_posts_without_dispatch_or_state_changes(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings.input_source = "bluesky"
        settings.retweets = False
        settings_package.settings = settings
        paths = types.ModuleType("settings.paths")
        paths.image_path = ""
        auth = types.ModuleType("settings.auth")
        functions = types.ModuleType("main.functions")
        functions.logger = MagicMock()
        db_module = types.ModuleType("main.db")
        db_module.database = MagicMock()
        db_module.database.get_id.side_effect = lambda post_id, service: (
            "123" if post_id == "quoted" else None
        )
        alerts = types.ModuleType("main.alerts")
        alerts.send_failure_alert = MagicMock()

        modules = {
            "settings": settings_package,
            "settings.settings": settings,
            "settings.paths": paths,
            "settings.auth": auth,
            "main.functions": functions,
            "main.db": db_module,
            "main.alerts": alerts,
        }
        with patch.dict(sys.modules, modules):
            twitter = load_module("test_twitter_output", "output/twitter.py")
            preview_module = load_module("test_preview_collector", "main/preview.py")
            with tempfile.TemporaryDirectory() as directory:
                image = Path(directory) / "source.jpg"
                image.write_bytes(b"image")
                collector = preview_module.PreviewCollector(Path(directory) / "preview")
                source_post = MagicMock()
                source_post.info = {
                    "quote_id": "quoted",
                    "reply_id": None,
                    "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
                    "embed": {},
                }
                source_post.media = [{"filename": str(image), "alt": "description"}]
                source_post.text_content.return_value = [
                    "Hello\n#one #two #three #four",
                    "Second part",
                ]
                item = {"id": "source-id", "type": "post", "post": source_post}

                with patch.object(twitter.subprocess, "run") as dispatch, \
                        patch.object(twitter.time, "sleep") as sleep:
                    twitter.output([item], preview=collector)

                dispatch.assert_not_called()
                sleep.assert_not_called()
                db_module.database.update.assert_not_called()
                db_module.database.failed_post.assert_not_called()
                alerts.send_failure_alert.assert_not_called()
                self.assertEqual(len(collector.items), 2)
                first, second = collector.items
                self.assertEqual(first["text"], "Hello\n#one #two #three \nhttps://x.com/i/status/123")
                self.assertEqual(first["source_id"], "source-id")
                self.assertEqual(first["platform"], "twitter")
                self.assertEqual(first["raw"]["media"], first["media"])
                self.assertEqual(len(first["media"]), 1)
                copied = collector.media_directory / first["media"][0].rsplit("/", 1)[-1]
                self.assertEqual(copied.read_bytes(), b"image")
                self.assertEqual(second["media"], [])
                self.assertEqual(second["raw"]["reply_id"], "<previous preview post>")
                with patch.object(twitter.subprocess, "run") as dispatch, \
                        patch.object(twitter.time, "sleep"):
                    dispatch.return_value.stdout = "123"
                    twitter.output([item])
                live_payload = json.loads(dispatch.call_args_list[0].args[0][2])
                self.assertEqual(live_payload["text"], first["raw"]["text"])
                self.assertEqual(live_payload["quote_id"], first["raw"]["quote_id"])


if __name__ == "__main__":
    unittest.main()
