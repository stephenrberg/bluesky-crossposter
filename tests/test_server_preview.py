import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from fastapi.testclient import TestClient

import preview_server


class PreviewServerTests(unittest.TestCase):
    def setUp(self):
        preview_server.shutdown_event.clear()

    def test_replay_clamps_count_clears_media_and_returns_worker_result(self):
        with tempfile.TemporaryDirectory() as directory:
            media = Path(directory)
            (media / "old.jpg").write_bytes(b"old")
            output = [{"platform": "threads", "text": "hello"}]
            process = MagicMock()
            process.returncode = 0
            process.communicate.return_value = ("log output\n__PREVIEW_RESULT__" + json.dumps(output), "")
            with patch.object(preview_server, "MEDIA_DIRECTORY", media), \
                    patch.object(preview_server.subprocess, "Popen", return_value=process) as worker:
                client = TestClient(preview_server.app)
                response = client.post("/api/replay", json={"count": 100})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), output)
                self.assertEqual(worker.call_args.args[0][-1], "50")
                self.assertFalse((media / "old.jpg").exists())

                response = client.post("/api/replay", json={"count": 0})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(worker.call_args.args[0][-1], "1")

                response = client.post("/api/replay", json={})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(worker.call_args.args[0][-1], "5")
                self.assertEqual(client.get("/api/health").json(), {"status": "ok"})
                self.assertIn("Replay Last X", client.get("/").text)
                (media / "fresh.jpg").write_bytes(b"image")
                static = next(route.app for route in preview_server.app.routes
                              if getattr(route, "path", None) == "/preview-media")
                with patch.object(static, "directory", str(media)), \
                        patch.object(static, "all_directories", [str(media)]):
                    self.assertEqual(client.get("/preview-media/fresh.jpg").content, b"image")

    def test_worker_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            process = MagicMock()
            process.returncode = 1
            process.communicate.return_value = ("", "")
            with patch.object(preview_server, "MEDIA_DIRECTORY", Path(directory)), \
                    patch.object(preview_server.subprocess, "Popen", return_value=process):
                response = TestClient(preview_server.app).post("/api/replay", json={})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["detail"], "Replay failed: worker exited unexpectedly")

    def test_shutdown_stops_polling_process_group(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = MagicMock()
            worker.pid = 54321
            worker.poll.return_value = None
            with patch.object(preview_server, "MEDIA_DIRECTORY", Path(directory)), \
                    patch.object(preview_server.subprocess, "Popen") as start, \
                    patch.object(preview_server.os, "killpg", create=True) as kill, \
                    patch.object(preview_server, "active_worker", worker):
                process = start.return_value
                process.pid = 12345
                process.poll.return_value = None
                with TestClient(preview_server.app) as client:
                    self.assertEqual(client.get("/api/health").status_code, 200)
                self.assertEqual(kill.call_args_list, [
                    call(54321, preview_server.signal.SIGTERM),
                    call(12345, preview_server.signal.SIGTERM),
                ])
                process.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
