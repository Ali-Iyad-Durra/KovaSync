"""Built-in web and system targets that work without any config."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Iterable


URL_RE = re.compile(r"^(?:https?://|www\.)[^\s]+$", re.IGNORECASE)


def is_url(text: str) -> bool:
    """Return True when text looks like a URL or a dotted domain."""
    value = text.strip().lower()
    if not value or " " in value:
        return False
    if value.startswith(("http://", "https://")):
        return True
    if value.startswith("www.") and "." in value[4:]:
        return True
    # A bare domain such as github.com or example.org/path.
    return bool(re.match(r"^[a-z0-9][a-z0-9.-]+\.[a-z]{2,}(?:[/:?#].*)?$", value))


def ensure_url(text: str) -> str:
    """Turn a domain, search phrase, or URL into an https URL."""
    value = text.strip()
    if value.lower().startswith(("http://", "https://")):
        return value
    if is_url(value):
        return f"https://{value}"
    return f"https://www.google.com/search?q={_quote(value)}"


def _quote(text: str) -> str:
    from urllib.parse import quote_plus

    return quote_plus(text)


@dataclass(frozen=True)
class BuiltinTarget:
    """A built-in target that can be resolved without configuration.

    ``kind`` may be ``"url"``, ``"app"``, ``"setting"``, ``"system"`` or
    ``"search"``. ``system`` targets are Windows shell surfaces handled by
    ``Dispatcher`` without any external dependency.
    """

    id: str
    kind: str  # "url" | "app" | "setting" | "system" | "search"
    label: str
    aliases: tuple[str, ...] = ()
    target: str = ""
    args: tuple[str, ...] = ()
    description: str = ""

    @property
    def terms(self) -> tuple[str, ...]:
        return (self.id, self.label, *self.aliases)

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "aliases": list(self.aliases),
            "target": self.target,
            "args": list(self.args),
            "description": self.description,
        }


def _web(id_: str, label: str, url: str, *aliases: str, description: str = "") -> BuiltinTarget:
    return BuiltinTarget(
        id=id_,
        kind="url",
        label=label,
        aliases=tuple(aliases),
        target=url,
        description=description,
    )


def _app(id_: str, label: str, target: str, *aliases: str, args: tuple[str, ...] = (), description: str = "") -> BuiltinTarget:
    return BuiltinTarget(
        id=id_,
        kind="app",
        label=label,
        aliases=tuple(aliases),
        target=target,
        args=args,
        description=description,
    )


def _system(id_: str, label: str, surface: str, *aliases: str, description: str = "") -> BuiltinTarget:
    """A Windows shell surface (Start, taskbar, quick settings, ...)."""
    return BuiltinTarget(
        id=id_,
        kind="system",
        label=label,
        aliases=tuple(aliases),
        target=surface,
        description=description,
    )


def _settings_page(id_: str, label: str, uri: str, *aliases: str, description: str = "") -> BuiltinTarget:
    """A specific ``ms-settings:`` page (display, sound, network, ...)."""
    return BuiltinTarget(
        id=id_,
        kind="setting",
        label=label,
        aliases=tuple(aliases),
        target=uri,
        description=description,
    )


BUILTIN_TARGETS: tuple[BuiltinTarget, ...] = (
    _web("youtube", "YouTube", "https://www.youtube.com", "yt", "you tube", description="Open YouTube"),
    _web("github", "GitHub", "https://github.com", "git hub", description="Open GitHub"),
    _web("chatgpt", "ChatGPT", "https://chatgpt.com", "chat gpt", "chat g p t", "openai", "ai chat", description="Open ChatGPT"),
    _web("google", "Google", "https://www.google.com", "search google", description="Open Google"),
    _web("gmail", "Gmail", "https://mail.google.com", "google mail", "mail", description="Open Gmail"),
    _web("maps", "Google Maps", "https://maps.google.com", "google maps", "map", description="Open Google Maps"),
    _web("translate", "Google Translate", "https://translate.google.com", "translator", description="Open Google Translate"),
    _web("reddit", "Reddit", "https://www.reddit.com", description="Open Reddit"),
    _web("x", "X", "https://x.com", "twitter", description="Open X"),
    _web("wikipedia", "Wikipedia", "https://www.wikipedia.org", "wiki", description="Open Wikipedia"),
    _web("netflix", "Netflix", "https://www.netflix.com", description="Open Netflix"),
    _web("spotify", "Spotify", "https://open.spotify.com", description="Open Spotify Web"),
    _web("amazon", "Amazon", "https://www.amazon.com", description="Open Amazon"),
    _app("browser", "Default Browser", "default-browser", "browser", "web browser", "internet", "المتصفح", description="Open the default browser"),
    _app("file-explorer", "File Explorer", "explorer.exe", "files", "my files", "file manager", "explorer", "مستكشف الملفات", "الملفات", description="Open File Explorer"),
    _app("calculator", "Calculator", "calc.exe", "calc", "الحاسبة", "الآلة الحاسبة", description="Open Calculator"),
    _app("settings", "Settings", "ms-settings:", "windows settings", "system settings", "الإعدادات", "اعدادات", "إعدادات النظام", description="Open Windows Settings"),
    _app("notepad", "Notepad", "notepad.exe", "notes", "text editor", "المفكرة", "دفتر الملاحظات", description="Open Notepad"),
    _app("paint", "Paint", "mspaint.exe", "ms paint", "الرسام", description="Open Paint"),
    _app("terminal", "Terminal", "wt.exe", "command prompt", "powershell", "cmd", "الطرفية", "موجه الأوامر", description="Open Terminal"),
    _app("task-manager", "Task Manager", "taskmgr.exe", "taskmgr", "مدير المهام", "إدارة المهام", description="Open Task Manager"),
    _app("control-panel", "Control Panel", "control.exe", "control", "لوحة التحكم", description="Open Control Panel"),
    # Windows shell surfaces (handled by Dispatcher as kind="system").
    _system(
        "start-menu",
        "Start Menu",
        "start-menu",
        "start",
        "windows start",
        "start button",
        "قائمة ابدأ",
        "ابدأ",
        "قائمة البدء",
        description="Open the Start Menu",
    ),
    _system(
        "taskbar",
        "Taskbar",
        "taskbar",
        "شريط المهام",
        description="Focus the taskbar",
    ),
    _system(
        "desktop",
        "Desktop",
        "show-desktop",
        "show desktop",
        "desktop",
        "سطح المكتب",
        "المكتب",
        description="Show the desktop",
    ),
    _system(
        "task-view",
        "Task View",
        "task-view",
        "task view",
        "عرض المهام",
        description="Open Task View",
    ),
    _system(
        "quick-settings",
        "Quick Settings",
        "quick-settings",
        "quick settings",
        "action center",
        "الإعدادات السريعة",
        description="Open Quick Settings",
    ),
    _system(
        "notifications",
        "Notifications",
        "notifications",
        "notification center",
        "notification panel",
        "الإشعارات",
        description="Open the notification panel",
    ),
    _system(
        "virtual-desktop",
        "Virtual Desktop",
        "virtual-desktop",
        "virtual desktop",
        "dynamic desktop",
        "سطح المكتب الافتراضي",
        description="Switch virtual desktop",
    ),
    _system(
        "lock-screen",
        "Lock Screen",
        "lock-screen",
        "lock screen",
        "lock computer",
        "قفل الشاشة",
        "اقفل الشاشة",
        description="Lock the workstation",
    ),
    # Virtual desktop actions (target = "virtual-desktop:<action>").
    _system(
        "virtual-desktop-next",
        "Next Desktop",
        "virtual-desktop:next",
        "next desktop",
        "next virtual desktop",
        "سطح المكتب التالي",
        "سطح المكتب الافتراضي التالي",
        description="Switch to the next virtual desktop",
    ),
    _system(
        "virtual-desktop-previous",
        "Previous Desktop",
        "virtual-desktop:previous",
        "previous desktop",
        "prev desktop",
        "previous virtual desktop",
        "سطح المكتب السابق",
        "سطح المكتب الافتراضي السابق",
        description="Switch to the previous virtual desktop",
    ),
    _system(
        "virtual-desktop-new",
        "New Desktop",
        "virtual-desktop:new",
        "new desktop",
        "new virtual desktop",
        "add desktop",
        "سطح مكتب جديد",
        "سطح مكتب افتراضي جديد",
        description="Create a new virtual desktop",
    ),
    _system(
        "virtual-desktop-close",
        "Close Desktop",
        "virtual-desktop:close",
        "close desktop",
        "close virtual desktop",
        "إغلاق سطح المكتب",
        "أغلق سطح المكتب",
        description="Close the current virtual desktop",
    ),
    # Window management actions (target = "window:<action>").
    _system(
        "window-minimize",
        "Minimize Window",
        "window:minimize",
        "minimize window",
        "minimize",
        "minimize this window",
        "تصغير النافذة",
        description="Minimize the active window",
    ),
    _system(
        "window-maximize",
        "Maximize Window",
        "window:maximize",
        "maximize window",
        "maximize",
        "تكبير النافذة",
        description="Maximize the active window",
    ),
    _system(
        "window-restore",
        "Restore Window",
        "window:restore",
        "restore window",
        "restore",
        "unmaximize",
        "استعادة النافذة",
        description="Restore the active window",
    ),
    _system(
        "window-minimize-all",
        "Minimize All Windows",
        "window:minimize-all",
        "minimize all",
        "minimize all windows",
        "تصغير جميع النوافذ",
        description="Minimize all windows",
    ),
    # Allowlisted, non-destructive browser/app key-chord shortcuts.
    _system(
        "shortcut-new-tab",
        "New Tab",
        "shortcut:new_tab",
        "new tab",
        "open new tab",
        "open a new tab",
        "open new browser tab",
        "new browser tab",
        "open tab",
        "add tab",
        "new tab in browser",
        "تبويب جديد",
        "فتح تبويب جديد",
        "افتح تبويب جديد",
        description="Open a new browser tab (Ctrl+T)",
    ),
    _system(
        "shortcut-close-tab",
        "Close Tab",
        "shortcut:close_tab",
        "close tab",
        "close current tab",
        "close this tab",
        "اغلق التبويب",
        "إغلاق التبويب",
        description="Close the current tab (Ctrl+W)",
    ),
    _system(
        "shortcut-refresh",
        "Refresh",
        "shortcut:refresh",
        "refresh",
        "refresh page",
        "reload page",
        "تحديث الصفحة",
        description="Refresh the active page (Ctrl+R)",
    ),
    _system(
        "shortcut-reload",
        "Reload",
        "shortcut:reload",
        "reload",
        description="Reload the active page (F5)",
    ),
    _system(
        "shortcut-refresh-hard",
        "Hard Refresh",
        "shortcut:refresh_hard",
        "hard refresh",
        description="Hard-refresh the active page (Ctrl+Shift+R)",
    ),
    _system(
        "shortcut-reopen-closed-tab",
        "Reopen Closed Tab",
        "shortcut:reopen_closed_tab",
        "reopen closed tab",
        "reopen tab",
        description="Reopen the last closed tab (Ctrl+Shift+T)",
    ),
    _system(
        "shortcut-back",
        "Back",
        "shortcut:back",
        "go back",
        "browser back",
        description="Navigate back (Alt+Left / Ctrl+Left)",
    ),
    _system(
        "shortcut-forward",
        "Forward",
        "shortcut:forward",
        "go forward",
        "browser forward",
        description="Navigate forward",
    ),
    _system(
        "window-focus",
        "Focus Window",
        "window:focus",
        "focus window",
        "focus this window",
        "focus",
        "bring to front",
        "التركيز على النافذة",
        description="Bring the active window to the front",
    ),
    # Power actions (target = "power:<action>"). Destructive actions require
    # explicit confirmation at dispatch time.
    _system(
        "power-sleep",
        "Sleep",
        "power:sleep",
        "sleep",
        "sleep computer",
        "وضع السكون",
        "نوم",
        description="Put the computer to sleep",
    ),
    _system(
        "power-signout",
        "Sign Out",
        "power:signout",
        "sign out",
        "log out",
        "logout",
        "تسجيل الخروج",
        description="Sign out of Windows",
    ),
    _system(
        "power-restart",
        "Restart",
        "power:restart",
        "restart",
        "reboot",
        "restart computer",
        "إعادة التشغيل",
        "أعد التشغيل",
        description="Restart the computer",
    ),
    _system(
        "power-shutdown",
        "Shut Down",
        "power:shutdown",
        "shutdown",
        "shut down",
        "turn off computer",
        "إيقاف التشغيل",
        "أطفئ الجهاز",
        description="Shut down the computer",
    ),
    # Settings pages (kind="setting", opened via os.startfile(ms-settings:...)).
    _settings_page("display-settings", "Display Settings", "ms-settings:display", "display", "screen settings", "شاشة", "إعدادات الشاشة", description="Open Display settings"),
    _settings_page("sound-settings", "Sound Settings", "ms-settings:sound", "sound", "volume settings", "الصوت", "إعدادات الصوت", description="Open Sound settings"),
    _settings_page("network-settings", "Network Settings", "ms-settings:network", "network", "internet settings", "الشبكة", "إعدادات الشبكة", description="Open Network settings"),
    _settings_page("wifi-settings", "Wi-Fi Settings", "ms-settings:network-wifi", "wifi", "wi-fi", "wireless", "الواي فاي", "واي فاي", "اللاسلكي", description="Open Wi-Fi settings"),
    _settings_page("bluetooth-settings", "Bluetooth Settings", "ms-settings:bluetooth", "bluetooth", "بلوتوث", "البلوتوث", description="Open Bluetooth settings"),
    _settings_page("power-settings", "Power Settings", "ms-settings:powersleep", "power", "battery", "الطاقة", "البطارية", description="Open Power & battery settings"),
    _settings_page("display-settings-advanced", "Display Resolution", "ms-settings:display-advanced", "resolution", "display resolution", "الدقة", description="Open Display resolution settings"),
)

_BUILTIN_BY_ID = {item.id: item for item in BUILTIN_TARGETS}


def builtin_targets() -> tuple[BuiltinTarget, ...]:
    return BUILTIN_TARGETS


def get_builtin(target_id: str) -> BuiltinTarget | None:
    return _BUILTIN_BY_ID.get(target_id.strip().lower())


def find_builtin(term: str) -> BuiltinTarget | None:
    """Find a built-in by id/label/alias; exact normalized first, then contained."""
    from core.intent_engine import normalize_text

    needle = normalize_text(term)
    if not needle:
        return None
    best: BuiltinTarget | None = None
    best_score = 0.0
    for item in BUILTIN_TARGETS:
        for candidate in item.terms:
            hay = normalize_text(candidate)
            if not hay:
                continue
            if hay == needle:
                return item
            if needle in hay or hay in needle:
                score = min(len(hay), len(needle)) / max(len(hay), len(needle))
                if score > best_score:
                    best_score = score
                    best = item
    return best


def builtin_matching(term: str, limit: int = 5) -> list[BuiltinTarget]:
    """Return built-in targets that fuzzy-match a term."""
    from core.intent_engine import score_match

    needle = term.strip()
    if not needle:
        return []
    scored: list[tuple[float, BuiltinTarget]] = []
    for item in BUILTIN_TARGETS:
        score = max(score_match(needle, candidate) for candidate in item.terms)
        if score >= 0.62:
            scored.append((score, item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:limit]]


def iter_targets(extra: Iterable[BuiltinTarget] = ()) -> tuple[BuiltinTarget, ...]:
    """Yield built-ins plus any additional targets."""
    return (*BUILTIN_TARGETS, *extra)
