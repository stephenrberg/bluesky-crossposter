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


class MastodonPreviewTests(unittest.TestCase):
    def test_preview_formats_without_connecting_or_writing_state(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings.input_source = "bluesky"
        settings.mastodon_visibility = "inherit"
        settings.privacy = {"public": {"mastodon": "public"}}
        settings.lang_toggle = {"mastodon": None}
        settings_package.settings = settings
        auth = types.ModuleType("settings.auth")
        auth.MASTODON_HANDLE = "example"
        auth.MASTODON_INSTANCE = "https://example.com/"
        functions = types.ModuleType("main.functions")
        functions.logger = MagicMock()
        db_module = types.ModuleType("main.db")
        db_module.database = MagicMock()
        db_module.database.get_id.return_value = None
        connections = types.ModuleType("main.connections")
        connections.mastodon_connect = MagicMock()
        alerts = types.ModuleType("main.alerts")
        alerts.send_failure_alert = MagicMock()
        modules = {
            "settings": settings_package,
            "settings.settings": settings,
            "settings.auth": auth,
            "main.functions": functions,
            "main.db": db_module,
            "main.connections": connections,
            "main.alerts": alerts,
        }

        with patch.dict(sys.modules, modules):
            mastodon = load_module("test_mastodon_output", "output/mastodon.py")
            preview_module = load_module("test_mastodon_collector", "main/preview.py")
            with tempfile.TemporaryDirectory() as directory:
                image = Path(directory) / "source.jpg"
                image.write_bytes(b"image")
                collector = preview_module.PreviewCollector(Path(directory) / "preview")
                source_post = MagicMock()
                source_post.info = {
                    "reply_id": None,
                    "quote_id": None,
                    "privacy": "public",
                    "language": ["en"],
                    "urls": ["https://example.com/"],
                    "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
                }
                source_post.media = [{"filename": str(image), "alt": "description"}]
                source_post.text_content.return_value = [
                    "Watch #AEW\n\n#AEW #tv\nhttps://example.com/"
                ]
                item = {"id": "source-id", "type": "post", "post": source_post}

                mastodon.output([item], preview=collector)

                connections.mastodon_connect.assert_not_called()
                db_module.database.update.assert_not_called()
                db_module.database.failed_post.assert_not_called()
                self.assertEqual(len(collector.items), 1)
                post = collector.items[0]
                self.assertEqual(
                    post["text"],
                    "Watch\n\nhttps://example.com/\n\n#AEW #AEW #tv #Wrestling",
                )
                self.assertEqual(post["raw"]["media_ids"], post["media"])
                self.assertEqual(post["raw"]["visibility"], "public")
                self.assertEqual(post["raw"]["language"], "en")
                client = connections.mastodon_connect.return_value
                client.media_post.return_value.id = "uploaded-id"
                client.status_post.return_value = {"id": "published-id"}
                mastodon.output([item])
                self.assertEqual(client.status_post.call_args.args[0], post["text"])
                self.assertEqual(client.status_post.call_args.kwargs["visibility"], post["raw"]["visibility"])


if __name__ == "__main__":
    unittest.main()
