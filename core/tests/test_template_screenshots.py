import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from django.test import SimpleTestCase
from PIL import Image

from scripts import template_screenshots as screenshots


def write_capture(directory, statuses):
    pages = {slug: {"url": "/", "status": status} for slug, status in statuses.items()}
    (directory / "pages.json").write_text(json.dumps(pages), encoding="utf-8")
    for slug in pages:
        with Image.new("RGB", (4, 4)) as image:
            image.save(directory / f"{slug}.png")
        (directory / f"{slug}.txt").write_text("Fixture text", encoding="utf-8")


class TemplateScreenshotTests(SimpleTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)

    def test_startup_failure_reports_the_runserver_log_path_and_tail(self):
        log_path = self.out / "server.log"
        log_path.write_text("Booting\nPort already in use\n", encoding="utf-8")
        server = mock.Mock()
        server.poll.return_value = 1

        with (
            mock.patch.object(screenshots.socket, "create_connection") as connect,
            self.assertRaises(SystemExit) as error,
        ):
            screenshots._wait_for_port(server, 12345, log_path)

        self.assertIn(str(log_path), str(error.exception))
        self.assertIn("Port already in use", str(error.exception))
        connect.assert_not_called()

    def test_startup_banner_without_a_successful_bind_times_out(self):
        log_path = self.out / "server.log"
        log_path.write_text(
            "Starting ASGI/Daphne development server at http://127.0.0.1:12345/\n",
            encoding="utf-8",
        )
        server = mock.Mock()
        server.poll.return_value = None

        with self.assertRaisesRegex(SystemExit, "did not listen"):
            screenshots._wait_for_port(server, 12345, log_path, timeout=0.01)

    def test_successful_bind_from_this_process_means_capture_can_start(self):
        log_path = self.out / "server.log"
        log_path.write_text(
            "[INFO] daphne.server - Listening on TCP address 127.0.0.1:12345\n", encoding="utf-8"
        )
        server = mock.Mock()
        server.poll.return_value = None

        screenshots._wait_for_port(server, 12345, log_path, timeout=1)

    def test_capture_refuses_a_nonempty_directory_before_preparing_fixtures(self):
        existing = self.out / "old.png"
        existing.write_bytes(b"previous capture")

        with (
            mock.patch.dict(os.environ),
            mock.patch.object(screenshots, "sync_playwright"),
            mock.patch.object(screenshots, "seed_pages") as seed,
            self.assertRaisesRegex(SystemExit, "empty directory"),
        ):
            screenshots.capture(self.out)

        seed.assert_not_called()
        self.assertEqual(existing.read_bytes(), b"previous capture")

    def test_compare_reports_unchanged_failures_and_uses_the_index_for_missing_pages(self):
        before, after = self.out / "before", self.out / "after"
        before.mkdir()
        after.mkdir()
        write_capture(
            before,
            {"scene--storyteller": None, "broken--player": 500, "old--storyteller": 200},
        )
        write_capture(after, {"scene--storyteller": None, "broken--player": 500})
        (after / "old--storyteller.png").write_bytes(b"abandoned screenshot")

        report = screenshots.compare(before, after)

        self.assertEqual(report["status"], [])
        self.assertEqual(
            report["failed"],
            ["broken--player: 500 -> 500", "scene--storyteller: None -> None"],
        )
        self.assertEqual(report["missing"], ["old--storyteller"])

    def test_compare_pairs_a_legacy_capture_with_the_storyteller_persona(self):
        before, after = self.out / "before", self.out / "after"
        before.mkdir()
        after.mkdir()
        write_capture(before, {"scene": 200})
        write_capture(after, {"scene--storyteller": 200, "scene--anonymous": 404})

        report = screenshots.compare(before, after)

        self.assertEqual(report["missing"], [])
        self.assertEqual(report["added"], ["scene--anonymous"])
        self.assertEqual(report["failed"], ["scene--anonymous: missing -> 404"])
        self.assertEqual(report["pixels"], [])
        self.assertEqual(report["text"], [])
