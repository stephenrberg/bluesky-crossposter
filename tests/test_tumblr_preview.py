import importlib.util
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


class TumblrPreviewTests(unittest.TestCase):
    def test_link_card_preview_without_publishing(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings.input_source = "bluesky"
        settings_package.settings = settings
        auth = types.ModuleType("settings.auth")
        auth.TUMBLR_BLOG_NAME = "example"
        functions = types.ModuleType("main.functions")
        functions.logger = MagicMock()
        db_module = types.ModuleType("main.db")
        db_module.database = MagicMock()
        connections = types.ModuleType("main.connections")
        connections.tumblr_connect = MagicMock()
        alerts = types.ModuleType("main.alerts")
        alerts.send_failure_alert = MagicMock()
        pytumblr = types.ModuleType("pytumblr")
        pytumblr.TumblrRestClient = MagicMock()
        modules = {
            "settings": settings_package,
            "settings.settings": settings,
            "settings.auth": auth,
            "main.functions": functions,
            "main.db": db_module,
            "main.connections": connections,
            "main.alerts": alerts,
            "pytumblr": pytumblr,
        }
        with patch.dict(sys.modules, modules):
            tumblr = load_module("test_tumblr_output", "output/tumblr.py")
            preview_module = load_module("test_tumblr_collector", "main/preview.py")
            with tempfile.TemporaryDirectory() as directory:
                collector = preview_module.PreviewCollector(Path(directory) / "preview")
                source_post = MagicMock()
                source_post.info = {
                    "reply_id": None,
                    "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
                    "embed": {"$type": "app.bsky.embed.external", "external": {
                        "uri": "https://example.com/review",
                        "thumb": "https://example.com/image.jpg",
                    }},
                }
                source_post.media = []
                source_post.text_content.return_value = [
                    "Review #movies\n\n#film\nhttps://example.com/review"
                ]
                item = {"id": "source-id", "type": "post", "post": source_post}

                tumblr.output([item], preview=collector)

                connections.tumblr_connect.assert_not_called()
                db_module.database.update.assert_not_called()
                db_module.database.failed_post.assert_not_called()
                post = collector.items[0]
                self.assertEqual(post["raw"]["method"], "create_photo")
                self.assertEqual(post["raw"]["source"], "https://example.com/image.jpg")
                self.assertEqual(post["media"], ["https://example.com/image.jpg"])
                self.assertEqual(post["url"], "https://example.com/review")
                self.assertEqual(post["raw"]["tags"], ["movies", "film"])
                self.assertEqual(post["tags"], ["movies", "film"])
                client = connections.tumblr_connect.return_value
                client.create_photo.return_value = {"id": "published-id"}
                tumblr.output([item])
                self.assertEqual(client.create_photo.call_args.kwargs["caption"], post["raw"]["caption"])
                self.assertEqual(client.create_photo.call_args.kwargs["tags"], post["raw"]["tags"])


if __name__ == "__main__":
    unittest.main()
