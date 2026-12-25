"""Spoken-intent parsing, fuzzy matching, confidence scoring, and resolution."""

from __future__ import annotations

from dataclasses import dataclass
import dataclasses
from difflib import SequenceMatcher
from pathlib import Path
import re
import sys
import unicodedata
from typing import Iterable, Mapping

from core.app_indexer import IndexedApp
from core.targets import (
    BUILTIN_TARGETS,
    BuiltinTarget,
    builtin_matching,
    ensure_url,
    get_builtin,
    is_url,
)


HIGH_CONFIDENCE = 0.78
CANDIDATE_THRESHOLD = 0.62

# Web-page names and generic "the browser" names. Closing any of these closes
# the user's default or running browser, never a hard-coded chrome.exe.
BROWSER_CLOSE_ALIASES: frozenset[str] = frozenset(
    {
        "browser",
        "web browser",
        "my browser",
        "default browser",
        "internet",
        "متصفح",
        "المتصفح",
        "google",
        "github",
        "chatgpt",
        "youtube",
        "yt",
        "gmail",
        "maps",
        "reddit",
        "twitter",
        "wikipedia",
        "netflix",
        "amazon",
        "يوتيوب",
        "جوجل",
    }
)

# Supported web browsers (process image names).
BROWSER_PROCESSES: tuple[str, ...] = (
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "brave.exe",
    "opera.exe",
    "vivaldi.exe",
)
BROWSER_LABELS: dict[str, str] = {
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
    "firefox.exe": "Mozilla Firefox",
    "brave.exe": "Brave",
    "opera.exe": "Opera",
    "vivaldi.exe": "Vivaldi",
}
# URL-association ProgId prefixes (``ChromeHTML``, ``MSEdgeHTM``, ...).
BROWSER_PROGID_PREFIXES: tuple[tuple[str, str], ...] = (
    ("chromehtml", "chrome.exe"),
    ("chromium", "chrome.exe"),
    ("msedge", "msedge.exe"),
    ("firefoxurl", "firefox.exe"),
    ("firefoxhtml", "firefox.exe"),
    ("bravehtml", "brave.exe"),
    ("operastable", "opera.exe"),
    ("operahtml", "opera.exe"),
    ("vivaldihtml", "vivaldi.exe"),
)

# Common spoken names/aliases for close/quit actions, mapped to real Windows
# process names or system targets. Fuzzy matching against running processes
# and window titles happens later in the dispatcher. Web sites and generic
# browser names are intentionally absent (see above).
CLOSE_PROCESS_ALIASES: dict[str, str] = {
    "chrome": "chrome.exe",
    "msedge": "msedge.exe",
    "edge": "msedge.exe",
    "code": "Code.exe",
    "vs code": "Code.exe",
    "visual studio code": "Code.exe",
    "discord": "Discord.exe",
    "google chrome": "chrome.exe",
    "file explorer": "explorer.exe",
    "kova sync": "kovasync.exe",
    "kovasync": "kovasync.exe",
    "kova": "kovasync.exe",
    "كروم": "chrome.exe",
    "الكروم": "chrome.exe",
    "وكر": "chrome.exe",
    "ايدج": "msedge.exe",
    "الايدج": "msedge.exe",
    "ديسكورد": "Discord.exe",
    "سبوتيفاي": "Spotify.exe",
    "المفكرة": "notepad.exe",
    "الحاسبة": "CalculatorApp.exe",
    "الالة الحاسبة": "CalculatorApp.exe",
    "المستكشف": "explorer.exe",
    "الملفات": "explorer.exe",
    "ملفاتي": "explorer.exe",
    "spotify": "Spotify.exe",
    "notepad": "notepad.exe",
    "calculator": "CalculatorApp.exe",
    "files": "explorer.exe",
    "explorer": "explorer.exe",
    "calc": "calc.exe",
    "taskmanager": "taskmgr.exe",
    "task manager": "taskmgr.exe",
    "settings": "ms-settings:",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "cmd": "cmd.exe",
    "python": "python.exe",
    "firefox": "firefox.exe",
    "edge browser": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "chrome browser": "chrome.exe",
    "الاعدادات": "ms-settings:",
    "السيتينغز": "ms-settings:",
    "سيتينغز": "ms-settings:",
    "السيتنجز": "ms-settings:",
    "سيتنجز": "ms-settings:",
    "سيتنغز": "ms-settings:",
    "سيتينجز": "ms-settings:",
    "الطرفية": "wt.exe",
    "بايثون": "python.exe",
    "فايرفوكس": "firefox.exe",
    "مدير المهام": "taskmgr.exe",
}


def normalize_text(text: str) -> str:
    """Lowercase, strip accents/punctuation, and collapse whitespace."""
    value = unicodedata.normalize("NFKD", text or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.casefold()
    value = re.sub(r"[^\w\s]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


# Adapt-phonetic mapping used only for generic window-title matching so spoken
# Arabic transliterations (e.g. "التاسك مانجر" -> "task manjr") fuzzy-match
# live English window titles without per-app hardcoding.
_ARABIC_TO_LATIN: dict[str, str] = {
    "ا": "a", "أ": "a", "إ": "a", "آ": "a", "ب": "b", "ت": "t", "ث": "th",
    "ج": "j", "ح": "h", "خ": "kh", "د": "d", "ذ": "th", "ر": "r", "ز": "z",
    "س": "s", "ش": "sh", "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "a",
    "غ": "gh", "ف": "f", "ق": "k", "ك": "k", "ل": "l", "م": "m", "ن": "n",
    "ه": "h", "و": "w", "ي": "y", "ة": "a", "ى": "a", "ئ": "y", "ؤ": "w", "ء": "",
}


def fold_script(text: str) -> str:
    """Fold Arabic letters to a Latin phonetic skeleton for fuzzy matching.

    Purely script-level (no per-app vocabulary): the Arabic definite article
    prefix on tokens (``ال``) is dropped after folding so ``التاسك مانجر``
    becomes ``task manjr``.
    """
    lowered = str(text or "")
    folded = "".join(_ARABIC_TO_LATIN.get(ch, ch) for ch in lowered)
    normalized = normalize_text(folded)
    tokens = [
        word[2:] if word.startswith("al") and len(word) > 4 else word
        for word in normalized.split()
    ]
    return " ".join(tokens).strip()


# Normalized alias lookup so spoken variants (case, diacritics, punctuation)
# resolve consistently. Arabic words are normalized through ``normalize_text``.
_CLOSE_ALIASES_NORMALIZED: dict[str, str] = {
    normalize_text(key): value for key, value in CLOSE_PROCESS_ALIASES.items() if normalize_text(key)
}
_BROWSER_CLOSE_ALIASES_NORMALIZED: frozenset[str] = frozenset(
    normalize_text(key) for key in BROWSER_CLOSE_ALIASES if normalize_text(key)
)


# --------------------------------------------------------------------------- #
# Default / running browser detection for safe web-target closes.
# --------------------------------------------------------------------------- #


def _exe_from_command(command: str) -> str:
    """Extract an executable name from a registry shell-open command."""
    text = str(command or "").strip()
    if not text:
        return ""
    if text.startswith('"'):
        end = text.find('"', 1)
        token = text[1:end] if end > 0 else text[1:]
    else:
        token = text.split(" ", 1)[0]
    token = token.replace("/", "\\").rstrip(",;")
    return token.rsplit("\\", 1)[-1].strip().strip('"')


def browser_from_progid(progid: str) -> str:
    """Map a Windows URL-association ProgId (``ChromeHTML``) to a process."""
    cleaned = re.sub(r"[^a-z0-9]", "", str(progid or "").lower())
    for prefix, process in BROWSER_PROGID_PREFIXES:
        if cleaned.startswith(prefix):
            return process
    return ""


def _default_browser_process() -> str:
    """Return the user's default browser image name on Windows ('' unknown)."""
    if not sys.platform.startswith("win"):
        return ""
    try:
        import winreg  # type: ignore
    except ImportError:
        return ""
    wins = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice"),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"),
    )
    for hive, path in wins:
        try:
            with winreg.OpenKey(hive, path) as key:
                progid, _ = winreg.QueryValueEx(key, "ProgId")
        except OSError:
            continue
        process = browser_from_progid(str(progid or ""))
        if process:
            return process
        # Fall back to the ProgId's shell-open command (third-party browsers).
        for command_key in (
            (winreg.HKEY_CLASSES_ROOT, f"{str(progid).strip()}\\shell\\open\\command"),
            (winreg.HKEY_CURRENT_USER, f"Software\\Classes\\{str(progid).strip()}\\shell\\open\\command"),
        ):
            try:
                with winreg.OpenKey(command_key[0], command_key[1]) as key:
                    command, _ = winreg.QueryValueEx(key, "")
            except OSError:
                continue
            executable = _exe_from_command(str(command or "")).casefold()
            if executable in BROWSER_PROCESSES:
                return executable
    return ""


def default_browser_process() -> str:
    """Public wrapper: the user's default browser image name ('' unknown)."""
    return _default_browser_process()


def _running_browsers() -> list[str]:
    """Return running supported browser image names ([] when unavailable)."""
    try:
        import psutil  # type: ignore
    except ImportError:
        return []
    found: list[str] = []
    try:
        iterator = psutil.process_iter(["name", "exe"])
    except Exception:
        return []
    for proc in iterator:
        try:
            info = proc.info or {}
            names = {str(info.get("name") or "").strip().casefold()}
            if info.get("exe"):
                names.add(Path(str(info.get("exe"))).name.casefold())
        except Exception:
            continue
        for name in names:
            if name in BROWSER_PROCESSES and name not in found:
                found.append(name)
    return found

# Words that request a forced close/termination. They are removed from the
# target phrase so "force close chrome" resolves to target "chrome".
FORCE_WORDS: set[str] = {
    "force", "forced", "forcefully", "forcibly", "hard", "immediately",
    "بالقوة", "بقوة", "اجباري", "إجباري", "اجباريا", "إجبارياً",
}


VERBS: dict[str, set[str]] = {
    "open": {
        "open", "launch", "start", "run", "show", "go", "visit", "play", "browse",
        "load", "access", "bring", "toggle", "display", "view", "put", "fire",
        "افتح", "شغل", "شغّل", "فتح", "شغلي", "شغله",
        "ouvrir", "ouvre", "lancer", "lance", "demarrer", "démarrer",
        "oeffne", "öffne", "starte", "abrir", "abre", "iniciar", "inicia", "lanzar",
        "ac", "aç", "başlat", "открыть", "открой", "запустить", "запусти",
        "打开", "启动", "開啟",
    },
    "search": {
        "search", "find", "look", "google", "browse", "query", "ask",
        "ابحث", "بحث", "cherche", "rechercher", "suche", "suchen", "buscar", "ara",
        "поиск", "найди", "搜索", "搜",
    },
    "close": {
        "close", "quit", "exit", "kill", "stop", "terminate",
        "اغلق", "أغلق", "سكر", "اطفي", "أطفئ", "طفئ", "طفي", "اقفل", "أقفل", "وقف",
        "fermer", "quitter", "schliessen", "schließen", "cerrar", "kapat", "закрыть", "关闭",
    },
    "rescan": {
        "rescan", "refresh", "reindex", "scan", "reload", "同步", "rescanning",
    },
}

# Normalized verb tokens so accented spellings (öffne -> offne) still match.
_NORMALIZED_VERBS: dict[str, set[str]] = {
    canonical: set(verbs) | {normalize_text(verb) for verb in verbs}
    for canonical, verbs in VERBS.items()
}

FILLER_WORDS: set[str] = {
    "please", "kindly", "can", "could", "would", "you", "i", "want", "to",
    "like", "me", "my", "the", "a", "an", "for", "on", "in", "of", "some", "just",
    "now", "right", "away", "hey", "ok", "okay", "kove", "kova", "sync", "app",
    "application", "program", "website", "site", "web", "page", "up",
    "من", "فضلك", "لي", "رجاء", "رجاءا", "أرجو", "اريد", "أريد",
    "s'il", "sil", "te", "plait", "plaît", "veux", "voudrais",
    "bitte", "ich", "mochte", "möchte", "will", "die", "der", "das",
    "por", "favor", "quiero", "lütfen", "lutfen", "acmak", "açmak",
    "пожалуйста", "хочу", "мне", "请", "帮我",
}
# Filler lookup is normalization-aware (Arabic hamza, accents).
_FILLER_NORMALIZED: set[str] = set(FILLER_WORDS) | {normalize_text(word) for word in FILLER_WORDS}


def _tokens(text: str) -> list[str]:
    return [token for token in normalize_text(text).split() if token]


def extract_verb(text: str) -> tuple[str, str]:
    """Return (verb, remainder) by finding the first known action token."""
    words = _tokens(text)
    for index, word in enumerate(words):
        for canonical, verbs in _NORMALIZED_VERBS.items():
            if word in verbs:
                remainder = " ".join(words[:index] + words[index + 1 :]).strip()
                return canonical, remainder
    return "", " ".join(words).strip()


def extract_target(text: str, verb: str = "") -> str:
    """Extract the target from normalized text after verb/filler removal.

    Once the verb has been found, words that merely look like verbs (for
    example ``start`` in ``open Start Menu`` or ``display`` in ``open display
    settings``) are kept as part of the target.
    """
    words = _tokens(text)
    filler = set(_FILLER_NORMALIZED)
    verb_tokens = _NORMALIZED_VERBS.get(verb, set()) if verb else set()
    verb_seen = False
    kept: list[str] = []
    for word in words:
        if word in filler or word in FORCE_WORDS:
            continue
        if verb_tokens and not verb_seen and word in verb_tokens:
            verb_seen = True
            continue
        kept.append(word)
    return " ".join(kept).strip()


WINDOW_ACTIONS: dict[str, str] = {
    "minimize": "minimize",
    "maximize": "maximize",
    "restore": "restore",
    "unmaximize": "restore",
    "focus": "focus",
    "تصغير": "minimize",
    "تكبير": "maximize",
    "استعادة": "restore",
    "تركيز": "focus",
    "ركز": "focus",
}
# Optional connector words between the action and the window name.
_WINDOW_CONNECTORS: frozenset[str] = frozenset(
    {"on", "to", "the", "my", "this", "a", "an", "على", "علي", "إلى", "الى"}
)
# Trailing nouns that refer to the window itself, not a named window.
_WINDOW_NOUNS: frozenset[str] = frozenset({"window", "windows", "app", "application", "program", "نافذة", "النافذة", "تطبيق", "التطبيق"})
_EMPTY_WINDOW_TARGETS: frozenset[str] = frozenset({"", "this", "the", "all"})

# Allowlisted, non-destructive browser/app key-chord shortcuts resolved by the
# local engine (and accepted from the online router). Only these names may be
# dispatched; anything else is rejected. They are sent as native key chords to
# the foreground window (e.g. Chrome/Edge).
ALLOWED_SHORTCUTS: frozenset[str] = frozenset(
    {
        "new_tab",
        "close_tab",
        "refresh",
        "refresh_hard",
        "reopen_closed_tab",
        "reload",
        "back",
        "forward",
    }
)

# Spoken phrases (normalized) -> allowlisted shortcut action. Kept explicit and
# small so generic matching can never map an unrelated phrase to a shortcut.
SHORTCUT_PHRASES: dict[str, str] = {
    "new tab": "new_tab",
    "open new tab": "new_tab",
    "open a new tab": "new_tab",
    "open new browser tab": "new_tab",
    "new browser tab": "new_tab",
    "open tab": "new_tab",
    "add tab": "new_tab",
    "new tab in browser": "new_tab",
    "close tab": "close_tab",
    "close current tab": "close_tab",
    "close this tab": "close_tab",
    "refresh": "refresh",
    "refresh page": "refresh",
    "reload page": "refresh",
    "reload": "reload",
    "hard refresh": "refresh_hard",
    "reopen closed tab": "reopen_closed_tab",
    "reopen tab": "reopen_closed_tab",
    "go back": "back",
    "browser back": "back",
    "go forward": "forward",
    "browser forward": "forward",
    "تبويب جديد": "new_tab",
    "فتح تبويب جديد": "new_tab",
    "افتح تبويب جديد": "new_tab",
    "اغلق التبويب": "close_tab",
    "إغلاق التبويب": "close_tab",
    "تحديث الصفحة": "refresh",
}
SHORTCUT_LABELS: dict[str, str] = {
    "new_tab": "New Tab",
    "close_tab": "Close Tab",
    "refresh": "Refresh",
    "refresh_hard": "Hard Refresh",
    "reopen_closed_tab": "Reopen Closed Tab",
    "reload": "Reload",
    "back": "Back",
    "forward": "Forward",
}


@dataclass(frozen=True)
class ParsedIntent:
    raw: str
    action: str = "open"
    target: str = ""
    confidence: float = 0.0
    kind_hint: str = ""
    cleaned_phrase: str = ""
    force: bool = False

    @property
    def normalized(self) -> str:
        return normalize_text(self.raw)

    @property
    def full_phrase(self) -> str:
        """Normalized phrase with only the leading action verb removed.

        Filler words such as "my" are intentionally preserved so multi-word
        aliases ("my music", "my project") can still match. Only the first
        verb token is removed so targets like "start menu", "task view" or
        "display settings" survive intact.
        """
        tokens = normalize_text(self.raw).split()
        verbs = _NORMALIZED_VERBS.get(self.action, set()) if self.action else set()
        for index, token in enumerate(tokens):
            if token in verbs:
                tokens = tokens[:index] + tokens[index + 1 :]
                break
        tokens = [token for token in tokens if token not in FORCE_WORDS]
        return " ".join(tokens).strip()


def parse_intent(text: str) -> "ParsedIntent":
    """Parse raw speech into (action, target, confidence)."""
    raw = (text or "").strip()
    normalized = normalize_text(raw)
    if not normalized:
        return ParsedIntent(raw=raw, action="open", target="", confidence=0.0)

    # Detect force flag (English and Arabic). "kill" is also a close verb.
    force_words = set(FORCE_WORDS) | {"kill"}
    force = any(word in force_words for word in normalized.split())

    # Preserve an explicit URL exactly, before punctuation stripping.
    url_in_sentence = re.search(r"https?://\S+", raw, re.IGNORECASE)
    if url_in_sentence:
        url = url_in_sentence.group(0).rstrip(",.;!?")
        return ParsedIntent(
            raw=raw,
            action="open",
            target=url,
            confidence=0.99,
            kind_hint="url",
            cleaned_phrase=normalize_text(url),
            force=force,
        )
    if is_url(raw):
        return ParsedIntent(
            raw=raw,
            action="open",
            target=raw,
            confidence=0.99,
            kind_hint="url",
            cleaned_phrase=normalize_text(raw),
            force=force,
        )

    verb, remainder = extract_verb(raw)
    if verb == "search":
        query = re.sub(r"(?i)\b(?:search|find|look|google|browse|query|ask)\b", " ", raw)
        query = re.sub(r"\s+", " ", query).strip(" ,.!?")
        return ParsedIntent(
            raw=raw,
            action="search",
            target=query,
            confidence=0.85,
            kind_hint="search",
            cleaned_phrase=normalize_text(query),
        )

    words = _tokens(raw)
    filler = set(_FILLER_NORMALIZED)
    without_filler = [w for w in words if w not in filler and w not in FORCE_WORDS]
    # Keep "my"/"the" inside a phrase if removing filler would leave nothing or
    # if the phrase is a known multi-word alias/override (handled by the engine).
    cleaned_phrase = " ".join(without_filler).strip()
    # The verb is stripped from ParsedIntent.full_phrase, not cleaned_phrase.
    target = extract_target(raw, verb or "open")
    if not target and cleaned_phrase and not verb:
        target = cleaned_phrase

    if not verb:
        verb = "open"
    confidence = 0.82 if target else 0.5
    return ParsedIntent(
        raw=raw,
        action=verb,
        target=target,
        confidence=confidence,
        kind_hint="builtin" if get_builtin(target) else "",
        cleaned_phrase=cleaned_phrase,
        force=force,
    )


def score_match(query: str, candidate: str) -> float:
    """Return a 0..1 confidence score for matching a query to a candidate name."""
    q = normalize_text(query)
    c = normalize_text(candidate)
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    if c.startswith(q) or q.startswith(c):
        ratio = min(len(q), len(c)) / max(len(q), len(c))
        return 0.72 + 0.25 * ratio
    if q in c or c in q:
        ratio = min(len(q), len(c)) / max(len(q), len(c))
        return 0.66 + 0.26 * ratio

    ratio = SequenceMatcher(None, q, c).ratio()
    prefix_len = 0
    for a, b in zip(q, c):
        if a != b:
            break
        prefix_len += 1
    prefix = prefix_len / max(1, min(len(q), len(c)))
    score = 0.78 * ratio + 0.22 * prefix
    if len(q) <= 2 or len(c) <= 2:
        score *= 0.85
    return min(1.0, max(0.0, score))


def score_window_match(query: str, candidate: str) -> float:
    """Generic matching for spoken targets vs live window titles/process names.

    Combines the direct :func:`score_match` with a script-folded comparison
    (Arabic transliterations vs Latin titles), so cross-script matches like
    ``التاسك مانجر`` <-> ``Task Manager`` work without alias tables.
    """
    direct = score_match(query, candidate)
    folded_query = fold_script(query)
    folded_candidate = fold_script(candidate)
    if folded_query and folded_candidate:
        direct = max(direct, score_match(folded_query, folded_candidate))
        # Also compare the folded spoken query against the Latin title when
        # the title contains no Arabic (fold_script still normalizes it).
        if folded_query != normalize_text(query) or folded_candidate != normalize_text(candidate):
            direct = max(direct, score_match(folded_query, normalize_text(candidate)))
            direct = max(direct, score_match(normalize_text(query), folded_candidate))
    return direct


@dataclass(frozen=True)
class Candidate:
    confidence: float
    label: str
    kind: str  # "app" | "url" | "browser" | "setting" | "search" | "shell"
    target: str
    arguments: tuple[str, ...] = ()
    url: str = ""
    source: str = ""
    working_dir: str = ""
    short_id: str = ""

    @property
    def score(self) -> float:
        return self.confidence

    def to_dict(self) -> dict[str, object]:
        return {
            "confidence": self.confidence,
            "label": self.label,
            "kind": self.kind,
            "target": self.target,
            "arguments": list(self.arguments),
            "url": self.url,
            "source": self.source,
        }


@dataclass(frozen=True)
class PlannedStep:
    """One resolved step of an online multi-step plan."""

    action: str
    target: str = ""
    query: str = ""
    resolution: "Resolution | None" = None


@dataclass(frozen=True)
class Resolution:
    status: str  # "matched" | "ambiguous" | "unknown" | "empty"
    intent: ParsedIntent
    candidate: Candidate | None = None
    candidates: tuple[Candidate, ...] = ()
    message: str = ""
    # Non-intrusive routing note for the UI (e.g. online routing fell back to
    # offline). Empty when the local path was used directly.
    note: str = ""
    routing_source: str = "local"  # "local" | "online"
    # Ordered steps of an online multi-step plan (empty for single actions).
    steps: tuple[PlannedStep, ...] = ()
    # Short natural-language reply from the online router (conversational or
    # non-actionable input). Shown directly on the Dynamic Island.
    reply: str = ""

    @property
    def matched(self) -> bool:
        return self.status == "matched" and self.candidate is not None

    @property
    def ambiguous(self) -> bool:
        return self.status == "ambiguous"

    @property
    def is_plan(self) -> bool:
        return bool(self.steps)

    @property
    def is_reply(self) -> bool:
        return not self.steps and bool(self.reply)

    @property
    def confidence(self) -> float:
        if self.candidate is not None:
            return self.candidate.confidence
        return self.candidates[0].confidence if self.candidates else 0.0


class IntentEngine:
    """Resolve spoken phrases to app, web, or system targets."""

    def __init__(
        self,
        index: Iterable[IndexedApp] = (),
        aliases: dict[str, object] | None = None,
        overrides: Iterable[dict[str, object]] = (),
        *,
        include_builtins: bool = True,
        live_window_matcher: object | None = None,
        routing_mode: str = "offline",
        router: object | None = None,
    ) -> None:
        self.apps = tuple(app for app in index if app.target)
        self.aliases = dict(aliases or {})
        self.overrides = tuple(dict(item) for item in overrides)
        self.include_builtins = include_builtins
        # Optional callable(target) -> list of live window match dicts. Used only
        # as a generic close fallback (no per-app hardcoding).
        self.live_window_matcher = live_window_matcher
        # Routing mode: "offline" (default, zero network) or "online" (explicit
        # opt-in). Online routing only runs when a router object is supplied.
        self.routing_mode = str(routing_mode or "offline").strip().lower()
        self.router = router
        # Optional callable returning live desktop context for the online router
        # (foreground window + visible windows). Never called in offline mode.
        self.context_provider: object | None = None
        # Short rolling in-memory session memory (last 6 turns) for online
        # follow-ups ("close it", "open another tab"). Never populated or sent
        # in offline mode.
        self.session_history: list[dict[str, str]] = []
        self._override_candidates = self._build_overrides()

    def record_turn(
        self,
        user: str,
        action: str = "",
        target: str = "",
        result: str = "",
        *,
        max_turns: int = 6,
    ) -> None:
        """Append one executed turn to the rolling session memory (online only)."""
        if self.routing_mode != "online":
            return
        entry = {
            "user": " ".join(str(user or "").split())[:160],
            "action": str(action or "").strip()[:40],
            "target": str(target or "").strip()[:120],
            "result": " ".join(str(result or "").split())[:80],
        }
        if not entry["user"] and not entry["action"]:
            return
        self.session_history.append(entry)
        limit = max(1, int(max_turns))
        if len(self.session_history) > limit:
            del self.session_history[:-limit]

    def clear_session(self) -> None:
        self.session_history.clear()

    def update_apps(self, apps: Iterable[IndexedApp]) -> None:
        self.apps = tuple(app for app in apps if app.target)

    # --------------------------------------------------------------- helpers
    def _build_overrides(self) -> list[tuple[Candidate, tuple[str, ...]]]:
        built: list[tuple[Candidate, tuple[str, ...]]] = []

        for name, value in self.aliases.items():
            if not isinstance(value, str) or not value.strip():
                continue
            alias_name = normalize_text(name)
            if not alias_name:
                continue
            expanded = value.strip()
            matched = self._resolve_direct(expanded)
            if matched is not None:
                built.append((matched, (alias_name,)))

        for raw in self.overrides:
            phrases_raw = raw.get("phrases", raw.get("phrase", []))
            if isinstance(phrases_raw, str):
                phrases = (phrases_raw,)
            elif isinstance(phrases_raw, list):
                phrases = tuple(str(p) for p in phrases_raw)
            else:
                phrases = ()
            terms = tuple(normalize_text(p) for p in phrases if normalize_text(p))
            if not terms:
                continue
            # Also allow the display name as a match term so override targets
            # can be spoken directly.
            explicit_name = str(raw.get("name", "")).strip()
            name_term = normalize_text(explicit_name)
            if name_term and name_term not in terms:
                terms = (*terms, name_term)
            name = explicit_name or phrases[0]
            action = str(raw.get("action", "app")).strip().lower() or "app"
            target = str(raw.get("target", "")).strip()
            args_raw = raw.get("args", [])
            if isinstance(args_raw, str):
                args = (args_raw,)
            elif isinstance(args_raw, list):
                args = tuple(str(a) for a in args_raw)
            else:
                args = ()
            if not target:
                continue
            if action in {"url", "browser", "web"}:
                url = ensure_url(target)
                candidate = Candidate(1.0, name, "url", url, args, url, "override")
            elif action in {"open", "app", "application"}:
                candidate = self._resolve_app_like(target, name, args) or Candidate(
                    1.0, name, "app", target, args, "", "override"
                )
            elif action in {"shell", "command", "cmd"}:
                candidate = Candidate(1.0, name, "shell", target, args, "", "override")
            else:
                candidate = Candidate(1.0, name, action, target, args, "", "override")
            built.append((candidate, terms))
        return built

    def _resolve_direct(self, value: str) -> "Candidate | None":
        # A bare domain ("https://github.com") is a URL, but names such as
        # "explorer.exe" or "code.exe" are executables and must not become URLs.
        if value.lower().startswith(("http://", "https://", "www.")):
            url = ensure_url(value)
            return Candidate(1.0, value, "url", url, url=url, source="url")
        builtin = get_builtin(value)
        if builtin is not None and self.include_builtins:
            return self._from_builtin(builtin, 1.0)
        scored: list[tuple[float, IndexedApp]] = []
        for app in self.apps:
            score = max(score_match(value, app.name), score_match(value, app.target))
            if score >= 0.82:
                scored.append((score, app))
        if scored:
            score, app = max(scored, key=lambda pair: pair[0])
            return self._from_indexed(app, score)
        return None

    @staticmethod
    def _from_indexed(app: IndexedApp, confidence: float) -> Candidate:
        if app.is_url:
            return Candidate(
                confidence=confidence,
                label=app.name,
                kind="url",
                target=app.url or app.target,
                url=app.url or app.target,
                source=app.source,
            )
        return Candidate(
            confidence=confidence,
            label=app.name,
            kind="app",
            target=app.target,
            arguments=app.arguments,
            source=app.source,
            working_dir=app.working_dir,
            short_id=app.name,
        )

    @staticmethod
    def _from_builtin(item: BuiltinTarget, confidence: float) -> Candidate:
        kind = item.kind
        if item.id == "browser":
            kind = "browser"
        elif item.id == "settings":
            kind = "setting"
        return Candidate(
            confidence=confidence,
            label=item.label,
            kind=kind,
            target=item.target,
            arguments=item.args,
            url=item.target if item.kind == "url" else "",
            source="builtin",
            short_id=item.id,
        )

    def _resolve_app_like(self, target: str, name: str, args: tuple[str, ...]) -> Candidate | None:
        matched = self._resolve_direct(target)
        if matched is None and name:
            matched = self._resolve_direct(name)
        if matched is None:
            return None
        return Candidate(
            confidence=1.0,
            label=name or matched.label,
            kind=matched.kind,
            target=matched.target,
            arguments=args or matched.arguments,
            url=matched.url,
            source="override",
            working_dir=matched.working_dir,
        )

    def _named_window_candidate(self, parsed: ParsedIntent) -> Candidate | None:
        """Parse ``<action> [to/on] <window name> [window]`` into a system target.

        Generic foreground requests (``minimize window``, ``minimize this
        window``, ``minimize all windows``) return None so the built-in targets
        keep handling them. Returns a ``window:<action>:<name>`` candidate only
        when a concrete window name remains.
        """
        if self._resolved_action(parsed) in {"close", "search"}:
            return None
        # User-defined aliases/overrides always win over the window-command grammar.
        normalized_phrase = normalize_text(parsed.raw)
        if any(normalized_phrase in terms for _, terms in self._override_candidates):
            return None
        # Parse the raw phrase (not ``parsed.target``) so window names that
        # happen to start with an open-verb word such as "display settings"
        # are not partially stripped.
        words = [
            word
            for word in _tokens(parsed.raw)
            if word not in _FILLER_NORMALIZED and word not in FORCE_WORDS
        ]
        if not words:
            return None
        action = WINDOW_ACTIONS.get(words[0])
        if action is None:
            return None
        # Drop connector words and the trailing/embedded "window" noun so
        # "minimize the chrome window" and "تصغير نافذة الكروم" both yield a name.
        remaining = [
            word
            for word in words[1:]
            if word not in _WINDOW_CONNECTORS and word not in _WINDOW_NOUNS
        ]
        name = " ".join(remaining).strip().strip(":")
        # Generic foreground requests fall through to the built-in targets.
        if not name or name in _EMPTY_WINDOW_TARGETS:
            return None
        return Candidate(
            confidence=0.95,
            label=f"{action.title()} {name}",
            kind="system",
            target=f"window:{action}:{name}",
            source="window",
        )

    @staticmethod
    def _resolved_action(parsed: ParsedIntent) -> str:
        return (parsed.action or "").strip().lower()

    def _shortcut_candidate(self, parsed: ParsedIntent) -> Candidate | None:
        """Resolve an explicit allowlisted shortcut phrase into a key-chord candidate.

        Only exact normalized phrases from :data:`SHORTCUT_PHRASES` are matched,
        so unrelated commands never trigger synthetic key presses. User aliases
        or overrides still take precedence via the earlier override checks.
        """
        action = SHORTCUT_PHRASES.get(normalize_text(parsed.raw))
        if action is None:
            # Also honor an explicit router-provided shortcut action/target.
            if self._resolved_action(parsed) in {"browser_action", "shortcut"}:
                normalized_action = _normalize_shortcut_name(parsed.target)
                if normalized_action in ALLOWED_SHORTCUTS:
                    action = normalized_action
        if action is None:
            # Built-in ``shortcut:<name>`` system targets (exact term match).
            normalized = normalize_text(parsed.raw)
            for item in BUILTIN_TARGETS:
                if item.kind != "system" or not item.target.lower().startswith("shortcut:"):
                    continue
                if any(normalize_text(term) == normalized for term in item.terms):
                    candidate_action = _normalize_shortcut_name(item.target.partition(":")[2])
                    if candidate_action in ALLOWED_SHORTCUTS:
                        action = candidate_action
                        break
        if action is None:
            return None
        return Candidate(
            confidence=0.92,
            label=SHORTCUT_LABELS.get(action, action.replace("_", " ").title()),
            kind="shortcut",
            target=action,
            source="shortcut",
        )

    # --------------------------------------------------------------- queries
    def _query_for_intent(self, parsed: ParsedIntent) -> str:
        """Prefer the full verb-stripped phrase so aliases like 'my music' work."""
        if parsed.kind_hint == "url" and parsed.target:
            return parsed.target
        target = parsed.target
        if target in {"browser", "web browser", "my browser", "internet", "default browser"}:
            return "browser"
        return parsed.full_phrase or target

    def _search_candidates(self, query: str) -> list[Candidate]:
        raw_query = query.strip()
        normalized_query = normalize_text(query)
        if not normalized_query and not raw_query:
            return []
        found: list[Candidate] = []

        # 0. Exact alias / override phrase match (keeps confidences at 1.0).
        for candidate, terms in self._override_candidates:
            if normalized_query in terms:
                found.append(candidate)

        # 0b. Raw URL query (explicit http/https or www., or a path-like URL).
        if raw_query.lower().startswith(("http://", "https://", "www.")):
            url = ensure_url(raw_query)
            found.append(Candidate(0.99, raw_query, "url", url, url=url, source="url"))
        elif re.match(r"^[a-z0-9.-]+\.[a-z]{2,}(?:[/:?#].*)?$", raw_query.lower()) and "/" in raw_query and not raw_query.lower().endswith((".exe", ".bat", ".cmd")):
            url = f"https://{raw_query}"
            found.append(Candidate(0.96, raw_query, "url", url, url=url, source="url"))

        # 1. Manual overrides and aliases carry the highest priority.
        for candidate, terms in self._override_candidates:
            score = max((score_match(normalized_query, term) for term in terms), default=0.0)
            if normalized_query in terms:
                score = 1.0
            elif any(
                len(term) >= 4 and (normalized_query in term or term in normalized_query)
                for term in terms
            ):
                score = max(score, 0.92)
            if score >= 0.9:
                found.append(candidate)

        # 2. Exact built-in names (youtube, github, browser, settings, ...).
        if self.include_builtins:
            for item in BUILTIN_TARGETS:
                for term in item.terms:
                    if normalize_text(term) == normalized_query:
                        found.append(self._from_builtin(item, 1.0))
                        break

        # 3. Explicit domain / URL.
        if is_url(normalized_query) and not normalized_query.endswith((".exe", ".lnk", ".bat", ".cmd")):
            url = ensure_url(normalized_query)
            found.append(
                Candidate(
                    confidence=0.99,
                    label=normalized_query,
                    kind="url",
                    target=url,
                    url=url,
                    source="url",
                )
            )

        # 4. Fuzzy app index and built-ins.
        scored: list[Candidate] = []
        for app in self.apps:
            score = max(
                score_match(normalized_query, app.name),
                score_match(normalized_query, app.target),
            )
            if score >= CANDIDATE_THRESHOLD:
                scored.append(self._from_indexed(app, score))

        if self.include_builtins:
            for item in builtin_matching(normalized_query):
                scored.append(self._from_builtin(item, 0.7))

        # A built-in whose exact term equals the full query (e.g. "display
        # settings" -> ms-settings:display) must beat fuzzy built-in matches
        # and the generic Settings target.
        if self.include_builtins:
            for item in BUILTIN_TARGETS:
                if any(normalize_text(term) == normalized_query for term in item.terms):
                    found.append(self._from_builtin(item, 0.98))
                    break

        # Deduplicate built-ins that matched the same query at equal confidence:
        # prefer the target with the most exact term match, then system/setting
        # surfaces over fuzzy app hits.
        if found:
            def _builtin_rank(candidate: Candidate) -> tuple[float, int, int]:
                exact = 1 if any(
                    normalize_text(term) == normalized_query
                    for item in BUILTIN_TARGETS
                    if item.id == candidate.short_id
                    for term in item.terms
                ) else 0
                kind_rank = {"system": 0, "setting": 1, "url": 2, "browser": 3, "app": 4}.get(candidate.kind, 5)
                return (candidate.confidence, exact, -kind_rank)

            best_found = max(found, key=_builtin_rank)
            if best_found.confidence >= 0.9:
                found = [best_found]

        # Merge duplicates by resolved URL, then by normalized target/label so
        # a built-in and a same-named Start Menu shortcut do not compete.
        merged: dict[str, Candidate] = {}
        for candidate in [*found, *scored]:
            url_key = normalize_text(candidate.url)
            key = f"url:{url_key}" if url_key else f"id:{normalize_text(candidate.target)}:{normalize_text(candidate.label)}"
            current = merged.get(key)
            if current is None or candidate.confidence > current.confidence:
                merged[key] = candidate
        candidates = sorted(merged.values(), key=lambda c: c.confidence, reverse=True)
        # Also collapse name collisions (e.g. "YouTube" built-in vs shortcut).
        by_name: dict[str, Candidate] = {}
        for candidate in candidates:
            # A same-named built-in site wins over a Start Menu shortcut for that
            # site (Chrome's YouTube shortcut, etc.).
            name_key = normalize_text(candidate.label)
            existing = by_name.get(name_key)
            if existing is None:
                by_name[name_key] = candidate
            elif candidate.confidence > existing.confidence:
                by_name[name_key] = candidate
            elif candidate.confidence == existing.confidence:
                priority = {"builtin": 0, "override": 1, "url": 2, "start-menu": 3, "registry": 4, "app-paths": 5, "common-apps": 6}
                if priority.get(candidate.source, 9) < priority.get(existing.source, 9):
                    by_name[name_key] = candidate
        return sorted(by_name.values(), key=lambda c: c.confidence, reverse=True)

    def _close_candidate(self, process: str, label: str, confidence: float, source: str = "close") -> Candidate:
        return Candidate(
            confidence=confidence,
            label=label or process,
            kind="app",
            target=process,
            source=source,
        )

    @staticmethod
    def _is_uri_target(value: str) -> bool:
        """True for URI-scheme targets such as ``ms-settings:`` (not processes)."""
        cleaned = str(value or "").strip().strip('"')
        if not cleaned:
            return False
        if re.match(r"^[A-Za-z]:[\\/]", cleaned) or cleaned.startswith("\\\\"):
            return False
        return bool(re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*:", cleaned))

    def _indexed_browsers(self) -> list[str]:
        """Supported browser processes present in the discovered app index."""
        found: list[str] = []
        for app in self.apps:
            if not app.target.lower().endswith(".exe"):
                continue
            basename = app.target.replace("/", "\\").rsplit("\\", 1)[-1].casefold()
            if basename in BROWSER_PROCESSES and basename not in found:
                found.append(basename)
        return found

    def _resolve_browser_close(
        self, parsed: ParsedIntent, confidence: float, source: str = "close-browser"
    ) -> Resolution:
        """Resolve a web-page / generic-browser close to the user's browser.

        Prefers the Windows default browser (registry), then a running browser,
        then the single indexed browser. Never hard-codes chrome.exe: when the
        target is unknown and ambiguous, explicit candidates are returned; when
        nothing can be determined, a clear error is returned.
        """
        default = _default_browser_process()
        if default:
            candidate = self._close_candidate(default, default, confidence, source=source)
            return Resolution(
                status="matched",
                intent=parsed,
                candidate=candidate,
                candidates=(candidate,),
                message=f"Closing: {parsed.target}",
            )

        running = _running_browsers()
        if len(running) == 1:
            proc = running[0]
            candidate = self._close_candidate(proc, proc, confidence, source=source)
            return Resolution(
                status="matched",
                intent=parsed,
                candidate=candidate,
                candidates=(candidate,),
                message=f"Closing: {parsed.target}",
            )
        if len(running) > 1:
            candidates = tuple(
                self._close_candidate(proc, BROWSER_LABELS.get(proc, proc), confidence, source=source)
                for proc in running[:5]
            )
            return Resolution(
                status="ambiguous",
                intent=parsed,
                candidates=candidates,
                message="More than one browser is running. Which one should I close?",
            )

        indexed = self._indexed_browsers()
        if len(indexed) == 1:
            proc = indexed[0]
            candidate = self._close_candidate(proc, proc, confidence, source=source)
            return Resolution(
                status="matched",
                intent=parsed,
                candidate=candidate,
                candidates=(candidate,),
                message=f"Closing: {parsed.target}",
            )
        if len(indexed) > 1:
            candidates = tuple(
                self._close_candidate(proc, BROWSER_LABELS.get(proc, proc), confidence, source=source)
                for proc in indexed[:5]
            )
            return Resolution(
                status="ambiguous",
                intent=parsed,
                candidates=candidates,
                message="More than one browser is installed. Which one should I close?",
            )

        return Resolution(
            status="unknown",
            intent=parsed,
            message=(
                f"I couldn't determine which browser to close for '{parsed.target}'. "
                "Name the browser explicitly (for example 'close edge' or 'close chrome')."
            ),
        )

    @staticmethod
    def _uri_close_resolution(parsed: ParsedIntent, value: str) -> Resolution:
        """Resolve closing a URI target (``ms-settings:``) to a match when safe.

        Windows Settings is a URI page, not a process, but its host window can
        be closed gracefully. Non-settings URIs (shell pages, arbitrary
        schemes) are not closeable and keep the explanatory unknown result.
        """
        cleaned = str(value or "").strip().strip('"')
        if cleaned.casefold().startswith("ms-settings:"):
            candidate = Candidate(
                confidence=0.95,
                label="Windows Settings",
                kind="app",
                target=cleaned,
                source="close-settings",
            )
            return Resolution(
                status="matched",
                intent=parsed,
                candidate=candidate,
                candidates=(candidate,),
                message=f"Closing {parsed.target or cleaned}",
            )
        return Resolution(
            status="unknown",
            intent=parsed,
            message=(
                f"'{parsed.target or value}' is a system page ({value}), not a running "
                "application that can be closed."
            ),
        )

    def _is_settings_page_target(self, target: str) -> bool:
        """True when a spoken close target names a built-in ``ms-settings:`` page."""
        if not self.include_builtins:
            return False
        for item in BUILTIN_TARGETS:
            if item.kind == "setting" and str(item.target).casefold().startswith("ms-settings:"):
                if any(normalize_text(term) == target for term in item.terms):
                    return True
        return False

    def _process_from_index(self, target: str) -> tuple[str, str, float] | None:
        """Best indexed executable match for a spoken close target."""
        scored: dict[str, tuple[str, str, float]] = {}
        for app in self.apps:
            if not app.target.lower().endswith(".exe"):
                continue
            basename = app.target.replace("/", "\\").rsplit("\\", 1)[-1]
            stem = basename[:-4] if basename.lower().endswith(".exe") else basename
            score = max(
                score_match(target, app.name),
                score_match(target, basename),
                score_match(target, stem),
            )
            if score < CANDIDATE_THRESHOLD:
                continue
            key = basename.casefold()
            current = scored.get(key)
            if current is None or score > current[2]:
                scored[key] = (basename, app.name, score)
        if not scored:
            return None
        return max(scored.values(), key=lambda item: item[2])

    def _resolve_close(self, parsed: ParsedIntent) -> Resolution:
        """Resolve close/quit/kill targets to Windows process names safely."""
        target = normalize_text(parsed.target or "")
        # "close task manager window" / "close the chrome app" -> spoken app name.
        if target.endswith(" window"):
            target = target[: -len(" window")].strip()
        if not target:
            return Resolution(
                status="unknown",
                intent=parsed,
                message="I didn't catch an application name to close.",
            )
        # Also match against the full verb-stripped phrase so aliases/overrides
        # containing filler words (e.g. "my music", "my editor") still work.
        lookup_keys = {target, normalize_text(parsed.full_phrase)}
        lookup_keys = {key[:-7].strip() if key.endswith(" window") else key for key in lookup_keys}
        lookup_keys.discard("")

        # Direct URI phrase such as "close ms-settings:display": normalization
        # strips the colon, so detect the URI from the raw phrase first.
        raw_uri = re.search(r"[A-Za-z][A-Za-z0-9+.\-]*:[^\s]+", str(parsed.raw or ""))
        if raw_uri and self._is_uri_target(raw_uri.group(0)):
            return self._uri_close_resolution(parsed, raw_uri.group(0))

        # Settings pages ("close display settings", "close wifi", ...) all share
        # the Windows Settings host window; close it rather than failing as an
        # unknown application.
        if target in {"settings", "windows settings", "system settings"} or self._is_settings_page_target(target):
            return self._uri_close_resolution(parsed, "ms-settings:")

        # "close virtual desktop" / "close desktop" (EN+AR) is a surface action,
        # not a process close: route it to the virtual-desktop controller target.
        surface_targets = {"virtual desktop", "desktop", "سطح المكتب", "سطح المكتب الافتراضي"}
        if target in surface_targets or normalize_text(parsed.full_phrase) in surface_targets:
            surface = Candidate(
                confidence=0.95,
                label="Close Desktop",
                kind="system",
                target="virtual-desktop:close",
                source="builtin",
                short_id="virtual-desktop-close",
            )
            return Resolution(status="matched", intent=parsed, candidate=surface, message="Closing virtual desktop")

        # 1. User overrides defined with action close/kill.
        for raw in self.overrides:
            action = str(raw.get("action", "")).strip().lower()
            if action not in {"close", "kill", "quit", "stop"}:
                continue
            phrases_raw = raw.get("phrases", raw.get("phrase", []))
            phrases = [phrases_raw] if isinstance(phrases_raw, str) else list(phrases_raw or [])
            terms = {normalize_text(str(item)) for item in [*phrases, raw.get("name", "")] if normalize_text(str(item))}
            if not (lookup_keys & terms):
                continue
            value = str(raw.get("target", "")).strip()
            if self._is_uri_target(value):
                return self._uri_close_resolution(parsed, value)
            proc = _CLOSE_ALIASES_NORMALIZED.get(normalize_text(value), "") or (value if value.lower().endswith(".exe") else "")
            if proc:
                candidate = self._close_candidate(proc, proc, 0.98, source="override")
                return Resolution(status="matched", intent=parsed, candidate=candidate, message=f"Closing: {parsed.target}")

        # 2. Generic browser / web-page targets -> default or running browser.
        if target in _BROWSER_CLOSE_ALIASES_NORMALIZED:
            return self._resolve_browser_close(parsed, 0.95)

        # 3. Exact built-in process alias (chrome -> chrome.exe, edge -> msedge.exe, ...).
        alias_target = _CLOSE_ALIASES_NORMALIZED.get(target)
        if alias_target:
            if self._is_uri_target(alias_target):
                return self._uri_close_resolution(parsed, alias_target)
            candidate = self._close_candidate(alias_target, alias_target, 0.95, source="close")
            return Resolution(status="matched", intent=parsed, candidate=candidate, message=f"Closing: {parsed.target}")

        # 3. Explicit executable name such as "close chrome.exe".
        if target.endswith(".exe"):
            proc = parsed.target.strip().strip('"')
            candidate = self._close_candidate(proc, proc, 0.92, source="close")
            return Resolution(status="matched", intent=parsed, candidate=candidate, message=f"Closing: {parsed.target}")

        # 3b. Explicit URI target such as "close ms-settings:display" or
        # "close shell:AppsFolder" (overrides/aliases handle other forms).
        raw_target = str(parsed.target or "").strip().strip('"')
        if self._is_uri_target(raw_target):
            return self._uri_close_resolution(parsed, raw_target)

        # 4. User aliases (e.g. "my music": "spotify") when they map to a process.
        for name, value in self.aliases.items():
            if normalize_text(name) not in lookup_keys or not isinstance(value, str) or not value.strip():
                continue
            expanded = value.strip()
            if self._is_uri_target(expanded):
                return self._uri_close_resolution(parsed, expanded)
            if normalize_text(expanded) in _BROWSER_CLOSE_ALIASES_NORMALIZED:
                return self._resolve_browser_close(parsed, 0.97, source="alias")
            proc = _CLOSE_ALIASES_NORMALIZED.get(normalize_text(expanded), "")
            if not proc and expanded.lower().endswith(".exe"):
                proc = expanded.replace("/", "\\").rsplit("\\", 1)[-1]
            if not proc:
                indexed = self._process_from_index(expanded)
                if indexed is not None and indexed[2] >= HIGH_CONFIDENCE:
                    proc = indexed[0]
            if proc:
                candidate = self._close_candidate(proc, proc, 0.97, source="alias")
                return Resolution(status="matched", intent=parsed, candidate=candidate, message=f"Closing: {parsed.target}")

        # 5. Fuzzy match against the discovered app index.
        scored: dict[str, tuple[str, str, float]] = {}
        for app in self.apps:
            if not app.target.lower().endswith(".exe"):
                continue
            basename = app.target.replace("/", "\\").rsplit("\\", 1)[-1]
            stem = basename[:-4] if basename.lower().endswith(".exe") else basename
            score = max(
                score_match(target, app.name),
                score_match(target, basename),
                score_match(target, stem),
            )
            if score < CANDIDATE_THRESHOLD:
                continue
            key = basename.casefold()
            current = scored.get(key)
            if current is None or score > current[2]:
                scored[key] = (basename, app.name, score)
        ranked = sorted(scored.values(), key=lambda item: item[2], reverse=True)
        if ranked:
            best_proc, best_label, best_score = ranked[0]
            if best_score >= HIGH_CONFIDENCE:
                if len(ranked) > 1 and ranked[1][2] >= best_score - 0.04 and ranked[1][2] >= HIGH_CONFIDENCE:
                    candidates = tuple(
                        self._close_candidate(proc, label, score) for proc, label, score in ranked[:5]
                    )
                    return Resolution(
                        status="ambiguous",
                        intent=parsed,
                        candidates=candidates,
                        message="More than one application matches.",
                    )
                candidate = self._close_candidate(best_proc, best_label, best_score)
                return Resolution(
                    status="matched",
                    intent=parsed,
                    candidate=candidate,
                    candidates=(candidate,),
                    message=f"Closing: {parsed.target}",
                )
            candidates = tuple(self._close_candidate(proc, label, score) for proc, label, score in ranked[:5])
            return Resolution(
                status="ambiguous",
                intent=parsed,
                candidates=candidates,
                message="Did you mean one of these?",
            )

        # 6. Built-in web targets (youtube/github/...) close the user's browser.
        builtin = get_builtin(target)
        if builtin is not None and builtin.kind == "url":
            return self._resolve_browser_close(parsed, 0.85, source="close-web")

        # 7. Generic live-window matching (no per-app hardcoding): when a live
        # matcher is supplied (e.g. the dispatcher's visible-window scanner),
        # fuzzy-match the spoken target against currently open window titles /
        # process names so any visible window can be closed.
        live = self._live_window_close_candidate(parsed, target)
        if live is not None:
            return Resolution(
                status="matched",
                intent=parsed,
                candidate=live,
                candidates=(live,),
                message=f"Closing: {parsed.target}",
            )

        return Resolution(
            status="unknown",
            intent=parsed,
            message=f"I couldn't find an application named '{parsed.target}' to close.",
        )

    def _live_window_close_candidate(self, parsed: ParsedIntent, target: str) -> Candidate | None:
        """Generic close fallback: match the spoken target against live windows."""
        matcher = self.live_window_matcher
        if matcher is None:
            return None
        try:
            matches = matcher(parsed.target or target)
        except Exception:
            return None
        if not matches:
            return None
        top = matches[0]
        score = float(top.get("score") or 0.0)
        if score < HIGH_CONFIDENCE:
            return None
        title = str(top.get("title") or parsed.target or target)
        return Candidate(
            confidence=min(1.0, score),
            label=title,
            kind="app",
            target=str(parsed.target or title),
            source="close-window",
        )

    def resolve(self, text: str) -> Resolution:
        """Parse speech and resolve it to a single candidate or candidates.

        In the default ``offline`` mode (or when no router is configured) only
        the local index/aliases/rules run and **no network call** is made. In
        explicit ``online`` mode a configured router is asked first; any
        missing key, timeout, invalid JSON, or network error silently falls
        back to the local pipeline and attaches a ``note`` for the UI.
        """
        parsed = parse_intent(text)
        if not parsed.raw:
            return Resolution(status="empty", intent=parsed, message="No command was heard.")
        online_mode = self.routing_mode == "online" and self.router is not None
        if not online_mode and not parsed.target and parsed.action not in {"search", "close"}:
            # Allow explicit one-word shortcuts such as "refresh"/"reload" which
            # the parser leaves without a target.
            if normalize_text(parsed.raw) not in SHORTCUT_PHRASES:
                return Resolution(status="empty", intent=parsed, message="No command was heard.")

        if online_mode:
            online = self._resolve_online(parsed)
            if online is not None:
                return online
        return self._resolve_local(parsed)

    def _live_context(self) -> dict[str, object] | None:
        """Collect live window context for online routing (best-effort)."""
        provider = self.context_provider
        if provider is None:
            return None
        try:
            context = provider()  # type: ignore[operator]
        except Exception:
            return None
        if isinstance(context, dict) and context:
            return context
        return None

    def _call_router(self, phrase: str, context: dict[str, object] | None):
        """Call the router with context + session history (online only)."""
        router = self.router
        history = list(self.session_history[-6:]) if self.session_history else None
        kwargs: dict[str, object] = {}
        if context is not None:
            kwargs["context"] = context
        if history:
            kwargs["history"] = history
        if kwargs:
            try:
                return router.route(phrase, **kwargs)  # type: ignore[union-attr]
            except TypeError:
                # Custom/spy routers without ``context``/``history`` parameters.
                pass
        return router.route(phrase)  # type: ignore[union-attr]

    def _resolve_online(self, parsed: ParsedIntent) -> Resolution | None:
        """Ask the configured router for a strict-JSON intent or plan, then
        resolve it through the same local safety pipeline. Returns ``None`` to
        signal the caller that the local resolution should be used unchanged."""
        context = self._live_context()
        try:
            route = self._call_router(parsed.raw, context)
        except Exception as exc:  # pragma: no cover - defensive
            fallback = self._resolve_local(parsed)
            return self._with_note(fallback, "network_error")
        if route is None or not getattr(route, "ok", False):
            code = str(getattr(route, "error_code", "") or "route_failed")
            fallback = self._resolve_local(parsed)
            return self._with_note(fallback, code)

        reply = str(getattr(route, "reply", "") or "").strip()
        steps = tuple(getattr(route, "steps", ()) or ())
        if steps:
            return self._resolve_plan(parsed, steps, reply)
        if reply and not str(getattr(route, "action", "") or "").strip():
            # Conversational / non-actionable input: show the reply directly.
            return Resolution(
                status="reply",
                intent=ParsedIntent(
                    raw=parsed.raw,
                    action="reply",
                    target="",
                    confidence=1.0,
                    cleaned_phrase=normalize_text(reply),
                ),
                message=reply,
                reply=reply,
                routing_source="online",
            )

        action = str(getattr(route, "action", "") or "").strip().lower()
        if action == "reply":
            # Single-step conversational reply (``{"action": "reply", "reply": "..."}``).
            return Resolution(
                status="reply",
                intent=ParsedIntent(
                    raw=parsed.raw,
                    action="reply",
                    target="",
                    confidence=1.0,
                    cleaned_phrase=normalize_text(reply),
                ),
                message=reply,
                reply=reply,
                routing_source="online",
            )
        if action not in {"open", "close", "search", "browser_action", "shortcut"}:
            fallback = self._resolve_local(parsed)
            return self._with_note(fallback, "invalid_action")
        target = str(getattr(route, "target", "") or "").strip()
        query = str(getattr(route, "query", "") or "").strip()

        # Allowlisted non-destructive shortcuts are resolved to a native key
        # chord candidate (no shell, no process termination). The target must be
        # in ALLOWED_SHORTCUTS or the online result is rejected.
        if action in {"browser_action", "shortcut"}:
            shortcut = _normalize_shortcut_name(target or query)
            if shortcut not in ALLOWED_SHORTCUTS:
                fallback = self._resolve_local(parsed)
                return self._with_note(fallback, "invalid_action")
            candidate = self._shortcut_candidate_for(shortcut, source="online-shortcut")
            online_parsed = ParsedIntent(
                raw=parsed.raw,
                action=action,
                target=shortcut,
                confidence=1.0,
                kind_hint=parsed.kind_hint,
                cleaned_phrase=normalize_text(shortcut),
                force=False,
            )
            return Resolution(
                status="matched",
                intent=online_parsed,
                candidate=candidate,
                candidates=(candidate,),
                message=candidate.label,
                routing_source="online",
            )

        if action == "search":
            target = query or target
        if not target:
            fallback = self._resolve_local(parsed)
            return self._with_note(fallback, "invalid_json")
        online_parsed = ParsedIntent(
            raw=parsed.raw,
            action=action,
            target=target,
            confidence=1.0,
            kind_hint=parsed.kind_hint,
            cleaned_phrase=normalize_text(target),
            force=False,
        )
        # Resolve the model-chosen target through the local pipeline. Build a
        # probe intent whose ``raw`` is the target so ``full_phrase`` does not
        # fall back to the original spoken sentence.
        probe = ParsedIntent(
            raw=target,
            action=action,
            target=target,
            confidence=1.0,
            cleaned_phrase=normalize_text(target),
            force=False,
        )
        local = self._resolve_local(probe)
        if local.status in {"unknown", "empty"}:
            # The model picked a target the local index does not know: carry
            # the model intent directly as a low-trust candidate and keep the
            # dispatcher's safety gates (protected processes, confirmations).
            candidate = Candidate(
                confidence=0.80,
                label=target,
                kind="search" if action == "search" else "app",
                target=target,
                source="online",
            )
            return Resolution(
                status="matched",
                intent=online_parsed,
                candidate=candidate,
                candidates=(candidate,),
                message=f"{action}: {target}",
                routing_source="online",
            )
        bound = dataclasses.replace(local, intent=online_parsed, routing_source="online", note="")
        return bound

    def _shortcut_candidate_for(self, shortcut: str, *, source: str = "online-shortcut") -> Candidate:
        return Candidate(
            confidence=0.9,
            label=SHORTCUT_LABELS.get(shortcut, shortcut.replace("_", " ").title()),
            kind="shortcut",
            target=shortcut,
            source=source,
        )

    def _resolve_plan_step(self, parsed: ParsedIntent, step) -> PlannedStep:
        """Resolve one validated online plan step through the local pipeline."""
        action = str(getattr(step, "action", "") or "").strip().lower()
        target = str(getattr(step, "target", "") or "").strip()
        query = str(getattr(step, "query", "") or "").strip()
        if action == "reply":
            return PlannedStep(action="reply", target=target, query=query)
        if action == "shortcut":
            shortcut = _normalize_shortcut_name(target or query)
            if shortcut not in ALLOWED_SHORTCUTS:
                return PlannedStep(action="shortcut", target=shortcut, query=query)
            candidate = self._shortcut_candidate_for(shortcut)
            return PlannedStep(
                action="shortcut",
                target=shortcut,
                query=query,
                resolution=Resolution(
                    status="matched",
                    intent=ParsedIntent(raw=shortcut, action="shortcut", target=shortcut, confidence=1.0),
                    candidate=candidate,
                    candidates=(candidate,),
                    message=candidate.label,
                    routing_source="online",
                ),
            )
        if action == "focus":
            if not target:
                return PlannedStep(action="focus", target="", query=query)
            candidate = Candidate(
                confidence=0.9,
                label=f"Focus {target}",
                kind="system",
                target=f"window:focus:{target}",
                source="online-focus",
            )
            return PlannedStep(
                action="focus",
                target=target,
                query=query,
                resolution=Resolution(
                    status="matched",
                    intent=ParsedIntent(raw=target, action="open", target=target, confidence=1.0),
                    candidate=candidate,
                    candidates=(candidate,),
                    message=candidate.label,
                    routing_source="online",
                ),
            )
        if action == "window":
            sub, _, name = target.partition(":")
            sub = _normalize_shortcut_name(sub)
            name = name.strip()
            if sub not in {"minimize", "maximize", "restore", "focus"}:
                return PlannedStep(action="window", target=target, query=query)
            window_target = f"window:{sub}:{name}" if name else f"window:{sub}"
            candidate = Candidate(
                confidence=0.9,
                label=f"{sub.title()} {name}".strip(),
                kind="system",
                target=window_target,
                source="online-window",
            )
            return PlannedStep(
                action="window",
                target=window_target,
                query=query,
                resolution=Resolution(
                    status="matched",
                    intent=ParsedIntent(raw=name or sub, action="open", target=name or sub, confidence=1.0),
                    candidate=candidate,
                    candidates=(candidate,),
                    message=candidate.label,
                    routing_source="online",
                ),
            )
        if action == "search":
            search_query = query or target
            if not search_query:
                return PlannedStep(action="search", target=target, query=query)
            url = f"https://www.google.com/search?q={_quote(search_query)}"
            candidate = Candidate(
                confidence=0.9,
                label=f"Search: {search_query}",
                kind="search",
                target=url,
                url=url,
                source="search",
            )
            return PlannedStep(
                action="search",
                target=search_query,
                query=search_query,
                resolution=Resolution(
                    status="matched",
                    intent=ParsedIntent(raw=search_query, action="search", target=search_query, confidence=1.0),
                    candidate=candidate,
                    candidates=(candidate,),
                    message=candidate.label,
                    routing_source="online",
                ),
            )
        if action not in {"open", "close"} or not target:
            return PlannedStep(action=action, target=target, query=query)
        probe = ParsedIntent(
            raw=target,
            action=action,
            target=target,
            confidence=1.0,
            cleaned_phrase=normalize_text(target),
            force=False,
        )
        local = self._resolve_local(probe)
        if local.status in {"unknown", "empty"}:
            candidate = Candidate(
                confidence=0.80,
                label=target,
                kind="app",
                target=target,
                source="online",
            )
            local = Resolution(
                status="matched",
                intent=probe,
                candidate=candidate,
                candidates=(candidate,),
                message=f"{action}: {target}",
                routing_source="online",
            )
        else:
            local = dataclasses.replace(local, routing_source="online", note="")
        return PlannedStep(action=action, target=target, query=query, resolution=local)

    def _resolve_plan(self, parsed: ParsedIntent, steps, reply: str) -> Resolution:
        """Resolve an online multi-step plan into ordered :class:`PlannedStep`s."""
        resolved = tuple(self._resolve_plan_step(parsed, step) for step in steps)
        first = resolved[0] if resolved else None
        first_resolution = first.resolution if first is not None else None
        return Resolution(
            status="plan",
            intent=ParsedIntent(
                raw=parsed.raw,
                action="plan",
                target=first.target if first is not None else "",
                confidence=1.0,
                cleaned_phrase=normalize_text(parsed.raw),
            ),
            candidate=first_resolution.candidate if first_resolution is not None else None,
            candidates=first_resolution.candidates if first_resolution is not None else (),
            message=reply or (first_resolution.message if first_resolution is not None else ""),
            routing_source="online",
            steps=resolved,
            reply=reply,
        )

    @staticmethod
    def _with_note(resolution: Resolution, code: str) -> Resolution:
        return Resolution(
            status=resolution.status,
            intent=resolution.intent,
            candidate=resolution.candidate,
            candidates=resolution.candidates,
            message=resolution.message,
            note=code,
            routing_source="local",
        )

    def _live_window_matches(self, target: str) -> list[dict[str, object]]:
        """Best-effort live-window matches for ``target`` (never raises)."""
        matcher = self.live_window_matcher
        if matcher is None:
            return []
        try:
            matches = matcher(target)  # type: ignore[operator]
        except Exception:
            return []
        if not isinstance(matches, (list, tuple)):
            return []
        return [item for item in matches if isinstance(item, dict)]

    def _focus_before_shortcut(self, parsed: ParsedIntent, candidate: Candidate) -> Resolution:
        """Focus a matching live window before sending a shortcut key chord.

        Only applies when a live window matches the spoken phrase or the
        shortcut's app target (e.g. ``new tab in chrome`` -> focus Chrome, then
        ``new_tab``). When nothing matches, the shortcut is returned unchanged
        so the key chord goes to the current foreground window.
        """
        if candidate.kind != "shortcut":
            return Resolution(
                status="matched",
                intent=parsed,
                candidate=candidate,
                candidates=(candidate,),
                message=candidate.label,
            )
        shortcut = _normalize_shortcut_name(candidate.target)
        if shortcut not in ALLOWED_SHORTCUTS:
            return Resolution(
                status="matched",
                intent=parsed,
                candidate=candidate,
                candidates=(candidate,),
                message=candidate.label,
            )
        focus_target = self._shortcut_focus_target(parsed)
        if not focus_target:
            return Resolution(
                status="matched",
                intent=parsed,
                candidate=candidate,
                candidates=(candidate,),
                message=candidate.label,
            )
        matches = self._live_window_matches(focus_target)
        if not matches:
            return Resolution(
                status="matched",
                intent=parsed,
                candidate=candidate,
                candidates=(candidate,),
                message=candidate.label,
            )
        top = matches[0]
        window_name = str(top.get("title") or top.get("process") or focus_target).strip()
        focus_candidate = Candidate(
            confidence=0.9,
            label=f"Focus {window_name}",
            kind="system",
            target=f"window:focus:{window_name}",
            source="focus-before-shortcut",
        )
        focus_resolution = Resolution(
            status="matched",
            intent=ParsedIntent(
                raw=parsed.raw,
                action="open",
                target=window_name,
                confidence=0.9,
                cleaned_phrase=normalize_text(window_name),
            ),
            candidate=focus_candidate,
            candidates=(focus_candidate,),
            message=focus_candidate.label,
        )
        shortcut_resolution = Resolution(
            status="matched",
            intent=parsed,
            candidate=candidate,
            candidates=(candidate,),
            message=candidate.label,
        )
        steps = (
            PlannedStep(action="focus", target=window_name, resolution=focus_resolution),
            PlannedStep(action="shortcut", target=shortcut, resolution=shortcut_resolution),
        )
        return Resolution(
            status="plan",
            intent=ParsedIntent(
                raw=parsed.raw,
                action="plan",
                target=shortcut,
                confidence=1.0,
                cleaned_phrase=normalize_text(parsed.raw),
            ),
            candidate=candidate,
            candidates=(candidate,),
            message=candidate.label,
            steps=steps,
        )

    def _shortcut_focus_target(self, parsed: ParsedIntent) -> str:
        """Return the app/window name a shortcut should focus first ('' = none)."""
        raw = normalize_text(parsed.raw)
        # 1. Explicit app named in the phrase ("new tab in chrome", "refresh edge").
        for phrase in sorted(SHORTCUT_PHRASES, key=len, reverse=True):
            if raw == phrase:
                break
            if raw.startswith(phrase + " "):
                remainder = raw[len(phrase) :].strip()
                remainder = re.sub(r"^(?:in|on|for|of|the)\s+", "", remainder).strip()
                if remainder:
                    return remainder
        # 2. Explicit router-provided shortcut target ("shortcut:new_tab:chrome").
        target = str(parsed.target or "").strip()
        if ":" in target and _normalize_shortcut_name(target.partition(":")[0]) in ALLOWED_SHORTCUTS:
            app_name = target.partition(":")[2].strip()
            if app_name:
                return app_name
        # 3. Browser shortcut phrases default to the running/default browser.
        if raw in SHORTCUT_PHRASES or raw in {"new tab", "refresh", "reload"}:
            for proc in _running_browsers():
                return proc
            default = _default_browser_process()
            if default:
                return default
        return ""

    def _resolve_local(self, parsed: ParsedIntent) -> Resolution:
        """The all-local resolution pipeline (aliases, index, built-ins, rules)."""
        # Explicit allowlisted shortcuts (e.g. "open new tab", "refresh") resolve
        # to a native key-chord candidate locally, even in online mode after any
        # online fallback.
        local_shortcut = self._shortcut_candidate(parsed)
        if local_shortcut is not None:
            return self._focus_before_shortcut(parsed, local_shortcut)
        if parsed.action == "search":
            query = parsed.target
            candidates = self._search_candidates(query)
            if candidates and candidates[0].confidence >= HIGH_CONFIDENCE:
                return Resolution(status="matched", intent=parsed, candidate=candidates[0], candidates=tuple(candidates[:5]))
            query_url = f"https://www.google.com/search?q={_quote(query)}"
            candidate = Candidate(
                confidence=0.9,
                label=f"Search: {query}",
                kind="search",
                target=query_url,
                url=query_url,
                source="search",
            )
            return Resolution(status="matched", intent=parsed, candidate=candidate, candidates=())

        if parsed.action == "close":
            return self._resolve_close(parsed)

        window_candidate = self._named_window_candidate(parsed)
        if window_candidate is not None:
            return Resolution(
                status="matched",
                intent=parsed,
                candidate=window_candidate,
                candidates=(window_candidate,),
                message=window_candidate.label,
            )

        query = self._query_for_intent(parsed)
        if not query:
            return Resolution(status="unknown", intent=parsed, message="I didn't catch a target.")

        # Exact built-in term fast path: system surfaces and web targets whose
        # spoken name is a verb word ("open start menu", "show desktop", ...).
        # Only exact terms are accepted so "task view" never matches Task Manager.
        if self.include_builtins:
            normalized_query = normalize_text(query)
            for item in BUILTIN_TARGETS:
                if any(normalize_text(term) == normalized_query for term in item.terms):
                    candidate = self._from_builtin(item, 1.0)
                    return Resolution(
                        status="matched",
                        intent=parsed,
                        candidate=candidate,
                        candidates=(candidate,),
                    )

        candidates = self._search_candidates(query)
        if not candidates:
            search_url = f"https://www.google.com/search?q={_quote(query)}"
            candidate = Candidate(
                confidence=0.58,
                label=f"Search: {query}",
                kind="search",
                target=search_url,
                url=search_url,
                source="search",
            )
            return Resolution(
                status="unknown",
                intent=parsed,
                candidates=(candidate,),
                message="No matching app or site was found.",
            )

        best = candidates[0]
        if best.confidence >= HIGH_CONFIDENCE:
            if (
                len(candidates) > 1
                and candidates[1].confidence >= best.confidence - 0.04
                and candidates[1].confidence >= HIGH_CONFIDENCE
            ):
                return Resolution(
                    status="ambiguous",
                    intent=parsed,
                    candidates=tuple(candidates[:5]),
                    message="More than one target matches.",
                )
            return Resolution(status="matched", intent=parsed, candidate=best, candidates=tuple(candidates[:5]))

        if len(candidates) > 1 or best.confidence >= CANDIDATE_THRESHOLD:
            return Resolution(
                status="ambiguous",
                intent=parsed,
                candidates=tuple(candidates[:5]),
                message="Did you mean one of these?",
            )

        return Resolution(status="unknown", intent=parsed, candidates=tuple(candidates[:5]), message="No matching target was found.")


def _normalize_shortcut_name(value: str) -> str:
    """Normalize a model-supplied shortcut action to snake_case (safe charset)."""
    text = str(value or "").strip().lower()
    text = re.sub(r"[\s\-]+", "_", text)
    return text.strip("_")


def _quote(text: str) -> str:
    from urllib.parse import quote_plus

    return quote_plus(text)


def normalize_phrase(text: str) -> str:
    """Normalize a phrase for matching (legacy helper)."""
    return normalize_text(text)
