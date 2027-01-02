# Syntra · Windows 多代理研發協作與本機安全工作台 / Multi-Agent Windows Workspace

<p align="center">
  <strong><a href="#繁體中文">🇹🇼 繁體中文介紹</a></strong> ·
  <strong><a href="#english">🇺🇸 English Documentation</a></strong>
</p>

<p align="center">
  <a href="https://syntraagent.keli260530.workers.dev/">官方網站 Website</a> ·
  <a href="https://syntraagent.keli260530.workers.dev/download.html">下載與 SHA-256 Downloads</a> ·
  <a href="https://syntraagent.keli260530.workers.dev/#hardware-advisor">硬體模型評估 Hardware Advisor</a> ·
  <a href="https://syntraagent.keli260530.workers.dev/#mcp-hub">推薦開源 MCP Hub</a> ·
  <a href="https://syntraagent.keli260530.workers.dev/#skill-hub">推薦開源 Skill Hub</a>
</p>

---

<a id="繁體中文"></a>

## 🇹🇼 繁體中文介紹

**Syntra** 是一套以 **MIT License** 開源的 Windows 10 / 11 (x64) 桌面多代理協作與研發輔助工作台，結合多代理畫布、不搶焦點背景監督、Windows UI Automation、本機隔離沙箱，以及開放的 **MCP Server** 與 **`SKILL.md`** 技能生態。

> **BYOM / BYOK（自帶模型與金鑰）**：本倉庫僅提供開源桌面主程式與工具鏈，**不包含任何 AI 模型權重、推論引擎或 API Key**。可搭配本機 [Ollama](https://ollama.com/) 100% 離線執行，或自行於「API Key 接入管理」填入 Gemini / OpenAI / Anthropic / DeepSeek / OpenRouter 等相容端點（以 Windows DPAPI 本機加密儲存，錯誤回報由你決定是否開啟）。
>
> **授權邊界**：主程式核心採 **MIT License** 開源（詳見 [`LICENSE`](./LICENSE) 與 [`THIRD_PARTY_NOTICES.md`](./THIRD_PARTY_NOTICES.md)）。官方獨立選配之進階安全防護套件（如 Security Shield DLC）屬閉源商業授權，不包含於本公開倉庫。

### ✨ 核心功能與架構

1. **多模型智慧路由與本機離線推論**（`core/api_manager.py`, `core/model_router.py`, `core/llm_client.py`）
   - 支援本機 Ollama 自動掃描與 OpenAI / Anthropic 相容端點，具備串流輸出、原生 Tool Calling 與節點健康度冷卻備援。
   - 不確定電腦適合哪款本機模型？可直接前往官網 [本機硬體規格評估](https://syntraagent.keli260530.workers.dev/#hardware-advisor)。
2. **多代理協作畫布與背景研發監督**（`core/agent_team.py`, `core/supervisor.py`）
   - 支援主／子代理平行派工與自由縮放畫布；背景透過 Win32 `PrintWindow` 檢查開發視窗並以無視窗模式執行測試，連續卡關自動熔斷並通知。
3. **零閃爍擷取、UI Automation 與免打擾保護**（`core/wgc_capture.py`, `core/accessibility_engine.py`, `core/context_guard.py`）
   - 優先使用 `Windows.Graphics.Capture` 搭配 UIA 控件樹精準操作；自動感測全螢幕遊戲、影音播放與鍵鼠輸入狀態，絕不搶焦點打斷工作。
4. **透明可控的本機安全防線**（`core/security_guard.py`, `core/sandbox_executor.py`, `core/command_policy.py`）
   - 高風險指令與交易付款操作強制攔截審批（支援桌面與 Discord PIN 碼核准），截圖前自動塗黑密碼管理器與網銀視窗。
   - 內建 Windows Job Object 資源隔離沙箱（記憶體／子行程上限＋環境變數脫敏）與全域緊急中止熱鍵 `Ctrl + Alt + Q`。
   - 免費內建檔案清洗（CDR，`core/cdr_engine.py`）：把 Office 巨集、PDF 腳本等危險內容拿掉，另存一份乾淨的檔案，原檔不會被改動；不能安全處理的檔案會直接拒絕。
5. **開放 MCP 與 `SKILL.md` 技能生態**（`core/mcp_client.py`, `core/mcp_skill_manager.py`）
   - 原生相容標準 MCP Server（`Documents\Syntra\data\mcp_servers.json`）與漸進式載入 `SKILL.md`（`Documents\Syntra\skills\`）。
   - 前往官網 [推薦 MCP 專區](https://syntraagent.keli260530.workers.dev/#mcp-hub) 與 [推薦 Skill 專區](https://syntraagent.keli260530.workers.dev/#skill-hub)，依 GitHub 星數與本機硬體相容度一鍵匯出 PowerShell 安裝腳本。

### 🧩 哪些是內建、哪些是 DLC

安裝 Syntra 只會裝主程式。**DLC 都不會預先安裝**，需要時才自己下載，再到「設定 → 可選配專業模組」啟用。

| 項目 | 類型 | 費用 | 怎麼取得 |
|---|---|---|---|
| 主程式（多代理、文書、桌面操作、MCP、基本安全防護） | 內建，MIT 開源 | 免費 | 安裝就有 |
| 語音輸入與即時通話 | 內建，MIT 開源 | 免費（使用你自己的模型金鑰） | 程式已包含，正式版推出前預設關閉 |
| 辨識語言包（14 種語言） | 選用資料，不是模型 | 免費 | 見下方說明，安裝版**尚未開放下載** |
| 學術文獻與引用管家 | DLC | 免費 | 需要時下載，**尚未開放下載** |
| 個人財務與記帳管家 | DLC | 免費 | 需要時下載，**尚未開放下載** |
| 健康與習慣打卡教練 | DLC | 免費 | 需要時下載，**尚未開放下載** |
| Security Shield 進階安全防護 | DLC，閉源 | 付費，一次買斷 | [官方 DLC 頁](https://syntraagent.keli260530.workers.dev/dlc-official.html) |
| Guardian 行為式防毒 | DLC，閉源 | 與 Security Shield 共用授權 | 需要時下載，**尚未開放下載** |

**辨識語言包怎麼裝**：打開「設定 → 語音對話 → 下載辨識語言包（免費）」，勾選你說的語言（可以一次選好幾種），再按「安裝選取的語言」，只裝需要的就好，不用重新啟動。不裝也能使用語音，裝了比較不會聽錯 AI 和軟體名稱。用 `git clone` 取得原始碼的人，檔案已經在 `speech_packs/`，按同一個按鈕就會直接安裝。

### 🚀 快速安裝與啟動

- **方式 1（推薦，免安裝 Python）**：前往 [GitHub Releases](https://github.com/keli260530/SyntraAgentPublic/releases) 或 [官方下載頁](https://syntraagent.keli260530.workers.dev/download.html) 下載 `Syntra_Setup.exe`，核對 SHA-256 後雙擊安裝。
- **方式 2（原始碼一鍵部署）**：
  ```powershell
  git clone https://github.com/keli260530/SyntraAgentPublic.git
  cd SyntraAgentPublic
  # 雙擊「Install_Syntra.exe」或「Install_Syntra.bat」，或手動執行：
  pip install -r requirements.txt
  python desktop_app.py
  ```
- **靜默常駐系統列**：`python desktop_app.py --tray`
- **無介面背景服務（Headless CLI）**：`python syntra_headless.py serve`

---

<a id="english"></a>

## 🇺🇸 English Documentation

**Syntra** is a local-first, **MIT-licensed** Windows 10 / 11 (x64) multi-agent desktop workspace built for developers and power users. It combines a multi-agent collaboration canvas, non-intrusive background IDE supervision, Windows UI Automation, local sandbox isolation, and open **MCP Server** & **`SKILL.md`** extensibility.

> **BYOM / BYOK (Bring Your Own Model & Keys)**: This repository ships only the open-source desktop application and toolchain—**no bundled AI model weights, inference engines, or API keys**. Run 100% offline with local [Ollama](https://ollama.com/), or connect your own Gemini / OpenAI / Anthropic / DeepSeek / OpenRouter compatible endpoints (stored locally via Windows DPAPI encryption; you decide whether to send error reports).
>
> **License Boundary**: The core Syntra application is open-sourced under the [MIT License](./LICENSE) (see [`THIRD_PARTY_NOTICES.md`](./THIRD_PARTY_NOTICES.md)). Optional first-party commercial extensions (such as the Security Shield DLC) are distributed separately under proprietary licenses and are excluded from this public repository.

### ✨ Key Features & Architecture

1. **Multi-Provider Model Routing & Offline Local LLMs** (`core/api_manager.py`, `core/model_router.py`, `core/llm_client.py`)
   - Auto-discovers local Ollama instances and supports OpenAI / Anthropic compatible APIs with streaming responses, native tool calling, and automatic health-aware fallback routing.
   - Check which local Ollama models fit your PC using the [Local Hardware & Model Advisor](https://syntraagent.keli260530.workers.dev/#hardware-advisor).
2. **Multi-Agent Canvas & Background IDE Supervision** (`core/agent_team.py`, `core/supervisor.py`)
   - Dispatch parallel tasks across multiple agents on a zoomable canvas; inspect IDE windows in the background via Win32 `PrintWindow` and run silent test verification with automatic circuit-breaker alerts after repeated failures.
3. **Zero-Flicker Capture, UI Automation & Do-Not-Disturb Guard** (`core/wgc_capture.py`, `core/accessibility_engine.py`, `core/context_guard.py`)
   - Uses `Windows.Graphics.Capture` and native Windows UI Automation (`IUIAutomation`) for reliable control interaction, while automatically yielding focus whenever you are gaming, watching fullscreen video, or actively typing.
4. **Transparent Local Security & Sandboxed Execution** (`core/security_guard.py`, `core/sandbox_executor.py`, `core/command_policy.py`)
   - Blocks high-risk commands and financial/checkout actions behind explicit approval gates (desktop & Discord PIN verification) and automatically masks password managers and banking windows before capture.
   - Executes untrusted scripts inside a Windows Job Object resource sandbox (memory/process caps + environment secret scrubbing) with a global emergency kill switch (`Ctrl + Alt + Q`).
   - Free built-in file cleaning (CDR, `core/cdr_engine.py`): removes Office macros, PDF scripts and other active content and saves a clean copy without changing the original; files that cannot be handled safely are refused.
5. **Open MCP & `SKILL.md` Ecosystem** (`core/mcp_client.py`, `core/mcp_skill_manager.py`)
   - Natively supports standard MCP Servers (`Documents\Syntra\data\mcp_servers.json`) and progressive-disclosure `SKILL.md` packages (`Documents\Syntra\skills\`).
   - Browse the [Recommended Open-Source MCP Hub](https://syntraagent.keli260530.workers.dev/#mcp-hub) and [Recommended Open-Source Skill Hub](https://syntraagent.keli260530.workers.dev/#skill-hub) with GitHub star rankings, hardware compatibility checks, and one-click PowerShell setup scripts.

### 🧩 What Is Built In and What Is a DLC

The installer contains only the main application. **No DLC is preinstalled**: download one when you need it, then enable it under Settings → optional modules.

| Item | Type | Price | How to get it |
|---|---|---|---|
| Main application (multi-agent, documents, desktop control, MCP, basic protection) | Built in, MIT | Free | Included |
| Voice input and live calls | Built in, MIT | Free (uses your own model keys) | Included, off by default until the formal release |
| Speech recognition packs (14 languages) | Optional data, not a model | Free | See below; **not yet downloadable in the installed version** |
| Academic research and citations | DLC | Free | On demand, **not available for download yet** |
| Personal finance and bookkeeping | DLC | Free | On demand, **not available for download yet** |
| Health and habit coach | DLC | Free | On demand, **not available for download yet** |
| Security Shield | DLC, closed source | Paid, one-time | [Official DLC page](https://syntraagent.keli260530.workers.dev/dlc-official.html) |
| Guardian behavioral antimalware | DLC, closed source | Shares the Security Shield license | On demand, **not available for download yet** |

**Installing a speech recognition pack**: open Settings → voice section → download speech recognition packs, then choose the free download next to the language you speak. One pack is enough and no restart is needed. Voice works without a pack; a pack reduces misheard AI and app names. If you cloned the source, the files are already in `speech_packs/` and the same button installs them directly.

### 🚀 Quick Start

- **Option 1 — Windows One-Click Installer (Recommended, No Python Required)**:
  Download `Syntra_Setup.exe` from [GitHub Releases](https://github.com/keli260530/SyntraAgentPublic/releases) or the [Official Download Page](https://syntraagent.keli260530.workers.dev/download.html), optionally verify the official SHA-256 checksum, and run the installer.
- **Option 2 — Run from Source**:
  ```powershell
  git clone https://github.com/keli260530/SyntraAgentPublic.git
  cd SyntraAgentPublic
  # Double-click "Install_Syntra.exe" or "Install_Syntra.bat", or install manually:
  pip install -r requirements.txt
  python desktop_app.py
  ```
- **System Tray Mode**: `python desktop_app.py --tray`
- **Headless CLI Server**: `python syntra_headless.py serve`
