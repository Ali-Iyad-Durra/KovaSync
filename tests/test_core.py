"""Unit tests for the intent-driven Kova Sync core."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.app_indexer import AppIndex, IndexedApp, _clean_name, _dedupe, _split_arguments
from core.dispatcher import ActionDispatcher, DispatchResult, Dispatcher
from core.intent_engine import (
    HIGH_CONFIDENCE,
    IntentEngine,
    parse_intent,
    normalize_text,
    score_match,
)
from core.config import (
    AppConfig,
    UI_LOCALE_SPEECH_LANGUAGES,
    VoiceCommand,
    speech_language_for_locale,
)
from core.targets import BUILTIN_TARGETS, builtin_matching, ensure_url, find_builtin, get_builtin, is_url
from locales.translations import LOCALES, SUPPORTED_LOCALES, TRANSLATIONS, locale_meta, translate


SAMPLE_APPS = (
    IndexedApp(name="Visual Studio Code", target=r"C:\Program Files\Microsoft VS Code\Code.exe", source="start-menu"),
    IndexedApp(name="Google Chrome", target=r"C:\Program Files\Google\Chrome\Application\chrome.exe", source="app-paths"),
    IndexedApp(name="Spotify", target=r"C:\Users\Ali\AppData\Roaming\Spotify\Spotify.exe", source="start-menu"),
    IndexedApp(name="Steam", target=r"C:\Program Files (x86)\Steam\steam.exe", source="start-menu"),
)


class ConfigTests(unittest.TestCase):
    def test_default_config_loads(self) -> None:
        config = AppConfig.load(ROOT / "config.json")
        self.assertEqual(config.camera_index, 0)
        self.assertFalse(config.allow_shell_commands)
        self.assertEqual(len(config.commands), 0)
        # Optional aliases.json in the project root is picked up.
        self.assertIn("my music", config.aliases)

    def test_malformed_config_raises_readable_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bad.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                AppConfig.load(path)
            self.assertIn("bad.json", str(ctx.exception))

    def test_inline_aliases_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(
                json.dumps(
                    {
                        "aliases": {"my code": "Visual Studio Code"},
                        "commands": [
                            {"phrases": "hello kova", "action": "app", "target": "calc", "args": "--x"}
                        ],
                    }
                ),
                encoding="utf-8",
            )
            config = AppConfig.load(path)
            self.assertEqual(config.aliases["my code"], "Visual Studio Code")
            self.assertEqual(config.commands[0].phrases, ("hello kova",))
            self.assertEqual(config.commands[0].args, ("--x",))

    def test_aliases_file_loads_when_present(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / "aliases.json").write_text(
                json.dumps({"aliases": {"work": "github"}}), encoding="utf-8"
            )
            (base / "config.json").write_text("{}", encoding="utf-8")
            config = AppConfig.load(base / "config.json")
            self.assertEqual(config.aliases.get("work"), "github")

    def test_speech_language_mapping_covers_all_locales(self) -> None:
        self.assertEqual(set(UI_LOCALE_SPEECH_LANGUAGES), set(SUPPORTED_LOCALES))
        expected = {
            "en": "en-US",
            "ar": "ar-SA",
            "fr": "fr-FR",
            "de": "de-DE",
            "es": "es-ES",
            "tr": "tr-TR",
            "ru": "ru-RU",
            "zh": "zh-CN",
        }
        for code, language in expected.items():
            with self.subTest(locale=code):
                self.assertEqual(speech_language_for_locale(code), language)
                self.assertEqual(speech_language_for_locale(code.upper()), language)
        self.assertIsNone(speech_language_for_locale("xx"))
        self.assertIsNone(speech_language_for_locale(""))

    def test_default_ui_language_is_english(self) -> None:
        config = AppConfig.load(ROOT / "config.json")
        self.assertEqual(config.ui_language, "en")
        self.assertEqual(config.speech_language, "en-US")
        self.assertEqual(AppConfig().ui_language, "en")

    def test_persisted_locale_loads_and_syncs_speech_language(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(
                json.dumps({"settings": {"language": "ar"}, "voice": {"language": "en-US"}}),
                encoding="utf-8",
            )
            config = AppConfig.load(path)
        self.assertEqual(config.ui_language, "ar")
        self.assertEqual(config.speech_language, "ar-SA")

    def test_missing_locale_preserves_manual_speech_language(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(
                json.dumps({"voice": {"language": "ru-RU"}}), encoding="utf-8"
            )
            config = AppConfig.load(path)
        self.assertEqual(config.ui_language, "en")
        self.assertEqual(config.speech_language, "ru-RU")

    def test_unknown_locale_falls_back_without_clobbering_speech(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(
                json.dumps({"settings": {"language": "xx"}, "voice": {"language": "de-DE"}}),
                encoding="utf-8",
            )
            config = AppConfig.load(path)
        self.assertEqual(config.ui_language, "en")
        self.assertEqual(config.speech_language, "de-DE")

    def test_with_locale_syncs_supported_and_leaves_unsupported_untouched(self) -> None:
        config = AppConfig(speech_language="en-US")
        for code, language in UI_LOCALE_SPEECH_LANGUAGES.items():
            with self.subTest(locale=code):
                updated = config.with_locale(code)
                self.assertEqual(updated.ui_language, code)
                self.assertEqual(updated.speech_language, language)
        unchanged = config.with_locale("xx")
        self.assertEqual(unchanged.ui_language, "en")
        self.assertEqual(unchanged.speech_language, "en-US")

    def test_direct_non_english_config_keeps_speech_synchronized(self) -> None:
        self.assertEqual(AppConfig(ui_language="ar").speech_language, "ar-SA")
        self.assertEqual(AppConfig(ui_language="zh").speech_language, "zh-CN")
        # English default does not override a manually chosen speech language.
        self.assertEqual(AppConfig(speech_language="ru-RU").speech_language, "ru-RU")

    def test_save_persists_locale_and_speech_preserving_other_keys(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            original = {
                "camera": {"index": 2, "width": 1280},
                "voice": {"language": "en-US", "phrase_time_limit": 7.5},
                "settings": {"allow_shell_commands": True, "start_in_tray": True, "language": "en"},
                "custom": {"keep": "me"},
                "commands": [{"phrases": ["open notes"], "action": "app", "target": "notepad.exe"}],
            }
            path.write_text(json.dumps(original), encoding="utf-8")
            config = AppConfig.load(path)
            target = config.with_locale("ar").save()
            self.assertEqual(target, path.resolve())
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["settings"]["language"], "ar")
            self.assertEqual(saved["voice"]["language"], "ar-SA")
            self.assertEqual(saved["camera"], {"index": 2, "width": 1280})
            self.assertEqual(saved["voice"]["phrase_time_limit"], 7.5)
            self.assertTrue(saved["settings"]["allow_shell_commands"])
            self.assertEqual(saved["custom"], {"keep": "me"})
            self.assertEqual(saved["commands"][0]["target"], "notepad.exe")
            reloaded = AppConfig.load(path)
        self.assertEqual(reloaded.ui_language, "ar")
        self.assertEqual(reloaded.speech_language, "ar-SA")
        self.assertEqual(reloaded.camera_index, 2)
        self.assertTrue(reloaded.allow_shell_commands)

    def test_load_preserves_explicit_non_default_speech_language(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(
                json.dumps({"settings": {"language": "ar"}, "voice": {"language": "fr-FR"}}),
                encoding="utf-8",
            )
            config = AppConfig.load(path)
        self.assertEqual(config.ui_language, "ar")
        self.assertEqual(config.speech_language, "fr-FR")
        self.assertEqual(AppConfig(ui_language="ar", speech_language="fr-FR").speech_language, "fr-FR")

    def test_save_persists_settings_view_options(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(
                json.dumps(
                    {
                        "camera": {"index": 0, "width": 960, "height": 540, "fps": 30},
                        "voice": {"language": "en-US", "phrase_time_limit": 5.0},
                        "settings": {"allow_shell_commands": False, "start_in_tray": False, "language": "en"},
                        "custom": {"keep": "me"},
                    }
                ),
                encoding="utf-8",
            )
            config = AppConfig.load(path)
            updated = replace(
                config,
                camera_index=2,
                camera_fps=60,
                allow_shell_commands=True,
                start_in_tray=True,
                ui_language="ar",
                speech_language="fr-FR",
            )
            updated.save()
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["camera"]["index"], 2)
            self.assertEqual(saved["camera"]["fps"], 60)
            self.assertEqual(saved["camera"]["width"], 960)
            self.assertEqual(saved["camera"]["height"], 540)
            self.assertEqual(saved["settings"]["allow_shell_commands"], True)
            self.assertEqual(saved["settings"]["start_in_tray"], True)
            self.assertEqual(saved["settings"]["language"], "ar")
            self.assertEqual(saved["voice"]["language"], "fr-FR")
            self.assertEqual(saved["custom"], {"keep": "me"})
            reloaded = AppConfig.load(path)
        self.assertEqual(reloaded.camera_index, 2)
        self.assertEqual(reloaded.camera_fps, 60)
        self.assertTrue(reloaded.allow_shell_commands)
        self.assertTrue(reloaded.start_in_tray)
        self.assertEqual(reloaded.ui_language, "ar")
        self.assertEqual(reloaded.speech_language, "fr-FR")

    def test_save_does_not_add_default_camera_keys_when_absent(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(json.dumps({"settings": {"language": "en"}}), encoding="utf-8")
            config = AppConfig.load(path)
            config.with_locale("fr").save()
            saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("camera", saved)


class TargetTests(unittest.TestCase):
    def test_builtin_web_targets_exist(self) -> None:
        for key in ("youtube", "github", "chatgpt", "google"):
            target = get_builtin(key)
            self.assertIsNotNone(target, key)
            self.assertEqual(target.kind, "url")
            self.assertTrue(target.target.startswith("https://"))

    def test_builtin_system_targets_exist(self) -> None:
        for key in ("browser", "calculator", "settings", "file-explorer"):
            self.assertIsNotNone(get_builtin(key), key)

    def test_find_builtin_aliases(self) -> None:
        self.assertEqual(find_builtin("yt").id, "youtube")
        self.assertEqual(find_builtin("my files").id, "file-explorer")
        self.assertEqual(find_builtin("command prompt").id, "terminal")

    def test_is_url_and_ensure_url(self) -> None:
        self.assertTrue(is_url("https://youtube.com/watch?v=1"))
        self.assertTrue(is_url("github.com/openai"))
        self.assertFalse(is_url("youtube"))
        self.assertEqual(ensure_url("github.com"), "https://github.com")
        self.assertEqual(ensure_url("open youtube"), "https://www.google.com/search?q=open+youtube")

    def test_builtin_matching_fuzzy(self) -> None:
        labels = [item.id for item in builtin_matching("yutube")]
        self.assertIn("youtube", labels)


class IntentEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = IntentEngine(SAMPLE_APPS)

    def test_normalize_strips_fillers_and_punctuation(self) -> None:
        self.assertEqual(normalize_text("  Open,   MY Browser!! "), "open my browser")

    def test_parse_intent_en_verbs(self) -> None:
        parsed = parse_intent("Please open youtube")
        self.assertEqual(parsed.action, "open")
        self.assertEqual(parsed.target, "youtube")
        self.assertGreater(parsed.confidence, 0.7)

    def test_parse_intent_multilingual_verbs(self) -> None:
        self.assertEqual(parse_intent("افتح يوتيوب").target, "يوتيوب")
        self.assertEqual(parse_intent("شغّل github").action, "open")
        self.assertEqual(parse_intent("ouvre github").target, "github")

    def test_resolve_builtin_web_target(self) -> None:
        resolution = self.engine.resolve("open youtube")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.kind, "url")
        self.assertEqual(resolution.candidate.url, "https://www.youtube.com")
        self.assertGreaterEqual(resolution.confidence, HIGH_CONFIDENCE)

    def test_resolve_builtin_system_target(self) -> None:
        resolution = self.engine.resolve("open calculator")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.kind, "app")
        self.assertIn("calc", resolution.candidate.target)

    def test_resolve_indexed_app_fuzzy(self) -> None:
        resolution = self.engine.resolve("please open visual studio code")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.label, "Visual Studio Code")
        self.assertIn("Code.exe", resolution.candidate.target)

    def test_resolve_indexed_app_typo(self) -> None:
        resolution = self.engine.resolve("open spotfy")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.label, "Spotify")

    def test_alias_resolution(self) -> None:
        engine = IntentEngine(SAMPLE_APPS, aliases={"my music": "youtube", "code": "Visual Studio Code"})
        res_music = engine.resolve("open my music")
        self.assertTrue(res_music.matched)
        self.assertEqual(res_music.candidate.url, "https://www.youtube.com")
        res_code = engine.resolve("open code")
        self.assertTrue(res_code.matched)
        self.assertEqual(res_code.candidate.label, "Visual Studio Code")

    def test_override_script(self) -> None:
        engine = IntentEngine(
            SAMPLE_APPS,
            overrides=[{"name": "Open Project", "phrases": ["my project"], "action": "app", "target": "explorer.exe", "args": ["C:\\Projects"]}],
        )
        resolution = engine.resolve("open my project")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.target, "explorer.exe")
        self.assertEqual(resolution.candidate.arguments, ("C:\\Projects",))

    def test_explicit_url(self) -> None:
        resolution = self.engine.resolve("open https://example.org/path")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.url, "https://example.org/path")

    def test_search_fallback_for_unknown(self) -> None:
        resolution = self.engine.resolve("search for best coffee")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.kind, "search")
        self.assertTrue(resolution.candidate.url.startswith("https://www.google.com/search?q="))

    def test_unknown_without_search_shows_candidate_only(self) -> None:
        resolution = self.engine.resolve("open zzzzzqqqq")
        self.assertFalse(resolution.matched)
        self.assertIn(resolution.status, {"ambiguous", "unknown"})

    def test_score_match_bounds(self) -> None:
        self.assertEqual(score_match("github", "GitHub"), 1.0)
        self.assertGreater(score_match("spotfy", "Spotify"), 0.6)
        self.assertLess(score_match("spotfy", "Calculator"), 0.5)


class DispatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = IntentEngine(SAMPLE_APPS)
        self.dispatcher = Dispatcher()

    def test_url_uses_default_browser(self) -> None:
        resolution = self.engine.resolve("open youtube")
        with patch("core.dispatcher.webbrowser.open", return_value=True) as browser:
            result = self.dispatcher.execute_resolution(resolution)
        self.assertTrue(result.dispatched)
        browser.assert_called_once_with("https://www.youtube.com")

    def test_explicit_url_launch(self) -> None:
        resolution = self.engine.resolve("open https://example.org/path")
        with patch("core.dispatcher.webbrowser.open", return_value=True) as browser:
            result = self.dispatcher.execute_resolution(resolution)
        self.assertTrue(result.dispatched)
        browser.assert_called_once_with("https://example.org/path")

    def test_app_execution_with_spaces(self) -> None:
        resolution = self.engine.resolve("open visual studio code")
        with patch.object(self.dispatcher, "resolve_executable", return_value=r"C:\Program Files\Microsoft VS Code\Code.exe"), patch(
            "core.dispatcher.subprocess.Popen"
        ) as popen:
            result = self.dispatcher.execute_resolution(resolution)
        self.assertTrue(result.dispatched)
        popen.assert_called_once()
        args, kwargs = popen.call_args
        self.assertEqual(args[0], [r"C:\Program Files\Microsoft VS Code\Code.exe"])
        self.assertFalse(kwargs["shell"])

    def test_app_resolution_via_app_paths_registry(self) -> None:
        edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        with patch("core.dispatcher.shutil.which", return_value=None), patch(
            "core.dispatcher.Dispatcher._app_path_from_registry", return_value=edge
        ):
            self.assertEqual(self.dispatcher.resolve_executable("msedge"), edge)

    def test_lnk_launch_uses_os_startfile(self) -> None:
        resolution = self.engine.resolve("open spotify")
        result_candidate = resolution.candidate
        from core.intent_engine import Candidate

        lnk_candidate = Candidate(
            confidence=0.95,
            label="Spotify",
            kind="app",
            target=r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Spotify.lnk",
            source="start-menu",
        )
        _ = result_candidate
        with patch("core.dispatcher.Dispatcher._os_startfile") as startfile:
            result = self.dispatcher.execute(lnk_candidate, "open spotify")
        self.assertTrue(result.dispatched)
        startfile.assert_called_once()
        self.assertTrue(startfile.call_args.args[0].endswith("Spotify.lnk"))

    def test_shell_commands_disabled_by_default(self) -> None:
        engine = IntentEngine(overrides=[{"name": "Wipe", "phrases": ["wipe"], "action": "shell", "target": "echo hi"}])
        resolution = engine.resolve("wipe")
        result = self.dispatcher.execute_resolution(resolution)
        self.assertFalse(result.dispatched)
        self.assertIn("disabled", result.detail.lower())

    def test_shell_allowlist_blocks_unsafe(self) -> None:
        dispatcher = Dispatcher(allow_shell_commands=True)
        engine = IntentEngine(overrides=[{"name": "Bad", "phrases": ["bad"], "action": "shell", "target": "del /f /q everything"}])
        result = dispatcher.execute_resolution(engine.resolve("bad"))
        self.assertFalse(result.dispatched)
        self.assertIn("allowed command set", result.detail.lower())

    def test_failure_is_logged_and_returned(self) -> None:
        from core.intent_engine import Candidate

        candidate = Candidate(confidence=0.9, label="Missing App", kind="app", target="definitely-not-a-real-app-xyz")
        with self.assertLogs("kova_sync.dispatcher", level="ERROR") as logs:
            result = self.dispatcher.execute(candidate, "open missing app")
        self.assertFalse(result.dispatched)
        self.assertIn("Could not run", result.message)
        self.assertTrue(any("error=" in line for line in logs.output))

    def test_success_logs_target_and_confidence(self) -> None:
        resolution = self.engine.resolve("open github")
        with self.assertLogs("kova_sync.dispatcher", level="INFO") as logs:
            with patch("core.dispatcher.webbrowser.open", return_value=True):
                self.dispatcher.execute_resolution(resolution)
        joined = " ".join(logs.output)
        self.assertIn("https://github.com", joined)
        self.assertIn("confidence=", joined)


class CloseIntentTests(unittest.TestCase):
    """Unit tests for close/quit application voice command parsing and dispatch."""

    def setUp(self) -> None:
        from core.intent_engine import IntentEngine
        from core.dispatcher import Dispatcher

        self.engine = IntentEngine(include_builtins=False)
        self.dispatcher = Dispatcher()

    def test_parse_intent_close_verb(self) -> None:
        """Parsing close with English and multilingual verbs."""
        r = parse_intent("close google")
        self.assertEqual(r.action, "close")
        self.assertEqual(r.target, "google")
        r = parse_intent("quit discord")
        self.assertEqual(r.action, "close")
        self.assertEqual(r.target, "discord")
        r = parse_intent("exit chrome")
        self.assertEqual(r.action, "close")
        self.assertEqual(r.target, "chrome")
        r = parse_intent("stop notepad")
        self.assertEqual(r.action, "close")
        self.assertEqual(r.target, "notepad")
        # Arabic
        r = parse_intent("سكر المتصفح")
        self.assertEqual(r.action, "close")
        self.assertEqual(r.target, "المتصفح")
        r = parse_intent("أغلق الكروم")
        self.assertEqual(r.action, "close")
        # Multilingual
        r = parse_intent("fermer Chrome")
        self.assertEqual(r.action, "close")
        r = parse_intent("schließen Edge")
        self.assertEqual(r.action, "close")

    def test_parse_intent_close_with_force_flag(self) -> None:
        """close/quit with explicit force/kill flag."""
        r = parse_intent("force close chrome")
        self.assertTrue(r.force)
        r = parse_intent("kill discord")
        self.assertTrue(r.force)
        r = parse_intent("kill")
        self.assertTrue(r.force)

    def test_close_alias_mapping(self) -> None:
        """Alias mapping: spoken name -> process name."""
        # "close google" closes the user's default browser (Chrome here), not a
        # hard-coded chrome.exe.
        with patch("core.intent_engine._default_browser_process", return_value="chrome.exe"):
            r = self.engine.resolve("close google")
        self.assertTrue(r.matched)
        self.assertEqual(r.candidate.kind, "app")
        self.assertEqual(r.candidate.target, "chrome.exe")
        r = self.engine.resolve("quit discord")
        self.assertTrue(r.matched)
        self.assertEqual(r.candidate.target, "Discord.exe")
        r = self.engine.resolve("exit code")
        self.assertTrue(r.matched)
        self.assertEqual(r.candidate.target, "Code.exe")
        r = self.engine.resolve("stop edge")
        self.assertTrue(r.matched)
        self.assertEqual(r.candidate.target, "msedge.exe")

    def test_protected_processes_blocked(self) -> None:
        """Closing protected Windows/system processes is not allowed."""
        protected = [
            "explorer.exe", "csrss.exe", "winlogon.exe", "svchost.exe",
            "lsass.exe", "services.exe", "wininit.exe", "smss.exe",
            "system", "idle", "kovasync.exe", "python.exe",
        ]
        for proc in protected:
            result = self.dispatcher.close_app(proc)
            self.assertFalse(result.dispatched, f"{proc} should not be closable")
            self.assertIn("not allowed", result.message.lower())

    def test_dispatcher_close_app_no_name(self) -> None:
        """close_app with empty name."""
        r = self.dispatcher.close_app("")
        self.assertFalse(r.dispatched)
        self.assertIn("provided", r.message.lower())

    def test_dispatcher_close_app_target_passthrough(self) -> None:
        """close_app with a non-existent target returns not-found message."""
        r = self.dispatcher.close_app("nonexistent_app_xyz")
        self.assertFalse(r.dispatched)


class IndexerTests(unittest.TestCase):
    def test_dedupe_prefers_start_menu(self) -> None:
        apps = [
            IndexedApp(name="Spotify", target=r"C:\Program Files\Spotify\spotify.exe", source="common-apps"),
            IndexedApp(name="Spotify", target=r"C:\Start\Spotify.lnk", source="start-menu"),
        ]
        deduped = _dedupe(apps)
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0].source, "start-menu")

    def test_clean_name(self) -> None:
        self.assertEqual(_clean_name("Visual_Studio_Code.lnk"), "Visual Studio Code")
        self.assertEqual(_clean_name("App.appref-ms"), "App")

    def test_split_arguments(self) -> None:
        self.assertEqual(
            _split_arguments('--profile "C:\\Users\\Ali\\My Profile" --flag'),
            ("--profile", '"C:\\Users\\Ali\\My Profile"', "--flag"),
        )

    def test_index_cache_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "data" / "app_index.json"
            index = AppIndex(apps=list(SAMPLE_APPS), cache_path=path, scanned_at="2026-01-01T00:00:00", platform="win32")
            index.save()
            loaded = AppIndex.load(path)
            self.assertEqual(len(loaded.apps), 4)
            self.assertEqual(loaded.apps[0].name, "Visual Studio Code")
            self.assertTrue(loaded.apps[0].target.endswith("Code.exe"))

    def test_needs_build_reports_empty_cache_on_windows(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "missing.json"
            with patch("core.app_indexer.sys.platform", "win32"):
                self.assertTrue(AppIndex.load(path).needs_build())
            with patch("core.app_indexer.sys.platform", "linux"):
                self.assertFalse(AppIndex.load(path).needs_build())
            populated = AppIndex(apps=list(SAMPLE_APPS), cache_path=path)
            with patch("core.app_indexer.sys.platform", "win32"):
                self.assertFalse(populated.needs_build())

    def test_load_or_build_skips_scan_when_build_false(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "missing.json"
            with patch("core.app_indexer.sys.platform", "win32"), patch.object(
                AppIndex, "refresh"
            ) as refresh:
                index = AppIndex.load_or_build(path, build=False)
            refresh.assert_not_called()
            self.assertEqual(index.apps, [])
            self.assertTrue(index.needs_build())

    def test_load_or_build_scans_empty_cache_on_windows_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "missing.json"

            def fake_refresh(index_self):
                index_self.apps = list(SAMPLE_APPS)
                return list(SAMPLE_APPS)

            with patch("core.app_indexer.sys.platform", "win32"), patch.object(
                AppIndex, "refresh", autospec=True, side_effect=fake_refresh
            ) as refresh:
                index = AppIndex.load_or_build(path)
            refresh.assert_called_once()
            self.assertEqual(len(index.apps), 4)

    def test_load_or_build_uses_existing_cache_without_scan(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "app_index.json"
            AppIndex(apps=list(SAMPLE_APPS), cache_path=path).save()
            with patch("core.app_indexer.sys.platform", "win32"), patch.object(
                AppIndex, "refresh"
            ) as refresh:
                index = AppIndex.load_or_build(path)
            refresh.assert_not_called()
            self.assertEqual(len(index.apps), 4)


class LocaleTests(unittest.TestCase):
    def test_all_required_locales_present(self) -> None:
        self.assertEqual(set(SUPPORTED_LOCALES), {"en", "ar", "fr", "de", "es", "tr", "ru", "zh"})
        self.assertEqual(len(LOCALES), 8)

    def test_every_locale_has_every_key(self) -> None:
        english_keys = set(TRANSLATIONS["en"])
        for code, dictionary in TRANSLATIONS.items():
            self.assertEqual(set(dictionary), english_keys, f"locale {code} has mismatched keys")

    def test_arabic_is_rtl_and_default_is_english(self) -> None:
        self.assertTrue(locale_meta("ar")["rtl"])
        self.assertFalse(locale_meta("en")["rtl"])
        self.assertEqual(translate("en", "app_name"), "Kova Sync")
        self.assertEqual(translate("ar", "back"), "رجوع")

    def test_missing_translation_falls_back_to_english(self) -> None:
        self.assertEqual(translate("fr", "does_not_exist"), "does_not_exist")
        self.assertEqual(translate("en", "action_dispatched", name="Open Paint"), "Launched: Open Paint")


class LegacyFacadeTests(unittest.TestCase):
    def test_action_dispatcher_facade(self) -> None:
        commands = (
            VoiceCommand(phrases=("open notepad",), action="app", target="notepad", name="Open Notepad"),
        )
        dispatcher = ActionDispatcher(commands)
        with patch("core.dispatcher.shutil.which", return_value=r"C:\Windows\notepad.exe"), patch(
            "core.dispatcher.subprocess.Popen"
        ) as popen:
            result = dispatcher.dispatch("open notepad")
        self.assertTrue(result.dispatched)
        popen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
