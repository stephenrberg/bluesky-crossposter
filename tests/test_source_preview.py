import importlib.util
import sys
import types
import unittest
from copy import copy
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SourcePreviewTests(unittest.TestCase):
    def test_bluesky_paginates_without_checking_seen_ids(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings.mentions = "skip"
        settings_package.settings = settings
        auth = types.ModuleType("settings.auth")
        auth.BSKY_HANDLE = "me.example"
        paths = types.ModuleType("settings.paths")
        functions = types.ModuleType("main.functions")
        functions.logger = MagicMock()
        db_module = types.ModuleType("main.db")
        db_module.database = MagicMock()
        post_module = types.ModuleType("main.post")
        post_module.Post = lambda info: types.SimpleNamespace(info=info)
        mentions = types.ModuleType("main.mentions")
        connections = types.ModuleType("main.connections")
        client = MagicMock()
        connections.bsky_connect = MagicMock(return_value=client)

        def status(author, cid, created_at):
            record = types.SimpleNamespace(created_at=created_at, text=cid, reply=None,
                                           facets=None, embed=None, langs=["en"])
            post = types.SimpleNamespace(cid=cid, uri="at://example/" + cid,
                                         author=types.SimpleNamespace(handle=author, did="did:example:me",
                                                                      display_name="Example", avatar="https://example.com/avatar.jpg"),
                                         record=record, embed=None, threadgate=None)
            return types.SimpleNamespace(post=post, reason=None)

        client.app.bsky.feed.get_author_feed.side_effect = [
            types.SimpleNamespace(feed=[status("other", "other", "2026-01-01T12:00:00.000Z"),
                                        status("me.example", "new", "2026-01-01T11:00:00.000Z")],
                                  cursor="next"),
            types.SimpleNamespace(feed=[status("me.example", "old", "2026-01-01T10:00:00.000Z")],
                                  cursor=None),
        ]
        modules = {
            "settings": settings_package, "settings.settings": settings, "settings.auth": auth,
            "settings.paths": paths, "main.functions": functions, "main.db": db_module,
            "main.post": post_module, "main.mentions": mentions, "main.connections": connections,
        }
        with patch.dict(sys.modules, modules):
            bluesky = load_module("test_preview_source_bluesky", "input/bluesky.py")
            posts = bluesky.get_posts(dry_run=True, count=2)

        self.assertEqual(list(posts), ["old", "new"])
        self.assertEqual(posts["new"].info["preview_author"], {
            "handle": "me.example", "display_name": "Example", "avatar": "https://example.com/avatar.jpg",
        })
        connections.bsky_connect.assert_called_once_with(dry_run=True)
        self.assertEqual(client.app.bsky.feed.get_author_feed.call_count, 2)
        db_module.database.posted.assert_not_called()
        db_module.database.not_posted.assert_not_called()
        db_module.database.get_post_time_limit.assert_not_called()

    def test_mastodon_preview_parses_mentions_after_text(self):
        settings_package = types.ModuleType("settings")
        settings_package.__path__ = []
        settings = types.ModuleType("settings.settings")
        settings.mentions = "ignore"
        settings.mastodon_mentions = "account"
        settings_package.settings = settings
        functions = types.ModuleType("main.functions")
        functions.logger = MagicMock()
        functions.extract_urls = lambda text: []
        functions.clean_html = lambda text: text
        db_module = types.ModuleType("main.db")
        db_module.database = MagicMock()
        post_module = types.ModuleType("main.post")
        post_module.Post = lambda info: types.SimpleNamespace(info=info)
        connections = types.ModuleType("main.connections")
        client = MagicMock()
        client.me.return_value = {"id": 1}
        client.account_statuses.return_value = [types.SimpleNamespace(
            id=5, in_reply_to_account_id=None, reblog=None,
            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            mentions=[types.SimpleNamespace(username="alice", acct="alice@example.com")],
            content="Hello @alice", tags=[], media_attachments=[],
            in_reply_to_id=None, visibility="public", language="en",
        )]
        connections.mastodon_connect = MagicMock(return_value=client)
        modules = {
            "settings": settings_package, "settings.settings": settings,
            "main.functions": functions, "main.db": db_module,
            "main.post": post_module, "main.connections": connections,
        }
        with patch.dict(sys.modules, modules):
            mastodon = load_module("test_preview_source_mastodon", "input/mastodon.py")
            posts = mastodon.get_posts(dry_run=True, count=7)

        self.assertEqual(posts["5"].info["text"], "Hello @alice@example.com")
        client.account_statuses.assert_called_once_with(1, limit=7)
        db_module.database.posted.assert_not_called()
        db_module.database.get_post_time_limit.assert_not_called()

        class Page(list):
            def __init__(self, values, next_page):
                super().__init__(values)
                self._pagination_next = next_page

        template = client.account_statuses.return_value[0]
        statuses = [copy(template) for _ in range(50)]
        for index, status in enumerate(statuses):
            status.id = index
        client.account_statuses.return_value = Page(statuses[:40], {"max_id": 39})
        client.fetch_next.return_value = Page(statuses[40:], None)
        with patch.dict(sys.modules, modules):
            posts = mastodon.get_posts(dry_run=True, count=50)
        self.assertEqual(len(posts), 50)
        client.account_statuses.assert_called_with(1, limit=40)
        client.fetch_next.assert_called_once()


if __name__ == "__main__":
    unittest.main()
