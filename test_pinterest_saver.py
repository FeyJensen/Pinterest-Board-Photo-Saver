import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch

from pinterest_saver import PinterestClient, download_board, image_extension, parse_board_url, photo_urls


JPEG = b"\xff\xd8\xffexample"


def pin(pin_id, url="https://i.pinimg.com/236x/ab/cd/image.jpg", **extra):
    return {"id": str(pin_id), "images": {"236x": {"url": url, "width": 236, "height": 200}}, **extra}


class FakeClient:
    def __init__(self, pins, total, pages=(), error=None):
        self.data = {"pins": pins, "board": {"id": "123", "pin_count": total}}
        self.pages = pages
        self.error = error
        self.requests = []

    def widget(self, username, slug):
        return self.data

    def feed(self, board_id, path):
        yield from self.pages
        if self.error:
            raise self.error

    def get(self, url, headers=None):
        self.requests.append(url)
        if "/originals/" in url:
            raise HTTPError(url, 404, "not found", {}, None)
        return JPEG


class SaverTests(unittest.TestCase):
    def test_macos_uses_system_certificates_when_python_has_no_defaults(self):
        paths = SimpleNamespace(cafile=None, capath=None)
        with patch("pinterest_saver.sys.platform", "darwin"), \
             patch("pinterest_saver.ssl.get_default_verify_paths", return_value=paths), \
             patch.dict("pinterest_saver.os.environ", {}, clear=True), \
             patch("pinterest_saver.Path.is_file", return_value=True), \
             patch("pinterest_saver.ssl.create_default_context") as context:
            PinterestClient()
            context.assert_called_once_with(cafile="/etc/ssl/cert.pem")

    def test_macos_preserves_explicit_certificate_configuration(self):
        paths = SimpleNamespace(cafile=None, capath=None)
        with patch("pinterest_saver.sys.platform", "darwin"), \
             patch("pinterest_saver.ssl.get_default_verify_paths", return_value=paths), \
             patch.dict("pinterest_saver.os.environ", {"SSL_CERT_FILE": "/custom/cert.pem"}, clear=True), \
             patch("pinterest_saver.ssl.create_default_context") as context:
            PinterestClient()
            context.assert_not_called()

    def test_validate_board_url(self):
        self.assertEqual(parse_board_url("https://www.pinterest.com/user/my-board/?foo=1"), ("user", "my-board"))
        self.assertEqual(
            parse_board_url("https://it.pinterest.com/emilyfostercreative/lady-weddings-internal-tuscany/"),
            ("emilyfostercreative", "lady-weddings-internal-tuscany"))
        for url in ("https://pinterest.com.evil.com/user/board", "https://it.pinterest.com.evil.com/user/board",
                    "https://evil.it.pinterest.com/user/board", "https://abc.pinterest.com/user/board",
                    "https://user@it.pinterest.com/user/board", "https://it.pinterest.com:443/user/board",
                    "http://it.pinterest.com/user/board", "https://pinterest.com/pin/123/",
                    "https://pinterest.com/user/board/section", "https://pinterest.com/user/%2fetc/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                parse_board_url(url)

    def test_download_from_regional_board_url(self):
        client = FakeClient([pin(1)], 1)
        with tempfile.TemporaryDirectory() as folder, patch.object(client, "widget", wraps=client.widget) as widget:
            result = download_board(
                "https://it.pinterest.com/emilyfostercreative/lady-weddings-internal-tuscany/",
                folder, lambda _: None, client)
            self.assertEqual(result, (1, 0, 0, []))
            widget.assert_called_once_with("emilyfostercreative", "lady-weddings-internal-tuscany")
            self.assertEqual((Path(folder) / "pinterest-1.jpg").read_bytes(), JPEG)

    def test_download_paginated_and_skip_existing(self):
        client = FakeClient([pin(1)], 2, pages=[[pin(1), pin(2)]])
        with tempfile.TemporaryDirectory() as folder:
            result = download_board("https://www.pinterest.com/user/board/", folder, lambda _: None, client)
            self.assertEqual(result, (2, 0, 0, []))
            self.assertEqual((Path(folder) / "pinterest-1.jpg").read_bytes(), JPEG)
            self.assertEqual((Path(folder) / "pinterest-2.jpg").read_bytes(), JPEG)
            self.assertEqual(len(client.requests), 4)
            result = download_board("https://www.pinterest.com/user/board/", folder, lambda _: None, client)
            self.assertEqual(result, (0, 2, 0, []))
            self.assertEqual(len(client.requests), 4)

    def test_incomplete_feed_is_reported_but_preview_is_saved(self):
        client = FakeClient([pin(1)], 4, pages=[[pin(2)]], error=ValueError("blocked"))
        with tempfile.TemporaryDirectory() as folder:
            saved, skipped, failed, warnings = download_board(
                "https://www.pinterest.com/user/board/", folder, lambda _: None, client)
            self.assertEqual((saved, skipped, failed), (2, 0, 0))
            self.assertTrue(any("blocked" in warning for warning in warnings))
            self.assertTrue(any("2 of 4" in warning for warning in warnings))

    def test_forbidden_original_uses_preview_and_existing_images_are_skipped(self):
        client = FakeClient([pin(1)], 1)

        def get(url, headers=None):
            client.requests.append(url)
            if "/originals/" in url:
                raise HTTPError(url, 403, "Forbidden", {}, None)
            return JPEG

        client.get = get
        with tempfile.TemporaryDirectory() as folder:
            result = download_board("https://www.pinterest.com/user/board/", folder, lambda _: None, client)
            self.assertEqual(result, (1, 0, 0, []))
            self.assertEqual((Path(folder) / "pinterest-1.jpg").read_bytes(), JPEG)
            self.assertEqual(len(client.requests), 2)
            result = download_board("https://www.pinterest.com/user/board/", folder, lambda _: None, client)
            self.assertEqual(result, (0, 1, 0, []))
            self.assertEqual(len(client.requests), 2)

    def test_forbidden_preview_is_reported_as_failure(self):
        client = FakeClient([pin(1)], 1)

        def get(url, headers=None):
            raise HTTPError(url, 403, "Forbidden", {}, None)

        client.get = get
        messages = []
        with tempfile.TemporaryDirectory() as folder:
            result = download_board("https://www.pinterest.com/user/board/", folder, messages.append, client)
            self.assertEqual(result[:3], (0, 0, 1))
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertTrue(any("403" in message for message in messages))

    def test_untrusted_or_invalid_images_are_not_saved(self):
        client = FakeClient([pin(1, "https://evil.example/x.jpg"), pin(2)], 2)
        client.get = lambda *args: b"<html>not an image</html>"
        with tempfile.TemporaryDirectory() as folder:
            result = download_board("https://www.pinterest.com/user/board/", folder, lambda _: None, client)
            self.assertEqual(result[:3], (0, 0, 2))
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertIsNone(image_extension(b"RIFFnotwebp!"))
        self.assertEqual(photo_urls(pin(3, "https://evil.example/img.jpg")), [])

    def test_video_and_story_covers_are_saved_or_reported_missing(self):
        client = FakeClient([
            pin(1, is_video=True),
            pin(2, story_pin_data={"id": "story"}),
            {"id": "3", "is_video": True, "images": {}},
        ], 3)
        messages = []
        with tempfile.TemporaryDirectory() as folder:
            result = download_board("https://www.pinterest.com/user/board/", folder, messages.append, client)
            self.assertEqual(result, (2, 0, 1, []))
            self.assertEqual((Path(folder) / "pinterest-1.jpg").read_bytes(), JPEG)
            self.assertEqual((Path(folder) / "pinterest-2.jpg").read_bytes(), JPEG)
            self.assertTrue(any("Pin 3: no usable photo URL" in message for message in messages))
            result = download_board("https://www.pinterest.com/user/board/", folder, messages.append, client)
            self.assertEqual(result, (0, 2, 1, []))

    def test_feed_follows_bookmarks_and_rejects_repeated_cursor(self):
        client = PinterestClient()
        responses = [
            {"resource_response": {"data": {"results": [pin(1)]}},
             "resource": {"options": {"bookmarks": ["next"]}}},
            {"resource_response": {"data": [pin(2)], "bookmark": "-end-"}},
        ]
        with patch.object(client, "get_json", side_effect=responses), patch("pinterest_saver.time.sleep"):
            self.assertEqual([len(page) for page in client.feed("123", "/user/board/")], [1, 1])
        responses = [{"resource_response": {"data": [], "bookmark": "same"}}] * 2
        with patch.object(client, "get_json", side_effect=responses), patch("pinterest_saver.time.sleep"):
            with self.assertRaisesRegex(ValueError, "repeated"):
                list(client.feed("123", "/user/board/"))


if __name__ == "__main__":
    unittest.main()
