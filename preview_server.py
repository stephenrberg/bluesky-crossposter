import json
import logging
import os
import signal
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel


ROOT = Path(__file__).resolve().parent
MEDIA_DIRECTORY = Path("/tmp/preview_media")
replay_lock = threading.Lock()
worker_lock = threading.Lock()
shutdown_event = threading.Event()
active_worker = None
logger = logging.getLogger("uvicorn.error")


def stop_process_group(process):
    if process.poll() is not None:
        return
    try:
        if hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
    except ProcessLookupError:
        pass


def prepare_media_directory():
    if MEDIA_DIRECTORY.is_symlink():
        raise RuntimeError("Preview media directory must not be a symlink")
    MEDIA_DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    if hasattr(os, "geteuid") and MEDIA_DIRECTORY.stat().st_uid != os.geteuid():
        raise RuntimeError("Preview media directory is owned by another user")


@asynccontextmanager
async def lifespan(app):
    prepare_media_directory()
    shutdown_event.clear()
    stop = threading.Event()

    def poll():
        process = subprocess.Popen(
            ["sh", str(ROOT / "run.sh"), "--poll"],
            cwd=ROOT,
            start_new_session=True,
        )
        while process.poll() is None:
            if stop.wait(1):
                stop_process_group(process)
                process.wait()
                return
        if not stop.is_set():
            logger.error("Crossposter polling loop exited with status %s", process.returncode)

    thread = threading.Thread(target=poll, name="crossposter-poll", daemon=True)
    thread.start()
    yield
    with worker_lock:
        shutdown_event.set()
        if active_worker is not None:
            stop_process_group(active_worker)
    stop.set()
    thread.join(timeout=10)
    if thread.is_alive():
        logger.error("Crossposter polling loop did not stop within 10 seconds")


app = FastAPI(lifespan=lifespan)
app.mount("/preview-media", StaticFiles(directory=MEDIA_DIRECTORY, check_dir=False), name="preview-media")


class ReplayRequest(BaseModel):
    count: int = 5


@app.get("/")
def dashboard():
    return FileResponse(ROOT / "preview.html")


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/replay")
def replay(request: ReplayRequest):
    global active_worker
    count = max(1, min(50, request.count))
    with replay_lock:
        if shutdown_event.is_set():
            raise HTTPException(status_code=503, detail="Preview server is shutting down")
        prepare_media_directory()
        for path in MEDIA_DIRECTORY.iterdir():
            if path.is_file() or path.is_symlink():
                path.unlink()
            else:
                raise HTTPException(status_code=500, detail="Unexpected directory in preview media")
        with worker_lock:
            if shutdown_event.is_set():
                raise HTTPException(status_code=503, detail="Preview server is shutting down")
            process = subprocess.Popen(
                [sys.executable, str(ROOT / "preview_worker.py"), str(count)],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, start_new_session=os.name != "nt",
            )
            active_worker = process
        try:
            try:
                stdout, stderr = process.communicate(timeout=300)
            except subprocess.TimeoutExpired as exc:
                stop_process_group(process)
                process.communicate()
                logger.error("Replay worker timed out")
                raise HTTPException(status_code=500, detail="Replay timed out") from exc
        finally:
            with worker_lock:
                active_worker = None
        if process.returncode != 0:
            _, marker, error = stderr.rpartition("\n__PREVIEW_ERROR__")
            try:
                description = json.loads(error) if marker else "worker exited unexpectedly"
            except json.JSONDecodeError:
                description = "worker returned an invalid error"
            logger.error("Replay worker failed: %s", description)
            raise HTTPException(status_code=500, detail=f"Replay failed: {description}")
        marker = "\n__PREVIEW_RESULT__"
        _, found, data = stdout.rpartition(marker)
        if not found:
            logger.error("Replay worker did not return a result")
            raise HTTPException(status_code=500, detail="Replay worker returned no result")
        try:
            return json.loads(data)
        except json.JSONDecodeError as exc:
            logger.error("Replay worker returned invalid JSON")
            raise HTTPException(status_code=500, detail="Replay worker returned invalid JSON") from exc


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PREVIEW_PORT", "8099")),
                timeout_graceful_shutdown=5)
