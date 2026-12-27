import os
import shutil
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import requests

from main.link_card import fetch_link_card
from settings import auth, settings


class PreviewCollector:
    def __init__(self, media_directory="/tmp/preview_media", link_cards=None):
        self.media_directory = Path(media_directory)
        self.media_directory.mkdir(parents=True, exist_ok=True)
        self.items = []
        self.link_cards = dict(link_cards or {})

    def link_card(self, url):
        if url not in self.link_cards:
            self.link_cards[url] = fetch_link_card(url)
        return self.link_cards[url]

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
        embed = item["post"].info.get("embed") or {}
        external = embed.get("external") or {} if isinstance(embed, dict) else {}
        author = item["post"].info.get("preview_author") or {}
        configured_handles = {
            "bluesky": getattr(auth, "BSKY_HANDLE", ""),
            "mastodon": getattr(auth, "MASTODON_HANDLE", ""),
            "tumblr": getattr(auth, "TUMBLR_BLOG_NAME", ""),
        }
        handle = (raw.get("handle") or raw.get("username") or
                  getattr(auth, f"PREVIEW_{platform.upper()}_HANDLE", "") or
                  configured_handles.get(platform) or "")
        if platform == "mastodon" and handle and "@" not in handle.lstrip("@"):
            instance = getattr(auth, "MASTODON_INSTANCE", "")
            host = urlsplit(instance if "://" in instance else "//" + instance).hostname
            if host:
                handle = handle.lstrip("@") + "@" + host
        self.items.append({
            "platform": platform,
            "source": settings.input_source,
            "source_id": str(item["id"]),
            "text": text,
            "url": url,
            "media": media,
            "raw": raw,
            "created_at": created_at.isoformat(),
            "link_candidate": external.get("uri"),
            "link_card": self.link_cards.get(url),
            "link_card_fetched": url in self.link_cards,
            "topic_tag": raw.get("topic_tag"),
            "tags": raw.get("tags") if isinstance(raw.get("tags"), list) else [],
            "handle": handle,
            "display_name": raw.get("display_name") or os.environ.get(
                f"PREVIEW_{platform.upper()}_DISPLAY_NAME", "") or author.get("display_name") or handle,
            "avatar": os.environ.get(f"PREVIEW_{platform.upper()}_AVATAR", "") or author.get("avatar") or "",
        })
