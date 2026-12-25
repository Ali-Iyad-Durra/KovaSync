"""Real Windows verification: discovery + browser + Start Menu app + web target."""

from __future__ import annotations

import logging
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.app_indexer import AppIndex
from core.dispatcher import Dispatcher
from core.intent_engine import IntentEngine

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def main() -> int:
    index = AppIndex.load()
    engine = IntentEngine(index.apps)
    dispatcher = Dispatcher()

    results = []

    # 1. Default browser target.
    res = engine.resolve("open my browser")
    print("resolve browser:", res.status, res.candidate.label if res.candidate else None, res.confidence)
    results.append(("default browser", res.matched))

    # 2. Web target.
    res = engine.resolve("open youtube")
    print("resolve youtube:", res.status, res.candidate.url if res.candidate else None, res.confidence)
    results.append(("youtube target", res.matched and res.candidate.url == "https://www.youtube.com"))

    # 3. Discovered Start Menu app.
    res = engine.resolve("open audacity")
    print("resolve audacity:", res.status, res.candidate.label if res.candidate else None,
          res.candidate.target if res.candidate else None, res.confidence)
    results.append(("discovered app", res.matched and "audacity" in res.candidate.target.lower()))

    # 4. System target.
    res_calc = engine.resolve("open calculator")
    print("resolve calculator:", res_calc.status, res_calc.candidate.target if res_calc.candidate else None)
    results.append(("calculator target", res_calc.matched))

    # Real launches (non-blocking).
    launch_checks = [
        ("launch youtube", engine.resolve("open youtube")),
        ("launch audacity", engine.resolve("open audacity")),
        ("launch calculator", engine.resolve("open calculator")),
    ]
    for label, resolution in launch_checks:
        result = dispatcher.execute_resolution(resolution)
        print(f"{label}: dispatched={result.dispatched} target={result.target!r} confidence={result.confidence} msg={result.message!r}")
        results.append((label, result.dispatched))

    failed = [name for name, ok in results if not ok]
    print("FAILED:", failed)

    # Best-effort cleanup of apps launched by this verification run.
    try:
        import subprocess

        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Process Audacity,CalculatorApp -ErrorAction SilentlyContinue | Stop-Process -ErrorAction SilentlyContinue"],
            capture_output=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
