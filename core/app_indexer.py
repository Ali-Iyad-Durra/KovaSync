"""Automatic Windows application discovery with a local JSON cache."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import re
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Iterable

LOGGER = logging.getLogger("kova_sync.indexer")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_PATH = PROJECT_ROOT / "data" / "app_index.json"

_WINDOWS_RESERVED = {
    "unins000", "uninstall", "uninstaller", "setup", "install", "update", "updater",
    "repair", "readme", "license", "license", "crashreport", "crashreporter",
    "register", "registerprotocol", "elevate", "helper", "service", "daemon",
}


@dataclass(frozen=True)
class IndexedApp:
    """One discovered application or shortcut."""

    name: str
    target: str
    arguments: tuple[str, ...] = ()
    source: str = "start-menu"
    working_dir: str = ""
    url: str = ""

    @property
    def is_url(self) -> bool:
        return bool(self.url) or self.target.lower().startswith(("http://", "https://"))

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "target": self.target,
            "arguments": list(self.arguments),
            "source": self.source,
            "working_dir": self.working_dir,
            "url": self.url,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "IndexedApp":
        arguments = raw.get("arguments", [])
        if isinstance(arguments, str):
            arguments = [arguments]
        return cls(
            name=str(raw.get("name", "")).strip(),
            target=str(raw.get("target", "")).strip(),
            arguments=tuple(str(a) for a in arguments if str(a).strip()),
            source=str(raw.get("source", "start-menu")),
            working_dir=str(raw.get("working_dir", "")),
            url=str(raw.get("url", "")),
        )


def _clean_name(stem: str) -> str:
    name = re.sub(r"\s*\.appref-ms$", "", stem, flags=re.IGNORECASE)
    name = re.sub(r"\.(lnk|exe|url)$", "", name, flags=re.IGNORECASE)
    name = name.replace("_", " ").strip()
    return re.sub(r"\s+", " ", name)


def _is_junk(name: str, target: str = "") -> bool:
    lowered = name.strip().lower()
    if not lowered or lowered in _WINDOWS_RESERVED:
        return True
    if lowered.startswith(("unins", "uninstall", "setup ", "update ")):
        return True
    if target:
        t = target.lower()
        if t.endswith((".chm", ".hlp", ".txt", ".pdf", ".msi", ".ico", ".png")):
            return True
        if any(part in t for part in ("\\windows\\system32\\", "\\windows\\syswow64\\")):
            # System executables can still be useful, but not noisy helpers.
            if any(part in t for part in ("unins", "msiexec", "rundll32")):
                return True
    return False


def _expand_env_path(target: str) -> str:
    """Expand Windows environment variables inside a shortcut target."""
    if "%" not in target:
        return target
    import os

    expanded = os.path.expandvars(target)
    return expanded if "%" not in expanded else target


def _split_arguments(value: str) -> tuple[str, ...]:
    """Split a Windows command line into arguments, honoring quotes."""
    if not value.strip():
        return ()
    try:
        import shlex

        # posix=False keeps Windows backslashes intact.
        return tuple(shlex.split(value, posix=False))
    except ValueError:
        return (value.strip(),)


def _read_lnk_registry(path: Path) -> str:
    """Read a .lnk target from the Windows Shell Link MRU registry cache.

    Explorer records recently opened shortcuts there with their resolved
    target path. This is fast (no COM/PowerShell) and handles most Start Menu
    entries when pywin32 is not installed.
    """
    if not sys.platform.startswith("win"):
        return ""
    try:
        import winreg  # type: ignore
    except ImportError:
        return ""
    key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\RecentDocs\.lnk"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            count = winreg.QueryInfoKey(key)[1]
            values: list[tuple[int, bytes]] = []
            for index in range(count):
                try:
                    name, value, _value_type = winreg.EnumValue(key, index)
                except OSError:
                    continue
                if name.isdigit() and isinstance(value, bytes):
                    values.append((int(name), value))
    except OSError:
        return ""

    # MRU values are ordered newest first; a value starts with the item name
    # then target path fragments. Match by the shortcut file name.
    stem = path.stem.lower()
    for _, raw in sorted(values):
        text = raw.decode("utf-16-le", errors="ignore")
        chunks = [chunk.strip("\x00") for chunk in text.split("\x00") if chunk.strip("\x00")]
        if not any(stem in chunk.lower() for chunk in chunks):
            continue
        for chunk in chunks:
            match = re.search(r"[A-Za-z]:\\[^\x00\r\n]+\.(?:exe|msc|bat|cmd)", chunk, re.IGNORECASE)
            if match:
                return match.group(0).strip().strip('"')
    return ""


def _resolve_lnk_batch(paths: list[Path]) -> dict[str, tuple[str, tuple[str, ...], str]]:
    """Resolve many .lnk files in one PowerShell process."""
    if not paths or not sys.platform.startswith("win"):
        return {}
    try:
        script = (
            "$s = New-Object -ComObject WScript.Shell; "
            "Get-Content -LiteralPath $env:KOVA_LNK_LIST | ForEach-Object { "
            "$sc = $s.CreateShortcut($_); "
            "Write-Output ($_ + \"`t\" + $sc.TargetPath + \"`t\" + $sc.Arguments + \"`t\" + $sc.WorkingDirectory) }"
        )
        list_file = Path(tempfile.gettempdir()) / f"kova_lnk_{os.getpid()}.txt"
        list_file.write_text("\n".join(str(p) for p in paths), encoding="utf-8")
        env = {
            "KOVA_LNK_LIST": str(list_file),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
            "PATH": os.environ.get("PATH", ""),
        }
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=45,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            list_file.unlink(missing_ok=True)
        except OSError:
            pass
        resolved: dict[str, tuple[str, tuple[str, ...], str]] = {}
        for line in (result.stdout or "").splitlines():
            parts = line.split("\t")
            if len(parts) < 4:
                continue
            shortcut, target, args, working_dir = parts[0].strip(), parts[1].strip().strip('"'), parts[2].strip(), parts[3].strip()
            if shortcut and target:
                resolved[shortcut.lower()] = (target, _split_arguments(args), working_dir)
        return resolved
    except Exception:
        return {}


def _resolve_lnk(path: Path) -> tuple[str, tuple[str, ...], str] | None:
    """Return (target, args, working_dir) for a .lnk shortcut."""
    target = ""
    arguments: tuple[str, ...] = ()
    working_dir = ""
    if sys.platform.startswith("win"):
        if _WINDOWS_COM:
            try:
                import win32com.client  # type: ignore

                shortcut = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(path))
                target = str(shortcut.TargetPath or "").strip()
                arguments = _split_arguments(str(shortcut.Arguments or ""))
                working_dir = str(shortcut.WorkingDirectory or "").strip()
            except Exception:
                pass

    if not target:
        target = _read_lnk_registry(path)
    if not target:
        target = _resolve_lnk_fallback(path)
    if not target:
        return None
    return target, arguments, working_dir


def _windows_com_available() -> bool:
    try:
        import win32com.client  # noqa: F401  # type: ignore

        return True
    except Exception:
        return False


_WINDOWS_COM = sys.platform.startswith("win") and _windows_com_available()


def _resolve_lnk_powershell(path: Path) -> str:
    """Resolve a .lnk through PowerShell when pywin32 is unavailable."""
    if not sys.platform.startswith("win"):
        return ""
    try:
        import subprocess

        script = (
            "$s = New-Object -ComObject WScript.Shell; "
            "$sc = $s.CreateShortcut($env:KOVA_LNK); "
            "Write-Output ($sc.TargetPath + \"`n\" + $sc.Arguments + \"`n\" + $sc.WorkingDirectory)"
        )
        env = {
            "KOVA_LNK": str(path),
            "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", r"C:\Windows"),
            "PATH": __import__("os").environ.get("PATH", ""),
        }
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=6,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        lines = (result.stdout or "").splitlines()
        if lines and lines[0].strip():
            return lines[0].strip().strip('"')
    except Exception:
        return ""
    return ""


def _resolve_lnk_fallback(path: Path) -> str:
    """Extract printable target text from raw .lnk bytes as a last resort."""
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    for encoding in ("utf-16-le", "latin-1"):
        try:
            text = data.decode(encoding, errors="ignore")
        except Exception:
            continue
        match = re.search(r"[A-Za-z]:\\[A-Za-z0-9 _\-.\\()]+\.(?:exe|bat|cmd|msc|lnk)", text, re.IGNORECASE)
        if match:
            return match.group(0).strip()
    return ""


def _resolve_url_shortcut(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    match = re.search(r"(?im)^\s*URL\s*=\s*(https?://\S+)", text)
    return match.group(1).strip() if match else ""


def _start_menu_roots() -> list[Path]:
    roots: list[Path] = []
    if not sys.platform.startswith("win"):
        return roots
    import os

    for env_name in ("APPDATA", "PROGRAMDATA"):
        base = os.environ.get(env_name)
        if base:
            roots.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    # Some installations only have the classic paths.
    home = Path.home()
    roots.extend(
        [
            home / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path(r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs"),
        ]
    )
    seen: set[str] = set()
    unique: list[Path] = []
    for root in roots:
        key = str(root).lower()
        if key not in seen and root.exists():
            seen.add(key)
            unique.append(root)
    return unique


def _registry_app_paths() -> list[IndexedApp]:
    if not sys.platform.startswith("win"):
        return []
    try:
        import winreg  # type: ignore
    except ImportError:
        return []
    apps: list[IndexedApp] = []
    key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key_path) as root:
                count = winreg.QueryInfoKey(root)[0]
                for index in range(count):
                    try:
                        sub_name = winreg.EnumKey(root, index)
                        with winreg.OpenKey(root, sub_name) as sub:
                            target, _ = winreg.QueryValueEx(sub, "")
                    except OSError:
                        continue
                    target = str(target).strip().strip('"')
                    if not target:
                        continue
                    resolved = target if Path(target).is_file() else (shutil.which(target) or "")
                    if not resolved:
                        continue
                    name = _clean_name(sub_name)
                    if not _is_junk(name, resolved):
                        apps.append(
                            IndexedApp(
                                name=name,
                                target=resolved,
                                source="app-paths",
                            )
                        )
        except OSError:
            continue
    return apps


def _registry_uninstall_names() -> dict[str, IndexedApp]:
    """Read DisplayName/DisplayIcon pairs from installed-software registry keys."""
    if not sys.platform.startswith("win"):
        return {}
    try:
        import winreg  # type: ignore
    except ImportError:
        return {}
    found: dict[str, IndexedApp] = {}
    key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key_path) as root:
                count = winreg.QueryInfoKey(root)[0]
                for index in range(count):
                    try:
                        sub_name = winreg.EnumKey(root, index)
                        with winreg.OpenKey(root, sub_name) as sub:
                            values = {}
                            for value_name in ("DisplayName", "DisplayIcon", "InstallLocation", "InstallSource"):
                                try:
                                    values[value_name] = str(winreg.QueryValueEx(sub, value_name)[0])
                                except OSError:
                                    pass
                    except OSError:
                        continue
                    name = values.get("DisplayName", "").strip()
                    icon = values.get("DisplayIcon", "").split(",")[0].strip().strip('"')
                    if not name or not icon.lower().endswith(".exe"):
                        continue
                    if not Path(icon).is_file():
                        continue
                    clean = _clean_name(name)
                    if not _is_junk(clean, icon):
                        found[clean.lower()] = IndexedApp(name=clean, target=icon, source="registry")
        except OSError:
            continue
    return found


def scan_start_menu() -> list[IndexedApp]:
    """Scan Start Menu shortcuts and resolve their real targets."""
    apps: list[IndexedApp] = []
    unresolved_lnks: list[Path] = []
    for root in _start_menu_roots():
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix not in {".lnk", ".url", ".appref-ms"}:
                continue
            name = _clean_name(path.stem)
            if not name:
                continue
            if suffix == ".url":
                url = _resolve_url_shortcut(path)
                if url and not _is_junk(name):
                    apps.append(IndexedApp(name=name, target=url, url=url, source="start-menu"))
                continue
            if suffix == ".appref-ms":
                # ClickOnce apps run through the host registered for .appref-ms.
                apps.append(IndexedApp(name=name, target=str(path), source="start-menu"))
                continue
            resolved = _resolve_lnk(path)
            if not resolved:
                unresolved_lnks.append(path)
                continue
            target, args, working_dir = resolved
            target = _expand_env_path(target)
            # Skip malformed targets that still contain %VAR% or a bogus
            # Desktop\%windir% path.
            if not target or _is_junk(name, target) or "%" in target:
                continue
            if "desktop\\%" in target.lower():
                continue
            if target.lower().endswith((".chm", ".hlp", ".pdf", ".txt")):
                continue
            apps.append(
                IndexedApp(
                    name=name,
                    target=target,
                    arguments=args,
                    source="start-menu",
                    working_dir=working_dir,
                )
            )

    # Resolve leftovers in one PowerShell pass (only when pywin32 is missing
    # and the registry cache did not contain them). The call is time-boxed.
    if unresolved_lnks and not _WINDOWS_COM:
        batch = _resolve_lnk_batch(unresolved_lnks[:200])
        for path in unresolved_lnks:
            resolved = batch.get(str(path).lower())
            if not resolved:
                continue
            target, args, working_dir = resolved
            name = _clean_name(path.stem)
            if target and not _is_junk(name, target):
                apps.append(
                    IndexedApp(
                        name=name,
                        target=target,
                        arguments=args,
                        source="start-menu",
                        working_dir=working_dir,
                    )
                )
    return apps


def scan_registry() -> list[IndexedApp]:
    apps = _registry_app_paths()
    apps.extend(_registry_uninstall_names().values())
    return apps


def _common_roots() -> list[Path]:
    roots: list[Path] = []
    if not sys.platform.startswith("win"):
        return roots
    import os

    for env_name in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
        base = os.environ.get(env_name)
        if base and Path(base).exists():
            roots.append(Path(base))
    return roots


def _scan_common_apps() -> list[IndexedApp]:
    """Shallow scan of direct child folders under common install locations."""
    apps: list[IndexedApp] = []
    for root in _common_roots():
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            try:
                exes = list(child.glob("*.exe"))[:6]
            except OSError:
                continue
            for exe in exes:
                stem = exe.stem.lower()
                if stem in _WINDOWS_RESERVED or stem.startswith(("unins", "update", "setup", "helper")):
                    continue
                name = _clean_name(exe.stem)
                if name and not _is_junk(name, str(exe)):
                    apps.append(IndexedApp(name=name, target=str(exe), source="common-apps"))
    return apps


def _dedupe(apps: Iterable[IndexedApp]) -> list[IndexedApp]:
    """Deduplicate by normalized name, preferring Start Menu shortcuts."""
    priority = {"start-menu": 0, "registry": 1, "app-paths": 2, "common-apps": 3}
    best: dict[str, IndexedApp] = {}
    for app in apps:
        if not app.name or not app.target:
            continue
        target_lower = app.target.lower()
        if "%" in app.target or "%windir%" in target_lower or "\\desktop\\" in target_lower and "%" in app.target:
            continue
        key = re.sub(r"[^a-z0-9]+", " ", app.name.lower()).strip()
        if not key:
            continue
        current = best.get(key)
        if current is None or priority.get(app.source, 9) < priority.get(current.source, 9):
            best[key] = app
    return sorted(best.values(), key=lambda a: a.name.casefold())


def scan_apps() -> list[IndexedApp]:
    """Discover apps from Start Menu, registry, and common install locations."""
    apps: list[IndexedApp] = []
    try:
        apps.extend(scan_registry())
    except Exception as exc:
        LOGGER.warning("Registry scan failed: %s", exc)
    try:
        apps.extend(scan_start_menu())
    except Exception as exc:
        LOGGER.warning("Start Menu scan failed: %s", exc)
    try:
        apps.extend(_scan_common_apps())
    except Exception as exc:
        LOGGER.warning("Common apps scan failed: %s", exc)
    return _dedupe(apps)


@dataclass
class AppIndex:
    """Serializable app index backed by ``data/app_index.json``."""

    apps: list[IndexedApp] = field(default_factory=list)
    cache_path: Path = DEFAULT_CACHE_PATH
    scanned_at: str = ""
    platform: str = ""

    def refresh(self) -> list[IndexedApp]:
        """Rescan Windows and persist the index."""
        import time

        self.apps = scan_apps()
        self.scanned_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.platform = sys.platform
        self.save()
        return self.apps

    def needs_build(self) -> bool:
        """True when the loaded cache is empty and a Windows scan is possible."""
        return not self.apps and sys.platform.startswith("win")

    def save(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "scanned_at": self.scanned_at,
                "platform": self.platform,
                "apps": [app.to_dict() for app in self.apps],
            }
            self.cache_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            LOGGER.warning("Could not save app index to %s: %s", self.cache_path, exc)

    @classmethod
    def load(cls, cache_path: str | Path | None = None) -> "AppIndex":
        path = Path(cache_path) if cache_path else DEFAULT_CACHE_PATH
        index = cls(apps=[], cache_path=path)
        if not path.exists():
            return index
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            LOGGER.warning("Could not read app index %s: %s", path, exc)
            return index
        if not isinstance(raw, dict):
            return index
        apps_raw = raw.get("apps", [])
        if isinstance(apps_raw, list):
            loaded = [IndexedApp.from_dict(item) for item in apps_raw if isinstance(item, dict)]
            # Drop malformed shortcut targets left by older caches, preserving
            # the saved ordering for a stable index.
            seen: set[str] = set()
            stable: list[IndexedApp] = []
            for app in loaded:
                if not app.name or not app.target:
                    continue
                if "%" in app.target:
                    continue
                key = re.sub(r"[^a-z0-9]+", " ", app.name.lower()).strip()
                if key and key not in seen:
                    seen.add(key)
                    stable.append(app)
            index.apps = stable
        index.scanned_at = str(raw.get("scanned_at", ""))
        index.platform = str(raw.get("platform", ""))
        return index

    @classmethod
    def load_or_build(cls, cache_path: str | Path | None = None, *, build: bool = True) -> "AppIndex":
        """Load the cached index, optionally building it when the cache is empty.

        ``build=False`` never scans: callers that must not block (UI threads,
        offline/unit tests) can load the cache, check :meth:`needs_build` and
        run :meth:`refresh` on a worker thread instead.
        """
        index = cls.load(cache_path)
        if build and index.needs_build():
            index.refresh()
        return index


class AppIndexer:
    """Backward-friendly alias for the module-level scan helpers."""

    def __init__(self, cache_path: str | Path | None = None) -> None:
        self.index = AppIndex.load(cache_path)

    def scan(self) -> list[IndexedApp]:
        return self.index.refresh()

    def apps(self) -> list[IndexedApp]:
        return list(self.index.apps)
