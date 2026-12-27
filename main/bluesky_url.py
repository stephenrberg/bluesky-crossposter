import re
from urllib.parse import urlsplit

DID_PATTERN = re.compile(r"did:[a-z]+:[A-Za-z0-9._:%-]+")
HANDLE_PATTERN = re.compile(r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z][A-Za-z0-9-]{0,61}[A-Za-z]")
RKEY_PATTERN = re.compile(r"[A-Za-z0-9._~:-]{1,512}")
POST_COLLECTION = "app.bsky.feed.post"
INVALID_URL_DETAIL = ("Expected a URL like https://bsky.app/profile/<handle-or-did>/post/<rkey> "
                      "or an at://<did-or-handle>/app.bsky.feed.post/<rkey> URI.")


class PreviewRequestError(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def parse_post_url(value):
    """Return the (actor, rkey) pair identifying a Bluesky post from a bsky.app URL or at:// URI."""
    value = value.strip()
    if value.startswith("at://"):
        parts = value[len("at://"):].split("/")
        if len(parts) != 3 or parts[1] != POST_COLLECTION:
            raise PreviewRequestError(400, INVALID_URL_DETAIL)
        actor, rkey = parts[0], parts[2]
    else:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or parsed.hostname not in ("bsky.app", "www.bsky.app"):
            raise PreviewRequestError(400, INVALID_URL_DETAIL)
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) != 4 or parts[0] != "profile" or parts[2] != "post":
            raise PreviewRequestError(400, INVALID_URL_DETAIL)
        actor, rkey = parts[1], parts[3]
    if not (DID_PATTERN.fullmatch(actor) or HANDLE_PATTERN.fullmatch(actor)) or not RKEY_PATTERN.fullmatch(rkey):
        raise PreviewRequestError(400, INVALID_URL_DETAIL)
    return actor, rkey
