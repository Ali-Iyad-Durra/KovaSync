# KovaSync
Privacy-first Windows desktop agent with offline phonetic routing, context-aware shortcuts, and opt-in Gemini planning.
<div align="center">
  <!-- ضع رابط أو مسار الصورة هنا -->
  <img src="assets/kovasync-icon.png" alt="KovaSync Banner" width="160" />

  # KovaSync

  **Local-first Windows desktop voice & gesture assistant — private and fast offline by default, with optional Gemini multi-step planning.**
</div>

```text
> kovasync --mode offline
[OK] Local index ready • Live window matching active • Zero network calls

> kovasync --mode online --context live
[OK] Gemini connected • Short-term session memory ON • Protected processes locked
```

---

## Highlights & Key Features

* **Offline-First by Default**
  * Works with zero network calls using local rules, aliases, and live window matching.
  * Keeps API keys local (never logged) and lets you switch between `offline` and `online` explicitly.
* **Live Window & Phonetic Matching**
  * Enumerates visible top-level windows (title, process name, PID) instead of relying solely on hardcoded app lists.
  * Supports Arabic/Latin phonetic script folding so natural phrasing (like «التاسك مانجر») can match real windows.
* **Opt-In Gemini Online Agent**
  * Injects live desktop context (active foreground window + open windows) only when `online` mode is active.
  * Supports short-term rolling session context, multi-step plans, allowlisted shortcuts (`new_tab`, `close_tab`, `refresh`), and concise replies.
* **Safety & Privilege Guardrails**
  * Enforces immutable `PROTECTED_PROCESSES` and graceful `WM_CLOSE` behavior instead of blind force-kills.
  * Surfaces explicit privilege feedback (`permission_denied` / `island_requires_admin`) when Windows blocks closing elevated windows (such as Task Manager under UIPI).
* **Dynamic Island & Multi-Locale UI**
  * Compact status pill showing listening state, routing source (`Offline · Local`, `Online · Gemini`, or fallback notes), and clear failure reasons across 8 locales.
* **Portable `--onedir` Packaging**
  * Built with PyInstaller into `dist\KovaSync\KovaSync.exe` for straightforward distribution and testing.

---

## Download & Installation

### Option 1: Portable Build (`dist\KovaSync`)
1. Download or copy the `KovaSync` folder from `dist\KovaSync\` (or a GitHub Release archive).
2. Keep `KovaSync.exe` alongside its bundled dependencies in the same folder.
3. Run `KovaSync.exe`.

### Option 2: Run / Build from Source
```bash
git clone <your-repo-url> KovaSync
cd KovaSync
python -m pip install -r requirements.txt
python main.py
```

To rebuild the portable package:
```bash
python -m PyInstaller --noconfirm --clean KovaSync.spec
```

---

## Quick Usage & Pro Moves

* **Start Offline, Upgrade When Needed:** Open **Settings**, keep **Intent routing** on `offline` for zero-network control, or switch to `online` and add your Gemini API key.
* **Verify the Connection Before Blaming Prompts:** Use **Test connection** in Settings and watch the Dynamic Island badge so you immediately know whether a command used `Gemini` or fell back to `Local`.
* **Context-Aware Browser Chords:** With a browser active (or planned), phrases like `open new tab` map to allowlisted non-destructive shortcuts (`Ctrl+T`) instead of falling back to web searches.
* **Respect Elevation Boundaries:** If an elevated window rejects `WM_CLOSE`, KovaSync reports the admin requirement clearly rather than escalating into destructive kills.

---

## Privacy Note

When **Online** mode is enabled, active/visible window titles and process names may be sent to Gemini for routing context. Switch back to **Offline** whenever you want strict local-only operation, and avoid committing `config.json` if it contains an API key.
