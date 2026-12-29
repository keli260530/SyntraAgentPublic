# -*- coding: utf-8 -*-
"""
PyQt5 → PySide6 機械式轉換腳本（可重複執行）
==============================================

只做「寫法對照」的機械替換，行為差異（高 DPI 座標、nativeEvent 等）要人工處理。
已經轉過的檔案再跑一次不會有任何變化，所以可以在別的資料夾（例如主資料夾有新修改時）重跑。

用法：
    python scripts/migrate_pyqt5_to_pyside6.py              # 轉換專案根目錄底下所有 .py
    python scripts/migrate_pyqt5_to_pyside6.py --dry-run    # 只列出會改哪些檔案
    python scripts/migrate_pyqt5_to_pyside6.py --root D:\\別的資料夾
    python scripts/migrate_pyqt5_to_pyside6.py 檔案1.py 檔案2.py

做的事：
1. `from PyQt5.QtX import ...` / `import PyQt5.QtX` / `from PyQt5 import QtX` → PySide6
2. QAction、QActionGroup、QShortcut、QUndo* 從 QtWidgets 搬到 QtGui；QSvgWidget 搬到 QtSvgWidgets
3. pyqtSignal → Signal、pyqtSlot → Slot、pyqtProperty → Property、pyqtBoundSignal → SignalInstance
4. `.exec_(` → `.exec(`、`.print_(` → `.print(`
5. Qt.MidButton → Qt.MiddleButton
6. Qt 5 外觀相容（Qt 6 行為不同的樣式寫法，維持跟 PyQt5 版看起來一樣）：
   - `font-size: 12.5px` 這種小數 px：Qt 5 會忽略（用預設字級），Qt 6 會套用 → 移除，維持原本的字級
   - `font-weight: 500/600/800`：Qt 5 在 Windows 都畫成粗體，Qt 6 照字面（500 不是粗體）→ 改成 700
   - `Signal(dict)`／`Signal(list)`：PySide6 會轉成 QVariantMap／List（非字串鍵整包變空）→ `Signal(object)`
7. 保留原本的換行（CRLF/LF）與 UTF-8 BOM
做完會列出仍需人工檢查的寫法（QFontMetrics.width、globalPos、nativeEvent 等）。
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SKIP_DIRS = {".git", ".claude", "__pycache__", "dist", "build", "website", "node_modules",
             ".venv", "venv", ".venv_train", "site-packages"}
SELF_NAME = Path(__file__).name

# 從 QtWidgets 搬家的類別
MOVED: Dict[str, str] = {
    "QAction": "QtGui", "QActionGroup": "QtGui", "QShortcut": "QtGui", "QUndoCommand": "QtGui",
    "QUndoGroup": "QtGui", "QUndoStack": "QtGui", "QFileSystemModel": "QtGui",
    "QSvgWidget": "QtSvgWidgets", "QGraphicsSvgItem": "QtSvgWidgets",
}
RENAMES = {
    "pyqtSignal": "Signal", "pyqtSlot": "Slot", "pyqtProperty": "Property",
    "pyqtBoundSignal": "SignalInstance",
}
TEXT_SUBS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\.exec_\("), ".exec("),
    (re.compile(r"\.exec_\b"), ".exec"),
    (re.compile(r"\.print_\("), ".print("),
    (re.compile(r"\bQt\.MidButton\b"), "Qt.MiddleButton"),
]
# 轉完仍需人工檢查的寫法
REVIEW: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"fontMetrics\(\)\.width\(|QFontMetrics(F)?\([^)]*\)\.width\(|\bfm\.width\("),
     "QFontMetrics.width() 已移除，改用 horizontalAdvance()"),
    (re.compile(r"\.globalPos\(\)"), "QMouseEvent.globalPos() 已棄用，改用 globalPosition().toPoint()"),
    (re.compile(r"def nativeEvent\("), "nativeEvent 參數／回傳型別不同"),
    (re.compile(r"\bQRegExp\b"), "QRegExp 已移除，改用 QRegularExpression"),
    (re.compile(r"\bQDesktopWidget\b|\.desktop\(\)"), "QDesktopWidget 已移除，改用 QScreen"),
    (re.compile(r"\bAA_EnableHighDpiScaling\b|\bAA_UseHighDpiPixmaps\b"), "Qt 6 預設高 DPI，這行可移除"),
    (re.compile(r"\bsip\b"), "sip 是 PyQt 專屬，PySide6 改用 shiboken6"),
    (re.compile(r"\.delta\(\)"), "QWheelEvent.delta() 已移除，改用 angleDelta()"),
    (re.compile(r"\bQtCore\.QVariant\b|\bQVariant\("), "PySide6 沒有 QVariant，直接用 Python 物件"),
    (re.compile(r"\bPYQT_VERSION"), "PyQt 版本常數，PySide6 用 PySide6.__version__"),
    (re.compile(r"[\"']PyQt5"), "字串裡提到 PyQt5（套件名稱、模組清單），請人工確認"),
]

FROM_RE = re.compile(r"^(\s*)from\s+PyQt5\.(\w+)\s+import\s+", re.M)


def _iter_files(root: Path) -> List[Path]:
    out = []
    for p in root.rglob("*.py"):
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts[:-1]) or p.name == SELF_NAME:
            continue
        out.append(p)
    return sorted(out)


def _split_names(body: str) -> List[str]:
    """把 import 的名稱清單（可能有括號、換行、註解）拆成 ['A', 'B as C', ...]。"""
    body = re.sub(r"#[^\n]*", "", body)
    body = body.replace("(", " ").replace(")", " ").replace("\\\n", " ")
    return [n.strip() for n in body.split(",") if n.strip()]


def _base(name: str) -> str:
    return name.split(" as ")[0].strip()


def _fmt_import(indent: str, module: str, names: List[str], comment: str = "") -> str:
    line = f"{indent}from PySide6.{module} import {', '.join(names)}"
    if len(line) <= 110:
        return line + comment
    inner = indent + "    "
    rows, cur = [], ""
    for n in names:
        piece = (n + ", ")
        if len(inner + cur + piece) > 110 and cur:
            rows.append(inner + cur.rstrip())
            cur = ""
        cur += piece
    if cur:
        rows.append(inner + cur.rstrip().rstrip(","))
    return f"{indent}from PySide6.{module} import ({comment}\n" + "\n".join(rows) + f"\n{indent})"


def _rewrite_from_imports(src: str) -> str:
    """改寫 `from PyQt5.QtX import ...`，處理搬家的類別與改名。用 ast 抓正確的行範圍。"""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return src
    lines = src.split("\n")
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module
             and n.module.startswith("PyQt5.")]
    # 由下往上改，行號才不會亂掉
    for node in sorted(nodes, key=lambda n: n.lineno, reverse=True):
        start, end = node.lineno - 1, node.end_lineno - 1
        seg = "\n".join(lines[start:end + 1])
        m = re.match(r"^(\s*)from\s+PyQt5\.(\w+)\s+import\s+(.*)$", seg, re.S)
        if not m:
            continue
        indent, module, body = m.group(1), m.group(2), m.group(3)
        # 保留最後一行行尾註解（例如 # noqa）
        comment = ""
        cm = re.search(r"(\s+#[^\n]*)$", lines[end])
        if cm and ")" not in cm.group(1):
            comment = cm.group(1)
        names = _split_names(body)
        groups: Dict[str, List[str]] = {}
        for n in names:
            b = _base(n)
            alias = n[len(b):].strip()
            target = MOVED.get(b, module) if module == "QtWidgets" or b in ("QSvgWidget", "QGraphicsSvgItem") else module
            new_b = RENAMES.get(b, b)
            groups.setdefault(target, []).append(f"{new_b} {alias}".strip())
        out = []
        order = [module] + [k for k in groups if k != module]
        for mod in order:
            if mod in groups:
                out.append(_fmt_import(indent, mod, groups[mod], comment if mod == module else ""))
        if module not in groups and out:
            # 整行都搬家了，把註解掛到第一行
            out[0] = out[0] + comment if "\n" not in out[0] else out[0]
        lines[start:end + 1] = "\n".join(out).split("\n")
    return "\n".join(lines)


FRACTIONAL_PX_RE = re.compile(r"\s*font-size\s*:\s*\d+\.\d+px\s*;?")
WEIGHT_RE = re.compile(r"(font-weight\s*:\s*)(500|600|800)\b")
SIGNAL_CONTAINER_RE = re.compile(r"\bSignal\(([^()]*)\)")


def qt5_parity(src: str) -> str:
    """只處理已經是 PySide6 的檔案；可重複執行。"""
    if "PySide6" not in src:
        return src
    new = FRACTIONAL_PX_RE.sub("", src)
    new = WEIGHT_RE.sub(lambda m: m.group(1) + "700", new)
    new = SIGNAL_CONTAINER_RE.sub(
        lambda m: "Signal(" + re.sub(r"\b(dict|list)\b", "object", m.group(1)) + ")", new)
    return new


def convert_text(src: str) -> str:
    if "PyQt5" not in src:
        return src   # 已轉過或跟 Qt 無關：不碰（重跑時就是這條路）
    new = _rewrite_from_imports(src)
    # import PyQt5.QtX / from PyQt5 import QtX / PyQt5.QtX.Foo 屬性存取
    new = re.sub(r"\bfrom\s+PyQt5\s+import\b", "from PySide6 import", new)
    new = re.sub(r"\bimport\s+PyQt5\b", "import PySide6", new)
    new = re.sub(r"(?<![\"'\w])PyQt5\.(Qt\w+)", r"PySide6.\1", new)
    for old, rep in RENAMES.items():
        new = re.sub(rf"\b{old}\b", rep, new)
    for pat, rep in TEXT_SUBS:
        new = pat.sub(rep, new)
    return new


def _read(path: Path) -> Tuple[str, bool, str]:
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), bom, nl


def _write(path: Path, text: str, bom: bool, nl: str) -> None:
    data = text.replace("\n", nl).encode("utf-8")
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + data)


def review(text: str) -> List[Tuple[int, str, str]]:
    hits = []
    for i, line in enumerate(text.split("\n"), 1):
        for pat, why in REVIEW:
            if pat.search(line):
                hits.append((i, why, line.strip()[:120]))
    return hits


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", help="只轉這些檔案（預設：--root 底下全部 .py）")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--dry-run", action="store_true", help="只列出會改的檔案，不寫入")
    ap.add_argument("--no-review", action="store_true", help="不列出需人工檢查的地方")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):   # 繁中 Windows 主控台預設 cp950，印不出 emoji
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    root = Path(args.root).resolve()
    files = [Path(f).resolve() for f in args.files] if args.files else _iter_files(root)
    changed = 0
    for path in files:
        try:
            text, bom, nl = _read(path)
        except (UnicodeDecodeError, OSError) as e:
            print(f"⚠️ 跳過 {path}：{e}")
            continue
        new = qt5_parity(convert_text(text))
        rel = path.relative_to(root) if path.is_relative_to(root) else path
        if new != text:
            try:
                compile(new, str(path), "exec")
            except SyntaxError as e:
                print(f"❌ {rel}：轉換後語法錯誤（第 {e.lineno} 行），未寫入")
                continue
            changed += 1
            print(f"{'[dry-run] ' if args.dry_run else ''}✏️ {rel}")
            if not args.dry_run:
                _write(path, new, bom, nl)
        if not args.no_review and ("PySide6" in new or "PyQt5" in new):
            for ln, why, code in review(new):
                print(f"   🔎 {rel}:{ln}  {why}\n      {code}")
    print(f"\n完成：{changed} 個檔案{'會被' if args.dry_run else '已'}轉換。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
