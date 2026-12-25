"""Phase 2/3 tests for the Kova Dynamic Island and UI polish.

Covers state transitions, timer pausing, single-instance guarding, main-window
lifecycle (minimize -> island, restore -> hide, pause/resume), RTL/locale parity
for the new keys, and offscreen UI checks.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEasingCurve, Qt
from PySide6.QtGui import QPen
from PySide6.QtWidgets import QApplication

from locales.translations import SUPPORTED_LOCALES, TRANSLATIONS, translate
from ui import dynamic_island as island
from ui.dynamic_island import (
    ANIMATION_MS,
    COMPACT_WIDTH,
    ERROR,
    EXECUTING,
    ISLAND_HEIGHT,
    LISTENING,
    PAUSED,
    PROCESSING,
    SUCCESS,
    TICK_MS,
    DynamicIsland,
    IslandIndicator,
)
from ui.styles import ISLAND_QSS, ISLAND_STYLE


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


class IslandTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _app()

    def setUp(self) -> None:
        DynamicIsland.reset_instance()
        self.island = DynamicIsland()
        self._process_events()

    def tearDown(self) -> None:
        try:
            self.island.close()
        except RuntimeError:
            pass
        DynamicIsland.reset_instance()
        self._process_events()

    @classmethod
    def _process_events(cls) -> None:
        for _ in range(3):
            cls.app.processEvents()


class StateTransitionTests(IslandTestCase):
    def test_initial_state_listening(self) -> None:
        self.assertEqual(self.island.state, LISTENING)
        self.assertEqual(self.island.current_text, "Listening")
        self.assertFalse(self.island.paused)
        self.assertFalse(self.island.is_expanded)

    def test_six_states_have_distinct_labels(self) -> None:
        self.island.set_state(PROCESSING)
        self.assertEqual(self.island.current_text, "Processing")
        self.assertTrue(self.island.is_expanded)

        self.island.set_state(EXECUTING, detail="Chrome")
        self.assertEqual(self.island.current_text, "Opening Chrome")

        self.island.set_state(SUCCESS, detail="Chrome")
        self.assertIn("Chrome", self.island.current_text)

        self.island.set_state(ERROR, detail="Could not open app")
        self.assertEqual(self.island.current_text, "Could not open app")

        self.island.set_state(PAUSED)
        self.assertTrue(self.island.paused)
        self.assertEqual(self.island.current_text, "Paused")
        self.assertFalse(self.island.is_expanded)

        self.island.set_state(LISTENING)
        self.assertFalse(self.island.paused)
        self.assertEqual(self.island.current_text, "Listening")

    def test_unknown_state_falls_back_to_listening(self) -> None:
        self.island.set_state("not-a-state")
        self.assertEqual(self.island.state, LISTENING)

    def test_success_and_error_auto_settle(self) -> None:
        self.island.set_state(SUCCESS, detail="Chrome")
        self.assertTrue(self.island._settle_timer.isActive())
        self.island._settle_timer.stop()
        self.island._settle()

        self.island.set_state(ERROR, detail="Boom")
        self.assertTrue(self.island._settle_timer.isActive())
        self.island._settle_timer.stop()
        self.island._settle()
        self.assertEqual(self.island.state, LISTENING)

    def test_error_settles_back_to_paused_when_paused(self) -> None:
        self.island.set_state(PAUSED)
        self.island.set_state(ERROR, detail="Boom")
        self.island._settle_timer.stop()
        self.island._settle()
        self.assertEqual(self.island.state, PAUSED)
        self.assertTrue(self.island.paused)

    def test_expanded_width_grows_for_longer_text(self) -> None:
        self.island.set_state(SUCCESS, detail="a short app")
        narrow = self.island._target_width
        self.island.set_state(SUCCESS, detail="a much much longer application label here")
        wide = self.island._target_width
        self.assertGreater(wide, narrow)
        self.assertLessEqual(wide, 440)

    def test_compact_width_for_listening_and_paused(self) -> None:
        self.island.set_state(LISTENING)
        self.assertEqual(self.island._target_width, COMPACT_WIDTH)
        self.island.set_state(PAUSED)
        self.assertGreaterEqual(self.island._target_width, COMPACT_WIDTH)
        self.assertFalse(self.island.is_expanded)


class TimerAndVisibilityTests(IslandTestCase):
    def test_animation_timer_runs_when_visible_listening(self) -> None:
        self.island.show_island(LISTENING)
        self._process_events()
        self.assertTrue(self.island._anim_timer.isActive())

    def test_animation_timer_paused_when_paused(self) -> None:
        self.island.show_island(LISTENING)
        self._process_events()
        self.island.set_state(PAUSED)
        self.assertFalse(self.island._anim_timer.isActive())

    def test_animation_timer_stopped_when_hidden(self) -> None:
        self.island.show_island(LISTENING)
        self._process_events()
        self.assertTrue(self.island._anim_timer.isActive())
        self.island.hide_island()
        self._process_events()
        self.assertFalse(self.island._anim_timer.isActive())

    def test_settle_timer_stopped_when_hidden(self) -> None:
        self.island.show_island(LISTENING)
        self.island.set_state(SUCCESS, detail="Chrome")
        self.assertTrue(self.island._settle_timer.isActive())
        self.island.hide_island()
        self.assertFalse(self.island._settle_timer.isActive())

    def test_show_island_uses_non_activating_window_flags(self) -> None:
        flags = self.island.windowFlags()
        self.assertTrue(flags & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(flags & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(flags & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertTrue(self.island.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))

    def test_show_island_centered_on_available_geometry(self) -> None:
        self.island.show_island(LISTENING)
        self._process_events()
        screen = self.island._active_screen()
        self.assertIsNotNone(screen)
        avail = screen.availableGeometry()
        rect = self.island.geometry()
        self.assertEqual(rect.height(), ISLAND_HEIGHT)
        expected_x = avail.x() + (avail.width() - rect.width()) // 2
        self.assertEqual(rect.x(), expected_x)
        self.assertEqual(rect.y(), avail.y() + island.ISLAND_MARGIN_TOP)

    def test_signal_emitted_on_click(self) -> None:
        received: list[int] = []
        self.island.restore_requested.connect(lambda: received.append(1))
        self.island.restore_requested.emit()
        self.assertEqual(received, [1])

    def test_pause_button_forwards_signal(self) -> None:
        received: list[int] = []
        self.island.pause_toggled.connect(lambda: received.append(1))
        self.island.pause_button.click()
        self.assertEqual(received, [1])

    def test_thread_safe_set_state_from_worker_thread(self) -> None:
        self.island.show_island(LISTENING)
        self._process_events()
        done = threading.Event()

        def worker() -> None:
            self.island.set_state(EXECUTING, detail="Chrome")
            done.set()

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(2.0)
        self.assertTrue(done.is_set())
        self._process_events()
        self.assertEqual(self.island.state, EXECUTING)
        self.assertIn("Chrome", self.island.current_text)


class SmoothnessTests(IslandTestCase):
    def test_animation_timer_uses_precise_timer(self) -> None:
        self.assertEqual(self.island._anim_timer.timerType(), Qt.TimerType.PreciseTimer)
        self.assertEqual(self.island._anim_timer.interval(), TICK_MS)
        self.assertLessEqual(TICK_MS, 40)

    def test_geometry_animation_is_short_out_cubic(self) -> None:
        self.assertEqual(self.island._geometry_anim.easingCurve().type(), QEasingCurve.Type.OutCubic)
        self.assertGreaterEqual(ANIMATION_MS, 180)
        self.assertLessEqual(ANIMATION_MS, 240)

    def test_no_graphics_effects_attached(self) -> None:
        self.assertIsNone(self.island.graphicsEffect())
        self.assertIsNone(self.island.indicator.graphicsEffect())

    def test_duplicate_state_does_not_restart_geometry_animation(self) -> None:
        self.island.show_island(LISTENING)
        self._process_events()
        self.island.set_state(EXECUTING, detail="Chrome")
        self._process_events()
        # Same state + same text again should be a cheap no-op.
        with patch.object(self.island, "_animate_to") as animate:
            self.island.set_state(EXECUTING, detail="Chrome")
        animate.assert_not_called()

    def test_repeated_gesture_status_updates_coalesce(self) -> None:
        self.island.show_island(LISTENING)
        for _ in range(50):
            self.island.set_state(LISTENING)
        self.assertEqual(self.island.state, LISTENING)

    def test_audio_level_throttles_rapid_updates(self) -> None:
        self.island.show_island(LISTENING)
        self.island._last_audio_level_ts = 0.0
        accepted = []
        original = self.island._apply_audio_level

        def spy(level: float) -> None:
            accepted.append(level)
            original(level)

        with patch.object(self.island, "_apply_audio_level", side_effect=spy):
            for value in (0.1, 0.2, 0.3, 0.4, 0.5):
                self.island.set_audio_level(value)
        # Only the first sample is applied immediately; the rest are coalesced.
        self.assertEqual(len(accepted), 1)
        self.assertEqual(self.island._pending_audio_level, 0.5)

    def test_audio_level_flushes_pending_on_tick(self) -> None:
        self.island.show_island(LISTENING)
        self.island._last_audio_level_ts = 0.0
        self.island.set_audio_level(0.1)
        self.island.set_audio_level(0.9)
        self.assertIsNotNone(self.island._pending_audio_level)
        self.island._tick()
        self.assertIsNone(self.island._pending_audio_level)
        self.assertAlmostEqual(self.island.audio_level, 0.9)
        self.assertAlmostEqual(self.island.indicator._level, 0.9)

    def test_audio_level_clamped(self) -> None:
        self.island._apply_audio_level(5.0)
        self.assertLessEqual(self.island.audio_level, 1.0)
        self.island._apply_audio_level(-3.0)
        self.assertGreaterEqual(self.island.audio_level, 0.0)

    def test_audio_level_thread_safe_from_worker(self) -> None:
        self.island.show_island(LISTENING)
        done = threading.Event()

        def worker() -> None:
            self.island.set_audio_level(0.7)
            done.set()

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(2.0)
        self.assertTrue(done.is_set())
        self._process_events()
        self.assertAlmostEqual(self.island.audio_level, 0.7)

    def test_indicator_reuses_pens_and_has_all_modes(self) -> None:
        indicator: IslandIndicator = self.island.indicator
        self.assertIsInstance(indicator._pen_wave, QPen)
        for state in (LISTENING, PAUSED, PROCESSING, EXECUTING, SUCCESS, ERROR):
            indicator.set_mode(state)
            indicator.repaint()

    def test_island_tokens_and_qss_available(self) -> None:
        self.assertEqual(ISLAND_STYLE["height"], ISLAND_HEIGHT)
        self.assertEqual(ISLAND_STYLE["compact_width"], COMPACT_WIDTH)
        self.assertIn("IslandLabel", ISLAND_QSS)
        self.assertIn("IslandPauseButton", ISLAND_QSS)

    def test_reposition_preserves_centered_top_margin(self) -> None:
        self.island.show_island(EXECUTING)
        self.island.set_state(EXECUTING, detail="A very long application label")
        self._process_events()
        self.island.reposition()
        self._process_events()
        screen = self.island._active_screen()
        avail = screen.availableGeometry()
        rect = self.island.geometry()
        self.assertEqual(rect.y(), avail.y() + island.ISLAND_MARGIN_TOP)
        self.assertGreaterEqual(rect.x(), avail.x())
        self.assertLessEqual(rect.right(), avail.right() + 1)


class SingleInstanceTests(IslandTestCase):
    def test_instance_returns_singleton(self) -> None:
        self.assertIs(DynamicIsland.instance(), self.island)
        self.assertIs(DynamicIsland.instance(), DynamicIsland.instance())

    def test_second_direct_construction_is_rejected(self) -> None:
        with self.assertRaises(RuntimeError):
            DynamicIsland()

    def test_reset_allows_new_instance(self) -> None:
        DynamicIsland.reset_instance()
        fresh = DynamicIsland.instance()
        self.assertIsNot(fresh, self.island)
        fresh.close()


class LocaleAndRtlTests(IslandTestCase):
    def test_new_translation_keys_exist_in_all_locales(self) -> None:
        required = {
            "island_listening",
            "island_paused",
            "island_processing",
            "island_executing",
            "island_success",
            "island_error",
            "island_pause",
            "island_resume",
            "island_restore",
            "island_closed_title",
            "voice_action_closed",
        }
        for code in SUPPORTED_LOCALES:
            with self.subTest(locale=code):
                self.assertTrue(required.issubset(set(TRANSLATIONS[code])))

    def test_every_locale_has_every_key(self) -> None:
        english_keys = set(TRANSLATIONS["en"])
        for code, dictionary in TRANSLATIONS.items():
            with self.subTest(locale=code):
                self.assertEqual(set(dictionary), english_keys)

    def test_executing_translation_formats_target(self) -> None:
        self.assertEqual(translate("en", "island_executing", target="Chrome"), "Opening Chrome")
        self.assertIn("Chrome", translate("ar", "island_executing", target="Chrome"))
        self.assertIn("Chrome", translate("fr", "island_executing", target="Chrome"))

    def test_arabic_sets_rtl_direction(self) -> None:
        self.island.set_locale("ar")
        self.assertEqual(self.island.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertEqual(self.island.label.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertEqual(self.island.current_text, translate("ar", "island_listening"))

    def test_english_restores_ltr_direction(self) -> None:
        self.island.set_locale("ar")
        self.island.set_locale("en")
        self.assertEqual(self.island.layoutDirection(), Qt.LayoutDirection.LeftToRight)
        self.assertEqual(self.island.current_text, "Listening")

    def test_settled_state_retranslates_after_locale_change(self) -> None:
        self.island.set_state(PAUSED)
        self.island.set_locale("de")
        self.assertEqual(self.island.current_text, translate("de", "island_paused"))

    def test_pause_tooltip_follows_locale_and_paused_state(self) -> None:
        self.island.set_state(PAUSED)
        self.assertEqual(self.island.pause_button.toolTip(), translate("en", "island_resume"))
        self.island.set_state(LISTENING)
        self.assertEqual(self.island.pause_button.toolTip(), translate("en", "island_pause"))


class MainWindowLifecycleTests(IslandTestCase):
    def setUp(self) -> None:
        super().setUp()
        from core.config import AppConfig
        from ui.main_window import MainWindow

        self.window = MainWindow(AppConfig.load(ROOT / "config.json"))
        self._process_events()

    def tearDown(self) -> None:
        try:
            self.window._quitting = True
            self.window._shutdown()
            self.window.close()
        except RuntimeError:
            pass
        super().tearDown()

    def test_window_uses_same_singleton_island(self) -> None:
        self.assertIs(self.window._island, self.island)

    def test_minimize_shows_island_and_restore_hides(self) -> None:
        self.window.start_mode("voice")
        if self.window._worker is not None:
            self.window._worker.request_stop()
            self.window._worker.stop()
            self.window._worker = None
        self.window._active_mode = "voice"

        self.window.show()
        self._process_events()
        self.assertFalse(self.island.isVisible())

        self.window.showMinimized()
        self._process_events()
        self.assertTrue(self.island.isVisible())
        self.assertEqual(self.island.state, LISTENING)

        self.window.restore_from_tray()
        self._process_events()
        self.assertFalse(self.island.isVisible())

    def test_minimize_does_not_restart_or_stop_worker(self) -> None:
        self.window._active_mode = "voice"
        sentinel = object()
        self.window._worker = sentinel  # type: ignore[assignment]
        with patch.object(self.window, "_release_worker") as release, patch.object(self.window, "_start_voice_worker") as start_voice:
            self.window._show_island()
            self.window._hide_island()
        release.assert_not_called()
        start_voice.assert_not_called()
        self.assertIs(self.window._worker, sentinel)
        self.window._worker = None

    def test_voice_status_updates_island(self) -> None:
        self.window._active_mode = "voice"
        self.window._worker = object()  # type: ignore[assignment]
        self.window._show_island()

        self.window._on_voice_status("listening")
        self.assertEqual(self.island.state, LISTENING)

        self.window._on_voice_status("thinking")
        self.assertEqual(self.island.state, PROCESSING)

        self.window._paused = True
        self.window._on_voice_status("listening")
        self.assertEqual(self.island.state, PAUSED)
        self.window._paused = False
        self.window._worker = None

    def test_voice_error_sets_island_error(self) -> None:
        self.window._active_mode = "voice"
        self.window._show_island()
        self.window._on_voice_error("dependencies")
        self.assertEqual(self.island.state, ERROR)
        self.island._settle_timer.stop()

    def test_pause_toggle_updates_island_and_worker(self) -> None:
        class _Worker:
            def __init__(self) -> None:
                self.paused = False

            def set_paused(self, value: bool) -> None:
                self.paused = value

        worker = _Worker()
        self.window._active_mode = "voice"
        self.window._worker = worker  # type: ignore[assignment]
        self.window._show_island()
        self.window.toggle_pause()
        self.assertTrue(worker.paused)
        self.assertEqual(self.island.state, PAUSED)
        self.window.toggle_pause()
        self.assertFalse(worker.paused)
        self.assertEqual(self.island.state, LISTENING)
        self.window._worker = None

    def test_locale_switch_updates_island_direction(self) -> None:
        self.window._apply_locale("ar")
        self.assertEqual(self.island.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.window._apply_locale("en")
        self.assertEqual(self.island.layoutDirection(), Qt.LayoutDirection.LeftToRight)

    def test_go_home_hides_island(self) -> None:
        self.window._show_island()
        self.assertTrue(self.island.isVisible())
        self.window.go_home()
        self._process_events()
        self.assertFalse(self.island.isVisible())

    def test_shutdown_hides_island(self) -> None:
        self.window._show_island()
        self.window._quitting = True
        self.window._shutdown()
        self._process_events()
        self.assertFalse(self.island.isVisible())


class LocalePersistenceTests(IslandTestCase):
    """Selected UI locale persists to config and syncs speech_language."""

    def setUp(self) -> None:
        super().setUp()
        import json
        import tempfile

        self._temp = tempfile.TemporaryDirectory()
        self.config_path = Path(self._temp.name) / "config.json"
        self.config_path.write_text(
            json.dumps(
                {
                    "camera": {"index": 1},
                    "voice": {"language": "en-US", "phrase_time_limit": 5.0},
                    "settings": {"allow_shell_commands": False, "start_in_tray": False},
                }
            ),
            encoding="utf-8",
        )
        self.window = self._make_window()
        self._process_events()

    def _make_window(self):
        from core.config import AppConfig
        from ui.main_window import MainWindow

        return MainWindow(AppConfig.load(self.config_path))

    def tearDown(self) -> None:
        try:
            self.window._apply_locale("en")
            self.window._quitting = True
            self.window._shutdown()
            self.window.close()
        except RuntimeError:
            pass
        self._temp.cleanup()
        super().tearDown()

    def test_selecting_locale_updates_config_and_persists(self) -> None:
        import json

        self.window._on_language_selected("ar")
        self.assertEqual(self.window._locale, "ar")
        self.assertEqual(self.window.config.ui_language, "ar")
        self.assertEqual(self.window.config.speech_language, "ar-SA")
        self.assertEqual(self.window.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        saved = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["settings"]["language"], "ar")
        self.assertEqual(saved["voice"]["language"], "ar-SA")
        # Unrelated config keys survive the save.
        self.assertEqual(saved["camera"], {"index": 1})
        self.assertEqual(saved["voice"]["phrase_time_limit"], 5.0)

    def test_persisted_locale_is_restored_on_next_launch(self) -> None:
        self.window._on_language_selected("fr")
        self.window._quitting = True
        self.window._shutdown()
        self.window.close()
        self.window = self._make_window()
        self._process_events()
        self.assertEqual(self.window._locale, "fr")
        self.assertEqual(self.window.config.ui_language, "fr")
        self.assertEqual(self.window.config.speech_language, "fr-FR")
        self.assertEqual(self.window.layoutDirection(), Qt.LayoutDirection.LeftToRight)

    def test_persisted_arabic_locale_restores_rtl(self) -> None:
        self.window._on_language_selected("ar")
        self.window._quitting = True
        self.window._shutdown()
        self.window.close()
        self.window = self._make_window()
        self._process_events()
        self.assertEqual(self.window._locale, "ar")
        self.assertEqual(self.window.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertEqual(self.window.config.speech_language, "ar-SA")

    def test_apply_locale_without_selection_does_not_write_config(self) -> None:
        before = self.config_path.read_text(encoding="utf-8")
        self.window._apply_locale("de")
        self.assertEqual(self.window.config.speech_language, "de-DE")
        self.assertEqual(self.config_path.read_text(encoding="utf-8"), before)

    def test_locale_change_updates_active_voice_worker_language(self) -> None:
        from core.dispatcher import Dispatcher
        from core.intent_engine import IntentEngine
        from modes.voice_mode import MicrophoneWorker

        worker = MicrophoneWorker(self.window.config, IntentEngine(), Dispatcher())
        self.window._worker = worker
        try:
            self.assertEqual(worker.speech_language, "en-US")
            self.window._on_language_selected("zh")
            self.assertEqual(worker.speech_language, "zh-CN")
            self.assertEqual(self.window.config.speech_language, "zh-CN")
        finally:
            self.window._worker = None
        # Advance config locale last test check: another supported locale.
        self.window._on_language_selected("tr")
        self.assertEqual(self.window.config.speech_language, "tr-TR")

    def test_invalid_locale_selection_is_ignored(self) -> None:
        before = self.config_path.read_text(encoding="utf-8")
        self.window._on_language_selected("xx")
        self.assertEqual(self.window._locale, "en")
        self.assertEqual(self.config_path.read_text(encoding="utf-8"), before)

    def test_voice_worker_set_language_ignores_blank(self) -> None:
        from core.config import AppConfig
        from core.dispatcher import Dispatcher
        from core.intent_engine import IntentEngine
        from modes.voice_mode import MicrophoneWorker

        worker = MicrophoneWorker(AppConfig(speech_language="en-US"), IntentEngine(), Dispatcher())
        self.assertEqual(worker.speech_language, "en-US")
        worker.set_language("ar-SA")
        self.assertEqual(worker.speech_language, "ar-SA")
        worker.set_language("")
        self.assertEqual(worker.speech_language, "ar-SA")


class HandcraftedDesignTests(IslandTestCase):
    def test_single_muted_accent_palette(self) -> None:
        from ui.styles import COLORS

        # No neon cyan/purple second accent; one muted accent + neutral grays.
        self.assertNotIn("accent_2", COLORS)
        self.assertNotIn("accent_soft_neon", COLORS)
        accent = COLORS["accent"].lstrip("#")
        r, g, b = int(accent[0:2], 16), int(accent[2:4], 16), int(accent[4:6], 16)
        # Muted slate-blue, not saturated neon.
        self.assertLess(max(r, g, b), 200)
        self.assertLess(max(r, g, b) - min(r, g, b), 80)

    def test_no_gradients_or_shadows_on_primary_ui(self) -> None:
        import ast

        ui_dir = ROOT / "ui"
        forbidden = {"QLinearGradient", "QRadialGradient", "QGraphicsBlurEffect"}
        files = ("styles.py", "landing_page.py", "hand_page.py", "voice_page.py", "components.py", "icons.py", "dynamic_island.py")
        for path in files:
            tree = ast.parse((ui_dir / path).read_text(encoding="utf-8"))
            used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
            used |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            for token in forbidden:
                with self.subTest(file=path, token=token):
                    self.assertNotIn(token, used)

    def test_mode_cards_are_flat_rows_without_shadow(self) -> None:
        from ui.components import ModeCard

        card = ModeCard("hand", "hand", "Hand Tracking", "desc")
        self.assertIsNone(card.graphicsEffect())
        self.assertFalse(hasattr(card, "_shadow"))
        # Flat row, not an oversized dashboard card.
        self.assertLessEqual(card.minimumHeight(), 80)

    def test_icons_use_1_5px_monochrome_stroke(self) -> None:
        from ui import icons

        self.assertEqual(icons.ICON_STROKE, 1.5)
        widget = icons.IconWidget("hand", 22)
        self.assertEqual(widget.accent.name().lower(), icons.COLORS["icon"].lower())

    def test_hairline_dividers_present_on_landing(self) -> None:
        from ui.landing_page import Hairline, LandingPage

        page = LandingPage()
        dividers = page.findChildren(Hairline)
        self.assertGreaterEqual(len(dividers), 1)
        self.assertEqual(dividers[0].maximumHeight(), 1)

    def test_copy_is_terse_not_instructional(self) -> None:
        from locales.translations import TRANSLATIONS

        en = TRANSLATIONS["en"]
        self.assertEqual(en["choose_mode"], "MODES")
        self.assertEqual(en["island_processing"], "Processing")
        self.assertEqual(en["island_paused"], "Paused")
        self.assertEqual(en["no_phrase"], "—")
        # Old filler sentences are gone.
        for key in ("choose_mode", "hand_description", "voice_description", "no_action", "voice_action_ambiguous"):
            self.assertNotIn("workspace", en[key].lower())
        self.assertLess(len(en["hand_description"]), 40)

    def test_arabic_copy_is_terse_and_natural(self) -> None:
        from locales.translations import TRANSLATIONS

        ar = TRANSLATIONS["ar"]
        self.assertEqual(ar["choose_mode"], "الأوضاع")
        self.assertEqual(ar["island_paused"], "متوقف مؤقتاً")
        self.assertEqual(ar["no_phrase"], "—")
        self.assertLess(len(ar["hand_description"]), 45)

    def test_island_material_is_flat_charcoal(self) -> None:
        from ui.styles import ISLAND_STYLE

        self.assertIn("fill", ISLAND_STYLE)
        self.assertNotIn("fill_top", ISLAND_STYLE)
        self.assertEqual(ISLAND_STYLE["radius"], 18)
        self.assertLessEqual(ISLAND_STYLE["height"], 44)

    def test_backdrop_is_flat_single_tone(self) -> None:
        from pathlib import Path

        source = (ROOT / "ui" / "styles.py").read_text(encoding="utf-8")
        backdrop = source.split("class Backdrop", 1)[1]
        self.assertNotIn("Gradient", backdrop)
        self.assertIn("fillRect", backdrop)


class OffscreenUiChecks(IslandTestCase):
    def test_landing_page_preserves_identity_and_cards(self) -> None:
        from ui.landing_page import LandingPage

        page = LandingPage()
        self.assertEqual(page.title.text(), "Kova Sync")
        self.assertEqual(page.hand_card.title_label.text(), "Hand Tracking")
        self.assertEqual(page.voice_card.title_label.text(), "Voice Tracking")
        page.retranslate("ar")
        self.assertEqual(page.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertEqual(page.hand_card.title_label.text(), "تتبع اليد")

    def test_voice_page_still_has_last_action_tiles_and_rescan(self) -> None:
        from ui.voice_page import VoicePage

        page = VoicePage()
        page.set_recognition("open browser", "Launched Default Browser · 90% confidence")
        self.assertIn("Launched", page.action_value.text())
        self.assertNotEqual(page.rescan_button.text(), "")
        self.assertFalse(hasattr(page, "tray_hint"))

    def test_hand_page_has_no_redundant_tray_hint(self) -> None:
        from ui.hand_page import HandPage

        page = HandPage()
        self.assertFalse(hasattr(page, "tray_hint"))
        self.assertNotEqual(page.pipeline_label.text(), "")

    def test_footer_keeps_codeshift_studio(self) -> None:
        from ui.components import Footer

        footer = Footer()
        self.assertEqual(footer.label.text(), "Codeshift Studio")

    def test_language_switcher_has_all_locales(self) -> None:
        from ui.components import TopBar

        bar = TopBar(lambda _code: None)
        items = [bar.language_combo.itemData(i) for i in range(bar.language_combo.count())]
        self.assertEqual(items, list(SUPPORTED_LOCALES))


class IndexScanTests(IslandTestCase):
    """Cold-start guard and off-UI-thread app rescans."""

    def setUp(self) -> None:
        super().setUp()
        from core.app_indexer import AppIndex, IndexedApp
        from core.config import AppConfig
        from ui.main_window import MainWindow

        self._AppConfig = AppConfig
        self._AppIndex = AppIndex
        self._MainWindow = MainWindow
        self.scan_apps = [
            IndexedApp(name="Visual Studio Code", target=r"C:\Program Files\Microsoft VS Code\Code.exe"),
            IndexedApp(name="Google Chrome", target=r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        ]
        self._empty_index = AppIndex(apps=[], cache_path=Path(os.devnull))
        self._patch = patch.object(
            AppIndex, "load_or_build", return_value=self._empty_index
        )
        self._patch.start()
        self.window = MainWindow(AppConfig.load(ROOT / "config.json"), auto_scan=False)
        self._process_events()

    def tearDown(self) -> None:
        try:
            self.window._quitting = True
            self.window._shutdown()
            self.window.close()
        except RuntimeError:
            pass
        self._patch.stop()
        super().tearDown()

    def _wait_scan(self, timeout_s: float = 5.0) -> None:
        import time

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self._process_events()
            if self.window._scan_thread is None:
                return
            time.sleep(0.01)
        self.fail("background index scan did not finish")

    def test_constructor_loads_cache_only_without_scanning(self) -> None:
        self._AppIndex.load_or_build.assert_called_once_with(build=False)
        self.assertIsNone(self.window._scan_thread)

    def test_auto_scan_is_disabled_under_unit_tests(self) -> None:
        from ui import main_window as mw

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KOVA_DISABLE_AUTO_SCAN", None)
            self.assertFalse(mw._auto_scan_allowed())
        with patch.dict(os.environ, {"KOVA_DISABLE_AUTO_SCAN": "1"}):
            self.assertFalse(mw._auto_scan_allowed())

    def test_cold_start_starts_background_scan_when_empty_on_windows(self) -> None:
        empty = self._AppIndex(apps=[], cache_path=Path(os.devnull))
        with patch.object(self._AppIndex, "load_or_build", return_value=empty), patch.object(
            self._AppIndex, "refresh", return_value=[]
        ) as refresh, patch("core.app_indexer.sys.platform", "win32"):
            window = self._MainWindow(self._AppConfig(), auto_scan=True)
            try:
                self._wait_scan_for(window)
                refresh.assert_called_once_with()
            finally:
                window._quitting = True
                window._shutdown()
                window.close()

    def _wait_scan_for(self, window, timeout_s: float = 5.0) -> None:
        import time

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self._process_events()
            if window._scan_thread is None:
                return
            time.sleep(0.01)
        self.fail("background index scan did not finish")

    def test_rescan_runs_off_ui_thread_and_updates_engine(self) -> None:
        import threading

        ui_thread = threading.current_thread()
        scan_threads: list[threading.Thread] = []
        done = threading.Event()

        def fake_refresh():
            scan_threads.append(threading.current_thread())
            self._empty_index.apps = list(self.scan_apps)
            done.set()
            return list(self._empty_index.apps)

        with patch.object(self._empty_index, "refresh", side_effect=fake_refresh) as refresh:
            self.window.rescan_apps()
            self.assertIsNotNone(self.window._scan_thread)
            # rescan_apps must return immediately (no synchronous scan).
            self.assertTrue(done.wait(5.0))
            self._wait_scan()
        refresh.assert_called_once_with()
        self.assertTrue(scan_threads)
        self.assertNotEqual(scan_threads[0], ui_thread)
        self.assertEqual(len(self.window.engine.apps), len(self.scan_apps))
        self.assertEqual(len(self.window.app_index.apps), len(self.scan_apps))
        self.assertIsNone(self.window._scan_thread)

    def test_rescan_ignores_duplicate_request_while_scanning(self) -> None:
        import threading

        release = threading.Event()
        started = threading.Event()

        def slow_refresh():
            started.set()
            release.wait(2.0)
            return list(self.scan_apps)

        with patch.object(self._empty_index, "refresh", side_effect=slow_refresh) as refresh:
            self.window.rescan_apps()
            self.assertTrue(started.wait(2.0))
            self.window.rescan_apps()
            self.assertEqual(refresh.call_count, 1)
            release.set()
            self._wait_scan()

    def test_rescan_failure_is_reported_without_crashing(self) -> None:
        def boom():
            raise RuntimeError("scan exploded")

        with patch.object(self._empty_index, "refresh", side_effect=boom):
            self.window.rescan_apps()
            self._wait_scan()
        self.assertIsNone(self.window._scan_thread)
        self.assertIn("scan exploded", self.window.voice_page.action_value.text())


class SettingsViewTests(IslandTestCase):
    """Minimal Settings view exposing persisted config.json options."""

    def setUp(self) -> None:
        super().setUp()
        import json
        import tempfile

        from core.config import AppConfig
        from ui.main_window import MainWindow

        self._AppConfig = AppConfig
        self._MainWindow = MainWindow
        self._temp = tempfile.TemporaryDirectory()
        self.config_path = Path(self._temp.name) / "config.json"
        self.config_path.write_text(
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
        self.window = self._make_window()
        self._process_events()

    def _make_window(self):
        return self._MainWindow(self._AppConfig.load(self.config_path), auto_scan=False)

    def tearDown(self) -> None:
        try:
            self.window._apply_locale("en")
            self.window._quitting = True
            self.window._shutdown()
            self.window.close()
        except RuntimeError:
            pass
        self._temp.cleanup()
        super().tearDown()

    def _saved(self):
        import json

        return json.loads(self.config_path.read_text(encoding="utf-8"))

    def test_settings_page_exists_and_opens_with_back(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        self._process_events()
        self.assertIs(self.window.stack.currentWidget(), page)
        self.assertEqual(page.title.text(), "Settings")
        self.assertEqual(page.back_button.text(), "←  Back")
        page.back_button.click()
        self._process_events()
        self.assertIs(self.window.stack.currentWidget(), self.window.landing_page)

    def test_voice_close_settings_returns_home_when_internal_settings_open(self) -> None:
        from core.dispatcher import DispatchResult
        from core.intent_engine import IntentEngine, parse_intent

        engine = IntentEngine(())
        resolution = engine.resolve("close settings")
        self.assertTrue(resolution.matched, resolution.message)

        class _FakeEvent:
            phrase = "close settings"
            result = DispatchResult(candidate=None, dispatched=True, confidence=0.95, message="Closed Windows Settings")

        _FakeEvent.resolution = resolution

        self.window.open_settings()
        self._process_events()
        self.assertIs(self.window.stack.currentWidget(), self.window.settings_page)
        self.window._on_voice_event(_FakeEvent())
        self._process_events()
        self.assertIs(self.window.stack.currentWidget(), self.window.landing_page)

    def test_voice_close_settings_arabic_returns_home_from_internal_settings(self) -> None:
        from core.dispatcher import DispatchResult
        from core.intent_engine import IntentEngine

        engine = IntentEngine(())
        resolution = engine.resolve("طفي السيتينغز")
        self.assertTrue(resolution.matched, resolution.message)

        class _FakeEvent:
            phrase = "طفي السيتينغز"
            result = DispatchResult(candidate=None, dispatched=True, confidence=0.95, message="Closed Windows Settings")

        _FakeEvent.resolution = resolution

        self.window.open_settings()
        self._process_events()
        self.window._on_voice_event(_FakeEvent())
        self._process_events()
        self.assertIs(self.window.stack.currentWidget(), self.window.landing_page)

    def test_island_surfaces_explicit_window_failure_reasons(self) -> None:
        from core.dispatcher import DispatchResult
        from core.intent_engine import Candidate, ParsedIntent, Resolution

        self.window._active_mode = "voice"
        self.window._show_island()

        for code, key in (
            ("window_not_found", "island_window_not_found"),
            ("close_window_failed", "island_close_window_failed"),
            ("permission_denied", "island_requires_admin"),
            ("access_denied", "island_requires_admin"),
        ):
            with self.subTest(code=code):
                resolution = Resolution(
                    status="matched",
                    intent=ParsedIntent(raw="minimize nope", action="open", target="nope"),
                    candidate=Candidate(0.95, "Nope", "system", "window:minimize:nope"),
                )

                class _FakeEvent:
                    phrase = "minimize nope"
                    result = DispatchResult(
                        candidate=resolution.candidate,
                        dispatched=False,
                        confidence=0.95,
                        message="raw message",
                        detail="raw detail",
                        error_code=code,
                    )

                _FakeEvent.resolution = resolution
                self.window._on_voice_event(_FakeEvent())
                self._process_events()
                self.assertEqual(self.island.state, ERROR)
                self.assertEqual(self.island.current_text, translate("en", key))
                self.island._settle_timer.stop()

    def test_tray_action_and_shortcut_open_settings(self) -> None:
        self.assertEqual(self.window.action_settings.text(), "Settings")
        self.window.action_settings.trigger()
        self._process_events()
        self.assertIs(self.window.stack.currentWidget(), self.window.settings_page)
        self.window.go_home()
        self.assertIsNotNone(self.window._settings_shortcut)
        self.window._settings_shortcut.activated.emit()
        self._process_events()
        self.assertIs(self.window.stack.currentWidget(), self.window.settings_page)

    def test_visible_settings_button_opens_settings(self) -> None:
        button = self.window.top_bar.settings_button
        self.assertEqual(button.text(), "Settings")
        self.window.go_home()
        self._process_events()
        button.click()
        self._process_events()
        self.assertIs(self.window.stack.currentWidget(), self.window.settings_page)
        self.window.go_home()
        self._process_events()
        self.assertIs(self.window.stack.currentWidget(), self.window.landing_page)

    def test_settings_button_label_follows_locale(self) -> None:
        from locales.translations import translate

        self.window._apply_locale("ar")
        self._process_events()
        self.assertEqual(self.window.top_bar.settings_button.text(), translate("ar", "settings_title"))
        self.window._apply_locale("de")
        self._process_events()
        self.assertEqual(self.window.top_bar.settings_button.text(), translate("de", "settings_title"))

    def test_open_settings_releases_active_hardware(self) -> None:
        self.window._active_mode = "voice"

        class _Worker:
            def __init__(self) -> None:
                self.stopped = False

            def request_stop(self) -> None:
                self.stopped = True

            def stop(self) -> None:
                pass

        worker = _Worker()
        self.window._worker = worker  # type: ignore[assignment]
        self.window.open_settings()
        self.assertTrue(worker.stopped)
        self.assertIsNone(self.window._worker)
        self.assertIsNone(self.window._active_mode)

    def test_settings_controls_reflect_config_values(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        self._process_events()
        self.assertEqual(page.camera_index_combo.currentData(), 0)
        self.assertEqual(page.camera_fps_combo.currentData(), 30)
        self.assertEqual(page.speech_language_combo.currentData(), "en-US")
        self.assertIs(page.allow_shell_combo.currentData(), False)
        self.assertIs(page.start_in_tray_combo.currentData(), False)
        self.assertEqual(page.locale_combo.currentData(), "en")
        self.assertEqual(page.camera_index_combo.count(), 10)
        self.assertEqual(
            [page.camera_fps_combo.itemData(i) for i in range(page.camera_fps_combo.count())],
            [15, 24, 30, 60],
        )

    def test_camera_controls_update_config_and_persist(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        page.camera_index_combo.setCurrentIndex(page.camera_index_combo.findData(2))
        page.camera_fps_combo.setCurrentIndex(page.camera_fps_combo.findData(60))
        self._process_events()
        self.assertEqual(self.window.config.camera_index, 2)
        self.assertEqual(self.window.config.camera_fps, 60)
        saved = self._saved()
        self.assertEqual(saved["camera"]["index"], 2)
        self.assertEqual(saved["camera"]["fps"], 60)
        self.assertEqual(saved["camera"]["width"], 960)
        self.assertEqual(saved["custom"], {"keep": "me"})
        self.assertEqual(page.status_label.text(), "Saved")
        self.window._quitting = True
        self.window._shutdown()
        self.window.close()
        self.window = self._make_window()
        self.assertEqual(self.window.config.camera_index, 2)
        self.assertEqual(self.window.config.camera_fps, 60)
        self.window.open_settings()
        self.assertEqual(self.window.settings_page.camera_index_combo.currentData(), 2)
        self.assertEqual(self.window.settings_page.camera_fps_combo.currentData(), 60)

    def test_shell_toggle_updates_dispatcher_and_persists(self) -> None:
        page = self.window.settings_page
        self.assertFalse(self.window.dispatcher.allow_shell_commands)
        self.window.open_settings()
        page.allow_shell_combo.setCurrentIndex(page.allow_shell_combo.findData(True))
        self._process_events()
        self.assertTrue(self.window.config.allow_shell_commands)
        self.assertTrue(self.window.dispatcher.allow_shell_commands)
        self.assertTrue(self._saved()["settings"]["allow_shell_commands"])
        page.allow_shell_combo.setCurrentIndex(page.allow_shell_combo.findData(False))
        self._process_events()
        self.assertFalse(self.window.config.allow_shell_commands)
        self.assertFalse(self.window.dispatcher.allow_shell_commands)

    def test_start_in_tray_toggle_persists(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        page.start_in_tray_combo.setCurrentIndex(page.start_in_tray_combo.findData(True))
        self._process_events()
        self.assertTrue(self.window.config.start_in_tray)
        self.assertTrue(self._saved()["settings"]["start_in_tray"])

    def test_speech_language_updates_worker_and_persists_with_non_english_ui(self) -> None:
        from core.dispatcher import Dispatcher
        from core.intent_engine import IntentEngine
        from modes.voice_mode import MicrophoneWorker

        page = self.window.settings_page
        self.window.open_settings()
        page.locale_combo.setCurrentIndex(page.locale_combo.findData("ar"))
        self._process_events()
        self.assertEqual(self.window.config.ui_language, "ar")
        self.assertEqual(self.window.config.speech_language, "ar-SA")
        worker = MicrophoneWorker(self.window.config, IntentEngine(), Dispatcher())
        self.window._worker = worker
        try:
            page.speech_language_combo.setCurrentIndex(
                page.speech_language_combo.findData("fr-FR")
            )
            self._process_events()
            self.assertEqual(self.window.config.speech_language, "fr-FR")
            self.assertEqual(worker.speech_language, "fr-FR")
        finally:
            self.window._worker = None
        self.assertEqual(self._saved()["voice"]["language"], "fr-FR")
        self.window._quitting = True
        self.window._shutdown()
        self.window.close()
        self.window = self._make_window()
        self.assertEqual(self.window.config.ui_language, "ar")
        self.assertEqual(self.window.config.speech_language, "fr-FR")

    def test_settings_locale_switch_applies_rtl_and_retranslates(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        page.locale_combo.setCurrentIndex(page.locale_combo.findData("ar"))
        self._process_events()
        self.assertEqual(self.window._locale, "ar")
        self.assertEqual(self.window.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertEqual(page.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertEqual(page.title.text(), translate("ar", "settings_title"))
        self.assertEqual(self.window.landing_page.hand_card.title_label.text(), "تتبع اليد")
        self.assertEqual(self._saved()["settings"]["language"], "ar")
        page.locale_combo.setCurrentIndex(page.locale_combo.findData("de"))
        self._process_events()
        self.assertEqual(page.layoutDirection(), Qt.LayoutDirection.LeftToRight)
        self.assertEqual(page.title.text(), translate("de", "settings_title"))
        self.assertEqual(
            page.allow_shell_combo.itemText(page.allow_shell_combo.findData(False)),
            translate("de", "settings_off"),
        )
        self.assertEqual(
            page.allow_shell_combo.itemText(page.allow_shell_combo.findData(True)),
            translate("de", "settings_on"),
        )

    def test_settings_keys_present_in_all_locales(self) -> None:
        required = {
            "settings_title",
            "settings_subtitle",
            "settings_camera_index",
            "settings_camera_fps",
            "settings_speech_language",
            "settings_shell",
            "settings_start_in_tray",
            "settings_routing",
            "settings_routing_offline",
            "settings_routing_online",
            "settings_gemini_key",
            "settings_on",
            "settings_off",
            "settings_saved",
            "settings_save_failed",
            "island_router_fallback",
            "routing_badge_offline",
            "routing_badge_online",
            "routing_badge_fallback",
            "settings_test_connection",
            "settings_testing",
            "settings_test_ok",
            "settings_test_failed",
            "settings_test_no_key",
            "settings_gemini_model_label",
            "settings_gemini_model_hint",
            "settings_test_ok_model",
            "settings_test_ok_fallback",
            "settings_test_failed_model",
            "routing_debug_source",
            "reason_missing_key",
            "reason_invalid_key",
            "reason_model_not_found",
            "reason_quota_exceeded",
            "reason_timeout",
            "reason_ssl_error",
            "reason_dns_or_network_error",
            "reason_network_error",
            "reason_invalid_json",
            "reason_invalid_action",
            "reason_unverified",
        }
        for code in SUPPORTED_LOCALES:
            with self.subTest(locale=code):
                self.assertTrue(required.issubset(set(TRANSLATIONS[code])))
                self.assertNotEqual(translate(code, "settings_title"), "settings_title")

    def test_settings_save_failure_reports_status(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        with patch.object(self._AppConfig, "save", side_effect=ValueError("disk full")):
            page.start_in_tray_combo.setCurrentIndex(page.start_in_tray_combo.findData(True))
            self._process_events()
        self.assertEqual(page.status_label.text(), "Could not save settings.")

    def test_english_speech_with_non_english_ui_follows_locale_mapping(self) -> None:
        # Documented edge case: en-US is treated as the default speech choice,
        # so it follows a non-English UI locale rather than persisting alone.
        page = self.window.settings_page
        self.window.open_settings()
        page.locale_combo.setCurrentIndex(page.locale_combo.findData("ar"))
        self._process_events()
        page.speech_language_combo.setCurrentIndex(page.speech_language_combo.findData("en-US"))
        self._process_events()
        self.assertEqual(self.window.config.speech_language, "ar-SA")
        self.assertEqual(page.speech_language_combo.currentData(), "ar-SA")

    def test_routing_mode_defaults_offline_and_key_disabled(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        self._process_events()
        self.assertEqual(page.routing_combo.currentData(), "offline")
        self.assertEqual(self.window.config.routing_mode, "offline")
        self.assertFalse(page.gemini_key_edit.isEnabled())
        self.assertEqual(self.window.engine.routing_mode, "offline")

    def test_routing_mode_online_enables_key_and_persists_secret(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        page.routing_combo.setCurrentIndex(page.routing_combo.findData("online"))
        self._process_events()
        self.assertEqual(self.window.config.routing_mode, "online")
        self.assertEqual(self.window.engine.routing_mode, "online")
        self.assertTrue(page.gemini_key_edit.isEnabled())

        with self.assertLogs("kova_sync.ui", level="WARNING") as logs:
            import logging

            logging.getLogger("kova_sync.ui").warning("saving settings")
            page.gemini_key_edit.setText("sk-test-secret-123")
            self._process_events()
        self.assertEqual(self.window.config.gemini_api_key, "sk-test-secret-123")
        self.assertTrue(self.window.router.has_key)
        self.assertEqual(self._saved()["settings"]["gemini_api_key"], "sk-test-secret-123")
        self.assertNotIn("sk-test-secret-123", "\n".join(logs.output))

        # Switching back to offline disables the key field again.
        page.routing_combo.setCurrentIndex(page.routing_combo.findData("offline"))
        self._process_events()
        self.assertFalse(page.gemini_key_edit.isEnabled())
        self.assertEqual(self._saved()["settings"]["routing_mode"], "offline")

    def test_router_fallback_note_is_shown_on_island(self) -> None:
        from core.dispatcher import DispatchResult
        from core.intent_engine import Candidate, ParsedIntent, Resolution

        self.window._active_mode = "voice"
        self.window._show_island()
        resolution = Resolution(
            status="matched",
            intent=ParsedIntent(raw="open notepad", action="open", target="notepad"),
            candidate=Candidate(0.95, "Notepad", "app", "notepad.exe"),
            note="timeout",
        )

        class _FakeEvent:
            phrase = "open notepad"
            result = DispatchResult(candidate=resolution.candidate, dispatched=True, confidence=0.95, message="Launched Notepad")

        _FakeEvent.resolution = resolution
        self.window._on_voice_event(_FakeEvent())
        self._process_events()
        self.assertEqual(self.island.state, LISTENING)
        self.assertEqual(self.island.current_text, translate("en", "island_router_fallback"))

    def test_routing_badge_offline_by_default(self) -> None:
        self.window._show_island()
        self._process_events()
        self.assertEqual(self.island.routing_badge, translate("en", "routing_badge_offline"))

    def test_routing_badge_online_only_after_verified_gemini_response(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        page.routing_combo.setCurrentIndex(page.routing_combo.findData("online"))
        self._process_events()
        self.window._show_island()
        self._process_events()
        # Non-empty key alone must NOT be marked Online · Gemini.
        page.gemini_key_edit.setText("sk-secret-key")
        self._process_events()
        self.assertIn("Fallback", self.island.routing_badge)

        from core.llm_router import RouteResult

        import json as _json

        body = _json.dumps(
            {"candidates": [{"content": {"parts": [{"text": _json.dumps({"action": "open", "target": "notepad"})}]}}]}
        )

        class _Resp:
            def read(self):
                return body.encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        with patch("core.llm_router._open_request", return_value=_Resp()):
            page.test_connection_button.click()
            self._process_events()
        self.assertEqual(self.island.routing_badge, translate("en", "routing_badge_online"))

    def test_routing_badge_fallback_includes_reason(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        page.routing_combo.setCurrentIndex(page.routing_combo.findData("online"))
        self._process_events()
        self.window._show_island()
        self._process_events()
        self.assertIn("Fallback", self.island.routing_badge)
        self.assertIn(translate("en", "reason_unverified"), self.island.routing_badge)

        import urllib.error

        page.gemini_key_edit.setText("sk-badge-key")
        self._process_events()

        def _raise(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

        with patch("core.llm_router._open_request", side_effect=_raise):
            page.test_connection_button.click()
            self._process_events()
        self.assertEqual(
            self.island.routing_badge,
            translate(
                "en",
                "routing_badge_fallback",
                reason=translate("en", "reason_invalid_key"),
            ),
        )
        self.assertIn("Invalid API key", page.connection_status_label.text())

    def test_test_connection_failure_does_not_leak_key(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        page.routing_combo.setCurrentIndex(page.routing_combo.findData("online"))
        self._process_events()
        secret = "sk-do-not-leak-999"
        page.gemini_key_edit.setText(secret)
        self._process_events()

        # Simulate a network error whose message includes the keyed URL.
        with self.assertLogs("kova_sync.ui", level="WARNING") as logs:
            import logging

            logging.getLogger("kova_sync.ui").warning("test connection")
            with patch(
                "core.llm_router._open_request",
                side_effect=OSError(f"connection failed to https://example/?key={secret}"),
            ):
                page.test_connection_button.click()
                self._process_events()
        self.assertIn("Network / DNS error", page.connection_status_label.text())
        self.assertNotIn(secret, page.connection_status_label.text())
        self.assertNotIn(secret, "\n".join(logs.output))
        self.assertNotIn(secret, self.island.routing_badge)

    def test_test_connection_disabled_without_key(self) -> None:
        page = self.window.settings_page
        self.window.open_settings()
        page.routing_combo.setCurrentIndex(page.routing_combo.findData("online"))
        self._process_events()
        self.assertFalse(page.test_connection_button.isEnabled())
        page.gemini_key_edit.setText("key")
        self._process_events()
        self.assertTrue(page.test_connection_button.isEnabled())

    def test_default_model_hint_and_fallback_override_persist(self) -> None:
        from core.config import DEFAULT_GEMINI_MODEL

        page = self.window.settings_page
        self.window.open_settings()
        self._process_events()
        self.assertEqual(self.window.router.model, DEFAULT_GEMINI_MODEL)
        self.assertEqual(page.active_model, DEFAULT_GEMINI_MODEL)
        self.assertEqual(
            page.gemini_model_hint_label.text(),
            translate("en", "settings_gemini_model_hint", model=DEFAULT_GEMINI_MODEL),
        )
        self.assertEqual(page.gemini_model_edit.placeholderText(), DEFAULT_GEMINI_MODEL)
        self.assertFalse(page.gemini_model_edit.isEnabled())

        page.routing_combo.setCurrentIndex(page.routing_combo.findData("online"))
        self._process_events()
        self.assertTrue(page.gemini_model_edit.isEnabled())

        page.gemini_model_edit.setText("custom-gemini-x")
        self._process_events()
        value = "custom-gemini-x"
        self.assertEqual(self.window.config.gemini_model, value)
        self.assertEqual(self.window.router.model, value)
        self.assertEqual(page.active_model, value)
        self.assertIn(value, page.gemini_model_hint_label.text())
        self.assertEqual(self._saved()["settings"]["gemini_model"], value)

        # Reloading the window keeps the override and shows it in the box.
        self.window._quitting = True
        self.window._shutdown()
        self.window.close()
        self.window = self._make_window()
        self._process_events()
        page = self.window.settings_page
        self.window.open_settings()
        self._process_events()
        self.assertEqual(self.window.router.model, value)
        self.assertEqual(page.gemini_model_edit.text(), value)
        self.assertIn(value, page.gemini_model_hint_label.text())

        # Clearing the box restores the default and removes the stored field.
        page.gemini_model_edit.setText("")
        self._process_events()
        self.assertEqual(self.window.router.model, DEFAULT_GEMINI_MODEL)
        self.assertEqual(self.window.config.gemini_model, DEFAULT_GEMINI_MODEL)
        raw = self._saved()
        self.assertNotIn("gemini_model", raw["settings"])

    def test_test_connection_404_fallback_reports_model_without_key(self) -> None:
        import json as _json
        import urllib.error

        page = self.window.settings_page
        self.window.open_settings()
        page.routing_combo.setCurrentIndex(page.routing_combo.findData("online"))
        self._process_events()
        secret = "sk-model-fallback-404-secret"
        page.gemini_key_edit.setText(secret)
        page.gemini_model_edit.setText("missing-model")
        self._process_events()

        body = _json.dumps(
            {"candidates": [{"content": {"parts": [{"text": _json.dumps({"action": "open", "target": "notepad"})}]}}]}
        )
        seen: list[str] = []

        class _Resp:
            def read(self):
                return body.encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        def _opener(request, timeout=None):
            seen.append(request.full_url)
            if "/models/missing-model:" in request.full_url:
                raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
            return _Resp()

        with patch("core.llm_router._open_request", side_effect=_opener):
            page.test_connection_button.click()
            self._process_events()
        status = page.connection_status_label.text()
        self.assertEqual(
            status,
            translate("en", "settings_test_ok_fallback", model="gemini-2.5-flash", requested="missing-model"),
        )
        self.assertEqual(self.island.routing_badge, translate("en", "routing_badge_online"))
        self.assertNotIn(secret, status)
        self.assertNotIn(secret, " ".join(seen))
        self.assertTrue(any("/models/missing-model:" in url for url in seen), seen)
        self.assertTrue(any("/models/gemini-2.5-flash:" in url for url in seen), seen)

    def test_test_connection_all_404_reports_not_found_without_key(self) -> None:
        import urllib.error

        page = self.window.settings_page
        self.window.open_settings()
        page.routing_combo.setCurrentIndex(page.routing_combo.findData("online"))
        self._process_events()
        secret = "sk-all-404-secret"
        page.gemini_key_edit.setText(secret)
        page.gemini_model_edit.setText("missing-model")
        self._process_events()

        def _raise(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

        with patch("core.llm_router._open_request", side_effect=_raise):
            page.test_connection_button.click()
            self._process_events()
        status = page.connection_status_label.text()
        self.assertEqual(
            status,
            translate(
                "en",
                "settings_test_failed_model",
                reason=translate("en", "reason_model_not_found"),
                model="missing-model",
            ),
        )
        self.assertIn("Model not found", status)
        self.assertIn("missing-model", status)
        self.assertNotIn(secret, status)
        self.assertEqual(
            self.island.routing_badge,
            translate(
                "en",
                "routing_badge_fallback",
                reason=translate("en", "reason_model_not_found"),
            ),
        )


if __name__ == "__main__":
    unittest.main()
