import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from main.link_card import fetch_link_card, item_link_url


class LinkCardTests(unittest.TestCase):
    def setUp(self):
        fetch_link_card.cache_clear()
        self.addCleanup(fetch_link_card.cache_clear)

    def test_open_graph_relative_image_and_html_fallback(self):
        html = (b'<title>Fallback</title><meta name="description" content="Plain">'
                b'<meta property="og:title" content="Example &amp; More">'
                b'<meta property="og:description" content="OG text">'
                b'<meta property="og:site_name" content="Example">'
                b'<meta property="og:image" content="/cover.jpg">')
        with patch("main.link_card._read_page", return_value=(200, "text/html", html)):
            self.assertEqual(fetch_link_card("https://example.com/a"), {
                "url": "https://example.com/a", "domain": "example.com",
                "title": "Example & More", "description": "OG text",
                "site_name": "Example", "image": "https://example.com/cover.jpg",
            })
        fetch_link_card.cache_clear()
        with patch("main.link_card._read_page", return_value=(200, "text/html", html[:77])):
            card = fetch_link_card("https://example.com/a")
            self.assertEqual(card["title"], "Fallback")
            self.assertEqual(card["description"], "Plain")

    def test_failures_empty_pages_and_bad_schemes_return_none(self):
        with patch("main.link_card._read_page", side_effect=socket.timeout("timeout")) as fetch:
            self.assertIsNone(fetch_link_card("https://example.com/"))
            self.assertIsNone(fetch_link_card("https://example.com/"))
            fetch.assert_called_once()
        with patch("main.link_card._read_page", return_value=(200, "text/html", b"<p>No metadata</p>")):
            self.assertIsNone(fetch_link_card("https://example.org/"))
        self.assertIsNone(fetch_link_card("http://user:pass@example.org/"))

    def test_rejects_private_addresses_and_redirects(self):
        private = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))]
        with patch("main.link_card.socket.getaddrinfo", return_value=private), \
                patch("main.link_card.socket.create_connection") as connect:
            self.assertIsNone(fetch_link_card("http://localhost/"))
            connect.assert_not_called()
        with patch("main.link_card._read_page", return_value=(302, "file:///secret", b"")) as read:
            self.assertIsNone(fetch_link_card("https://example.com/redirect"))
            read.assert_called_once()

    def test_discovers_embeds_and_text_without_trailing_punctuation(self):
        self.assertEqual(item_link_url({"raw": {"embed": {"external": {"uri": "https://example.com/a"}}}}),
                         "https://example.com/a")
        self.assertEqual(item_link_url({"text": "Read https://example.com/a, please"}),
                         "https://example.com/a")
        self.assertEqual(item_link_url({"text": "Read more", "raw": {
            "facets": [{"features": [{"uri": "https://example.com/facet"}]}]}}),
            "https://example.com/facet")

    def test_reads_real_http_response_with_pinned_address_and_charset(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=iso-8859-1")
                self.end_headers()
                self.wfile.write(b"<title>caf\xe9</title>")

            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def connect_local(address, timeout, source_address):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect(("127.0.0.1", server.server_port))
            return sock

        public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", server.server_port))]
        with patch("main.link_card.socket.getaddrinfo", return_value=public), \
                patch("main.link_card.socket.create_connection", side_effect=connect_local):
            self.assertEqual(fetch_link_card(f"http://example.com:{server.server_port}/")["title"], "café")


if __name__ == "__main__":
    unittest.main()
