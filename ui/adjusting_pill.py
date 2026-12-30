# -*- coding: utf-8 -*-
"""「正在套用…」小動畫（獨立的小程式）＋主程式端的控制。

為什麼另開程式：換主題、換語言時主執行緒要重套上千個元件，那段時間主程式裡的任何動畫都會停住。
另一個程式畫的動畫不受影響，會一直轉。設定視窗打開時先啟動待命，關掉設定就結束，平常不佔資源。

小程式從標準輸入收一行一個 JSON：{"show": [中心 x, y], "text": "…", "light": bool} 或 {"hide": 1}；輸入關閉就結束。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

MIN_SHOW_MS = 350          # 太快做完也至少顯示一下，不要一閃而過


# ───────── 小程式 ─────────

def _child() -> int:
    from PySide6.QtCore import QObject, QPoint, QRectF, Qt, QTimer, Signal
    from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
    from PySide6.QtWidgets import QApplication, QWidget
    import time

    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)

    class Bus(QObject):
        got = Signal(dict)
        end = Signal()

    class Pill(QWidget):
        def __init__(self):
            super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                             | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.text, self.light, self.t0 = "", False, 0.0
            self.anim = QTimer(self)
            self.anim.timeout.connect(self.update)
            self.off = QTimer(self)
            self.off.setSingleShot(True)
            self.off.timeout.connect(self._hide)
            self.guard = QTimer(self)              # 主程式若忘了關，15 秒後自己收起來
            self.guard.setSingleShot(True)
            self.guard.timeout.connect(self._hide)
            self.f = QFont("Microsoft JhengHei UI", 11)

        def handle(self, m: dict):
            if "show" in m:
                self.text, self.light = str(m.get("text") or ""), bool(m.get("light"))
                w = QFontMetrics(self.f).horizontalAdvance(self.text) + 84
                self.resize(w, 56)
                x, y = m["show"]
                self.move(QPoint(int(x) - w // 2, int(y) - 28))
                if not self.isVisible():
                    self.t0 = time.monotonic()
                self.off.stop()
                self.anim.start(16)
                self.guard.start(15000)
                self.show()
                self.repaint()
            elif "hide" in m:
                self.off.start(max(0, int(MIN_SHOW_MS - (time.monotonic() - self.t0) * 1000)))

        def _hide(self):
            self.anim.stop()
            self.guard.stop()
            self.hide()

        def paintEvent(self, _ev):  # noqa: N802
            t = time.monotonic() - self.t0
            bg, line, fg, ac = (("#ffffff", "#cbd5e1", "#0f172a", "#0284c7") if self.light
                                else ("#171b26", "#334155", "#e6e8ec", "#38bdf8"))
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(line), 1))
            p.setBrush(QColor(bg))
            p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 27, 27)
            ring = QRectF(20, 18, 20, 20)
            track = QColor(ac)
            track.setAlpha(50)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(track, 3))
            p.drawEllipse(ring)
            pen = QPen(QColor(ac), 3)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(ring, int(-(t * 400) % 360 * 16), 100 * 16)
            p.setFont(self.f)
            p.setPen(QColor(fg))
            p.drawText(QRectF(54, 0, self.width() - 60, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text)
            p.end()

    bus, pill = Bus(), Pill()
    bus.got.connect(pill.handle)
    bus.end.connect(app.quit)

    def read():
        for raw in sys.stdin.buffer:
            try:
                bus.got.emit(json.loads(raw.decode("utf-8")))
            except Exception:
                pass
        bus.end.emit()
    threading.Thread(target=read, daemon=True).start()
    pill.winId()                                   # 先把視窗準備好，要顯示時才不用等
    return app.exec()


# ───────── 主程式端 ─────────

_proc = None
_pending: dict = {}


def _alive() -> bool:
    return _proc is not None and _proc.poll() is None


def warm() -> None:
    """打開設定視窗時呼叫：先把小程式開好待命。"""
    global _proc
    from PySide6.QtGui import QGuiApplication
    if _alive() or os.environ.get("SYNTRA_NO_SPLASH") or QGuiApplication.platformName() != "windows":
        return
    try:
        _proc = subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "--child"],
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=0x08000000)
    except Exception:
        _proc = None


def cool() -> None:
    """設定視窗關掉時呼叫：結束小程式。"""
    global _proc
    p, _proc = _proc, None
    if p is not None:
        try:
            p.stdin.close()                        # 輸入一關，小程式就自己結束
        except Exception:
            pass


def _send(msg: dict) -> None:
    try:
        _proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        _proc.stdin.flush()
    except Exception:
        pass


def run(widget, key: str, work, text: str = "正在套用…") -> None:
    """顯示動畫 → 做事 → 收掉動畫。連續切換時同一個 key 只做最後一次。沒有小程式可用就直接做。"""
    if not _alive():
        work()
        return
    from PySide6.QtCore import QTimer
    from ui import theme, ui_translate
    try:
        text = ui_translate.tr(text)
    except Exception:
        pass
    win = widget.window()
    c = win.frameGeometry().center()
    _send({"show": [c.x(), c.y()], "text": text, "light": theme.manager().is_light()})
    first = key not in _pending
    _pending[key] = work
    if first:
        def go():
            job = _pending.pop(key, None)
            try:
                if job is not None:
                    job()
            finally:
                if not _pending:
                    _send({"hide": 1})
        QTimer.singleShot(60, widget, go)          # 讓下拉選單先收起來、動畫先出現


if __name__ == "__main__" and "--child" in sys.argv:
    sys.exit(_child())
