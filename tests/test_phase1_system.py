"""P1 tests: Windows system surfaces, graceful Task Manager close, Arabic/English
recognition, and preserved security protections."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.app_indexer import IndexedApp
from core.dispatcher import (
    PROTECTED_PROCESSES,
    Dispatcher,
    _is_uri_target,
    is_protected_process,
)
from core.intent_engine import IntentEngine, browser_from_progid, parse_intent
from core.targets import find_builtin, get_builtin


SAMPLE_APPS = (
    IndexedApp(name="Visual Studio Code", target=r"C:\Program Files\Microsoft VS Code\Code.exe", source="start-menu"),
    IndexedApp(name="Google Chrome", target=r"C:\Program Files\Google\Chrome\Application\chrome.exe", source="app-paths"),
    IndexedApp(name="Task Manager", target=r"C:\Windows\System32\Taskmgr.exe", source="common-apps"),
)


class SystemTargetTests(unittest.TestCase):
    def test_system_surfaces_registered(self) -> None:
        for target_id, expected in (
            ("start-menu", "start-menu"),
            ("taskbar", "taskbar"),
            ("desktop", "show-desktop"),
            ("task-view", "task-view"),
            ("quick-settings", "quick-settings"),
            ("notifications", "notifications"),
            ("virtual-desktop", "virtual-desktop"),
            ("lock-screen", "lock-screen"),
        ):
            item = get_builtin(target_id)
            self.assertIsNotNone(item, target_id)
            self.assertEqual(item.kind, "system")
            self.assertEqual(item.target, expected)

    def test_settings_pages_registered(self) -> None:
        for target_id, uri in (
            ("display-settings", "ms-settings:display"),
            ("sound-settings", "ms-settings:sound"),
            ("network-settings", "ms-settings:network"),
            ("wifi-settings", "ms-settings:network-wifi"),
            ("bluetooth-settings", "ms-settings:bluetooth"),
            ("power-settings", "ms-settings:powersleep"),
        ):
            item = get_builtin(target_id)
            self.assertIsNotNone(item, target_id)
            self.assertEqual(item.kind, "setting")
            self.assertEqual(item.target, uri)

    def test_find_builtin_by_alias(self) -> None:
        self.assertEqual(find_builtin("start menu").id, "start-menu")
        self.assertEqual(find_builtin("quick settings").id, "quick-settings")
        self.assertEqual(find_builtin("task view").id, "task-view")
        self.assertEqual(find_builtin("display settings").id, "display-settings")

    def test_arabic_aliases_on_builtins(self) -> None:
        for term, expected in (
            ("قائمة ابدأ", "start-menu"),
            ("شريط المهام", "taskbar"),
            ("سطح المكتب", "desktop"),
            ("عرض المهام", "task-view"),
            ("الإشعارات", "notifications"),
            ("الإعدادات السريعة", "quick-settings"),
            ("مدير المهام", "task-manager"),
            ("الواي فاي", "wifi-settings"),
            ("بلوتوث", "bluetooth-settings"),
        ):
            item = find_builtin(term)
            self.assertIsNotNone(item, f"{term} not matched")
            self.assertEqual(item.id, expected, term)


class SystemResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = IntentEngine(SAMPLE_APPS)

    def test_open_start_menu(self) -> None:
        resolution = self.engine.resolve("open start menu")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.kind, "system")
        self.assertEqual(resolution.candidate.target, "start-menu")

    def test_start_and_task_are_not_stripped_from_targets(self) -> None:
        # "start" and "task" are verbs in other action sets but must survive
        # when they appear after the actual verb.
        self.assertEqual(parse_intent("open start menu").target, "start menu")
        self.assertEqual(parse_intent("open task view").target, "task view")
        self.assertEqual(parse_intent("open display settings").target, "display settings")

    def test_system_surfaces_resolve_exact(self) -> None:
        cases = {
            "open taskbar": "taskbar",
            "open quick settings": "quick-settings",
            "open notifications": "notifications",
            "open task view": "task-view",
            "open virtual desktop": "virtual-desktop",
            "open show desktop": "show-desktop",
            "show desktop": "show-desktop",
            "open lock screen": "lock-screen",
        }
        for phrase, target in cases.items():
            with self.subTest(phrase=phrase):
                resolution = self.engine.resolve(phrase)
                self.assertTrue(resolution.matched, resolution.message)
                self.assertEqual(resolution.candidate.kind, "system")
                self.assertEqual(resolution.candidate.target, target)

    def test_settings_pages_prefer_exact_page_over_generic_settings(self) -> None:
        resolution = self.engine.resolve("open display settings")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.target, "ms-settings:display")
        self.assertEqual(self.engine.resolve("open wifi").candidate.target, "ms-settings:network-wifi")
        self.assertEqual(self.engine.resolve("open bluetooth").candidate.target, "ms-settings:bluetooth")

    def test_task_view_does_not_match_task_manager(self) -> None:
        resolution = self.engine.resolve("open task view")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.kind, "system")
        self.assertNotEqual(resolution.candidate.target, "taskmgr.exe")

    def test_launch_system_returns_surface_name(self) -> None:
        dispatcher = Dispatcher()
        with patch("core.dispatcher.sys.platform", "win32"), patch.object(dispatcher, "_send_key_chord"):
            self.assertEqual(dispatcher._launch_system("start-menu"), "start-menu")

    def test_arabic_system_surfaces_resolve(self) -> None:
        cases = {
            "افتح قائمة ابدأ": "start-menu",
            "افتح شريط المهام": "taskbar",
            "افتح الإشعارات": "notifications",
            "افتح سطح المكتب": "show-desktop",
            "افتح مدير المهام": "taskmgr.exe",
        }
        for phrase, target in cases.items():
            with self.subTest(phrase=phrase):
                resolution = self.engine.resolve(phrase)
                self.assertTrue(resolution.matched, resolution.message)
                self.assertEqual(resolution.candidate.target, target)


class TaskManagerCloseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = IntentEngine(SAMPLE_APPS)
        self.dispatcher = Dispatcher()

    def test_close_task_manager_resolves_to_taskmgr(self) -> None:
        for phrase in ("close task manager", "close task manager window", "close the task manager app", "أغلق مدير المهام"):
            with self.subTest(phrase=phrase):
                resolution = self.engine.resolve(phrase)
                self.assertTrue(resolution.matched, resolution.message)
                self.assertEqual(resolution.candidate.target, "taskmgr.exe")

    def test_close_task_manager_is_not_in_protected_blocklist(self) -> None:
        # Task Manager can be closed gracefully; only force-kill is guarded.
        self.assertFalse(is_protected_process("taskmgr.exe"))
        self.assertFalse(is_protected_process("Taskmgr"))
        self.assertNotIn("taskmgr.exe", PROTECTED_PROCESSES)

    def test_graceful_window_close_attempted_before_taskkill(self) -> None:
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=(["taskmgr.exe"], [2468], "")), patch.object(
            self.dispatcher, "_close_window_gracefully", return_value=True
        ) as graceful, patch("core.dispatcher.subprocess.run") as run:
            result = self.dispatcher.close_app("taskmgr.exe", force=False)
        self.assertTrue(result.ok)
        graceful.assert_called_once_with("taskmgr.exe", pids=[2468])
        run.assert_not_called()
        self.assertIn("Closed", result.message)

    def test_force_close_skips_graceful_and_uses_taskkill_F(self) -> None:
        class _Done:
            returncode = 0
            stdout = ""
            stderr = ""

        with patch.object(self.dispatcher, "_find_matching_processes", return_value=(["taskmgr.exe"], [2468], "")), patch.object(
            self.dispatcher, "_close_window_gracefully"
        ) as graceful, patch("core.dispatcher.subprocess.run", return_value=_Done()) as run:
            result = self.dispatcher.close_app("taskmgr.exe", force=True)
        self.assertTrue(result.ok)
        graceful.assert_not_called()
        self.assertEqual(run.call_args.args[0], ["taskkill", "/IM", "taskmgr.exe", "/F"])

    def test_graceful_falls_back_to_taskkill_when_no_window(self) -> None:
        class _Done:
            returncode = 0
            stdout = "SUCCESS: Sent termination signal."
            stderr = ""

        with patch.object(self.dispatcher, "_find_matching_processes", return_value=(["taskmgr.exe"], [2468], "")), patch.object(
            self.dispatcher, "_close_window_gracefully", return_value=False
        ) as graceful, patch("core.dispatcher.subprocess.run", return_value=_Done()) as run:
            result = self.dispatcher.close_app("taskmgr.exe", force=False)
        self.assertTrue(result.ok)
        graceful.assert_called_once_with("taskmgr.exe", pids=[2468])
        self.assertEqual(run.call_args.args[0], ["taskkill", "/IM", "taskmgr.exe"])

    def test_not_running_message_is_clear(self) -> None:
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=([], [], "")):
            result = self.dispatcher.close_app("taskmgr.exe")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_running")
        self.assertIn("not running", result.message.lower())

    def test_execute_resolution_closes_task_manager_gracefully(self) -> None:
        resolution = self.engine.resolve("close task manager")
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=(["taskmgr.exe"], [2468], "")), patch.object(
            self.dispatcher, "_close_window_gracefully", return_value=True
        ) as graceful:
            result = self.dispatcher.execute_resolution(resolution)
        self.assertTrue(result.ok)
        graceful.assert_called_once_with("taskmgr.exe", pids=[2468])

    def test_close_web_target_uses_default_browser_not_chrome(self) -> None:
        with patch("core.intent_engine._default_browser_process", return_value="msedge.exe"):
            resolution = self.engine.resolve("close youtube")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.target, "msedge.exe")
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=(["msedge.exe"], [700], "")) as finder, patch.object(
            self.dispatcher, "_close_window_gracefully", return_value=True
        ) as graceful:
            result = self.dispatcher.execute_resolution(resolution)
        self.assertTrue(result.ok)
        finder.assert_called_once_with("msedge.exe")
        graceful.assert_called_once_with("msedge.exe", pids=[700])

    def test_close_settings_uri_is_not_reported_not_running(self) -> None:
        with patch.object(self.dispatcher, "_find_matching_processes") as finder:
            result = self.dispatcher.close_app("settings")
        self.assertFalse(result.ok)
        self.assertNotEqual(result.error_code, "not_a_process")
        self.assertEqual(result.target, "ms-settings:")
        self.assertIn("Settings", result.message)
        finder.assert_called_once_with("SystemSettings.exe")

    def test_close_settings_uri_closes_host_window_gracefully(self) -> None:
        with patch.object(
            self.dispatcher, "_find_matching_processes", return_value=(["SystemSettings.exe"], [4242], "")
        ) as finder, patch.object(self.dispatcher, "_close_window_gracefully", return_value=True) as graceful, patch(
            "core.dispatcher.subprocess.run"
        ) as run:
            result = self.dispatcher.close_app("ms-settings:display", force=True)
        self.assertTrue(result.ok)
        self.assertEqual(result.target, "ms-settings:display")
        self.assertIn("Settings", result.message)
        finder.assert_called_once_with("SystemSettings.exe")
        graceful.assert_called_once_with("SystemSettings.exe", pids=[4242])
        run.assert_not_called()

    def test_close_settings_falls_back_to_class_title_wm_close_without_taskkill(self) -> None:
        with patch.object(
            self.dispatcher, "_find_matching_processes", return_value=(["SystemSettings.exe"], [4242], "")
        ), patch.object(self.dispatcher, "_close_window_gracefully", return_value=False) as graceful, patch.object(
            self.dispatcher, "_close_settings_window_by_class_or_title", return_value=True
        ) as fallback, patch("core.dispatcher.subprocess.run") as run:
            result = self.dispatcher.close_app("ms-settings:", force=True)
        self.assertTrue(result.ok)
        self.assertEqual(result.target, "ms-settings:")
        graceful.assert_called_once_with("SystemSettings.exe", pids=[4242])
        fallback.assert_called_once_with()
        run.assert_not_called()

    def test_close_settings_without_visible_window_reports_close_window_failed(self) -> None:
        with patch.object(
            self.dispatcher, "_find_matching_processes", return_value=(["SystemSettings.exe"], [4242], "")
        ), patch.object(self.dispatcher, "_close_window_gracefully", return_value=False), patch.object(
            self.dispatcher, "_close_settings_window_by_class_or_title", return_value=False
        ), patch("core.dispatcher.subprocess.run") as run:
            result = self.dispatcher.close_app("ms-settings:")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "close_window_failed")
        run.assert_not_called()

    def test_close_settings_window_by_class_or_title_uses_wm_close_only(self) -> None:
        import types

        posted: list[tuple[int, int, int, int]] = []

        class _FakeUser32:
            def IsWindowVisible(self, _hwnd):
                return True

            def GetWindow(self, _hwnd, _flag):
                return 0

            def GetWindowTextLengthW(self, _hwnd):
                return len("Settings")

            def GetWindowTextW(self, _hwnd, buf, _length):
                buf.value = "Settings"

            def GetClassNameW(self, _hwnd, buf, _length):
                buf.value = "ApplicationFrameHost"

            def PostMessageW(self, hwnd, msg, wparam, lparam):
                posted.append((hwnd, msg, wparam, lparam))
                return True

            def EnumWindows(self, callback, _lparam):
                callback(77, 0)
                return True

        fake_ctypes = types.SimpleNamespace(
            windll=types.SimpleNamespace(user32=_FakeUser32()),
            WINFUNCTYPE=lambda *_args: (lambda fn: fn),
            create_unicode_buffer=lambda size: types.SimpleNamespace(value=""),
        )
        fake_wintypes = types.SimpleNamespace(BOOL=object, HWND=object, LPARAM=object)
        with patch("core.dispatcher.sys.platform", "win32"), patch.dict(
            sys.modules, {"ctypes": fake_ctypes}
        ), patch("ctypes.wintypes", fake_wintypes, create=True), patch(
            "core.dispatcher.subprocess.run"
        ) as run:
            closed = self.dispatcher._close_settings_window_by_class_or_title()
        self.assertTrue(closed)
        self.assertEqual(posted, [(77, 0x0010, 0, 0)])
        run.assert_not_called()

    def test_close_settings_window_by_class_or_title_ignores_unrelated_window(self) -> None:
        import types

        posted: list[int] = []

        class _FakeUser32:
            def IsWindowVisible(self, _hwnd):
                return True

            def GetWindow(self, _hwnd, _flag):
                return 0

            def GetWindowTextLengthW(self, _hwnd):
                return len("Notepad")

            def GetWindowTextW(self, _hwnd, buf, _length):
                buf.value = "Notepad"

            def GetClassNameW(self, _hwnd, buf, _length):
                buf.value = "Notepad"

            def PostMessageW(self, hwnd, *_args):
                posted.append(hwnd)
                return True

            def EnumWindows(self, callback, _lparam):
                callback(88, 0)
                return True

        fake_ctypes = types.SimpleNamespace(
            windll=types.SimpleNamespace(user32=_FakeUser32()),
            WINFUNCTYPE=lambda *_args: (lambda fn: fn),
            create_unicode_buffer=lambda size: types.SimpleNamespace(value=""),
        )
        fake_wintypes = types.SimpleNamespace(BOOL=object, HWND=object, LPARAM=object)
        with patch("core.dispatcher.sys.platform", "win32"), patch.dict(
            sys.modules, {"ctypes": fake_ctypes}
        ), patch("ctypes.wintypes", fake_wintypes, create=True):
            closed = self.dispatcher._close_settings_window_by_class_or_title()
        self.assertFalse(closed)
        self.assertEqual(posted, [])

    def test_close_non_settings_uri_never_queries_processes(self) -> None:
        with patch.object(self.dispatcher, "_find_matching_processes") as finder, patch(
            "core.dispatcher.subprocess.run"
        ) as run:
            result = self.dispatcher.close_app("shell:AppsFolder", force=True)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_a_process")
        finder.assert_not_called()
        run.assert_not_called()

    def test_close_app_generic_browser_requires_known_default_browser(self) -> None:
        with patch("core.dispatcher.default_browser_process", return_value=""), patch.object(
            self.dispatcher, "_find_matching_processes"
        ) as finder:
            result = self.dispatcher.close_app("youtube")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "browser_unknown")
        self.assertIn("default browser", result.message.lower())
        finder.assert_not_called()

    def test_close_app_generic_browser_uses_default_browser(self) -> None:
        with patch("core.dispatcher.default_browser_process", return_value="firefox.exe"), patch.object(
            self.dispatcher, "_find_matching_processes", return_value=(["firefox.exe"], [900], "")
        ) as finder, patch.object(self.dispatcher, "_close_window_gracefully", return_value=True) as graceful:
            result = self.dispatcher.close_app("youtube")
        self.assertTrue(result.ok)
        finder.assert_called_once_with("firefox.exe")
        graceful.assert_called_once_with("firefox.exe", pids=[900])
        self.assertEqual(result.target, "firefox.exe")

    def test_uri_target_detection_keeps_windows_paths(self) -> None:
        for value in ("ms-settings:", "ms-settings:display", "shell:AppsFolder", "https://example.com"):
            with self.subTest(value=value):
                self.assertTrue(_is_uri_target(value))
        for value in (r"C:\Apps\app.exe", r"D:/Apps/app.exe", r"\\server\share\app.exe", "chrome.exe", ""):
            with self.subTest(value=value):
                self.assertFalse(_is_uri_target(value))

    def test_browser_from_progid(self) -> None:
        cases = {
            "ChromeHTML": "chrome.exe",
            "MSEdgeHTM": "msedge.exe",
            "FirefoxURL-308046B0AF4A39CB": "firefox.exe",
            "BraveHTML": "brave.exe",
            "OperaStable": "opera.exe",
            "VivaldiHTML": "vivaldi.exe",
            "UnknownProgId": "",
            "": "",
        }
        for progid, expected in cases.items():
            with self.subTest(progid=progid):
                self.assertEqual(browser_from_progid(progid), expected)

    def test_graceful_close_matches_known_pids_without_tasklist(self) -> None:
        """EnumWindows must not spawn tasklist per window; PIDs are passed in."""
        import types

        posted: list[tuple[int, int, int, int]] = []

        class _FakeUser32:
            def GetWindowThreadProcessId(self, hwnd, pid_ref):
                pid_ref._obj.value = {11: 111, 22: 222}.get(hwnd, 0)

            def IsWindowVisible(self, _hwnd):
                return True

            def GetWindow(self, _hwnd, _flag):
                return 0

            def GetWindowTextLengthW(self, _hwnd):
                return 1

            def PostMessageW(self, hwnd, msg, wparam, lparam):
                posted.append((hwnd, msg, wparam, lparam))
                return True

            def EnumWindows(self, callback, _lparam):
                for hwnd in (11, 22):
                    callback(hwnd, 0)
                return True

        fake_ctypes = types.SimpleNamespace(
            windll=types.SimpleNamespace(user32=_FakeUser32()),
            WINFUNCTYPE=lambda *_args: (lambda fn: fn),
            byref=lambda value: types.SimpleNamespace(_obj=value),
        )
        fake_wintypes = types.SimpleNamespace(
            BOOL=object, HWND=object, LPARAM=object,
            DWORD=lambda: types.SimpleNamespace(value=0),
        )
        with patch("core.dispatcher.sys.platform", "win32"), patch.dict(
            sys.modules, {"ctypes": fake_ctypes}
        ), patch("ctypes.wintypes", fake_wintypes, create=True), patch(
            "core.dispatcher.subprocess.run"
        ) as run:
            closed = self.dispatcher._close_window_gracefully("chrome.exe", pids=[111])
        self.assertTrue(closed)
        self.assertEqual(posted, [(11, 0x0010, 0, 0)])
        run.assert_not_called()

    def test_graceful_close_with_unknown_pids_does_nothing(self) -> None:
        import types

        posted: list[int] = []

        class _FakeUser32:
            def GetWindowThreadProcessId(self, _hwnd, pid_ref):
                pid_ref._obj.value = 111

            def IsWindowVisible(self, _hwnd):
                return True

            def GetWindow(self, _hwnd, _flag):
                return 0

            def GetWindowTextLengthW(self, _hwnd):
                return 1

            def PostMessageW(self, hwnd, *_args):
                posted.append(hwnd)
                return True

            def EnumWindows(self, callback, _lparam):
                callback(11, 0)
                return True

        fake_ctypes = types.SimpleNamespace(
            windll=types.SimpleNamespace(user32=_FakeUser32()),
            WINFUNCTYPE=lambda *_args: (lambda fn: fn),
            byref=lambda value: types.SimpleNamespace(_obj=value),
        )
        fake_wintypes = types.SimpleNamespace(
            BOOL=object, HWND=object, LPARAM=object,
            DWORD=lambda: types.SimpleNamespace(value=0),
        )
        with patch("core.dispatcher.sys.platform", "win32"), patch.dict(
            sys.modules, {"ctypes": fake_ctypes}
        ), patch("ctypes.wintypes", fake_wintypes, create=True), patch(
            "core.dispatcher.subprocess.run"
        ) as run:
            closed = self.dispatcher._close_window_gracefully("chrome.exe", pids=[222])
        self.assertFalse(closed)
        self.assertEqual(posted, [])
        run.assert_not_called()

    # ------------------------------------------------------- generic live close
    def test_generic_live_window_close_matches_spoken_window_title(self) -> None:
        # Target is not an exact alias: generic live-window matching resolves it.
        windows = [
            (101, "Task Manager", 4242),
            (102, "Untitled - Notepad", 555),
        ]
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=([], [], "")), patch.object(
            self.dispatcher.system_controller, "list_visible_windows", return_value=windows
        ), patch.object(self.dispatcher, "_pid_process_names", return_value={4242: "Taskmgr.exe", 555: "notepad.exe"}), patch.object(
            self.dispatcher, "_post_wm_close", return_value=(1, False)
        ) as post, patch("core.dispatcher.subprocess.run") as run:
            result = self.dispatcher.close_app("Untitled - Notepad")
        self.assertTrue(result.ok)
        self.assertEqual(result.target, "notepad.exe")
        self.assertIn("Untitled - Notepad", result.message)
        post.assert_called_once_with([102])
        run.assert_not_called()

    def test_generic_live_window_close_matches_arabic_transliteration(self) -> None:
        # "التاسك مانجر" is not an exact alias; fuzzy English title match works.
        windows = [
            (101, "Task Manager", 4242),
            (102, "Untitled - Notepad", 555),
        ]
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=([], [], "")), patch.object(
            self.dispatcher.system_controller, "list_visible_windows", return_value=windows
        ), patch.object(self.dispatcher, "_pid_process_names", return_value={4242: "Taskmgr.exe", 555: "notepad.exe"}), patch.object(
            self.dispatcher, "_post_wm_close", return_value=(1, False)
        ) as post, patch("core.dispatcher.subprocess.run") as run:
            result = self.dispatcher.close_app("التاسك مانجر")
        self.assertTrue(result.ok)
        self.assertEqual(result.target, "Taskmgr.exe")
        post.assert_called_once_with([101])
        run.assert_not_called()

    def test_generic_live_window_close_skips_protected_processes(self) -> None:
        # Protected process (explorer.exe) must never be matched for closing.
        windows = [(201, "Some Folder", 999)]
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=([], [], "")), patch.object(
            self.dispatcher.system_controller, "list_visible_windows", return_value=windows
        ), patch.object(self.dispatcher, "_pid_process_names", return_value={999: "explorer.exe"}), patch.object(
            self.dispatcher, "_post_wm_close"
        ) as post:
            matches = self.dispatcher._find_live_window_matches("Some Folder")
            result = self.dispatcher.close_app("Some Folder")
        self.assertEqual(matches, [])
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_running")
        post.assert_not_called()

    def test_generic_live_window_close_unmatched_target_is_not_running(self) -> None:
        windows = [(101, "Task Manager", 4242)]
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=([], [], "")), patch.object(
            self.dispatcher.system_controller, "list_visible_windows", return_value=windows
        ), patch.object(self.dispatcher, "_pid_process_names", return_value={4242: "Taskmgr.exe"}), patch.object(
            self.dispatcher, "_post_wm_close"
        ) as post:
            result = self.dispatcher.close_app("zzzzqqqq")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_running")
        post.assert_not_called()

    def test_elevated_wm_close_reports_permission_denied_not_taskkill(self) -> None:
        import types

        class _FakeUser32:
            def GetWindowThreadProcessId(self, _hwnd, pid_ref):
                pid_ref._obj.value = 4242

            def IsWindowVisible(self, _hwnd):
                return True

            def GetWindow(self, _hwnd, _flag):
                return 0

            def GetWindowTextLengthW(self, _hwnd):
                return 1

            def PostMessageW(self, _hwnd, _msg, _wparam, _lparam):
                return 0  # UIPI blocks WM_CLOSE to an elevated window

            def GetLastError(self):
                return 5  # ERROR_ACCESS_DENIED

            def EnumWindows(self, callback, _lparam):
                callback(11, 0)
                return True

        fake_ctypes = types.SimpleNamespace(
            windll=types.SimpleNamespace(user32=_FakeUser32()),
            WINFUNCTYPE=lambda *_args: (lambda fn: fn),
            byref=lambda value: types.SimpleNamespace(_obj=value),
        )
        fake_wintypes = types.SimpleNamespace(
            BOOL=object, HWND=object, LPARAM=object,
            DWORD=lambda: types.SimpleNamespace(value=0),
        )
        with patch("core.dispatcher.sys.platform", "win32"), patch.dict(
            sys.modules, {"ctypes": fake_ctypes}
        ), patch("ctypes.wintypes", fake_wintypes, create=True):
            closed = self.dispatcher._close_window_gracefully("Taskmgr.exe", pids=[4242])
            self.assertFalse(closed)
            self.assertEqual(self.dispatcher._last_close_error, "permission_denied")

        # Full close_app path: permission_denied is reported explicitly and
        # taskkill is never called.
        with patch.object(
            self.dispatcher, "_find_matching_processes", return_value=(["Taskmgr.exe"], [4242], "")
        ), patch.object(self.dispatcher, "_close_window_gracefully") as graceful, patch(
            "core.dispatcher.subprocess.run"
        ) as run:
            graceful.side_effect = lambda *a, **k: setattr(
                self.dispatcher, "_last_close_error", "permission_denied"
            ) or False
            result = self.dispatcher.close_app("taskmgr.exe")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "permission_denied")
        self.assertIn("administrator", result.message.lower())
        run.assert_not_called()

    def test_generic_live_window_close_denied_reports_permission_denied(self) -> None:
        windows = [(101, "Task Manager", 4242)]
        with patch.object(self.dispatcher, "_find_matching_processes", return_value=([], [], "")), patch.object(
            self.dispatcher.system_controller, "list_visible_windows", return_value=windows
        ), patch.object(self.dispatcher, "_pid_process_names", return_value={4242: "Taskmgr.exe"}), patch.object(
            self.dispatcher, "_post_wm_close", return_value=(0, True)
        ) as post, patch("core.dispatcher.subprocess.run") as run:
            result = self.dispatcher.close_app("التاسك مانجر")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "permission_denied")
        self.assertIn("administrator", result.message.lower())
        post.assert_called_once_with([101])
        run.assert_not_called()


class SecurityPreservationTests(unittest.TestCase):
    def test_protected_processes_still_blocked(self) -> None:
        dispatcher = Dispatcher()
        for proc in ("explorer.exe", "csrss.exe", "winlogon.exe", "svchost.exe", "System", "KovaSync.exe", "python.exe"):
            with self.subTest(proc=proc):
                with patch("core.dispatcher.subprocess.run") as run:
                    result = dispatcher.close_app(proc, force=True)
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, "protected_process")
                run.assert_not_called()

    def test_protected_blocklist_contains_core_system_processes(self) -> None:
        for proc in ("explorer.exe", "csrss.exe", "winlogon.exe", "svchost.exe", "system", "kovasync.exe", "python.exe"):
            self.assertIn(proc, PROTECTED_PROCESSES)

    def test_system_surface_launch_is_disabled_off_windows(self) -> None:
        dispatcher = Dispatcher()
        with patch("core.dispatcher.sys.platform", "linux"):
            with self.assertRaises(Exception) as ctx:
                dispatcher._launch_system("start-menu")
        self.assertEqual(getattr(ctx.exception, "error_code", ""), "unsupported_platform")


class WindowsSurfaceDispatchTests(unittest.TestCase):
    def test_system_kind_routes_to_launch_system(self) -> None:
        from core.intent_engine import Candidate

        dispatcher = Dispatcher()
        candidate = Candidate(1.0, "Start Menu", "system", "start-menu", source="builtin")
        with patch.object(dispatcher, "_launch_system", return_value="start-menu") as launch:
            result = dispatcher.execute(candidate, "open start menu")
        self.assertTrue(result.ok)
        launch.assert_called_once_with("start-menu")

    def test_start_menu_uses_key_chord_on_windows(self) -> None:
        dispatcher = Dispatcher()
        with patch("core.dispatcher.sys.platform", "win32"), patch.object(
            dispatcher, "_send_key_chord"
        ) as chord:
            forwarded = dispatcher._launch_system("start-menu")
        self.assertEqual(forwarded, "start-menu")
        chord.assert_called_once_with(0x5B)

    def test_quick_settings_and_notifications_use_chords(self) -> None:
        dispatcher = Dispatcher()
        with patch("core.dispatcher.sys.platform", "win32"), patch.object(
            dispatcher, "_send_key_chord"
        ) as chord:
            dispatcher._launch_system("quick-settings")
            dispatcher._launch_system("notifications")
        self.assertEqual(chord.call_args_list[0].args, (0x5B, 0x41))
        self.assertEqual(chord.call_args_list[1].args, (0x5B, 0x4E))

    def test_unknown_surface_raises_structured_error(self) -> None:
        from core.dispatcher import DispatchError

        dispatcher = Dispatcher()
        with patch("core.dispatcher.sys.platform", "win32"):
            with self.assertRaises(DispatchError) as ctx:
                dispatcher._launch_system("not-a-surface")
        self.assertEqual(ctx.exception.error_code, "unknown_surface")


if __name__ == "__main__":
    unittest.main()
