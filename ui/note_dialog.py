"""畫布便利貼的編輯視窗：可以直接打字，也能從電腦載入檔案內容（按鈕或把檔案拖進來）。

支援 Word、PowerPoint、Excel、PDF，以及各種純文字檔（txt、md、csv、json、程式碼…）。
讀大檔在背景做，畫面上有載入動畫；連到的代理每一輪看到的上限是 NOTE_LIMIT 字。"""
from __future__ import annotations

import locale
import threading
from pathlib import Path
from typing import Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout)

NOTE_LIMIT = 4000
TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".ini", ".cfg", ".toml", ".yaml", ".yml",
             ".xml", ".html", ".htm", ".py", ".js", ".ts", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".sql",
             ".bat", ".ps1", ".sh", ".srt", ".rtf"}
FILTER = ("可以讀的檔案 (*.txt *.md *.csv *.json *.log *.docx *.pptx *.xlsx *.pdf *.py *.js *.html *.xml *.yaml *.yml);;"
          "所有檔案 (*.*)")


def read_file_text(path: str, max_chars: int = 200_000) -> Tuple[Optional[str], str]:
    """回傳（文字, 錯誤訊息）。純文字檔依序試 UTF-8（含 BOM）、UTF-16、系統語系編碼，不會因為編碼不同就變亂碼。"""
    p = Path(path)
    try:
        from core.doc_extract import extract_text
        txt = extract_text(p, max_chars=max_chars)
        if txt is not None:
            return txt, ""
    except Exception as e:
        return None, f"讀不到這個檔案：{e}"
    try:
        raw = p.read_bytes()[: max_chars * 4]
    except OSError as e:
        return None, f"讀不到這個檔案：{e}"
    if b"\x00" in raw[:4096] and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None, "這看起來不是文字檔（例如圖片或程式執行檔），沒辦法放進便利貼。圖片請用「🖼 圖片」工具。"
    for enc in ("utf-8-sig", "utf-16", locale.getpreferredencoding(False) or "cp950"):
        try:
            return raw.decode(enc)[:max_chars], ""
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")[:max_chars], ""


class NoteDialog(QDialog):
    _loaded = Signal(str, str, str)      # 路徑, 文字, 錯誤

    def __init__(self, parent=None, text: str = ""):
        super().__init__(parent)
        self.setWindowTitle("便利貼")
        self.resize(560, 420)
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("內容（連到的代理每一輪都會看到）："))
        self.edit = QPlainTextEdit(text)
        self.edit.setPlaceholderText("直接打字，或按下方「從電腦載入檔案」、把檔案拖進來")
        lay.addWidget(self.edit, 1)
        row = QHBoxLayout()
        self.btn_load = QPushButton("📂 從電腦載入檔案…")
        self.btn_load.setToolTip("讀取 Word、PowerPoint、Excel、PDF 或文字檔的內容放進便利貼")
        self.btn_load.clicked.connect(self._pick)
        row.addWidget(self.btn_load)
        self.lbl_info = QLabel("")
        self.lbl_info.setStyleSheet("color: #94a3b8;")
        self.lbl_info.setWordWrap(True)
        row.addWidget(self.lbl_info, 1)
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("確定")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.source_path = ""
        self._loaded.connect(self._on_loaded)
        self.edit.textChanged.connect(self._update_count)
        self._update_count()

    def text(self) -> str:
        return self.edit.toPlainText()

    def _update_count(self):
        if self.lbl_info.property("busy"):
            return
        n = len(self.edit.toPlainText())
        if n > NOTE_LIMIT:
            self.lbl_info.setText(f"共 {n:,} 字；代理每一輪只會看到前 {NOTE_LIMIT:,} 字")
            self.lbl_info.setStyleSheet("color: #f59e0b;")
        else:
            self.lbl_info.setText(f"{n:,} 字" if n else "")
            self.lbl_info.setStyleSheet("color: #94a3b8;")

    def _pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "選擇要載入的檔案", self.source_path or str(Path.home()), FILTER)
        if path:
            self.load(path)

    def load(self, path: str):
        from ui import busy
        self.lbl_info.setProperty("busy", True)
        busy.start(self.btn_load, "讀取中…")
        busy.start(self.edit, f"正在讀取「{Path(path).name}」…")
        me = self

        def work():
            txt, err = read_file_text(path)
            try:
                me._loaded.emit(path, txt or "", err)
            except RuntimeError:
                pass               # 視窗已經關了
        threading.Thread(target=work, daemon=True, name="note-load").start()

    def _on_loaded(self, path: str, txt: str, err: str):
        from ui import busy
        busy.stop(self.edit)
        busy.stop(self.btn_load)
        self.lbl_info.setProperty("busy", False)
        if err:
            self.lbl_info.setText("⚠️ " + err)
            self.lbl_info.setStyleSheet("color: #f87171;")
            return
        self.source_path = path
        cur = self.edit.toPlainText().strip()
        self.edit.setPlainText((cur + "\n\n" if cur else "") + txt.strip())   # 已有內容：接在後面，不覆蓋
        self._update_count()

    # 把檔案拖進來
    def dragEnterEvent(self, e):  # noqa: N802
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):  # noqa: N802
        for u in e.mimeData().urls():
            if u.isLocalFile():
                self.load(u.toLocalFile())
                break
