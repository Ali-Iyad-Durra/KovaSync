"""Optional online intent router (Gemini) for Kova Sync.

Offline mode is the default and performs **zero** network calls. When the user
explicitly selects ``routing_mode = "online"`` *and* provides a Gemini API key,
:class:`GeminiRouter` asks Gemini to classify a spoken phrase into a strict JSON
object, either a single action::

{"action": "open|close|search|browser_action|shortcut", "target": "...", "query": "..."}

or a multi-step plan with a short natural reply::

{"steps": [{"action": "...", "target": "...", "query": "..."}], "reply": "..."}

The response is validated against the allowed action set; any missing key,
invalid key, model/quota error, timeout, SSL/DNS/network error, invalid JSON
or validation failure returns a failed :class:`RouteResult` with a concise
non-sensitive error code so the caller can fall back to the local engine and
show a terse reason. The API key and full query URL are never logged or exposed.

The HTTP transport uses the Python standard library (``urllib.request`` +
``json``) with proxy support from ``HTTPS_PROXY``/``HTTP_PROXY``. If ``certifi``
is installed (e.g. bundled in the PyInstaller build) its CA bundle is used;
otherwise the stdlib default SSL context is used. No new dependency is required.
"""

from __future__ import annotations

from dataclasses import dataclass
import http.client
import json
import os
import re
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping, Sequence

# Gemini REST endpoint. ``gemini-2.0-flash`` was shut down (June 2026) and
# ``gemini-2.5-flash`` follows in December 2026, so the default is the current
# low-cost text model on the same v1beta endpoint.
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_ENDPOINT = f"{GEMINI_API_BASE}/{DEFAULT_GEMINI_MODEL}:generateContent"
# Clean fallback list tried only when the active model returns HTTP 404
# (model_not_found), e.g. a retired/renamed or mistyped configured model.
FALLBACK_GEMINI_MODELS: tuple[str, ...] = ("gemini-2.5-flash", "gemini-2.0-flash")
DEFAULT_TIMEOUT_S = 6.0

_OPENER_LOCK = threading.Lock()
_OPENER_CACHE: dict[tuple, object] = {}


def _ssl_context() -> ssl.SSLContext | None:
    """Build a verifying SSL context, preferring certifi's CA bundle when present.

    PyInstaller ``--onedir`` on Windows can ship without a discoverable system
    CA store, so ``certifi`` (if installed) gives a valid bundle. Falls back to
    the stdlib default context when certifi is unavailable.
    """
    try:
        import certifi  # type: ignore

        cafile = certifi.where()
        if cafile and os.path.exists(cafile):
            return ssl.create_default_context(cafile=cafile)
    except Exception:
        pass
    try:
        return ssl.create_default_context()
    except Exception:  # pragma: no cover - extremely defensive
        return None


def _env_proxy_signature() -> tuple:
    vars_ = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy")
    return tuple(os.environ.get(name, "") for name in vars_)


def _build_opener() -> object:
    """Opener that honors ``HTTPS_PROXY``/``HTTP_PROXY`` env vars and a CA bundle."""
    signature = _env_proxy_signature()
    with _OPENER_LOCK:
        cached = _OPENER_CACHE.get(signature)
        if cached is not None:
            return cached
        handlers: list[object] = [urllib.request.ProxyHandler()]
        context = _ssl_context()
        if context is not None:
            handlers.append(urllib.request.HTTPSHandler(context=context))
        opener = urllib.request.build_opener(*handlers)
        _OPENER_CACHE.clear()
        _OPENER_CACHE[signature] = opener
        return opener


def _open_request(request: urllib.request.Request, timeout: float):
    """Perform the request via the proxy/CA-aware opener (patchable in tests)."""
    return _build_opener().open(request, timeout=timeout)  # type: ignore[attr-defined]


# Non-sensitive failure taxonomy surfaced to the user (Settings + Dynamic Island).
ERROR_REASONS: tuple[str, ...] = (
    "missing_key",
    "invalid_key",
    "model_not_found",
    "quota_exceeded",
    "timeout",
    "ssl_error",
    "dns_or_network_error",
    "network_error",
    "invalid_json",
    "invalid_action",
    "unverified",
)


def classify_http_status(status: int) -> str:
    """Map an HTTP status code to a concise, non-sensitive error code."""
    code = int(status or 0)
    if code in {400, 401, 403}:
        return "invalid_key"
    if code == 404:
        return "model_not_found"
    if code == 429:
        return "quota_exceeded"
    if code == 408 or code == 504:
        return "timeout"
    return "network_error"


def endpoint_for_model(model: str = DEFAULT_GEMINI_MODEL) -> str:
    """Build the generateContent URL for ``model`` on the active API version."""
    name = str(model or "").strip().strip("/") or DEFAULT_GEMINI_MODEL
    if name.startswith("models/"):
        name = name[len("models/") :]
    return f"{GEMINI_API_BASE}/{name}:generateContent"


def classify_url_error(reason: object) -> str:
    """Classify a ``URLError.reason`` into timeout/ssl/dns-or-network."""
    text = str(reason or "").casefold()
    if isinstance(reason, TimeoutError) or "timed out" in text or "timeout" in text:
        return "timeout"
    if isinstance(reason, ssl.SSLError) or "ssl" in text or "certificate" in text or "cert verify" in text:
        return "ssl_error"
    if isinstance(reason, OSError):
        return "dns_or_network_error"
    return "dns_or_network_error"

# Only these actions may be returned by the online router. Destructive/system
# actions (shell, power, force-kill) are intentionally excluded so online
# output can never bypass the local safety gates. ``browser_action`` and
# ``shortcut`` are restricted to the non-destructive allowlist below.
ALLOWED_ACTIONS: frozenset[str] = frozenset(
    {"open", "close", "search", "browser_action", "shortcut"}
)

# Plan-step actions accepted inside an online ``{"steps": [...]}`` plan. This
# is the strict allowlist: no shell/exec/power/force-kill can ever be planned.
PLAN_ACTIONS: frozenset[str] = frozenset(
    {"open", "close", "focus", "window", "search", "shortcut", "reply"}
)

# Window sub-actions accepted for a ``window`` plan step (non-destructive).
PLAN_WINDOW_ACTIONS: frozenset[str] = frozenset({"minimize", "maximize", "restore", "focus"})

# Strictly allowlisted, non-destructive shortcuts the online router may pick.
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

# Upper bound on plan steps so one utterance can never fan out into a long
# chain of desktop actions.
MAX_PLAN_STEPS = 6


@dataclass(frozen=True)
class PlanStep:
    """One validated step of an online multi-step plan."""

    action: str
    target: str = ""
    query: str = ""


@dataclass(frozen=True)
class RouteResult:
    """Outcome of one online routing attempt."""

    ok: bool
    action: str = ""
    target: str = ""
    query: str = ""
    error_code: str = ""
    detail: str = ""
    # The model that actually answered successfully; when it differs from the
    # configured/active model a fallback was used after a 404.
    model: str = ""
    # Multi-step plan (empty for a single-action reply).
    steps: tuple[PlanStep, ...] = ()
    # Short natural-language reply for conversational / non-actionable input.
    reply: str = ""

    @property
    def is_plan(self) -> bool:
        return bool(self.steps)


@dataclass(frozen=True)
class RouterStatus:
    """Live connection/routing state for the Dynamic Island badge.

    ``state`` is one of:
    - ``"offline"``: routing_mode is offline (local only);
    - ``"online"``: online mode AND Gemini verified by a real successful
      response or an explicit test ping;
    - ``"fallback"``: online mode requested but the last attempt fell back to
      local; ``reason`` holds the failure code (missing_key, timeout,
      auth_error, invalid_json, network_error, invalid_action, ...).
    A non-empty API key alone never marks ``online``.
    """

    state: str = "offline"
    reason: str = ""

    @property
    def label_state(self) -> str:
        return self.state


class GeminiRouter:
    """Strict-JSON intent router backed by the Gemini generateContent API."""

    def __init__(
        self,
        api_key: str = "",
        *,
        model: str = DEFAULT_GEMINI_MODEL,
        endpoint: str = "",
        timeout_s: float = DEFAULT_TIMEOUT_S,
        opener: Callable[..., object] | None = None,
    ) -> None:
        self._api_key = str(api_key or "").strip()
        # An explicit ``endpoint`` (tests/callers) is used verbatim; otherwise
        # the URL is derived from the active Gemini model.
        self._custom_endpoint = str(endpoint or "").strip() if endpoint else ""
        endpoint_model = self._model_from_endpoint(self._custom_endpoint)
        if endpoint_model:
            self._model = _normalize_model(endpoint_model)
        else:
            self._model = _normalize_model(model)
        self._timeout_s = float(timeout_s)
        self._opener = opener
        # Verified online state is only set by a real successful response or
        # an explicit ping(); never by a non-empty key string.
        self._verified = False
        self._last_error = ""
        self._last_model = ""

    @property
    def has_key(self) -> bool:
        return bool(self._api_key)

    @property
    def verified(self) -> bool:
        return self._verified

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def model(self) -> str:
        """The configured/active Gemini model name."""
        return self._model

    @property
    def last_model(self) -> str:
        """Model that last succeeded (may differ after a 404 fallback)."""
        return self._last_model

    def set_model(self, model: str) -> None:
        """Override the active model; changing it invalidates verification."""
        value = _normalize_model(model)
        if value != self._model:
            self._verified = False
            self._last_error = ""
            self._last_model = ""
        self._model = value

    def _candidate_models(self, *, include_fallbacks: bool) -> list[str]:
        """Active model first, then the clean fallback list (deduplicated)."""
        models = [self._model]
        if include_fallbacks:
            models.extend(FALLBACK_GEMINI_MODELS)
        return _unique(models)

    def _endpoint_for(self, model: str) -> str:
        if self._custom_endpoint:
            return self._custom_endpoint
        return endpoint_for_model(model)

    @staticmethod
    def _model_from_endpoint(endpoint: str) -> str:
        """Extract the model id from ``.../models/<id>:generateContent``."""
        value = str(endpoint or "").strip()
        marker = "/models/"
        if marker not in value:
            return ""
        rest = value.split(marker, 1)[1]
        for separator in (":", "?"):
            rest = rest.split(separator, 1)[0]
        return rest

    def set_api_key(self, api_key: str) -> None:
        new_key = str(api_key or "").strip()
        if new_key != self._api_key:
            # A changed/cleared key invalidates any previous verification.
            self._verified = False
            self._last_error = ""
        self._api_key = new_key

    def status(self, routing_mode: str = "online") -> RouterStatus:
        """Return the live badge status for the given routing mode."""
        mode = str(routing_mode or "offline").strip().lower()
        if mode != "online":
            return RouterStatus("offline", "")
        if self._verified:
            return RouterStatus("online", "")
        if self._last_error:
            return RouterStatus("fallback", self._last_error)
        return RouterStatus("fallback", "unverified")

    def ping(self) -> RouteResult:
        """Lightweight explicit connection test (``Test connection``).

        Sends a minimal request and updates verification state. Never raises
        and never exposes the API key.
        """
        result = self._route("open notepad", include_fallbacks=True)
        if result.ok:
            self._verified = True
            self._last_error = ""
        else:
            self._verified = False
            self._last_error = result.error_code or "network_error"
        return result

    def route(
        self,
        phrase: str,
        *,
        context: Mapping[str, Any] | None = None,
        history: Sequence[Mapping[str, str]] | None = None,
    ) -> RouteResult:
        """Route ``phrase`` via Gemini. Never raises; failures are structured.

        ``context`` may carry live desktop context (foreground window + visible
        windows) collected by the intent engine / UI so commands like "close
        this" or "open new tab" resolve accurately. ``history`` is the short
        rolling session memory (recent user utterances + executed actions); it
        is only ever passed in Online mode.
        """
        return self._route(
            str(phrase or "").strip(),
            include_fallbacks=False,
            context=context,
            history=history,
        )

    def _route(
        self,
        text: str,
        *,
        include_fallbacks: bool,
        context: Mapping[str, Any] | None = None,
        history: Sequence[Mapping[str, str]] | None = None,
    ) -> RouteResult:
        if not text:
            return RouteResult(False, error_code="empty_phrase", detail="empty phrase")
        if not self._api_key:
            self._verified = False
            self._last_error = "missing_key"
            return RouteResult(False, error_code="missing_key", detail="no Gemini API key configured")

        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": self._build_prompt(text, context=context, history=history)}],
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
            },
        }
        body = json.dumps(payload).encode("utf-8")
        # The API key travels in the header (never in the URL, error details or
        # logs). Current Gemini 3+ models reject deprecated sampling parameters
        # such as ``temperature``, so none is sent.
        headers = {"Content-Type": "application/json", "x-goog-api-key": self._api_key}

        models = self._candidate_models(include_fallbacks=include_fallbacks)
        last_result = RouteResult(False, error_code="network_error", detail="network error")
        for index, model in enumerate(models):
            result, status = self._attempt(model, body, headers)
            last_result = result
            if result.ok:
                self._verified = True
                self._last_error = ""
                self._last_model = model
                return RouteResult(
                    True,
                    action=result.action,
                    target=result.target,
                    query=result.query,
                    model=model,
                    steps=result.steps,
                    reply=result.reply,
                )
            self._verified = False
            self._last_error = result.error_code or "network_error"
            self._last_model = ""
            # Only a 404 (model_not_found) walks the fallback list; every other
            # failure (bad key, quota, timeout, network, invalid JSON) stops.
            if status != 404 or index + 1 >= len(models):
                if status == 404:
                    detail = f"HTTP {status}"
                    if len(models) > 1:
                        detail = f"{detail} ({', '.join(models)})"
                    return RouteResult(
                        False, error_code="model_not_found", detail=self._sanitize(detail)
                    )
                return result
        return last_result

    def _attempt(self, model: str, body: bytes, headers: dict[str, str]) -> tuple[RouteResult, int]:
        """POST one generateContent request for ``model``; never raises."""
        url = self._endpoint_for(model)
        status = 0
        try:
            request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            opener = self._opener
            if opener is None:
                response = _open_request(request, self._timeout_s)
            else:
                response = opener(request, timeout=self._timeout_s)  # type: ignore[call-arg]
            with response as opened:  # type: ignore[union-attr]
                raw = opened.read().decode("utf-8", errors="replace")
        except TimeoutError:
            return RouteResult(False, error_code="timeout", detail="request timed out"), status
        except urllib.error.HTTPError as exc:
            status = int(getattr(exc, "code", 0) or 0)
            code = classify_http_status(status)
            return RouteResult(False, error_code=code, detail=f"HTTP {status}"), status
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            code = classify_url_error(reason)
            return RouteResult(False, error_code=code, detail=self._sanitize(code)), status
        except ssl.SSLError as exc:
            return (
                RouteResult(False, error_code="ssl_error", detail=self._sanitize(f"ssl: {type(exc).__name__}")),
                status,
            )
        except (http.client.HTTPException, OSError) as exc:
            code = "timeout" if isinstance(exc, TimeoutError) else "dns_or_network_error"
            return RouteResult(False, error_code=code, detail=self._sanitize(type(exc).__name__)), status
        except Exception as exc:  # pragma: no cover - defensive
            return RouteResult(False, error_code="network_error", detail=self._sanitize(type(exc).__name__)), status

        result = self._parse_response(raw)
        if not result.ok:
            result = RouteResult(False, error_code=result.error_code, detail=self._sanitize(result.detail))
        return result, status

    def _sanitize(self, text: str) -> str:
        """Never leak the API key (or a keyed URL) into error details/logs."""
        value = str(text or "")
        if self._api_key:
            value = value.replace(self._api_key, "***")
            encoded = urllib.parse.quote(self._api_key, safe="")
            if encoded != self._api_key:
                value = value.replace(encoded, "***")
        return value[:300]

    @staticmethod
    def _context_summary(context: Mapping[str, Any] | None) -> str:
        """Format live desktop context as a concise, bounded prompt section."""
        if not isinstance(context, Mapping) or not context:
            return ""
        foreground = context.get("foreground")
        windows = context.get("windows")
        lines: list[str] = []
        if isinstance(foreground, Mapping):
            title = _clean_context_text(foreground.get("title"), 120)
            process = _clean_context_text(foreground.get("process"), 80)
            if title or process:
                lines.append(f"Foreground window: {title or '?'} (process: {process or 'unknown'})")
        if isinstance(windows, (list, tuple)):
            items: list[str] = []
            seen: set[str] = set()
            for entry in windows:
                if not isinstance(entry, Mapping):
                    continue
                title = _clean_context_text(entry.get("title"), 80)
                process = _clean_context_text(entry.get("process"), 60)
                if not title and not process:
                    continue
                line = f"{title or '?'} [{process or '?'}]"
                key = line.casefold()
                if key in seen:
                    continue
                seen.add(key)
                items.append(line)
                if len(items) >= 10:
                    break
            if items:
                lines.append("Visible windows: " + "; ".join(items))
        if not lines:
            return ""
        return "Desktop context (read-only): " + " | ".join(lines)

    @staticmethod
    def _history_summary(history: Sequence[Mapping[str, str]] | None) -> str:
        """Format the rolling session memory as a bounded prompt section."""
        if not history:
            return ""
        lines: list[str] = []
        try:
            entries = list(history)[-6:]
        except TypeError:
            return ""
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            user = _clean_context_text(entry.get("user"), 120)
            action = _clean_context_text(entry.get("action"), 40)
            target = _clean_context_text(entry.get("target"), 80)
            outcome = _clean_context_text(entry.get("result"), 60)
            if not user and not action:
                continue
            action_part = " ".join(part for part in (action, target) if part) or "none"
            line = f"- user: {user or '?'} -> action: {action_part}"
            if outcome:
                line += f" ({outcome})"
            lines.append(line)
        if not lines:
            return ""
        return "Recent session (oldest first): " + " | ".join(lines)

    @classmethod
    def _build_prompt(
        cls,
        phrase: str,
        *,
        context: Mapping[str, Any] | None = None,
        history: Sequence[Mapping[str, str]] | None = None,
    ) -> str:
        context_text = cls._context_summary(context)
        context_block = f" {context_text}." if context_text else ""
        history_text = cls._history_summary(history)
        history_block = f" {history_text}." if history_text else ""
        return (
            "You are the intent planner for a Windows desktop assistant. Reply with ONE JSON object only, "
            "no markdown, using this exact shape: "
            '{"steps": [{"action": "...", "target": "...", "query": "..."}], "reply": "short natural response"}. '
            "Allowed step actions ONLY: open, close, focus, window, search, shortcut, reply. "
            "- open: launch an app, website or Windows setting (target = app/site/setting name). "
            "- close: close an app or window gracefully (target = app/window name). "
            "- focus: bring an existing open window to the foreground (target = window/app name). "
            "- window: change a window; target is 'minimize|maximize|restore|focus:<window name>' (omit name for the active window). "
            "- search: web-search (query = what to search for). "
            "- shortcut: send one allowlisted non-destructive key chord; target is one of "
            "new_tab, close_tab, refresh, refresh_hard, reopen_closed_tab, reload, back, forward. "
            "- reply: no desktop action; put a concise helpful answer in reply. "
            "Put multiple steps in order when the user asks for several things (for example "
            "'open chrome and open a new tab' -> open chrome, focus chrome, shortcut new_tab). "
            "Use the desktop context and recent session to resolve pronouns like 'it', 'this', 'another tab' "
            "or 'switch back to it' to concrete targets. "
            "For conversational questions or anything non-actionable, return steps=[] and a short reply. "
            "Never invent shell commands, force-kills, power actions or destructive operations."
            f"{context_block}{history_block} Command: {phrase!r}"
        )

    @staticmethod
    def _parse_response(raw: str) -> RouteResult:
        """Parse a Gemini generateContent response into a validated RouteResult."""
        try:
            outer = json.loads(raw)
        except (TypeError, ValueError):
            return RouteResult(False, error_code="invalid_json", detail="response body is not JSON")

        try:
            text = outer["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError):
            return RouteResult(False, error_code="invalid_json", detail="unexpected Gemini response shape")

        data = _extract_json_object(str(text))
        if data is None:
            return RouteResult(False, error_code="invalid_json", detail="model output is not a JSON object")

        reply = _clean_reply(data.get("reply", ""))

        # Multi-step plan shape: {"steps": [...], "reply": "..."}
        if "steps" in data:
            return _parse_plan(data, reply)

        action = str(data.get("action", "")).strip().lower()
        target = str(data.get("target", "") or "").strip()
        query = str(data.get("query", "") or "").strip()
        if action not in ALLOWED_ACTIONS:
            return RouteResult(False, error_code="invalid_action", detail=f"action not allowed: {action!r}")
        if action in {"browser_action", "shortcut"}:
            target = _normalize_shortcut(target or query)
            if target not in ALLOWED_SHORTCUTS:
                return RouteResult(
                    False,
                    error_code="invalid_action",
                    detail=f"shortcut not allowed: {target!r}",
                )
            return RouteResult(True, action=action, target=target, query=query, reply=reply)
        if not target and not query:
            return RouteResult(False, error_code="invalid_json", detail="missing target/query")
        return RouteResult(True, action=action, target=target, query=query, reply=reply)


def _clean_reply(value: object) -> str:
    """Single-line, bounded natural reply text from the model."""
    text = " ".join(str(value or "").split())
    return text[:240]


def _parse_plan(data: Mapping[str, Any], reply: str) -> RouteResult:
    """Validate a ``{"steps": [...]}`` plan strictly against the allowlist."""
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list):
        return RouteResult(False, error_code="invalid_json", detail="steps must be a list")
    if len(raw_steps) > MAX_PLAN_STEPS:
        return RouteResult(False, error_code="invalid_action", detail="too many plan steps")
    steps: list[PlanStep] = []
    for entry in raw_steps:
        if not isinstance(entry, Mapping):
            return RouteResult(False, error_code="invalid_json", detail="plan step is not an object")
        action = str(entry.get("action", "") or "").strip().lower()
        target = str(entry.get("target", "") or "").strip()
        query = str(entry.get("query", "") or "").strip()
        if action not in PLAN_ACTIONS:
            return RouteResult(False, error_code="invalid_action", detail=f"action not allowed: {action!r}")
        if action == "shortcut":
            target = _normalize_shortcut(target or query)
            if target not in ALLOWED_SHORTCUTS:
                return RouteResult(
                    False, error_code="invalid_action", detail=f"shortcut not allowed: {target!r}"
                )
            steps.append(PlanStep(action=action, target=target, query=query))
            continue
        if action == "window":
            sub, _, name = target.partition(":")
            sub = _normalize_shortcut(sub)
            if sub not in PLAN_WINDOW_ACTIONS:
                return RouteResult(
                    False, error_code="invalid_action", detail=f"window action not allowed: {sub!r}"
                )
            steps.append(PlanStep(action=action, target=f"{sub}:{name.strip()}" if name.strip() else sub, query=query))
            continue
        if action == "reply":
            steps.append(PlanStep(action=action, target=target, query=query))
            continue
        if action == "search":
            if not (query or target):
                return RouteResult(False, error_code="invalid_json", detail="missing search query")
            steps.append(PlanStep(action=action, target=target, query=query))
            continue
        if not target:
            return RouteResult(False, error_code="invalid_json", detail=f"missing target for {action}")
        steps.append(PlanStep(action=action, target=target, query=query))
    if not steps and not reply:
        return RouteResult(False, error_code="invalid_json", detail="empty plan")
    return RouteResult(True, reply=reply, steps=tuple(steps))


def _clean_context_text(value: object, limit: int) -> str:
    """Single-line, bounded window title/process text for the prompt."""
    text = " ".join(str(value or "").split())
    return text[:limit]


def _normalize_shortcut(value: str) -> str:
    """Normalize a model-supplied shortcut name to snake_case."""
    text = str(value or "").strip().lower()
    text = re.sub(r"[\s\-]+", "_", text)
    return text.strip("_")


def _normalize_shortcut_name(value: str) -> str:
    return _normalize_shortcut(value)


def _normalize_model(model: str) -> str:
    """Trim a model name; blank/missing values use the default model."""
    name = str(model or "").strip().strip("/")
    if name.startswith("models/"):
        name = name[len("models/") :]
    return name or DEFAULT_GEMINI_MODEL


def _unique(models: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for model in models:
        if model and model not in seen:
            seen.add(model)
            result.append(model)
    return result


def _extract_json_object(text: str) -> dict | None:
    """Extract the first JSON object from a model reply (tolerates code fences)."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
        cleaned = cleaned.strip()
    try:
        value = json.loads(cleaned)
    except ValueError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            value = json.loads(cleaned[start : end + 1])
        except ValueError:
            return None
    if isinstance(value, dict):
        return value
    return None
