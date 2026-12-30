"""介面顯示時自動翻譯：程式裡照寫中文，畫面上依使用者選的語言顯示。

做法：
- 翻譯檔 core/locales/<語言>.json：{中文原文: 譯文}，f-string 用 {0}{1} 樣板（scripts/extract_ui_strings.py 產生目錄）。
- 元件第一次顯示（Polish）時翻它的文字；之後程式再 setText／setToolTip… 也會經過翻譯。
- 程式讀回來（text()、toolTip()…）拿到的還是中文原文 → 程式裡拿文字比對的邏輯不會壞。
- 繁體中文（原文）不做任何事，零負擔。
- 英式／澳式英文：用英文譯文再換拼字（color→colour…）；日期、數字依地區（QLocale）。
- Qt 自己的對話框（確定／取消…）載入 Qt 內建翻譯。
"""
from __future__ import annotations

import functools
import json
import re
import weakref
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_LOCALES = Path(__file__).resolve().parents[1] / "core" / "locales"

# 語言代碼 → (翻譯檔, QLocale 名稱, Qt 內建翻譯檔字尾)
LANG_INFO: Dict[str, Tuple[str, str, str]] = {
    "zh_TW": ("", "zh_TW", "zh_TW"),
    "zh_CN": ("zh_CN", "zh_CN", "zh_CN"),
    "en": ("en", "en_US", "en"),
    "en_GB": ("en", "en_GB", "en"),
    "en_AU": ("en", "en_AU", "en"),
    "ja": ("ja", "ja_JP", "ja"),
    "ko": ("ko", "ko_KR", "ko"),
    "de": ("de", "de_DE", "de"),
    "fr": ("fr", "fr_FR", "fr"),
    "es": ("es", "es_ES", "es"),
    "pt": ("pt", "pt_BR", "pt_BR"),
    "it": ("it", "it_IT", "it"),
    "nl": ("nl", "nl_NL", "nl"),
    "ru": ("ru", "ru_RU", "ru"),
}

# 美式 → 英式／澳式拼字（只換整個字；大小寫跟原字）
_BRIT = {
    "color": "colour", "colors": "colours", "colored": "coloured", "favorite": "favourite",
    "favorites": "favourites", "behavior": "behaviour", "behaviors": "behaviours", "center": "centre",
    "centered": "centred", "organize": "organise", "organized": "organised", "organizing": "organising",
    "organizer": "organiser", "recognize": "recognise", "recognized": "recognised", "recognition": "recognition",
    "optimize": "optimise", "optimized": "optimised", "optimization": "optimisation", "customize": "customise",
    "customized": "customised", "customization": "customisation", "authorize": "authorise",
    "authorized": "authorised", "authorization": "authorisation", "unauthorized": "unauthorised",
    "synchronize": "synchronise", "synchronized": "synchronised", "initialize": "initialise",
    "initialized": "initialised", "summarize": "summarise", "summarized": "summarised", "analyze": "analyse",
    "analyzed": "analysed", "analyzing": "analysing", "minimize": "minimise", "minimized": "minimised",
    "maximize": "maximise", "maximized": "maximised", "prioritize": "prioritise", "license": "licence",
    "canceled": "cancelled", "canceling": "cancelling", "dialog": "dialogue", "catalog": "catalogue",
    "gray": "grey", "defense": "defence", "offense": "offence", "program": "programme",
    "labeled": "labelled", "modeling": "modelling", "traveling": "travelling", "fulfill": "fulfil",
    "enrollment": "enrolment", "honor": "honour", "neighbor": "neighbour", "utilize": "utilise",
    "categorize": "categorise", "categorized": "categorised", "visualize": "visualise",
}
_BRIT.pop("recognition")
_BRIT.pop("program")            # 軟體的 program 英式也寫 program
_BRIT.pop("dialog")             # 視窗的 dialog 英式也常寫 dialog
_BRIT_RE = re.compile(r"\b(" + "|".join(sorted(_BRIT, key=len, reverse=True)) + r")\b", re.I)


def _britishize(s: str) -> str:
    def rep(m):
        w = m.group(0)
        b = _BRIT[w.lower()]
        if w.isupper():
            return b.upper()
        if w[0].isupper():
            return b[0].upper() + b[1:]
        return b
    return _BRIT_RE.sub(rep, s)


class Translator:
    def __init__(self, lang: str):
        self.lang = lang if lang in LANG_INFO else "zh_TW"
        self.table: Dict[str, str] = {}
        self.templates: List[Tuple[re.Pattern, str, int]] = []
        self.british = self.lang in ("en_GB", "en_AU")
        self._depth = 0
        self.norm: Dict[str, str] = {}
        f = LANG_INFO[self.lang][0]
        if f:
            self._load(f)

    @property
    def active(self) -> bool:
        return bool(self.table)

    def _load(self, name: str) -> None:
        p = _LOCALES / f"{name}.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return
        src = {}
        try:
            src = json.loads((_LOCALES / "source.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        for k, v in data.items():
            if not isinstance(v, str) or not v:
                continue
            if self.british:
                v = _britishize(v)
            if (src.get(k) or {}).get("fmt") or re.search(r"\{\d+\}", k):
                rx = self._template_regex(k)
                if rx is not None:
                    self.templates.append((rx, v, k.count("{")))
                    continue
            self.table[k] = v
            self.norm.setdefault(_norm(k), v)
        self.templates.sort(key=lambda t: -len(t[0].pattern))       # 先試字面比較長（比較精確）的

    @staticmethod
    def _template_regex(k: str) -> Optional[re.Pattern]:
        out, pos = [], 0
        for m in re.finditer(r"\{\{|\}\}|\{(\d+)\}", k):
            out.append(re.escape(k[pos:m.start()]))
            tok = m.group(0)
            if tok == "{{":
                out.append(re.escape("{"))
            elif tok == "}}":
                out.append(re.escape("}"))
            else:
                out.append(f"(?P<a{m.group(1)}>.*?)")
            pos = m.end()
        out.append(re.escape(k[pos:]))
        lit = "".join(out)
        if len(re.sub(r"\(\?P<a\d+>\.\*\?\)", "", lit)) < 2:
            return None
        try:
            return re.compile("^" + lit + "$", re.S)
        except re.error:
            return None

    def tr(self, s: str) -> str:
        if not s or not self.active:
            return s
        if self._depth > 12:          # 保險：分段翻譯最多遞迴幾層
            return s
        self._depth += 1
        try:
            return self._tr(s)
        finally:
            self._depth -= 1

    @functools.lru_cache(maxsize=8192)
    def _tr(self, s: str) -> str:
        if not s or not self.active:
            return s
        if "\u200b" in s:                       # 版面程式在路徑裡插的「可斷行點」：拿掉再查
            plain = s.replace("\u200b", "")
            t = self._tr(plain)
            return t if t != plain else s
        hit = self.table.get(s)
        if hit is not None:
            return hit
        if _TAG.search(s):                        # HTML：先試整段樣板，不行再依標籤切開各自翻
            plain = s.replace("\u200b", "")
            for rx, tmpl, _n in self.templates:
                mm = rx.match(plain)
                if mm:
                    args = {k[1:]: v for k, v in mm.groupdict().items()}
                    return re.sub(r"\{(\d+)\}", lambda q: self.tr(args.get(q.group(1), q.group(0))), tmpl)
            out = []
            for part in _TAG.split(s):
                if not part or part.startswith("<") or not _HAS_CJK(part):
                    out.append(part)
                    continue
                m = re.match(r"^(\s*)(.*?)(\s*)$", part, re.S)
                core = m.group(2)
                t = self.table.get(core)
                if t is None:
                    t = self._tr(core)
                out.append(m.group(1) + t + m.group(3))
            return "".join(out)
        v = self.table.get(s)
        if v is not None:
            return v
        if "\u200b" in s or "\n" in s:                   # 版面程式插的斷行點／手動分行
            v = self.norm.get(_norm(s))
            if v is not None:
                return v
        st = s.strip()
        if st != s and st in self.table:                 # 前後多了空白／換行
            i = s.index(st)
            return s[:i] + self.table[st] + s[i + len(st):]
        if not _HAS_CJK(s):
            return s
        for rx, tmpl, _n in self.templates:
            m = rx.match(s)
            if m:
                args = {}
                for name, val in m.groupdict().items():
                    args[name[1:]] = self.tr(val) if _HAS_CJK(val or "") else val
                try:
                    return re.sub(r"\{(\d+)\}", lambda mm: args.get(mm.group(1), mm.group(0)), tmpl)
                except Exception:
                    return s
        # 多行字串：一行一行翻（常見：說明文字拼起來）
        if "\n" in s:
            lines = s.split("\n")
            out = [self.tr(x) if x.strip() else x for x in lines]
            if out != lines:
                return "\n".join(out)
            return s
        # 前面多了狀態燈／圖示（🟢 ● ■…）：拿掉再翻，翻好再接回去
        m = _LEAD.match(s)
        if m and m.end() > 0 and m.end() < len(s):
            # 一個一個拿掉試（「🟢 🤖 代理 #1」：表裡是「🤖 代理 #1」）
            cuts = sorted({i + 1 for i in range(m.end()) if s[i].isspace() or not s[i + 1:i + 2].isspace()})
            for i in cuts:
                core = s[i:]
                if not core or not _HAS_CJK(core):
                    break
                t = self.table.get(core) or self.table.get(core.strip())
                if t is None:
                    for rx, tmpl, _n in self.templates:
                        mm = rx.match(core)
                        if mm:
                            args = {k[1:]: v for k, v in mm.groupdict().items()}
                            t = re.sub(r"\{(\d+)\}", lambda q: args.get(q.group(1), q.group(0)), tmpl)
                            break
                if t is not None:
                    res = s[:i] + t
                    return self.tr(res) if res != s and _HAS_CJK(res) else res
            core = s[m.end():]
            t = self.tr(core)
            if t != core:
                return s[:m.end()] + t
        # 程式拼起來的：「名字 (主控)」「標題：說明」「A · B」→ 分段各自翻
        for rx in _SPLITS:
            parts = rx.split(s)
            if len(parts) > 1:
                out = [self.tr(x) if (_HAS_CJK(x) and x != s) else x for x in parts]
                if out != parts:
                    return "".join(out)
        return s


_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
# 開頭的符號／圖示／空白（不含左括號、引號：那是內容的一部分）
_TAG = re.compile(r"(<[^<>]+>)")
_LEAD = re.compile(r"^(?:[^\w\s（(「『【《\"'\[]|\s)+")
# 分段點（保留分隔符）：括號註記、全形冒號、中點、破折號、頓號清單
_SPLITS = [re.compile(r"(<[^>]+>)"), re.compile(r"(\s*[（(][^（()）]*[）)]\s*$)"), re.compile(r"(\s·\s|\s—\s|\s\|\s)"),
           re.compile(r"(：)"), re.compile(r"(，)")]


def _norm(s: str) -> str:
    return re.sub(r"[\u200b\n]+", "", s).replace("\u3000", " ").strip()


def _HAS_CJK(s: str) -> bool:
    return bool(_CJK_RE.search(s or ""))


_T: Optional[Translator] = None


def tr(s: str) -> str:
    return _T.tr(s) if (_T is not None and isinstance(s, str)) else s


def current() -> Optional[Translator]:
    return _T


# ───────────────────────── 掛到 Qt ─────────────────────────

# 每個元件：屬性 → (原文, 譯文)，讓 getter 可以回原文
_ORIG: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def _remember(obj, key, orig, shown):
    try:
        d = _ORIG.get(obj)
        if d is None:
            d = {}
            _ORIG[obj] = d
        if orig == shown:
            d.pop(key, None)
        else:
            d[key] = (orig, shown)
    except TypeError:
        pass


def _orig_of(obj, key, shown):
    try:
        d = _ORIG.get(obj)
    except TypeError:
        return shown
    if d and key in d and d[key][1] == shown:
        return d[key][0]
    return shown


def _patch_setter_getter(cls, setter, getter, key):
    s0 = getattr(cls, setter, None)
    g0 = getattr(cls, getter, None) if getter else None
    if s0 is None or getattr(s0, "_syntra_tr", False):
        return

    def set_wrapped(self, text, *a, **k):
        if isinstance(text, str) and _T is not None and _T.active:
            shown = _T.tr(text)
            r = s0(self, shown, *a, **k)
            _remember(self, key, text, shown)
            return r
        return s0(self, text, *a, **k)
    set_wrapped._syntra_tr = True
    setattr(cls, setter, set_wrapped)
    if g0 is not None:
        def get_wrapped(self, *a, **k):
            v = g0(self, *a, **k)
            return _orig_of(self, key, v) if isinstance(v, str) else v
        get_wrapped._syntra_tr = True
        setattr(cls, getter, get_wrapped)


def _patch_indexed(cls, setter, getter, key, text_pos=1):
    """setTabText(i, text)／setItemText(i, text) 這種有索引的。"""
    s0 = getattr(cls, setter, None)
    g0 = getattr(cls, getter, None)
    if s0 is None or getattr(s0, "_syntra_tr", False):
        return

    def set_wrapped(self, i, text, *a, **k):
        if isinstance(text, str) and _T is not None and _T.active:
            shown = _T.tr(text)
            r = s0(self, i, shown, *a, **k)
            _remember(self, (key, shown), text, shown)
            return r
        return s0(self, i, text, *a, **k)
    set_wrapped._syntra_tr = True
    setattr(cls, setter, set_wrapped)
    if g0 is not None:
        def get_wrapped(self, i, *a, **k):
            v = g0(self, i, *a, **k)
            return _orig_of(self, (key, v), v) if isinstance(v, str) else v
        get_wrapped._syntra_tr = True
        setattr(cls, getter, get_wrapped)


def _patch_adders():
    """addTab／addItem／addAction／QMenu.addMenu…：只翻顯示文字（讀回時用原文）。"""
    from PySide6.QtWidgets import QComboBox, QMenu, QTabWidget, QMenuBar, QToolBox

    def wrap_tabs(cls, name):
        f0 = getattr(cls, name, None)
        if f0 is None or getattr(f0, "_syntra_tr", False):
            return

        def w(self, *a, **k):
            a = list(a)
            for i, x in enumerate(a):
                if isinstance(x, str):
                    shown = tr(x)
                    a[i] = shown
                    r = f0(self, *a, **k)
                    idx = r if isinstance(r, int) else None
                    if shown != x:
                        _remember(self, ("tab", shown), x, shown)
                    return r
            return f0(self, *a, **k)
        w._syntra_tr = True
        setattr(cls, name, w)
    for n in ("addTab", "insertTab"):
        wrap_tabs(QTabWidget, n)
    for n in ("addItem", "insertItem"):
        wrap_tabs(QToolBox, n)

    def wrap_combo(name):
        f0 = getattr(QComboBox, name)
        if getattr(f0, "_syntra_tr", False):
            return

        def w(self, *a, **k):
            a = list(a)
            for i, x in enumerate(a):
                if isinstance(x, str):
                    shown = tr(x)
                    a[i] = shown
                    if shown != x:
                        _remember(self, ("item", shown), x, shown)
                    break
            return f0(self, *a, **k)
        w._syntra_tr = True
        setattr(QComboBox, name, w)
    wrap_combo("addItem")
    wrap_combo("insertItem")
    f_items = QComboBox.addItems
    if not getattr(f_items, "_syntra_tr", False):
        def add_items(self, items):
            for x in items:
                QComboBox.addItem(self, x)
        add_items._syntra_tr = True
        QComboBox.addItems = add_items
    ct0 = QComboBox.currentText
    if not getattr(ct0, "_syntra_tr", False):
        def current_text(self):
            v = ct0(self)
            return _orig_of(self, ("item", v), v)
        current_text._syntra_tr = True
        QComboBox.currentText = current_text

    for cls in (QMenu, QMenuBar):
        for name in ("addAction", "addMenu", "addSection"):
            f0 = getattr(cls, name, None)
            if f0 is None or getattr(f0, "_syntra_tr", False):
                continue

            def make(f0):
                def w(self, *a, **k):
                    a = list(a)
                    for i, x in enumerate(a):
                        if isinstance(x, str):
                            a[i] = tr(x)
                            r = f0(self, *a, **k)
                            try:
                                if hasattr(r, "text") and a[i] != x:
                                    _remember(r, "text", x, a[i])
                                if hasattr(r, "menuAction") and a[i] != x:
                                    _remember(r.menuAction(), "text", x, a[i])
                            except Exception:
                                pass
                            return r
                    return f0(self, *a, **k)
                w._syntra_tr = True
                return w
            setattr(cls, name, make(f0))


def _sweep(w) -> None:
    """元件第一次顯示前：把建構時給的文字翻掉（建構子不經過 setText）。"""
    from PySide6.QtWidgets import (QAbstractButton, QComboBox, QGroupBox, QLabel, QLineEdit,
                                   QPlainTextEdit, QTabWidget, QTextEdit, QWidget)
    try:
        if w.property("_syntra_tr_done"):
            return
        w.setProperty("_syntra_tr_done", True)
    except Exception:
        return
    try:
        if isinstance(w, (QLabel, QAbstractButton)):
            t = w.text()
            if t and _HAS_CJK(t):
                w.setText(t)
        elif isinstance(w, QGroupBox):
            t = w.title()
            if t and _HAS_CJK(t):
                w.setTitle(t)
        if isinstance(w, (QLineEdit, QTextEdit, QPlainTextEdit)):
            t = w.placeholderText()
            if t and _HAS_CJK(t):
                w.setPlaceholderText(t)
        if isinstance(w, QTabWidget):
            for i in range(w.count()):
                t = w.tabText(i)
                if t and _HAS_CJK(t):
                    w.setTabText(i, t)
        if isinstance(w, QComboBox):
            for i in range(w.count()):
                t = w.itemText(i)
                if t and _HAS_CJK(t):
                    w.setItemText(i, t)
        t = w.toolTip()
        if t and _HAS_CJK(t):
            w.setToolTip(t)
        if w.isWindow():
            t = w.windowTitle()
            if t and _HAS_CJK(t):
                w.setWindowTitle(t)
        for a in w.actions():
            t = a.text()
            if t and _HAS_CJK(t):
                a.setText(t)
    except RuntimeError:
        pass


_FILTER = None
_PATCHED = False


def _apply_locale(app, info) -> None:
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
    try:
        QLocale.setDefault(QLocale(info[1]))
    except Exception:
        pass
    try:   # Qt 自己的按鈕（確定／取消／是／否…）
        old = getattr(app, "_syntra_qt_tr", None)
        if old is not None:
            app.removeTranslator(old)
            app._syntra_qt_tr = None
        qt = QTranslator(app)
        path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if qt.load(f"qtbase_{info[2]}", path) or qt.load(f"qt_{info[2]}", path):
            app.installTranslator(qt)
            app._syntra_qt_tr = qt
    except Exception:
        pass


def install(app, lang: str) -> Optional[Translator]:
    """在建任何視窗前呼叫。lang 是 zh_TW（原文）時只設地區格式、不掛翻譯。"""
    global _T
    info = LANG_INFO.get(lang)
    if info is None:
        return None
    _apply_locale(app, info)
    _T = _translator(lang)
    if _T.active:
        _patch_all(app)
    return _T


_TRANSLATORS: Dict[str, Translator] = {}


def _translator(lang: str) -> Translator:
    """翻譯表讀一次就留著：換語言時不用每次重讀、重編上千條規則。"""
    t = _TRANSLATORS.get(lang)
    if t is None:
        t = _TRANSLATORS[lang] = Translator(lang)
    return t


def switch(app, lang: str) -> Optional[Translator]:
    """使用中換語言：重翻所有開著的視窗（不用重開程式）。"""
    global _T
    info = LANG_INFO.get(lang)
    if info is None:
        return None
    _apply_locale(app, info)
    _T = _translator(lang)
    if _T.active:
        _patch_all(app)
    from PySide6.QtWidgets import QWidget
    for top in app.topLevelWidgets():
        for w in [top] + top.findChildren(QWidget):
            try:
                w.setProperty("_syntra_tr_done", False)
                _resweep(w)
            except RuntimeError:
                pass
    return _T


def _resweep(w) -> None:
    """換語言：連原本沒有中文、但之前被翻過的文字也要換回／換成新語言。"""
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QGroupBox, QLabel, QTabWidget
    try:
        d = dict(_ORIG.get(w) or {})
    except TypeError:
        d = {}
    for key, (orig, _shown) in d.items():
        try:
            if key == "text" and isinstance(w, (QLabel, QAbstractButton)) and w.text() == orig:
                w.setText(orig)
            elif key == "title" and isinstance(w, QGroupBox) and w.title() == orig:
                w.setTitle(orig)
            elif key == "tip" and w.toolTip() == orig:
                w.setToolTip(orig)
            elif key == "wtitle" and w.windowTitle() == orig:
                w.setWindowTitle(orig)
            elif isinstance(key, tuple) and key[0] == "tab" and isinstance(w, QTabWidget):
                for i in range(w.count()):
                    if w.tabText(i) == orig:
                        w.setTabText(i, orig)
            elif isinstance(key, tuple) and key[0] == "item" and isinstance(w, QComboBox):
                for i in range(w.count()):
                    if w.itemText(i) == orig:
                        w.setItemText(i, orig)
        except RuntimeError:
            return
    _sweep(w)


def _patch_all(app) -> None:
    global _FILTER, _PATCHED
    if _PATCHED:
        return
    _PATCHED = True
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import (QAbstractButton, QGroupBox, QLabel, QLineEdit, QMessageBox,
                                   QPlainTextEdit, QStatusBar, QTextEdit, QWidget)
    _patch_setter_getter(QLabel, "setText", "text", "text")
    _patch_setter_getter(QAbstractButton, "setText", "text", "text")
    _patch_setter_getter(QGroupBox, "setTitle", "title", "title")
    _patch_setter_getter(QWidget, "setToolTip", "toolTip", "tip")
    _patch_setter_getter(QWidget, "setWindowTitle", "windowTitle", "wtitle")
    _patch_setter_getter(QAction, "setText", "text", "text")
    _patch_setter_getter(QAction, "setToolTip", "toolTip", "tip")
    for c in (QLineEdit, QTextEdit, QPlainTextEdit):
        _patch_setter_getter(c, "setPlaceholderText", "placeholderText", "ph")
    _patch_setter_getter(QMessageBox, "setText", "text", "text")
    _patch_setter_getter(QMessageBox, "setInformativeText", "informativeText", "info")
    _patch_setter_getter(QStatusBar, "showMessage", None, "msg")
    from PySide6.QtWidgets import QComboBox, QTabWidget
    _patch_indexed(QTabWidget, "setTabText", "tabText", "tab")
    _patch_indexed(QTabWidget, "setTabToolTip", "tabToolTip", "tabtip")
    _patch_indexed(QComboBox, "setItemText", "itemText", "item")
    _patch_adders()
    # QMessageBox 的靜態方法（information/warning/question/critical）
    for name in ("information", "warning", "question", "critical", "about"):
        f0 = getattr(QMessageBox, name, None)
        if f0 is None or getattr(f0, "_syntra_tr", False):
            continue

        def make(f0):
            def w(*a, **k):
                a = [tr(x) if isinstance(x, str) else x for x in a]
                return f0(*a, **k)
            w._syntra_tr = True
            return staticmethod(w)
        setattr(QMessageBox, name, make(f0))

    class _Filter(QObject):
        def eventFilter(self, obj, ev):
            try:
                if ev.type() == QEvent.Polish and isinstance(obj, QWidget):
                    _sweep(obj)
            except Exception:
                pass
            return False
    _FILTER = _Filter(app)
    app.installEventFilter(_FILTER)
