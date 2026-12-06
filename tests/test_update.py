"""Update check: version comparison, the JSON it shapes, and its cache.

The checker is given a fake fetcher, so nothing here touches github.com — what
is under test is that a missing network is a normal answer, that hours do not
mean repeated requests, and that the routes gate on the settings switch.
"""

from __future__ import annotations

import http.client
import json
import threading
import unittest
import urllib.error
from typing import Any, Dict, List

from tailnet_panel import __version__, appconfig, update
from tailnet_panel.demo import DemoControlPlane, DemoTailscale
from tailnet_panel.server import Runtime, create_server
from tailnet_panel.update import UpdateChecker, is_newer, parse_version, release_view

RELEASE: Dict[str, Any] = {
    "tag_name": "v1.4.0",
    "name": "Tailnet Panel v1.4.0",
    "html_url": "https://github.com/LceAn/tailnet-panel/releases/tag/v1.4.0",
    "published_at": "2026-12-06T10:00:00Z",
    "body": "## 新增\n\n- 关于页与更新提示\n- 其它\n",
    "prerelease": False,
    "assets": [
        {"name": "Tailnet-Panel-v1.4.0-windows-x64-native.zip", "size": 180_000_000,
         "browser_download_url": "https://example.invalid/native.zip"},
        {"name": "Tailnet-Panel-v1.4.0-windows-x64.exe", "size": 9_600_000,
         "browser_download_url": "https://example.invalid/light.exe"},
        {"name": "tailnet_panel-1.4.0-py3-none-any.whl", "size": 120_000,
         "browser_download_url": "https://example.invalid/w.whl"},
        {"name": "tailnet_panel-1.4.0.tar.gz", "size": 130_000,
         "browser_download_url": "https://example.invalid/s.tar.gz"},
    ],
}


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class CountingFetcher:
    def __init__(self, payload: Any = None, error: Exception | None = None) -> None:
        self.payload = payload if payload is not None else RELEASE
        self.error = error
        self.calls: List[str] = []

    def __call__(self, url: str, timeout: float) -> Any:
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        return self.payload


class VersionTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(parse_version("v1.3.3"), (1, 3, 3))
        self.assertEqual(parse_version("1.4"), (1, 4))
        self.assertEqual(parse_version("v1.4.0-rc1"), (1, 4, 0))
        self.assertEqual(parse_version(""), ())
        self.assertEqual(parse_version(None), ())
        self.assertEqual(parse_version("latest"), ())

    def test_is_newer(self):
        self.assertTrue(is_newer("1.3.4", "1.3.3"))
        self.assertTrue(is_newer("v1.4.0", "1.3.3"))
        self.assertTrue(is_newer("1.3.3.1", "1.3.3"))
        self.assertFalse(is_newer("1.3.3", "1.3.3"))
        self.assertFalse(is_newer("1.3.2", "1.3.3"))
        self.assertFalse(is_newer("", "1.3.3"))
        # A tag we cannot read must not nag the user forever.
        self.assertFalse(is_newer("nightly", "1.3.3"))


class ReleaseViewTests(unittest.TestCase):
    def test_shapes_the_payload(self):
        view = release_view(RELEASE, "1.3.3", checked_at="2026-12-06T22:00:00+08:00")
        self.assertTrue(view["ok"])
        self.assertEqual(view["latest"], "1.4.0")
        self.assertEqual(view["tag"], "v1.4.0")
        self.assertTrue(view["newer"])
        self.assertEqual(view["url"], RELEASE["html_url"])
        self.assertIn("关于页与更新提示", view["notes"])
        self.assertEqual([a["kind"] for a in view["assets"]],
                         ["native", "app", "wheel", "sdist"])
        self.assertEqual(view["checkedAt"], "2026-12-06T22:00:00+08:00")
        self.assertFalse(view["cached"])

    def test_asset_kinds(self):
        self.assertEqual(update.asset_kind("Tailnet-Panel-v1.4.0-windows-x64-native.zip"), "native")
        self.assertEqual(update.asset_kind("Tailnet-Panel-v1.4.0-windows-x64.exe"), "app")
        self.assertEqual(update.asset_kind("x-1.0-py3-none-any.whl"), "wheel")
        self.assertEqual(update.asset_kind("x-1.0.tar.gz"), "sdist")
        self.assertEqual(update.asset_kind("notes.txt"), "other")

    def test_long_notes_are_cut_on_a_line_boundary(self):
        payload = dict(RELEASE, body="line\n" * 900)
        view = release_view(payload, "1.3.3")
        self.assertTrue(view["notesTruncated"])
        self.assertLessEqual(len(view["notes"]), update.NOTES_LIMIT + 4)
        self.assertTrue(view["notes"].endswith("…"))

    def test_a_payload_without_a_tag_is_a_failure_not_a_crash(self):
        view = release_view({"name": "x"}, "1.3.3")
        self.assertFalse(view["ok"])
        self.assertIn("版本号", view["error"])

    def test_garbage_payload(self):
        self.assertFalse(release_view(["nope"], "1.3.3")["ok"])


class CheckerTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.fetcher = CountingFetcher()
        self.checker = UpdateChecker("1.3.3", fetcher=self.fetcher, clock=self.clock)

    def test_a_newer_release_is_reported(self):
        result = self.checker.check()
        self.assertTrue(result["newer"])
        self.assertEqual(len(self.fetcher.calls), 1)

    def test_the_cache_answers_instead_of_asking_again(self):
        self.checker.check()
        again = self.checker.check()
        self.assertEqual(len(self.fetcher.calls), 1)
        self.assertTrue(again["cached"])

    def test_the_cache_expires(self):
        self.checker.check()
        self.clock.advance(update.SUCCESS_TTL + 1)
        self.checker.check()
        self.assertEqual(len(self.fetcher.calls), 2)

    def test_force_ignores_the_cache(self):
        self.checker.check()
        self.checker.check(force=True)
        self.assertEqual(len(self.fetcher.calls), 2)

    def test_cached_does_not_touch_the_network(self):
        self.assertIsNone(self.checker.cached())
        self.assertEqual(self.fetcher.calls, [])
        self.checker.check()
        self.assertEqual(self.checker.cached()["latest"], "1.4.0")

    def test_forget_drops_the_cache(self):
        self.checker.check()
        self.checker.forget()
        self.assertIsNone(self.checker.cached())

    def test_an_offline_machine_gets_a_sentence_not_an_exception(self):
        checker = UpdateChecker("1.3.3", clock=self.clock, fetcher=CountingFetcher(
            error=urllib.error.URLError(OSError(11001, "getaddrinfo failed"))))
        result = checker.check()
        self.assertFalse(result["ok"])
        self.assertIn("连不上 GitHub", result["error"])
        self.assertFalse(result["newer"])

    def test_failures_are_cached_but_briefly(self):
        checker = UpdateChecker("1.3.3", clock=self.clock, fetcher=CountingFetcher(
            error=urllib.error.URLError(OSError(11001, "no dns"))))
        checker.check()
        self.clock.advance(60)
        checker.check()
        self.assertEqual(len(checker._fetcher.calls), 1)  # noqa: SLF001 - the test owns it
        self.clock.advance(update.FAILURE_TTL)
        checker.check()
        self.assertEqual(len(checker._fetcher.calls), 2)  # noqa: SLF001

    def test_an_http_error_reads_like_a_sentence(self):
        error = urllib.error.HTTPError("https://api.github.com", 403, "rate limited",
                                       {}, None)  # type: ignore[arg-type]
        self.assertIn("限流", update.describe_failure(error))

    def test_concurrent_checks_share_one_request(self):
        results: List[Dict[str, Any]] = []

        def worker():
            results.append(self.checker.check())

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(results), 4)
        self.assertTrue(all(item["ok"] for item in results))
        # Four page loads at once are still one request to GitHub.
        self.assertEqual(len(self.fetcher.calls), 1)


class Harness(unittest.TestCase):
    checker: UpdateChecker

    def setUp(self):
        self.checker = UpdateChecker("1.3.3", fetcher=CountingFetcher())
        self.start(Runtime(DemoTailscale(), DemoControlPlane(), host="127.0.0.1",
                           demo=True, updates=self.checker))

    def start(self, runtime):
        self.server = create_server(runtime, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            return response.status, json.loads(response.read() or b"{}")
        finally:
            conn.close()


class AboutRouteTests(Harness):
    def test_about_answers_with_the_runtime(self):
        status, body = self.get("/api/app/about")
        self.assertEqual(status, 200)
        self.assertEqual(body["version"], __version__)
        self.assertTrue(body["python"])
        self.assertTrue(body["platform"])
        self.assertIn("config", body["paths"])
        self.assertIn("settings", body["paths"])
        self.assertTrue(body["updateEnabled"])
        self.assertEqual(body["links"]["releases"],
                         "https://github.com/LceAn/tailnet-panel/releases")
        # Reading about must never trigger a network call.
        self.assertIsNone(body["update"])

    def test_about_carries_the_cached_update_after_a_check(self):
        self.get("/api/app/update")
        status, body = self.get("/api/app/about")
        self.assertEqual(status, 200)
        self.assertEqual(body["update"]["latest"], "1.4.0")

    def test_the_about_module_is_served(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request("GET", "/js/views/about.js")
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn(b"export const meta", response.read())
        finally:
            conn.close()


class UpdateRouteTests(Harness):
    def test_the_route_reports_the_release(self):
        status, body = self.get("/api/app/update")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["newer"])
        self.assertEqual(body["tag"], "v1.4.0")
        self.assertEqual(len(self.checker.cached()["assets"]), 4)

    def test_a_second_read_is_served_from_the_cache(self):
        self.get("/api/app/update")
        status, body = self.get("/api/app/update")
        self.assertEqual(status, 200)
        self.assertTrue(body["cached"])

    def test_force_asks_again(self):
        self.get("/api/app/update")
        self.get("/api/app/update?force=1")
        self.assertFalse(self.checker.cached()["cached"])

    def test_no_network_is_still_a_two_hundred(self):
        checker = UpdateChecker("1.3.3", fetcher=CountingFetcher(error=TimeoutError()))
        runtime = Runtime(DemoTailscale(), DemoControlPlane(), host="127.0.0.1",
                          demo=True, updates=checker)
        self.server.shutdown()
        self.server.server_close()
        self.start(runtime)
        status, body = self.get("/api/app/update")
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertIn("超时", body["error"])


class DisabledUpdateTests(unittest.TestCase):
    def test_the_switch_stops_the_request(self):
        fetcher = CountingFetcher()
        checker = UpdateChecker("1.3.3", fetcher=fetcher)
        settings = appconfig.sanitize({"checkUpdates": False})
        server = create_server(Runtime(DemoTailscale(), DemoControlPlane(),
                                       host="127.0.0.1", demo=True,
                                       settings=settings, updates=checker),
                               "127.0.0.1", 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever,
                                  kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            try:
                conn.request("GET", "/api/app/update")
                body = json.loads(conn.getresponse().read() or b"{}")
            finally:
                conn.close()
        finally:
            server.shutdown()
            server.server_close()
        self.assertTrue(body["disabled"])
        self.assertFalse(body["ok"])
        self.assertEqual(fetcher.calls, [])
        self.assertFalse(appconfig.sanitize({"checkUpdates": False})["checkUpdates"])
        self.assertTrue(appconfig.DEFAULTS["checkUpdates"])


if __name__ == "__main__":
    unittest.main()
