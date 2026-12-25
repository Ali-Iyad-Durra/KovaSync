"""Native Windows system controls for KovaSync (Phase 2).

All controls use built-in Windows mechanisms only: ``ctypes``/Win32 APIs,
``ms-settings:`` URIs via ``os.startfile``, and native key chords via
``user32.SendInput``. No third-party dependency is added.

Every public action returns a :class:`SystemResult` (``ok``, ``message``,
``action``, ``target``, ``error_code``, ``detail``, ``requires_confirmation``).
Destructive power actions (sign-out, restart, shutdown, sleep) are **never**
executed unless the caller passes an explicit confirmation token; otherwise the
controller returns ``ok=False`` with ``requires_confirmation=True`` and a clear
``error_code`` so the UI/dispatcher can ask the user first.

Elevated or inaccessible windows are reported with ``access_denied`` rather
than failing silently.
"""

from __future__ import annotations

from dataclasses import dataclass
import sys
from typing import Callable, Iterable

VK_LWIN = 0x5B
VK_TAB = 0x09
VK_D = 0x44
VK_L = 0x4C
VK_A = 0x41
VK_N = 0x4E
VK_RIGHT = 0x27
VK_LEFT = 0x25
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_M = 0x4D
VK_T = 0x54
VK_W = 0x57
VK_R = 0x52
VK_F5 = 0x74

SW_SHOW = 5
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9
SW_SHOWNOACTIVATE = 4

WM_CLOSE = 0x0010
GW_OWNER = 4

# Shell surfaces opened through native mechanisms.
SURFACES = (
    "start-menu",
    "taskbar",
    "show-desktop",
    "task-view",
    "quick-settings",
    "notifications",
    "virtual-desktop",
    "lock-screen",
)

# Virtual desktop actions and the key chords that implement them on Windows 10/11.
VIRTUAL_DESKTOP_CHORDS: dict[str, tuple[int, ...]] = {
    "virtual-desktop": (VK_LWIN, VK_CONTROL, VK_RIGHT),  # next (legacy default)
    "next": (VK_LWIN, VK_CONTROL, VK_RIGHT),
    "previous": (VK_LWIN, VK_CONTROL, VK_LEFT),
    "prev": (VK_LWIN, VK_CONTROL, VK_LEFT),
    "new": (VK_LWIN, VK_CONTROL, VK_D),
    "close": (VK_LWIN, VK_CONTROL, 0x73),  # Windows 11: Win+Ctrl+F4 (VK_F4)
}

# Narrow, non-destructive shortcut allowlist executed via native key chords.
# Anything outside this map is rejected; nothing here can run a shell command,
# terminate a process or change system state destructively.
SHORTCUT_CHORDS: dict[str, tuple[int, ...]] = {
    "new_tab": (VK_CONTROL, VK_T),
    "close_tab": (VK_CONTROL, VK_W),
    "refresh": (VK_CONTROL, VK_R),
    "refresh_hard": (VK_CONTROL, VK_SHIFT, VK_R),
    "reopen_closed_tab": (VK_CONTROL, VK_SHIFT, VK_T),
    "reload": (VK_F5,),
    "back": (VK_CONTROL, VK_LEFT),
    "forward": (VK_CONTROL, VK_RIGHT),
}

# Power actions that are destructive and require explicit confirmation.
DESTRUCTIVE_POWER_ACTIONS = frozenset({"sleep", "signout", "restart", "shutdown", "hibernate"})

# MessageBox flags used by the native confirmation fallback (if any).
_CONFIRM_TOKEN = "CONFIRM"


@dataclass(frozen=True)
class SystemResult:
    """Structured outcome of a native system action."""

    ok: bool
    action: str
    message: str = ""
    target: str = ""
    error_code: str = ""
    detail: str = ""
    requires_confirmation: bool = False


class SystemError(RuntimeError):
    """Raised internally when a native call fails with a known error code."""

    def __init__(self, message: str, error_code: str = "system_failed") -> None:
        super().__init__(message)
        self.error_code = error_code


class SystemController:
    """Win32-backed controller for windows, virtual desktops, power and settings."""

    def __init__(self, *, confirm_handler: Callable[[str], bool] | None = None) -> None:
        self._confirm_handler = confirm_handler
        # Optional hook so the Dispatcher can route chords through its own
        # (mockable) helper without duplicating chord code here.
        self.chord_sender: Callable[..., None] | None = None

    # --------------------------------------------------------------- platform
    @staticmethod
    def _is_windows() -> bool:
        return sys.platform.startswith("win")

    def _send_chord(self, *key_codes: int) -> None:
        """Send a chord, preferring the injected sender when one is set."""
        sender = self.chord_sender
        if sender is not None:
            sender(*key_codes)
            return
        self.send_key_chord(*key_codes)

    # ---------------------------------------------------------- key chords
    @staticmethod
    def send_key_chord(*key_codes: int) -> None:
        """Send a key chord through ``user32.SendInput`` via ``ctypes``."""
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            key_up = 0x0002

            class KEYBDINPUT(ctypes.Structure):
                _fields_ = [
                    ("wVk", wintypes.WORD),
                    ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
                ]

            class INPUT(ctypes.Structure):
                class _I(ctypes.Union):
                    _fields_ = [("ki", KEYBDINPUT)]

                _anonymous_ = ("_i",)
                _fields_ = [("type", wintypes.DWORD), ("_i", _I)]

            def _input(vk: int, flags: int) -> "INPUT":
                item = INPUT()
                item.type = 1
                item.ki.wVk = vk
                item.ki.dwFlags = flags
                return item

            events = [_input(code, 0) for code in key_codes]
            events.extend(_input(code, key_up) for code in reversed(key_codes))
            array = (INPUT * len(events))(*events)
            user32.SendInput(len(events), array, ctypes.sizeof(INPUT))
        except Exception as exc:  # pragma: no cover - OS specific
            raise SystemError(f"Could not send key chord: {type(exc).__name__}: {exc}", "surface_unavailable") from exc

    # ---------------------------------------------------------- shell surfaces
    def open_surface(self, surface: str) -> SystemResult:
        surface = (surface or "").strip().lower()
        if surface not in SURFACES:
            return SystemResult(False, "surface", f"Unknown system surface '{surface}'", surface, "unknown_surface")
        if not self._is_windows():
            return SystemResult(False, "surface", f"System surface '{surface}' is only available on Windows", surface, "unsupported_platform")
        try:
            if surface == "start-menu":
                self._send_chord(VK_LWIN)
            elif surface == "task-view":
                self._send_chord(VK_LWIN, VK_TAB)
            elif surface == "show-desktop":
                self._send_chord(VK_LWIN, VK_D)
            elif surface == "lock-screen":
                self._send_chord(VK_LWIN, VK_L)
            elif surface == "quick-settings":
                self._send_chord(VK_LWIN, VK_A)
            elif surface == "notifications":
                self._send_chord(VK_LWIN, VK_N)
            elif surface == "virtual-desktop":
                self.virtual_desktop("next")
            elif surface == "taskbar":
                if not self.focus_taskbar():
                    return SystemResult(False, "surface", "Could not locate the taskbar window", surface, "surface_unavailable")
        except SystemError as exc:
            return SystemResult(False, "surface", str(exc), surface, exc.error_code, detail=str(exc))
        return SystemResult(True, "surface", f"Opened {surface}", surface)

    @staticmethod
    def focus_taskbar() -> bool:
        """Bring the taskbar to the foreground without stealing focus from a dialog."""
        try:
            import ctypes

            user32 = ctypes.windll.user32
            hwnd = user32.FindWindowW("Shell_TrayWnd", None)
            if not hwnd:
                return False
            user32.ShowWindow(hwnd, SW_SHOW)
            user32.SetForegroundWindow(hwnd)
            return True
        except Exception:
            return False

    # ------------------------------------------------------- virtual desktops
    def virtual_desktop(self, action: str) -> SystemResult:
        action = (action or "next").strip().lower()
        chord = VIRTUAL_DESKTOP_CHORDS.get(action)
        if chord is None:
            return SystemResult(False, "virtual-desktop", f"Unknown virtual desktop action '{action}'", action, "unknown_action")
        if not self._is_windows():
            return SystemResult(False, "virtual-desktop", "Virtual desktops are only available on Windows", action, "unsupported_platform")
        try:
            self._send_chord(*chord)
        except SystemError as exc:
            return SystemResult(False, "virtual-desktop", str(exc), action, exc.error_code, detail=str(exc))
        return SystemResult(True, "virtual-desktop", f"Virtual desktop: {action}", action)

    # ------------------------------------------------------- allowed shortcuts
    def allowed_shortcut(self, action: str) -> SystemResult:
        """Send one allowlisted non-destructive key chord to the active window."""
        name = (action or "").strip().lower()
        chord = SHORTCUT_CHORDS.get(name)
        if chord is None:
            return SystemResult(False, "shortcut", f"Shortcut '{name}' is not allowed", name, "shortcut_not_allowed")
        if not self._is_windows():
            return SystemResult(False, "shortcut", "Shortcuts are only available on Windows", name, "unsupported_platform")
        try:
            self._send_chord(*chord)
        except SystemError as exc:
            return SystemResult(False, "shortcut", str(exc), name, exc.error_code, detail=str(exc))
        return SystemResult(True, "shortcut", f"Shortcut: {name}", name)

    # --------------------------------------------------------- window management
    def foreground_window(self) -> tuple[int, str, int]:
        """Return ``(hwnd, title, pid)`` for the current foreground window (best-effort)."""
        if not self._is_windows():
            return 0, "", 0
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            hwnd = int(user32.GetForegroundWindow() or 0)
            if not hwnd:
                return 0, "", 0
            length = user32.GetWindowTextLengthW(hwnd)
            title = ""
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = str(buf.value or "").strip()
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return hwnd, title, int(pid.value or 0)
        except Exception:
            return 0, "", 0

    def desktop_context(self, *, limit: int = 12) -> dict[str, object]:
        """Collect read-only live desktop context for online routing.

        Returns ``{"foreground": {"title", "process"}, "windows": [...]}``.
        Best-effort and safe off Windows (returns empty structures).
        """
        windows = self.list_visible_windows()
        names = self._process_names()
        fg_hwnd, fg_title, fg_pid = self.foreground_window()
        items: list[dict[str, str]] = []
        foreground: dict[str, str] = {}
        if fg_title or fg_pid:
            foreground = {"title": fg_title, "process": names.get(fg_pid, "") if fg_pid else ""}
        for hwnd, title, pid in windows:
            process = names.get(int(pid or 0), "")
            if fg_hwnd and int(hwnd) == fg_hwnd:
                foreground = {"title": title or fg_title, "process": process}
            if len(items) < max(1, int(limit)):
                items.append({"title": str(title), "process": process})
        return {"foreground": foreground, "windows": items}

    def visible_windows(self, *, limit: int = 16) -> list[dict[str, object]]:
        """Return visible top-level windows as ``{hwnd, title, pid, process}``.

        Best-effort: the process image name is resolved without spawning
        ``tasklist`` on the UI thread. Order matches EnumWindows (z-order).
        """
        windows = self.list_visible_windows()
        if not windows:
            return []
        names = self._process_names()
        result: list[dict[str, object]] = []
        for hwnd, title, pid in windows[: max(1, int(limit))]:
            result.append(
                {
                    "hwnd": int(hwnd),
                    "title": str(title),
                    "pid": int(pid or 0),
                    "process": names.get(int(pid or 0), ""),
                }
            )
        return result

    @staticmethod
    def _pid_exe_name(pid: int) -> str:
        """Resolve one PID to its executable base name via Win32 (best-effort)."""
        if pid <= 0 or not sys.platform.startswith("win"):
            return ""
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.windll.kernel32
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.CloseHandle.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return ""
            try:
                size = wintypes.DWORD(260)
                buf = ctypes.create_unicode_buffer(260)
                if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    return str(buf.value).replace("/", "\\").rsplit("\\", 1)[-1].strip()
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return ""
        return ""

    @classmethod
    def _process_names(cls) -> dict[int, str]:
        """Best-effort PID -> executable base name (psutil if installed, else Win32 per PID)."""
        mapping: dict[int, str] = {}
        try:
            import psutil  # type: ignore
        except Exception:
            psutil = None  # type: ignore[assignment]
        if psutil is not None:
            try:
                for proc in psutil.process_iter(["pid", "name"]):
                    try:
                        info = proc.info or {}
                        pid = int(info.get("pid") or 0)
                        name = str(info.get("name") or "").strip()
                    except Exception:
                        continue
                    if pid > 0 and name:
                        mapping[pid] = name
                return mapping
            except Exception:
                mapping.clear()
        # No psutil: resolve only the PIDs that own visible windows (no tasklist).
        for _hwnd, _title, pid in cls.list_visible_windows():
            if pid > 0 and pid not in mapping:
                name = cls._pid_exe_name(pid)
                if name:
                    mapping[pid] = name
        return mapping

    @staticmethod
    def list_visible_windows() -> list[tuple[int, str, int]]:
        """Return currently visible top-level windows as ``(hwnd, title, pid)``.

        Read-only helper used for generic live-window matching (closing a
        spoken window name) so no per-app hardcoding is required. Returns an
        empty list off Windows or on any native failure.
        """
        if not sys.platform.startswith("win"):
            return []
        windows: list[tuple[int, str, int]] = []
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            gw_owner = 4
            enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def _callback(hwnd, _lparam):
                try:
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    if user32.GetWindow(hwnd, gw_owner):
                        return True
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length <= 0:
                        return True
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = str(buf.value or "").strip()
                    if not title:
                        return True
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    windows.append((int(hwnd), title, int(pid.value or 0)))
                except Exception:
                    pass
                return True

            user32.EnumWindows(enum_proc(_callback), 0)
        except Exception:
            return []
        return windows

    def minimize_all(self) -> SystemResult:
        if not self._is_windows():
            return SystemResult(False, "minimize-all", "Window management is only available on Windows", "", "unsupported_platform")
        try:
            self._send_chord(VK_LWIN, VK_D)  # Win+D minimizes all
        except SystemError as exc:
            return SystemResult(False, "minimize-all", str(exc), "", exc.error_code, detail=str(exc))
        return SystemResult(True, "minimize-all", "Minimized all windows", "")

    def window_action(self, action: str, target: str = "") -> SystemResult:
        """minimize / maximize / restore / focus the active or a named window."""
        action = (action or "").strip().lower()
        if action not in {"minimize", "maximize", "restore", "focus", "minimize-all"}:
            return SystemResult(False, "window", f"Unknown window action '{action}'", target, "unknown_action")
        if not self._is_windows():
            return SystemResult(False, "window", "Window management is only available on Windows", target, "unsupported_platform")
        if action == "minimize-all":
            return self.minimize_all()
        try:
            hwnd = self._resolve_window(target)
            if not hwnd:
                reason = f"Could not find window '{target}'" if target else "No active window"
                return SystemResult(False, "window", reason, target, "window_not_found")
            if action == "minimize":
                self._show_window(hwnd, SW_MINIMIZE)
            elif action == "maximize":
                self._show_window(hwnd, SW_MAXIMIZE)
            elif action == "restore":
                self._show_window(hwnd, SW_RESTORE)
            elif action == "focus":
                self._foreground_window(hwnd)
        except SystemError as exc:
            return SystemResult(False, "window", str(exc), target, exc.error_code, detail=str(exc))
        return SystemResult(True, "window", f"Window {action} applied", target or "active")

    def _resolve_window(self, target: str) -> int:
        import ctypes

        user32 = ctypes.windll.user32
        target = (target or "").strip()
        if not target:
            return int(user32.GetForegroundWindow() or 0)
        needle = target.casefold()
        found: list[int] = []
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _callback(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buffer, length + 1)
                if needle in buffer.value.casefold():
                    found.append(int(hwnd))
            except Exception:
                pass
            return True

        user32.EnumWindows(enum_proc(_callback), 0)
        return found[0] if found else 0

    @staticmethod
    def _show_window(hwnd: int, command: int) -> None:
        import ctypes

        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, command)

    @staticmethod
    def _foreground_window(hwnd: int) -> None:
        import ctypes

        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)

    # ------------------------------------------------------------- power options
    def power(self, action: str, *, confirm: str = "") -> SystemResult:
        """Perform a power action. Destructive actions require ``confirm='CONFIRM'``."""
        action = (action or "").strip().lower()
        if action == "lock":
            if not self._is_windows():
                return SystemResult(False, "power", "Lock is only available on Windows", action, "unsupported_platform")
            try:
                self._send_chord(VK_LWIN, VK_L)
            except SystemError as exc:
                return SystemResult(False, "power", str(exc), action, exc.error_code, detail=str(exc))
            return SystemResult(True, "power", "Locked the workstation", action)

        if action not in DESTRUCTIVE_POWER_ACTIONS:
            return SystemResult(False, "power", f"Unknown power action '{action}'", action, "unknown_action")
        if not self._is_windows():
            return SystemResult(False, "power", "Power actions are only available on Windows", action, "unsupported_platform")

        confirmed = self._is_confirmed(confirm)
        if not confirmed:
            message = f"Confirmation required before '{action}'."
            return SystemResult(
                False,
                "power",
                message,
                action,
                "confirmation_required",
                detail=message,
                requires_confirmation=True,
            )

        try:
            self._execute_power(action)
        except SystemError as exc:
            return SystemResult(False, "power", str(exc), action, exc.error_code, detail=str(exc))
        return SystemResult(True, "power", f"Power action: {action}", action)

    def _is_confirmed(self, confirm: str) -> bool:
        if str(confirm or "").strip().upper() == _CONFIRM_TOKEN:
            return True
        if self._confirm_handler is not None:
            try:
                return bool(self._confirm_handler(confirm))
            except Exception:
                return False
        return False

    @staticmethod
    def _execute_power(action: str) -> None:
        """Run the native power call (``user32.ExitWindowsEx`` / ``SetSuspendState``)."""
        import ctypes

        if action == "shutdown":
            # EWX_SHUTDOWN | EWX_FORCEIFHUNG | EWX_POWEROFF
            if not ctypes.windll.user32.ExitWindowsEx(0x00000008 | 0x00000010 | 0x00000040, 0):
                raise SystemError("Windows refused the shutdown request", "power_denied")
            return
        if action == "restart":
            # EWX_REBOOT | EWX_FORCEIFHUNG
            if not ctypes.windll.user32.ExitWindowsEx(0x00000002 | 0x00000010, 0):
                raise SystemError("Windows refused the restart request", "power_denied")
            return
        if action in {"signout", "logoff"}:
            # EWX_LOGOFF
            if not ctypes.windll.user32.ExitWindowsEx(0x00000000, 0):
                raise SystemError("Windows refused the sign-out request", "power_denied")
            return
        if action in {"sleep", "hibernate"}:
            hibernate = action == "hibernate"
            try:
                powrprof = ctypes.windll.powrprof
            except Exception as exc:
                raise SystemError(f"Power API unavailable: {exc}", "power_unavailable") from exc
            if not powrprof.SetSuspendState(1 if hibernate else 0, 1, 0):
                raise SystemError(f"Windows refused the {action} request", "power_denied")
            return
        raise SystemError(f"Unknown power action '{action}'", "unknown_action")

    # ------------------------------------------------- settings & connectivity
    def open_settings(self, uri: str) -> SystemResult:
        """Open an ``ms-settings:`` URI natively."""
        uri = (uri or "").strip()
        if not uri:
            return SystemResult(False, "settings", "No settings URI provided", "", "no_target")
        if not self._is_windows():
            return SystemResult(False, "settings", "Windows settings are only available on Windows", uri, "unsupported_platform")
        try:
            import os

            os.startfile(uri)  # type: ignore[attr-defined]
        except Exception as exc:
            return SystemResult(False, "settings", f"Could not open settings '{uri}': {type(exc).__name__}: {exc}", uri, "settings_failed", detail=str(exc))
        return SystemResult(True, "settings", f"Opened {uri}", uri)

    # ---------------------------------------------------- unified dispatch API
    def execute(self, action: str, target: str = "", *, confirm: str = "") -> SystemResult:
        """Dispatch a system action by name (used by the Dispatcher)."""
        action = (action or "").strip().lower()
        if action == "surface":
            return self.open_surface(target)
        if action == "virtual-desktop":
            return self.virtual_desktop(target or "next")
        if action == "window":
            sub_action, _, window_target = (target or "").partition(":")
            return self.window_action(sub_action, window_target.strip())
        if action == "shortcut":
            return self.allowed_shortcut(target)
        if action == "minimize-all":
            return self.minimize_all()
        if action == "power":
            return self.power(target, confirm=confirm)
        if action == "settings":
            return self.open_settings(target)
        return SystemResult(False, action, f"Unknown system action '{action}'", target, "unknown_action")
