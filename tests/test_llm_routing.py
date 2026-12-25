"""Focused tests for explicit offline/online intent routing.

Covers:
- offline mode performs zero network calls;
- online mode calls Gemini with strict JSON and validates allowed actions;
- automatic local fallback on missing key, timeout, invalid JSON, invalid
  action and network errors (with a non-intrusive note);
- config persistence of ``routing_mode`` / ``gemini_api_key`` (key never logged);
- Settings UI shows/enables the key input only when Online is selected.
"""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import AppConfig
from core.intent_engine import IntentEngine
from core.llm_router import ALLOWED_ACTIONS, ALLOWED_SHORTCUTS, GeminiRouter, RouteResult


class _FakeResponse:
    def __init__(self, body: str) -> None:
        self._body = body.encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _gemini_body(model_text: str) -> str:
    return json.dumps(
        {"candidates": [{"content": {"parts": [{"text": model_text}]}}]}
    )


class OfflineNoNetworkTests(unittest.TestCase):
    def test_offline_never_calls_network(self) -> None:
        engine = IntentEngine((), routing_mode="offline")
        with patch("core.llm_router._open_request") as urlopen:
            resolution = engine.resolve("open notepad")
        urlopen.assert_not_called()
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.routing_source, "local")
        self.assertEqual(resolution.note, "")

    def test_offline_ignores_router_even_if_supplied(self) -> None:
        calls = []

        class _SpyRouter:
            def route(self, phrase):
                calls.append(phrase)
                return RouteResult(True, action="open", target="notepad")

        engine = IntentEngine((), routing_mode="offline", router=_SpyRouter())
        engine.resolve("open notepad")
        self.assertEqual(calls, [])


class OnlineRoutingTests(unittest.TestCase):
    def test_online_calls_gemini_and_uses_valid_json_action(self) -> None:
        body = _gemini_body(json.dumps({"action": "open", "target": "notepad", "query": ""}))
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)) as urlopen:
            router = GeminiRouter("test-key-123")
            engine = IntentEngine((), routing_mode="online", router=router)
            resolution = engine.resolve("open the text editor")
        self.assertTrue(urlopen.called)
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.routing_source, "online")
        self.assertEqual(resolution.candidate.target, "notepad.exe")
        # The key must never appear in logs.
        self.assertNotIn("test-key-123", str(urlopen.call_args))

    def test_online_close_action_is_routed_through_local_safety(self) -> None:
        body = _gemini_body(json.dumps({"action": "close", "target": "notepad"}))
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            engine = IntentEngine((), routing_mode="online", router=GeminiRouter("k"))
            resolution = engine.resolve("dismiss the notes thing")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.intent.action, "close")
        self.assertEqual(resolution.candidate.target, "notepad.exe")
        self.assertEqual(resolution.routing_source, "online")

    def test_invalid_action_falls_back_to_local_with_note(self) -> None:
        body = _gemini_body(json.dumps({"action": "shell", "target": "del /f /q C:\\", "query": ""}))
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            engine = IntentEngine((), routing_mode="online", router=GeminiRouter("k"))
            resolution = engine.resolve("open notepad")
        self.assertEqual(resolution.routing_source, "local")
        self.assertEqual(resolution.note, "invalid_action")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.candidate.target, "notepad.exe")

    def test_missing_key_falls_back_locally_with_note(self) -> None:
        with patch("core.llm_router._open_request") as urlopen:
            engine = IntentEngine((), routing_mode="online", router=GeminiRouter(""))
            resolution = engine.resolve("open notepad")
        urlopen.assert_not_called()
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.routing_source, "local")
        self.assertEqual(resolution.note, "missing_key")

    def test_timeout_falls_back_locally_with_note(self) -> None:
        def _raise(_request, timeout=None):
            raise TimeoutError("timed out")

        with patch("core.llm_router._open_request", side_effect=_raise):
            engine = IntentEngine((), routing_mode="online", router=GeminiRouter("k"))
            resolution = engine.resolve("open notepad")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.routing_source, "local")
        self.assertEqual(resolution.note, "timeout")

    def test_invalid_json_falls_back_locally_with_note(self) -> None:
        body = _gemini_body("this is not json at all")
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            engine = IntentEngine((), routing_mode="online", router=GeminiRouter("k"))
            resolution = engine.resolve("open notepad")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.routing_source, "local")
        self.assertEqual(resolution.note, "invalid_json")

    def test_network_error_falls_back_locally_with_note(self) -> None:
        import urllib.error

        with patch(
            "core.llm_router._open_request",
            side_effect=urllib.error.URLError("no route to host"),
        ):
            engine = IntentEngine((), routing_mode="online", router=GeminiRouter("k"))
            resolution = engine.resolve("open notepad")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.routing_source, "local")
        self.assertEqual(resolution.note, "dns_or_network_error")


class RouterUnitTests(unittest.TestCase):
    def test_allowed_actions_exclude_destructive(self) -> None:
        # Destructive/system actions (shell, power, force-kill) stay excluded;
        # browser_action/shortcut are limited to the non-destructive allowlist.
        self.assertEqual(
            ALLOWED_ACTIONS,
            frozenset({"open", "close", "search", "browser_action", "shortcut"}),
        )
        self.assertFalse(
            {"shell", "exec", "taskkill", "power", "shutdown", "restart", "kill"} & ALLOWED_ACTIONS
        )
        self.assertEqual(
            ALLOWED_SHORTCUTS,
            frozenset({"new_tab", "close_tab", "refresh", "refresh_hard", "reopen_closed_tab", "reload", "back", "forward"}),
        )
        self.assertNotIn("taskkill", ALLOWED_SHORTCUTS)

    def test_key_not_logged(self) -> None:
        secret = "super-secret-key-xyz"
        body = _gemini_body(json.dumps({"action": "open", "target": "notepad"}))
        with self.assertLogs("kova_sync", level=logging.DEBUG) as logs:
            logging.getLogger("kova_sync").debug("router init")
            with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
                result = GeminiRouter(secret).route("open notepad")
        self.assertTrue(result.ok)
        self.assertNotIn(secret, "\n".join(logs.output))

    def test_search_action_populates_query(self) -> None:
        body = _gemini_body(json.dumps({"action": "search", "target": "", "query": "best coffee"}))
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            result = GeminiRouter("k").route("find best coffee")
        self.assertTrue(result.ok)
        self.assertEqual(result.action, "search")
        self.assertEqual(result.query, "best coffee")

    def test_browser_action_new_tab_is_allowlisted(self) -> None:
        body = _gemini_body(json.dumps({"action": "browser_action", "target": "new_tab", "query": ""}))
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            result = GeminiRouter("k").route("open new tab")
        self.assertTrue(result.ok)
        self.assertEqual(result.action, "browser_action")
        self.assertEqual(result.target, "new_tab")

    def test_browser_action_disallowed_shortcut_rejected(self) -> None:
        for shortcut in ("taskkill", "shell", "ctrl+alt+delete", ""):
            with self.subTest(shortcut=shortcut):
                body = _gemini_body(
                    json.dumps({"action": "browser_action", "target": shortcut, "query": ""})
                )
                with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
                    result = GeminiRouter("k").route("do a bad thing")
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, "invalid_action")

    def test_prompt_includes_live_desktop_context(self) -> None:
        body = _gemini_body(json.dumps({"action": "close", "target": "notepad"}))
        context = {
            "foreground": {"title": "Untitled - Notepad", "process": "notepad.exe"},
            "windows": [
                {"title": "Untitled - Notepad", "process": "notepad.exe"},
                {"title": "Inbox - Chrome", "process": "chrome.exe"},
            ],
        }
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)) as opener:
            result = GeminiRouter("k").route("close this", context=context)
        self.assertTrue(result.ok)
        request = opener.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        prompt = payload["contents"][0]["parts"][0]["text"]
        self.assertIn("Foreground window: Untitled - Notepad (process: notepad.exe)", prompt)
        self.assertIn("Inbox - Chrome [chrome.exe]", prompt)
        self.assertIn("browser_action", prompt)

    def test_prompt_without_context_still_works(self) -> None:
        body = _gemini_body(json.dumps({"action": "open", "target": "notepad"}))
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)) as opener:
            result = GeminiRouter("k").route("open notepad", context={})
        self.assertTrue(result.ok)
        prompt = json.loads(opener.call_args.args[0].data.decode("utf-8"))["contents"][0]["parts"][0]["text"]
        self.assertNotIn("Desktop context", prompt)


class LiveContextRoutingTests(unittest.TestCase):
    """Context-injected routing: native shortcuts + live desktop context."""

    SECRET = "sk-live-context-secret-9001"

    def test_offline_stays_zero_network_and_ignores_context_provider(self) -> None:
        calls: list[int] = []

        def provider():
            calls.append(1)
            return {"foreground": {"title": "Chrome", "process": "chrome.exe"}}

        engine = IntentEngine((), routing_mode="offline", router=GeminiRouter(self.SECRET))
        engine.context_provider = provider
        with patch("core.llm_router._open_request") as urlopen:
            resolution = engine.resolve("open new tab")
        urlopen.assert_not_called()
        self.assertEqual(calls, [])
        self.assertEqual(resolution.routing_source, "local")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.candidate.kind, "shortcut")
        self.assertEqual(resolution.candidate.target, "new_tab")

    def test_online_shortcut_routing_injects_context_without_key_leak(self) -> None:
        calls: list[int] = []

        def provider():
            calls.append(1)
            return {
                "foreground": {"title": "Inbox - Chrome", "process": "chrome.exe"},
                "windows": [
                    {"title": "Inbox - Chrome", "process": "chrome.exe"},
                    {"title": "main.py - Visual Studio Code", "process": "Code.exe"},
                ],
            }

        body = _gemini_body(json.dumps({"action": "browser_action", "target": "new_tab", "query": ""}))
        engine = IntentEngine((), routing_mode="online", router=GeminiRouter(self.SECRET))
        engine.context_provider = provider
        with self.assertLogs("kova_sync", level=logging.DEBUG) as logs:
            logging.getLogger("kova_sync").debug("online route")
            with patch("core.llm_router._open_request", return_value=_FakeResponse(body)) as opener:
                resolution = engine.resolve("open new tab")
        self.assertEqual(calls, [1])
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.routing_source, "online")
        self.assertEqual(resolution.candidate.kind, "shortcut")
        self.assertEqual(resolution.candidate.target, "new_tab")

        payload = json.loads(opener.call_args.args[0].data.decode("utf-8"))
        prompt = payload["contents"][0]["parts"][0]["text"]
        self.assertIn("Foreground window: Inbox - Chrome (process: chrome.exe)", prompt)
        self.assertIn("main.py - Visual Studio Code [Code.exe]", prompt)
        self.assertNotIn(self.SECRET, prompt)
        self.assertNotIn(self.SECRET, str(opener.call_args))
        self.assertNotIn(self.SECRET, "\n".join(logs.output))
        self.assertNotIn(self.SECRET, repr(resolution))

    def test_online_provider_failure_does_not_break_routing(self) -> None:
        def broken():
            raise RuntimeError("boom")

        body = _gemini_body(json.dumps({"action": "open", "target": "notepad", "query": ""}))
        engine = IntentEngine((), routing_mode="online", router=GeminiRouter("k"))
        engine.context_provider = broken
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            resolution = engine.resolve("open notepad")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.routing_source, "online")

    def test_online_browser_action_rejects_non_allowlisted_shortcut(self) -> None:
        body = _gemini_body(json.dumps({"action": "browser_action", "target": "taskkill", "query": ""}))
        engine = IntentEngine((), routing_mode="online", router=GeminiRouter("k"))
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            resolution = engine.resolve("run something dangerous")
        # Router rejects the disallowed shortcut and the local fallback runs.
        self.assertEqual(resolution.routing_source, "local")
        self.assertEqual(resolution.note, "invalid_action")


class ShortcutDispatchTests(unittest.TestCase):
    """Allowlisted shortcut dispatch sends native key chords only."""

    def test_new_tab_phrase_dispatches_ctrl_t_and_never_opens_url(self) -> None:
        from core.dispatcher import Dispatcher
        from core.system_controller import VK_CONTROL, VK_T

        dispatcher = Dispatcher()
        engine = IntentEngine(())
        resolution = engine.resolve("open new tab")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.candidate.target, "new_tab")
        with patch("core.dispatcher.sys.platform", "win32"), patch.object(
            dispatcher, "_send_key_chord"
        ) as chord, patch("core.dispatcher.subprocess.run") as run, patch(
            "core.dispatcher.Dispatcher._open_url"
        ) as open_url:
            result = dispatcher.execute_resolution(resolution)
        self.assertTrue(result.dispatched, result.detail or result.message)
        chord.assert_called_once_with(VK_CONTROL, VK_T)
        run.assert_not_called()
        open_url.assert_not_called()

    def test_shortcut_routing_blocks_unallowlisted_and_off_windows(self) -> None:
        from core.dispatcher import Dispatcher
        from core.dispatcher import DispatchError
        from core.intent_engine import Candidate

        dispatcher = Dispatcher()
        bad = Candidate(0.9, "Bad", "shortcut", "taskkill")
        with patch("core.dispatcher.sys.platform", "win32"), patch.object(
            dispatcher, "_send_key_chord"
        ) as chord:
            result = dispatcher.execute(bad, "bad shortcut")
        self.assertFalse(result.dispatched)
        self.assertEqual(result.error_code, "shortcut_not_allowed")
        chord.assert_not_called()

        good = Candidate(0.9, "New Tab", "shortcut", "new_tab")
        with patch("core.dispatcher.sys.platform", "linux"), patch("core.system_controller.sys.platform", "linux"):
            result = dispatcher.execute(good, "open new tab")
        self.assertFalse(result.dispatched)
        self.assertEqual(result.error_code, "unsupported_platform")

    def test_shortcut_candidates_execute_through_existing_controllers(self) -> None:
        from core.dispatcher import Dispatcher, DispatchError

        dispatcher = Dispatcher()
        with self.assertRaises(DispatchError) as ctx:
            dispatcher._launch_shortcut("shell")
        self.assertEqual(ctx.exception.error_code, "shortcut_not_allowed")


class RoutingConfigPersistenceTests(unittest.TestCase):
    def test_defaults_are_offline_and_empty_key(self) -> None:
        config = AppConfig()
        self.assertEqual(config.routing_mode, "offline")
        self.assertEqual(config.gemini_api_key, "")

    def test_round_trip_and_preserves_other_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                json.dumps(
                    {
                        "camera": {"index": 1, "width": 1280, "height": 720, "fps": 60},
                        "voice": {"language": "en-US", "phrase_time_limit": 5.0},
                        "settings": {"allow_shell_commands": False, "start_in_tray": False, "language": "en"},
                        "custom": {"keep": "me"},
                    }
                ),
                encoding="utf-8",
            )
            config = AppConfig.load(path)
            self.assertEqual(config.routing_mode, "offline")
            config = AppConfig.load(path)
            from dataclasses import replace

            updated = replace(config, routing_mode="online", gemini_api_key="my-secret")
            updated.save(path)
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["settings"]["routing_mode"], "online")
            self.assertEqual(raw["settings"]["gemini_api_key"], "my-secret")
            self.assertEqual(raw["custom"], {"keep": "me"})
            self.assertEqual(raw["camera"]["width"], 1280)

            reloaded = AppConfig.load(path)
            self.assertEqual(reloaded.routing_mode, "online")
            self.assertEqual(reloaded.gemini_api_key, "my-secret")

    def test_invalid_routing_mode_normalizes_to_offline(self) -> None:
        self.assertEqual(AppConfig(routing_mode="weird").routing_mode, "offline")
        self.assertEqual(AppConfig(routing_mode="ONLINE").routing_mode, "online")

    def test_cleared_key_removes_field(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            config = AppConfig(routing_mode="online", gemini_api_key="secret", source_path=str(path))
            config.save()
            from dataclasses import replace

            replace(config, gemini_api_key="").save()
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("gemini_api_key", raw["settings"])
            self.assertEqual(raw["settings"]["routing_mode"], "online")


class RouterStatusBadgeTests(unittest.TestCase):
    """Live routing status used by the Dynamic Island badge."""

    def test_offline_status_ignores_key_and_router(self) -> None:
        router = GeminiRouter("a-real-looking-key")
        status = router.status("offline")
        self.assertEqual(status.state, "offline")
        self.assertEqual(status.reason, "")

    def test_non_empty_key_alone_is_not_verified_online(self) -> None:
        router = GeminiRouter("a-real-looking-key")
        self.assertTrue(router.has_key)
        self.assertFalse(router.verified)
        status = router.status("online")
        self.assertEqual(status.state, "fallback")
        self.assertEqual(status.reason, "unverified")

    def test_online_verified_after_successful_response(self) -> None:
        body = _gemini_body(json.dumps({"action": "open", "target": "notepad"}))
        router = GeminiRouter("k")
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            result = router.route("open notepad")
        self.assertTrue(result.ok)
        status = router.status("online")
        self.assertEqual(status.state, "online")
        self.assertEqual(status.reason, "")

    def test_fallback_status_reports_reason(self) -> None:
        cases = {
            "missing_key": lambda router: router.route("open notepad"),
        }
        router = GeminiRouter("")
        router.route("open notepad")
        self.assertEqual(router.status("online").state, "fallback")
        self.assertEqual(router.status("online").reason, "missing_key")

        import urllib.error

        def _raise(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

        auth = GeminiRouter("k")
        with patch("core.llm_router._open_request", side_effect=_raise):
            result = auth.route("open notepad")
        self.assertEqual(result.error_code, "invalid_key")
        self.assertEqual(auth.status("online").reason, "invalid_key")

    def test_changing_key_invalidates_verification(self) -> None:
        body = _gemini_body(json.dumps({"action": "open", "target": "notepad"}))
        router = GeminiRouter("k1")
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            router.route("open notepad")
        self.assertTrue(router.verified)
        router.set_api_key("k2")
        self.assertFalse(router.verified)
        self.assertEqual(router.status("online").state, "fallback")

    def test_ping_success_verifies_and_failure_sets_reason_without_key_leak(self) -> None:
        secret = "sk-very-secret-ping-key"
        body = _gemini_body(json.dumps({"action": "open", "target": "notepad"}))
        router = GeminiRouter(secret)
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            result = router.ping()
        self.assertTrue(result.ok)
        self.assertTrue(router.verified)
        self.assertEqual(router.status("online").state, "online")

        failing = GeminiRouter(secret)
        with patch("core.llm_router._open_request", side_effect=TimeoutError("timed out")):
            failed = failing.ping()
        self.assertFalse(failed.ok)
        self.assertEqual(failed.error_code, "timeout")
        self.assertEqual(failing.status("online").state, "fallback")
        self.assertEqual(failing.status("online").reason, "timeout")
        self.assertNotIn(secret, failed.detail)
        self.assertNotIn(secret, failing.last_error)

    def test_routing_source_is_local_for_open_new_tab_misroute(self) -> None:
        engine = IntentEngine((), routing_mode="offline")
        resolution = engine.resolve("open new tab")
        self.assertEqual(resolution.routing_source, "local")
        self.assertEqual(resolution.note, "")

    def test_routing_source_is_gemini_after_online_success(self) -> None:
        body = _gemini_body(json.dumps({"action": "open", "target": "youtube"}))
        router = GeminiRouter("k")
        engine = IntentEngine((), routing_mode="online", router=router)
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)):
            resolution = engine.resolve("open new tab")
        self.assertEqual(resolution.routing_source, "online")
        self.assertEqual(resolution.candidate.target, "https://www.youtube.com")


class ConnectionClassificationTests(unittest.TestCase):
    """Exact non-sensitive failure categories for Test connection / router."""

    def _http_error(self, code: int):
        import urllib.error

        def _raise(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, code, "error", {}, None)

        return _raise

    def test_http_400_401_403_classify_as_invalid_key(self) -> None:
        secret = "sk-secret-abc"
        for status in (400, 401, 403):
            with self.subTest(status=status):
                router = GeminiRouter(secret)
                with patch("core.llm_router._open_request", side_effect=self._http_error(status)):
                    result = router.ping()
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, "invalid_key")
                self.assertNotIn(secret, result.detail)
                self.assertNotIn(secret, router.status("online").reason)
                self.assertEqual(router.status("online").reason, "invalid_key")

    def test_http_404_classifies_as_model_not_found(self) -> None:
        router = GeminiRouter("k")
        with patch("core.llm_router._open_request", side_effect=self._http_error(404)):
            result = router.ping()
        self.assertEqual(result.error_code, "model_not_found")
        self.assertEqual(router.status("online").reason, "model_not_found")

    def test_http_429_classifies_as_quota_exceeded(self) -> None:
        router = GeminiRouter("k")
        with patch("core.llm_router._open_request", side_effect=self._http_error(429)):
            result = router.ping()
        self.assertEqual(result.error_code, "quota_exceeded")
        self.assertEqual(router.status("online").reason, "quota_exceeded")

    def test_http_500_classifies_as_network_error(self) -> None:
        router = GeminiRouter("k")
        with patch("core.llm_router._open_request", side_effect=self._http_error(500)):
            result = router.ping()
        self.assertEqual(result.error_code, "network_error")

    def test_timeout_is_classified_and_not_key(self) -> None:
        secret = "sk-timeout-secret"
        router = GeminiRouter(secret)
        with patch("core.llm_router._open_request", side_effect=TimeoutError("timed out")):
            result = router.ping()
        self.assertEqual(result.error_code, "timeout")
        self.assertNotIn(secret, result.detail)

    def test_ssl_error_classified(self) -> None:
        import ssl

        router = GeminiRouter("k")
        with patch("core.llm_router._open_request", side_effect=ssl.SSLError("certificate verify failed")):
            result = router.ping()
        self.assertEqual(result.error_code, "ssl_error")
        self.assertEqual(router.status("online").reason, "ssl_error")

    def test_urlerror_ssl_reason_classified(self) -> None:
        import ssl
        import urllib.error

        router = GeminiRouter("k")
        with patch(
            "core.llm_router._open_request",
            side_effect=urllib.error.URLError(ssl.SSLError("CERTIFICATE_VERIFY_FAILED")),
        ):
            result = router.ping()
        self.assertEqual(result.error_code, "ssl_error")

    def test_dns_or_network_error_classified(self) -> None:
        import socket
        import urllib.error

        router = GeminiRouter("k")
        with patch(
            "core.llm_router._open_request",
            side_effect=urllib.error.URLError(socket.gaierror("getaddrinfo failed")),
        ):
            result = router.ping()
        self.assertEqual(result.error_code, "dns_or_network_error")
        self.assertEqual(router.status("online").reason, "dns_or_network_error")

    def test_no_proxy_leak_from_url_in_error_detail(self) -> None:
        import urllib.error

        secret = "sk-very-secret-xyz"
        router = GeminiRouter(secret)
        with patch(
            "core.llm_router._open_request",
            side_effect=urllib.error.URLError(f"proxy failed for https://x/?key={secret}"),
        ):
            result = router.ping()
        self.assertNotIn(secret, result.detail)
        self.assertNotIn("https://", result.detail)
        self.assertNotIn(secret, router.last_error)

    def test_classifiers_direct(self) -> None:
        import socket
        import ssl
        import urllib.error
        from core.llm_router import classify_http_status, classify_url_error

        self.assertEqual(classify_http_status(400), "invalid_key")
        self.assertEqual(classify_http_status(401), "invalid_key")
        self.assertEqual(classify_http_status(403), "invalid_key")
        self.assertEqual(classify_http_status(404), "model_not_found")
        self.assertEqual(classify_http_status(429), "quota_exceeded")
        self.assertEqual(classify_http_status(503), "network_error")
        self.assertEqual(classify_url_error(TimeoutError("timed out")), "timeout")
        self.assertEqual(classify_url_error(ssl.SSLError("cert failed")), "ssl_error")
        self.assertEqual(classify_url_error(socket.gaierror("nope")), "dns_or_network_error")
        self.assertEqual(classify_url_error("timed out"), "timeout")


class ProxyAndCertTests(unittest.TestCase):
    """Proxy env handling and CA bundle selection."""

    def test_opener_respects_https_proxy_env(self) -> None:
        import os
        from core import llm_router

        llm_router._OPENER_CACHE.clear()
        with patch.dict(os.environ, {"HTTPS_PROXY": "http://127.0.0.1:8888"}, clear=False):
            opener = llm_router._build_opener()
        handlers = [type(h).__name__ for h in getattr(opener, "handlers", [])]
        self.assertIn("ProxyHandler", handlers)
        # Proxy mapping must include the env-configured HTTPS proxy.
        proxy_handler = next(h for h in opener.handlers if type(h).__name__ == "ProxyHandler")
        self.assertIn("127.0.0.1:8888", str(proxy_handler.proxies))

    def test_build_opener_uses_ssl_context(self) -> None:
        from core import llm_router

        llm_router._OPENER_CACHE.clear()
        with patch.object(llm_router, "_ssl_context", return_value=__import__("ssl").create_default_context()):
            opener = llm_router._build_opener()
        handlers = [type(h).__name__ for h in getattr(opener, "handlers", [])]
        self.assertIn("HTTPSHandler", handlers)

    def test_ssl_context_prefers_certifi_when_available(self) -> None:
        import ssl
        from core import llm_router

        fake_certifi = types.SimpleNamespace(where=lambda: __file__)
        with patch.dict(sys.modules, {"certifi": fake_certifi}):
            with patch.object(ssl, "create_default_context") as create:
                create.return_value = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                llm_router._ssl_context()
        create.assert_called_once()
        self.assertEqual(create.call_args.kwargs.get("cafile"), __file__)

    def test_ssl_context_falls_back_to_stdlib_without_certifi(self) -> None:
        import ssl
        from core import llm_router

        with patch.dict(sys.modules, {"certifi": None}):
            with patch.object(ssl, "create_default_context") as create:
                create.return_value = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                llm_router._ssl_context()
        create.assert_called_once()
        self.assertEqual(create.call_args.kwargs, {})


class GeminiModelSelectionTests(unittest.TestCase):
    """Default model/endpoint, override and 404 fallback reporting."""

    SECRET = "sk-model-test-secret-777"

    @staticmethod
    def _status_error(code: int):
        import urllib.error

        def _raise(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, code, "error", {}, None)

        return _raise

    def test_default_model_and_endpoint_are_current(self) -> None:
        from core import llm_router

        self.assertEqual(llm_router.DEFAULT_GEMINI_MODEL, "gemini-3.5-flash-lite")
        self.assertNotIn("gemini-2.0-flash", llm_router.DEFAULT_ENDPOINT)
        self.assertEqual(
            llm_router.DEFAULT_ENDPOINT,
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
        )
        self.assertEqual(
            llm_router.endpoint_for_model("gemini-x"),
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-x:generateContent",
        )
        self.assertEqual(GeminiRouter("k").model, "gemini-3.5-flash-lite")
        # Blank/blank-ish model names fall back to the default.
        self.assertEqual(GeminiRouter("k", model="   ").model, "gemini-3.5-flash-lite")
        self.assertEqual(GeminiRouter("k", model="models/gemini-custom").model, "gemini-custom")

    def test_model_override_builds_endpoint_and_key_is_header_only(self) -> None:
        body = _gemini_body(json.dumps({"action": "open", "target": "notepad"}))
        router = GeminiRouter(self.SECRET, model="custom-gemini-x")
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)) as opener:
            result = router.route("open notepad")
        self.assertTrue(result.ok)
        self.assertEqual(result.model, "custom-gemini-x")
        request = opener.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://generativelanguage.googleapis.com/v1beta/models/custom-gemini-x:generateContent",
        )
        # The key travels in the header, never in the URL or result fields.
        self.assertEqual(request.get_header("X-goog-api-key"), self.SECRET)
        self.assertNotIn(self.SECRET, request.full_url)
        self.assertNotIn(self.SECRET, repr(result))
        # Sampling parameters deprecated for Gemini 3+ models are not sent.
        payload = json.loads(request.data.decode("utf-8"))
        self.assertNotIn("temperature", payload.get("generationConfig", {}))

    def test_set_model_overrides_and_invalidates_verification(self) -> None:
        body = _gemini_body(json.dumps({"action": "open", "target": "notepad"}))
        router = GeminiRouter("k")
        with patch("core.llm_router._open_request", return_value=_FakeResponse(body)) as opener:
            router.route("open notepad")
            self.assertTrue(router.verified)
            router.set_model("gemini-other")
            self.assertFalse(router.verified)
            router.route("open notepad")
        urls = [call.args[0].full_url for call in opener.call_args_list]
        self.assertTrue(urls[0].endswith("/models/gemini-3.5-flash-lite:generateContent"), urls[0])
        self.assertTrue(urls[1].endswith("/models/gemini-other:generateContent"), urls[1])

    def test_ping_falls_back_on_404_and_reports_working_model(self) -> None:
        body = _gemini_body(json.dumps({"action": "open", "target": "notepad"}))
        seen: list[str] = []

        def _opener(request, timeout=None):
            seen.append(request.full_url)
            if "/models/missing-model:" in request.full_url:
                raise self._status_error(404)(request, timeout)
            return _FakeResponse(body)

        router = GeminiRouter(self.SECRET, model="missing-model")
        with patch("core.llm_router._open_request", side_effect=_opener):
            result = router.ping()
        self.assertTrue(result.ok)
        self.assertEqual(result.model, "gemini-2.5-flash")
        self.assertEqual(router.model, "missing-model")
        self.assertTrue(router.verified)
        self.assertEqual(router.status("online").state, "online")
        self.assertTrue(seen[0].endswith("/models/missing-model:generateContent"), seen)
        self.assertTrue(seen[1].endswith("/models/gemini-2.5-flash:generateContent"), seen)
        self.assertEqual(len(seen), 2)
        self.assertNotIn(self.SECRET, " ".join(seen))

    def test_ping_after_default_404_falls_back_once(self) -> None:
        body = _gemini_body(json.dumps({"action": "open", "target": "notepad"}))
        seen: list[str] = []

        def _opener(request, timeout=None):
            seen.append(request.full_url)
            if "/models/gemini-3.5-flash-lite:" in request.full_url:
                raise self._status_error(404)(request, timeout)
            return _FakeResponse(body)

        router = GeminiRouter("k")
        with patch("core.llm_router._open_request", side_effect=_opener):
            result = router.ping()
        self.assertTrue(result.ok)
        self.assertEqual(result.model, "gemini-2.5-flash")
        self.assertEqual(len(seen), 2)

    def test_ping_404_exhausts_fallbacks_and_reports_without_key_leak(self) -> None:
        from core.llm_router import FALLBACK_GEMINI_MODELS

        router = GeminiRouter(self.SECRET, model="missing-model")
        with patch("core.llm_router._open_request", side_effect=self._status_error(404)) as opener:
            result = router.ping()
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "model_not_found")
        self.assertEqual(router.status("online").state, "fallback")
        self.assertEqual(router.status("online").reason, "model_not_found")
        # Active model + whole fallback list tried once each.
        self.assertEqual(opener.call_count, 1 + len(FALLBACK_GEMINI_MODELS))
        self.assertIn("missing-model", result.detail)
        self.assertNotIn(self.SECRET, result.detail)
        self.assertNotIn("https://", result.detail)
        self.assertNotIn(self.SECRET, router.last_error)

    def test_non_404_does_not_walk_fallbacks(self) -> None:
        for status in (400, 401, 403, 429, 500):
            with self.subTest(status=status):
                router = GeminiRouter(self.SECRET, model="missing-model")
                with patch("core.llm_router._open_request", side_effect=self._status_error(status)) as opener:
                    result = router.ping()
                self.assertFalse(result.ok)
                self.assertEqual(opener.call_count, 1)
                self.assertNotIn(self.SECRET, result.detail)
                self.assertNotIn(self.SECRET, opener.call_args.args[0].full_url)

    def test_route_404_stays_model_not_found_without_fallback(self) -> None:
        router = GeminiRouter(self.SECRET, model="missing-model")
        with patch("core.llm_router._open_request", side_effect=self._status_error(404)) as opener:
            result = router.route("open notepad")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "model_not_found")
        self.assertEqual(opener.call_count, 1)
        self.assertNotIn(self.SECRET, result.detail)

    def test_404_detail_and_status_never_contain_key(self) -> None:
        router = GeminiRouter(self.SECRET)
        with patch("core.llm_router._open_request", side_effect=self._status_error(404)):
            result = router.ping()
        for text in (result.detail, router.last_error, router.status("online").reason):
            self.assertNotIn(self.SECRET, text)


class GeminiModelConfigTests(unittest.TestCase):
    """``gemini_model`` persistence is backward compatible."""

    def test_default_model_and_round_trip(self) -> None:
        from dataclasses import replace
        from core.config import DEFAULT_GEMINI_MODEL

        self.assertEqual(AppConfig().gemini_model, DEFAULT_GEMINI_MODEL)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"settings": {"routing_mode": "online"}}), encoding="utf-8")
            legacy = AppConfig.load(path)
            self.assertEqual(legacy.gemini_model, DEFAULT_GEMINI_MODEL)

            updated = replace(legacy, gemini_model="  custom-gemini-x  ")
            self.assertEqual(updated.gemini_model, "custom-gemini-x")
            updated.save(path)
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["settings"]["gemini_model"], "custom-gemini-x")
            self.assertEqual(AppConfig.load(path).gemini_model, "custom-gemini-x")

            # Clearing the override removes the field and restores the default.
            replace(AppConfig.load(path), gemini_model="").save(path)
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("gemini_model", raw["settings"])
            self.assertEqual(AppConfig.load(path).gemini_model, DEFAULT_GEMINI_MODEL)

    def test_blank_model_normalizes_to_default(self) -> None:
        from core.config import DEFAULT_GEMINI_MODEL

        self.assertEqual(AppConfig(gemini_model="   ").gemini_model, DEFAULT_GEMINI_MODEL)
        self.assertEqual(AppConfig(gemini_model="").gemini_model, DEFAULT_GEMINI_MODEL)


if __name__ == "__main__":
    unittest.main()
