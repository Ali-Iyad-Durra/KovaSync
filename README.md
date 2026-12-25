# Kova Sync

A luxury dark desktop control utility by **Codeshift Studio**. Speak naturally
("open youtube", "open notepad", "open my browser") and Kova Sync figures out
which app, site, or system target you mean — no per-app `config.json` setup.

## How it works

1. **App discovery** — `core/app_indexer.py` scans Start Menu `.lnk`/`.url`
   shortcuts, registry App Paths / installed software, and common install
   folders, resolving real executables and arguments. Results are cached in
   `data/app_index.json` and can be refreshed from **Rescan Apps** in Voice
   Tracking.
2. **Built-in targets** — `core/targets.py` ships web targets (`youtube`,
   `github`, `chatgpt`, `google`, `gmail`, `maps`, ...), system targets
   (default browser, File Explorer, Calculator, Settings, Notepad, Paint,
   Terminal, Task Manager, Control Panel), and Windows shell surfaces
   (`Start Menu`, `Taskbar`, `Desktop`, `Task View`, `Quick Settings`,
   `Notifications`, `Virtual Desktop`, `Lock Screen`, plus Display/Sound/
   Network/Wi-Fi/Bluetooth/Power settings pages) out of the box, with English
   and Arabic aliases.
3. **Intent parsing** — `core/intent_engine.py` normalizes speech (case,
   punctuation, fillers like "please"/"my", multilingual verbs such as
   `open`/`launch`/`start`/`افتح`/`شغّل`/`ouvrir`/`öffne`/`abrir`/`aç`/`открой`),
   extracts `(action, target)`, and fuzzy-matches with confidence scores.
4. **Execution** — `core/dispatcher.py` launches URLs via the default browser,
   resolves executables through absolute path, `PATH`, and Windows App Paths,
   opens `.lnk`/`.url`/settings targets safely, opens Windows shell surfaces
   via `core/system_controller.py` (shell URIs and `user32` key chords through
   `ctypes`), and uses non-blocking `subprocess.Popen` for executables. The
   system controller also handles virtual desktops, window management, and
   power actions (destructive power actions require explicit confirmation). Closing
   an app prefers a graceful window message (`WM_CLOSE`) before falling back
   to `taskkill`; protected system processes remain blocked. Failures log the
   exact exception, resolved target, and confidence to the console/log and the UI.

High-confidence matches execute immediately. Ambiguous or weak matches show
up to three clickable candidates in the Voice Tracking panel.

## Features

- Dark, rounded PySide6 landing page with **Hand Tracking** and **Voice
  Tracking** cards, hover elevation/glow, and **Codeshift Studio** footer.
- Language switcher: English (default), Arabic (full RTL), French, German,
  Spanish, Turkish, Russian, Chinese.
- System tray: restore, pause/resume, switch modes, back home, exit. Closing
  hides to tray and pauses active hardware.
- Strict resource isolation: OpenCV camera only in Hand Tracking; microphone
  only in Voice Tracking, on a background thread that stops promptly.
- Modular gesture hook in `modes/hand_mode.py` for the next phase.

## Project layout

```text
KovaSync/
├── main.py
├── config.json              # optional settings + empty legacy commands
├── aliases.json             # optional nicknames/overrides
├── requirements.txt
├── core/
│   ├── app_indexer.py       # Windows Start Menu/registry app discovery + cache
│   ├── targets.py           # built-in web and system targets
│   ├── intent_engine.py     # normalization, parsing, fuzzy resolution
│   ├── dispatcher.py        # safe Windows execution + logging
│   ├── system_controller.py # native Windows controls (surfaces, windows, power)
│   ├── config.py            # config + optional aliases/overrides
│   └── actions.py           # compatibility facade for old imports
├── locales/translations.py  # 8 locales with key parity
├── modes/hand_mode.py       # camera capture + gesture pipeline hook
├── modes/voice_mode.py      # non-blocking mic + recognition
├── ui/                      # landing, hand, voice, components, icons, tray
├── data/app_index.json      # generated app cache
└── tests/                   # unit + offscreen UI tests
```

## Run

```powershell
python -m pip install -r requirements.txt
python main.py
```

## Voice examples

- `open youtube`, `open github`, `open chatgpt`, `open google`
- `open my browser`
- `open notepad`, `open calculator`, `open settings`, `open file explorer`
- `open start menu`, `open taskbar`, `open task view`, `open quick settings`,
  `open notifications`, `open virtual desktop`, `show desktop`, `open lock screen`
- `open display settings`, `open sound settings`, `open network settings`,
  `open wifi`, `open bluetooth`, `open power`
- Arabic: `افتح قائمة ابدأ`, `افتح شريط المهام`, `افتح الإشعارات`,
  `أغلق مدير المهام`
- `close task manager` / `close task manager window` (graceful window close)
- `open <any installed Start Menu app>`
- `search for best coffee in istanbul`
- `please open my music` (with the optional alias in `aliases.json`)

### Optional aliases / overrides

`aliases.json` (and `aliases` / `overrides` in `config.json`) are optional.
Use them for custom nicknames, scripts, or disambiguation:

```json
{
  "aliases": { "my music": "youtube" },
  "overrides": [
    {
      "name": "Open Project Folder",
      "phrases": ["open project folder"],
      "action": "app",
      "target": "explorer.exe",
      "args": ["C:\\Projects"]
    }
  ]
}
```

Shell actions remain opt-in via `"allow_shell_commands": true` in
`config.json` and are restricted to a small safe allowlist.

## Adding gesture controls

Implement `GesturePipeline.process(frame)` in `modes/hand_mode.py` (returns a
`GestureEvent | None`), pass it to `CameraWorker(config, gesture_pipeline=...)`,
and plug launch logic into `on_gesture(event)`. No UI view needs to change.
