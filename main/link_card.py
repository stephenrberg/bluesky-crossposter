"""Fetch bounded, public-web-only metadata for dashboard link cards."""

import http.client
import ipaddress
import logging
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from functools import lru_cache
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit


logger = logging.getLogger("uvicorn.error")
URL_PATTERN = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
MAX_BYTES = 512 * 1024
TIMEOUT = 4
resolver = ThreadPoolExecutor(max_workers=8, thread_name_prefix="link-card-dns")


def valid_url(value):
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            return False
        return parts.port is None or 1 <= parts.port <= 65535
    except (ValueError, TypeError):
        return False


class MetadataParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.metadata = {}
        self.in_title = False
        self.title = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag.lower() == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            content = (attrs.get("content") or "").strip()
            if content and key not in self.metadata:
                self.metadata[key] = content
        elif tag.lower() == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data


def _read_page(url, deadline):
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("link card timed out")
    pending = resolver.submit(socket.getaddrinfo, parts.hostname, port, type=socket.SOCK_STREAM)
    try:
        addresses = pending.result(timeout=remaining)
    except TimeoutError:
        pending.cancel()
        raise
    if not addresses or any(not ipaddress.ip_address(info[4][0]).is_global for info in addresses):
        raise ValueError("non-public address")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("link card timed out")
    connection_type = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = connection_type(parts.hostname, port, timeout=remaining)
    address = addresses[0][4][0]
    # Pin the resolved address while keeping the original hostname for TLS and Host.
    connection._create_connection = lambda _address, timeout, source_address=None: socket.create_connection(
        (address, port), timeout, source_address)
    try:
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        connection.request("GET", path, headers={"User-Agent": "CrossposterPreview/1.0", "Accept": "text/html"})
        sock = connection.sock
        response = connection.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            return response.status, response.getheader("Location"), b""
        if response.status != 200 or "html" not in (response.getheader("Content-Type") or "").lower():
            return response.status, None, b""
        chunks = []
        size = 0
        while size < MAX_BYTES:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("link card timed out")
            sock.settimeout(remaining)
            chunk = response.read(min(16384, MAX_BYTES - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return response.status, response.getheader("Content-Type"), b"".join(chunks)
    finally:
        connection.close()


@lru_cache(maxsize=512)
def fetch_link_card(url):
    if not valid_url(url):
        return None
    original = url
    deadline = time.monotonic() + TIMEOUT
    try:
        for _ in range(4):
            status, header, body = _read_page(url, deadline)
            if status in (301, 302, 303, 307, 308) and header:
                url = urljoin(url, header)
                if not valid_url(url):
                    return None
                continue
            if not body:
                return None
            content_type = Message()
            content_type["content-type"] = header
            encoding = content_type.get_content_charset() or "utf-8"
            parser = MetadataParser()
            try:
                html = body.decode(encoding, errors="replace")
            except LookupError:
                html = body.decode("utf-8", errors="replace")
            parser.feed(html)
            meta = parser.metadata
            title = meta.get("og:title") or parser.title.strip()
            description = meta.get("og:description") or meta.get("description", "")
            site = meta.get("og:site_name", "")
            if not (title or description or site):
                return None
            result = {
                "url": original,
                "domain": urlsplit(original).hostname,
                "title": (title or site)[:1000],
                "description": description[:4000],
            }
            if site:
                result["site_name"] = site[:1000]
            image = urljoin(url, meta.get("og:image", ""))
            if meta.get("og:image") and valid_url(image):
                result["image"] = image
            return result
    except (OSError, ValueError, http.client.HTTPException) as exc:
        logger.debug("Link card fetch failed for %s: %s", urlsplit(original).hostname, exc)
    return None


def item_link_url(item):
    raw = item.get("raw") or {}
    embed = raw.get("embed") or {}
    external = embed.get("external") or {} if isinstance(embed, dict) else {}
    candidates = [item.get("url"), item.get("link_candidate"), raw.get("embed_url"),
                  raw.get("url"), external.get("uri")]
    for facet in raw.get("facets") or []:
        for feature in facet.get("features") or []:
            if feature.get("uri"):
                candidates.append(feature["uri"])
    match = URL_PATTERN.search(item.get("text") or "")
    if match:
        candidates.append(match.group().rstrip(".,!?;:)]}"))
    return next((value for value in candidates if isinstance(value, str) and valid_url(value)), None)
