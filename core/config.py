"""Configuration loading and validation for Kova Sync.

The config file is intentionally simple so users can edit voice commands by
hand. An app action launches a process directly; a shell action is opt-in and
runs through the platform command interpreter through ``subprocess.Popen``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.json"

# Supported UI locales (must match ``locales.translations.LOCALES``) and the
# cloud recognizer language used when that locale is selected. Keeping the
# mapping here lets config load/save synchronize ``settings.language`` with
# ``voice.language`` without importing the UI/locale layer.
UI_LOCALE_SPEECH_LANGUAGES: dict[str, str] = {
    "en": "en-US",
    "ar": "ar-SA",
    "fr": "fr-FR",
    "de": "de-DE",
    "es": "es-ES",
    "tr": "tr-TR",
    "ru": "ru-RU",
    "zh": "zh-CN",
}


def speech_language_for_locale(locale: str) -> str | None:
    """Return the recognizer language for a UI locale, or None if unsupported."""
    code = str(locale or "").strip().lower()
    return UI_LOCALE_SPEECH_LANGUAGES.get(code)


# Intent routing modes: "offline" is the local-only default with zero network
# calls; "online" is an explicit opt-in that may call the Gemini API.
ROUTING_MODES: tuple[str, ...] = ("offline", "online")

# Default Gemini model for online routing. Kept as a literal here so config
# loading does not import the router layer; ``core.llm_router`` exposes the
# same name and a fallback of requested models only happens on HTTP 404.
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


@dataclass(frozen=True)
class VoiceCommand:
    """One voice phrase and the safe action attached to it."""

    phrases: tuple[str, ...]
    action: str = "app"
    target: str = ""
    args: tuple[str, ...] = ()
    name: str = ""

    @property
    def display_name(self) -> str:
        return self.name or (self.phrases[0] if self.phrases else self.target or self.action)


@dataclass(frozen=True)
class AppConfig:
    """Validated application configuration."""

    commands: tuple[VoiceCommand, ...] = field(default_factory=tuple)
    camera_index: int = 0
    camera_width: int = 960
    camera_height: int = 540
    camera_fps: int = 30
    speech_language: str = "en-US"
    speech_phrase_time_limit: float = 5.0
    allow_shell_commands: bool = False
    start_in_tray: bool = False
    routing_mode: str = "offline"
    gemini_api_key: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    aliases: dict[str, str] = field(default_factory=dict)
    overrides: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    ui_language: str = "en"
    source_path: str = ""

    def __post_init__(self) -> None:
        # Only a blank/default voice.language follows the UI locale; an explicit
        # non-default speech language choice is preserved.
        if self.ui_language != "en" and self.speech_language in {"", "en-US"}:
            mapped = speech_language_for_locale(self.ui_language)
            if mapped and self.speech_language != mapped:
                object.__setattr__(self, "speech_language", mapped)
        # Normalize routing mode to the two supported values; anything else is
        # treated as the safe local default ("offline").
        mode = str(self.routing_mode or "").strip().lower()
        if mode not in ROUTING_MODES:
            mode = "offline"
        if mode != self.routing_mode:
            object.__setattr__(self, "routing_mode", mode)
        key = str(self.gemini_api_key or "").strip()
        if key != self.gemini_api_key:
            object.__setattr__(self, "gemini_api_key", key)
        model = str(self.gemini_model or "").strip() or DEFAULT_GEMINI_MODEL
        if model != self.gemini_model:
            object.__setattr__(self, "gemini_model", model)

    def with_locale(self, locale: str) -> "AppConfig":
        """Return a copy whose UI locale (and supported speech language) is set.

        When the locale has no supported recognizer mapping, the speech
        language is left untouched."""
        code = str(locale or "").strip().lower()
        speech = speech_language_for_locale(code)
        if speech is None:
            return self
        return replace(self, ui_language=code, speech_language=speech)

    def save(self, path: str | Path | None = None) -> Path:
        """Persist UI preferences into the config file.

        Only the options exposed in Settings are updated; all other keys
        (camera width/height, commands, aliases, unknown settings) are preserved
        so a hand-edited config.json is never overwritten wholesale. Missing
        ``camera.index``/``camera.fps`` keys are not added while they hold
        their default values."""
        target = (
            Path(path)
            if path is not None
            else (Path(self.source_path) if self.source_path else DEFAULT_CONFIG_PATH)
        )
        existing: dict[str, Any] = {}
        if target.exists():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError(f"Could not read {target.name}: {exc}") from exc
            if isinstance(loaded, dict):
                existing = loaded
        settings = existing.get("settings")
        if not isinstance(settings, dict):
            settings = {}
            existing["settings"] = settings
        settings["language"] = self.ui_language
        settings["allow_shell_commands"] = bool(self.allow_shell_commands)
        settings["start_in_tray"] = bool(self.start_in_tray)
        settings["routing_mode"] = self.routing_mode
        if self.gemini_api_key:
            settings["gemini_api_key"] = self.gemini_api_key
        else:
            settings.pop("gemini_api_key", None)
        if self.gemini_model and self.gemini_model != DEFAULT_GEMINI_MODEL:
            settings["gemini_model"] = self.gemini_model
        else:
            settings.pop("gemini_model", None)
        voice = existing.get("voice")
        if not isinstance(voice, dict):
            voice = {}
            existing["voice"] = voice
        voice["language"] = self.speech_language
        camera = existing.get("camera")
        if isinstance(camera, dict):
            if "index" in camera or self.camera_index != 0:
                camera["index"] = self.camera_index
            if "fps" in camera or self.camera_fps != 30:
                camera["fps"] = self.camera_fps
        elif self.camera_index != 0 or self.camera_fps != 30:
            existing["camera"] = {"index": self.camera_index, "fps": self.camera_fps}
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            raise ValueError(f"Could not write {target.name}: {exc}") from exc
        return target

    @classmethod
    def load(cls, path: str | Path | None = None) -> "AppConfig":
        """Load a config file and raise a readable error when malformed.

        All sections are optional: a missing config.json is valid and uses
        built-in web/system targets plus the automatic app index.
        """
        config_path = Path(path) if path else DEFAULT_CONFIG_PATH
        if not config_path.exists():
            return cls(source_path=str(config_path.resolve()))
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read {config_path.name}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ValueError("config.json must contain a JSON object.")
        aliases, overrides = cls._load_optional_intents(config_path.parent)
        return cls._from_mapping(
            raw,
            aliases=aliases,
            overrides=overrides,
            source_path=str(config_path.resolve()),
        )

    @staticmethod
    def _load_optional_intents(config_dir: Path) -> tuple[dict[str, str], tuple[dict[str, Any], ...]]:
        """Load optional aliases/overrides from aliases.json next to config."""
        path = config_dir / "aliases.json"
        if not path.exists():
            return {}, ()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read {path.name}: {exc}") from exc
        if not isinstance(raw, dict):
            return {}, ()
        aliases: dict[str, str] = {}
        raw_aliases = raw.get("aliases", raw)
        if isinstance(raw_aliases, dict):
            aliases = {
                str(key).strip(): str(value).strip()
                for key, value in raw_aliases.items()
                if str(key).strip() and str(value).strip() and key not in {"aliases", "overrides", "commands"}
            }
        overrides_raw = raw.get("overrides", raw.get("commands", []))
        overrides: list[dict[str, Any]] = []
        if isinstance(overrides_raw, list):
            overrides = [dict(item) for item in overrides_raw if isinstance(item, dict)]
        return aliases, tuple(overrides)

    @classmethod
    def _from_mapping(
        cls,
        raw: dict[str, Any],
        *,
        aliases: dict[str, str] | None = None,
        overrides: tuple[dict[str, Any], ...] = (),
        source_path: str = "",
    ) -> "AppConfig":
        try:
            camera = raw.get("camera", {}) or {}
            voice = raw.get("voice", {}) or {}
            settings = raw.get("settings", {}) or {}
            commands_raw = raw.get("commands", [])
            if not isinstance(commands_raw, list):
                raise ValueError("commands must be a list.")

            commands: list[VoiceCommand] = []
            for item in commands_raw:
                if not isinstance(item, dict):
                    continue
                phrases_raw = item.get("phrases", item.get("phrase", []))
                if isinstance(phrases_raw, str):
                    phrases = (phrases_raw,)
                elif isinstance(phrases_raw, list):
                    phrases = tuple(str(phrase).strip() for phrase in phrases_raw if str(phrase).strip())
                else:
                    phrases = ()
                if not phrases:
                    continue

                target = str(item.get("target", "")).strip()
                action = str(item.get("action", "app")).strip().lower() or "app"
                args_raw = item.get("args", [])
                if isinstance(args_raw, str):
                    args = (args_raw,)
                elif isinstance(args_raw, list):
                    args = tuple(str(arg) for arg in args_raw)
                else:
                    args = ()
                commands.append(
                    VoiceCommand(
                        phrases=phrases,
                        action=action,
                        target=target,
                        args=args,
                        name=str(item.get("name", "")).strip(),
                    )
                )

            inline_aliases = raw.get("aliases", {})
            merged_aliases: dict[str, str] = dict(aliases or {})
            if isinstance(inline_aliases, dict):
                merged_aliases.update(
                    {
                        str(key).strip(): str(value).strip()
                        for key, value in inline_aliases.items()
                        if str(key).strip() and str(value).strip()
                    }
                )
            inline_overrides = raw.get("overrides", [])
            merged_overrides = [*overrides]
            if isinstance(inline_overrides, list):
                merged_overrides.extend(dict(item) for item in inline_overrides if isinstance(item, dict))

            voice_language = str(voice.get("language", "en-US")).strip() or "en-US"
            ui_language = "en"
            speech_language = voice_language
            raw_locale = settings.get("language")
            if raw_locale is not None:
                code = str(raw_locale).strip().lower()
                mapped = speech_language_for_locale(code)
                if mapped is not None:
                    ui_language = code
                    # A blank/default voice.language follows the persisted UI
                    # locale; an explicit non-default speech choice is kept.
                    if voice_language in {"", "en-US"}:
                        speech_language = mapped

            return cls(
                commands=tuple(commands),
                aliases=merged_aliases,
                overrides=tuple(merged_overrides),
                camera_index=_positive_or_zero(camera.get("index", 0)),
                camera_width=max(160, _positive_or_zero(camera.get("width", 960), 960)),
                camera_height=max(120, _positive_or_zero(camera.get("height", 540), 540)),
                camera_fps=max(1, _positive_or_zero(camera.get("fps", 30), 30)),
                speech_language=speech_language,
                speech_phrase_time_limit=max(1.0, float(voice.get("phrase_time_limit", 5.0))),
                allow_shell_commands=bool(settings.get("allow_shell_commands", False)),
                start_in_tray=bool(settings.get("start_in_tray", False)),
                routing_mode=str(settings.get("routing_mode", "offline")).strip().lower() or "offline",
                gemini_api_key=str(settings.get("gemini_api_key", "") or "").strip(),
                gemini_model=str(settings.get("gemini_model", DEFAULT_GEMINI_MODEL) or "").strip()
                or DEFAULT_GEMINI_MODEL,
                ui_language=ui_language,
                source_path=source_path,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid configuration: {exc}") from exc


def _positive_or_zero(value: Any, default: int = 0) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, number)
