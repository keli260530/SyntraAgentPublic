# -*- coding: utf-8 -*-
"""
LaTeX 數學式 → Word 原生公式（OMML）：分數、根號、矩陣、分段函數、積分都能在 Word 裡直接點進去改。

原則是寧可不轉也不轉錯：
- 看不懂的指令、括號不成對 → 丟 MathError，由呼叫端改用一般文字並留下警告。
- 每條公式轉完都核對一次：來源裡的數字、字母、中文，結果裡一個都不能少、不能多。
用法：mask() 先把公式換成佔位字，寫出 XML 後 inject() 換回真公式。
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

from . import math_text as mt

M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A, Z = "\ue000", "\ue001"                                  # 佔位字的頭尾（私用區，不會出現在一般文字）
_PH = re.compile(f"{A}(\\d+){Z}")


class MathError(ValueError):
    pass


_NARY = {"sum": "∑", "prod": "∏", "coprod": "∐", "int": "∫", "iint": "∬", "iiint": "∭", "oint": "∮",
         "bigcup": "⋃", "bigcap": "⋂", "bigoplus": "⨁", "bigotimes": "⨂", "bigvee": "⋁", "bigwedge": "⋀"}
_INTEGRAL = set("∫∬∭∮")
_LIMFUNC = {"lim", "max", "min", "sup", "inf", "limsup", "liminf", "argmax", "argmin", "det", "gcd", "Pr"}
_FUNCS = mt._FUNCS | {"limsup", "liminf", "argmax", "argmin", "cot", "csch", "sech", "coth"}
_ACC = {"hat": "\u0302", "widehat": "\u0302", "tilde": "\u0303", "widetilde": "\u0303", "vec": "\u20d7",
        "overrightarrow": "\u20d7", "overleftarrow": "\u20d6", "dot": "\u0307", "ddot": "\u0308", "check": "\u030c",
        "breve": "\u0306", "acute": "\u0301", "grave": "\u0300", "mathring": "\u030a"}
_SPACE = {",": "\u2009", ":": "\u2005", ";": "\u2004", " ": " ", "quad": "\u2003", "qquad": "\u2003\u2003", "!": "",
          "enspace": "\u2002", "thinspace": "\u2009", "space": " "}
_EXTRA = {"lt": "<", "gt": ">", "ll": "≪", "gg": "≫", "nsubseteq": "⊈", "subsetneq": "⊊", "setminus": "∖", "colon": ":",
          "Longrightarrow": "⟹", "Longleftrightarrow": "⟺", "longrightarrow": "⟶", "leftrightarrows": "⇆",
          "rightleftharpoons": "⇌", "nearrow": "↗", "searrow": "↘", "backslash": "\\", "lbrace": "{", "rbrace": "}",
          "lbrack": "[", "rbrack": "]", "vert": "|", "Vert": "‖", "odot": "⊙", "bigcirc": "○", "triangleq": "≜",
          "doteq": "≐", "asymp": "≍", "models": "⊨", "vdash": "⊢", "top": "⊤", "bot": "⊥", "blacksquare": "■",
          "Box": "□", "lozenge": "◊", "diamond": "⋄", "dagger": "†", "measuredangle": "∡", "parallelogram": "▱",
          "odots": "…", "dotsc": "…", "dotsb": "⋯", "cdotp": "·", "epsilon": "ϵ", "phi": "ϕ", "varphi": "φ",
          "sum": "∑", "prod": "∏", "complement": "∁", "nexists": "∄", "succ": "≻", "prec": "≺", "bigstar": "★",
          "blacktriangleright": "▶", "sharp": "♯", "leqq": "≦", "geqq": "≧", "land": "∧", "lnot": "¬"}
_NOT = {"=": "≠", "∈": "∉", "⊂": "⊄", "⊆": "⊈", "≡": "≢", "∼": "≁", "≈": "≉", "∥": "∦", "∣": "∤", "<": "≮", ">": "≯", "∃": "∄"}
_DELIM = {"(": "(", ")": ")", "[": "[", "]": "]", "|": "|", ".": "", "/": "/", "<": "⟨", ">": "⟩", "\\{": "{", "\\}": "}",
          "\\|": "‖", "\\langle": "⟨", "\\rangle": "⟩", "\\lfloor": "⌊", "\\rfloor": "⌋", "\\lceil": "⌈", "\\rceil": "⌉",
          "\\lvert": "|", "\\rvert": "|", "\\lVert": "‖", "\\rVert": "‖", "\\vert": "|", "\\Vert": "‖",
          "\\lbrace": "{", "\\rbrace": "}", "\\lbrack": "[", "\\rbrack": "]"}
_SIZES = {"big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr", "Biggl", "Biggr", "bigm", "Bigm"}
_IGNORE = {"displaystyle", "textstyle", "scriptstyle", "limits", "nolimits", "nonumber", "notag", "hline", "rm", "bf", "it"}
_TEXT = {"text", "textrm", "textbf", "textit", "textsf", "mbox", "hbox"}
_FONT = {"mathrm": "p", "operatorname": "p", "mathbf": "b", "boldsymbol": "bi", "bm": "bi", "mathit": "i", "mathsf": "p",
         "mathtt": "p", "mathbb": "bb", "mathcal": "cal", "mathscr": "cal", "mathfrak": "frak", "mathnormal": "i"}
_MATRIX = {"matrix": ("", ""), "smallmatrix": ("", ""), "pmatrix": ("(", ")"), "bmatrix": ("[", "]"),
           "Bmatrix": ("{", "}"), "vmatrix": ("|", "|"), "Vmatrix": ("‖", "‖"), "array": ("", ""), "cases": ("{", ""),
           "rcases": ("", "}"), "dcases": ("{", "")}
_ALIGN = {"aligned", "align", "align*", "alignat*", "gathered", "gather", "gather*", "split", "eqnarray", "eqnarray*",
          "equation", "equation*", "multline", "multline*"}
_REL = set("=<>≤≥≠≈≡∼≃≅∝→←⇒⇐⇔↔∈∉⊂⊆⊃⊇,，;；。：:&") | {"⟹", "⟺", "⟶"}
_TOKEN = re.compile(r"\\([A-Za-z]+\*?|[\s\S])|([\s\S])")
_CJK = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f]")
_TALL = re.compile(r"\\(?:[dtc]?frac|sum|prod|int|begin|binom|dbinom)(?![A-Za-z])")


def _tokens(s: str) -> List[str]:
    out = []
    for m in _TOKEN.finditer(s):
        t = m.group(0)
        if m.group(1) and m.group(1).endswith("*") and m.group(1)[:-1] != "operatorname":
            out += [t[:-1], "*"]
        else:
            out.append(t)
    return out


class _Parser:
    def __init__(self, src: str, rpr: str):
        self.t = _tokens(src)
        self.i = 0
        self.w = f'<w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/>{rpr}</w:rPr>'

    # ---- 基本工具
    def peek(self) -> str:
        return self.t[self.i] if self.i < len(self.t) else ""

    def skip(self) -> None:
        while self.peek().isspace() and self.peek():
            self.i += 1

    def run(self, text: str, sty: str = "", nor: bool = False) -> str:
        if not text:
            return ""
        pr = "<m:nor/>" if nor else {"p": '<m:sty m:val="p"/>', "b": '<m:sty m:val="b"/>', "bi": '<m:sty m:val="bi"/>',
                                     "cal": '<m:scr m:val="script"/>', "frak": '<m:scr m:val="fraktur"/>',
                                     "bb": '<m:scr m:val="double-struck"/><m:sty m:val="p"/>'}.get(sty, "")
        return (f"<m:r>{'<m:rPr>' + pr + '</m:rPr>' if pr else ''}{self.w}"
                f'<m:t xml:space="preserve">{escape(text)}</m:t></m:r>')

    def raw_group(self) -> str:
        """{…} 的原文（\\text、環境名稱用）。"""
        self.skip()
        if self.peek() != "{":
            if not self.peek():
                raise MathError("缺少參數")
            self.i += 1
            return self.t[self.i - 1]
        depth, start = 0, self.i + 1
        while self.i < len(self.t):
            depth += (self.t[self.i] == "{") - (self.t[self.i] == "}")
            self.i += 1
            if depth == 0:
                return "".join(self.t[start:self.i - 1])
        raise MathError("大括號不成對")

    def arg(self, sty: str = "") -> str:
        self.skip()
        if not self.peek():
            raise MathError("缺少參數")
        if self.peek() == "{":
            self.i += 1
            x = self.seq({"}"}, sty)
            self.expect("}")
            return x
        if self.peek().isdigit():                      # \\frac13、x^12：沒有大括號時只吃一個數字
            self.i += 1
            return self.run(self.t[self.i - 1], sty)
        return self.atom(sty)

    def expect(self, tok: str) -> None:
        if self.peek() != tok:
            raise MathError(f"缺少 {tok}")
        self.i += 1

    # ---- 語法
    def seq(self, stop, sty: str = "", until_rel: bool = False) -> str:
        out: List[str] = []
        while True:
            self.skip()
            tok = self.peek()
            if not tok:
                if stop and not until_rel and "" not in stop:
                    raise MathError("式子沒有結束")
                break
            if tok in stop:
                break
            if tok in ("}", "\\right", "\\end"):
                if until_rel:
                    break
                raise MathError(f"多出 {tok}")
            if until_rel and (tok in _REL or tok in ("+", "-", "\\\\", ")", "]") and (out or tok not in "+-")
                              or self.sym(tok) in _REL):
                break
            out.append(self.scripted(sty))
        return "".join(out)

    @staticmethod
    def sym(tok: str) -> str:
        c = tok[1:]
        return (_EXTRA.get(c) or mt._SYMBOLS.get(c, "")) if tok.startswith("\\") and c not in _FUNCS else ""

    def scripts(self) -> Tuple[Optional[str], Optional[str]]:
        sub = sup = None
        primes = 0
        while True:
            save = self.i
            self.skip()
            tok = self.peek()
            if tok in ("\\limits", "\\nolimits"):
                self.i += 1
            elif tok in ("'", "′", "’"):
                primes += 1
                self.i += 1
            elif tok == "_" and sub is None:
                self.i += 1
                sub = self.arg()
            elif tok == "^" and sup is None:
                self.i += 1
                sup = self.arg()
            elif tok in ("_", "^"):
                raise MathError("重複的上標或下標")
            else:
                self.i = save
                break
        if primes:
            sup = self.run("′" * primes) + (sup or "")
        return sub, sup

    @staticmethod
    def attach(base: str, sub: Optional[str], sup: Optional[str]) -> str:
        base = base or '<m:r><m:t>\u200b</m:t></m:r>'
        if sub is not None and sup is not None:
            return f"<m:sSubSup><m:e>{base}</m:e><m:sub>{sub}</m:sub><m:sup>{sup}</m:sup></m:sSubSup>"
        if sub is not None:
            return f"<m:sSub><m:e>{base}</m:e><m:sub>{sub}</m:sub></m:sSub>"
        if sup is not None:
            return f"<m:sSup><m:e>{base}</m:e><m:sup>{sup}</m:sup></m:sSup>"
        return base

    def operand(self) -> str:
        """函數或大型運算子後面的內容；沒有就放看不見的字，避免 Word 顯示虛線框。"""
        return self.seq({"}", "&", "\\\\", "\\right", "\\end"}, until_rel=True) or '<m:r><m:t>\u200b</m:t></m:r>'

    def scripted(self, sty: str) -> str:
        tok = self.peek()
        name = tok[1:] if tok.startswith("\\") else ""
        if tok in ("_", "^"):
            return self.attach("", *self.scripts())
        if name in _NARY:
            self.i += 1
            ch = _NARY[name]
            sub, sup = self.scripts()
            loc = "subSup" if ch in _INTEGRAL else "undOvr"
            hide = ("" if sub is not None else '<m:subHide m:val="1"/>') + ("" if sup is not None else '<m:supHide m:val="1"/>')
            return (f'<m:nary><m:naryPr><m:chr m:val="{ch}"/><m:limLoc m:val="{loc}"/>{hide}</m:naryPr>'
                    f"<m:sub>{sub or ''}</m:sub><m:sup>{sup or ''}</m:sup><m:e>{self.operand()}</m:e></m:nary>")
        if name in _FUNCS and name not in ("mod", "bmod"):
            self.i += 1
            fn = self.run(name, "p")
            sub, sup = self.scripts()
            if name in _LIMFUNC and sub is not None:
                fn = f"<m:limLow><m:e>{fn}</m:e><m:lim>{sub}</m:lim></m:limLow>"
                sub = None
            if sub is not None or sup is not None:
                fn = self.attach(fn, sub, sup)
            save = self.i
            self.skip()
            nxt = self.peek()
            self.i = save
            if not nxt or nxt in _REL or nxt in ("}", ")", "]", "&", "\\\\", "\\right", "\\end", "+", "-") or self.sym(nxt) in _REL:
                return fn
            return f"<m:func><m:fName>{fn}</m:fName><m:e>{self.func_arg()}</m:e></m:func>"
        return self.attach(self.atom(sty), *self.scripts())

    def func_arg(self) -> str:
        """sin 2x cos y → sin 的內容只有 2x。"""
        out: List[str] = []
        while True:
            self.skip()
            tok = self.peek()
            if (not tok or tok in _REL or tok in ("}", ")", "]", "&", "\\\\", "\\right", "\\end", "+", "-", "|", "/")
                    or self.sym(tok) in _REL or self.sym(tok) in ("·", "×", "±", "∓", "÷")
                    or tok[1:] in _FUNCS or tok[1:] in _NARY or (tok in ("(", "\\left") and out)):
                break
            bracket = tok in ("(", "\\left")
            out.append(self.scripted(""))
            if bracket:
                break
        return "".join(out) or '<m:r><m:t>\u200b</m:t></m:r>'

    def delim(self) -> str:
        self.skip()
        tok = self.peek()
        if tok not in _DELIM:
            raise MathError(f"不認得的括號 {tok}")
        self.i += 1
        return _DELIM[tok]

    @staticmethod
    def fence(beg: str, end: str, inner: str) -> str:
        return (f'<m:d><m:dPr><m:begChr m:val="{escape(beg)}"/><m:endChr m:val="{escape(end)}"/></m:dPr>'
                f"<m:e>{inner}</m:e></m:d>")

    def match_paren(self) -> int:
        """目前這個 ( 或 [ 的配對位置；同一層找不到就回 -1。"""
        depth = brace = 0
        for j in range(self.i, len(self.t)):
            tok = self.t[j]
            brace += (tok == "{") - (tok == "}")
            if brace < 0 or tok in ("\\\\", "&", "\\right"):
                return -1
            if brace == 0:
                depth += (tok in ("(", "[")) - (tok in (")", "]"))
                if depth == 0:
                    return j
        return -1

    def atom(self, sty: str = "") -> str:
        self.skip()
        tok = self.peek()
        self.i += 1
        if tok == "{":
            x = self.seq({"}"}, sty)
            self.expect("}")
            return x
        if not tok.startswith("\\"):
            if tok in ("(", "["):
                self.i -= 1
                j = self.match_paren()
                if j > 0 and _TALL.search("".join(self.t[self.i:j])):
                    end = self.t[j]
                    self.i += 1
                    inner = self.seq({end})            # 裡面的括號各自成對，第一個遇到的就是配對的那個
                    self.expect(end)
                    return self.fence(tok, end, inner)
                self.i += 1
                return self.run(tok, sty)
            if tok in ("~",):
                return self.run("\u00a0")
            if tok in ("&", "#", "%", "$"):
                raise MathError(f"不該出現的 {tok}")
            if _CJK.match(tok):
                while self.peek() and _CJK.match(self.peek()):
                    tok += self.peek()
                    self.i += 1
                return self.run(tok, nor=True)
            if tok.isdigit():
                while self.peek().isdigit() or (self.peek() == "." and self.i + 1 < len(self.t) and self.t[self.i + 1].isdigit()):
                    tok += self.peek()
                    self.i += 1
            return self.run({"-": "−", "*": "∗"}.get(tok, tok), sty)
        c = tok[1:]
        if c in ("frac", "dfrac", "tfrac", "cfrac"):
            a, b = self.arg(), self.arg()
            return f"<m:f><m:num>{a}</m:num><m:den>{b}</m:den></m:f>"
        if c in ("binom", "dbinom", "tbinom"):
            a, b = self.arg(), self.arg()
            return self.fence("(", ")", f'<m:f><m:fPr><m:type m:val="noBar"/></m:fPr><m:num>{a}</m:num><m:den>{b}</m:den></m:f>')
        if c == "sqrt":
            self.skip()
            deg = ""
            if self.peek() == "[":
                self.i += 1
                deg = self.seq({"]"})
                self.expect("]")
            e = self.arg()
            pr = "" if deg else '<m:radPr><m:degHide m:val="1"/></m:radPr>'
            return f"<m:rad>{pr}<m:deg>{deg}</m:deg><m:e>{e}</m:e></m:rad>"
        if c in _TEXT:
            return self.run(re.sub(r"\\([%$&#_{} ])", r"\1", self.plain(self.raw_group())), nor=True)
        if c.rstrip("*") in _FONT:
            return self.arg(_FONT[c.rstrip("*")])
        if c in _ACC:
            return f'<m:acc><m:accPr><m:chr m:val="{_ACC[c]}"/></m:accPr><m:e>{self.arg()}</m:e></m:acc>'
        if c in ("overline", "bar", "underline"):
            pos = "bot" if c == "underline" else "top"
            return f'<m:bar><m:barPr><m:pos m:val="{pos}"/></m:barPr><m:e>{self.arg()}</m:e></m:bar>'
        if c in ("overbrace", "underbrace"):
            up = c == "overbrace"
            g = (f'<m:groupChr><m:groupChrPr><m:chr m:val="{"⏞" if up else "⏟"}"/><m:pos m:val="{"top" if up else "bot"}"/>'
                 f'<m:vertJc m:val="{"bot" if up else "top"}"/></m:groupChrPr><m:e>{self.arg()}</m:e></m:groupChr>')
            sub, sup = self.scripts()
            note = sup if up else sub
            if (sub if up else sup) is not None:
                raise MathError("大括號註解位置不對")
            tag = "limUpp" if up else "limLow"
            return f"<m:{tag}><m:e>{g}</m:e><m:lim>{note}</m:lim></m:{tag}>" if note is not None else g
        if c in ("overset", "stackrel", "underset"):
            note, base = self.arg(), self.arg()
            tag = "limLow" if c == "underset" else "limUpp"
            return f"<m:{tag}><m:e>{base}</m:e><m:lim>{note}</m:lim></m:{tag}>"
        if c in ("xrightarrow", "xleftarrow"):
            note = self.arg()
            return f"<m:limUpp><m:e>{self.run('⟶' if c[1] == 'r' else '⟵')}</m:e><m:lim>{note}</m:lim></m:limUpp>"
        if c in ("boxed", "fbox"):
            return f"<m:borderBox><m:e>{self.arg()}</m:e></m:borderBox>"
        if c == "left":
            beg = self.delim()
            inner = self.seq({"\\right"})
            self.expect("\\right")
            return self.fence(beg, self.delim(), inner)
        if c in ("middle",) or c in _SIZES:
            return self.run(self.delim())
        if c == "begin":
            return self.env()
        if c == "not":
            self.skip()
            nxt = self.peek()
            ch = _NOT.get(self.sym(nxt) or nxt)
            if not ch:
                raise MathError("不認得的 \\not")
            self.i += 1
            return self.run(ch)
        if c in ("mod", "bmod"):
            return self.run(" mod ", "p")
        if c == "pmod":
            return self.run("(mod ", "p") + self.arg() + self.run(")", "p")
        if c in _SPACE:
            return self.run(_SPACE[c])
        if c in _IGNORE:
            return ""
        if c in _FUNCS:                                       # 例如 x^\max
            return self.run(c, "p")
        if c in ("{", "}", "%", "$", "&", "#", "_"):
            return self.run(c)
        s = _EXTRA.get(c) or mt._SYMBOLS.get(c)
        if s is None or not s.strip():
            raise MathError(f"不認得的指令 {tok}")
        return self.run(s, "p" if s in "ΓΔΘΛΞΠΣΥΦΨΩ" else sty)

    @staticmethod
    def plain(x: str) -> str:
        if re.search(r"\\[A-Za-z]|\$", x):
            raise MathError("文字裡有數學指令")
        return x

    def env(self) -> str:
        name = self.raw_group()
        if name not in _MATRIX and name not in _ALIGN:
            raise MathError(f"不認得的環境 {name}")
        if name in ("array", "alignat*"):
            self.raw_group()
        rows: List[List[str]] = [[]]
        while True:
            cell = self.seq({"&", "\\\\", "\\end"})
            rows[-1].append(cell)
            tok = self.peek()
            self.i += 1
            if tok == "&":
                continue
            if tok == "\\\\":
                self.skip()
                rows.append([])
                continue
            if self.raw_group() != name:
                raise MathError("環境頭尾不一致")
            break
        if len(rows) > 1 and not "".join(rows[-1]):
            rows.pop()
        if name in _ALIGN:
            amp = self.run("&")
            body = "".join(f"<m:e>{amp.join(r)}</m:e>" for r in rows)
            return f"<m:eqArr>{body}</m:eqArr>" if len(rows) > 1 else "".join(rows[0])
        beg, end = _MATRIX[name]
        n = max(len(r) for r in rows)
        jc = "left" if "cases" in name else "center"
        body = "".join("<m:mr>" + "".join(f"<m:e>{c}</m:e>" for c in r + [""] * (n - len(r))) + "</m:mr>" for r in rows)
        x = (f'<m:m><m:mPr><m:plcHide m:val="1"/><m:mcs><m:mc><m:mcPr><m:count m:val="{n}"/><m:mcJc m:val="{jc}"/></m:mcPr>'
             f"</m:mc></m:mcs></m:mPr>{body}</m:m>")
        return self.fence(beg, end, x) if beg or end else x


# ---------------------------------------------------------------- 核對
_BB_BACK = str.maketrans({"ℝ": "R", "ℕ": "N", "ℤ": "Z", "ℚ": "Q", "ℂ": "C", "ℙ": "P"})


def _letters(s: str) -> Counter:
    return Counter(ch for ch in s.translate(_BB_BACK) if ch.isascii() and ch.isalnum() or _CJK.match(ch) and not ch.isspace())


def _source_letters(src: str) -> Counter:
    src = src.replace("\\\\", " ")                    # 換行符號先拿掉，後面的字才不會被當成指令
    s = re.sub(r"\\begin\{(?:array|alignat\*)\}\s*\{[^}]*\}", " ", src)
    s = re.sub(r"\\(?:begin|end)\{[^}]*\}", " ", s)
    bb = {"N", "Z", "Q", "R", "C"}

    def cmd(m):
        c = m.group(1)
        return ("mod" if c in ("bmod", "pmod", "mod") else c) if c in _FUNCS or c in ("pmod",) or c in bb else " "
    return _letters(re.sub(r"\\([A-Za-z]+)", cmd, s))


def _output_text(xml: str) -> str:
    return re.sub(r"&(amp|lt|gt);", " ", "".join(re.findall(r"<m:t[^>]*>([^<]*)</m:t>", xml)))


def convert(src: str, rpr: str = "") -> str:
    """一條 LaTeX（不含 $）→ <m:oMath>。轉不了或核對不符就丟 MathError。"""
    s = (src or "").strip()
    p = _Parser(s, rpr)
    rows = [p.seq({"\\\\", ""})]
    while p.peek() == "\\\\":
        p.i += 1
        rows.append(p.seq({"\\\\", ""}))
    rows = [r for r in rows if r]
    if p.i < len(p.t) or not rows:
        raise MathError("式子沒有讀完" if rows else "空的公式")
    xml = rows[0] if len(rows) == 1 else "<m:eqArr>" + "".join(f"<m:e>{r}</m:e>" for r in rows) + "</m:eqArr>"
    if _source_letters(s) != _letters(_output_text(xml)):
        raise MathError("核對不符：數字或字母有缺漏")
    return f"<m:oMath>{xml}</m:oMath>"


# ---------------------------------------------------------------- 接進文件
class Maths:
    """一份文件裡的公式：編號、是否獨立一行、轉換結果與警告。"""

    def __init__(self) -> None:
        self.items: List[Tuple[str, bool]] = []
        self.done = 0
        self.warnings: List[str] = []
        self.failed: Dict[int, str] = {}

    def plain(self, text: str) -> str:
        """佔位字 → 一般文字（目錄、頁首、算欄寬用）。"""
        return _PH.sub(lambda m: mt.convert_math(self.items[int(m.group(1))][0]).strip(), text)


_STRONG = re.compile(r"\\[A-Za-z]|\^|_")


def _loose_cjk(x: str) -> bool:
    """中文在 \\text{} 外面：多半是兩條公式中間的句子，不是公式。"""
    return bool(_CJK.search(re.sub(r"\\(?:text|mbox|mathrm|textbf)\{[^}]*\}", "", x)))


def mask(markdown: str) -> Tuple[str, Maths]:
    """公式換成佔位字；程式碼區塊不動；區塊外零星的 LaTeX 指令照舊換成符號。"""
    ms = Maths()
    text = (markdown or "").replace(A, "").replace(Z, "")
    if "\\" not in text and "$" not in text:
        return text, ms
    parts = re.split(r"(```[\s\S]*?```|`[^`\n]+`)", text)
    for k in range(0, len(parts), 2):
        def blk(m):
            body = m.group("a") or m.group("b") or m.group("c") or m.group("d")
            if m.group("d") is not None and not mt._looks_math(body):
                return m.group(0)
            block = bool(m.group("a") or m.group("b"))
            if block:
                line = m.string[m.string.rfind("\n", 0, m.start()) + 1:m.start()]
                end = m.string.find("\n", m.end())
                tail = m.string[m.end():end if end >= 0 else None]
                if line.strip() or (tail.strip(" .。，,")):       # 夾在句子或表格裡：當行內公式
                    block = False
            ms.items.append((re.sub(r"\n\s*>?\s*", " ", body).strip(), block))
            ph = f"{A}{len(ms.items) - 1}{Z}"
            return f"\n{ph}\n" if block and "\n" in m.group(0) else ph
        # 「$x^2 = $」：AI 常在錢字號內側多留空格，去掉才認得出是公式
        text_k = re.sub(r"(?<![\\$])\$([^$\n]+)\$(?!\$)",
                        lambda m: f"${m.group(1).strip()}$" if _STRONG.search(m.group(1)) and not _loose_cjk(m.group(1)) else m.group(0),
                        parts[k])
        parts[k] = mt.render(mt._BLOCK_RE.sub(blk, text_k))
        for left in re.findall(r"\$[^$\n]*[\\^_][^$\n]*\$", parts[k]):
            ms.warnings.append(f"這段看起來像公式但沒有轉換，請檢查：{left[:80]}")
    return "".join(parts), ms


_RUN = re.compile(r"<w:r>(<w:rPr>(?:(?!</w:rPr>).)*</w:rPr>)?<w:t(?: xml:space=\"preserve\")?>([^<]*" + A + r"\d+" + Z + r"[^<]*)</w:t></w:r>", re.S)
_KEEP = re.compile(r"<w:(?:b|color|sz|szCs)(?: [^>]*)?/>")


def inject(xml: str, ms: Maths) -> str:
    """把寫好的 XML 裡的佔位字換成真公式；轉不了的用一般文字並記警告。"""
    if not ms.items:
        return xml

    def one(m):
        rpr = m.group(1) or ""
        keep = "".join(_KEEP.findall(rpr))
        out, pos, text = [], 0, m.group(2)

        def plain(s):
            return f'<w:r>{rpr}<w:t xml:space="preserve">{s}</w:t></w:r>' if s else ""
        for ph in _PH.finditer(text):
            out.append(plain(text[pos:ph.start()]))
            pos = ph.end()
            n = int(ph.group(1))
            src, block = ms.items[n]
            try:
                x = convert(src, keep)
                ms.done += 1
                alone = text == ph.group(0)
                # 行內公式單獨一格時 Word 會自動置中放大；後面放一個看不見的字就會照原本的對齊
                out.append(f"<m:oMathPara>{x}</m:oMathPara>" if block and alone
                           else x + (plain("\u200b") if alone else ""))
            except (MathError, IndexError, RecursionError) as e:
                if n not in ms.failed:
                    ms.failed[n] = src
                    ms.warnings.append(f"這條公式沒有轉成 Word 公式，改用文字，請檢查：{src[:80]}（{e or type(e).__name__}）")
                out.append(plain(escape(mt.convert_math(src).strip())))
        out.append(plain(text[pos:]))
        return "".join(out)
    xml = _RUN.sub(one, xml)
    return _PH.sub(lambda m: escape(mt.convert_math(ms.items[int(m.group(1))][0]).strip()), xml)      # 其他位置：文字
