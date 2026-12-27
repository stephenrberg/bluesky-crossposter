import json
import logging
import os
import signal
import subprocess
import sys
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from main.bluesky_url import PreviewRequestError, parse_post_url
from main.link_card import fetch_link_card, item_link_url


ROOT = Path(__file__).resolve().parent
MEDIA_DIRECTORY = Path("/tmp/preview_media")
preview_lock = threading.Lock()
worker_lock = threading.Lock()
shutdown_event = threading.Event()
active_worker = None
link_card_cache = OrderedDict()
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


PREVIEW_PLATFORMS = Literal["all", "threads", "instagram", "x", "twitter", "mastodon", "tumblr", "bluesky"]
# "x" is accepted as an alias for the "twitter" output.
PLATFORM_ALIASES = {"x": "twitter"}


class PreviewUrlRequest(BaseModel):
    url: str
    platform: PREVIEW_PLATFORMS = "all"
    platforms: list[PREVIEW_PLATFORMS] | None = Field(default=None, min_length=1)


@app.get("/")
def dashboard():
    return FileResponse(ROOT / "preview.html")


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/replay")
def replay(request: ReplayRequest):
    count = max(1, min(50, request.count))
    return run_preview_worker([str(count)], "Replay")


@app.post("/api/preview-url")
def preview_url(request: PreviewUrlRequest):
    try:
        parse_post_url(request.url)
    except PreviewRequestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    selected = request.platforms if request.platforms is not None else [request.platform]
    platforms = ["all"] if "all" in selected else list(dict.fromkeys(
        PLATFORM_ALIASES.get(platform, platform) for platform in selected
    ))
    arguments = ["--url", request.url.strip()]
    for platform in platforms:
        arguments.extend(["--platform", platform])
    return run_preview_worker(arguments, "Preview")


def run_preview_worker(arguments, label):
    global active_worker
    with preview_lock:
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
                [sys.executable, str(ROOT / "preview_worker.py"), *arguments],
                cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, start_new_session=os.name != "nt",
            )
            active_worker = process
        try:
            try:
                stdout, stderr = process.communicate(input=json.dumps(link_card_cache), timeout=300)
            except subprocess.TimeoutExpired as exc:
                stop_process_group(process)
                process.communicate()
                logger.error("%s worker timed out", label)
                raise HTTPException(status_code=500, detail=f"{label} timed out") from exc
        finally:
            with worker_lock:
                active_worker = None
        if process.returncode != 0:
            _, marker, error = stderr.rpartition("\n__PREVIEW_ERROR__")
            try:
                failure = json.loads(error) if marker else "worker exited unexpectedly"
            except json.JSONDecodeError:
                failure = "worker returned an invalid error"
            if isinstance(failure, dict):
                raise HTTPException(status_code=failure["status"], detail=failure["detail"])
            logger.error("%s worker failed: %s", label, failure)
            raise HTTPException(status_code=500, detail=f"{label} failed: {failure}")
        marker = "\n__PREVIEW_RESULT__"
        _, found, data = stdout.rpartition(marker)
        if not found:
            logger.error("%s worker did not return a result", label)
            raise HTTPException(status_code=500, detail=f"{label} worker returned no result")
        try:
            items = json.loads(data)
        except json.JSONDecodeError as exc:
            logger.error("%s worker returned invalid JSON", label)
            raise HTTPException(status_code=500, detail=f"{label} worker returned invalid JSON") from exc
        for item in items:
            url = item_link_url(item)
            prefetched = item.pop("link_card_fetched", False)
            if url and prefetched:
                link_card_cache[url] = item.get("link_card")
        urls = {url for item in items if (url := item_link_url(item)) and url not in link_card_cache}
        with ThreadPoolExecutor(max_workers=8) as executor:
            for url, card in zip(urls, executor.map(fetch_link_card, urls)):
                link_card_cache[url] = card
        for item in items:
            url = item_link_url(item)
            item["link_card"] = link_card_cache.get(url)
            if url in link_card_cache:
                link_card_cache.move_to_end(url)
            item.pop("link_candidate", None)
        while len(link_card_cache) > 512:
            link_card_cache.popitem(last=False)
        return items


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PREVIEW_PORT", "8099")),
                timeout_graceful_shutdown=5)
