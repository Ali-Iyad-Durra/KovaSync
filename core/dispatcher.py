"""Reliable, safe execution of resolved intents on Windows (and elsewhere)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, replace
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Iterable
import logging

import webbrowser

try:
    import psutil
except ImportError:
    psutil = None

from core.intent_engine import (
    ALLOWED_SHORTCUTS,
    BROWSER_CLOSE_ALIASES,
    CLOSE_PROCESS_ALIASES,
    Candidate,
    Resolution,
    default_browser_process,
    normalize_text,
    score_window_match,
)
from core.system_controller import SHORTCUT_CHORDS, SystemController, SystemError, SystemResult

LOGGER = logging.getLogger("kova_sync.dispatcher")
_APPS_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
_CLOSE_ALIASES = {
    normalize_text(key): value for key, value in CLOSE_PROCESS_ALIASES.items() if normalize_text(key)
}
_BROWSER_CLOSE_ALIASES = frozenset(normalize_text(key) for key in BROWSER_CLOSE_ALIASES if normalize_text(key))

# Processes that must never be closed by a spoken command. KovaSync itself
# (frozen as kovasync.exe or running under python.exe) is also protected.
PROTECTED_PROCESSES: frozenset[str] = frozenset(
    {
        "explorer.exe",
        "csrss.exe",
        "winlogon.exe",
        "svchost.exe",
        "lsass.exe",
        "services.exe",
        "wininit.exe",
        "smss.exe",
        "system",
        "system.exe",
        "idle",
        "idle.exe",
        "kovasync.exe",
        "kova sync.exe",
        "kova.exe",
        "python.exe",
        "pythonw.exe",
    }
)

# Windows Settings hosts its window in SystemSettings.exe (packaged) on
# modern Windows. Only that exact name is eligible; ApplicationFrameHost.exe is
# deliberately NOT mapped to Settings because it hosts unrelated UWP frames.
_SETTINGS_URI_PROCESS = "SystemSettings.exe"


def is_protected_process(name: str) -> bool:
    """Return True when a process name is in the protected blocklist."""
    cleaned = Path(str(name or "").strip().strip('"').replace("/", "\\")).name.casefold()
    if not cleaned:
        return False
    if cleaned in PROTECTED_PROCESSES:
        return True
    if not cleaned.endswith(".exe") and f"{cleaned}.exe" in PROTECTED_PROCESSES:
        return True
    stem = cleaned[:-4] if cleaned.endswith(".exe") else cleaned
    return stem in PROTECTED_PROCESSES


def _is_uri_target(name: str) -> bool:
    """True for shell/URI targets such as ``ms-settings:`` or ``shell:AppsFolder``.

    Windows drive paths (``C:\\...``) and UNC paths are not URIs.
    """
    cleaned = str(name or "").strip().strip('"')
    if not cleaned:
        return False
    if re.match(r"^[A-Za-z]:[\\/]", cleaned) or cleaned.startswith("\\\\"):
        return False
    return bool(re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*:", cleaned))


class DispatchError(RuntimeError):
    """Raised when an intent cannot be launched safely."""

    def __init__(self, message: str, error_code: str = "launch_failed") -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True)
class DispatchResult:
    """Outcome of executing a resolved intent."""

    candidate: Candidate | None
    dispatched: bool
    confidence: float = 0.0
    message: str = ""
    detail: str = ""
    target: str = ""
    error_code: str = ""

    @property
    def matched(self) -> bool:
        return self.candidate is not None

    @property
    def command(self) -> Candidate | None:
        return self.candidate

    @property
    def ok(self) -> bool:
        return self.dispatched


def _quote_args(args: tuple[str, ...]) -> list[str]:
    """Normalize arguments for list-mode Popen (Windows quoting is automatic)."""
    cleaned: list[str] = []
    for arg in args:
        value = str(arg)
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        cleaned.append(value if value else '""')
    return cleaned


class Dispatcher:
    """Execute candidates: URLs, apps, .lnk shortcuts, settings, and searches."""

    _SAFE_SHELL_PREFIXES = (
        "start ",
        "notepad",
        "calc",
        "mspaint",
        "explorer",
        "cmd /c calc",
        "echo ",
    )

    def __init__(self, allow_shell_commands: bool = False, system_controller: SystemController | None = None) -> None:
        self.allow_shell_commands = allow_shell_commands
        self.system_controller = system_controller or SystemController()
        # Set by _close_window_gracefully when WM_CLOSE was blocked (e.g. UIPI /
        # elevated target such as Task Manager): "permission_denied" or "".
        self._last_close_error = ""
        # Bind the controller's chord sender to this dispatcher instance so
        # tests that patch ``dispatcher._send_key_chord`` keep working and the
        # system controller never duplicates chord logic.
        self.system_controller.chord_sender = lambda *codes: self._send_key_chord(*codes)

    # ------------------------------------------------------------- execution
    def execute(self, candidate: Candidate, raw_phrase: str = "", *, confirm: str = "") -> DispatchResult:
        """Launch a candidate, logging the resolved target, confidence, and errors.

        ``confirm`` is forwarded to destructive system actions (power); without
        it those actions return ``requires_confirmation`` instead of running.
        """
        confidence = round(float(candidate.confidence), 3)
        try:
            target = self._launch(candidate, confirm=confirm)
        except DispatchError as exc:
            detail = str(exc)
            LOGGER.error(
                "Dispatch failed: phrase=%r label=%r kind=%s target=%r confidence=%.3f error=%s",
                raw_phrase,
                candidate.label,
                candidate.kind,
                candidate.target,
                confidence,
                detail,
            )
            return DispatchResult(
                candidate=candidate,
                dispatched=False,
                confidence=confidence,
                message=f"Could not run \"{candidate.label}\": {detail}",
                detail=detail,
                target=candidate.target,
                error_code=getattr(exc, "error_code", "launch_failed"),
            )

        LOGGER.info(
            "Dispatch launched: phrase=%r label=%r kind=%s resolved=%r confidence=%.3f",
            raw_phrase,
            candidate.label,
            candidate.kind,
            target,
            confidence,
        )
        return DispatchResult(
            candidate=candidate,
            dispatched=True,
            confidence=confidence,
            message=f"Launched {candidate.label}",
            detail="",
            target=target,
        )

    def execute_system_action(self, action: str, target: str = "", *, confirm: str = "") -> DispatchResult:
        """Execute a native system action (virtual desktop, window, power).

        Destructive power actions return a ``requires_confirmation`` result
        unless ``confirm`` matches the confirmation token.
        """
        result = self.system_controller.execute(action, target, confirm=confirm)
        dispatch = self._run_system(result)
        if result.requires_confirmation:
            LOGGER.info(
                "System action requires confirmation: action=%s target=%s", action, target
            )
        elif dispatch.ok:
            LOGGER.info("System action succeeded: action=%s target=%s detail=%s", action, target, dispatch.message)
        else:
            LOGGER.error(
                "System action failed: action=%r target=%r error_code=%s error=%s",
                action,
                target,
                dispatch.error_code,
                dispatch.detail or dispatch.message,
            )
        return dispatch

    def execute_resolution(self, resolution: Resolution, *, confirm: str = "") -> DispatchResult:
        """Execute a resolution: immediate on a match, feedback otherwise."""
        if resolution.matched and resolution.candidate is not None:
            if resolution.intent.action == "close":
                result = self.close_app(
                    resolution.candidate.target or resolution.candidate.label,
                    force=resolution.intent.force,
                )
                if result.candidate is None:
                    result = replace(
                        result,
                        candidate=resolution.candidate,
                        confidence=round(float(resolution.candidate.confidence), 3),
                    )
                return result
            return self.execute(resolution.candidate, resolution.intent.raw, confirm=confirm)

        # Never silently execute ambiguous, unknown, or low-confidence commands.
        candidate = resolution.candidate
        confidence = round(resolution.confidence, 3)
        detail = resolution.message or "No matching target."
        error_code = "no_target"
        if resolution.intent.action == "close":
            error_code = "unknown_target" if resolution.status == "unknown" else "ambiguous_target"
        LOGGER.info(
            "Intent not executed: phrase=%r status=%s confidence=%.3f candidates=%s error_code=%s",
            resolution.intent.raw,
            resolution.status,
            confidence,
            [c.label for c in resolution.candidates],
            error_code,
        )
        return DispatchResult(
            candidate=candidate,
            dispatched=False,
            confidence=confidence,
            message=detail,
            detail=detail,
            target=candidate.target if candidate is not None else resolution.intent.target,
            error_code=error_code,
        )

    def _execute_candidate(self, resolution: Resolution, candidate: Candidate, *, confirm: str = "") -> DispatchResult:
        if resolution.intent.action == "close":
            result = self.close_app(candidate.target or candidate.label, force=resolution.intent.force)
            if result.candidate is None:
                result = replace(result, candidate=candidate, confidence=round(float(candidate.confidence), 3))
            return result
        return self.execute(candidate, resolution.intent.raw, confirm=confirm)

    def choose(self, resolution: Resolution, index_or_label: int | str) -> DispatchResult:
        """Execute a user-selected candidate from an ambiguous resolution."""
        if isinstance(index_or_label, int):
            if 0 <= index_or_label < len(resolution.candidates):
                return self._execute_candidate(resolution, resolution.candidates[index_or_label])
        else:
            needle = str(index_or_label).strip().casefold()
            for candidate in resolution.candidates:
                if candidate.label.casefold() == needle:
                    return self._execute_candidate(resolution, candidate)
        return DispatchResult(candidate=None, dispatched=False, message="That choice was not available.", error_code="not_available")

    # --------------------------------------------------------------- launching
    def _launch(self, candidate: Candidate, *, confirm: str = "") -> str:
        kind = candidate.kind
        target = candidate.target.strip()
        if not target and not candidate.url:
            raise DispatchError("no target configured")

        if kind == "browser":
            url = candidate.url or target
            if not url.lower().startswith(("http://", "https://")):
                url = "https://www.google.com"
            self._open_url(url)
            return url

        if kind in {"url", "search"}:
            url = candidate.url or target
            self._open_url(url)
            return url

        if kind == "setting":
            if sys.platform.startswith("win"):
                self._os_startfile(target)
                return target
            raise DispatchError(
                f"Windows settings target '{target}' is only available on Windows",
                "unsupported_platform",
            )

        if kind == "shortcut":
            return self._launch_shortcut(target)

        if kind == "system":
            if confirm:
                return self._launch_system(target, confirm=confirm)
            return self._launch_system(target)

        if kind == "shell":
            if not self.allow_shell_commands:
                raise DispatchError("shell commands are disabled in config.json", "shell_disabled")
            full = " ".join((target, *candidate.arguments)).strip()
            lowered = full.casefold()
            if not any(lowered == p.strip() or lowered.startswith(p) for p in self._SAFE_SHELL_PREFIXES):
                raise DispatchError("shell command is not in the allowed command set", "shell_not_allowed")
            self._popen(full, shell=True)
            return full

        if kind in {"app", "application", "open"}:
            return self._launch_app(candidate)

        raise DispatchError(f"unsupported target kind '{kind}'", "unsupported_kind")

    def _launch_app(self, candidate: Candidate) -> str:
        target = candidate.target.strip().strip('"')
        if not target:
            raise DispatchError("no executable configured", "no_target")

        if target.lower() == "default-browser" or candidate.short_id == "browser":
            url = candidate.url or "https://www.google.com"
            if not url.lower().startswith(("http://", "https://")):
                url = "https://www.google.com"
            self._open_url(url)
            return url

        resolved = self.resolve_executable(target)
        if resolved:
            args = [resolved, *_quote_args(candidate.arguments)]
            self._popen(args, shell=False, cwd=candidate.working_dir or None)
            return resolved

        # Windows Start Menu .lnk, .url, .appref-ms, or shell URI/name fallback.
        path = Path(target).expanduser()
        suffix = path.suffix.lower()
        if suffix in {".lnk", ".url", ".appref-ms", ".bat", ".cmd"}:
            if suffix in {".bat", ".cmd"}:
                if not path.is_file():
                    raise DispatchError(f"script '{path}' was not found", "script_not_found")
                self._popen(["cmd.exe", "/c", str(path), *_quote_args(candidate.arguments)], shell=False, cwd=candidate.working_dir or None)
            else:
                if suffix != ".lnk" and not path.exists():
                    raise DispatchError(f"shortcut '{path}' was not found", "shortcut_not_found")
                self._os_startfile(str(path))
            return str(path)

        if sys.platform.startswith("win") and self._is_safe_windows_target(target):
            if candidate.arguments:
                self._popen([target, *_quote_args(candidate.arguments)], shell=False)
                return target
            self._os_startfile(target)
            return target

        raise DispatchError(f"application '{target}' was not found", "not_found")

    # ----------------------------------------------------------- shortcuts
    def _launch_shortcut(self, action: str) -> str:
        """Send one allowlisted, non-destructive key chord to the active window.

        Anything outside :data:`ALLOWED_SHORTCUTS` / :data:`SHORTCUT_CHORDS` is
        rejected; no shell, process termination or destructive system action can
        be reached through this path.
        """
        name = re.sub(r"[\s\-]+", "_", str(action or "").strip().lower()).strip("_")
        if name not in ALLOWED_SHORTCUTS or name not in SHORTCUT_CHORDS:
            raise DispatchError(f"shortcut '{name or action}' is not allowed", "shortcut_not_allowed")
        result = self.system_controller.allowed_shortcut(name)
        if not result.ok:
            raise DispatchError(result.message, result.error_code or "shortcut_failed")
        return result.target or name

    # ----------------------------------------------------------- system surfaces
    def _launch_system(self, surface: str, *, confirm: str = "") -> str:
        """Run a Windows system target through the controller.

        Plain surface names (``start-menu``) open a shell surface; prefixed
        targets encode richer actions: ``virtual-desktop:next``,
        ``window:minimize``, ``window:minimize:chrome`` (named window),
        ``power:restart`` (confirmation-gated), ``shortcut:new_tab`` (allowlisted
        key chord only).
        """
        original = (surface or "").strip()
        raw = original.lower()
        if ":" in raw:
            action, _, sub = raw.partition(":")
            if action == "virtual-desktop":
                result = self.system_controller.virtual_desktop(sub)
            elif action == "window":
                _, _, window_target = original.partition(":")
                sub_action, _, window_name = window_target.partition(":")
                result = self.system_controller.window_action(sub_action.lower(), window_name.strip())
            elif action == "power":
                result = self.system_controller.power(sub, confirm=confirm)
            elif action == "shortcut":
                return self._launch_shortcut(sub)
            else:
                raise DispatchError(f"Unknown system action '{raw}'", "unknown_action")
        else:
            result = self.system_controller.open_surface(raw)
        if not result.ok:
            if result.requires_confirmation:
                raise DispatchError(result.message, "confirmation_required")
            raise DispatchError(result.message, result.error_code or "system_failed")
        return result.target or raw

    def _run_system(self, resolution_result: SystemResult) -> DispatchResult:
        """Convert a controller :class:`SystemResult` into a :class:`DispatchResult`."""
        if resolution_result.ok:
            return DispatchResult(
                None,
                True,
                message=resolution_result.message,
                target=resolution_result.target,
            )
        return DispatchResult(
            None,
            False,
            message=resolution_result.message,
            detail=resolution_result.detail or resolution_result.message,
            target=resolution_result.target,
            error_code=resolution_result.error_code or "system_failed",
        )

    @staticmethod
    def _send_key_chord(*key_codes: int) -> None:
        """Backwards-compatible helper delegating to the system controller."""
        try:
            SystemController.send_key_chord(*key_codes)
        except SystemError as exc:
            raise DispatchError(str(exc), exc.error_code) from exc

    @staticmethod
    def _focus_taskbar() -> bool:
        return SystemController.focus_taskbar()

    # --------------------------------------------------------------- resolving
    def resolve_executable(self, target: str) -> str | None:
        """Resolve an absolute path, project path, PATH entry, or App Paths entry."""
        raw = target.strip().strip('"')
        path = Path(raw).expanduser()
        if path.is_file():
            return str(path)
        local = Path(__file__).resolve().parent.parent / raw
        if local.is_file():
            return str(local)
        found = shutil.which(raw)
        if found:
            return found
        if sys.platform.startswith("win"):
            for name in self._app_path_names(raw):
                app_path = self._app_path_from_registry(name)
                if app_path:
                    return app_path
        return None

    @staticmethod
    def _app_path_names(target: str) -> list[str]:
        base = Path(target.strip().strip('"')).name
        names = [base]
        if not base.lower().endswith(".exe"):
            names.append(f"{base}.exe")
        return names

    @staticmethod
    def _app_path_from_registry(name: str) -> str | None:
        try:
            import winreg  # type: ignore
        except ImportError:
            return None
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, rf"{_APPS_KEY}\{name}") as key:
                    value, _ = winreg.QueryValueEx(key, "")
            except OSError:
                continue
            candidate = str(value).strip().strip('"')
            if candidate and Path(candidate).is_file():
                return candidate
            if candidate:
                found = shutil.which(candidate)
                if found:
                    return found
        return None

    @staticmethod
    def _is_safe_windows_target(target: str) -> bool:
        cleaned = target.strip().strip('"')
        if not cleaned or len(cleaned) > 160:
            return False
        if any(ch in cleaned for ch in "&|<>^;!()"):
            return False
        return not any(ch in cleaned for ch in ("\n", "\r", "\x00"))

    # ------------------------------------------------------------- primitives
    @staticmethod
    def _open_url(url: str) -> None:
        if any(ch in url for ch in ("\n", "\r", "\x00")):
            raise DispatchError("URL contains invalid control characters")
        try:
            import webbrowser

            if webbrowser.open(url):
                return
        except Exception:
            pass
        try:
            if sys.platform.startswith("win"):
                import os

                os.startfile(url)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", url], start_new_session=True)
            else:
                subprocess.Popen(["xdg-open", url], start_new_session=True)
        except (OSError, ValueError) as exc:
            raise DispatchError(f"could not open URL '{url}': {type(exc).__name__}: {exc}", "url_open_failed") from exc

    @staticmethod
    def _os_startfile(target: str) -> None:
        import os

        try:
            os.startfile(target)  # type: ignore[attr-defined]
        except (OSError, ValueError) as exc:
            code = "not_found" if getattr(exc, "winerror", None) == 2 or isinstance(exc, FileNotFoundError) else "open_failed"
            raise DispatchError(f"could not open '{target}': {type(exc).__name__}: {exc}", code) from exc

    @staticmethod
    def _popen(args: Any, *, shell: bool, cwd: str | None = None) -> None:
        kwargs: dict[str, object] = {"shell": shell}
        if cwd:
            kwargs["cwd"] = cwd
        if sys.platform.startswith("win"):
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        try:
            subprocess.Popen(args, **kwargs)
        except (OSError, ValueError) as exc:
            detail = str(exc) or type(exc).__name__
            raise DispatchError(f"{type(exc).__name__}: {detail}", "launch_failed") from exc

    # ------------------------------------------------------------- termination
    @staticmethod
    def _taskkill_command(proc_name: str, force: bool) -> list[str]:
        """Build a taskkill command: graceful by default, /F only when forced."""
        cmd = ["taskkill", "/IM", proc_name]
        if force:
            cmd.append("/F")
        return cmd

    def _find_matching_processes(self, proc_name: str) -> tuple[list[str], list[int], str]:
        """Return (matching running process names, matching PIDs, lookup error detail)."""
        target = proc_name.casefold()
        if psutil is not None:
            try:
                matches: list[str] = []
                pids: list[int] = []
                for proc in psutil.process_iter(["pid", "name", "exe"]):
                    try:
                        info = proc.info or {}
                        p_name = str(info.get("name") or "").strip()
                        p_exe = str(info.get("exe") or "").strip()
                        raw_pid = info.get("pid")
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        continue
                    names = {p_name.casefold()}
                    if p_exe:
                        names.add(Path(p_exe).name.casefold())
                    names.discard("")
                    stems = {name[:-4] if name.endswith(".exe") else name for name in names}
                    if target in names or target in stems:
                        if any(is_protected_process(name) for name in names):
                            continue
                        if p_name and p_name not in matches:
                            matches.append(p_name)
                        if raw_pid is not None:
                            try:
                                pid = int(raw_pid)
                            except (TypeError, ValueError):
                                pid = 0
                            if pid > 0 and pid not in pids:
                                pids.append(pid)
                return matches, pids, ""
            except Exception as exc:  # pragma: no cover - defensive fallback
                LOGGER.warning("psutil process scan failed, falling back to tasklist: %s", exc)

        if sys.platform.startswith("win"):
            try:
                completed = subprocess.run(
                    ["tasklist", "/FO", "CSV", "/NH"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception as exc:
                return [], [], f"{type(exc).__name__}: {exc}"
            if completed.returncode != 0:
                err = (completed.stderr or completed.stdout or "").strip()
                return [], [], err or f"tasklist exited with code {completed.returncode}"
            matches = []
            pids = []
            for row in csv.reader(io.StringIO(completed.stdout or "")):
                if not row:
                    continue
                name = row[0].strip()
                if not name:
                    continue
                lowered = name.casefold()
                stem = lowered[:-4] if lowered.endswith(".exe") else lowered
                if lowered == target or stem == target:
                    if is_protected_process(name):
                        continue
                    if name not in matches:
                        matches.append(name)
                    if len(row) > 1:
                        try:
                            pid = int(row[1].strip())
                        except ValueError:
                            pid = 0
                        if pid > 0 and pid not in pids:
                            pids.append(pid)
            return matches, pids, ""

        return [], [], "no process enumeration backend available"

    # ------------------------------------------------- generic live-window match
    def _pid_process_names(self) -> dict[int, str]:
        """Map running PID -> process image name (psutil only; best-effort)."""
        if psutil is None:
            return {}
        mapping: dict[int, str] = {}
        try:
            for proc in psutil.process_iter(["pid", "name"]):
                try:
                    info = proc.info or {}
                    pid = int(info.get("pid") or 0)
                    name = str(info.get("name") or "").strip()
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
                if pid > 0 and name:
                    mapping[pid] = name
        except Exception as exc:  # pragma: no cover - defensive
            LOGGER.warning("psutil PID name map failed: %s", exc)
            return {}
        return mapping

    def _find_live_window_matches(
        self, target: str, *, min_score: float = 0.78
    ) -> list[dict[str, object]]:
        """Fuzzy-match a spoken target against current visible top-level windows.

        Generic and non-hardcoded: enumerates visible windows (title, PID) and
        their owning process name, scores each against the normalized/scribed
        target with :func:`score_window_match`, and drops any window owned by
        a :data:`PROTECTED_PROCESSES` entry. Returns matches sorted by score
        descending as ``{hwnd, title, pid, process, score}`` dicts.
        """
        query = str(target or "").strip()
        if not query:
            return []
        try:
            windows = self.system_controller.list_visible_windows()
        except Exception as exc:  # pragma: no cover - defensive
            LOGGER.warning("Visible window enumeration failed: %s", exc)
            return []
        if not windows:
            return []
        pid_names = self._pid_process_names()
        matches: list[dict[str, object]] = []
        for hwnd, title, pid in windows:
            process = pid_names.get(int(pid), "") if pid else ""
            process_stem = process[:-4] if process.lower().endswith(".exe") else process
            if is_protected_process(process) or is_protected_process(process_stem) or is_protected_process(title):
                continue
            score = score_window_match(query, title)
            if process_stem:
                score = max(score, score_window_match(query, process_stem))
            if score < min_score:
                continue
            matches.append(
                {
                    "hwnd": int(hwnd),
                    "title": str(title),
                    "pid": int(pid or 0),
                    "process": process or process_stem,
                    "score": round(float(score), 3),
                }
            )
        matches.sort(key=lambda item: float(item["score"]), reverse=True)
        return matches

    def _post_wm_close(self, hwnds: Iterable[int]) -> tuple[int, bool]:
        """Unified graceful path: post ``WM_CLOSE`` to the given window handles.

        Returns ``(closed_count, permission_denied)``. ``permission_denied`` is
        True when ``PostMessageW`` fails with ``ERROR_ACCESS_DENIED`` (5) —
        typical for elevated targets like Task Manager under UIPI. Never
        terminates a process.
        """
        self._last_close_error = ""
        handles = [int(h) for h in hwnds if int(h) > 0]
        if not handles or not sys.platform.startswith("win"):
            return 0, False
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            wm_close = 0x0010
            error_access_denied = 5
            closed = 0
            denied = False
            for hwnd in handles:
                try:
                    posted = user32.PostMessageW(hwnd, wm_close, 0, 0)
                    if posted:
                        closed += 1
                    else:
                        err = 0
                        try:
                            err = int(user32.GetLastError() or 0)
                        except Exception:
                            err = 0
                        if err == error_access_denied:
                            denied = True
                except Exception:
                    continue
            if closed == 0 and denied:
                self._last_close_error = "permission_denied"
            return closed, denied
        except Exception:
            return 0, False

    def _close_window_gracefully(self, proc_name: str, pids: Iterable[int] | None = None) -> bool:
        """Send WM_CLOSE to top-level windows owned by the process.

        This is the graceful path used before ``taskkill``; it lets apps like
        Task Manager shut down normally (saving state, closing dialogs) rather
        than being force-terminated. ``pids`` are the PIDs of the matching
        processes already discovered by :meth:`_find_matching_processes`, so
        the window enumeration never spawns ``tasklist`` per window. Returns
        True if at least one window was asked to close.

        When ``PostMessageW`` fails because the target is elevated / UIPI
        blocks the message (``GetLastError() == 5`` / Access is denied),
        ``self._last_close_error`` is set to ``"permission_denied"`` so callers
        can report an explicit admin-required reason instead of a generic
        failure.
        """
        self._last_close_error = ""
        if not sys.platform.startswith("win"):
            return False
        try:
            import ctypes
            from ctypes import wintypes

            if pids is None:
                matches, resolved_pids, error = self._find_matching_processes(proc_name)
                if error or not matches:
                    return False
                known_pids = {int(pid) for pid in resolved_pids if int(pid) > 0}
            else:
                known_pids = {int(pid) for pid in pids if int(pid) > 0}
            if not known_pids:
                return False

            user32 = ctypes.windll.user32
            gw_owner = 4
            handles: list[int] = []

            enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def _callback(hwnd, _lparam):
                try:
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if not pid.value or pid.value not in known_pids:
                        return True
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    # Only top-level windows (no owner).
                    if user32.GetWindow(hwnd, gw_owner):
                        return True
                    if user32.GetWindowTextLengthW(hwnd) == 0:
                        return True
                    handles.append(int(hwnd))
                except Exception:
                    pass
                return True

            user32.EnumWindows(enum_proc(_callback), 0)
            closed, denied = self._post_wm_close(handles)
            return closed > 0
        except Exception:
            return False

    # Window classes/titles used by the Windows Settings host. Kept narrow so
    # the fallback never touches unrelated applications.
    _SETTINGS_WINDOW_CLASSES: frozenset[str] = frozenset(
        {"applicationframehost", "systemsettings", "immersivesettingswindow", "windows.ui.core.corewindow"}
    )
    _SETTINGS_WINDOW_TITLE_HINTS: tuple[str, ...] = ("settings", "إعدادات", "paramètres", "einstellungen", "ajustes", "ayarlar", "настройки", "设置")

    def _close_settings_window_by_class_or_title(self) -> bool:
        """Safe fallback for Windows 11 Settings hosts: WM_CLOSE only.

        On some Windows 11 builds the visible Settings window is owned by a
        host process other than ``SystemSettings.exe`` (for example
        ``ApplicationFrameHost``). This enumerates visible top-level windows
        whose class name or title matches the Settings host narrowly and
        posts ``WM_CLOSE`` only. Never terminates a process. Returns True if a
        window was asked to close.
        """
        if not sys.platform.startswith("win"):
            return False
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            wm_close = 0x0010
            gw_owner = 4
            closed = 0
            enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def _window_text(hwnd) -> str:
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return ""
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                return str(buf.value or "")

            def _class_name(hwnd) -> str:
                buf = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, buf, 256)
                return str(buf.value or "")

            def _callback(hwnd, _lparam):
                nonlocal closed
                try:
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    if user32.GetWindow(hwnd, gw_owner):
                        return True
                    title = _window_text(hwnd).strip().casefold()
                    if not title:
                        return True
                    cls = _class_name(hwnd).strip().casefold()
                    # Match only the Settings host classes when the title
                    # confirms it is Settings (or a localized equivalent).
                    title_match = any(hint in title for hint in self._SETTINGS_WINDOW_TITLE_HINTS)
                    if cls in self._SETTINGS_WINDOW_CLASSES and title_match:
                        user32.PostMessageW(hwnd, wm_close, 0, 0)
                        closed += 1
                    elif title in {"settings", "إعدادات", "الإعدادات"}:
                        user32.PostMessageW(hwnd, wm_close, 0, 0)
                        closed += 1
                except Exception:
                    pass
                return True

            user32.EnumWindows(enum_proc(_callback), 0)
            return closed > 0
        except Exception:
            return False

    def _close_uri_target(self, raw_name: str, uri: str, *, force: bool) -> DispatchResult:
        """Close a URI target when it names Windows Settings; otherwise skip."""
        if not str(uri or "").casefold().startswith("ms-settings:"):
            reason = (
                f"'{uri}' is a system page or URI, not a running application, "
                "so it cannot be closed as a process."
            )
            LOGGER.warning(
                "Close skipped: target=%r resolved=%r error_code=not_a_process reason=%s",
                raw_name,
                uri,
                reason,
            )
            return DispatchResult(None, False, message=reason, detail=reason, target=uri, error_code="not_a_process")
        return self._close_settings_window(raw_name, uri, force=force)

    def _resolve_process_lookup(self, proc_name: str) -> tuple[list[str], list[int], str]:
        """Call :meth:`_find_matching_processes` and tolerate mock/empty returns."""
        found = self._find_matching_processes(proc_name)
        if not found:
            return [], [], ""
        if isinstance(found, int):
            return [proc_name], [found], ""
        try:
            matches, pids, lookup_error = found
        except (TypeError, ValueError):
            return [], [], ""
        if pids is None:
            pids = []
        if isinstance(pids, int):
            pids = [pids]
        return list(matches or []), [int(pid) for pid in pids if int(pid) > 0], str(lookup_error or "")

    def _close_settings_window(self, raw_name: str, uri: str, *, force: bool) -> DispatchResult:
        """Close the Windows Settings window for an ``ms-settings:`` target gracefully.

        Settings is hosted by ``SystemSettings.exe``; it is closed with
        ``WM_CLOSE`` first and never forcibly terminated. Other URIs stay
        ``not_a_process``.
        """
        if is_protected_process(_SETTINGS_URI_PROCESS):
            reason = f"Closing '{_SETTINGS_URI_PROCESS}' is not allowed for safety (protected system process)."
            LOGGER.error(
                "Close rejected: target=%r resolved=%r error_code=protected_process reason=%s",
                raw_name,
                uri,
                reason,
            )
            return DispatchResult(None, False, message=reason, detail=reason, target=uri, error_code="protected_process")
        if not sys.platform.startswith("win"):
            detail = "Closing Windows Settings is only supported on Windows"
            LOGGER.error("Close failed: target=%r resolved=%r error_code=unsupported_platform", raw_name, uri)
            return DispatchResult(None, False, message=detail, detail=detail, target=uri, error_code="unsupported_platform")

        # Look up the Settings host process (never the URI) and pass its PIDs
        # to WM_CLOSE enumeration.
        matches, pids, lookup_error = self._resolve_process_lookup(_SETTINGS_URI_PROCESS)
        if not matches or not pids:
            if lookup_error:
                reason = f"Could not inspect running processes for Windows Settings: {lookup_error}"
                LOGGER.error(
                    "Close failed: target=%r resolved=%r error_code=process_lookup_failed error=%s",
                    raw_name,
                    uri,
                    lookup_error,
                )
                return DispatchResult(None, False, message=reason, detail=lookup_error, target=uri, error_code="process_lookup_failed")
            reason = "Windows Settings is not open. Open it first, or check the name."
            LOGGER.warning(
                "Close skipped: target=%r resolved=%r error_code=not_running reason=%s",
                raw_name,
                uri,
                reason,
            )
            return DispatchResult(None, False, message=reason, detail=reason, target=uri, error_code="not_running")

        # Graceful path only: WM_CLOSE lets Settings save state; never fall
        # through to taskkill /F for a system URI. Only the Settings host's
        # own windows are targeted. If the host has no visible top-level window
        # (Windows 11 may host Settings elsewhere), fall back to a narrow
        # class/title WM_CLOSE match — still never force termination.
        if self._close_window_gracefully(_SETTINGS_URI_PROCESS, pids=pids) or self._close_settings_window_by_class_or_title():
            LOGGER.info(
                "Close requested via window message: target=%r resolved=%r pid_count=%d force=%s",
                raw_name,
                uri,
                len(pids),
                force,
            )
            return DispatchResult(None, True, message="Closed Windows Settings", target=uri)

        reason = (
            "Windows Settings has no closeable top-level window right now. "
            "It could not be closed safely without force termination."
        )
        LOGGER.warning(
            "Close skipped: target=%r resolved=%r error_code=close_window_failed reason=%s",
            raw_name,
            uri,
            reason,
        )
        return DispatchResult(None, False, message=reason, detail=reason, target=uri, error_code="close_window_failed")

    def close_app(self, target_name: str, force: bool = False) -> DispatchResult:
        """Safely close running processes matching a spoken app/process name."""
        raw_name = str(target_name or "").strip().strip('"')
        if not raw_name:
            message = "No application name provided to close."
            LOGGER.warning("Close rejected: error_code=no_target reason=%s", message)
            return DispatchResult(None, False, message=message, detail=message, error_code="no_target")

        key = normalize_text(raw_name)
        if key in _BROWSER_CLOSE_ALIASES:
            # Web pages / "the browser" -> close the user's default browser,
            # never a hard-coded chrome.exe.
            resolved_browser = default_browser_process()
            if not resolved_browser:
                reason = (
                    f"Could not determine the default browser to close for '{raw_name}'. "
                    "Name the browser explicitly (for example 'close edge' or 'close chrome')."
                )
                LOGGER.warning(
                    "Close skipped: target=%r error_code=browser_unknown reason=%s",
                    raw_name,
                    reason,
                )
                return DispatchResult(
                    None,
                    False,
                    message=reason,
                    detail=reason,
                    target=raw_name,
                    error_code="browser_unknown",
                )
            proc_name = resolved_browser
        else:
            proc_name = _CLOSE_ALIASES.get(key, raw_name)
        if (
            not proc_name.lower().endswith(".exe")
            and sys.platform.startswith("win")
            and not any(ch in proc_name for ch in (":", "\\", "/"))
        ):
            proc_name = f"{proc_name}.exe"

        if is_protected_process(raw_name) or is_protected_process(proc_name):
            reason = f"Closing '{proc_name}' is not allowed for safety (protected system process)."
            LOGGER.error(
                "Close rejected: target=%r resolved=%r error_code=protected_process reason=%s",
                raw_name,
                proc_name,
                reason,
            )
            return DispatchResult(
                None,
                False,
                message=reason,
                detail=reason,
                target=proc_name,
                error_code="protected_process",
            )

        if _is_uri_target(proc_name):
            if proc_name.casefold().startswith("ms-settings:"):
                return self._close_uri_target(raw_name, proc_name, force=force)
            reason = (
                f"'{proc_name}' is a system page or URI, not a running application, "
                "so it cannot be closed as a process."
            )
            LOGGER.warning(
                "Close skipped: target=%r resolved=%r error_code=not_a_process reason=%s",
                raw_name,
                proc_name,
                reason,
            )
            return DispatchResult(
                None,
                False,
                message=reason,
                detail=reason,
                target=proc_name,
                error_code="not_a_process",
            )

        matches, pids, lookup_error = self._find_matching_processes(proc_name)
        if lookup_error:
            reason = f"Could not inspect running processes for '{proc_name}': {lookup_error}"
            LOGGER.error(
                "Close failed: target=%r resolved=%r error_code=process_lookup_failed error=%s",
                raw_name,
                proc_name,
                lookup_error,
            )
            return DispatchResult(
                None,
                False,
                message=reason,
                detail=lookup_error,
                target=proc_name,
                error_code="process_lookup_failed",
            )

        if not matches:
            # Generic live-window matching: for targets that are not exact
            # aliases, fuzzy-match currently visible top-level windows (title +
            # owning process name) so any open window can be closed without
            # per-app hardcoding. Protected processes are filtered out by
            # ``_find_live_window_matches``.
            is_exact_alias = key in _CLOSE_ALIASES
            window_matches = [] if is_exact_alias else self._find_live_window_matches(raw_name)
            if window_matches:
                handles = [int(item["hwnd"]) for item in window_matches]
                closed_count, denied = self._post_wm_close(handles)
                top = window_matches[0]
                top_title = str(top.get("title") or proc_name)
                top_process = str(top.get("process") or proc_name)
                if closed_count > 0:
                    LOGGER.info(
                        "Close requested via live window match: target=%r matched=%r process=%r windows=%d score=%.3f",
                        raw_name,
                        top_title,
                        top_process,
                        closed_count,
                        float(top.get("score") or 0.0),
                    )
                    return DispatchResult(
                        None,
                        True,
                        message=f"Closed {top_title}",
                        target=top_process or top_title,
                    )
                if denied:
                    reason = (
                        f"'{top_title}' is running elevated. Closing it requires administrator "
                        "rights; KovaSync will not force-terminate it."
                    )
                    LOGGER.warning(
                        "Close denied: target=%r matched=%r process=%r error_code=permission_denied reason=%s",
                        raw_name,
                        top_title,
                        top_process,
                        reason,
                    )
                    return DispatchResult(
                        None,
                        False,
                        message=reason,
                        detail=reason,
                        target=top_process or top_title,
                        error_code="permission_denied",
                    )
                reason = f"Could not close the window '{top_title}'. It may be protected or unavailable."
                LOGGER.warning(
                    "Close failed: target=%r matched=%r process=%r error_code=close_window_failed reason=%s",
                    raw_name,
                    top_title,
                    top_process,
                    reason,
                )
                return DispatchResult(
                    None,
                    False,
                    message=reason,
                    detail=reason,
                    target=top_process or top_title,
                    error_code="close_window_failed",
                )
            reason = f"'{proc_name}' is not running. Open it first, or check the name."
            LOGGER.warning(
                "Close skipped: target=%r resolved=%r error_code=not_running reason=%s",
                raw_name,
                proc_name,
                reason,
            )
            return DispatchResult(
                None,
                False,
                message=reason,
                detail=reason,
                target=proc_name,
                error_code="not_running",
            )

        # Graceful window close first (no /F, no process termination). This is
        # how Task Manager, browsers, editors and other apps should exit; it
        # preserves unsaved state and does not require elevation.
        graceful_ok = False
        if not force:
            graceful_ok = self._close_window_gracefully(proc_name, pids=pids)
        if graceful_ok:
            LOGGER.info(
                "Close requested via window message: target=%r resolved=%r",
                raw_name,
                proc_name,
            )
            return DispatchResult(
                None,
                True,
                message=f"Closed {proc_name}",
                target=proc_name,
            )
        if not force and self._last_close_error == "permission_denied":
            # WM_CLOSE was blocked by UIPI (e.g. elevated Task Manager). Never
            # escalate to force termination; report an explicit admin-required
            # reason instead.
            reason = (
                f"'{proc_name}' is running elevated. Closing it requires administrator "
                "rights; KovaSync will not force-terminate it."
            )
            LOGGER.warning(
                "Close denied: target=%r resolved=%r error_code=permission_denied reason=%s",
                raw_name,
                proc_name,
                reason,
            )
            return DispatchResult(
                None,
                False,
                message=reason,
                detail=reason,
                target=proc_name,
                error_code="permission_denied",
            )

        if not sys.platform.startswith("win"):
            # Non-Windows fallback: psutil only.
            if psutil is None:
                detail = "taskkill is only available on Windows"
                LOGGER.error("Close failed: target=%r resolved=%r error_code=unsupported_platform error=%s", raw_name, proc_name, detail)
                return DispatchResult(None, False, message=detail, detail=detail, target=proc_name, error_code="unsupported_platform")
            closed = 0
            for name in matches:
                for proc in psutil.process_iter(["name"]):
                    try:
                        if str(proc.info.get("name") or "").casefold() == name.casefold():
                            proc.kill() if force else proc.terminate()
                            closed += 1
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        continue
            if closed:
                message = f"Forcefully stopped {proc_name}" if force else f"Closed {closed} instance(s) of {proc_name}"
                LOGGER.info("Close succeeded: target=%r resolved=%r closed=%d", raw_name, proc_name, closed)
                return DispatchResult(None, True, message=message, target=proc_name)
            detail = "access denied while closing process"
            LOGGER.error("Close failed: target=%r resolved=%r error_code=access_denied error=%s", raw_name, proc_name, detail)
            return DispatchResult(None, False, message=f"Could not close {proc_name}: {detail}", detail=detail, target=proc_name, error_code="access_denied")

        cmd = self._taskkill_command(proc_name, force)
        try:
            completed = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            LOGGER.error(
                "Close failed: target=%r resolved=%r command=%s error_code=taskkill_failed error=%s",
                raw_name,
                proc_name,
                cmd,
                detail,
            )
            return DispatchResult(None, False, message=f"Could not close {proc_name}: {detail}", detail=detail, target=proc_name, error_code="taskkill_failed")

        if completed.returncode == 0:
            count = len(matches)
            message = f"Forcefully stopped {proc_name}" if force else f"Closed {count} instance(s) of {proc_name}"
            LOGGER.info(
                "Close succeeded: target=%r resolved=%r command=%s closed=%d",
                raw_name,
                proc_name,
                cmd,
                count,
            )
            return DispatchResult(None, True, message=message, target=proc_name)

        reason = (completed.stderr or completed.stdout or "").strip() or f"taskkill exited with code {completed.returncode}"
        lowered_reason = reason.casefold()
        if "access is denied" in lowered_reason or "access denied" in lowered_reason:
            error_code = "access_denied"
        elif "not found" in lowered_reason or "no running instance" in lowered_reason:
            error_code = "not_found"
        else:
            error_code = "close_failed"
        LOGGER.error(
            "Close failed: target=%r resolved=%r command=%s error_code=%s error=%s",
            raw_name,
            proc_name,
            cmd,
            error_code,
            reason,
        )
        return DispatchResult(
            None,
            False,
            message=f"Could not close {proc_name}: {reason}",
            detail=reason,
            target=proc_name,
            error_code=error_code,
        )


# --------------------------------------------------------------------------- #
# Compatibility facade for the older ``ActionDispatcher`` API/tests.
# --------------------------------------------------------------------------- #


class ActionDispatcher:
    """Legacy-compatible phrase dispatcher backed by the new intent engine."""

    def __init__(self, commands, allow_shell_commands: bool = False) -> None:
        from core.targets import URL_RE  # noqa: F401

        self.commands = tuple(commands)
        self._dispatcher = Dispatcher(allow_shell_commands=allow_shell_commands)
        self._engine = self._build_engine()

    def _build_engine(self):
        from core.intent_engine import IntentEngine
        from core.targets import is_url

        overrides = []
        for command in self.commands:
            action = command.action
            target = command.target
            if is_url(target):
                action = "url"
            overrides.append(
                {
                    "name": command.display_name,
                    "phrases": list(command.phrases),
                    "action": action,
                    "target": target,
                    "args": list(command.args),
                }
            )
        return IntentEngine((), include_builtins=False) if not overrides else self._engine_with(overrides)

    def _engine_with(self, overrides):
        from core.intent_engine import IntentEngine

        return IntentEngine((), overrides=overrides, include_builtins=False)

    def match(self, phrase: str):
        normalized = phrase.strip().casefold()
        for command in self.commands:
            if any(p.strip().casefold() == normalized for p in command.phrases):
                return command
        return None

    def dispatch(self, phrase: str) -> DispatchResult:
        resolution = self._engine.resolve(phrase)
        result = self._dispatcher.execute_resolution(resolution)
        if result.candidate is None:
            return DispatchResult(candidate=None, dispatched=False, message="No matching command found.")
        return result
