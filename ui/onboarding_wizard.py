# -*- coding: utf-8 -*-
"""
Syntra 互動式首次上手引導精靈（完整 5 語系：zh_TW / zh_CN / en / ja / ko）

設計原則：
1. 第一眼即可即時切換軟體支援的全部 5 種語言，連動全域 i18n。
2. API 連接直接串接官網已寫好的 9 大 API 教學與地端模型指南，不重複造輪子，並提供一鍵跳轉 API 設定頁。
3. 清楚呈現 Syntra 核心能力、安全護欄（不打擾遊戲/看片、聊天與付款強制確認）與 DLC 按需動態載入架構。
4. 最後提供 3 個無害的一鍵示範任務，讓使用者 60 秒內看到 Agent 實際運作。
5. 每頁皆包 QScrollArea 並自動依螢幕尺寸限制高度，杜絕小螢幕爆框。
"""
import re
import webbrowser
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QStackedWidget,
    QVBoxLayout, QWidget
)

from core.i18n import SUPPORTED_LANGUAGES, i18n
from ui.font_scaler import apply_scale_to_widget_tree, current_app_scale

GUIDE_API_URL = "https://syntraagent.keli260530.workers.dev/guide#api-providers"
GUIDE_OLLAMA_URL = "https://syntraagent.keli260530.workers.dev/guide"
HARDWARE_ADVISOR_URL = "https://syntraagent.keli260530.workers.dev/hardware"


ONBOARDING_TEXTS: Dict[str, Dict[str, Any]] = {
    "zh_TW": {
        "window_title": "歡迎使用 Syntra 星樞 · 新手快速引導",
        "menu_action": "🚀 新手引導與功能介紹",
        "step_indicator": "步驟 {cur} / {total}",
        "btn_prev": "← 上一步",
        "btn_next": "下一步 →",
        "btn_skip": "略過引導",
        "btn_finish": "開始使用 Syntra",
        "s1_badge": "WELCOME · 快速認識",
        "s1_title": "歡迎來到 Syntra 星樞",
        "s1_sub": "你的 Windows 本機智能 Agent：不只會聊天，還能讀寫本機檔案、操控桌面軟體、自由切換 9 大雲端 API 或離線地端模型。",
        "s1_lang_label": "選擇介面語言（即時生效）",
        "s1_tip": "提示：語言隨時可在左下「設定 → 常規與語言」更改；這份引導也能從左下「更多 → 說明」重新打開。",
        "s2_badge": "STEP 2 · 連接 AI 大腦",
        "s2_title": "30 秒接通你的 AI 模型",
        "s2_sub": "Syntra 採 BYOK（自備金鑰）與地端混合架構，不綁死單一廠商。官網已整理好免費與付費 9 大 API 申請步驟與地端 Ollama 教學：",
        "s2_status_ok": "✅ 已偵測到可用的 API 設定（{count} 組），你可以直接下一步，或隨時擴充備援模型。",
        "s2_status_empty": "⚠️ 尚未設定 API Key：建議先點下方「開啟官網 API 連接教學」拿一組免費金鑰（如 Google AI Studio / Groq），或安裝地端 Ollama。",
        "s2_btn_api_guide": "📖 開啟官網 9 大 API 連接教學",
        "s2_btn_ollama_guide": "💻 開啟地端 Ollama 模型教學",
        "s2_btn_hw_advisor": "⚡ 電腦硬體與地端模型推薦",
        "s2_btn_open_settings": "🔑 立即打開 API Key 設定頁",
        "s3_badge": "STEP 3 · 核心能力與安全邊界",
        "s3_title": "Syntra 跟一般網頁 AI 哪裡不同？",
        "s3_sub": "強大的本機能力，搭配預設開啟的多層安全護欄，讓你放心把重複工作交給它：",
        "s3_cards": [
            ("🖥️ 本機優先・動態自學軟體", "可讀取本機資料夾、文件、瀏覽器與已安裝軟體；遇到沒學過的軟體會先徵求同意再建立操作地圖，絕不亂點。"),
            ("🛡️ 不打擾與高風險確認", "偵測到你在打遊戲或看影片會自動暫停讓出滑鼠鍵盤；凡涉及聊天發訊、下單結帳或刪檔，都會先彈窗請你確認。"),
            ("🧩 模組化 DLC 與 MCP 擴充", "核心主程式保持輕量快速；進階資安防毒哨兵等模組採 DLC 按需動態載入，未啟用零負擔。"),
        ],
        "tour_badge": "STEP 4 · 認識新介面",
        "tour_title": "東西都在哪裡？",
        "tour_sub": "介面分成左側功能列、上方代理卡片和中間的對話。幾個最常用的位置：",
        "tour_cards": [
            ("☰ 左側圖示列", "對話、檔案、自動化、監看、連接、安全；再點一次就收起。左下「更多」有設定、API 金鑰、勿擾和說明。"),
            ("⌨️ Ctrl+K 找任何功能", "忘記功能在哪就按 Ctrl+K 打字搜尋，設定和工具都找得到。"),
            ("🔀 聚焦・並排・畫布・總覽", "頂端切換檢視。並排在 3 個以上代理時變成輪播：左右拖、點兩側或 Ctrl+Shift+←／→ 換頁。"),
            ("🔎 搜尋對話", "左側對話上方的搜尋框，標題和內容都找得到；多個關鍵字用空白隔開。"),
            ("🎨 代理顏色", "黃色執行中、紅色出錯或額度用完、藍色等你回覆、綠色待命或完成。"),
            ("🔄 自動更新", "開機後會檢查新版本，在背景下載好才問你要不要更新；可在「設定 → 常規與語言」關掉自動下載。"),
        ],
        "s4_badge": "STEP 5 · 立即體驗",
        "s4_title": "點一下，讓 Syntra 幫你跑第一個任務",
        "s4_sub": "選一個無害的示範指令，精靈會自動關閉並在主畫面開始執行（或直接點右下角進入主畫面）：",
        "s4_demos": [
            ("📂 整理桌面概覽", "幫我掃描桌面目前有哪些檔案與資料夾，按類型分類整理成一份清單（不要移動或刪除任何檔案）。"),
            ("🔍 檢視系統與工具狀態", "幫我檢查這台電腦的 CPU、記憶體與顯卡基本資訊，簡短總結給我。"),
            ("🌐 查今日重點新聞", "幫我搜尋今天的台灣與國際科技頭條新聞，整理成 5 點精簡摘要並附上來源連結。"),
        ],
    },
    "zh_CN": {
        "window_title": "欢迎使用 Syntra 星枢 · 新手快速引导",
        "menu_action": "🚀 新手引导与功能介绍",
        "step_indicator": "步骤 {cur} / {total}",
        "btn_prev": "← 上一步",
        "btn_next": "下一步 →",
        "btn_skip": "跳过引导",
        "btn_finish": "开始使用 Syntra",
        "s1_badge": "WELCOME · 快速认识",
        "s1_title": "欢迎来到 Syntra 星枢",
        "s1_sub": "你的 Windows 本地智能 Agent：不仅能对话，还能读写本地文件、操控桌面软件，并自由切换 9 大云端 API 或离线本地模型。",
        "s1_lang_label": "选择界面语言（即时生效）",
        "s1_tip": "提示：语言随时可在左下「设置 → 常规与语言」更改；本引导也能从左下「更多 → 帮助」重新打开。",
        "s2_badge": "STEP 2 · 连接 AI 大脑",
        "s2_title": "30 秒接通你的 AI 模型",
        "s2_sub": "Syntra 采用 BYOK（自带密钥）与本地混合架构，不锁定单一厂商。官网已整理好 9 大 API 申请步骤与本地 Ollama 教程：",
        "s2_status_ok": "✅ 已检测到可用的 API 配置（{count} 组），你可以直接进入下一步，或随时添加备用模型。",
        "s2_status_empty": "⚠️ 尚未配置 API Key：建议先点击下方「打开官网 API 连接教程」获取免费密钥（如 Google AI Studio / Groq），或安装本地 Ollama。",
        "s2_btn_api_guide": "📖 打开官网 9 大 API 连接教程",
        "s2_btn_ollama_guide": "💻 打开本地 Ollama 模型教程",
        "s2_btn_hw_advisor": "⚡ 电脑硬件与本地模型推荐",
        "s2_btn_open_settings": "🔑 立即打开 API Key 设置页",
        "s3_badge": "STEP 3 · 核心能力与安全边界",
        "s3_title": "Syntra 与普通网页 AI 有何不同？",
        "s3_sub": "强大的本地执行力，配合默认开启的多层安全护栏，让你安心交办重复任务：",
        "s3_cards": [
            ("🖥️ 本地优先・动态自学习软件", "可读取本地文件夹、文档、浏览器与已安装软件；遇到新软件会先征求同意再建立操作地图，绝不乱点。"),
            ("🛡️ 免打扰与高风险确认", "检测到你在玩游戏或看视频会自动暂停让出键鼠；涉及聊天发消息、下单支付或删文件，都会先弹窗确认。"),
            ("🧩 模块化 DLC 与 MCP 扩展", "核心主程序保持轻量高速；高级安全防毒哨兵等模块按需动态加载，未启用零开销。"),
        ],
        "tour_badge": "STEP 4 · 认识新界面",
        "tour_title": "东西都在哪里？",
        "tour_sub": "界面分为左侧功能栏、上方代理卡片和中间的对话。几个最常用的位置：",
        "tour_cards": [
            ("☰ 左侧图标栏", "对话、文件、自动化、监看、连接、安全；再点一次就收起。左下「更多」里有设置、API 密钥、勿扰和帮助。"),
            ("⌨️ Ctrl+K 查找任何功能", "忘记功能在哪就按 Ctrl+K 输入搜索，设置和工具都能找到。"),
            ("🔀 聚焦・并排・画布・总览", "顶部切换视图。并排在 3 个以上代理时变成轮播：左右拖动、点两侧或 Ctrl+Shift+←／→ 翻页。"),
            ("🔎 搜索对话", "左侧对话上方的搜索框，标题和内容都能找到；多个关键词用空格隔开。"),
            ("🎨 代理颜色", "黄色执行中、红色出错或额度用完、蓝色等你回复、绿色待命或完成。"),
            ("🔄 自动更新", "开机后会检查新版本，在后台下载好才问你是否更新；可在「设置 → 常规与语言」关闭自动下载。"),
        ],
        "s4_badge": "STEP 5 · 立即体验",
        "s4_title": "点一下，让 Syntra 帮你跑第一个任务",
        "s4_sub": "任选一个安全示例指令，引导将自动关闭并在主界面开始执行（或直接点击右下角进入主界面）：",
        "s4_demos": [
            ("📂 整理桌面概览", "帮我扫描桌面目前有哪些文件与文件夹，按类型分类整理成清单（不要移动或删除任何文件）。"),
            ("🔍 查看系统硬件状态", "帮我检查这台电脑的 CPU、内存与显卡基本信息，简短总结给我。"),
            ("🌐 查今日科技要闻", "帮我搜索今天的国际与中文科技头条新闻，整理成 5 点精简摘要并附上来源链接。"),
        ],
    },
    "en": {
        "window_title": "Welcome to Syntra · Quick Start Guide",
        "menu_action": "🚀 Quick Start Guide",
        "step_indicator": "Step {cur} / {total}",
        "btn_prev": "← Back",
        "btn_next": "Next →",
        "btn_skip": "Skip",
        "btn_finish": "Start Using Syntra",
        "s1_badge": "WELCOME · QUICK TOUR",
        "s1_title": "Welcome to Syntra",
        "s1_sub": "Your native Windows AI Agent: beyond chat—read/write local files, operate desktop apps, and freely switch across 9 cloud APIs or offline local models.",
        "s1_lang_label": "Choose Display Language (Instant)",
        "s1_tip": "Tip: Change the language anytime in Settings (bottom left) → General & Language, or reopen this guide from More → Help.",
        "s2_badge": "STEP 2 · CONNECT YOUR AI BRAIN",
        "s2_title": "Connect a Model in 30 Seconds",
        "s2_sub": "Syntra is BYOK + local-first with zero vendor lock-in. Our website already includes step-by-step guides for all 9 API providers and local Ollama setup:",
        "s2_status_ok": "✅ Detected {count} configured API provider(s). You can continue now or add backup models anytime.",
        "s2_status_empty": "⚠️ No API Key configured yet. Open our official API guide below to grab a free key (e.g. Google AI Studio / Groq), or set up local Ollama.",
        "s2_btn_api_guide": "📖 Open Official 9-Provider API Guide",
        "s2_btn_ollama_guide": "💻 Open Local Ollama Setup Guide",
        "s2_btn_hw_advisor": "⚡ Hardware & Local LLM Advisor",
        "s2_btn_open_settings": "🔑 Open API Key Settings Now",
        "s3_badge": "STEP 3 · CAPABILITIES & GUARDRAILS",
        "s3_title": "What Makes Syntra Different?",
        "s3_sub": "Deep Windows automation paired with strict safety boundaries enabled by default:",
        "s3_cards": [
            ("🖥️ Local-First & Adaptive App Learning", "Works directly with your files, browser, and installed apps. Learns unfamiliar app layouts only after asking your permission."),
            ("🛡️ Do-Not-Disturb & Approval Gates", "Auto-pauses when you are gaming or watching videos. Always asks for your confirmation before sending messages, checking out, or deleting files."),
            ("🧩 Modular DLC & MCP Extensions", "Keeps the core lightweight and fast. Advanced security sentinels are loaded dynamically on demand only when their DLC is enabled."),
        ],
        "tour_badge": "STEP 4 · THE NEW LAYOUT",
        "tour_title": "Where is everything?",
        "tour_sub": "The window has a left icon rail, agent cards on top, and the chat in the middle. The places you'll use most:",
        "tour_cards": [
            ("☰ Left icon rail", "Chat, Files, Automation, Monitor, Connect, Security — click again to collapse. More (bottom left) holds Settings, API keys, Do Not Disturb and Help."),
            ("⌨️ Ctrl+K finds anything", "Forgot where something is? Press Ctrl+K and type; every feature and setting is searchable."),
            ("🔀 Focus · Side by side · Canvas · Overview", "Switch views at the top. With 3+ agents, side by side becomes a carousel: drag, click a side, or press Ctrl+Shift+←/→."),
            ("🔎 Search conversations", "The box above your conversations searches titles and message content; separate several words with spaces."),
            ("🎨 Agent colors", "Yellow = running, red = error or quota used up, blue = waiting for you, green = idle or done."),
            ("🔄 Automatic updates", "New versions are checked at startup and downloaded in the background; you choose when to install. Turn off auto-download in Settings → General & Language."),
        ],
        "s4_badge": "STEP 5 · TRY IT NOW",
        "s4_title": "Run Your First Task in One Click",
        "s4_sub": "Pick a safe starter prompt below to close this wizard and watch Syntra work (or click Finish to enter the workspace):",
        "s4_demos": [
            ("📂 Summarize My Desktop", "Scan my Desktop folder and list all files and folders grouped by type. Do not move or delete anything."),
            ("🔍 Check PC Specs", "Check this computer's CPU, RAM, and GPU specifications and give me a concise summary."),
            ("🌐 Today's Tech Headlines", "Search today's top global tech news and summarize the 5 most important stories with source links."),
        ],
    },
    "ja": {
        "window_title": "Syntra へようこそ · クイックスタートガイド",
        "menu_action": "🚀 クイックスタートガイド",
        "step_indicator": "ステップ {cur} / {total}",
        "btn_prev": "← 戻る",
        "btn_next": "次へ →",
        "btn_skip": "スキップ",
        "btn_finish": "Syntra を使い始める",
        "s1_badge": "WELCOME · はじめに",
        "s1_title": "Syntra へようこそ",
        "s1_sub": "Windows ネイティブ AI エージェント：チャットだけでなく、ローカルファイルの操作、デスクトップアプリ制御、9大クラウド API とローカル LLM の自由な切替に対応。",
        "s1_lang_label": "表示言語を選択（即時反映）",
        "s1_tip": "ヒント：言語は左下の「設定 → 一般と言語」からいつでも変更でき、このガイドは「その他 → ヘルプ」から再表示できます。",
        "s2_badge": "STEP 2 · AI モデルを接続",
        "s2_title": "30 秒で AI モデルをセットアップ",
        "s2_sub": "Syntra は BYOK（独自キー）とローカル実行の両方に対応。公式サイトに 9 大 API の取得手順とローカル Ollama 導入ガイドを用意しています：",
        "s2_status_ok": "✅ {count} 件の API 設定を検出しました。このまま次へ進むか、いつでも予備モデルを追加できます。",
        "s2_status_empty": "⚠️ API キーが未設定です。下の公式 API ガイドから無料キー（Google AI Studio / Groq 等）を取得するか、ローカル Ollama を導入してください。",
        "s2_btn_api_guide": "📖 公式 9 大 API 接続ガイドを開く",
        "s2_btn_ollama_guide": "💻 ローカル Ollama 導入ガイドを開く",
        "s2_btn_hw_advisor": "⚡ PC スペック＆ローカルモデル診断",
        "s2_btn_open_settings": "🔑 API キー設定画面を今すぐ開く",
        "s3_badge": "STEP 3 · 主な機能と安全設計",
        "s3_title": "一般的なチャット AI との違い",
        "s3_sub": "強力なローカル操作と、標準オンの安全ガードレールを両立しています：",
        "s3_cards": [
            ("🖥️ ローカル優先・アプリ自動学習", "ファイルやブラウザ、インストール済みアプリを直接操作。未知のアプリは許可を得てから操作マップを学習します。"),
            ("🛡️ 邪魔しない設計＆重要操作の確認", "ゲームや動画視聴を検知すると自動一時停止。メッセージ送信・決済・ファイル削除の前には必ず確認ダイアログを表示します。"),
            ("🧩 DLC ＆ MCP による軽量拡張", "本体は軽量・高速に保ち、高度なセキュリティ監視モジュール等は DLC 有効時のみ動的に読み込みます。"),
        ],
        "tour_badge": "STEP 4 · 新しい画面",
        "tour_title": "どこに何がある？",
        "tour_sub": "画面は左のアイコン列、上のエージェントカード、中央の会話でできています。よく使う場所：",
        "tour_cards": [
            ("☰ 左のアイコン列", "会話・ファイル・自動化・モニター・接続・セキュリティ。もう一度押すと閉じます。左下の「その他」に設定・API キー・おやすみモード・ヘルプがあります。"),
            ("⌨️ Ctrl+K で何でも検索", "機能の場所を忘れたら Ctrl+K を押して入力。設定もツールも探せます。"),
            ("🔀 フォーカス・並べて表示・キャンバス・一覧", "上部で表示を切り替え。エージェントが 3 つ以上だと並べて表示はカルーセルになり、ドラッグ・両側クリック・Ctrl+Shift+←／→ で切り替えます。"),
            ("🔎 会話を検索", "会話一覧の上の検索欄で、タイトルと内容の両方を検索できます。複数の語はスペースで区切ります。"),
            ("🎨 エージェントの色", "黄＝実行中、赤＝エラーまたは利用上限、青＝あなたの返事待ち、緑＝待機中または完了。"),
            ("🔄 自動アップデート", "起動時に新しいバージョンを確認し、バックグラウンドでダウンロードしてから更新するか確認します。「設定 → 一般と言語」で自動ダウンロードをオフにできます。"),
        ],
        "s4_badge": "STEP 5 · すぐ試してみる",
        "s4_title": "ワンクリックで最初のタスクを実行",
        "s4_sub": "安全なサンプルを選んで動作を体験できます（または右下のボタンでそのままメイン画面へ）：",
        "s4_demos": [
            ("📂 デスクトップ一覧を作成", "デスクトップにあるファイルとフォルダを種類別に一覧化してまとめてください（移動や削除はしないでください）。"),
            ("🔍 PC スペックを確認", "この PC の CPU・メモリ・GPU の基本情報を調べて簡潔にまとめてください。"),
            ("🌐 今日のテックニュース", "今日の主要なテクノロジーニュースを検索し、出典リンク付きで 5 点に要約してください。"),
        ],
    },
    "ko": {
        "window_title": "Syntra 시작하기 · 빠른 사용 가이드",
        "menu_action": "🚀 빠른 시작 가이드",
        "step_indicator": "단계 {cur} / {total}",
        "btn_prev": "← 이전",
        "btn_next": "다음 →",
        "btn_skip": "건너뛰기",
        "btn_finish": "Syntra 시작하기",
        "s1_badge": "WELCOME · 시작 안내",
        "s1_title": "Syntra에 오신 것을 환영합니다",
        "s1_sub": "Windows 네이티브 AI 에이전트: 단순 채팅을 넘어 로컬 파일 관리, 데스크톱 앱 제어, 9대 클라우드 API 및 오프라인 로컬 모델을 자유롭게 전환합니다.",
        "s1_lang_label": "표시 언어 선택 (즉시 적용)",
        "s1_tip": "팁: 언어는 왼쪽 아래「설정 → 일반 및 언어」에서 언제든 바꿀 수 있고, 이 가이드는「더 보기 → 도움말」에서 다시 열 수 있습니다.",
        "s2_badge": "STEP 2 · AI 모델 연결",
        "s2_title": "30초 만에 AI 모델 연결하기",
        "s2_sub": "Syntra는 BYOK(개인 키)와 로컬 모델을 모두 지원합니다. 공식 웹사이트에 9대 API 발급 방법과 로컬 Ollama 설치 가이드가 준비되어 있습니다:",
        "s2_status_ok": "✅ 사용 가능한 API 설정 {count}개가 감지되었습니다. 바로 다음 단계로 넘어가거나 예비 모델을 추가할 수 있습니다.",
        "s2_status_empty": "⚠️ 아직 API 키가 설정되지 않았습니다. 아래 공식 API 가이드에서 무료 키(Google AI Studio / Groq 등)를 발급받거나 로컬 Ollama를 설치하세요.",
        "s2_btn_api_guide": "📖 공식 9대 API 연결 가이드 열기",
        "s2_btn_ollama_guide": "💻 로컬 Ollama 설치 가이드 열기",
        "s2_btn_hw_advisor": "⚡ PC 사양 및 로컬 모델 추천",
        "s2_btn_open_settings": "🔑 API 키 설정 창 바로 열기",
        "s3_badge": "STEP 3 · 핵심 기능 및 안전 장치",
        "s3_title": "일반 웹 AI와 무엇이 다른가요?",
        "s3_sub": "강력한 로컬 자동화에 기본 활성화된 다중 안전 가드레일을 결합했습니다:",
        "s3_cards": [
            ("🖥️ 로컬 우선・앱 동적 자가 학습", "로컬 폴더, 문서, 브라우저 및 설치된 앱을 직접 다룹니다. 처음 보는 앱은 사용자 동의 후 조작 지도를 학습합니다."),
            ("🛡️ 방해 금지 및 고위험 승인", "게임이나 영상 시청 중에는 자동으로 일시 정지합니다. 메시지 전송, 결제, 파일 삭제 전에는 반드시 확인을 요청합니다."),
            ("🧩 모듈형 DLC 및 MCP 확장", "핵심 본체는 가볍고 빠르게 유지하며, 고급 보안 감시 모듈은 DLC 활성화 시에만 동적으로 로드됩니다."),
        ],
        "tour_badge": "STEP 4 · 새 화면 알아보기",
        "tour_title": "무엇이 어디에 있나요?",
        "tour_sub": "화면은 왼쪽 아이콘 막대, 위쪽 에이전트 카드, 가운데 대화로 이루어져 있습니다. 자주 쓰는 곳:",
        "tour_cards": [
            ("☰ 왼쪽 아이콘 막대", "대화·파일·자동화·모니터·연결·보안. 한 번 더 누르면 접힙니다. 왼쪽 아래「더 보기」에 설정·API 키·방해 금지·도움말이 있습니다."),
            ("⌨️ Ctrl+K로 무엇이든 찾기", "기능 위치가 기억나지 않으면 Ctrl+K를 누르고 입력하세요. 설정과 도구를 모두 찾을 수 있습니다."),
            ("🔀 집중·나란히·캔버스·개요", "위쪽에서 보기를 바꿉니다. 에이전트가 3개 이상이면 나란히 보기가 회전식으로 바뀌며, 드래그·양쪽 클릭·Ctrl+Shift+←/→로 넘깁니다."),
            ("🔎 대화 검색", "대화 목록 위 검색창에서 제목과 내용을 모두 찾을 수 있습니다. 여러 단어는 공백으로 구분하세요."),
            ("🎨 에이전트 색상", "노랑 = 실행 중, 빨강 = 오류 또는 한도 소진, 파랑 = 답변 대기, 초록 = 대기 또는 완료."),
            ("🔄 자동 업데이트", "시작할 때 새 버전을 확인하고 백그라운드에서 내려받은 뒤 업데이트 여부를 묻습니다.「설정 → 일반 및 언어」에서 자동 다운로드를 끌 수 있습니다."),
        ],
        "s4_badge": "STEP 5 · 바로 체험하기",
        "s4_title": "원클릭으로 첫 번째 작업 실행",
        "s4_sub": "아래 안전한 예시 중 하나를 클릭하면 가이드가 닫히고 바로 실행됩니다(또는 우측 하단 버튼으로 메인 화면 이동):",
        "s4_demos": [
            ("📂 바탕화면 파일 정리 목록", "바탕화면에 있는 파일과 폴더를 유형별로 분류해 목록으로 정리해 주세요(이동하거나 삭제하지 마세요)."),
            ("🔍 내 PC 사양 확인", "이 컴퓨터의 CPU, 메모리, GPU 기본 사양을 확인해 간단히 요약해 주세요."),
            ("🌐 오늘의 IT 주요 뉴스", "오늘의 주요 글로벌 테크 뉴스를 검색해 출처 링크와 함께 5줄로 요약해 주세요."),
        ],
    },
}

# 其他介面語言（德、法、西…、英式／澳式英文）：用繁中原文，畫面上由 ui/ui_translate.py 翻成使用者選的語言
for _code in SUPPORTED_LANGUAGES:
    ONBOARDING_TEXTS.setdefault(_code, ONBOARDING_TEXTS["zh_TW"])


def get_onboarding_text(key: str, lang: Optional[str] = None) -> Any:
    code = lang or i18n.get_language()
    bucket = ONBOARDING_TEXTS.get(code) or ONBOARDING_TEXTS["zh_TW"]
    if key in bucket:
        return bucket[key]
    return ONBOARDING_TEXTS["zh_TW"].get(key, key)


class _ButtonGrid(QWidget):
    """一格一樣寬、依可用寬度自動決定一列放幾個。語言再增加、文字放大都不會超出視窗。"""

    def __init__(self, spacing: int = 8):
        super().__init__()
        self._buttons: List[QPushButton] = []
        self._cols = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(spacing)

    def add(self, btn: QPushButton) -> None:
        self._buttons.append(btn)
        self._reflow()

    def minimumSizeHint(self):  # 不要用目前的欄數撐住寬度，否則視窗變窄時不會重排
        h = super().minimumSizeHint()
        h.setWidth(max((b.sizeHint().width() for b in self._buttons), default=0))
        return h

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._reflow()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (QEvent.StyleChange, QEvent.FontChange):
            self._reflow()

    def _reflow(self) -> None:
        if not self._buttons:
            return
        gap = self._grid.spacing()
        cell = max(b.sizeHint().width() for b in self._buttons)
        cols = max(1, min(len(self._buttons), (self.width() + gap) // (cell + gap)))
        if cols == self._cols and self._grid.count() == len(self._buttons):
            return
        for c in range(max(self._cols, cols)):
            self._grid.setColumnStretch(c, 1 if c < cols else 0)
        self._cols = cols
        for i, b in enumerate(self._buttons):
            self._grid.addWidget(b, i // cols, i % cols)
        self.updateGeometry()


class _WrapButton(QPushButton):
    """文字太長會自動換行的按鈕（QPushButton 本身不換行，會把整頁撐寬）。"""

    def __init__(self):
        super().__init__()
        self._full = ""

    def setText(self, text: str) -> None:
        self._full = text
        self._rewrap()

    def minimumSizeHint(self):
        h = super().minimumSizeHint()
        h.setWidth(160)
        return h

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._rewrap()

    def _rewrap(self) -> None:
        room = max(120, self.width() - 40)         # 扣掉左右內距與邊框
        fm, out = self.fontMetrics(), []
        for line in self._full.split("\n"):
            cur = ""
            for part in re.findall(r"[\x21-\x7e\u00c0-\u024f\u0400-\u04ff]+\s*|\s+|.", line):
                if cur and fm.horizontalAdvance((cur + part).rstrip()) > room:
                    out.append(cur.rstrip())
                    cur = part.lstrip()
                else:
                    cur += part
            out.append(cur)
        new = "\n".join(out)
        if new != self.text():
            super().setText(new)
            self.updateGeometry()


class OnboardingWizard(QDialog):
    """5 語系互動式首次上手引導精靈。"""

    demo_prompt_selected = Signal(str)

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        api_manager: Any = None,
        on_open_api_settings: Optional[Callable[[], None]] = None,
        on_language_changed: Optional[Callable[[str], None]] = None,
    ):
        super().__init__(parent)
        self.api_manager = api_manager
        self.on_open_api_settings = on_open_api_settings
        self.on_language_changed = on_language_changed
        self.selected_demo_prompt: Optional[str] = None
        self._lang_buttons: Dict[str, QPushButton] = {}
        self._s3_card_widgets: List[tuple] = []
        self._s4_demo_buttons: List[QPushButton] = []

        self.setModal(True)
        self._apply_stylesheet()
        self._build_ui()
        self._retranslate()
        apply_scale_to_widget_tree(self, current_app_scale())
        self._apply_initial_geometry()

    def _apply_initial_geometry(self):
        target_w, target_h = 840, 620
        min_w, min_h = 640, 480
        try:
            screen = self.screen() or QApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                min_w = min(min_w, max(460, int(avail.width() * 0.78)))
                min_h = min(min_h, max(360, int(avail.height() * 0.72)))
                target_w = min(target_w, max(min_w, int(avail.width() * 0.80)))
                target_h = min(target_h, max(min_h, int(avail.height() * 0.80)))
        except Exception:
            pass
        self.setMinimumSize(min_w, min_h)
        self.resize(target_w, target_h)

    def _apply_stylesheet(self):
        self.setStyleSheet("""
            QDialog {
                background-color: #10131c;
                color: #f1f5f9;
            }
            QLabel {
                color: #e2e8f0;
                background: transparent;
            }
            QLabel#badge {
                color: #38bdf8;
                font-weight: 700;
                letter-spacing: 1px;
            }
            QLabel#heroTitle {
                color: #f8fafc;
                font-size: 22px;
                font-weight: 700;
            }
            QLabel#heroSub {
                color: #94a3b8;
                line-height: 1.5;
            }
            QFrame#card {
                background-color: #161b28;
                border: 1px solid rgba(255, 255, 255, 0.09);
                border-radius: 10px;
            }
            QPushButton#langBtn {
                background: #171c29;
                color: #cbd5e1;
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 8px;
                padding: 8px 14px;
                font-size: 13px;
                font-weight: 700;
            }
            QPushButton#langBtn:hover {
                background: #1f273a;
                border-color: rgba(96, 165, 250, 0.55);
            }
            QPushButton#langBtn[active="true"] {
                background: rgba(37, 99, 235, 0.28);
                color: #ffffff;
                border: 1.5px solid #60a5fa;
            }
            QPushButton#actionCardBtn {
                background: #182032;
                color: #f1f5f9;
                border: 1px solid rgba(96, 165, 250, 0.25);
                border-radius: 9px;
                padding: 12px 16px;
                text-align: left;
                font-weight: 700;
            }
            QPushButton#actionCardBtn:hover {
                background: #1e2a42;
                border-color: #60a5fa;
            }
            QPushButton#primaryBtn {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563eb, stop:1 #4f46e5);
                color: #ffffff;
                font-weight: 700;
                font-size: 13px;
                border-radius: 7px;
                padding: 9px 20px;
                border: none;
            }
            QPushButton#primaryBtn:hover {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1d4ed8, stop:1 #4338ca);
            }
            QPushButton#secondaryBtn {
                background: rgba(255, 255, 255, 0.06);
                color: #cbd5e1;
                font-size: 13px;
                border-radius: 7px;
                padding: 9px 16px;
                border: 1px solid rgba(255, 255, 255, 0.12);
            }
            QPushButton#secondaryBtn:hover {
                background: rgba(255, 255, 255, 0.12);
                color: #ffffff;
            }
            QScrollArea {
                border: none;
                background: transparent;
            }
        """)

    @staticmethod
    def _wrap_page(inner: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        return scroll

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        # 頂部進度列與快速語系標籤
        top_bar = QHBoxLayout()
        self.lbl_step = QLabel()
        self.lbl_step.setStyleSheet("color: #60a5fa; font-weight: 700;")
        top_bar.addWidget(self.lbl_step)
        top_bar.addStretch()

        self.btn_skip = QPushButton()
        self.btn_skip.setObjectName("secondaryBtn")
        self.btn_skip.setCursor(Qt.PointingHandCursor)
        self.btn_skip.clicked.connect(self.accept)
        top_bar.addWidget(self.btn_skip)
        root.addLayout(top_bar)

        # 4 步驟頁面堆疊
        self.stack = QStackedWidget()
        self.stack.addWidget(self._wrap_page(self._build_step1_welcome()))
        self.stack.addWidget(self._wrap_page(self._build_step2_api()))
        self.stack.addWidget(self._wrap_page(self._build_step3_features()))
        self.stack.addWidget(self._wrap_page(self._build_step_tour()))
        self.stack.addWidget(self._wrap_page(self._build_step4_demos()))
        self.stack.currentChanged.connect(self._update_nav_buttons)
        root.addWidget(self.stack, stretch=1)

        # 底部導覽列
        nav = QHBoxLayout()
        nav.setSpacing(10)
        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("secondaryBtn")
        self.btn_prev.setCursor(Qt.PointingHandCursor)
        self.btn_prev.clicked.connect(self._go_prev)
        nav.addWidget(self.btn_prev)
        nav.addStretch()

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("primaryBtn")
        self.btn_next.setCursor(Qt.PointingHandCursor)
        self.btn_next.clicked.connect(self._go_next)
        nav.addWidget(self.btn_next)
        root.addLayout(nav)

    def _build_step1_welcome(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(14)

        self.s1_badge = QLabel()
        self.s1_badge.setObjectName("badge")
        self.s1_title = QLabel()
        self.s1_title.setObjectName("heroTitle")
        self.s1_title.setWordWrap(True)
        self.s1_sub = QLabel()
        self.s1_sub.setObjectName("heroSub")
        self.s1_sub.setWordWrap(True)
        lay.addWidget(self.s1_badge)
        lay.addWidget(self.s1_title)
        lay.addWidget(self.s1_sub)

        lang_card = QFrame()
        lang_card.setObjectName("card")
        lc = QVBoxLayout(lang_card)
        lc.setContentsMargins(16, 14, 16, 14)
        lc.setSpacing(10)

        self.s1_lang_label = QLabel()
        self.s1_lang_label.setFont(QFont("Segoe UI", 10, QFont.Bold))
        lc.addWidget(self.s1_lang_label)

        grid = _ButtonGrid()
        for code, label in SUPPORTED_LANGUAGES.items():
            btn = QPushButton(label)
            btn.setObjectName("langBtn")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, c=code: self._select_language(c))
            self._lang_buttons[code] = btn
            grid.add(btn)
        lc.addWidget(grid)
        lay.addWidget(lang_card)

        self.s1_tip = QLabel()
        self.s1_tip.setStyleSheet("color: #94a3b8; font-size: 12px;")
        self.s1_tip.setWordWrap(True)
        lay.addWidget(self.s1_tip)
        lay.addStretch()
        return w

    def _build_step2_api(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(14)

        self.s2_badge = QLabel()
        self.s2_badge.setObjectName("badge")
        self.s2_title = QLabel()
        self.s2_title.setObjectName("heroTitle")
        self.s2_title.setWordWrap(True)
        self.s2_sub = QLabel()
        self.s2_sub.setObjectName("heroSub")
        self.s2_sub.setWordWrap(True)
        lay.addWidget(self.s2_badge)
        lay.addWidget(self.s2_title)
        lay.addWidget(self.s2_sub)

        status_card = QFrame()
        status_card.setObjectName("card")
        sc = QVBoxLayout(status_card)
        sc.setContentsMargins(14, 12, 14, 12)
        self.s2_status = QLabel()
        self.s2_status.setWordWrap(True)
        self.s2_status.setStyleSheet("font-size: 13px; font-weight: 700;")
        sc.addWidget(self.s2_status)
        lay.addWidget(status_card)

        self.s2_btn_api_guide = QPushButton()
        self.s2_btn_api_guide.setObjectName("actionCardBtn")
        self.s2_btn_api_guide.setCursor(Qt.PointingHandCursor)
        self.s2_btn_api_guide.clicked.connect(lambda: webbrowser.open(GUIDE_API_URL))
        lay.addWidget(self.s2_btn_api_guide)

        self.s2_btn_ollama_guide = QPushButton()
        self.s2_btn_ollama_guide.setObjectName("actionCardBtn")
        self.s2_btn_ollama_guide.setCursor(Qt.PointingHandCursor)
        self.s2_btn_ollama_guide.clicked.connect(lambda: webbrowser.open(GUIDE_OLLAMA_URL))
        lay.addWidget(self.s2_btn_ollama_guide)

        self.s2_btn_hw_advisor = QPushButton()
        self.s2_btn_hw_advisor.setObjectName("actionCardBtn")
        self.s2_btn_hw_advisor.setCursor(Qt.PointingHandCursor)
        self.s2_btn_hw_advisor.clicked.connect(lambda: webbrowser.open(HARDWARE_ADVISOR_URL))
        lay.addWidget(self.s2_btn_hw_advisor)

        self.s2_btn_open_settings = QPushButton()
        self.s2_btn_open_settings.setObjectName("primaryBtn")
        self.s2_btn_open_settings.setCursor(Qt.PointingHandCursor)
        self.s2_btn_open_settings.clicked.connect(self._trigger_open_api_settings)
        lay.addWidget(self.s2_btn_open_settings)

        lay.addStretch()
        return w

    def _build_step3_features(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(12)

        self.s3_badge = QLabel()
        self.s3_badge.setObjectName("badge")
        self.s3_title = QLabel()
        self.s3_title.setObjectName("heroTitle")
        self.s3_title.setWordWrap(True)
        self.s3_sub = QLabel()
        self.s3_sub.setObjectName("heroSub")
        self.s3_sub.setWordWrap(True)
        lay.addWidget(self.s3_badge)
        lay.addWidget(self.s3_title)
        lay.addWidget(self.s3_sub)

        for _ in range(3):
            card = QFrame()
            card.setObjectName("card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(16, 12, 16, 12)
            cl.setSpacing(5)
            lbl_t = QLabel()
            lbl_t.setStyleSheet("color: #f8fafc; font-size: 14px; font-weight: 700;")
            lbl_t.setWordWrap(True)
            lbl_d = QLabel()
            lbl_d.setStyleSheet("color: #94a3b8;")
            lbl_d.setWordWrap(True)
            cl.addWidget(lbl_t)
            cl.addWidget(lbl_d)
            lay.addWidget(card)
            self._s3_card_widgets.append((lbl_t, lbl_d))

        lay.addStretch()
        return w

    def _build_step_tour(self) -> QWidget:
        """新版介面導覽：東西在哪裡（左側圖示列、Ctrl+K、檢視、搜尋對話、代理顏色、自動更新）"""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(10)
        self.tour_badge = QLabel()
        self.tour_badge.setObjectName("badge")
        self.tour_title = QLabel()
        self.tour_title.setObjectName("heroTitle")
        self.tour_title.setWordWrap(True)
        self.tour_sub = QLabel()
        self.tour_sub.setObjectName("heroSub")
        self.tour_sub.setWordWrap(True)
        lay.addWidget(self.tour_badge)
        lay.addWidget(self.tour_title)
        lay.addWidget(self.tour_sub)
        self._tour_card_widgets = []
        for _ in range(len(get_onboarding_text("tour_cards") or [])):
            card = QFrame()
            card.setObjectName("card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 9, 14, 9)
            cl.setSpacing(3)
            lbl_t = QLabel()
            lbl_t.setStyleSheet("color: #f8fafc; font-size: 13.5px; font-weight: 700;")
            lbl_t.setWordWrap(True)
            lbl_d = QLabel()
            lbl_d.setStyleSheet("color: #94a3b8;")
            lbl_d.setWordWrap(True)
            cl.addWidget(lbl_t)
            cl.addWidget(lbl_d)
            lay.addWidget(card)
            self._tour_card_widgets.append((lbl_t, lbl_d))
        lay.addStretch()
        return w

    def _build_step4_demos(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(12)

        self.s4_badge = QLabel()
        self.s4_badge.setObjectName("badge")
        self.s4_title = QLabel()
        self.s4_title.setObjectName("heroTitle")
        self.s4_title.setWordWrap(True)
        self.s4_sub = QLabel()
        self.s4_sub.setObjectName("heroSub")
        self.s4_sub.setWordWrap(True)
        lay.addWidget(self.s4_badge)
        lay.addWidget(self.s4_title)
        lay.addWidget(self.s4_sub)

        for idx in range(3):
            btn = _WrapButton()
            btn.setObjectName("actionCardBtn")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=idx: self._pick_demo(i))
            lay.addWidget(btn)
            self._s4_demo_buttons.append(btn)

        lay.addStretch()
        return w

    def _count_configured_providers(self) -> int:
        if self.api_manager is None:
            return 0
        try:
            providers = getattr(self.api_manager, "providers", []) or []
            return sum(
                1
                for p in providers
                if (p.get("api_key") or "").strip() or (p.get("provider") or "").lower() in ("ollama", "local")
            )
        except Exception:
            return 0

    def _select_language(self, lang_code: str):
        if lang_code not in SUPPORTED_LANGUAGES:
            return
        i18n.set_language(lang_code)
        self._retranslate()
        if callable(self.on_language_changed):
            try:
                self.on_language_changed(lang_code)
            except Exception:
                pass

    def _trigger_open_api_settings(self):
        if callable(self.on_open_api_settings):
            try:
                self.on_open_api_settings()
            except Exception:
                pass
        self._refresh_api_status()

    def _pick_demo(self, index: int):
        demos = get_onboarding_text("s4_demos")
        if 0 <= index < len(demos):
            prompt = demos[index][1]
            self.selected_demo_prompt = prompt
            self.demo_prompt_selected.emit(prompt)
            self.accept()

    def _refresh_api_status(self):
        cnt = self._count_configured_providers()
        if cnt > 0:
            self.s2_status.setText(get_onboarding_text("s2_status_ok").format(count=cnt))
            self.s2_status.setStyleSheet("color: #4ade80; font-size: 13px; font-weight: 700;")
        else:
            self.s2_status.setText(get_onboarding_text("s2_status_empty"))
            self.s2_status.setStyleSheet("color: #fbbf24; font-size: 13px; font-weight: 700;")

    def _retranslate(self):
        cur_lang = i18n.get_language()
        self.setWindowTitle(get_onboarding_text("window_title", cur_lang))
        self.btn_skip.setText(get_onboarding_text("btn_skip", cur_lang))
        self.btn_prev.setText(get_onboarding_text("btn_prev", cur_lang))

        # Step 1
        self.s1_badge.setText(get_onboarding_text("s1_badge", cur_lang))
        self.s1_title.setText(get_onboarding_text("s1_title", cur_lang))
        self.s1_sub.setText(get_onboarding_text("s1_sub", cur_lang))
        self.s1_lang_label.setText(get_onboarding_text("s1_lang_label", cur_lang))
        self.s1_tip.setText(get_onboarding_text("s1_tip", cur_lang))
        for code, btn in self._lang_buttons.items():
            btn.setProperty("active", "true" if code == cur_lang else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        # Step 2
        self.s2_badge.setText(get_onboarding_text("s2_badge", cur_lang))
        self.s2_title.setText(get_onboarding_text("s2_title", cur_lang))
        self.s2_sub.setText(get_onboarding_text("s2_sub", cur_lang))
        self.s2_btn_api_guide.setText(get_onboarding_text("s2_btn_api_guide", cur_lang))
        self.s2_btn_ollama_guide.setText(get_onboarding_text("s2_btn_ollama_guide", cur_lang))
        self.s2_btn_hw_advisor.setText(get_onboarding_text("s2_btn_hw_advisor", cur_lang))
        self.s2_btn_open_settings.setText(get_onboarding_text("s2_btn_open_settings", cur_lang))
        self._refresh_api_status()

        # Step 3
        self.s3_badge.setText(get_onboarding_text("s3_badge", cur_lang))
        self.s3_title.setText(get_onboarding_text("s3_title", cur_lang))
        self.s3_sub.setText(get_onboarding_text("s3_sub", cur_lang))
        cards = get_onboarding_text("s3_cards", cur_lang)
        for (lbl_t, lbl_d), (title, desc) in zip(self._s3_card_widgets, cards):
            lbl_t.setText(title)
            lbl_d.setText(desc)

        # 新版介面導覽
        self.tour_badge.setText(get_onboarding_text("tour_badge", cur_lang))
        self.tour_title.setText(get_onboarding_text("tour_title", cur_lang))
        self.tour_sub.setText(get_onboarding_text("tour_sub", cur_lang))
        for (lbl_t, lbl_d), (title, desc) in zip(self._tour_card_widgets, get_onboarding_text("tour_cards", cur_lang)):
            lbl_t.setText(title)
            lbl_d.setText(desc)

        # Step 4
        self.s4_badge.setText(get_onboarding_text("s4_badge", cur_lang))
        self.s4_title.setText(get_onboarding_text("s4_title", cur_lang))
        self.s4_sub.setText(get_onboarding_text("s4_sub", cur_lang))
        demos = get_onboarding_text("s4_demos", cur_lang)
        for btn, (title, prompt) in zip(self._s4_demo_buttons, demos):
            btn.setText(f"{title}\n{prompt}")

        self._update_nav_buttons(self.stack.currentIndex())

    def _update_nav_buttons(self, idx: int):
        total = self.stack.count()
        self.lbl_step.setText(get_onboarding_text("step_indicator").format(cur=idx + 1, total=total))
        self.btn_prev.setVisible(idx > 0)
        if idx >= total - 1:
            self.btn_next.setText(get_onboarding_text("btn_finish"))
        else:
            self.btn_next.setText(get_onboarding_text("btn_next"))
        if idx == 1:
            self._refresh_api_status()

    def _go_prev(self):
        idx = self.stack.currentIndex()
        if idx > 0:
            self.stack.setCurrentIndex(idx - 1)

    def _go_next(self):
        idx = self.stack.currentIndex()
        if idx < self.stack.count() - 1:
            self.stack.setCurrentIndex(idx + 1)
        else:
            self.accept()
