import importlib.util
import base64
import io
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
        functions = types.ModuleType("main.functions")
        functions.logger = MagicMock()
        db_module = types.ModuleType("main.db")
        db_module.database = MagicMock()
        connections = types.ModuleType("main.connections")
        connections.bsky_connect = MagicMock()
        modules = {
            "settings": settings_package,
            "settings.settings": settings,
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
                with patch.object(bluesky, "link_preview", return_value=link):
                    dry_embed = bluesky.create_embed("https://example.com", [], None, preview=collector)
                    live_embed = bluesky.create_embed("https://example.com", [], None)
                self.assertEqual(dry_embed["external"]["title"], "Title")
                self.assertIsInstance(live_embed, bluesky.models.AppBskyEmbedExternal.Main)

                image_data = io.BytesIO()
                Image.new("RGB", (2, 2)).save(image_data, format="PNG")
                link.image = "data:image/png;base64," + base64.b64encode(image_data.getvalue()).decode()
                with patch.object(bluesky, "link_preview", return_value=link):
                    dry_embed = bluesky.create_embed("https://example.com", [], None, preview=collector)
                thumb = dry_embed["external"]["thumb"]
                self.assertTrue(thumb.startswith("/preview-media/"))
                self.assertTrue((collector.media_directory / thumb.rsplit("/", 1)[-1]).exists())


if __name__ == "__main__":
    unittest.main()
