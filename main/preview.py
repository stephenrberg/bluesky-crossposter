import shutil
from pathlib import Path
from uuid import uuid4

import requests

from settings import settings


class PreviewCollector:
    def __init__(self, media_directory="/tmp/preview_media"):
        self.media_directory = Path(media_directory)
        self.media_directory.mkdir(parents=True, exist_ok=True)
        self.items = []

    def copy_media(self, filename):
        source = Path(filename)
        destination = self.media_directory / (uuid4().hex + source.suffix.lower())
        shutil.copyfile(source, destination)
        return "/preview-media/" + destination.name

    def download_media(self, url, suffix):
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        return self.write_media(response.content, suffix)

    def write_media(self, content, suffix):
        destination = self.media_directory / (uuid4().hex + suffix)
        destination.write_bytes(content)
        return "/preview-media/" + destination.name

    def add(self, platform, item, text, url, media, raw):
        created_at = item["post"].info["created_at"]
        if not url:
            url = next((candidate for candidate in item["post"].info.get("urls", []) if candidate in text), None)
        self.items.append({
            "platform": platform,
            "source": settings.input_source,
            "source_id": str(item["id"]),
            "text": text,
            "url": url,
            "media": media,
            "raw": raw,
            "created_at": created_at.isoformat(),
        })
