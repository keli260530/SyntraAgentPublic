"""AI 連線視窗：同意說明、產生金鑰、連線教學。按了立刻生效，不用另外儲存設定。

沒有按下「同意並開啟」以前，Syntra 不會監聽、不會開公開網址，也產生不了金鑰。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from core import ai_bridge


STATE_TEXT = {      # 顯示文字放這裡才會跟著介面語言翻譯
    "off": "沒有啟用",
    "need_consent": "要先看過說明並同意，才會啟動",
    "no_key": "已啟動。產生第一把金鑰後才會開公開網址",
    "local": "只有這台電腦連得到，還沒有公開網址",
    "connecting": "正在開 Cloudflare 臨時通道…",
    "need_tunnel": "需要免費的 Cloudflare Tunnel 才能從外面連進來。安裝指令：winget install --id Cloudflare.cloudflared",
    "ready": "臨時網址已開好（Syntra 重開後網址會變，要到 AI 那邊更新）",
    "ready_fixed": "使用你自己的固定網址",
    "error": "通道中斷，會自動重新連線",
    "error_port": "本機連接埠被其他程式占用，連線開不起來",
    "error_url": "固定網址要用 https:// 開頭",
}


class ConsentDialog(QDialog):
    """要自己勾選才按得下去。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("開啟 AI 連線前，請先確認")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        text = QLabel(
            "開啟後，你連上的 AI（例如 Grok Bot、Muse）可以交代這台電腦的 Syntra 做事。\n\n"
            "會發生什麼事：\n"
            "• Syntra 會在這台電腦開一個只收金鑰的連線，並透過 Cloudflare 或你自己的網址連到網路。\n"
            "• 你交代的內容、進度和結果會傳給那個 AI 的公司，也會經過 Cloudflare。\n"
            "• 結果裡認得出來的密碼和金鑰會先遮掉，但檔案內容、姓名等資料不一定認得出來。\n\n"
            "Syntra 會怎麼保護你：\n"
            "• 每個 AI 一把自己的金鑰，隨時可以撤銷。\n"
            "• 刪除、付款等需要批准的動作，只有你本人能批准，那個 AI 不行。\n"
            "• 設定裡沒開放的程式，它們一樣不能用。\n"
            "• 隨時可以收回同意，連線會立刻中斷，金鑰全部失效。")
        text.setWordWrap(True)
        lay.addWidget(text)
        self.chk = QCheckBox("我了解，並同意讓我連上的 AI 使用這台電腦的 Syntra")
        lay.addWidget(self.chk)
        row = QHBoxLayout()
        row.addStretch(1)
        no = QPushButton("取消")
        no.setDefault(True)
        no.clicked.connect(self.reject)
        self.btn_ok = QPushButton("同意並開啟")
        self.btn_ok.setAutoDefault(False)
        self.btn_ok.setEnabled(False)
        self.btn_ok.clicked.connect(self.accept)
        self.chk.toggled.connect(self.btn_ok.setEnabled)
        row.addWidget(no)
        row.addWidget(self.btn_ok)
        lay.addLayout(row)


class ConnectDialog(QDialog):
    """連線步驟。金鑰只在剛產生時拿得到，視窗關掉就看不到了。"""

    def __init__(self, bridge: ai_bridge.AiBridge, cid: str, key: str, parent=None):
        super().__init__(parent)
        self.bridge, self.cid, self.key = bridge, cid, key
        self.setWindowTitle("連線教學")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        if cid == "muse":
            text = ("1. 按「複製連線內容」，貼到 Muse 的新對話。\n"
                    "2. Muse 會用安全欄位跟你要金鑰。回來按「複製金鑰」，再貼過去。\n"
                    "3. 請 Muse 列出 Syntra 的工具，看到 syntra_task 就成功了。\n\n"
                    "Muse 目前只在部分地區開放，實際畫面可能不同。")
        elif cid == "grok":
            text = ("1. 在 Grok Bot 電腦版打開 Connect apps，選 Add a custom connector。\n"
                    "2. 類型選 Remote HTTPS。按「複製連線內容」，貼到 Server URL。\n"
                    "3. HTTP headers 新增一列：名稱填 Authorization，再按「複製金鑰」貼到值。\n"
                    "4. 完成後手機上的 Grok Bot 也能用。試試看說：「用 Syntra 查這台電腦的剩餘空間」。")
        else:
            text = ("在支援遠端 MCP（Streamable HTTP）的 AI 新增連接器，貼上網址，"
                    "再加一個 Authorization 標頭，值貼上金鑰。")
        steps = QLabel(text)
        steps.setWordWrap(True)
        lay.addWidget(steps)
        warn = QLabel("金鑰只會出現這一次。只能貼在連接器的金鑰欄位，不要貼進聊天內容。" if key
                      else "金鑰只在產生時出現。忘了的話，請回上一頁按「換新金鑰」。")
        warn.setWordWrap(True)
        lay.addWidget(warn)
        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl)
        row = QHBoxLayout()
        self.btn_url = QPushButton("複製連線內容")
        self.btn_url.clicked.connect(lambda: self._copy(self.connect_text()))
        self.btn_key = QPushButton("複製金鑰")
        self.btn_key.setEnabled(bool(key))
        self.btn_key.clicked.connect(lambda: self._copy(f"Bearer {self.key}"))
        close = QPushButton("關閉")
        close.clicked.connect(self.accept)
        row.addWidget(self.btn_url)
        row.addWidget(self.btn_key)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(500)
        self._tick()

    def _tick(self) -> None:
        ready = bool(self.bridge.endpoint())
        self.btn_url.setEnabled(ready)
        self.lbl.setText(STATE_TEXT[self.bridge.status["state"]])

    def _copy(self, text: str) -> None:
        QApplication.clipboard().setText(text)

    def connect_text(self) -> str:
        url = self.bridge.endpoint()
        if self.cid != "muse":
            return url
        return ("Build a custom connector for my remote MCP server, then list its tools.\n"
                f"Name: Syntra\nTransport: Streamable HTTP\nURL: {url}\n"
                "Auth: API key in the Authorization header (Bearer). Ask me for it in the secure prompt, not in chat.")


class AiBridgeDialog(QDialog):
    def __init__(self, bridge: ai_bridge.AiBridge, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.setWindowTitle("AI 連線（Grok Bot、Muse）")
        self.resize(640, 720)
        outer = QVBoxLayout(self)
        body = QWidget()
        lay = QVBoxLayout(body)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(body)
        outer.addWidget(area, 1)

        intro = QLabel("在手機的 Grok Bot 或 Muse 交代工作，由這台電腦的 Syntra 完成。電腦和 Syntra 都要開著。")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        top = QHBoxLayout()
        self.lbl_state = QLabel()
        self.lbl_state.setWordWrap(True)
        self.btn_power = QPushButton()
        self.btn_power.clicked.connect(self._power)
        self.btn_withdraw = QPushButton("收回同意")
        self.btn_withdraw.clicked.connect(self._withdraw)
        top.addWidget(self.lbl_state, 1)
        top.addWidget(self.btn_power)
        top.addWidget(self.btn_withdraw)
        lay.addLayout(top)

        self.lbl_need = QLabel("要先按「開啟連線」並同意，下面的金鑰、連線教學和撤銷才能用。")
        self.lbl_need.setWordWrap(True)
        self.lbl_need.setStyleSheet("color: #fbbf24; font-weight: 600;")
        lay.addWidget(self.lbl_need)

        self.grp_in = QGroupBox("讓它們使用 Syntra")
        form = QFormLayout(self.grp_in)
        self.input_url = QLineEdit(str(bridge.cfg().get("public_url") or ""))
        self.input_url.setPlaceholderText("選填，例如 https://syntra.example.com；不填就用臨時網址")
        self.input_url.editingFinished.connect(self._save_url)
        form.addRow("固定網址", self.input_url)
        tip = QLabel("臨時網址在 Syntra 重開後會變，要到 AI 那邊更新。想固定不變，請用自己的 Cloudflare Tunnel 或 ngrok 網址。")
        tip.setWordWrap(True)
        form.addRow("", tip)
        self.rows = {}
        for cid, name in ai_bridge.CLIENTS.items():
            box = QHBoxLayout()
            state = QLabel()
            make = QPushButton()
            make.clicked.connect(lambda _=False, c=cid: self._make_key(c))
            how = QPushButton("連線教學")
            how.clicked.connect(lambda _=False, c=cid: self._howto(c))
            drop = QPushButton("撤銷")
            drop.clicked.connect(lambda _=False, c=cid: self._revoke(c))
            box.addWidget(state, 1)
            for b in (make, how, drop):
                box.addWidget(b)
            form.addRow(name, box)
            self.rows[cid] = (state, make, how, drop)
        lay.addWidget(self.grp_in)

        self.grp_out = QGroupBox("讓 Syntra 把工作交給 Grok Bot（選填）")
        out = QFormLayout(self.grp_out)
        steps = QLabel("1. 在 Grok Bot 說：「建立一個用 Webhook 觸發的 Routine，照收到的 message 做事，"
                       "做完用 Syntra 連接器的 syntra_report 回傳，並附上收到的 request」。\n"
                       "2. 打開那個 Routine，把 Webhook 的網址和 Key 貼到下面。\n"
                       "Muse 沒有這種接口，Syntra 只能留言，等你叫 Muse 來看。")
        steps.setWordWrap(True)
        out.addRow(steps)
        self.input_hook = QLineEdit(str(bridge.cfg().get("grok_url") or ""))
        self.input_hook.setPlaceholderText("https://…")
        self.input_key = QLineEdit()
        self.input_key.setEchoMode(QLineEdit.Password)
        out.addRow("Webhook 網址", self.input_hook)
        out.addRow("Key", self.input_key)
        self.btn_hook = QPushButton("儲存")
        self.btn_hook.clicked.connect(self._save_hook)
        out.addRow("", self.btn_hook)
        lay.addWidget(self.grp_out)
        lay.addStretch(1)

        end = QHBoxLayout()
        end.addStretch(1)
        close = QPushButton("關閉")
        close.clicked.connect(self.accept)
        end.addWidget(close)
        outer.addLayout(end)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(1000)
        self.refresh()

    # ── 顯示 ──
    def refresh(self) -> None:
        b, on = self.bridge, self.bridge.allowed()
        self.lbl_state.setText(STATE_TEXT[b.status["state"]] if on or b.status["state"] == "need_consent" else STATE_TEXT["off"])
        self.btn_power.setText("關閉連線" if on else "開啟連線")
        self.btn_withdraw.setVisible(b.consented())
        self.lbl_need.setVisible(not on)
        have = b.cfg().get("clients") or {}
        for cid, (state, make, how, drop) in self.rows.items():
            state.setText("已有金鑰" if cid in have else "還沒連線")
            make.setText("換新金鑰" if cid in have else "產生金鑰")
        self.input_key.setPlaceholderText("已設定（要換才需要填）" if b.cfg().get("grok_key") else "Routine 裡顯示的 Key")

    def _apply(self) -> None:
        """開關連線可能要等幾秒，放背景做，視窗不會卡住。"""
        threading.Thread(target=self.bridge.sync, name="SyntraAiBridgeSync", daemon=True).start()
        self.refresh()

    # ── 動作 ──
    def _need_on(self) -> bool:
        """還沒開啟連線就按了其他按鈕：說明原因，並直接帶去開啟。回傳現在能不能繼續。"""
        if self.bridge.allowed():
            return True
        if QMessageBox.question(self, "要先開啟連線", "AI 連線還沒開啟，所以這個按鈕現在沒有作用。\n要現在開啟嗎？"
                                ) == QMessageBox.Yes:
            self._power()
        return self.bridge.allowed()

    def _need_key(self, cid: str) -> bool:
        """連線教學、撤銷要先有金鑰。"""
        if not self._need_on():
            return False
        if cid in (self.bridge.cfg().get("clients") or {}):
            return True
        QMessageBox.information(self, "還沒有金鑰", "這個 AI 還沒有金鑰。請先按「產生金鑰」，產生後會直接打開連線教學。")
        return False

    def _power(self) -> None:
        if self.bridge.allowed():
            self.bridge._save(enabled=False)
        elif self.bridge.consented():
            self.bridge._save(enabled=True)
        elif ConsentDialog(self).exec() == QDialog.Accepted:
            self.bridge.grant()
        self._apply()

    def _withdraw(self) -> None:
        if QMessageBox.question(self, "收回同意", "連線會立刻中斷，所有金鑰都會失效。確定嗎？") != QMessageBox.Yes:
            return
        self.bridge.withdraw()
        self.input_hook.clear()
        self.input_key.clear()
        self._apply()

    def _make_key(self, cid: str) -> None:
        if not self._need_on():
            return
        if cid in (self.bridge.cfg().get("clients") or {}) and QMessageBox.question(
                self, "換新金鑰", "舊金鑰會立刻失效，要到那個 AI 更新。確定嗎？") != QMessageBox.Yes:
            return
        key = self.bridge.new_key(cid)
        self._apply()
        ConnectDialog(self.bridge, cid, key, self).exec()

    def _revoke(self, cid: str) -> None:
        if not self._need_key(cid):
            return
        if QMessageBox.question(self, "撤銷金鑰", "撤銷後，那個 AI 會立刻連不上這台電腦。確定嗎？") != QMessageBox.Yes:
            return
        self.bridge.revoke(cid)
        self._apply()

    def _howto(self, cid: str) -> None:
        if not self._need_key(cid):
            return
        ConnectDialog(self.bridge, cid, "", self).exec()

    def _save_url(self) -> None:
        url = self.input_url.text().strip()
        if url != str(self.bridge.cfg().get("public_url") or ""):
            self.bridge._save(public_url=url)
            self._apply()

    def _save_hook(self) -> None:
        if not self._need_on():
            return
        url, key = self.input_hook.text().strip(), self.input_key.text().strip()
        if url and not ai_bridge._https_public(url):
            QMessageBox.warning(self, "Webhook 網址", "網址要用 https:// 開頭。")
            return
        self.bridge.set_grok_hook(url, key)
        self.input_key.clear()
        self.refresh()
        QMessageBox.information(self, "已儲存", "已儲存。" if url else "已清除。")
