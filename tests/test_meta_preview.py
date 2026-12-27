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


class MetaPreviewTests(unittest.TestCase):
    def test_threads_preview_does_not_upload_publish_or_leak_tokens(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings.input_source = "bluesky"
        settings_package.settings = settings
        auth = types.ModuleType("settings.auth")
        auth.S3_REGION = "test-region"
        auth.S3_ACCESS_KEY = "test-key"
        auth.S3_SECRET_KEY = "test-secret"
        auth.S3_BUCKET_NAME = "test-bucket"
        auth.THREADS_ACCESS_TOKEN = "test-token"
        auth.THREADS_USER_ID = "test-user"
        auth.IG_ACCESS_TOKEN = "test-token"
        auth.IG_USER_ID = "test-user"
        settings_package.auth = auth
        paths = types.ModuleType("settings.paths")
        paths.image_path = ""
        functions = types.ModuleType("main.functions")
        functions.logger = MagicMock()
        functions.split_text = MagicMock()
        functions.remove_sky_hashtags = lambda text: text
        db_module = types.ModuleType("main.db")
        db_module.database = MagicMock()
        db_module.database.get_id.return_value = None
        mentions = types.ModuleType("main.mentions")
        mentions.apply = lambda text, mapping, platform: text
        alerts = types.ModuleType("main.alerts")
        alerts.send_failure_alert = MagicMock()
        boto3 = types.ModuleType("boto3")
        boto3.client = MagicMock()
        modules = {
            "settings": settings_package,
            "settings.settings": settings,
            "settings.auth": auth,
            "settings.paths": paths,
            "main.functions": functions,
            "main.db": db_module,
            "main.mentions": mentions,
            "main.alerts": alerts,
            "boto3": boto3,
        }

        with patch.dict(sys.modules, modules):
            meta = load_module("test_meta_output", "output/meta.py")
            preview_module = load_module("test_meta_collector", "main/preview.py")
            with tempfile.TemporaryDirectory() as directory:
                collector = preview_module.PreviewCollector(Path(directory) / "preview")
                image = collector.media_directory / "source-id_image.jpg"
                Image.new("RGB", (100, 200)).save(image)
                source_post = MagicMock()
                source_post.info = {
                    "text": "Hello #hello\n\n#extra",
                    "mentions": {},
                    "media": {"type": "image"},
                    "reply_id": None,
                    "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
                }
                source_post.media = [{"filename": str(image), "alt": "description"}]
                item = {"id": "source-id", "type": "post", "post": source_post}

                with patch.object(meta.requests, "post") as publish:
                    meta.output("threads", [item], preview=collector)

                publish.assert_not_called()
                boto3.client.return_value.upload_file.assert_not_called()
                db_module.database.update.assert_not_called()
                db_module.database.save.assert_not_called()
                post = collector.items[0]
                self.assertEqual(post["text"], "Hello hello")
                self.assertEqual(post["raw"]["topic_tag"], "hello")
                self.assertEqual(post["topic_tag"], "hello")
                self.assertNotIn("access_token", post["raw"])
                self.assertEqual(post["raw"]["image_url"], post["media"][0])
                with patch.object(meta, "image_path", str(collector.media_directory)), \
                        patch.object(meta, "upload_to_s3", return_value="https://example.com/image.jpg"), \
                        patch.object(meta, "publish_to_meta", return_value=(True, "published-id")) as publish_live:
                    meta.output("threads", [item])
                self.assertEqual(publish_live.call_args.args[1], post["text"])
                self.assertEqual(publish_live.call_args.kwargs["topic_tag"], post["raw"]["topic_tag"])

                with patch.object(meta.requests, "post") as publish:
                    meta.output("instagram", [item], preview=collector)
                publish.assert_not_called()
                instagram = collector.items[1]
                self.assertNotIn("access_token", instagram["raw"])
                processed = collector.media_directory / instagram["media"][0].rsplit("/", 1)[-1]
                with Image.open(processed) as processed_image:
                    self.assertEqual(processed_image.size, (1080, 1350))

                second_image = collector.media_directory / "source-id_second.jpg"
                Image.new("RGB", (20, 20)).save(second_image)
                source_post.media.append({"filename": str(second_image), "alt": "second"})
                with patch.object(meta.requests, "post") as publish:
                    meta.output("threads", [item], preview=collector)
                publish.assert_not_called()
                carousel = collector.items[2]
                self.assertEqual(carousel["raw"]["media_type"], "CAROUSEL")
                self.assertEqual(carousel["raw"]["children"], "<preview child 1>,<preview child 2>")
                self.assertEqual(len(carousel["media"]), 2)


if __name__ == "__main__":
    unittest.main()
