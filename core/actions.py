"""Compatibility facade for the older action-dispatcher API.

New code should use ``core.intent_engine.IntentEngine`` plus
``core.dispatcher.Dispatcher``. This module keeps ``normalize_phrase``,
``is_url``, ``ActionError``, and ``ActionDispatcher`` importable for existing
callers and tests.
"""

from __future__ import annotations

from core.intent_engine import normalize_phrase, normalize_text
from core.targets import is_url


class ActionError(RuntimeError):
    """Raised when a matched voice command cannot be started safely."""


__all__ = ["ActionDispatcher", "ActionError", "normalize_phrase", "is_url"]


def __getattr__(name: str):
    if name in {"ActionDispatcher", "DispatchResult", "DispatchError"}:
        from core import dispatcher

        mapping = {
            "ActionDispatcher": dispatcher.ActionDispatcher,
            "DispatchResult": dispatcher.DispatchResult,
            "DispatchError": dispatcher.DispatchError,
        }
        return mapping[name]
    raise AttributeError(name)
