# -*- coding: utf-8 -*-
"""寫進 Word／PPT／Excel／PDF 之前共用的一道處理，所有檔案格式、所有報表都走同一套：

- ```figure 區塊 → 畫成圖檔（core/figure.py），換成一般的圖片語法，各格式就都能放。
- 表格裡「=」開頭的格子 → 由程式算出數字（位置算法和 Excel 一樣），AI 不用心算。
- 表格下面一行「核對: B6 = B12」→ 算兩邊是否相等，不相等就回報（這行不會出現在文件裡）。
- 自己打的合計跟上面加起來不一樣 → 提醒。

不認識任何特定報表：損益表、績效表、課表都只是「有公式的表格」。
"""
from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import figure
from .xlsx_writer import _PCT_HEAD, convert, eval_formula

FIG_PREFIX = "syntra_fig_"
_FENCE = re.compile(r"^\s*(```|~~~)\s*([\w+-]*)")
_SEP = re.compile(r"^\s*\|?[\s:\-|]*-[\s:\-|]*\|?\s*$")
_CHECK = re.compile(r"^\s*(?:[-*>]\s*)?(?:核對|检查|檢查|check)\s*[:：]\s*(.+?)\s*={1,2}\s*(.+?)\s*$", re.I)
_CELLREF = re.compile(r"\b[A-Z]{1,2}\d{1,4}\b")
_SUM_ROW = re.compile(r"^\W*(合計|總計|小計|加總|total|subtotal|sum)\b", re.I)
_PAREN = re.compile(r"^[(（]\s*((?:NT\$|US\$|\$)?[\d,]+(?:\.\d+)?)\s*[)）]$")
_NOT_PCT = re.compile(r"倍|次|天|日|元|month|days?|times", re.I)
_PREFIX = re.compile(r"^(NT\$|US\$|\$|＄|¥|€|£)")


class Prepared:
    def __init__(self, md: str):
        self.md = md
        self.warnings: List[str] = []
        self.figures = 0
        self.codes: List[str] = []             # 畫成功而且沒有警告的描述（拿來學）
        self.formulas = 0
        self.checked = 0
        self._dir: Optional[str] = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self._dir:
            shutil.rmtree(self._dir, ignore_errors=True)

    def info(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        if self.figures:
            out["drawn"] = self.figures
        if self.formulas:
            out["computed_cells"] = self.formulas
        if self.checked:
            out["checked"] = self.checked
        return out


_CODE_FX = re.compile(r"^(\**)`+\s*(=[^`]+?)\s*`+(\**)$")


def _split(line: str) -> List[str]:
    """一列 → 各格文字；公式被包在 `反引號` 裡（模型常這樣寫）也當公式。"""
    return [_CODE_FX.sub(r"\1\2\3", c.strip()) for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _value(cell: str) -> Tuple[Any, Optional[str]]:
    s = re.sub(r"^\*\*(.*)\*\*$", r"\1", cell.strip()).strip()
    m = _PAREN.match(s)
    if m:
        v, k = convert(m.group(1))
        return (-v, k) if isinstance(v, (int, float)) else (s, None)
    return convert(s.replace("−", "-"))


def _decimals(s: str) -> int:
    m = re.search(r"\.(\d+)", s)
    return len(m.group(1)) if m else 0


def _show(v: float, rows: List[List[str]], r: int, c: int) -> str:
    """算出來的數字照同一欄的寫法顯示（千分位、小數、幣別、括號負數、百分比）。"""
    names = (rows[0][c] if c < len(rows[0]) else "", rows[r][0])
    typed = [(x, _value(x)[1]) for x in (row[c] for row in rows[1:] if c < len(row)) if x.strip() and "=" not in x[:4]]
    kinds = [k for _x, k in typed]
    if (any(_PCT_HEAD.search(n) and not _NOT_PCT.search(n) for n in names)
            or (kinds and all(k == "pct" for k in kinds))) and abs(v) < 100:
        return f"{v * 100:.1f}%".replace("-", "−")
    nums = [x for x, k in typed if k in ("int", "num", "cur")]
    if nums:
        dec = max(_decimals(x) for x in nums)
        dec = max(dec, 2) if abs(v) < 10 and abs(v - round(v)) > 1e-9 else dec
    else:
        dec = 0 if abs(v - round(v)) < 1e-9 or abs(v) >= 1000 else 2
    pre = {m.group(1) for m in (_PREFIX.match(x.strip("*( ")) for x in nums) if m}
    body = (pre.pop() if len(pre) == 1 and len(nums) else "") + f"{abs(v):,.{dec}f}"
    if v < 0 and float(f"{abs(v):.{dec}f}") > 0:
        return f"({body})" if any(_PAREN.match(x.strip("* ")) for x in nums) else "−" + body
    return body


def _grid(rows: List[List[str]]) -> Tuple[Dict[Tuple[int, int], Any], List[Tuple[int, int]]]:
    """表格 → 數值格；公式互相引用時多算幾輪。回傳 (格子, 算不出來的公式位置)。"""
    grid: Dict[Tuple[int, int], Any] = {}
    todo: Dict[Tuple[int, int], str] = {}
    for r, row in enumerate(rows):
        for c, x in enumerate(row):
            v, k = _value(x)
            if k == "formula":
                todo[(r, c)] = str(v)
            elif v is not None:
                grid[(r, c)] = v
    for _ in range(len(todo) + 1):
        moved = False
        for pos, f in list(todo.items()):
            refs = set()
            for m in re.finditer(r"([A-Z]{1,2})\$?(\d+)(?::\$?([A-Z]{1,2})\$?(\d+))?", f.upper().replace("$", "")):
                c0, r0 = _col(m.group(1)), int(m.group(2)) - 1
                c1, r1 = (_col(m.group(3)), int(m.group(4)) - 1) if m.group(3) else (c0, r0)
                refs |= {(r, c) for r in range(min(r0, r1), min(max(r0, r1), 5000) + 1) for c in range(min(c0, c1), max(c0, c1) + 1)}
            if pos in refs or refs & (todo.keys() - {pos}):
                continue
            v = eval_formula(f, grid)
            if v is not None:
                grid[pos] = v
                del todo[pos]
                moved = True
        if not moved:
            break
    return grid, list(todo)


def _col(s: str) -> int:
    n = 0
    for ch in s:
        n = n * 26 + ord(ch) - 64
    return n - 1


def _name(r: int, c: int) -> str:
    return (chr(65 + c) if c < 26 else chr(64 + c // 26) + chr(65 + c % 26)) + str(r + 1)


def _audit_sums(rows: List[List[str]], grid) -> List[str]:
    """自己打的合計數字和上面加起來對不對。各種小計寫法只要有一種加得起來就算對。"""
    out = []
    subs = [r for r in range(1, len(rows)) if _SUM_ROW.match(rows[r][0])]
    for r in subs:
        for c in range(1, len(rows[r])):
            if _value(rows[r][c])[1] not in ("int", "num", "cur") or _PCT_HEAD.search(rows[0][c] if c < len(rows[0]) else ""):
                continue
            above = [(q, grid[(q, c)]) for q in range(1, r) if isinstance(grid.get((q, c)), (int, float))]
            if len(above) < 2:
                continue
            got, tol = grid[(r, c)], 0.51 * 10 ** -_decimals(rows[r][c]) * max(1, len(above))
            tries = [sum(v for q, v in above if q not in subs), sum(v for q, v in above if q in subs)]
            tries += [sum(v for _q, v in above[k:]) for k in range(len(above) - 1)]
            if not any(abs(t - got) <= tol for t in tries):
                out.append(f"表格「{rows[r][0].strip('* ')}」的 {rows[0][c]} 寫 {rows[r][c]}，但上面加起來是 {tries[0]:,.10g}："
                           f"請改用公式（例如 =SUM({_name(1, c)}:{_name(r - 1, c)})）讓程式算")
    return out[:4]


def prepare(md: str, compute: bool = True, draw: bool = True) -> Prepared:
    """compute=False（Excel）：公式留著給 Excel 算，只做核對與提醒。用完要關（with …）才會刪掉暫存圖。"""
    p = Prepared(md or "")
    low = p.md.lower()
    if "|" not in p.md and "```figure" not in low and "~~~figure" not in low:
        return p
    lines = p.md.replace("\r\n", "\n").split("\n")
    out: List[str] = []
    last: Optional[Tuple[List[List[str]], Dict[Tuple[int, int], Any]]] = None
    i = 0
    while i < len(lines):
        m = _FENCE.match(lines[i])
        if m:
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith(m.group(1)):
                j += 1
            if draw and m.group(2).lower() in ("figure", "diagram"):
                out += _draw(p, "\n".join(lines[i + 1:j]))
            else:
                out += lines[i:j + 1]
            i = j + 1
            continue
        if "|" in lines[i] and i + 1 < len(lines) and "|" in lines[i + 1] and _SEP.match(lines[i + 1]):
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                j += 1
            rows = [_split(x) for k, x in enumerate(lines[i:j]) if k != 1]
            grid, stuck = _grid(rows)
            last = (rows, grid)
            p.warnings += _audit_sums(rows, grid)
            if compute:
                stuck_set, done = set(stuck), 0
                for r, row in enumerate(rows):
                    for c, x in enumerate(row):
                        bare = x.strip().strip("*").strip()
                        if r and bare.startswith("=") and len(bare) > 1:
                            if (r, c) in stuck_set:
                                p.warnings.append(f"公式算不出來：{_name(r, c)}「{bare}」，請檢查引用的格子（表頭是第 1 列）")
                                continue
                            txt = _show(grid[(r, c)], rows, r, c)
                            row[c] = f"**{txt}**" if x.strip().startswith("**") else txt
                            done += 1
                if done:
                    p.formulas += done
                    out += ["| " + " | ".join(rows[0]) + " |", lines[i + 1]] + ["| " + " | ".join(r) + " |" for r in rows[1:]]
                    i = j
                    continue
            fixed = lines[i:j]
            if any("`" in x for x in fixed):           # Excel：把反引號拿掉，才會變成真的公式
                fixed = ["| " + " | ".join(rows[0]) + " |", lines[i + 1]] + ["| " + " | ".join(r) + " |" for r in rows[1:]]
            out += fixed
            i = j
            continue
        m = _CHECK.match(lines[i].strip().strip("`"))
        if m and last and (_CELLREF.search(m.group(1).upper()) or _CELLREF.search(m.group(2).upper())):
            a, b = eval_formula("=" + m.group(1), last[1]), eval_formula("=" + m.group(2), last[1])
            if a is None or b is None:
                p.warnings.append(f"這條核對算不出來：{lines[i].strip()}")
            elif abs(a - b) > max(0.011, 1e-6 * max(abs(a), abs(b))):
                p.warnings.append(f"核對不符：{m.group(1)} 是 {a:,.10g}，{m.group(2)} 是 {b:,.10g}")
            else:
                p.checked += 1
            i += 1
            continue
        out.append(lines[i])
        i += 1
    p.md = "\n".join(out)
    p.warnings = p.warnings[:12]
    return p


def _draw(p: Prepared, code: str) -> List[str]:
    try:
        r = figure.render(code)
    except figure.FigureError as e:
        p.warnings.append(f"第 {p.figures + 1} 張圖沒有畫出來：{e}")
        p.figures += 1
        return ["", f"（圖 {p.figures} 沒有畫出來）", ""]
    p.figures += 1
    p.checked += r["checks"]
    if r["warnings"]:
        p.warnings += [f"第 {p.figures} 張圖：{w}" for w in r["warnings"]]
    else:
        p.codes.append(code)
    if p._dir is None:
        p._dir = tempfile.mkdtemp(prefix="syntra_figs_")
    f = Path(p._dir) / f"{FIG_PREFIX}{p.figures}.png"
    f.write_bytes(r["png"])
    title = re.sub(r"[\[\]\n]", " ", r["title"]).strip()
    return ["", f"![{title}]({f.as_posix()})", ""]
