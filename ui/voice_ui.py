"""語音的介面，輸入框旁有兩個鈕：
- 麥克風＝語音輸入：講話時灰字即時出現在輸入框，停下來變成可以修改的文字，自己按送出
- 對話泡泡＝語音通話（快捷鍵預設 Ctrl+Alt+V）：像講電話一樣一來一回，不用按送出

以下說的是通話／單次對話：

按一下開始聽（按鈕變紅、跟著音量亮），說完會自動停；再按一次也能停。
聽到的話：
- 代理沒在做事 → 當成新指令送出（設定可改成「只填進輸入框，我自己按送出」）
- 代理正在做事 → 說「停」就停下這一輪；說別的就當成插話，直接併進正在做的那一輪改方向
"""
from __future__ import annotations

import threading
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core import voice_input

# 語音輸入的總開關：使用者決定 V1 第一次正式版才推出（2026-12-28）。改成 True 就整個打開：
# 輸入框麥克風鈕、Ctrl+Alt+V 全域快捷鍵、設定頁「語音輸入」區塊。
FEATURE_ENABLED = False


def _dev_checkout() -> bool:
    """從原始碼資料夾（有 .git）執行＝開發者自己在用：直接打開，不用另外設環境變數。正式安裝版沒有 .git。"""
    from pathlib import Path
    return (Path(__file__).resolve().parent.parent / ".git").exists()


def feature_enabled() -> bool:
    import os
    env = os.environ.get("SYNTRA_ENABLE_VOICE")
    if env in ("0", "1"):
        return env == "1"
    return FEATURE_ENABLED or _dev_checkout()


DEFAULTS = {"engine": "auto", "auto_send": True, "hotkey": "ctrl+alt+v", "cloud_consent": None,
            "speak_reply": True,      # 用講的問，就用講的回答（像語音對話）
            "call_mode": True,        # 按語音鈕＝開始「通話」：講完會一直聽下去，念回答時開口就能打斷
            "fast_talk": True,        # 通話中簡單的話先由反應快的模型接，要動手的才交給代理
            "live": True,             # 接的服務商有即時語音模型時，通話直接用它（自然人聲、開口就能打斷）
            "live_consent": None,     # 即時語音會把通話聲音傳給服務商：第一次先問
            "live_voice": "", "live_vendor": "", "live_consent_vendors": [],
            "mic": ""}                # 指定麥克風名稱；空白＝自動（Windows 預設，沒聲音就換一支有聲音的）

LISTEN_WATCHDOG_S = 45      # 「正在聽」最久這麼久：錄音那邊沒回報也一定恢復
DICTATE_MAX_S = 90          # 語音輸入一次最長講多久
THINK_WATCHDOG_S = 45       # 「辨識中」最久這麼久（辨識本身 35 秒就會改用本機／放棄）
CALL_IDLE_S = 90            # 通話中這麼久沒人講話（也沒在念、代理也沒在做事）就自動掛斷
_HANGUP_WORDS = ("結束通話", "掛斷", "掛掉", "結束對話", "不用了謝謝", "再見", "拜拜", "掰掰",
                 "hang up", "end call", "goodbye", "bye")


def _ack() -> str:
    text = "好，我來處理。"
    try:
        from ui.ui_translate import tr
        return tr(text)
    except Exception:
        return text


def voice_settings(win) -> Dict[str, Any]:
    try:
        raw = win.settings_manager.get_raw() or {}
    except Exception:
        raw = {}
    cfg = dict(DEFAULTS)
    cfg.update(raw.get("voice") or {})
    return cfg


from ui.theme import themed_icon  # noqa: E402


def _talk_icon(color: str, size: int = 18, bars=(0.35, 0.7, 1.0, 0.7, 0.35)) -> QIcon:
    """語音對話圖示：對話泡泡裡有聲波（跟常見 AI 的語音對話入口一樣）。bars 是聲波高度，聽的時候跟著音量變。"""
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size * 2 / 24.0
    pen = QPen(QColor(color), 1.9 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    bubble = QPainterPath()
    bubble.addRoundedRect(2.5 * s, 3 * s, 19 * s, 14 * s, 5 * s, 5 * s)
    tail = QPainterPath()
    tail.moveTo(7 * s, 16.6 * s)
    tail.lineTo(5.5 * s, 21 * s)
    tail.lineTo(11 * s, 17 * s)
    p.drawPath(bubble.united(tail))
    xs = (7.5, 9.75, 12, 14.25, 16.5)
    for x, h in zip(xs, bars):
        hh = max(0.8, 7.0 * min(1.0, h)) * s
        p.drawLine(int(x * s), int(10 * s - hh / 2), int(x * s), int(10 * s + hh / 2))
    p.end()
    pm.setDevicePixelRatio(2.0)
    return QIcon(pm)


def _mic_icon(color: str, size: int = 18) -> QIcon:
    """語音輸入（講話變文字）的麥克風圖示，跟通話的對話泡泡分得出來。"""
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size * 2 / 24.0
    p.setPen(QPen(QColor(color), 1.9 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(int(9 * s), int(2.5 * s), int(6 * s), int(11.5 * s), 3 * s, 3 * s)
    p.drawArc(int(5.5 * s), int(5 * s), int(13 * s), int(12.5 * s), 180 * 16, 180 * 16)
    p.drawLine(int(12 * s), int(17.5 * s), int(12 * s), int(21 * s))
    p.drawLine(int(8.5 * s), int(21 * s), int(15.5 * s), int(21 * s))
    p.end()
    pm.setDevicePixelRatio(2.0)
    return QIcon(pm)


_ERRORS = {
    "no_mic": "找不到麥克風：請接上麥克風或耳機後再試。",
    "no_speech": "沒聽到你說話，再按一次重說（離麥克風近一點）。",
    "mic_gone": "麥克風斷線太久，已經先停下來。請檢查接頭或換一個 USB 孔，再按一次就能繼續。",
    "stalled": "麥克風突然沒有聲音了（被拔掉或被別的程式搶走？），再按一次試試。",
}


def _dead_mic_text(name: str) -> str:
    return (f"「{name}」收不到任何聲音（可能沒接麥克風、被靜音，或是喇叭／耳機的音效卡）。"
            "請到「設定 → 語音」換一支麥克風，或檢查 Windows 音效設定。")


def _open_failed_text(why: str) -> str:
    if str(why).endswith(":32"):               # Windows 連它自己的格式都不收：裝置卡住了，不是權限問題
        return "這支麥克風目前打不開，請拔掉重插一次，或到「設定 → 語音」換一支。"
    return ("麥克風打不開：請到 Windows「設定 → 隱私權與安全性 → 麥克風」，"
            "開啟「讓桌面應用程式存取您的麥克風」，或確認沒有別的程式正在獨佔麥克風。")


class LevelMeter(QWidget):
    """跟著音量跳動的長條（像 Windows 音效設定那條）。set_level(0~1)。"""

    def __init__(self, parent=None, bars: int = 18):
        super().__init__(parent)
        self._lv = 0.0
        self._bars = bars
        self.setFixedHeight(14)
        self.setMinimumWidth(90)

    def set_level(self, lv: float) -> None:
        # 人講話的音量大多在 0.02～0.25：放大後再顯示，安靜的房間也看得出有沒有在收音
        self._lv = max(0.0, min(1.0, float(lv) * 4.0))
        self.update()

    def level(self) -> float:
        return self._lv

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        gap = 2
        bw = max(2.0, (w - gap * (self._bars - 1)) / self._bars)
        lit = round(self._lv * self._bars)
        for i in range(self._bars):
            if i < lit:
                c = QColor("#22c55e") if i < self._bars * 0.6 else (
                    QColor("#eab308") if i < self._bars * 0.85 else QColor("#ef4444"))
            else:
                c = QColor(148, 163, 184, 70)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(int(i * (bw + gap)), 0, int(bw), h, 2, 2)
        p.end()


class VoiceBar(QFrame):
    """錄音／辨識／念回答時，貼在輸入框正上方的提示條：現在在做什麼、用哪支麥克風、音量、秒數、停止鈕。"""
    sig_room = Signal()                   # 出現或消失了：輸入區的高度要重排

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("voiceBar")
        self.setStyleSheet(
            "QFrame#voiceBar { background: rgba(239,68,68,0.12); border: 1px solid rgba(239,68,68,0.55);"
            " border-radius: 10px; }"
            "QLabel { background: transparent; border: none; }"
            "QPushButton#voiceBarStop { background: #ef4444; color: white; border: none; border-radius: 8px;"
            " padding: 4px 14px; font-weight: 600; } QPushButton#voiceBarStop:hover { background: #dc2626; }")
        outer = QVBoxLayout(self)                 # 兩行：上面狀態和按鈕，下面聽到的字（視窗窄也看得完整）
        outer.setContentsMargins(12, 6, 8, 6)
        outer.setSpacing(2)
        lay = QHBoxLayout()
        lay.setSpacing(8)
        outer.addLayout(lay)
        self.dot = QLabel("●")
        self.title = QLabel("")
        f = self.title.font()
        f.setBold(True)
        self.title.setFont(f)
        self.detail = QLabel("")
        self.detail.setStyleSheet("color: #94a3b8;")
        self.detail.setWordWrap(True)
        self.meter = LevelMeter(self)
        self.meter.setMinimumWidth(40)
        self.meter.setMaximumWidth(160)
        self.btn = QPushButton("停止")
        self.btn.setObjectName("voiceBarStop")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn_mute = QPushButton("靜音")
        self.btn_mute.setObjectName("voiceBarMute")
        self.btn_mute.setCursor(Qt.PointingHandCursor)
        self.btn_mute.setStyleSheet(
            "QPushButton#voiceBarMute { background: rgba(148,163,184,0.18); border: 1px solid rgba(148,163,184,0.45);"
            " border-radius: 8px; padding: 4px 12px; } QPushButton#voiceBarMute:hover { background: rgba(148,163,184,0.3); }")
        self.btn_mute.hide()
        lay.addWidget(self.dot)
        lay.addWidget(self.title)
        lay.addStretch(1)
        lay.addWidget(self.meter, 1)
        outer.addWidget(self.detail)
        lay.addWidget(self.btn_mute)
        lay.addWidget(self.btn)
        self._t0 = 0.0
        self._base_detail = ""
        self._blink = QTimer(self)
        self._blink.timeout.connect(self._tick)
        self.hide()

    def show_state(self, title: str, detail: str = "", button: str = "停止", meter: bool = False,
                   color: str = "#ef4444", timer: bool = False, mute: Optional[str] = None,
                   keep_timer: bool = False) -> None:
        import time
        self.btn_mute.setVisible(mute is not None)
        if mute is not None:
            self.btn_mute.setText(mute)
        if keep_timer and self._t0 and self.isVisible():
            timer = False
            t0 = self._t0
        else:
            t0 = 0.0
        self.title.setText(title)
        self._base_detail = detail
        self.detail.setText(detail)
        self.meter.setVisible(meter)
        self.meter.set_level(0.0)
        self.btn.setText(button)
        self._color = color
        self._dot_on = True
        self.dot.setStyleSheet(f"color: {color}; font-size: 14px;")
        self._t0 = t0 or (time.time() if timer else 0.0)
        self._blink.start(500)
        self.show()
        self.raise_()

    def set_level(self, lv: float) -> None:
        self.meter.set_level(lv)

    def set_caption(self, text: str) -> None:
        """通話中即時顯示聽到的字（灰字）；太長只留最後一段。"""
        text = " ".join((text or "").split())
        self._base_detail = text if len(text) <= 42 else "…" + text[-41:]
        self.detail.setText(self._base_detail)

    def _tick(self) -> None:
        import time
        self._dot_on = not getattr(self, "_dot_on", True)
        self.dot.setStyleSheet(f"color: {self._color if self._dot_on else 'transparent'}; font-size: 14px;")
        if self._t0:
            sec = int(time.time() - self._t0)
            t = f"{sec // 60}:{sec % 60:02d}"
            self.detail.setText(f"{self._base_detail} · {t}" if self._base_detail else t)

    def hide_bar(self) -> None:
        self._blink.stop()
        self.hide()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.sig_room.emit()

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        self.sig_room.emit()


class MicTester(QObject):
    """設定頁的「測試麥克風」：錄 4 秒、即時顯示音量；錄完告訴你收不收得到聲音，有講話就辨識出來給你看。"""
    sig_level = Signal(float)
    sig_done = Signal(object, str, object)     # wav 或 None、原因、這次用的麥克風資訊
    sig_text = Signal(object)

    def __init__(self, button, meter: "LevelMeter", label, get_mic, get_engine, api_manager=None):
        super().__init__(button)
        self.button, self.meter, self.label = button, meter, label
        self.get_mic, self.get_engine, self.api = get_mic, get_engine, api_manager
        self.rec = None
        self._peak = 0.0
        self.sig_level.connect(self._on_level)
        self.sig_done.connect(self._on_done)
        self.sig_text.connect(self._on_text)
        button.clicked.connect(self.toggle)

    def toggle(self) -> None:
        if self.rec is not None and self.rec.running:
            self.rec.stop()
            return
        self._peak = 0.0
        self.button.setText("停止測試")
        self.label.setStyleSheet("color: #eab308;")
        self.label.setText("準備麥克風…")
        pref = str(self.get_mic() or "")

        def go():
            try:
                info = voice_input.pick_microphone(pref) if not pref else self._named(pref)
            except Exception as e:  # noqa: BLE001
                info = {"device": voice_input.WAVE_MAPPER, "name": "Windows 預設麥克風", "error": str(e)}
            rec = voice_input.Recorder(on_level=self.sig_level.emit,
                                       on_done=lambda wav, why: self.sig_done.emit(wav, why, info),
                                       silence_stop_s=99.0, max_s=4.0, start_timeout_s=99.0,
                                       device=int(info.get("device", voice_input.WAVE_MAPPER)))
            self.rec = rec
            self.sig_text.emit({"_listening": info.get("name") or ""})
            rec.start()
        threading.Thread(target=go, name="Syntra-MicTest", daemon=True).start()

    @staticmethod
    def _named(name: str) -> Dict[str, Any]:
        for i, n in voice_input.list_microphones():
            if n == name:
                return {"device": i, "name": n}
        return {"device": voice_input.WAVE_MAPPER, "name": "Windows 預設麥克風", "missing": name}

    def _on_level(self, lv: float) -> None:
        self._peak = max(self._peak, lv)
        self.meter.set_level(lv)

    def _on_done(self, wav, why: str, info) -> None:
        self.button.setText("測試麥克風")
        self.meter.set_level(0.0)
        name = info.get("name") or "這支麥克風"
        pct = min(100, int(self._peak * 400))
        if info.get("missing"):
            prefix = f"找不到「{info['missing']}」，改測 {name}。"
        else:
            prefix = ""
        if why in ("dead_mic", "stalled") or str(why).startswith("open_failed"):
            self.label.setStyleSheet("color: #ef4444;")
            self.label.setText(prefix + (_open_failed_text(why) if str(why).startswith("open_failed")
                                         else _dead_mic_text(name)))
            return
        if wav is None:
            self.label.setStyleSheet("color: #eab308;")
            self.label.setText(prefix + f"{name}：收得到聲音（最大音量 {pct}%），但沒聽到講話。"
                               "請再測一次並對著麥克風說一句話。")
            return
        self.label.setStyleSheet("color: #22c55e;")
        self.label.setText(prefix + f"{name}：收音正常（最大音量 {pct}%）。正在辨識你剛說的話…")
        engine = self.get_engine() or "auto"
        try:
            from core.i18n import i18n
            lang = i18n.get_language()
        except Exception:
            lang = "zh_TW"

        def work():
            try:
                r = voice_input.transcribe(wav, engine=engine, lang=lang, api_manager=self.api)
            except Exception as e:  # noqa: BLE001
                r = {"ok": False, "error": str(e)}
            r["_name"], r["_pct"], r["_prefix"] = name, pct, prefix
            self.sig_text.emit(r)
        threading.Thread(target=work, name="Syntra-MicTestSTT", daemon=True).start()

    def _on_text(self, r) -> None:
        if "_listening" in r:
            self.label.setStyleSheet("color: #ef4444;")
            self.label.setText(f"🎙 正在用「{r['_listening']}」錄 4 秒，請說一句話…")
            return
        base = f"{r['_prefix']}{r['_name']}：收音正常（最大音量 {r['_pct']}%）。"
        if r.get("ok") and r.get("text"):
            self.label.setText(base + f"聽到：「{r['text']}」")
        else:
            self.label.setStyleSheet("color: #eab308;")
            self.label.setText(base + "但辨識失敗：" + str(r.get("error") or "沒聽清楚"))


class VoiceController(QObject):
    sig_toggle = Signal()                 # 全域快捷鍵從別的執行緒呼叫：轉回介面執行緒
    sig_level = Signal(float)
    sig_recorded = Signal(object, str, int)   # wav bytes 或 None、原因、第幾次（舊的結果不理）
    sig_text = Signal(object, int)            # 辨識結果 dict、第幾次
    sig_mic = Signal(object, int)             # 挑好的麥克風、第幾次
    sig_barge = Signal(int)                   # 使用者開口了（念回答時＝插嘴打斷）
    sig_speaking = Signal(bool)               # 開始／停止念（從播放執行緒轉回介面）
    sig_mic_state = Signal(str, object, int)  # 麥克風開好／斷線／接回（voice_input.reconnect）、資料、第幾次
    sig_partial = Signal(str, int)            # 還在講話時先辨識出來的字、第幾次
    sig_ack = Signal(str, int)
    sig_front = Signal(object, object, object)   # 前台的回答：(哪一次, 一段文字 或 None, 最後結果 或 None)

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.state = "idle"               # idle | preparing | listening | thinking
        self.rec: Optional[voice_input.Recorder] = None
        self.btn: Optional[QPushButton] = None
        self._run = 0                     # 每按一次加 1；晚到的舊結果直接丟掉
        self._mic_name = ""
        self._speak_for = None            # 用講的問的那個代理：它回答時念出來
        self._speech = None               # 念回答的 PowerShell 程序
        self._watch = QTimer(self)
        self._watch.setSingleShot(True)
        self._watch.timeout.connect(self._on_watchdog)
        self.sig_toggle.connect(self.toggle)
        self.sig_level.connect(self._on_level)
        self.sig_recorded.connect(self._on_recorded)
        self.sig_text.connect(self._on_text)
        self.sig_mic.connect(self._on_mic)
        sig = getattr(win, "sig_agent_reply", None)
        if sig is not None:
            sig.connect(self._on_agent_reply)
        self.last_text = ""
        self.bar: Optional[VoiceBar] = None
        self.call = False                 # 通話中：講完一直聽下去、念的時候開口就能打斷
        self.muted = False                # 通話中按了靜音：不聽，但還在通話、照樣念回答
        self.speaker = None               # core.voice_live.Speaker（第一次要念才建立）
        self._gate = None
        self._stream = None               # 正在串流念的回答（一句一句念）
        self._mic_info: Optional[Dict[str, Any]] = None   # 通話中沿用同一支麥克風，不用每次重新挑
        self._mic_lost = False            # 麥克風斷線，正在等它回來
        self._mic_box = None              # 「要不要先改用別支」的詢問視窗
        self.sig_mic_state.connect(self._on_mic_state, Qt.QueuedConnection)
        self.sig_barge.connect(self._on_barge)
        self.sig_speaking.connect(self._on_speaking)
        self.sig_front.connect(self._on_front, Qt.QueuedConnection)
        self.sig_ack.connect(self._on_ack, Qt.QueuedConnection)
        self.sig_partial.connect(self._on_partial, Qt.QueuedConnection)
        self.dictating = False            # 語音輸入：字進輸入框讓使用者改，不自動送
        self.btn_mic: Optional[QPushButton] = None
        self._caption = ""                # 通話中正在聽到的字
        self._ghost: Optional[list] = None     # 輸入框裡灰字的範圍 [開始, 結束]
        self._ghost_writing = False
        self.live = None                  # 即時語音通話（ui/live_call_ui.LiveBridge）
        self._listener = None             # 邊聽邊先辨識、先想（core/voice_front）
        self._front: Optional[Dict[str, Any]] = None      # 正在回答的那一句
        tok = getattr(win, "sig_agent_token", None)
        if tok is not None:
            tok.connect(self._on_agent_token)

    # ───────── 按鈕 ─────────
    def attach_button(self, card) -> None:
        lay = None
        for name in ("btn_stop_turn", "btn_send"):
            w = getattr(card, name, None)
            if w is not None and w.parentWidget() is not None:
                lay = _find_layout_of(card.layout(), w)
                if lay is not None:
                    idx = lay.indexOf(w)
                    break
        b = QPushButton("")
        b.setObjectName("btnVoiceInput")
        b.setFixedSize(30, 30)
        b.setCursor(Qt.PointingHandCursor)
        b.setIconSize(QSize(18, 18))
        b.clicked.connect(self.toggle)
        self.btn = b
        self._paint_idle()
        m = QPushButton("")
        m.setObjectName("btnVoiceDictate")
        m.setFixedSize(30, 30)
        m.setCursor(Qt.PointingHandCursor)
        m.setIconSize(QSize(18, 18))
        m.clicked.connect(self.toggle_dictation)
        self.btn_mic = m
        self._paint_mic(False)
        if lay is not None:
            lay.insertWidget(idx, b)
            lay.insertWidget(idx, m)
        card.btn_voice = b
        card.btn_mic = m
        box = getattr(self.win, "input_text", None)
        if box is not None:
            box.textChanged.connect(self._on_box_changed)
        self._attach_bar(card)

    def _attach_bar(self, card) -> None:
        """把提示條放在輸入框正上方（同一個外框裡），錄音時一眼就看得到。"""
        bar = VoiceBar(card.parentWidget() or card)
        bar.btn.clicked.connect(self.stop_only)
        bar.btn_mute.clicked.connect(self.toggle_mute)
        holder = card.parentWidget()
        pl = holder.layout() if holder is not None else None
        if pl is not None and pl.indexOf(card) >= 0:
            pl.insertWidget(pl.indexOf(card), bar)
        else:
            lay = card.layout()
            if lay is not None:
                lay.insertWidget(0, bar)
        self.bar = bar
        fit = getattr(self.win, "_fit_input_area_later", None)
        if fit is not None:
            bar.sig_room.connect(fit)

    # ───────── 語音輸入：灰字即時顯示，停下來可以改 ─────────
    def _paint_mic(self, on: bool) -> None:
        if self.btn_mic is None:
            return
        self.btn_mic.setIcon((_mic_icon("#ffffff") if on else themed_icon(_mic_icon, "#cbd5e1")))
        self.btn_mic.setToolTip("正在聽…再按一次就停" if on else
                                "語音輸入：講的話會先用灰字出現在輸入框，停下來後可以修改，再按送出。")
        self.btn_mic.setStyleSheet(
            "QPushButton#btnVoiceDictate { background: %s; border: 1px solid rgba(255,255,255,0.12);"
            " border-radius: 15px; } QPushButton#btnVoiceDictate:hover { background: %s; }"
            % (("#dc2626", "#b91c1c") if on else ("transparent", "rgba(255,255,255,0.08)")))

    def toggle_dictation(self) -> None:
        if self.dictating:
            if self.state == "listening" and self.rec is not None:
                self.rec.stop()                    # 停下來：辨識完整的一次，字變成可以修改的
            else:
                self._reset("已取消這次語音輸入。")
            return
        if self.call:
            self.end_call()
        elif self.state != "idle":
            self._reset("")
        self.stop_speaking()
        self._stt_plan(ask=True)                   # 第一次先問能不能把聲音送到雲端辨識
        self.dictating = True
        self._paint_mic(True)
        self.start()

    def _partial_worker(self, run: int, engine: str, lang: str, api):
        """回傳給錄音器用的 on_partial：上一次還沒辨識完就跳過這次，不會越積越多。"""
        busy = threading.Event()

        def go(wav: bytes) -> None:
            if busy.is_set() or run != self._run:
                return
            busy.set()

            def work():
                try:
                    r = voice_input.transcribe(wav, engine=engine, lang=lang, api_manager=api)
                    if r.get("ok") and r.get("text"):
                        self.sig_partial.emit(str(r["text"]), run)
                except Exception:
                    pass                           # 途中的只是先看看，失敗就等最後那次
                finally:
                    busy.clear()
            threading.Thread(target=work, name="Syntra-VoicePartial", daemon=True).start()
        return go

    def _on_partial(self, text: str, run: int) -> None:
        if run != self._run or self.state != "listening":
            return
        if self.dictating:
            self._ghost_write(text, final=False)
        elif self.bar is not None:
            self._caption = text
            self.bar.set_caption(text)

    def _ghost_write(self, text: str, final: bool) -> None:
        """把聽到的字放進輸入框（原本打的字不動）。final=False 用灰字；True 變成一般文字。"""
        from PySide6.QtGui import QTextCharFormat, QTextCursor
        box = getattr(self.win, "input_text", None)
        if box is None:
            return
        cur = box.textCursor()
        self._ghost_writing = True
        try:
            if self._ghost is None:
                pos = cur.selectionEnd()
                before = box.toPlainText()[:pos] if pos else ""
                if before and before[-1].isascii() and before[-1].isalnum():
                    cur.setPosition(pos)
                    cur.insertText(" ")
                    pos = cur.position()
                self._ghost = [pos, pos]
            cur.setPosition(self._ghost[0])
            cur.setPosition(self._ghost[1], QTextCursor.KeepAnchor)
            fmt = QTextCharFormat()
            if not final:
                fmt.setForeground(QColor("#8b95a5"))
            cur.insertText(text, fmt)
            self._ghost[1] = cur.position()
            box.setTextCursor(cur)
            box.setCurrentCharFormat(QTextCharFormat())     # 之後自己打的字不要跟著變灰
            if final:
                self._ghost = None
        finally:
            self._ghost_writing = False

    def _ghost_commit(self) -> None:
        """灰字直接變成一般文字（取消、使用者開始改、辨識失敗：已經聽到的字不要弄丟）。"""
        g, self._ghost = self._ghost, None
        box = getattr(self.win, "input_text", None)
        if g is None or box is None:
            return
        from PySide6.QtGui import QTextCharFormat, QTextCursor
        self._ghost_writing = True
        try:
            c = QTextCursor(box.document())
            end = max(0, box.document().characterCount() - 1)
            c.setPosition(0)
            c.setPosition(end, QTextCursor.KeepAnchor)
            c.setCharFormat(QTextCharFormat())
        finally:
            self._ghost_writing = False

    def _on_box_changed(self) -> None:
        """還在聽的時候使用者自己動了輸入框：不再改寫它，也停止聽。"""
        if self._ghost_writing or not self.dictating or self._ghost is None:
            return
        self._reset("🎙 你開始修改了，已停止聽。改好再按送出。")

    def _tip(self) -> str:
        hk = voice_settings(self.win).get("hotkey") or ""
        keys = hk.upper().replace("+", " + ") if hk and hk.lower() not in ("off", "none") else ""
        if voice_settings(self.win).get("call_mode", True):
            first = (f"語音通話（快捷鍵 {keys}）：像講電話一樣一來一回，不用按送出；再按一次掛斷。" if keys
                     else "語音通話：像講電話一樣一來一回，不用按送出；再按一次掛斷。")
        else:
            first = (f"語音對話（快捷鍵 {keys}）：按一下開始聽，說完會自動停，回答會念給你聽。" if keys
                     else "語音對話：按一下開始聽，說完會自動停，回答會念給你聽。")
        return (first + "\n" + "代理正在做事時：說「停」會停下這一輪，說別的會直接插話改方向。"
                + "\n" + "正在念回答時再按一次：打斷它，馬上換你說。")

    def _paint_idle(self) -> None:
        if self.btn is None:
            return
        self.btn.setIcon(themed_icon(_talk_icon, "#cbd5e1"))
        self.btn.setToolTip(self._tip())
        self.btn.setStyleSheet(
            "QPushButton#btnVoiceInput { background: transparent; border: 1px solid rgba(255,255,255,0.12);"
            " border-radius: 15px; } QPushButton#btnVoiceInput:hover { background: rgba(255,255,255,0.08); }")

    def _on_level(self, lv: float) -> None:
        if self.state != "listening":
            return
        if self.bar is not None:
            self.bar.set_level(lv)
            if self.call:
                self._refresh_call_bar()
        if self.btn is None or self.dictating:     # 語音輸入時亮的是麥克風鈕，不是通話鈕
            return
        k = min(1.0, lv * 4.0)
        self.btn.setIcon(_talk_icon("#ffffff", bars=(0.3 + k * 0.4, 0.45 + k * 0.55, 0.6 + k * 0.4,
                                                      0.45 + k * 0.55, 0.3 + k * 0.4)))
        a = int(110 + k * 145)
        self.btn.setStyleSheet(
            f"QPushButton#btnVoiceInput {{ background: rgba(239,68,68,{a / 255:.2f});"
            " border: 2px solid #fca5a5; border-radius: 15px; }")

    # ───────── 流程 ─────────
    def toggle(self) -> None:
        """語音鈕／快捷鍵：
        - 通話中 → 掛斷
        - 設定是「通話模式」（預設）→ 開始通話：講完一直聽下去，念回答時直接開口就能打斷
        - 單次模式：沒在錄就開始聽；正在念回答時按＝打斷它、馬上換你講"""
        if self.call:
            self.end_call()
            return
        self.stop_speaking()
        if self.dictating:
            self._reset("")                        # 從語音輸入換成通話：聽到一半的字留在輸入框
        if self.state == "idle" and voice_settings(self.win).get("call_mode", True):
            self.start_call()
            return
        if self.state == "listening" and self.rec is not None:
            self.rec.stop()
            return
        if self.state in ("preparing", "thinking"):
            self._reset("已取消這次語音輸入。")      # 卡住時再按一次就能取消，不會不理你
            return
        self.start()

    # ───────── 通話 ─────────
    def start_call(self) -> None:
        self.call, self.muted = True, False
        self._mic_info = None
        self._speak_for = getattr(self.win, "active_agent_id", None)
        if self._start_live():
            return
        self._start_classic_call()

    def _start_live(self) -> bool:
        """接的服務商有即時語音模型：整段通話交給它。沒有、不同意或沒網路就回 False，走一般通話。"""
        cfg = voice_settings(self.win)
        if not cfg.get("live", True) or cfg.get("engine") == "local" or not self._speak_for:
            return False
        try:
            from core import live_call
            from core.live_vendors import pick
            cands = pick(live_call.candidates(getattr(self.win, "api_manager", None)), str(cfg.get("live_vendor") or ""))
        except Exception:
            return False
        if not cands or not self._live_ok(cfg, cands[0]):
            return False
        from ui.live_call_ui import LiveBridge
        self._run += 1
        self.state = "preparing"
        self._caption = ""
        self.live = LiveBridge(self)
        self._refresh_call_bar()
        self.live.start(str(cfg.get("mic") or ""), str(cfg.get("live_voice") or ""),
                        voice_input._lang(self._lang_code())[3], cands[0]["vid"])
        return True

    def _live_ok(self, cfg: Dict[str, Any], cand: Dict[str, Any]) -> bool:
        """聲音只會傳給你同意過的那幾家：換了服務商就再問一次。"""
        agreed = list(cfg.get("live_consent_vendors") or [])
        if cfg.get("live_consent") is False:
            return False
        if cand["vid"] in agreed:
            return True
        name = cand["name"]
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self.win)
        box.setWindowTitle("語音通話")
        box.setIcon(QMessageBox.Question)
        box.setText(f"要用 {name} 的即時語音通話嗎？")
        box.setInformativeText("自然人聲、一來一回像講電話，代理做事時也能聊天和問進度。\n\n"
                               "通話期間麥克風的聲音、最近的對話和代理的結果會即時傳給這家服務商；Syntra 不會存下錄音。"
                               "按「靜音」就不會送出你的聲音。之後可以在「設定 → 語音」改。")
        yes = box.addButton("用即時語音（建議）", QMessageBox.AcceptRole)
        box.addButton("用一般通話", QMessageBox.RejectRole)
        box.setDefaultButton(yes)
        box.exec()
        ok = box.clickedButton() is yes
        self._save({"live_consent": ok, "live_consent_vendors": agreed + [cand["vid"]] if ok else agreed})
        return ok

    def _live_closed(self, reason: str) -> None:
        """即時語音自己結束了（正常掛斷不會走到這裡）。"""
        live, self.live = self.live, None
        if live is not None:
            live.close()
        self._mic_state_clear()
        self.state = "idle"
        if not self.call:
            return
        print(f"[voice] 即時語音結束：{reason}")
        if reason in ("stalled", "mic_gone") or reason.startswith(("open_failed", "error:")):
            self.call = False
            self._fail(reason, self._run)
            return
        self._toast("即時語音目前接不上，這次先改用一般通話。", error=True)
        self._start_classic_call()

    def _warn_dead_mic(self) -> None:
        self._toast(_dead_mic_text(self._mic_name or "這支麥克風"), error=True)

    @staticmethod
    def _lang_code() -> str:
        try:
            from core.i18n import i18n
            return i18n.get_language()
        except Exception:
            return "zh_TW"

    def _start_classic_call(self) -> None:
        self._mic_info = None
        try:                                       # 念的程序先開好，第一句才不用等
            self._ensure_speaker().warm()
        except Exception:
            pass
        try:                                       # 先找出現在最快、真的能用的模型（不送任何你講的內容）
            from core import voice_front
            if voice_settings(self.win).get("fast_talk", True) and self._speak_for:
                self.win.async_worker.submit(voice_front.warm(
                    self.win.agent_brain, self.win._voice_front_model(self._speak_for)))
        except Exception:
            pass
        self.start()

    # ───────── 前台：邊聽邊先想 ─────────
    def _stt_plan(self, ask: bool) -> tuple:
        """(辨識引擎, 語言, api_manager)。ask=False 時不跳出詢問視窗，沒同意過就用本機。"""
        cfg = voice_settings(self.win)
        engine = cfg.get("engine") or "auto"
        api = getattr(self.win, "api_manager", None)
        if engine in ("cloud", "auto"):
            cands = voice_input.cloud_candidates(api) if api is not None else []
            if not cands:
                engine = "local"
            elif not (self._cloud_ok(cfg, cands[0]["name"]) if ask else cfg.get("cloud_consent") is True):
                engine = "local"                  # 不同意把聲音送到服務商：一律本機
        try:
            from core.i18n import i18n
            lang = i18n.get_language()
        except Exception:
            lang = "zh_TW"
        return engine, lang, api

    def _make_listener(self):
        """只在已經同意用雲端辨識時才邊聽邊先辨識；本機辨識太慢，先做沒有好處。"""
        engine, lang, api = self._stt_plan(ask=False)
        if engine == "local":
            return None
        from core import voice_front
        aid = getattr(self.win, "active_agent_id", None)
        model = self.win._voice_front_model(aid)      # 先在介面執行緒讀好（背景執行緒不碰介面元件）
        return voice_front.Listener(
            lambda wav: voice_input.transcribe(wav, engine=engine, lang=lang, api_manager=api),
            lambda text, attempt: self._think_ahead(aid, text, attempt, lang, model))

    def _think_ahead(self, aid, text: str, attempt, lang: str, model: Optional[str]):
        """先請前台模型想（還不會念、不會寫進對話）。要動手或要查資料的不讓前台猜。回傳可取消的 future。"""
        from core import voice_front
        win = self.win
        cfg = voice_settings(win)
        if not cfg.get("fast_talk", True) or not cfg.get("auto_send", True) or not win._voice_front_ready(aid):
            return None
        if text.strip().lower().rstrip("。.!！") in _HANGUP_WORDS or voice_front.needs_agent(text):
            return None
        guard = getattr(win.agent_brain, "security_guard", None)
        if guard is not None and guard.is_credential_leak_attempt(text)[0]:
            return None
        ctx = [dict(m) for m in win.agent_slots[aid].messages if m.get("text")][-6:]
        return win.async_worker.submit(voice_front.think(
            win.agent_brain, text, attempt, ctx, voice_input._lang(lang)[3], model))

    def _adopt_front(self, attempt, text: str) -> bool:
        """確定講完了：採用已經在想的答案。"""
        aid = getattr(self.win, "active_agent_id", None)
        if attempt is None or not attempt.thinking or not self.win._voice_front_ready(aid):
            return False
        from core import voice_front, voice_live
        self._drop_front()
        self._speak_for = aid
        f = {"aid": aid, "question": text, "attempt": attempt, "marker": voice_front.Marker(),
             "stream": voice_live.SentenceStream(quick_start=True), "text": ""}
        self._front = f
        attempt.commit(lambda chunk, res: self.sig_front.emit(f, chunk, res))
        return True

    def _drop_listener(self) -> None:
        li, self._listener = self._listener, None
        if li is not None:
            li.on_resume()                         # 還沒講完就取消／靜音：先辨識、先想的都作廢

    def _drop_front(self) -> None:
        """使用者插話／掛斷：停下前台，已經講出來的部分留在對話裡。"""
        f, self._front = self._front, None
        if f is None:
            return
        f["attempt"].cancel()
        self.win._record_voice_exchange(f["aid"], f["question"], f["text"].strip())

    def _on_front(self, f, chunk, res) -> None:
        if f is not self._front:
            return
        speak = bool(voice_settings(self.win).get("speak_reply", True))
        sents = []
        if chunk:
            piece = f["marker"].feed(chunk)
            f["text"] += piece
            sents = f["stream"].feed(piece)
        if res is not None:
            f["text"] += f["marker"].buf              # 太短、一直沒辦法判斷是不是標記的尾巴
            sents += f["stream"].feed(f["marker"].buf) + f["stream"].flush()
        if speak:
            for x in sents:
                self._ensure_speaker().say(x)
        if res is None:
            return
        self._front = None
        answer = f["text"].strip()
        if f["marker"].kind == "delegate" or not answer:       # 要動手，或前台沒回應：交給完整代理
            self._send_to_agent(f["question"])
            return
        self.win._record_voice_exchange(f["aid"], f["question"], answer)

    def _say_ack(self, body: str) -> None:
        """請快的模型用一句話具體回應（「好，我來寄信給小明」）；2.5 秒沒有就用固定的一句。"""
        win, aid, run = self.win, self._speak_for or self.win.active_agent_id, self._run
        lang, model = voice_input._lang(self._lang_code())[3], win._voice_front_model(aid)

        async def go():
            from core import voice_front
            self.sig_ack.emit(await voice_front.ack(win.agent_brain, body, lang, model), run)
        try:
            win.async_worker.submit(go())
        except Exception:
            self._ensure_speaker().say(_ack())

    def _on_ack(self, text: str, run: int) -> None:
        if self.call and self.live is None and not self._is_speaking():
            self._ensure_speaker().say(text or _ack())

    def _send_to_agent(self, body: str) -> None:
        win = self.win
        self._speak_for = win.active_agent_id
        try:
            win.send_current_prompt(body, from_voice=True)
        except TypeError:
            win.send_current_prompt(body)

    def end_call(self, toast: str = "") -> None:
        self.call, self.muted = False, False
        self._mic_info = None
        live, self.live = self.live, None
        if live is not None:
            live.close()
        self._drop_front()
        self.stop_speaking()
        self._reset(toast or "📞 已結束語音通話")

    def toggle_mute(self) -> None:
        if not self.call:
            return
        self.muted = not self.muted
        if self.live is not None:
            self.live.set_muted(self.muted)
            self._refresh_call_bar()
            return
        if self.muted:
            self._mic_state_clear()
            self._run += 1                         # 正在錄的那段丟掉
            self._drop_listener()
            self._watch.stop()
            if self.rec is not None and self.rec.running:
                self.rec.stop()
            self.state = "idle"
            self._paint_idle()
            self._refresh_call_bar()
        else:
            self.start()

    def _listen_again(self) -> None:
        if self.call and not self.muted and self.state == "idle":
            self.start()

    def _hold(self) -> bool:
        """通話中「不算在等你講話」的時候：正在念回答、代理正在做事。"""
        try:
            return bool((self.speaker is not None and self.speaker.busy()) or self._agent_busy())
        except Exception:
            return False

    def _refresh_call_bar(self) -> None:
        if not self.call or self.bar is None:
            return
        mute = "取消靜音" if self.muted else "靜音"
        if self.muted:
            sub = "🔇 已靜音（還在通話中，回答照樣會念）"
            color = "#94a3b8"
        elif self.state == "thinking":
            sub = "辨識中…"
            color = "#5B8CFF"
        elif self._is_speaking():
            sub = "正在念回答（直接開口就能打斷）"
            color = "#22c55e"
        elif self._agent_busy():
            sub = "代理處理中（可以直接插話，也可以打字）"
            color = "#eab308"
        elif self.state == "preparing":
            sub = "準備麥克風…"
            color = "#eab308"
        else:
            sub = "請說（也可以打字）"
            color = "#ef4444"
        try:
            from ui.ui_translate import tr
        except Exception:
            tr = str  # noqa: E731
        title = tr("📞 通話中 · ") + tr(sub)                # 兩段各自翻好再接（整句不在翻譯表裡）
        if self._mic_lost:
            title, color = tr("📞 通話中 · ") + tr("麥克風斷線，等它恢復…"), "#eab308"
        elif self.live is not None and not self.muted and self.state == "preparing":
            title = tr("📞 通話中 · ") + tr("接通中…")
        if self.state != "listening":
            self._caption = ""
        if self.bar.title.text() != title or self.bar.btn_mute.text() != mute or self.bar.isHidden():
            self.bar.show_state(title, self._caption or self._mic_name, "掛斷", meter=not self.muted and self.state == "listening",
                                color=color, timer=True, mute=mute, keep_timer=True)

    def _on_barge(self, run: int) -> None:
        if run != self._run:
            return
        self._drop_front()
        if self.speaker is not None and self.speaker.busy():
            self.speaker.stop()                    # 你一開口就閉嘴（跟人講話一樣）
            if self._stream is not None:
                self._stream = None                # 剩下沒念的不念了

    def _on_speaking(self, on: bool) -> None:
        if self.call:
            self._refresh_call_bar()
            return
        if on:
            self._bar("🔊 正在念回答…", "", "停止", color="#22c55e")
        elif self.state == "idle" and self.bar is not None:
            self.bar.hide_bar()

    def on_user_typed(self) -> None:
        """使用者打字送出：正在念就停（換你說話了）；通話中打字的回答也照樣念出來。"""
        if self.dictating:
            self._reset("")                        # 還在聽就按了送出：以送出的內容為準，不再補字
        self._drop_front()
        self.stop_speaking()
        if self.call:
            self._speak_for = getattr(self.win, "active_agent_id", None)

    def stop_only(self) -> None:
        """提示條上的「停止／取消」（通話中是「掛斷」）：只停下現在這件事，不會開始新的錄音。"""
        if self.call:
            self.end_call()
            return
        if self.state == "listening" and self.rec is not None:
            self.rec.stop()
        elif self.state in ("preparing", "thinking"):
            self._reset("已取消這次語音輸入。")
        else:
            self.stop_speaking()

    def start(self) -> bool:
        self._run += 1
        run = self._run
        self.state = "preparing"
        if self.btn is not None and not self.dictating:
            self.btn.setIcon(_talk_icon("#ffffff"))
            self.btn.setToolTip("準備麥克風…再按一次取消")
        self._status("🎙 準備麥克風…", 0)
        if self.call:
            self._refresh_call_bar()
        else:
            self._bar("🎙 準備麥克風…", "", "取消", color="#eab308")
        self._arm(DICTATE_MAX_S + 20 if self.dictating else LISTEN_WATCHDOG_S)
        if self.call and self._mic_info is not None:
            QTimer.singleShot(0, lambda info=dict(self._mic_info): self._on_mic(info, run))
            return True
        pref = str(voice_settings(self.win).get("mic") or "")

        def pick():
            try:
                info = voice_input.pick_microphone(pref)
            except Exception as e:  # noqa: BLE001
                info = {"device": voice_input.WAVE_MAPPER, "name": "Windows 預設麥克風", "switched_from": "",
                        "dead": False, "error": str(e)}
            self.sig_mic.emit(info, run)
        threading.Thread(target=pick, name="Syntra-VoicePick", daemon=True).start()
        return True

    def _on_mic(self, info, run: int) -> None:
        if run != self._run or self.state != "preparing":
            return
        self._mic_name = info.get("name") or ""
        if voice_input.microphone_count() <= 0 and not info.get("pinned"):
            self._fail("no_mic", run)
            return
        if info.get("dead"):
            self._reset("")
            self._toast(_dead_mic_text(self._mic_name), error=True)
            return
        self._tell_switched(info)
        auto = {"mic_name": "" if info.get("device") == voice_input.WAVE_MAPPER else self._mic_name,
                "on_mic": lambda kind, x: self.sig_mic_state.emit(kind, x, run)}      # 斷線自動接回
        dev = int(info.get("device", voice_input.WAVE_MAPPER))
        partial = self._partial_worker(run, *self._stt_plan(ask=False))
        if self.dictating:
            self.rec = voice_input.Recorder(on_level=self.sig_level.emit,
                                            on_done=lambda wav, why: self.sig_recorded.emit(wav, why, run),
                                            device=dev, silence_stop_s=2.5, max_s=float(DICTATE_MAX_S),
                                            start_timeout_s=10.0, on_partial=partial, **auto)
        elif self.call:
            self._mic_info = dict(info, switched_from="")
            self._ensure_speaker()
            self._listener = self._make_listener()
            self.rec = voice_input.Recorder(on_level=self.sig_level.emit,
                                            on_done=lambda wav, why: self.sig_recorded.emit(wav, why, run),
                                            device=dev, start_timeout_s=CALL_IDLE_S, silence_stop_s=1.0,
                                            gate=self._gate, hold=self._hold, listener=self._listener,
                                            on_partial=partial,
                                            on_speech_start=lambda: self.sig_barge.emit(run), **auto)
            self._watch.stop()                    # 通話中一直聽：逾時由錄音器自己的「多久沒講話」管
        else:
            self.rec = voice_input.Recorder(on_level=self.sig_level.emit,
                                            on_done=lambda wav, why: self.sig_recorded.emit(wav, why, run),
                                            device=dev, **auto)
        self.state = "listening"
        if self.btn is not None and not self.dictating:
            self.btn.setToolTip("正在聽…說完會自動停，再按一次也能停")
            self._on_level(0.0)
        self._status("🎙 正在聽…說完會自動停（再按一次也能停）", 0)
        if self.call:
            self._refresh_call_bar()
        elif self.dictating:
            self._bar("🎙 語音輸入中…停下來就可以修改", self._mic_name, "停止", meter=True, timer=True)
        else:
            self._bar("🎙 正在聽…說完會自動停", self._mic_name, "停止", meter=True, timer=True)
        if not self.rec.start():
            self._fail("no_mic", run)

    # ───────── 麥克風斷線自動接回 ─────────
    def _tell_switched(self, info: Dict[str, Any]) -> None:
        if info.get("switched_from"):
            self._toast(f"🎙 {info['switched_from']} 收不到聲音，這次改用「{info.get('name') or ''}」。"
                        "（可以到「設定 → 語音」固定用哪一支）")

    def _on_mic_state(self, kind: str, info: Dict[str, Any], run: int) -> None:
        if run != self._run or self.state == "idle":
            return                                 # 已經停止或掛斷：晚到的通知不理
        name = str(info.get("name") or "")
        if kind in ("open", "back"):
            self._mic_name = name or self._mic_name
            if self.call and name:                 # 下一句也用同一支；記名稱，重接後編號變了也找得到
                self._mic_info = {"device": info.get("device"), "name": name, "pinned": True}
        if kind == "lost":
            self._mic_lost = True
            self._watch.stop()                     # 等它回來有自己的時間上限，不要被「錄音太久」取消掉
            self._toast(f"🎙 「{name or self._mic_name}」斷線了，恢復後會自動繼續，不用重按。", error=True)
        elif kind == "ask":
            self._ask_other_mic(name, str(info.get("other") or ""))
            return
        elif kind == "back":
            self._mic_state_clear()
            if not self.call:
                self._arm(DICTATE_MAX_S + 20 if self.dictating else LISTEN_WATCHDOG_S)
            self._toast(f"🎙 已改用「{name}」，請繼續說。" if info.get("switched")
                        else f"🎙 「{name or self._mic_name}」已恢復，請繼續說。")
        if self.call:
            self._refresh_call_bar()
        elif self._mic_lost:
            self._bar("🎙 麥克風斷線，等它恢復…", self._mic_name, "停止", color="#eab308")
        elif kind == "back":
            self._bar("🎙 語音輸入中…停下來就可以修改" if self.dictating else "🎙 正在聽…說完會自動停",
                      self._mic_name, "停止", meter=True, timer=True)

    def _ask_other_mic(self, name: str, other: str) -> None:
        """斷線一段時間還沒恢復：問要不要先改用別支。原本那支恢復了，視窗會自己關掉。"""
        if not self._mic_lost or not other or self._mic_box is not None:
            return
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self.win)
        box.setWindowTitle("麥克風斷線")
        box.setIcon(QMessageBox.Question)
        box.setText(f"「{name or self._mic_name}」還沒恢復，要先改用「{other}」嗎？")
        box.setInformativeText("只有這次會改用，設定不會變。選「繼續等」的話，原本的麥克風恢復後會自動接回。")
        yes = box.addButton("改用這支", QMessageBox.AcceptRole)
        box.addButton("繼續等", QMessageBox.RejectRole)
        box.setWindowModality(Qt.NonModal)         # 不擋住打字
        box.setAttribute(Qt.WA_DeleteOnClose)

        def clicked(b):
            self._mic_box = None
            if b is not yes or not self._mic_lost:
                return
            if self.live is not None:
                self.live.use_microphone(other)
            elif self.rec is not None:
                self.rec.switch_to = other
        box.buttonClicked.connect(clicked)
        self._mic_box = box
        box.show()

    def _mic_state_clear(self) -> None:
        self._mic_lost = False
        box, self._mic_box = self._mic_box, None
        if box is not None:
            try:
                box.close()
            except RuntimeError:
                pass

    def _fail(self, why: str, run: int) -> None:
        if run != self._run:
            return
        if why == "dead_mic":
            msg = _dead_mic_text(self._mic_name or "這支麥克風")
        elif str(why).startswith("open_failed"):
            msg = _open_failed_text(why) if voice_input.microphone_count() > 0 else _ERRORS["no_mic"]
        elif str(why).startswith("error:"):
            msg = "錄音出錯：" + str(why)[6:]
        else:
            msg = _ERRORS.get(why) or "錄音失敗，再試一次。"
        self._reset("")
        self._toast(msg, error=why != "no_speech")

    def _on_recorded(self, wav, why: str, run: int) -> None:
        if run != self._run or self.state != "listening":
            return
        if wav is None:
            if self.call and why == "no_speech":
                self.end_call("📞 很久沒有人說話，已自動結束語音通話。")
                return
            if self.call and why == "manual":
                return
            if self.call:
                self.call = False
            self._fail(why, run)
            return
        self.state = "thinking"
        self._paint_idle()
        self.btn and self.btn.setToolTip("辨識中…再按一次取消")
        try:
            from ui import busy
            busy.start(self.btn_mic if self.dictating else self.btn)
        except Exception:
            pass
        self._status("🎙 辨識中…", 0)
        if self.call:
            self._refresh_call_bar()
        else:
            self._bar("🎙 辨識中…", "", "取消", color="#5B8CFF")
        self._arm(THINK_WATCHDOG_S)
        engine, lang, api = self._stt_plan(ask=True)
        listener, self._listener = self._listener, None
        ahead = listener.take() if listener is not None else None      # 停頓時已經先辨識的那一次

        def work():
            try:
                if ahead is not None and ahead.done.wait(25.0) and (ahead.result or {}).get("ok"):
                    self.sig_text.emit(dict(ahead.result, ahead=ahead), run)
                    return
                r = voice_input.transcribe(wav, engine=engine, lang=lang, api_manager=api)
            except Exception as e:  # noqa: BLE001  辨識出錯也一定要回報，不能卡在「辨識中」
                r = {"ok": False, "text": "", "engine": engine, "error": f"語音辨識出錯：{e}"}
            self.sig_text.emit(r, run)
        threading.Thread(target=work, name="Syntra-VoiceSTT", daemon=True).start()

    def _on_text(self, r: Dict[str, Any], run: int) -> None:
        if run != self._run or self.state != "thinking":
            return
        if self.dictating:
            if r.get("ok"):
                self._ghost_write(str(r["text"]), final=True)
                self._reset("🎙 可以直接修改，好了再按送出。")
                self.win.input_text.setFocus()
            else:
                had = self._ghost is not None
                self._reset("")                    # 途中聽到的灰字會留下來
                self._toast("最後一次辨識失敗，先保留剛才聽到的字，請檢查一下。" if had
                            else (r.get("error") or "沒聽清楚，再說一次"), error=True)
            return
        self._reset("")
        if not r.get("ok"):
            if not (self.call and r.get("engine") == "noise"):       # 通話中的雜音：當作沒發生，繼續聽
                self._toast(r.get("error") or "沒聽清楚，再說一次", error=True)
            self._listen_again()
            return
        ahead = r.get("ahead")
        if self.handle_text(r["text"], engine=r.get("engine", ""), ahead=ahead) != "front" and ahead is not None:
            ahead.cancel()                         # 這句走別條路（插話、交給代理…）：先想的不要了
        self._listen_again()

    def _arm(self, seconds: float) -> None:
        self._watch.start(int(seconds * 1000))

    def _on_watchdog(self) -> None:
        if self.state == "idle":
            return
        what = {"preparing": "麥克風一直沒準備好", "listening": "錄音一直沒結束",
                "thinking": "語音辨識太久沒回應"}.get(self.state, "語音輸入沒有回應")
        if self.rec is not None:
            self.rec.stop()
        if self.call:
            self.call, self.muted = False, False
        self._reset("")
        self._toast(f"🎙 {what}，已取消，請再按一次重說。", error=True)

    def _reset(self, toast: str) -> None:
        """回到可以再按的狀態（任何錯誤、取消、逾時都走這裡）。"""
        self._run += 1                 # 之後才到的舊結果一律不理
        self._mic_state_clear()
        if self.dictating:
            self.dictating = False
            self._ghost_commit()
            self._paint_mic(False)
        self._caption = ""
        self._drop_listener()
        self._watch.stop()
        if self.rec is not None and self.rec.running:
            self.rec.stop()
        self.state = "idle"
        try:
            from ui import busy
            busy.stop(self.btn)
            busy.stop(self.btn_mic)
        except Exception:
            pass
        self._paint_idle()
        self._status("", 1)
        if self.call:
            self._refresh_call_bar()
        elif self.bar is not None and not self._is_speaking():
            self.bar.hide_bar()
        if toast:
            self._toast(toast)

    def _cloud_ok(self, cfg: Dict[str, Any], name: str) -> bool:
        """第一次要把聲音送到服務商前問一次，記住答案。"""
        if cfg.get("cloud_consent") is True:
            return True
        if cfg.get("cloud_consent") is False:
            return False
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self.win)
        box.setWindowTitle("語音辨識")
        box.setIcon(QMessageBox.Question)
        box.setText(f"要用 {name} 的模型辨識你說的話嗎？")
        box.setInformativeText("比較準（中英夾雜、專有名詞、有雜音時差很多），但錄音會傳給 {0} 辨識，"
                               "辨識完 Syntra 不會留下錄音。\n\n選「只用這台電腦」：聲音不會離開電腦，"
                               "改用 Windows 內建辨識（比較不準）。之後可以在「設定 → 語音」改。".format(name))
        yes = box.addButton(f"用 {name}（建議）", QMessageBox.AcceptRole)
        box.addButton("只用這台電腦", QMessageBox.RejectRole)
        box.setDefaultButton(yes)
        box.exec()
        ok = box.clickedButton() is yes
        self._save({"cloud_consent": ok})
        return ok

    def _save(self, patch: Dict[str, Any]) -> None:
        try:
            sm = self.win.settings_manager
            v = dict(sm.get_raw().get("voice") or {})
            v.update(patch)
            sm.update_settings({"voice": v})
        except Exception as e:
            print(f"[voice] 設定存不了：{e}")

    def _agent_busy(self) -> bool:
        win = self.win
        fut = getattr(win, "_turn_by_agent", {}).get(getattr(win, "active_agent_id", None))
        return fut is not None and not fut.done()

    def handle_text(self, text: str, engine: str = "", ahead=None) -> str:
        """回傳處理方式：stop／steer／send／front／fill／empty（測試也用這個）。"""
        win = self.win
        self.last_text = text
        kind, body = voice_input.classify(text, self._agent_busy())
        name = ""
        try:
            name = win._agent_display_name(win.active_agent_id)
        except Exception:
            pass
        if kind == "empty":
            self._toast("沒聽清楚，再說一次", error=True)
            return kind
        if self.call and body.strip().lower().rstrip("。.!！") in _HANGUP_WORDS:
            QTimer.singleShot(0, lambda: self.end_call())
            return "hangup"
        if kind == "stop":
            win._cancel_active_turn()
            self._speak_for = None
            self._toast(f"🎙 「{text}」→ 已停下 {name} 這一輪")
            return kind
        if kind == "steer" and hasattr(win, "_dispatch_busy_message"):
            win._dispatch_busy_message(win.active_agent_id, body)   # 同打字：插話／先回答／排在後面
            self._speak_for = win.active_agent_id
            self._toast(f"🎙 傳給 {name}：「{body}」")
            return kind
        if kind == "steer":
            slot = win.agent_slots.get(win.active_agent_id)
            if slot is not None and hasattr(slot, "enqueue_prompt"):
                slot.enqueue_prompt(body, steer_now=True)     # 直接併進正在做的這一輪
                try:
                    win._note_interjection(win.active_agent_id, body, absorbed=False)
                    win._refresh_queue_card()
                except Exception:
                    pass
                self._speak_for = win.active_agent_id
                self._toast(f"🎙 插話給 {name}：「{body}」")
                return kind
        cfg = voice_settings(win)
        if not cfg.get("auto_send", True):
            box = getattr(win, "input_text", None)
            if box is not None:
                cur = box.toPlainText()
                box.setPlainText((cur + (" " if cur and not cur.endswith(" ") else "") + body) if cur else body)
                box.setFocus()
            self._toast(f"🎙 聽到：「{body}」（按送出才會傳給 {name}）")
            return "fill"
        if self.call and self._adopt_front(ahead, body):
            return "front"
        if self.call and cfg.get("fast_talk", True) and cfg.get("speak_reply", True):
            self._say_ack(body)                    # 代理要準備幾秒：先應一聲，不要讓你對著安靜的電話等
        self._send_to_agent(body)
        self._toast(f"🎙 傳給 {name}：「{body}」")
        return "send"

    # ───────── 念出回答 ─────────
    def _culture(self) -> str:
        try:
            from core.i18n import i18n
            return voice_input._lang(i18n.get_language())[2]
        except Exception:
            return "zh-TW"

    def _ensure_speaker(self):
        from core import voice_live
        cul = self._culture()
        if self.speaker is not None and getattr(self.speaker, "culture", cul) != cul:
            self.speaker.close()
            self.speaker = None
        if self.speaker is None:
            self.speaker = voice_live.Speaker(cul, on_state=self.sig_speaking.emit)
            self._gate = voice_live.EchoGate(self.speaker)
        return self.speaker

    def _wants_speech(self, aid) -> bool:
        return self.live is None and bool(aid) and aid == self._speak_for and bool(voice_settings(self.win).get("speak_reply", True))

    def _on_agent_token(self, aid: str, chunk: str) -> None:
        """邊想邊念：模型一寫完一句就開始念，不用等整段回答。"""
        if not self._wants_speech(aid) or aid in getattr(self.win, "_just_stopped", ()):
            return
        from core import voice_live
        if self._stream is None:
            self._stream = voice_live.SentenceStream()
        sents = self._stream.feed(chunk)
        if sents:
            sp = self._ensure_speaker()
            for x in sents:
                sp.say(x)

    def _on_agent_reply(self, res) -> None:
        try:
            aid = res.get("agent_id")
        except Exception:
            return
        if not aid or aid != self._speak_for:
            return
        if self.live is not None:
            self.live.agent_reported(res)          # 由即時語音用講的告訴你，不用內建聲音念
            return
        stream, self._stream = self._stream, None
        if not self.call:
            self._speak_for = None
        if res.get("cancelled") or not voice_settings(self.win).get("speak_reply", True):
            return
        if stream is not None and stream.spoken_any:
            rest = stream.flush()                 # 已經邊寫邊念了：只補念最後還沒念的那句
            if rest:
                sp = self._ensure_speaker()
                for x in rest:
                    sp.say(x)
            return
        self.speak(str(res.get("reply") or ""))

    def speak(self, text: str) -> bool:
        """用 Windows 內建語音念出一段話（一句一句合成、播放；跟介面語言一樣的聲音）。"""
        text = speakable(text)
        if not text:
            return False
        from core import voice_live
        st = voice_live.SentenceStream()
        sents = st.feed(text) + st.flush()
        if not sents:
            return False
        try:
            sp = self._ensure_speaker()
        except Exception as e:  # noqa: BLE001
            print(f"[voice] 念不出來：{e}")
            return False
        sp.stop()
        for x in sents:
            sp.say(x)
        self._status("🔊 正在念回答…（按語音鈕可以停）", 8000)
        return True

    def stop_speaking(self) -> None:
        if self.speaker is not None:
            self.speaker.stop()
        self._stream = None
        p, self._speech = self._speech, None          # 舊版單次念的程序（相容）
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass
        if self.state == "idle" and self.bar is not None and not self.call:
            self.bar.hide_bar()

    def shutdown(self) -> None:
        """程式關閉時：停掉錄音、念的程序。"""
        self.call = False
        live, self.live = self.live, None
        if live is not None:
            live.close()
        try:
            if self.rec is not None and self.rec.running:
                self.rec.stop()
        except Exception:
            pass
        if self.speaker is not None:
            self.speaker.close()
            self.speaker = None

    # ───────── 提示 ─────────
    def _status(self, text: str, ms: int) -> None:
        try:
            if text:
                self.win.statusBar().showMessage(text, ms)
            else:
                self.win.statusBar().clearMessage()
        except Exception:
            pass

    def _bar(self, title: str, detail: str = "", button: str = "停止", meter: bool = False,
             color: str = "#ef4444", timer: bool = False) -> None:
        if self.bar is not None:
            self.bar.show_state(title, detail, button, meter=meter, color=color, timer=timer)

    def _is_speaking(self) -> bool:
        if self.live is not None:
            return self.live.speaking()
        if self.speaker is not None and self.speaker.busy():
            return True
        p = self._speech
        return p is not None and p.poll() is None

    def _toast(self, text: str, error: bool = False) -> None:
        try:
            from ui.shell_v2 import show_toast
            show_toast(self.win, text, level="error" if error else "info")
            return
        except Exception:
            pass
        self._status(text, 6000)


def speakable(text: str, limit: int = 700) -> str:
    """把回答整理成適合念的文字：去掉程式碼、網址、Markdown 符號、表格，太長只念前面。"""
    import re
    try:   # 念出來的補充說明也要跟介面語言一樣（顯示時翻譯管不到念出來的字）
        from ui.ui_translate import tr
    except Exception:
        tr = str  # noqa: E731
    t = re.sub(r"<[^>]+>", " ", text or "")
    t = re.sub(r"```[\s\S]*?```", tr("（程式碼略過）"), t)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", tr("（網址）"), t)
    t = "\n".join(ln for ln in t.splitlines() if not re.match(r"^\s*\|?[\s:\-|]+\|?\s*$", ln))   # 表格分隔線
    t = t.replace("|", "，")
    t = re.sub(r"^\s{0,3}(#{1,6}|[-*+]|\d+[.)])\s+", "", t, flags=re.M)
    t = re.sub(r"[*_~>#]+", "", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{2,}", "\n", t).strip()
    if len(t) > limit:
        cut = max(t.rfind(ch, 0, limit) for ch in "。！？.!?\n")
        t = (t[: cut + 1] if cut > limit // 2 else t[:limit]) + tr("……其他內容請看畫面。")
    return t


def _find_layout_of(lay, w):
    if lay is None:
        return None
    if lay.indexOf(w) >= 0:
        return lay
    for i in range(lay.count()):
        it = lay.itemAt(i)
        sub = it.layout()
        if sub is not None:
            r = _find_layout_of(sub, w)
            if r is not None:
                return r
    return None


def install(win) -> Optional[VoiceController]:
    if not feature_enabled():
        return None
    card = getattr(win, "chat_input_card", None)
    if card is None or getattr(win, "voice", None) is not None:
        return getattr(win, "voice", None)
    vc = VoiceController(win)
    vc.attach_button(card)
    win.voice = vc
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(vc.shutdown)      # 結束程式時把錄音、念的程序都收掉
    except Exception:
        pass
    return vc
