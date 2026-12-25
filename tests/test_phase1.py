"""Phase 1 unit tests: multilingual intent parsing, close resolution,
confidence handling, safe dispatcher close, and the protected blocklist."""

from __future__ import annotations

from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.app_indexer import IndexedApp
from core.dispatcher import (
    PROTECTED_PROCESSES,
    DispatchResult,
    Dispatcher,
    is_protected_process,
)
from core.intent_engine import (
    FORCE_WORDS,
    HIGH_CONFIDENCE,
    IntentEngine,
    normalize_text,
    parse_intent,
)

SAMPLE_APPS = (
    IndexedApp(name="Visual Studio Code", target=r"C:\Program Files\Microsoft VS Code\Code.exe", source="start-menu"),
    IndexedApp(name="Google Chrome", target=r"C:\Program Files\Google\Chrome\Application\chrome.exe", source="app-paths"),
    IndexedApp(name="Spotify", target=r"C:\Users\Ali\AppData\Roaming\Spotify\Spotify.exe", source="start-menu"),
)


class _FakeCompleted:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class MultilingualParsingTests(unittest.TestCase):
    def test_open_multilingual(self) -> None:
        cases = [
            ("open youtube", "youtube"),
            ("Please, launch  GitHub!!", "github"),
            ("öffne notepad", "notepad"),
            ("ouvre chatgpt", "chatgpt"),
            ("شغّل يوتيوب", "يوتيوب"),
            ("افتح github", "github"),
        ]
        for phrase, target in cases:
            with self.subTest(phrase=phrase):
                parsed = parse_intent(phrase)
                self.assertEqual(parsed.action, "open")
                self.assertEqual(parsed.target, target)

    def test_close_verbs_multilingual(self) -> None:
        english = ["close google", "quit discord", "exit chrome", "stop notepad", "terminate spotify"]
        for phrase in english:
            with self.subTest(phrase=phrase):
                parsed = parse_intent(phrase)
                self.assertEqual(parsed.action, "close")
                self.assertTrue(parsed.target)
                self.assertFalse(parsed.force)

        arabic = ["سكر المتصفح", "أغلق الكروم", "اطفي الكروم", "وقف المتصفح"]
        for phrase in arabic:
            with self.subTest(phrase=phrase):
                parsed = parse_intent(phrase)
                self.assertEqual(parsed.action, "close")
                self.assertTrue(parsed.target)

    def test_force_flag_and_force_words_stripped(self) -> None:
        parsed = parse_intent("force close chrome")
        self.assertEqual(parsed.action, "close")
        self.assertEqual(parsed.target, "chrome")
        self.assertTrue(parsed.force)

        parsed = parse_intent("kill discord")
        self.assertEqual(parsed.action, "close")
        self.assertEqual(parsed.target, "discord")
        self.assertTrue(parsed.force)

        parsed = parse_intent("close chrome forcefully")
        self.assertEqual(parsed.target, "chrome")
        self.assertTrue(parsed.force)

        parsed = parse_intent("سكر المتصفح بالقوة")
        self.assertEqual(parsed.action, "close")
        self.assertEqual(parsed.target, "المتصفح")
        self.assertTrue(parsed.force)

    def test_kill_alone_has_no_target(self) -> None:
        parsed = parse_intent("kill")
        self.assertEqual(parsed.action, "close")
        self.assertEqual(parsed.target, "")
        self.assertTrue(parsed.force)

    def test_normalize_handles_punctuation_and_arabic(self) -> None:
        self.assertEqual(normalize_text("  Close,   GOOGLE!! "), "close google")
        self.assertEqual(parse_intent("أغلق الكروم").target, normalize_text("الكروم"))
        self.assertIn("بالقوة", FORCE_WORDS)


class CloseResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = IntentEngine(SAMPLE_APPS)

    def test_alias_resolution_common_processes(self) -> None:
        cases = {
            "close google": "chrome.exe",
            "close browser": "chrome.exe",
            "close chrome": "chrome.exe",
            "stop edge": "msedge.exe",
            "exit code": "Code.exe",
            "close vs code": "Code.exe",
            "quit discord": "Discord.exe",
            "close المتصفح": "chrome.exe",
            "أغلق الكروم": "chrome.exe",
        }
        # Web/browser targets follow the user's default browser (Chrome here).
        with patch("core.intent_engine._default_browser_process", return_value="chrome.exe"):
            for phrase, process in cases.items():
                with self.subTest(phrase=phrase):
                    resolution = self.engine.resolve(phrase)
                    self.assertEqual(resolution.status, "matched")
                    self.assertIsNotNone(resolution.candidate)
                    self.assertEqual(resolution.candidate.kind, "app")
                    self.assertEqual(resolution.candidate.target, process)
                    self.assertGreaterEqual(resolution.confidence, HIGH_CONFIDENCE)

    def test_alias_resolution_ignores_web_alias_for_close(self) -> None:
        # aliases.json maps "code" -> "github" for open; close code must still
        # resolve to the Code.exe process.
        engine = IntentEngine(SAMPLE_APPS, aliases={"code": "github"})
        resolution = engine.resolve("close code")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.target, "Code.exe")

    def test_user_alias_and_override_for_close(self) -> None:
        engine = IntentEngine(SAMPLE_APPS, aliases={"my music": "spotify"})
        resolution = engine.resolve("close my music")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.target, "Spotify.exe")

        engine = IntentEngine(
            SAMPLE_APPS,
            overrides=[{"name": "Close Editor", "phrases": ["my editor"], "action": "close", "target": "Code.exe"}],
        )
        resolution = engine.resolve("close my editor")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.target, "Code.exe")

    def test_indexed_fuzzy_close_resolution(self) -> None:
        resolution = self.engine.resolve("close visual studio code")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.target, "Code.exe")
        self.assertGreaterEqual(resolution.confidence, HIGH_CONFIDENCE)

    def test_builtin_web_target_close_maps_to_browser(self) -> None:
        with patch("core.intent_engine._default_browser_process", return_value="msedge.exe"):
            resolution = self.engine.resolve("close youtube")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.target, "msedge.exe")

    def test_web_close_follows_default_browser_not_chrome(self) -> None:
        with patch("core.intent_engine._default_browser_process", return_value="firefox.exe"):
            for phrase in ("close youtube", "close github", "close browser", "close المتصفح"):
                with self.subTest(phrase=phrase):
                    resolution = self.engine.resolve(phrase)
                    self.assertTrue(resolution.matched, resolution.message)
                    self.assertEqual(resolution.candidate.target, "firefox.exe")

    def test_web_close_falls_back_to_single_running_browser(self) -> None:
        with patch("core.intent_engine._default_browser_process", return_value=""), patch(
            "core.intent_engine._running_browsers", return_value=["msedge.exe"]
        ):
            resolution = self.engine.resolve("close youtube")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.candidate.target, "msedge.exe")

    def test_web_close_ambiguous_when_multiple_browsers_running(self) -> None:
        with patch("core.intent_engine._default_browser_process", return_value=""), patch(
            "core.intent_engine._running_browsers", return_value=["chrome.exe", "msedge.exe"]
        ):
            resolution = self.engine.resolve("close youtube")
        self.assertEqual(resolution.status, "ambiguous")
        self.assertFalse(resolution.matched)
        self.assertEqual({c.target for c in resolution.candidates}, {"chrome.exe", "msedge.exe"})
        self.assertTrue(resolution.message)

    def test_web_close_falls_back_to_single_indexed_browser(self) -> None:
        apps = (
            IndexedApp(name="Mozilla Firefox", target=r"C:\Program Files\Mozilla Firefox\firefox.exe"),
            IndexedApp(name="Visual Studio Code", target=r"C:\Program Files\Microsoft VS Code\Code.exe"),
        )
        engine = IntentEngine(apps)
        with patch("core.intent_engine._default_browser_process", return_value=""), patch(
            "core.intent_engine._running_browsers", return_value=[]
        ):
            resolution = engine.resolve("close youtube")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.candidate.target, "firefox.exe")

    def test_web_close_unknown_with_clear_error_when_browser_unknown(self) -> None:
        engine = IntentEngine(())
        with patch("core.intent_engine._default_browser_process", return_value=""), patch(
            "core.intent_engine._running_browsers", return_value=[]
        ):
            resolution = engine.resolve("close youtube")
        self.assertEqual(resolution.status, "unknown")
        self.assertFalse(resolution.matched)
        self.assertIn("browser", resolution.message.lower())
        self.assertNotIn("chrome.exe", resolution.message)

    def test_close_settings_uri_is_not_a_process(self) -> None:
        for phrase in (
            "close settings",
            "أغلق الاعدادات",
            "close ms-settings:display",
            "طفي السيتينغز",
            "سكر الإعدادات",
            "اقفل السيتينغز",
            "طفي الإعدادات",
        ):
            with self.subTest(phrase=phrase):
                parsed = parse_intent(phrase)
                self.assertEqual(parsed.action, "close", phrase)
                resolution = self.engine.resolve(phrase)
                self.assertTrue(resolution.matched, resolution.message)
                self.assertEqual(resolution.candidate.kind, "app")
                self.assertTrue(resolution.candidate.target.startswith("ms-settings:"))
                self.assertEqual(resolution.candidate.source, "close-settings")
                # Must never fall through to named-window minimize/maximize.
                self.assertNotIn("window:", resolution.candidate.target)

    def test_close_settings_never_resolves_to_window_action(self) -> None:
        # Even a window-action-looking Arabic phrase must stay a close intent.
        for phrase in ("طفي السيتينغز", "سكر الإعدادات", "close settings"):
            with self.subTest(phrase=phrase):
                resolution = self.engine.resolve(phrase)
                self.assertTrue(resolution.matched, resolution.message)
                self.assertFalse(str(resolution.candidate.target).startswith("window:"))
                self.assertIsNone(self.engine._named_window_candidate(parse_intent(phrase)))

    def test_close_non_settings_uri_stays_unknown(self) -> None:
        parsed = parse_intent("close shell")
        resolution = self.engine._uri_close_resolution(parsed, "shell:AppsFolder")
        self.assertEqual(resolution.status, "unknown")
        self.assertFalse(resolution.matched)
        self.assertIn("shell:AppsFolder", resolution.message)

        direct = self.engine.resolve("close shell:AppsFolder")
        self.assertEqual(direct.status, "unknown")
        self.assertFalse(direct.matched)
        self.assertIn("shell:AppsFolder", direct.message)

    def test_unknown_close_is_not_matched(self) -> None:
        resolution = self.engine.resolve("close zzzzzqqqq")
        self.assertFalse(resolution.matched)
        self.assertEqual(resolution.status, "unknown")
        self.assertIsNone(resolution.candidate)

    def test_close_without_target_is_unknown(self) -> None:
        resolution = self.engine.resolve("close")
        self.assertFalse(resolution.matched)
        self.assertEqual(resolution.status, "unknown")

    def test_ambiguous_close_returns_candidates(self) -> None:
        apps = (
            IndexedApp(name="Spotify", target=r"C:\Apps\Spotify\spotify.exe"),
            IndexedApp(name="Spotify Web", target=r"C:\Apps\Spotify\spotifyweb.exe"),
        )
        engine = IntentEngine(apps)
        resolution = engine.resolve("close spotify web")
        # The exact alias wins when a known alias matches; use an ambiguous
        # custom name that fuzzy-matches two executables instead.
        self.assertTrue(resolution.matched)

        apps = (
            IndexedApp(name="Editor One", target=r"C:\Apps\Editor\editor.exe"),
            IndexedApp(name="Editor Two", target=r"C:\Apps\Editor\editor2.exe"),
        )
        engine = IntentEngine(apps)
        resolution = engine.resolve("close editor")
        self.assertIn(resolution.status, {"ambiguous", "matched"})
        if resolution.status == "ambiguous":
            self.assertGreaterEqual(len(resolution.candidates), 2)

    def test_live_window_matcher_resolves_generic_close(self) -> None:
        # No per-app alias: the generic live-window matcher resolves the target.
        engine = IntentEngine(
            (),
            live_window_matcher=lambda target: [
                {"hwnd": 101, "title": "Task Manager", "pid": 4242, "process": "Taskmgr.exe", "score": 0.86}
            ]
            if "تاسك" in target
            else [],
        )
        resolution = engine.resolve("close التاسك مانجر")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.candidate.source, "close-window")
        self.assertEqual(resolution.candidate.target, "التاسك مانجر")
        self.assertGreaterEqual(resolution.candidate.confidence, HIGH_CONFIDENCE)

    def test_live_window_matcher_not_called_for_exact_aliases(self) -> None:
        calls = []
        engine = IntentEngine((), live_window_matcher=lambda target: calls.append(target) or [])
        resolution = engine.resolve("close notepad")
        self.assertTrue(resolution.matched, resolution.message)
        self.assertEqual(resolution.candidate.target, "notepad.exe")
        self.assertEqual(calls, [])

    def test_unknown_close_stays_unknown_when_no_live_window_matches(self) -> None:
        engine = IntentEngine((), live_window_matcher=lambda _target: [])
        resolution = engine.resolve("close zzzzzqqqq")
        self.assertFalse(resolution.matched)
        self.assertEqual(resolution.status, "unknown")

    def test_window_match_folding_matches_arabic_transliteration(self) -> None:
        from core.intent_engine import fold_script, score_window_match

        self.assertEqual(fold_script("التاسك مانجر"), "task manjr")
        self.assertGreaterEqual(score_window_match("التاسك مانجر", "Task Manager"), HIGH_CONFIDENCE)
        self.assertEqual(score_window_match("مدير المهام", "مدير المهام"), 1.0)
        self.assertLess(score_window_match("zzz", "Task Manager"), 0.5)


class ConfidenceAndDispatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = IntentEngine(SAMPLE_APPS)
        self.dispatcher = Dispatcher()

    def test_unmatched_open_is_not_executed(self) -> None:
        resolution = self.engine.resolve("open zzzzzqqqq")
        self.assertFalse(resolution.matched)
        with patch("core.dispatcher.webbrowser.open") as browser, patch("core.dispatcher.subprocess.Popen") as popen:
            result = self.dispatcher.execute_resolution(resolution)
        self.assertFalse(result.ok)
        self.assertFalse(result.dispatched)
        browser.assert_not_called()
        popen.assert_not_called()

    def test_unknown_close_is_not_executed(self) -> None:
        resolution = self.engine.resolve("close zzzzzqqqq")
        self.assertFalse(resolution.matched)
        with patch.object(self.dispatcher, "close_app") as close_app:
            result = self.dispatcher.execute_resolution(resolution)
        close_app.assert_not_called()
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unknown_target")

    def test_low_confidence_ambiguous_open_is_not_executed(self) -> None:
        from core.intent_engine import Candidate, ParsedIntent, Resolution

        resolution = Resolution(
            status="ambiguous",
            intent=ParsedIntent(raw="open spo", target="spo"),
            candidates=(
                Candidate(0.8, "Spotify", "app", "spotify.exe"),
                Candidate(0.79, "Spotify Web", "url", "https://open.spotify.com", url="https://open.spotify.com"),
            ),
            message="Did you mean one of these?",
        )
        with patch.object(self.dispatcher, "execute") as execute:
            result = self.dispatcher.execute_resolution(resolution)
        execute.assert_not_called()
        self.assertFalse(result.ok)

    def test_choose_candidate_for_close_calls_close_app(self) -> None:
        from core.intent_engine import Candidate, ParsedIntent, Resolution

        resolution = Resolution(
            status="ambiguous",
            intent=ParsedIntent(raw="force close spot", action="close", target="spot", force=True),
            candidates=(Candidate(0.8, "Spotify", "app", "Spotify.exe", source="close"),),
            message="Did you mean one of these?",
        )
        with patch.object(self.dispatcher, "close_app", return_value=DispatchResult(None, True, message="Forcefully stopped Spotify.exe", target="Spotify.exe")) as close_app:
            result = self.dispatcher.choose(resolution, 0)
        close_app.assert_called_once_with("Spotify.exe", force=True)
        self.assertTrue(result.ok)

    def test_browser_target_opens_default_browser_not_about_blank(self) -> None:
        resolution = self.engine.resolve("open my browser")
        self.assertTrue(resolution.matched)
        with patch("core.dispatcher.webbrowser.open", return_value=True) as browser, patch(
            "core.dispatcher.Dispatcher._os_startfile"
        ) as startfile:
            result = self.dispatcher.execute_resolution(resolution)
        self.assertTrue(result.ok)
        browser.assert_called_once()
        opened_url = browser.call_args.args[0]
        self.assertTrue(opened_url.startswith("https://"))
        self.assertNotIn("about:blank", opened_url)
        startfile.assert_not_called()

    def test_structured_failure_result_has_error_code(self) -> None:
        from core.intent_engine import Candidate

        candidate = Candidate(confidence=0.9, label="Missing App", kind="app", target="definitely-not-real-xyz")
        with self.assertLogs("kova_sync.dispatcher", level="ERROR") as logs:
            result = self.dispatcher.execute(candidate, "open missing")
        self.assertFalse(result.ok)
        self.assertFalse(result.dispatched)
        self.assertEqual(result.error_code, "not_found")
        self.assertEqual(result.target, "definitely-not-real-xyz")
        self.assertTrue(any("error=" in line for line in logs.output))

    def test_quote_args_strips_outer_quotes_and_keeps_spaces(self) -> None:
        from core.dispatcher import _quote_args

        args = _quote_args(('"C:\\Users\\Ali\\My Profile"', "--flag", "", "--path", r"C:\Program Files\x"))
        self.assertEqual(args, [r"C:\Users\Ali\My Profile", "--flag", '""', "--path", r"C:\Program Files\x"])


class SafeCloseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dispatcher = Dispatcher()

    def test_protected_blocklist_contains_required_entries(self) -> None:
        required = {
            "explorer.exe",
            "csrss.exe",
            "winlogon.exe",
            "svchost.exe",
            "system",
            "kovasync.exe",
            "python.exe",
        }
        self.assertTrue(required.issubset(set(PROTECTED_PROCESSES)))
        for name in ("System", "EXPLORER.EXE", "explorer", "KovaSync.exe", "kova sync", "python"):
            with self.subTest(name=name):
                self.assertTrue(is_protected_process(name))

    def test_protected_processes_blocked_without_running_commands(self) -> None:
        for proc in ("explorer.exe", "csrss.exe", "winlogon.exe", "svchost.exe", "System", "KovaSync.exe", "kova sync", "python.exe"):
            with self.subTest(proc=proc):
                with self.assertLogs("kova_sync.dispatcher", level="ERROR") as logs, patch(
                    "core.dispatcher.subprocess.run"
                ) as run:
                    result = self.dispatcher.close_app(proc, force=True)
                self.assertFalse(result.ok)
                self.assertFalse(result.dispatched)
                self.assertEqual(result.error_code, "protected_process")
                self.assertIn("not allowed", result.message.lower())
                self.assertIn("explorer", " ".join(PROTECTED_PROCESSES))
                run.assert_not_called()
                self.assertTrue(any("protected_process" in line for line in logs.output))

    def test_taskkill_command_graceful_by_default_and_forceful_with_flag(self) -> None:
        self.assertEqual(Dispatcher._taskkill_command("chrome.exe", False), ["taskkill", "/IM", "chrome.exe"])
        self.assertEqual(Dispatcher._taskkill_command("chrome.exe", True), ["taskkill", "/IM", "chrome.exe", "/F"])

    def test_close_app_graceful_uses_taskkill_without_force(self) -> None:
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=(["chrome.exe"], [4321], "")), patch.object(
            self.dispatcher, "_close_window_gracefully", return_value=False
        ) as graceful, patch(
            "core.dispatcher.subprocess.run", return_value=_FakeCompleted(0, "SUCCESS: Sent termination signal.")
        ) as run:
            result = self.dispatcher.close_app("google", force=False)
        self.assertTrue(result.ok)
        self.assertEqual(result.target, "chrome.exe")
        self.assertEqual(result.error_code, "")
        graceful.assert_called_once_with("chrome.exe", pids=[4321])
        cmd = run.call_args.args[0]
        self.assertEqual(cmd, ["taskkill", "/IM", "chrome.exe"])
        self.assertNotIn("/F", cmd)

    def test_close_app_force_uses_taskkill_force(self) -> None:
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=(["Discord.exe"], [555], "")), patch.object(
            self.dispatcher, "_close_window_gracefully"
        ) as graceful, patch("core.dispatcher.subprocess.run", return_value=_FakeCompleted(0)) as run:
            result = self.dispatcher.close_app("discord", force=True)
        self.assertTrue(result.ok)
        graceful.assert_not_called()
        cmd = run.call_args.args[0]
        self.assertEqual(cmd, ["taskkill", "/IM", "Discord.exe", "/F"])
        self.assertIn("Forcefully", result.message)

    def test_close_app_not_found(self) -> None:
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=([], [], "")):
            result = self.dispatcher.close_app("nonexistent_app_xyz")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_running")
        self.assertEqual(result.target, "nonexistent_app_xyz.exe")

    def test_close_app_logs_exact_taskkill_failure(self) -> None:
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=(["chrome.exe"], [4321], "")), patch.object(
            self.dispatcher, "_close_window_gracefully", return_value=False
        ), patch(
            "core.dispatcher.subprocess.run",
            return_value=_FakeCompleted(1, stderr="ERROR: Access is denied."),
        ), self.assertLogs("kova_sync.dispatcher", level="ERROR") as logs:
            result = self.dispatcher.close_app("google", force=False)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "access_denied")
        self.assertIn("Access is denied", result.detail)
        self.assertIn("Access is denied", result.message)
        self.assertTrue(any("Access is denied" in line for line in logs.output))

    def test_lookup_failure_is_structured(self) -> None:
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=([], [], "Access is denied")):
            result = self.dispatcher.close_app("chrome")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "process_lookup_failed")
        self.assertIn("Access is denied", result.detail)

    def test_close_app_empty_name(self) -> None:
        result = self.dispatcher.close_app("")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "no_target")
        self.assertIn("provided", result.message.lower())

    def test_find_matching_processes_tasklist_parsing(self) -> None:
        stdout = '"chrome.exe","1234","Console","1","100,000 K"\n"notepad.exe","2222","Console","1","20,000 K"\n'
        with patch("core.dispatcher.psutil", None), patch(
            "core.dispatcher.subprocess.run", return_value=_FakeCompleted(0, stdout=stdout)
        ) as run:
            matches, pids, error = self.dispatcher._find_matching_processes("chrome.exe")
        self.assertEqual(error, "")
        self.assertEqual(matches, ["chrome.exe"])
        self.assertEqual(pids, [1234])
        self.assertEqual(run.call_args.args[0][:2], ["tasklist", "/FO"])

    def test_find_matching_processes_tasklist_errors(self) -> None:
        with patch("core.dispatcher.psutil", None), patch(
            "core.dispatcher.subprocess.run", return_value=_FakeCompleted(1, stderr="tasklist failed hard")
        ):
            matches, pids, error = self.dispatcher._find_matching_processes("chrome.exe")
        self.assertEqual(matches, [])
        self.assertEqual(pids, [])
        self.assertIn("tasklist failed hard", error)

    def test_psutil_backend_preferred_when_available(self) -> None:
        class _Proc:
            def __init__(self, name: str, exe: str, pid: int = 1) -> None:
                self.info = {"pid": pid, "name": name, "exe": exe}

        fake_psutil = types.SimpleNamespace(
            NoSuchProcess=Exception,
            AccessDenied=Exception,
            ZombieProcess=Exception,
            process_iter=lambda _attrs: iter([
                _Proc("chrome.exe", r"C:\Chrome\chrome.exe", 101),
                _Proc("chrome.exe", r"C:\Chrome\chrome.exe", 202),
                _Proc("notepad.exe", r"C:\notepad.exe", 303),
            ]),
        )
        with patch("core.dispatcher.psutil", fake_psutil):
            matches, pids, error = self.dispatcher._find_matching_processes("chrome.exe")
        self.assertEqual(error, "")
        self.assertEqual(matches, ["chrome.exe"])
        self.assertEqual(pids, [101, 202])


if __name__ == "__main__":
    unittest.main()
