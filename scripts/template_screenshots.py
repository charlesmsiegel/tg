"""Before/after template screenshots: python scripts/template_screenshots.py <command>.

Commands:

* ``capture OUT_DIR`` requires an empty directory or a new path. It seeds a
  throwaway SQLite database, starts the development server and saves a full-page
  PNG, HTML and visible text of each fixture page for the storyteller, player
  and anonymous visitor at 1280 by 900. Files and ``pages.json`` use
  ``<slug>--<persona>`` keys. ``server.log`` contains the development server's
  stdout and stderr. Startup errors show its path and tail.
* ``compare BEFORE_DIR AFTER_DIR`` pairs capture keys from ``pages.json`` and
  reports missing pages, unsuccessful HTTP statuses in either capture, status
  changes, pixel diffs in ``AFTER_DIR/_diff`` and changes to visible text.
  Older captures with bare slugs pair with the storyteller persona.

Typical use: ``capture /tmp/before`` on the base commit, ``capture /tmp/after``
on the branch, then ``compare /tmp/before /tmp/after``. Requires the optional
``playwright`` Python package (``pip install playwright``) and a Chromium build
(``PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers`` in the cloud container). Set
``TG_BROWSER_BINARY`` to use an existing Chromium or Chrome binary. Blocking
requests to other hosts keeps CDN availability from changing screenshots.
"""

import argparse
import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import django
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.core.management import call_command
from PIL import Image, ImageChops

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # optional: only ``capture`` needs a browser
    sync_playwright = None

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SETTINGS = "scripts.screenshot_settings"
PERSONAS = ("storyteller", "player", "anonymous")


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def seed_pages():
    django.setup()
    call_command("migrate", run_syncdb=True, verbosity=0, interactive=False)
    # Models can only load once Django is set up on the throwaway database.
    from core.tests.template_fixtures import fixture_pages, seed

    fixtures = seed()
    return fixture_pages(fixtures), fixtures


def _create_login_session(user):
    """Write a session to the fixture database and return its key."""
    # The session model can only load once ``seed_pages()`` has set Django up on
    # the throwaway database, so this import cannot sit at module scope.
    from django.contrib.sessions.backends.db import SessionStore

    session = SessionStore()
    session[SESSION_KEY] = str(user.pk)
    session[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
    session[HASH_SESSION_KEY] = user.get_session_auth_hash()
    session.save()
    return session.session_key


def _wait_for_port(server, port, log_path, *, timeout=20):
    # A TCP connection could reach a different process that claimed the port.
    # Daphne writes this message to this child's own log after its bind succeeds.
    ready = f"Listening on TCP address 127.0.0.1:{port}"
    deadline = time.monotonic() + timeout
    while server.poll() is None and (remaining := deadline - time.monotonic()) > 0:
        log_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if any(line.endswith(ready) for line in log_lines) and server.poll() is None:
            return
        time.sleep(min(0.2, remaining))
    code = server.poll()
    reason = f"exited with code {code}" if code is not None else f"did not listen within {timeout}s"
    tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-20:])
    raise SystemExit(f"runserver {reason}. Log: {log_path}\n{tail}")


def _stop_server(server):
    if server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()


def _capture_browser_pages(out, base, pages, sessions):
    results = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("TG_BROWSER_BINARY") or None)
        for persona in PERSONAS:
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            if persona in sessions:
                context.add_cookies(
                    [
                        {
                            "name": settings.SESSION_COOKIE_NAME,
                            "value": sessions[persona],
                            "url": base,
                        }
                    ]
                )
            context.route(re.compile(rf"^(?!{re.escape(base)}/)"), lambda route: route.abort())
            page = context.new_page()
            for slug, url in sorted(pages.items()):
                key = f"{slug}--{persona}"
                response = page.goto(base + url, wait_until="load")
                page.add_style_tag(content="*{animation:none!important;transition:none!important}")
                results[key] = {"url": url, "status": response.status if response else None}
                page.screenshot(path=str(out / f"{key}.png"), full_page=True)
                (out / f"{key}.html").write_text(page.content(), encoding="utf-8")
                (out / f"{key}.txt").write_text(page.inner_text("body"), encoding="utf-8")
            context.close()
        browser.close()
    return results


def capture(out_dir):
    if sync_playwright is None:
        raise SystemExit("capture needs the optional playwright package: pip install playwright")
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise SystemExit(f"capture requires an empty directory: {out}")
    if settings.configured:
        raise SystemExit("run capture as a standalone command to use a throwaway database")
    log_path = out / "server.log"
    try:
        log_path.touch(exist_ok=False)
    except FileExistsError:
        raise SystemExit(f"capture requires an empty directory: {out}") from None
    os.environ.update(
        TG_SCREENSHOT_DB=str(out / "fixtures.sqlite3"),
        DJANGO_SETTINGS_MODULE=SETTINGS,
        DJANGO_ENVIRONMENT="development",
    )
    # Daphne replaces the Windows event-loop policy during setup. The capture
    # controller needs its original subprocess support to launch Playwright.
    loop_policy = asyncio.get_event_loop_policy()
    try:
        pages, fixtures = seed_pages()
    finally:
        asyncio.set_event_loop_policy(loop_policy)
    (out / "skipped.json").write_text(
        json.dumps(fixtures.skipped, indent=2, sort_keys=True), encoding="utf-8"
    )
    sessions = {
        "storyteller": _create_login_session(fixtures.st),
        "player": _create_login_session(fixtures.player),
    }

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    with log_path.open("wb") as log:
        server = subprocess.Popen(
            [sys.executable, "-u", "manage.py", "runserver", f"127.0.0.1:{port}", "--noreload"],
            cwd=ROOT,
            env=dict(os.environ, PYTHONIOENCODING="utf-8"),
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            _wait_for_port(server, port, log_path)
            results = _capture_browser_pages(out, base, pages, sessions)
        finally:
            _stop_server(server)
    (out / "pages.json").write_text(json.dumps(results, indent=2, sort_keys=True), encoding="utf-8")
    bad = {k: v for k, v in results.items() if v["status"] != 200}
    print(f"Captured {len(results)} pages into {out}; non-200: {len(bad)}")
    for slug, info in sorted(bad.items()):
        print(f"  {info['status']} {slug} {info['url']}")


def _read_capture_index(directory):
    pages = json.loads((directory / "pages.json").read_text(encoding="utf-8"))
    suffixes = tuple(f"--{persona}" for persona in PERSONAS)
    index = {}
    for slug, page in pages.items():
        key = slug if slug.endswith(suffixes) else f"{slug}--storyteller"
        if key in index:
            raise ValueError(f"Duplicate capture key {key!r} in {directory / 'pages.json'}")
        index[key] = slug, page["status"]
    return index


def compare(before_dir, after_dir):
    before, after = Path(before_dir), Path(after_dir)
    b_pages = _read_capture_index(before)
    a_pages = _read_capture_index(after)
    diff_dir = after / "_diff"
    diff_dir.mkdir(exist_ok=True)
    report = {
        "missing": sorted(b_pages.keys() - a_pages.keys()),
        "added": sorted(a_pages.keys() - b_pages.keys()),
        "failed": [],
        "status": [],
        "pixels": [],
        "text": [],
    }
    for key in sorted(b_pages.keys() | a_pages.keys()):
        b_slug, b_status = b_pages.get(key, (None, "missing"))
        a_slug, a_status = a_pages.get(key, (None, "missing"))
        if (b_slug is not None and b_status != 200) or (a_slug is not None and a_status != 200):
            report["failed"].append(f"{key}: {b_status} -> {a_status}")
        if b_slug is None or a_slug is None:
            continue
        if b_status != a_status:
            report["status"].append(f"{key}: {b_status} -> {a_status}")
        with Image.open(before / f"{b_slug}.png") as before_image:
            img_a = before_image.convert("RGB")
        with Image.open(after / f"{a_slug}.png") as after_image:
            img_b = after_image.convert("RGB")
        if img_a.size != img_b.size:
            report["pixels"].append(f"{key}: size {img_a.size} -> {img_b.size}")
        else:
            box = ImageChops.difference(img_a, img_b).getbbox()
            if box:
                report["pixels"].append(f"{key}: region {box}")
                ImageChops.difference(img_a, img_b).save(diff_dir / f"{key}.png")
        # Legacy captures wrote text using the platform's default encoding.
        text_a = (
            (before / f"{b_slug}.txt")
            .read_text(encoding="utf-8" if b_slug == key else None)
            .split()
        )
        text_b = (
            (after / f"{a_slug}.txt").read_text(encoding="utf-8" if a_slug == key else None).split()
        )
        if text_a != text_b:
            report["text"].append(key)
    for key, rows in report.items():
        print(f"## {key}: {len(rows)}")
        for row in rows:
            print(f"  {row}")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    cap = sub.add_parser("capture")
    cap.add_argument("out_dir")
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("before_dir")
    cmp_.add_argument("after_dir")
    args = parser.parse_args(argv)
    if args.command == "capture":
        capture(args.out_dir)
    else:
        compare(args.before_dir, args.after_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
