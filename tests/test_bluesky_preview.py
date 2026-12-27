import importlib.util
import sys
import tempfile
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BlueskyPreviewTests(unittest.TestCase):
    def test_image_preview_builds_payload_without_sending_or_uploading(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings.input_source = "mastodon"
        settings_package.settings = settings
        auth = types.ModuleType("settings.auth")
        functions = types.ModuleType("main.functions")
        functions.logger = MagicMock()
        db_module = types.ModuleType("main.db")
        db_module.database = MagicMock()
        connections = types.ModuleType("main.connections")
        connections.bsky_connect = MagicMock()
        modules = {
            "settings": settings_package,
            "settings.settings": settings,
            "settings.auth": auth,
            "main.functions": functions,
            "main.db": db_module,
            "main.connections": connections,
        }
        with patch.dict(sys.modules, modules):
            bluesky = load_module("test_bluesky_output", "output/bluesky.py")
            preview_module = load_module("test_bluesky_collector", "main/preview.py")
            with tempfile.TemporaryDirectory() as directory:
                image = Path(directory) / "source.jpg"
                Image.new("RGB", (20, 10)).save(image)
                collector = preview_module.PreviewCollector(Path(directory) / "preview")
                source_post = MagicMock()
                source_post.info = {
                    "urls": [],
                    "tags": [],
                    "media": {"type": "image"},
                    "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
                }
                source_post.media = [{"filename": str(image), "alt": "description"}]
                source_post.text_content.return_value = ["Hello"]
                item = {"id": "source-id", "type": "post", "post": source_post}

                bluesky.output([item], preview=collector)

                client = connections.bsky_connect.return_value
                connections.bsky_connect.assert_called_once_with(dry_run=True)
                client.send_post.assert_not_called()
                client.send_images.assert_not_called()
                client.upload_blob.assert_not_called()
                db_module.database.update.assert_not_called()
                post = collector.items[0]
                self.assertEqual(post["text"], "Hello")
                self.assertEqual(post["raw"]["image_alts"], ["description"])
                self.assertEqual(post["raw"]["image_aspect_ratios"], [{
                    "height": 10, "width": 20, "$type": "app.bsky.embed.defs#aspectRatio",
                }])
                self.assertEqual(post["raw"]["media"], post["media"])

                link = types.SimpleNamespace(image=None, title="Title", description="Description")
                card = {"title": "Title", "description": "Description", "image": "https://example.com/image.jpg"}
                with patch.object(collector, "link_card", return_value=card), \
                        patch.object(bluesky, "link_preview", return_value=link) as scraper:
                    dry_embed = bluesky.create_embed("https://example.com", [], None, preview=collector)
                    scraper.assert_not_called()
                    live_embed = bluesky.create_embed("https://example.com", [], None)
                self.assertEqual(dry_embed["external"]["title"], "Title")
                self.assertEqual(dry_embed["external"]["thumb"], card["image"])
                self.assertIsInstance(live_embed, bluesky.models.AppBskyEmbedExternal.Main)

                with patch.object(collector, "link_card", return_value=None):
                    dry_embed = bluesky.create_embed("https://example.com", [], None, preview=collector)
                self.assertIsNone(dry_embed)

                with patch.object(preview_module, "fetch_link_card", return_value=None) as fetch:
                    self.assertIsNone(collector.link_card("https://blocked.example"))
                    self.assertIsNone(collector.link_card("https://blocked.example"))
                    fetch.assert_called_once()
                    cached = preview_module.PreviewCollector(
                        Path(directory) / "cached", {"https://blocked.example": None})
                    self.assertIsNone(cached.link_card("https://blocked.example"))
                    fetch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
