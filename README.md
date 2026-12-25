# KovaSync
Privacy-first Windows desktop agent with offline phonetic routing, context-aware shortcuts, and opt-in Gemini planning.
<div align="center">
  <!-- ضع رابط أو مسار الصورة هنا -->
  <img src="assets/KovaSync.png" alt="KovaSync Banner" width="400" />

  # KovaSync

  **Local-first Windows desktop voice & gesture assistant — private and fast offline by default, with optional Gemini multi-step planning.**
</div>

<h1 align="center">KovaSync</h1>

<p align="center">
  <img src="https://readme-typing-svg.demolab.com?font=Fira+Code&weight=600&size=20&pause=1100&color=38BDF8&center=true&vCenter=true&width=640&lines=Offline-First.+Online+Opt-In.;Voice+%26+Gesture+Desktop+Assistant;Live+Window+Context+%7C+Gemini+Multi-Step+Agent;CodeShift+Studio+%E2%80%94+KovaSync" alt="Typing SVG" />
</p>

<p align="center">
  A local-first Windows desktop voice & gesture assistant built with Python and PyQt under CodeShift Studio — fast and private offline by default, with optional Gemini multi-step planning and live desktop context.
</p>

<p align="center">
  <a href="#-key-features">Features</a> ·
  <a href="#-getting-started">Getting Started</a> ·
  <a href="#-project-structure">Structure</a> ·
  <a href="#-system-info">System Info</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/release-v1.0-111827?style=flat-square" alt="Release" />
  <img src="https://img.shields.io/badge/stack-Python%20%7C%20PyQt%20%7C%20Win32-1f2937?style=flat-square" alt="Tech Stack" />
  <img src="https://img.shields.io/badge/mode-Offline--First-1e293b?style=flat-square" alt="Mode" />
  <br />
  <img src="https://img.shields.io/badge/studio-CodeShift%20Studio-0078D4?style=flat-square" alt="Studio" />
  <img src="https://img.shields.io/badge/ai-Gemini%20API%20(Opt--In)-0ea5e9?style=flat-square" alt="AI" />
</p>

<p align="center">
  <!-- ضع مسار أو رابط صورة/بانر KovaSync هنا -->
  <img src="assets/banner.png" width="100%" style="max-height: 460px; object-fit: cover; border-radius: 10px;" alt="KovaSync Preview" />
</p>

---

## ✨ Key Features

- 🎙️ **Offline-First Routing Engine:** Zero network calls by default using local rules, aliases, and live window matching — with an explicit `offline` / `online` switch in Settings.
- 🧠 **Opt-In Gemini Multi-Step Agent:** When Online mode is enabled, Gemini receives live desktop context (active foreground window + open windows) and short-term session memory to execute multi-step plans and concise replies.
- 🪟 **Live Window & Phonetic Matching:** Enumerates visible top-level Windows processes (title, process name, PID) with Arabic/Latin phonetic matching so natural phrasing resolves to real open windows.
- ⌨️ **Focus-Before-Shortcut Safety:** Allowlisted, non-destructive shortcuts (`new_tab` → `Ctrl+T`, `close_tab` → `Ctrl+W`, `refresh` → `Ctrl+R`) automatically focus a matching window first instead of falling back to random searches.
- 🛡️ **Strict Guardrails (`PROTECTED_PROCESSES`):** Graceful `WM_CLOSE` window management only — no blind force-kills or arbitrary shell execution. Clearly surfaces `permission_denied` / `admin required` on elevated windows (UIPI).
- 🏝️ **Dynamic Island & Multi-Locale UI:** Compact floating pill showing live status (`Offline · Local`, `Online · Gemini`, or fallback reason) and full parity across 8 locales.
- 📦 **Portable `--onedir` Build:** Packaged cleanly with PyInstaller into `dist\KovaSync\KovaSync.exe` for quick sharing and standalone testing.

---

| Component | Status |
| :--- | :--- |
| **Offline Intent Engine** | ![Offline](https://geps.dev/progress/100?label=Ready&color=0078D4) |
| **Gemini Agent & Context** | ![Gemini](https://geps.dev/progress/95?label=Active&color=0ea5e9) |
| **Safety & UI Smoke Tests** | ![Tests](https://geps.dev/progress/100?label=Passing&color=38bdf8) |

---

## 🚀 Getting Started

### Option 1: Portable Build (`dist\KovaSync`)
1. Download or extract the `KovaSync` folder from the release archive.
2. Keep `KovaSync.exe` alongside its bundled dependencies in the same folder.
3. Run `KovaSync.exe`.

### Option 2: Run / Build from Source

```bash
git clone [https://github.com/Ali-Iyad-Durra/KovaSync.git](https://github.com/Ali-Iyad-Durra/KovaSync.git)
cd KovaSync
python -m pip install -r requirements.txt
python main.py
```

To rebuild the portable `--onedir` executable:

```bash
python -m PyInstaller --noconfirm --clean KovaSync.spec
```

---

## 🛠️ Tech Stack

- **Core:** Python 3, Win32 API (`ctypes` / window enumeration), stdlib `urllib` & `json`
- **UI:** PyQt Dynamic Island overlay & multi-locale Settings page (8 locales)
- **AI Integration:** Google Gemini API (opt-in `online` routing with automatic local fallback)
- **Packaging:** PyInstaller (`--onedir`, `--windowed`)

---

## 📁 Project Structure

```text
KovaSync/
├── main.py                  # Application entry point
├── core/                    # Config, IntentEngine, GeminiRouter, Dispatcher, SystemController
├── ui/                      # Dynamic Island, SettingsPage & MainWindow
├── locales/                 # 8-language translations with full key parity
├── tests/                   # Unit tests (llm_routing, dynamic_island) & ui_smoke.py
├── assets/                  # App icon (.ico / .png) & preview banner
└── README.md
```

---

## 💻 System Info

```ansi
[2;36m        ╭─────────────────╮        [0m  [1;36mAli@CodeShift-KovaSync[0m
[2;36m        │   ∿∿  KovaSync  │        [0m  -----------------------
[2;36m        ╰─────────────────╯        [0m  [1;34mApp:[0m KovaSync v1.0
[2;36m                                   [0m  [1;34mMode:[0m Offline-First / Online Opt-In
[2;36m        [OK] Local Index           [0m  [1;34mEngine:[0m IntentEngine + GeminiRouter
[2;36m        [OK] Safe WM_CLOSE         [0m  [1;34mUI:[0m PyQt Dynamic Island (8 Locales)
[2;36m        [OK] PyInstaller Build     [0m  [1;34mSecurity:[0m PROTECTED_PROCESSES Locked
```

---

## 👨‍💻 Author

Developed by **Ali Iyad Durra** — **CodeShift Studio**

- GitHub: [@Ali-Iyad-Durra](https://github.com/Ali-Iyad-Durra)
- LinkedIn: [ali-durra](https://www.linkedin.com/in/ali-durra)

---

> “Offline by default, smart when you opt in — and it still refuses to kill `explorer.exe`.” 😄
