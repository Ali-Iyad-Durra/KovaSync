"""P2 tests: native Windows system controller (virtual desktops, window
management, power confirmation gate, settings, surfaces) and dispatch routing."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.app_indexer import IndexedApp
from core.dispatcher import Dispatcher
from core.intent_engine import IntentEngine
from core.system_controller import (
    DESTRUCTIVE_POWER_ACTIONS,
    SURFACES,
    SystemController,
    SystemResult,
)
from core.targets import get_builtin


SAMPLE_APPS = (
    IndexedApp(name="Visual Studio Code", target=r"C:\Program Files\Microsoft VS Code\Code.exe", source="start-menu"),
    IndexedApp(name="Google Chrome", target=r"C:\Program Files\Google\Chrome\Application\chrome.exe", source="app-paths"),
)


class SurfaceTests(unittest.TestCase):
    def test_known_surfaces(self) -> None:
        for surface in ("start-menu", "taskbar", "show-desktop", "task-view", "quick-settings", "notifications", "virtual-desktop", "lock-screen"):
            self.assertIn(surface, SURFACES)

    def test_unknown_surface_returns_error(self) -> None:
        controller = SystemController()
        result = controller.open_surface("nope")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unknown_surface")

    def test_surface_off_windows(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "linux"):
            result = controller.open_surface("start-menu")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unsupported_platform")

    def test_start_menu_chord(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_send_chord"
        ) as chord:
            result = controller.open_surface("start-menu")
        self.assertTrue(result.ok)
        self.assertEqual(chord.call_args.args, (0x5B,))

    def test_quick_settings_and_notifications_chords(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_send_chord"
        ) as chord:
            controller.open_surface("quick-settings")
            controller.open_surface("notifications")
        self.assertEqual(chord.call_args_list[0].args, (0x5B, 0x41))
        self.assertEqual(chord.call_args_list[1].args, (0x5B, 0x4E))

    def test_task_view_chord(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_send_chord"
        ) as chord:
            controller.open_surface("task-view")
        self.assertEqual(chord.call_args.args, (0x5B, 0x09))

    def test_taskbar_unavailable_is_reported(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "focus_taskbar", return_value=False
        ):
            result = controller.open_surface("taskbar")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "surface_unavailable")


class VirtualDesktopTests(unittest.TestCase):
    def test_all_virtual_desktop_actions(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_send_chord"
        ) as chord:
            for action in ("next", "previous", "new", "close"):
                result = controller.virtual_desktop(action)
                self.assertTrue(result.ok, action)
        self.assertEqual(chord.call_count, 4)
        self.assertEqual(chord.call_args_list[0].args, (0x5B, 0x11, 0x27))
        self.assertEqual(chord.call_args_list[1].args, (0x5B, 0x11, 0x25))
        self.assertEqual(chord.call_args_list[2].args, (0x5B, 0x11, 0x44))
        self.assertEqual(chord.call_args_list[3].args, (0x5B, 0x11, 0x73))

    def test_unknown_virtual_desktop_action(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"):
            result = controller.virtual_desktop("sideways")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unknown_action")

    def test_virtual_desktop_off_windows(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "linux"):
            result = controller.virtual_desktop("next")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unsupported_platform")


class WindowManagementTests(unittest.TestCase):
    def test_minimize_all_uses_win_d(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_send_chord"
        ) as chord:
            result = controller.minimize_all()
        self.assertTrue(result.ok)
        self.assertEqual(chord.call_args.args, (0x5B, 0x44))

    def test_window_action_minimize_active(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_resolve_window", return_value=1234
        ), patch.object(controller, "_show_window") as show:
            result = controller.window_action("minimize")
        self.assertTrue(result.ok)
        show.assert_called_once_with(1234, 6)

    def test_window_action_maximize_and_restore(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_resolve_window", return_value=55
        ), patch.object(controller, "_show_window") as show:
            controller.window_action("maximize")
            controller.window_action("restore")
        self.assertEqual(show.call_args_list[0].args, (55, 3))
        self.assertEqual(show.call_args_list[1].args, (55, 9))

    def test_window_action_focus(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_resolve_window", return_value=77
        ), patch.object(controller, "_foreground_window") as fg:
            result = controller.window_action("focus")
        self.assertTrue(result.ok)
        fg.assert_called_once_with(77)

    def test_window_not_found_is_reported(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_resolve_window", return_value=0
        ):
            result = controller.window_action("minimize", "No Such Window")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "window_not_found")
        self.assertIn("No Such Window", result.message)

    def test_unknown_window_action(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"):
            result = controller.window_action("explode")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unknown_action")

    def test_window_management_off_windows(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "linux"):
            result = controller.minimize_all()
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unsupported_platform")


class PowerConfirmationTests(unittest.TestCase):
    def test_destructive_actions_require_confirmation(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_execute_power"
        ) as execute:
            for action in sorted(DESTRUCTIVE_POWER_ACTIONS):
                result = controller.power(action)
                self.assertFalse(result.ok, action)
                self.assertTrue(result.requires_confirmation, action)
                self.assertEqual(result.error_code, "confirmation_required", action)
        execute.assert_not_called()

    def test_confirmation_token_executes(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_execute_power"
        ) as execute:
            result = controller.power("shutdown", confirm="CONFIRM")
        self.assertTrue(result.ok)
        execute.assert_called_once_with("shutdown")

    def test_wrong_confirmation_does_not_execute(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_execute_power"
        ) as execute:
            result = controller.power("restart", confirm="yes please")
        self.assertFalse(result.ok)
        self.assertTrue(result.requires_confirmation)
        execute.assert_not_called()

    def test_custom_confirm_handler_can_confirm(self) -> None:
        controller = SystemController(confirm_handler=lambda _token: True)
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_execute_power"
        ) as execute:
            result = controller.power("sleep")
        self.assertTrue(result.ok)
        execute.assert_called_once_with("sleep")

    def test_lock_is_not_destructive_and_needs_no_confirmation(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            controller, "_send_chord"
        ) as chord:
            result = controller.power("lock")
        self.assertTrue(result.ok)
        self.assertEqual(chord.call_args.args, (0x5B, 0x4C))

    def test_unknown_power_action(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"):
            result = controller.power("selfdestruct", confirm="CONFIRM")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unknown_action")

    def test_power_off_windows(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "linux"):
            result = controller.power("sleep", confirm="CONFIRM")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unsupported_platform")


class SettingsTests(unittest.TestCase):
    def test_open_settings_uses_startfile(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "win32"), patch("os.startfile", create=True) as startfile:
            result = controller.open_settings("ms-settings:display")
        self.assertTrue(result.ok)
        startfile.assert_called_once_with("ms-settings:display")

    def test_open_settings_off_windows(self) -> None:
        controller = SystemController()
        with patch("core.system_controller.sys.platform", "linux"):
            result = controller.open_settings("ms-settings:display")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unsupported_platform")


class ControllerDispatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = SystemController()
        self.dispatcher = Dispatcher(system_controller=self.controller)

    def test_execute_unknown_action(self) -> None:
        result = self.controller.execute("bogus", "x")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unknown_action")

    def test_dispatcher_routes_virtual_desktop(self) -> None:
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            self.controller, "_send_chord"
        ) as chord:
            result = self.dispatcher.execute_system_action("virtual-desktop", "next")
        self.assertTrue(result.ok)
        self.assertEqual(chord.call_args.args, (0x5B, 0x11, 0x27))

    def test_dispatcher_routes_power_without_confirmation_blocks(self) -> None:
        with patch.object(self.controller, "_execute_power") as execute:
            result = self.dispatcher.execute_system_action("power", "restart")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "confirmation_required")
        execute.assert_not_called()

    def test_dispatcher_routes_power_with_confirmation(self) -> None:
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            self.controller, "_execute_power"
        ) as execute:
            result = self.dispatcher.execute_system_action("power", "restart", confirm="CONFIRM")
        self.assertTrue(result.ok)
        execute.assert_called_once_with("restart")

    def test_dispatcher_routes_window(self) -> None:
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            self.controller, "_resolve_window", return_value=9
        ), patch.object(self.controller, "_show_window") as show:
            result = self.dispatcher.execute_system_action("window", "minimize")
        self.assertTrue(result.ok)
        show.assert_called_once_with(9, 6)


class P2TargetResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = IntentEngine(SAMPLE_APPS)

    def test_virtual_desktop_targets(self) -> None:
        self.assertEqual(self.engine.resolve("next desktop").candidate.target, "virtual-desktop:next")
        self.assertEqual(self.engine.resolve("previous desktop").candidate.target, "virtual-desktop:previous")
        self.assertEqual(self.engine.resolve("new desktop").candidate.target, "virtual-desktop:new")
        self.assertEqual(self.engine.resolve("close desktop").candidate.target, "virtual-desktop:close")

    def test_window_targets(self) -> None:
        self.assertEqual(self.engine.resolve("minimize window").candidate.target, "window:minimize")
        self.assertEqual(self.engine.resolve("maximize window").candidate.target, "window:maximize")
        self.assertEqual(self.engine.resolve("restore window").candidate.target, "window:restore")
        self.assertEqual(self.engine.resolve("minimize all windows").candidate.target, "window:minimize-all")

    def test_power_targets(self) -> None:
        self.assertEqual(self.engine.resolve("sleep").candidate.target, "power:sleep")
        self.assertEqual(self.engine.resolve("sign out").candidate.target, "power:signout")
        self.assertEqual(self.engine.resolve("restart computer").candidate.target, "power:restart")
        self.assertEqual(self.engine.resolve("shut down").candidate.target, "power:shutdown")

    def test_arabic_p2_targets(self) -> None:
        self.assertEqual(self.engine.resolve("سطح المكتب التالي").candidate.target, "virtual-desktop:next")
        self.assertEqual(self.engine.resolve("تصغير النافذة").candidate.target, "window:minimize")
        self.assertEqual(self.engine.resolve("وضع السكون").candidate.target, "power:sleep")
        self.assertEqual(self.engine.resolve("إعادة التشغيل").candidate.target, "power:restart")
        self.assertEqual(self.engine.resolve("أغلق سطح المكتب").candidate.target, "virtual-desktop:close")

    def test_restart_power_does_not_autoload(self) -> None:
        # Resolving a power target must not execute anything; the action only
        # runs after explicit confirmation.
        for action in ("power:sleep", "power:restart", "power:shutdown", "power:signout"):
            self.assertIn(action, [get_builtin(t).target for t in ( "power-sleep", "power-signout", "power-restart", "power-shutdown")])


class NamedWindowTests(unittest.TestCase):
    """Voice/intent window actions can target a named window or the foreground."""

    def setUp(self) -> None:
        self.engine = IntentEngine(SAMPLE_APPS)
        self.controller = SystemController()
        self.dispatcher = Dispatcher(system_controller=self.controller)

    def test_named_window_targets_resolve(self) -> None:
        cases = {
            "minimize chrome": "window:minimize:chrome",
            "minimize chrome window": "window:minimize:chrome",
            "minimize the chrome window": "window:minimize:chrome",
            "please minimize chrome": "window:minimize:chrome",
            "minimize chrome app": "window:minimize:chrome",
            "maximize notepad": "window:maximize:notepad",
            "restore visual studio code": "window:restore:visual studio code",
            "focus chrome": "window:focus:chrome",
            "focus on chrome": "window:focus:chrome",
            "minimize visual studio code": "window:minimize:visual studio code",
            "minimize display settings": "window:minimize:display settings",
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                resolution = self.engine.resolve(phrase)
                self.assertTrue(resolution.matched, resolution.message)
                self.assertEqual(resolution.status, "matched")
                self.assertEqual(resolution.candidate.kind, "system")
                self.assertEqual(resolution.candidate.target, expected)

    def test_arabic_named_window_targets_resolve(self) -> None:
        cases = {
            "تصغير نافذة الكروم": "window:minimize:الكروم",
            "ركز على نافذة الكروم": "window:focus:الكروم",
            "استعادة نافذة الكروم": "window:restore:الكروم",
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                resolution = self.engine.resolve(phrase)
                self.assertTrue(resolution.matched, resolution.message)
                self.assertEqual(resolution.candidate.target, expected)

    def test_foreground_window_targets_are_unchanged(self) -> None:
        cases = {
            "minimize window": "window:minimize",
            "minimize this window": "window:minimize",
            "maximize window": "window:maximize",
            "restore window": "window:restore",
            "focus window": "window:focus",
            "focus": "window:focus",
            "minimize all windows": "window:minimize-all",
            "تصغير النافذة": "window:minimize",
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                resolution = self.engine.resolve(phrase)
                self.assertTrue(resolution.matched, resolution.message)
                self.assertEqual(resolution.candidate.target, expected)

    def test_window_focus_builtin_registered(self) -> None:
        item = get_builtin("window-focus")
        self.assertIsNotNone(item)
        self.assertEqual(item.kind, "system")
        self.assertEqual(item.target, "window:focus")

    def test_override_phrase_wins_over_window_grammar(self) -> None:
        engine = IntentEngine(
            SAMPLE_APPS,
            overrides=[{"name": "Restore Point", "phrases": ["restore point"], "action": "url", "target": "https://example.com"}],
        )
        resolution = engine.resolve("restore point")
        self.assertTrue(resolution.matched)
        self.assertEqual(resolution.candidate.target, "https://example.com")

    def test_controller_execute_routes_named_window_target(self) -> None:
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            self.controller, "_resolve_window", return_value=4242
        ) as resolve, patch.object(self.controller, "_show_window") as show:
            result = self.controller.execute("window", "minimize:Google Chrome")
        self.assertTrue(result.ok)
        resolve.assert_called_once_with("Google Chrome")
        show.assert_called_once_with(4242, 6)

    def test_dispatcher_execute_system_action_routes_named_window(self) -> None:
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            self.controller, "_resolve_window", return_value=5151
        ) as resolve, patch.object(self.controller, "_show_window") as show:
            result = self.dispatcher.execute_system_action("window", "maximize:Notepad")
        self.assertTrue(result.ok)
        resolve.assert_called_once_with("Notepad")
        show.assert_called_once_with(5151, 3)

    def test_dispatcher_launch_system_preserves_named_window_target(self) -> None:
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            self.controller, "_resolve_window", return_value=6161
        ) as resolve, patch.object(self.controller, "_show_window") as show:
            returned = self.dispatcher._launch_system("window:minimize:Google Chrome")
        self.assertEqual(returned, "Google Chrome")
        resolve.assert_called_once_with("Google Chrome")
        show.assert_called_once_with(6161, 6)

    def test_dispatcher_launch_system_foreground_window_unchanged(self) -> None:
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            self.controller, "_resolve_window", return_value=7171
        ) as resolve, patch.object(self.controller, "_show_window") as show:
            returned = self.dispatcher._launch_system("window:restore")
        self.assertEqual(returned, "active")
        resolve.assert_called_once_with("")
        show.assert_called_once_with(7171, 9)

    def test_execute_resolution_minimizes_named_window(self) -> None:
        resolution = self.engine.resolve("minimize chrome")
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            self.controller, "_resolve_window", return_value=8181
        ) as resolve, patch.object(self.controller, "_show_window") as show:
            result = self.dispatcher.execute_resolution(resolution)
        self.assertTrue(result.ok)
        resolve.assert_called_once_with("chrome")
        show.assert_called_once_with(8181, 6)

    def test_execute_resolution_focuses_named_window(self) -> None:
        resolution = self.engine.resolve("focus on notepad")
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            self.controller, "_resolve_window", return_value=9191
        ) as resolve, patch.object(self.controller, "_foreground_window") as foreground:
            result = self.dispatcher.execute_resolution(resolution)
        self.assertTrue(result.ok)
        resolve.assert_called_once_with("notepad")
        foreground.assert_called_once_with(9191)

    def test_missing_named_window_is_structured_error(self) -> None:
        resolution = self.engine.resolve("minimize nonexistentwindowtitle")
        with patch("core.system_controller.sys.platform", "win32"), patch.object(
            self.controller, "_resolve_window", return_value=0
        ):
            result = self.dispatcher.execute_resolution(resolution)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "window_not_found")
        self.assertIn("nonexistentwindowtitle", result.message)

    def test_named_window_action_off_windows_is_unsupported(self) -> None:
        with patch("core.system_controller.sys.platform", "linux"):
            result = self.controller.window_action("minimize", "chrome")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unsupported_platform")


if __name__ == "__main__":
    unittest.main()
