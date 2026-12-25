# KovaSync — AI Coding Agent Guidelines

> **Project:** KovaSync (Codeshift Studio) — Local-first Windows voice & gesture control utility. **Purpose:** Enforce strict scope, safety, architectural discipline, and honest verification for every AI coding session.

## 1. Non-Negotiable Rules

1. **Owner Approval Only:** Implement **only** the task or phase explicitly approved by the user. Never treat audit findings, `project.md`, or future roadmap items as permission to edit code.
2. **One Scope Per Turn:** Finish the approved change, report results, and **STOP** for review.
3. **No Feature Creep:** No speculative helpers, unrelated refactors, UI redesigns, or file renames unless explicitly requested.
4. **No Invented Architecture:** If a module mentioned in this file, a spec, or a roadmap does not exist in the repository, inspect the project first and **do not** create it automatically unless the explicitly approved task requires it.
5. **Honesty Gate:** Never claim success if a test failed, was skipped, or was not run. Never delete or weaken tests to make them pass.

## 2. Pre-Flight Inspection (Before Any Edit)

1. Read `AGENT_GUIDELINES.md` and `README.md` (and `RULES.md` / `core.md` only if present — do not fabricate them).
2. Inspect the exact target files and their related tests.
3. Check `git status` / `git diff` (if Git is available) so existing user edits are never overwritten.
4. Identify the **smallest possible set of files** required for the task.

## 3. Architecture & Resource Isolation

Respect the current module boundaries; reuse existing utilities before creating new abstractions:

* `core/intent_engine.py`: Multilingual parsing, normalization, aliases, confidence scoring, candidates.
* `core/app_indexer.py`: Start Menu / registry / folder discovery and `data/app_index.json` cache.
* `core/targets.py`: Built-in web, app, system, and `ms-settings:` targets.
* `core/system_controller.py`: Native Win32 (`ctypes`/`winreg`) shell surfaces, virtual desktops, window actions, power.
* `core/dispatcher.py`: Low-level policy gate, guarded launching, graceful `WM_CLOSE` -> `taskkill`, protected-process checks.
* `modes/voice_mode.py`: Non-blocking microphone worker only.
* `modes/hand_mode.py`: Camera/OpenCV worker only (keep lazy import & clean release).
* `ui/`: PySide6 views, Dynamic Island, tray lifecycle, and 8-locale RTL UI.

**Strict Isolation:**

* Never run OpenCV camera capture outside Hand Mode or microphone capture outside Voice Mode.
* Never block the UI thread with scanning, I/O, or long-running calls.
* Never introduce unnecessary polling or heavy animated blur/shadow effects on `ui/dynamic_island.py`.

## 4. Windows Safety & Security

* **Protected Processes:** Never remove or weaken `PROTECTED_PROCESSES` (`explorer.exe`, `csrss.exe`, `winlogon.exe`, `svchost.exe`, `lsass`, `kovasync.exe`, `python.exe`, etc.).
* **Graceful First:** Always prefer `WM_CLOSE` before `taskkill`. Force termination (`force=True` / `/F`) must stay an explicit path.
* **Confirmation Gate:** Destructive operations (shutdown, restart, hibernate, sign-out, delete, overwrite, print, force-kill) require explicit confirmation (`confirm="CONFIRM"` or equivalent user step) — never auto-execute from unverified voice or AI output.
* **No Raw AI Shell Execution:** Shell commands stay opt-in (`allow_shell_commands=false` by default) and strictly allowlisted.
* **No Auto-Elevation:** Do not request Administrator privileges or bypass Windows UIPI/access restrictions; report `access_denied` cleanly.
* **Platform Guards:** Return structured `unsupported_platform` off Windows instead of crashing.

## 5. Localization & Design Discipline

* Preserve all **8 locales** (`en`, `ar`, `fr`, `de`, `es`, `tr`, `ru`, `zh`) with **exact key parity**.
* Preserve full **Arabic RTL** layout and natural, terse copy (no robotic filler or hard-coded UI strings).
* Maintain the restrained dark desktop identity (flat hierarchy, hairline dividers, muted accent — no neon glow or generic AI-dashboard clutter).

## 6. Dependencies & Compatibility

* Prefer Python stdlib and Win32 `ctypes`/`winreg` over new packages.
* Do not add a dependency to `requirements.txt` without user approval and justification.
* Keep optional packages (`psutil`, `pywin32`) gracefully optional with working fallbacks.
* Keep config changes backward-compatible and avoid hard-coded machine paths or secrets.

## 7. Git & File Hygiene

* Never run destructive Git commands (`reset --hard`, broad `checkout`/`restore`, forced cleanups).
* Prefer targeted edits over rewriting entire files.
* Never commit, push, package, or publish unless explicitly requested.

## 8. Quality Bar & Testing Integrity

* **Passing Tests Are Not Enough:** Do not treat passing tests as sufficient proof on their own; always review the actual code carefully and verify that the feature behaves as intended.
* **Never Sacrifice Quality for Tests:** Do not alter correct behavior, weaken assertions, or disable a feature just to make tests pass.

## 9. Mandatory Workflow (Every Task)

1. **Inspect:** Confirm current behavior and root cause from real code.
2. **Plan:** List root cause, exact files to touch, risks, and safety checks.
3. **Implement:** Make minimal, focused edits strictly inside approved scope.
4. **Verify:** Run:
   * Focused unit tests for the changed behavior
   * `python -m unittest discover -s tests -p "test_*.py"` (offscreen)
   * `python -m compileall -q core modes ui locales tests main.py`
   * `python tests/ui_smoke.py` (when UI/locales/island are touched)
5. **Report & Stop:** Summarize root cause, files changed, exact test commands & results, known limitations, and optional follow-ups clearly marked **not implemented**. Then wait for owner approval.

---

## Standing Rule

**When uncertain, do not guess and do not expand scope. Inspect, explain the uncertainty, and ask the owner.**