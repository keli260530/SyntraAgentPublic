# Third-Party Notices & Open-Source Attributions

Syntra uses or optionally integrates the following third-party open-source projects and libraries. All rights belong to their respective authors and copyright holders.

---

## 1. Optional Recommended MCP Integration
### Chrome DevTools MCP (`ChromeDevTools/chrome-devtools-mcp`)
- **Repository**: https://github.com/ChromeDevTools/chrome-devtools-mcp
- **License**: Apache License 2.0
- **Copyright**: Copyright Google LLC / Chrome DevTools Authors
- **Usage**: Optional MCP server (`npx -y chrome-devtools-mcp@latest`) for browser DevTools debugging, DOM/layout inspection, network/console tracing, and Core Web Vitals profiling.

### PyMuPDF (`pymupdf`) — optional, user-installed, **not bundled**
- **Repository**: https://github.com/pymupdf/PyMuPDF
- **License**: GNU AGPL v3.0 or Artifex Commercial License (dual licensed)
- **Copyright**: Copyright Artifex Software, Inc.
- **Usage**: Optional renderer for the Safe Preview feature (`core/safe_preview.py`, `core/safe_preview_worker.py`). Syntra does **not** ship, download or install PyMuPDF; it is not listed in `requirements.txt` and is excluded from the installer. Users who want Safe Preview install it themselves (`python -m pip install pymupdf`) and are responsible for complying with its license.

---

## 2. Core Runtime Libraries (`requirements.txt` & Security Modules)
| Package | Purpose in Syntra | License |
| :--- | :--- | :--- |
| **PySide6-Essentials** / **shiboken6** (Qt for Python 6, incl. Qt 6 libraries) | Desktop GUI framework (`desktop_app.py`, `ui/`) | LGPL-3.0 (see §2a) |
| **windows-capture** | Zero-flicker Windows Graphics Capture (`core/wgc_capture.py`) | MIT |
| **cryptography** | Ed25519 signature verification & AES-256-GCM DLC encryption | Apache-2.0 / BSD-3-Clause |
| **FastAPI** / **Uvicorn** | Local & backend HTTP API server | MIT / BSD-3-Clause |
| **Pydantic** | Structured schema & config validation | MIT |
| **httpx** / **websockets** | Async HTTP & WebSocket transport | BSD-3-Clause / BSD-3-Clause |
| **Pillow** / **NumPy** | Image processing & screen frame conversion | HPND / BSD-3-Clause |
| **psutil** | Cross-platform process & system inspection | BSD-3-Clause |
| **pywin32** | Windows Win32 API & shortcut resolution | PSF |
| **pynput** | Input monitoring & human-like automation | LGPL-3.0 (see §2a) |
| **certifi** | Mozilla CA certificate bundle (via httpx / requests) | MPL-2.0 |
| **CPython 3.11 runtime** (bundled by the installer, incl. OpenSSL 3, libffi, SQLite, zlib, bzip2, xz, expat) | Embedded Python interpreter | PSF-2.0 (OpenSSL: Apache-2.0) |
| **BeautifulSoup4** | HTML parsing for web content extraction | MIT |
| **PyYAML** | YAML frontmatter parsing | MIT |
| **python-pptx** (+ lxml, XlsxWriter) | PowerPoint deck generation (`core/pptx_writer.py`) | MIT (lxml: BSD-3-Clause; XlsxWriter: BSD-2-Clause) |

### 2a. LGPL-3.0 components — your rights
The Windows installer ships these LGPL-3.0 libraries **unmodified**, as separate, dynamically loaded files:

| Component | Version | Location after install | Corresponding source |
| :--- | :--- | :--- | :--- |
| Qt 6 libraries (`Qt6*.dll`, `plugins\`) | 6.12.1 | `runtime\Lib\site-packages\PySide6\` | https://download.qt.io/official_releases/qt/ (Qt 6.12.1) · https://code.qt.io/cgit/qt/ |
| PySide6 / shiboken6 | 6.12.1 | `runtime\Lib\site-packages\PySide6\`, `...\shiboken6\` | https://download.qt.io/official_releases/QtForPython/ · https://code.qt.io/cgit/pyside/pyside-setup.git/ (tag `v6.12.1`) |
| pynput | 1.8.1 | `runtime\Lib\site-packages\pynput\` (Python source) | https://github.com/moses-palmer/pynput (tag `v1.8.1`) |

- The full license texts are included in `licenses\LGPL-3.0.txt` and `licenses\GPL-3.0.txt` (LGPL-3.0 is a set of additional permissions on top of GPL-3.0).
- You may replace or modify these libraries (for example, install a different PySide6 / Qt build into `runtime\Lib\site-packages`) and run Syntra with your modified version. Syntra does not encrypt, merge, statically link or signature-lock these files, and its terms do not restrict reverse engineering for debugging such modifications.
- On request we will also provide a copy of the exact corresponding source code for at least three years from distribution; open an issue at the project repository.
- Syntra's own code (MIT) and its separately distributed closed-source DLC only *use* these libraries through their public Python APIs.

### Website Fonts (`website/`, loaded from Google Fonts only after cookie consent)
| Font | Purpose | License |
| :--- | :--- | :--- |
| **Space Grotesk** | Headings & UI text | SIL Open Font License 1.1 |
| **Noto Sans TC** | Traditional Chinese body text | SIL Open Font License 1.1 |
| **JetBrains Mono** | Code & monospace text | SIL Open Font License 1.1 |

---

## 3. Architectural References
- **Pathways Single-Controller Asynchronous DAG Orchestration** (`PathwaysOrchestrator` in `core/task_orchestrator.py`): Inspired by Google's Pathways single-controller architecture concepts (https://developers.googleblog.com/en/what-is-pathways-single-controller-training-for-large-models/).
- **Light/dark theme palette** (`ui/theme.py`): the light-theme color mapping uses hex values from the Tailwind CSS default color palette (slate, sky, blue, green, amber, red, violet scales). Tailwind CSS is © Tailwind Labs, Inc., MIT License (https://github.com/tailwindlabs/tailwindcss/blob/main/LICENSE). Only color values are used; no Tailwind code is bundled. Semantic-token approach (surface / text / accent roles, WCAG AA 4.5:1 text contrast) follows general design-system practice; no third-party files were copied.

---

## Apache License 2.0 Summary Notice
For components licensed under the Apache License, Version 2.0 (including `chrome-devtools-mcp` and `cryptography`):

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.

---

## Trademarks & Provider Icons
The model-provider icons in `assets/model_icons/` (e.g. Anthropic Claude, OpenAI, Google Gemini, xAI Grok, Meta Llama, NVIDIA, Alibaba Qwen, DeepSeek) and the "Sign in with Google" button are trademarks of their respective owners. They are shown only to identify which provider a model comes from; Syntra is not affiliated with, endorsed by, or sponsored by these companies. These icons are **not** covered by Syntra's MIT license.

The Gmail, Google Drive, Google Calendar, Google Docs and Google Sheets icons in `assets/google_icons/` are unmodified product icons published by Google. Gmail, Google Drive, Google Calendar, Google Docs and Google Sheets are trademarks of Google LLC. They are used only next to the product name, to show which Google service a button opens. Syntra is not affiliated with, endorsed by, or sponsored by Google.

Fonts: Syntra does not bundle any font files; it uses fonts already installed in Windows.

---

## Proprietary / Closed-Source DLC Notice
The core Syntra Agent repository is open-sourced under the MIT License (see `LICENSE`).
Separate official paid/encrypted DLC modules (including advanced security/antivirus/CDR/kernel-driver modules and specialized coding/architect DLCs) are **closed-source, proprietary software** distributed separately and governed by their own commercial license terms; they are excluded from the MIT open-source repository.

## Tabler Icons（齒輪圖示路徑）

- 用在：`ui/shell_v2.py` 的「settings」圖示（只取一個圖示的 SVG 路徑）
- 來源：https://github.com/tabler/tabler-icons
- 授權：MIT License — Copyright (c) 2020-2024 Paweł Kuna。允許商用與閉源使用，需保留此授權聲明。
