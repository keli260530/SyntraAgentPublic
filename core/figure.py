# -*- coding: utf-8 -*-
"""通用繪圖：AI 用一小段「像 Python 的描述」組合出任何圖（幾何、心智圖、流程、組織、時程、瀑布圖、儀表…）。

不替每一種圖各寫一個功能：這裡只提供點、線、形狀、文字、節點與自動排版，由 AI 自己組合。
程式負責 AI 不擅長的部分：
- 精準計算（交點、垂足、內心、切點…），AI 不用自己估座標；
- check(條件, 說明)：把題目給的條件寫進來，畫完逐條核對，不符合就回報；
- 標籤自動找不壓線、不重疊的位置；真的放不下就回報，讓 AI 改版面。

安全：只執行白名單語法（沒有 import、沒有屬性存取、沒有檔案或網路），有步數與時間上限。
"""
from __future__ import annotations

import ast
import io
import math
import os
import re
import time
from functools import lru_cache
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

PALETTE = ("#2E86C1", "#E67E22", "#27AE60", "#8E44AD", "#C0392B", "#16A085", "#D4AC0D", "#7F8C8D")
INK = "#1F2933"
MAX_STEPS, MAX_SECONDS, MAX_ITEMS = 300_000, 6.0, 20_000
MAX_W, MAX_H = 450.0, 560.0          # 點（1/72 吋）：A4 內文寬度
MIN_PT = 7.0

GUIDE = """```figure 區塊：用像 Python 的描述畫圖（可用變數、for、if、def、lambda、串列、f-string；不能 import）。y 向上為正。
【計算】(x,y) 可直接加減乘：A+0.5*(B-A)。dist mid angle(A,B,C)頂點在B/度 foot(P,A,B) rotate(P,度,中心) reflect(P,A,B) polar(O,r,度)
 tri(a=BC,b=CA,c=AB)→A,B,C  circumcenter incenter centroid orthocenter(A,B,C)  area(*點)  p3(x,y,z)立體投影
 intersect(Line(A,B),Line(C,D))→點；有 Circle(O,r) 時→點的串列  tangents(P,Circle(O,r))→兩切點
 sin cos tan 用弧度，sind cosd tand 用度；sqrt pi log exp abs min max sum round len range sorted zip enumerate
【畫】line(A,B,…) polygon(A,B,C,fill=) circle(O,r) ellipse(O,a,b) arc(O,r,度1,度2) sector(O,r,度1,度2,fill=) plot(lambda x:…,x0,x1)
 point(P,"A") label(P,"字") text((x,y),"字",size=,bold=,align="left|center|right",rotate=) box(x,y,寬,高,"字",fill=)（x,y 是左下角）
 mark_angle(A,B,C,"60°") right_angle(A,B,C) ticks(A,B,1)等長記號 dim(A,B,"5 cm")尺寸線
 axes(x0,x1,y0,y1,xstep=,ystep=,xlabel=,ylabel=,grid=,xlabels=[類別])
 共用選項：color= fill= width= dash=True arrow="end|both" opacity=
【節點圖】node("id","文字",parent="id",fill=,shape="box|round|oval|diamond") edge("a","b","說明",dash=) layout("mindmap|down|right")；位置、大小、連線全自動。
 心智圖、組織圖、流程圖、架構圖都用這個，不要自己算座標。
【版面】canvas(width=440,height=240,equal=False)：資料圖表用（單位是點，x、y 各自縮放）；幾何圖不用寫。title("圖名")
【核對】check(dist(A,B)==5,"AB=5")：把題目每個條件都寫進來，不符合會回報；== 會自動容許小數誤差。
幾何圖要從條件「算出」座標，不要估；只畫題目給的條件，不要把答案標出來。"""


class FigureError(Exception):
    """描述有錯：訊息給 AI 看，要說得出是第幾行、怎麼改。"""


# ---------------------------------------------------------------- 安全執行
class Vec(tuple):
    """座標：可以加減、乘數字。"""

    def __add__(self, o):
        return Vec(a + b for a, b in zip(self, o)) if isinstance(o, tuple) and len(o) == len(self) else NotImplemented

    __radd__ = __add__

    def __sub__(self, o):
        return Vec(a - b for a, b in zip(self, o)) if isinstance(o, tuple) and len(o) == len(self) else NotImplemented

    def __mul__(self, k):
        return Vec(a * k for a in self) if isinstance(k, (int, float)) else NotImplemented

    __rmul__ = __mul__

    def __truediv__(self, k):
        return Vec(a / k for a in self)

    def __neg__(self):
        return Vec(-a for a in self)


def _isnum(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _vec(*a):
    return Vec(a) if len(a) in (2, 3) and all(_isnum(x) for x in a) else tuple(a)


_NODES = (ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.For, ast.While, ast.If, ast.IfExp, ast.Break, ast.Continue,
          ast.Pass, ast.FunctionDef, ast.Return, ast.Lambda, ast.arguments, ast.arg, ast.Name, ast.Load, ast.Store,
          ast.Constant, ast.Tuple, ast.List, ast.Dict, ast.Set, ast.Subscript, ast.Slice, ast.Starred, ast.Call, ast.keyword,
          ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.operator, ast.unaryop, ast.boolop, ast.cmpop,
          ast.JoinedStr, ast.FormattedValue, ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp, ast.comprehension,
          ast.Attribute)
_BAD_OPS = (ast.LShift, ast.RShift, ast.BitAnd, ast.BitOr, ast.BitXor, ast.MatMult, ast.Invert)
_METHODS = {list: {"append", "extend", "index", "count", "insert", "pop", "reverse"},
            dict: {"items", "keys", "values", "get"},
            str: {"upper", "lower", "strip", "split", "startswith", "endswith", "replace"}}


class _Guard:
    def __init__(self):
        self.n, self.t0 = 0, time.monotonic()

    def tick(self) -> bool:
        self.n += 1
        if self.n > MAX_STEPS or (self.n % 256 == 0 and time.monotonic() - self.t0 > MAX_SECONDS):
            raise FigureError("描述跑太久（迴圈太多），請簡化")
        return True

    def it(self, seq):
        for x in seq:
            self.tick()
            yield x

    @staticmethod
    def _size(v):
        if isinstance(v, int) and v.bit_length() > 2000:
            raise FigureError("數字太大")
        return v

    def mul(self, a, b):
        self.tick()
        for s, k in ((a, b), (b, a)):
            if isinstance(s, (str, list)) and isinstance(k, int) and len(s) * max(0, k) > MAX_ITEMS:
                raise FigureError("重複次數太多")
        return self._size(a * b)

    def add(self, a, b):
        self.tick()
        if isinstance(a, (str, list)) and isinstance(b, (str, list)) and len(a) + len(b) > MAX_ITEMS:
            raise FigureError("內容太長")
        return self._size(a + b)

    def pow(self, a, b):
        self.tick()
        if not (_isnum(a) and _isnum(b)) or abs(b) > 300 or (isinstance(a, int) and a.bit_length() * abs(b) > 2000):
            raise FigureError("次方太大")
        return a ** b

    def mod(self, a, b):
        if not (_isnum(a) and _isnum(b)):
            raise FigureError("% 只能用在數字；文字請用 f-string")
        return a % b

    @staticmethod
    def eq(a, b):
        if _isnum(a) and _isnum(b):
            return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6)
        if isinstance(a, Vec) and isinstance(b, tuple) and len(a) == len(b):
            return all(math.isclose(x, y, rel_tol=1e-6, abs_tol=1e-6) for x, y in zip(a, b))
        return a == b

    @staticmethod
    def fmt(v, spec=""):
        if not re.fullmatch(r"[<>^+,\- ]{0,3}\d{0,2},?(\.\d{1,2})?[dfeg%]?", spec or ""):
            raise FigureError(f"不支援的數字格式：{spec}")
        return format(v, spec) if spec else str(v)[:2000]

    def method(self, obj, name, *a, **k):
        self.tick()
        for t, names in _METHODS.items():
            if isinstance(obj, t) and name in names:
                if name == "replace" and len(obj) * (len(str(a[1])) + 1) > MAX_ITEMS:
                    raise FigureError("文字太長")
                r = getattr(obj, name)(*a, **k)
                if isinstance(r, str) and len(r) > MAX_ITEMS:
                    raise FigureError("文字太長")
                return r
        if isinstance(obj, str) and name == "join":
            return str(obj).join(str(x) for x in self.it(a[0]))[:MAX_ITEMS]
        raise FigureError(f"不支援 .{name}()")

    @staticmethod
    def attr(obj, name):
        i = {"x": 0, "y": 1, "z": 2}.get(name)
        if i is None or not isinstance(obj, Vec) or i >= len(obj):
            raise FigureError(f"不支援 .{name}")
        return obj[i]


class _Rewrite(ast.NodeTransformer):
    @staticmethod
    def _call(fn: str, args: list, kw: Optional[list] = None, at: Any = None):
        return ast.copy_location(ast.Call(ast.Name(fn, ast.Load()), args, kw or []), at)

    def generic_visit(self, node):
        if not isinstance(node, _NODES) or isinstance(node, _BAD_OPS):
            raise FigureError(f"第 {getattr(node, 'lineno', '?')} 行：不支援 {type(node).__name__}（只能用基本運算、迴圈和提供的函式）")
        return super().generic_visit(node)

    def visit_Name(self, node):
        if node.id.startswith("_"):
            raise FigureError(f"第 {node.lineno} 行：名稱不能用底線開頭")
        return node

    def visit_arg(self, node):
        if node.arg.startswith("_"):
            raise FigureError("名稱不能用底線開頭")
        node.annotation = None
        return node

    def visit_FunctionDef(self, node):
        if node.name.startswith("_") or node.decorator_list:
            raise FigureError(f"第 {node.lineno} 行：函式寫法不支援")
        node.returns = None
        self.generic_visit(node)
        node.body.insert(0, ast.copy_location(ast.Expr(self._call("_tick", [], at=node)), node))
        return node

    def visit_Lambda(self, node):
        self.generic_visit(node)
        node.body = ast.copy_location(ast.BoolOp(ast.And(), [self._call("_tick", [], at=node), node.body]), node)
        return node

    def visit_Tuple(self, node):
        self.generic_visit(node)
        return self._call("_vec", node.elts, at=node) if isinstance(node.ctx, ast.Load) else node

    def visit_BinOp(self, node):
        self.generic_visit(node)
        fn = {ast.Add: "_add", ast.Mult: "_mul", ast.Pow: "_pow", ast.Mod: "_mod"}.get(type(node.op))
        return self._call(fn, [node.left, node.right], at=node) if fn else node

    def visit_AugAssign(self, node):
        if not isinstance(node.target, ast.Name):
            raise FigureError(f"第 {node.lineno} 行：請改寫成 a = a + b")
        load = ast.copy_location(ast.Name(node.target.id, ast.Load()), node)
        return self.visit(ast.copy_location(
            ast.Assign([node.target], ast.copy_location(ast.BinOp(load, node.op, node.value), node)), node))

    def visit_Compare(self, node):
        self.generic_visit(node)
        if len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
            c = self._call("_eq", [node.left, node.comparators[0]], at=node)
            return c if isinstance(node.ops[0], ast.Eq) else ast.copy_location(ast.UnaryOp(ast.Not(), c), node)
        return node

    def visit_For(self, node):
        self.generic_visit(node)
        node.iter = self._call("_it", [node.iter], at=node)
        return node

    def visit_comprehension(self, node):
        self.generic_visit(node)
        node.iter = self._call("_it", [node.iter], at=node.iter)
        return node

    def visit_While(self, node):
        self.generic_visit(node)
        node.test = ast.copy_location(ast.BoolOp(ast.And(), [self._call("_tick", [], at=node), node.test]), node)
        return node

    def visit_FormattedValue(self, node):
        self.generic_visit(node)
        spec = node.format_spec or ast.copy_location(ast.Constant(""), node)
        return ast.copy_location(ast.FormattedValue(self._call("_fmt", [node.value, spec], at=node), -1, None), node)

    def visit_Call(self, node):
        if isinstance(node.func, ast.Attribute):
            obj, name = self.visit(node.func.value), node.func.attr
            args = [self.visit(a) for a in node.args]
            kws = [ast.keyword(k.arg, self.visit(k.value)) for k in node.keywords]
            return self._call("_method", [obj, ast.copy_location(ast.Constant(name), node), *args], kws, at=node)
        return self.generic_visit(node)

    def visit_Attribute(self, node):
        return self._call("_attr", [self.visit(node.value), ast.copy_location(ast.Constant(node.attr), node)], at=node)


# ---------------------------------------------------------------- 幾何計算
class Line:
    __slots__ = ("a", "b")

    def __init__(self, a, b):
        if dist(a, b) < 1e-12:
            raise FigureError("Line 的兩點重疊")
        self.a, self.b = Vec(a), Vec(b)


class Circle:
    __slots__ = ("o", "r")

    def __init__(self, o, r):
        self.o, self.r = Vec(o), float(r)


def dist(a, b) -> float:
    return math.dist(a, b)


def mid(a, b):
    return Vec((x + y) / 2 for x, y in zip(a, b))


def foot(p, a, b):
    a, b, p = Vec(a), Vec(b), Vec(p)
    d = b - a
    return a + d * (((p - a)[0] * d[0] + (p - a)[1] * d[1]) / (d[0] ** 2 + d[1] ** 2))


def angle(a, b, c) -> float:
    u, v = Vec(a) - Vec(b), Vec(c) - Vec(b)
    return abs(math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])))


def rotate(p, deg, about=(0, 0)):
    t, (x, y) = math.radians(deg), Vec(p) - Vec(about)
    return Vec(about) + Vec((x * math.cos(t) - y * math.sin(t), x * math.sin(t) + y * math.cos(t)))


def polar(o, r, deg):
    return Vec(o) + Vec((r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))))


def tri(a, b, c):
    """三邊長 a=BC、b=CA、c=AB → A, B, C（BC 在底邊）。"""
    if not (a + b > c and b + c > a and a + c > b):
        raise FigureError(f"三邊 {a}, {b}, {c} 組不成三角形")
    x = (a * a + c * c - b * b) / (2 * a)
    return Vec((x, math.sqrt(max(0.0, c * c - x * x)))), Vec((0, 0)), Vec((a, 0))


def area(*pts) -> float:
    return abs(sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(pts, pts[1:] + pts[:1]))) / 2


def centroid(*pts):
    return Vec(sum(p[i] for p in pts) / len(pts) for i in (0, 1))


def circumcenter(a, b, c):
    d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    if abs(d) < 1e-12:
        raise FigureError("三點共線，沒有外心")
    s = [p[0] ** 2 + p[1] ** 2 for p in (a, b, c)]
    return Vec(((s[0] * (b[1] - c[1]) + s[1] * (c[1] - a[1]) + s[2] * (a[1] - b[1])) / d,
                (s[0] * (c[0] - b[0]) + s[1] * (a[0] - c[0]) + s[2] * (b[0] - a[0])) / d))


def incenter(a, b, c):
    la, lb, lc = dist(b, c), dist(c, a), dist(a, b)
    return (Vec(a) * la + Vec(b) * lb + Vec(c) * lc) / (la + lb + lc)


def orthocenter(a, b, c):
    o = circumcenter(a, b, c)
    return Vec(a) + Vec(b) + Vec(c) - o * 2


def intersect(p, q):
    if isinstance(p, Line) and isinstance(q, Line):
        d1, d2 = p.b - p.a, q.b - q.a
        den = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(den) < 1e-12:
            raise FigureError("兩直線平行，沒有交點")
        w = q.a - p.a
        return p.a + d1 * ((w[0] * d2[1] - w[1] * d2[0]) / den)
    if isinstance(p, Circle) and isinstance(q, Line):
        p, q = q, p
    if isinstance(p, Line) and isinstance(q, Circle):
        f = foot(q.o, p.a, p.b)
        h = q.r ** 2 - dist(q.o, f) ** 2
        if h < -1e-9 * max(1.0, q.r ** 2):
            raise FigureError("直線和圓沒有交點")
        u = (p.b - p.a) / dist(p.a, p.b) * math.sqrt(max(0.0, h))
        return [f - u, f + u]
    if isinstance(p, Circle) and isinstance(q, Circle):
        d = dist(p.o, q.o)
        if d < 1e-12 or d > p.r + q.r + 1e-9 or d < abs(p.r - q.r) - 1e-9:
            raise FigureError("兩圓沒有交點")
        x = (d * d + p.r ** 2 - q.r ** 2) / (2 * d)
        u = (q.o - p.o) / d
        h = math.sqrt(max(0.0, p.r ** 2 - x * x))
        m, n = p.o + u * x, Vec((-u[1], u[0])) * h
        return [m + n, m - n]
    raise FigureError("intersect 要給 Line(A,B) 或 Circle(O,r)")


def tangents(p, c):
    if not isinstance(c, Circle):
        raise FigureError("tangents(P, Circle(O,r))")
    d = dist(p, c.o)
    if d <= c.r:
        raise FigureError("點在圓內，沒有切線")
    return intersect(Circle(mid(p, c.o), d / 2), c)


# ---------------------------------------------------------------- 字型
_FONTS = {
    "text": ("msjh.ttc", "msyh.ttc", "YuGothM.ttc", "malgun.ttf", "segoeui.ttf", "arial.ttf"),
    "bold": ("msjhbd.ttc", "msyhbd.ttc", "YuGothB.ttc", "malgunbd.ttf", "segoeuib.ttf", "arialbd.ttf"),
    "math": ("cambriai.ttf", "timesi.ttf", "georgiai.ttf"),
    "symbol": ("cambria.ttc", "seguisym.ttf", "segoeui.ttf", "arial.ttf"),
}


@lru_cache(maxsize=512)
def _font(name: str, px: int):
    from PIL import ImageFont
    return ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name), px)


@lru_cache(maxsize=16)
def _available(kind: str) -> Tuple[str, ...]:
    out = []
    for n in _FONTS[kind]:
        try:
            _font(n, 20)
            out.append(n)
        except OSError:
            pass
    return tuple(out)


@lru_cache(maxsize=8192)
def _has(name: str, ch: str) -> bool:
    if ch.isspace():
        return True
    f = _font(name, 24)
    m, miss = f.getmask(ch), f.getmask("\U000F1234")
    return not (m.size == miss.size and bytes(m) == bytes(miss))


def _runs(s: str, kind: str) -> List[Tuple[str, str]]:
    """每個字挑得出字形的字型（韓文、日文、數學符號混在一起也不會變方框）。"""
    chain = list(_available(kind)) + [n for k in ("text", "symbol") for n in _available(k)]
    if not chain:
        raise FigureError("這台電腦找不到可用的字型")
    out: List[List[str]] = []
    for ch in s:
        name = next((n for n in chain if _has(n, ch)), chain[0])
        if out and out[-1][0] == name:
            out[-1][1] += ch
        else:
            out.append([name, ch])
    return [(a, b) for a, b in out]


def _text_w(s: str, pt: float, kind: str) -> float:
    return sum(_font(n, 100).getlength(t) for n, t in _runs(s, kind)) * pt / 100


def _wrap(s: str, pt: float, kind: str, width: float) -> List[str]:
    out: List[str] = []
    for para in str(s).split("\n"):
        cur = ""
        for tok in re.findall(r"[A-Za-z0-9_.,%$()+\-/]+|\s+|.", para):
            if cur and _text_w(cur + tok, pt, kind) > width:
                out.append(cur.rstrip())
                cur = tok.lstrip()
            else:
                cur += tok
        out.append(cur.rstrip())
    return out or [""]


# ---------------------------------------------------------------- 畫布
class _Text:
    __slots__ = ("p", "s", "pt", "color", "kind", "ax", "ay", "auto", "rot", "rect", "gap", "halo", "lines")

    def __init__(self, p, s, pt, color, kind, ax=0.5, ay=0.5, auto=None, rot=0, gap=0.0, halo=False, lines=None):
        self.p, self.s, self.pt, self.color, self.kind = p, s, pt, color, kind
        self.ax, self.ay, self.auto, self.rot, self.gap, self.halo = ax, ay, auto, rot, gap, halo
        self.lines = lines or str(s).split("\n")
        self.rect = (0.0, 0.0, 0.0, 0.0)

    def size(self) -> Tuple[float, float]:
        w = max(_text_w(x, self.pt, self.kind) for x in self.lines)
        h = len(self.lines) * self.pt * 1.28
        return (h, w) if self.rot % 180 else (w, h)


def _clean(s: Any) -> str:
    s = str(s)
    if "$" in s or "\\" in s:
        from .math_text import render
        s = render(s if "$" in s else f"${s}$")
    return s.replace("\r", "")[:400]


def _on(v: Any) -> bool:
    return bool(v) and str(v).lower() not in ("none", "no", "false", "solid")


class Canvas:
    def __init__(self):
        self.fills: List[tuple] = []             # (世界座標點, 顏色, 透明度)
        self.strokes: List[tuple] = []           # (世界座標點, 顏色, 粗細, 虛線, 箭頭, 是否避讓)
        self.dots: List[tuple] = []
        self.grid: List[tuple] = []              # 格線：畫在所有圖形下面
        self.texts: List[_Text] = []
        self.boxes: List[tuple] = []             # (x, y, w, h, 文字, 選項)
        self.late: List[Callable[[], None]] = []          # 知道比例後才能畫的（角度記號、箭頭…）
        self.nodes: Dict[str, Dict[str, Any]] = {}
        self.edges: List[tuple] = []
        self.kind = ""
        self.caption = ""
        self.size: Optional[Tuple[float, float]] = None
        self.equal = True
        self.checks: List[Tuple[bool, str]] = []
        self.warnings: List[str] = []
        self.box_ext: List[tuple] = []

    # ---- 給描述用的函式
    def _add(self, box: list, item) -> None:
        if len(self.fills) + len(self.strokes) + len(self.texts) + len(self.dots) > MAX_ITEMS:
            raise FigureError("圖形太多")
        box.append(item)

    def _stroke(self, pts, color=INK, width=1.3, dash=False, arrow="", avoid=True):
        pts = [Vec((float(p[0]), float(p[1]))) for p in pts]
        if any(not math.isfinite(v) for p in pts for v in p):
            raise FigureError("座標不是有效的數字")
        if len(pts) > 1:
            self._add(self.strokes, (pts, color, float(width), _on(dash), str(arrow or ""), avoid))

    def line(self, *pts, color=INK, width=1.3, dash=False, arrow="", label="", **_):
        pts = pts[0] if len(pts) == 1 and isinstance(pts[0], (list, tuple)) and not isinstance(pts[0], Vec) else pts
        if len(pts) == 1 and isinstance(pts[0], Line):
            pts = (pts[0].a, pts[0].b)
        self._stroke(pts, color, width, dash, {True: "end"}.get(arrow, arrow))
        if label:
            self.label(mid(pts[0], pts[-1]), label, color=color)

    def polygon(self, *pts, color=INK, fill=None, width=1.3, dash=False, opacity=1.0, **_):
        pts = pts[0] if len(pts) == 1 and isinstance(pts[0], (list, tuple)) and not isinstance(pts[0], Vec) else pts
        if len(pts) < 3:
            raise FigureError("polygon 至少要三個點")
        if _on(fill):
            self._add(self.fills, ([Vec(p[:2]) for p in pts], fill, float(opacity)))
        if _on(color):
            self._stroke([*pts, pts[0]], color, width, dash)

    def _arc_pts(self, o, a, b, d0, d1):
        n = max(8, min(180, int(abs(d1 - d0) / 2)))
        return [Vec((o[0] + a * math.cos(math.radians(d0 + (d1 - d0) * k / n)),
                     o[1] + b * math.sin(math.radians(d0 + (d1 - d0) * k / n)))) for k in range(n + 1)]

    def circle(self, o, r=None, **kw):
        if isinstance(o, Circle):
            o, r = o.o, o.r
        self.ellipse(o, r, r, **kw)

    def ellipse(self, o, a, b, color=INK, fill=None, width=1.3, dash=False, opacity=1.0, **_):
        pts = self._arc_pts(o, a, b, 0, 360)
        if _on(fill):
            self._add(self.fills, (pts, fill, float(opacity)))
        if _on(color):
            self._stroke(pts, color, width, dash)

    def arc(self, o, r, d0, d1, color=INK, width=1.3, dash=False, arrow="", ry=None, **_):
        self._stroke(self._arc_pts(o, r, ry or r, d0, d1), color, width, dash, arrow)

    def sector(self, o, r, d0, d1, fill=None, color=INK, inner=0, width=1.0, opacity=1.0, **_):
        pts = self._arc_pts(o, r, r, d0, d1) + (self._arc_pts(o, inner, inner, d1, d0) if inner else [Vec(o)])
        self.polygon(*pts, fill=fill, color=color, width=width, opacity=opacity)

    def plot(self, f, x0, x1, color=PALETTE[0], width=1.8, dash=False, **_):
        """函數圖形；遇到漸近線、沒定義的地方自動斷開。"""
        ys, seg = [], []
        n = 400
        for k in range(n + 1):
            x = x0 + (x1 - x0) * k / n
            try:
                y = float(f(x))
                ys.append((x, y if math.isfinite(y) else None))
            except (ValueError, ZeroDivisionError, OverflowError, TypeError):
                ys.append((x, None))
        good = sorted(y for _x, y in ys if y is not None)
        if not good:
            raise FigureError("plot 的函數在這個範圍沒有值")
        lo, hi = good[len(good) // 50], good[-1 - len(good) // 50]
        lim = self._ylim if getattr(self, "_ylim", None) else (lo - 3 * (hi - lo) - 1, hi + 3 * (hi - lo) + 1)
        span = lim[1] - lim[0]
        for (x, y), prev in zip(ys, [(None, None)] + ys[:-1]):
            jump = prev[1] is not None and y is not None and abs(y - prev[1]) > span * 0.9
            if y is None or jump or not (lim[0] - 1e-9 <= y <= lim[1] + 1e-9):
                self._stroke(seg, color, width, dash)
                seg = []
                if y is None or not (lim[0] <= y <= lim[1]):
                    continue
            seg.append((x, y))
        self._stroke(seg, color, width, dash)

    def point(self, p, s="", at=None, color=INK, r=2.0, size=11, dot=True, **_):
        if dot:
            self._add(self.dots, (Vec(p[:2]), color, float(r)))
        if s:
            self.label(p, s, at=at, size=size)

    def label(self, p, s, at=None, color=INK, size=11, **_):
        s = _clean(s)
        kind = "math" if re.fullmatch(r"[A-Za-z][A-Za-z0-9′'₀-₉]{0,2}", s) else "text"
        self._add(self.texts, _Text(Vec(p[:2]), s, float(size), color, kind, auto=str(at or "auto"), gap=4.0, halo=True))

    def text(self, p, s, size=11, color=INK, bold=False, align="center", rotate=0, valign="middle", **_):
        ax = {"left": 0.0, "right": 1.0}.get(str(align), 0.5)
        ay = {"top": 0.0, "bottom": 1.0}.get(str(valign), 0.5)
        self._add(self.texts, _Text(Vec(p[:2]), _clean(s), float(size), color, "bold" if bold else "text", ax, ay, rot=int(rotate)))

    def box(self, x, y=None, w=None, h=None, s="", fill=None, color=INK, size=11, bold=False, text_color=None, radius=0,
            width=1.0, align="center", **_):
        if isinstance(x, tuple):                       # box((x,y), w, h, "字")
            x, y, w, h, s = x[0], x[1], y, w, (h if isinstance(h, str) else s)
        if w is None or h is None:
            raise FigureError("box(x, y, 寬, 高, \"字\")")
        if w < 0:
            x, w = x + w, -w
        if h < 0:
            y, h = y + h, -h
        self._add(self.boxes, (float(x), float(y), float(w), float(h), _clean(s),
                               {"fill": fill, "color": color, "size": float(size), "bold": bold, "text_color": text_color,
                                "radius": radius, "width": float(width), "align": align}))

    def mark_angle(self, a, b, c, s="", r=16, color=INK, **_):
        a, b, c = Vec(a), Vec(b), Vec(c)

        def draw():
            d0 = math.degrees(math.atan2(a[1] - b[1], a[0] - b[0]))
            d1 = math.degrees(math.atan2(c[1] - b[1], c[0] - b[0]))
            sweep = (d1 - d0 + 180) % 360 - 180
            rr = r / self.sx
            self._stroke(self._arc_pts(b, rr, rr, d0, d0 + sweep), color, 1.0, avoid=False)
            if s:
                t = _Text(polar(b, rr + (8 + 3 * len(_clean(s))) / self.sx, d0 + sweep / 2), _clean(s), 9.5, color, "text", halo=True)
                self.texts.append(t)
        self.late.append(draw)

    def right_angle(self, a, b, c, r=8, color=INK, **_):
        a, b, c = Vec(a), Vec(b), Vec(c)
        self.checks.append((abs(angle(a, b, c) - 90) < 0.01, f"直角記號那個角實際是 {angle(a, b, c):.1f}°，不是 90°"))

        def draw():
            u, v = (a - b) / dist(a, b) * (r / self.sx), (c - b) / dist(c, b) * (r / self.sx)
            self._stroke([b + u, b + u + v, b + v], color, 1.0, avoid=False)
        self.late.append(draw)

    def ticks(self, a, b, n=1, color=INK, **_):
        a, b = Vec(a), Vec(b)

        def draw():
            u = (b - a) / dist(a, b)
            v = Vec((-u[1], u[0])) * (4.5 / self.sx)
            for k in range(int(n)):
                m = mid(a, b) + u * ((k - (n - 1) / 2) * 3.5 / self.sx)
                self._stroke([m - v, m + v], color, 1.1, avoid=False)
        self.late.append(draw)

    def dim(self, a, b, s="", offset=14, color="#52606D", **_):
        a, b = Vec(a), Vec(b)

        def draw():
            u = (b - a) / dist(a, b)
            v = Vec((-u[1], u[0])) * (offset / self.sx)
            self._stroke([a + v, b + v], color, 0.9, arrow="both")
            for p in (a, b):
                self._stroke([p + v * 0.25, p + v * 1.25], color, 0.7, avoid=False)
            self.texts.append(_Text(mid(a, b) + v, _clean(s or f"{dist(a, b):g}"), 9.5, color, "text", auto="auto", gap=3.0, halo=True))
        self.late.append(draw)

    def axes(self, x0, x1, y0, y1, xstep=None, ystep=None, xlabel="", ylabel="", grid=False, xlabels=None, fmt=None, **_):
        if not (x1 > x0 and y1 > y0):
            raise FigureError("axes(x 最小, x 最大, y 最小, y 最大)")
        self._ylim = (y0, y1)
        ox, oy = (0 if x0 <= 0 <= x1 else x0), (0 if y0 <= 0 <= y1 else y0)
        xs, ys = xstep or _nice((x1 - x0) / 7), ystep or _nice((y1 - y0) / 5)
        if (x1 - x0) / xs > 60 or (y1 - y0) / ys > 60:
            # 刻度給得太密（或給錯單位）→ 自動換成看得清楚的間隔，不必整張重畫
            xs = xs if (x1 - x0) / xs <= 60 else _nice((x1 - x0) / 7)
            ys = ys if (y1 - y0) / ys <= 60 else _nice((y1 - y0) / 5)

        def seq(lo, hi, st):
            k = math.ceil(lo / st - 1e-9)
            return [i * st for i in range(k, int(math.floor(hi / st + 1e-9)) + 1)]
        num = (lambda v: f"{v:,.0f}" if abs(v) >= 1000 else f"{v:g}") if not callable(fmt) else fmt
        for y in seq(y0, y1, ys):
            if grid:
                self.grid.append(((x0, y), (x1, y)))
            if abs(y - oy) > 1e-9 or not (x0 < 0 < x1):
                self._add(self.texts, _Text(Vec((ox, y)), num(round(y, 10)).replace("-", "−"), 8.5, "#52606D", "text", 1.0, 0.5, gap=5.0, auto="fixed-left", halo=True))
        if xlabels:
            step = (x1 - x0) / len(xlabels)
            for i, s in enumerate(xlabels):
                self._add(self.texts, _Text(Vec((x0 + (i + 0.5) * step, y0)), _clean(s), 9, INK, "text", 0.5, 0.0, gap=5.0, auto="fixed-down"))
        else:
            for x in seq(x0, x1, xs):
                if grid:
                    self.grid.append(((x, y0), (x, y1)))
                if abs(x - ox) > 1e-9 or not (y0 < 0 < y1):
                    self._add(self.texts, _Text(Vec((x, oy)), num(round(x, 10)).replace("-", "−"), 8.5, "#52606D", "text", 0.5, 0.0, gap=5.0, auto="fixed-down", halo=True))
        tip = "" if xlabels else "end"
        self._stroke([(x0, oy), (x1, oy)], INK, 1.1, arrow=tip)
        self._stroke([(ox, y0), (ox, y1)], INK, 1.1, arrow=tip)
        if xlabel:
            self._add(self.texts, _Text(Vec((x1, oy)), _clean(xlabel), 10, INK, "text", 0.0, 0.5, gap=6.0, auto="fixed-right"))
        if ylabel:
            self._add(self.texts, _Text(Vec((ox, y1)), _clean(ylabel), 10, INK, "text", 0.5, 1.0, gap=5.0, auto="fixed-up"))

    def node(self, i, s=None, parent=None, fill=None, shape="round", size=None, color=None, **_):
        self.nodes[str(i)] = {"s": _clean(i if s is None else s), "fill": fill, "shape": str(shape), "size": size, "color": color}
        if len(self.nodes) > 300:
            raise FigureError("節點太多（最多 300 個），請拆成幾張圖")
        if parent is not None:
            self.edges.append((str(parent), str(i), "", False, True))

    def edge(self, a, b, s="", dash=False, **_):
        self.edges.append((str(a), str(b), _clean(s), _on(dash), False))

    def layout(self, kind="", **_):
        self.kind = str(kind).lower()

    def canvas(self, width=None, height=None, equal=True, **_):
        self.size = (min(MAX_W, float(width or 440)), min(MAX_H, float(height or 260)))
        self.equal = bool(equal)

    def title(self, s, **_):
        self.caption = _clean(s)

    def check(self, ok, why="", *_):
        self.checks.append((bool(ok), _clean(why) or "條件"))

    # ---- 座標換算
    def dev(self, p) -> Tuple[float, float]:
        return (p[0] - self.wx) * self.sx, (self.wy - p[1]) * self.sy

    def _fit(self) -> None:
        pts = [p for f in self.fills for p in f[0]] + [p for s in self.strokes for p in s[0]] + [d[0] for d in self.dots]
        pts += [c for x, y, w, h, _s, _o in self.boxes for c in ((x, y), (x + w, y + h))] + [t.p for t in self.texts]
        if not pts:
            raise FigureError("沒有畫任何東西")
        x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
        y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
        w, h = max(x1 - x0, 1e-9), max(y1 - y0, 1e-9)
        tw, th = self.size or (270.0, 230.0)
        self.sx, self.sy = tw / w, th / h
        if self.equal:
            self.sx = self.sy = min(self.sx, self.sy)
        self.wx, self.wy = x0, y1

    # ---- 節點自動排版（單位＝點）
    def _place_nodes(self) -> None:
        for a, b, *_ in self.edges:
            for i in (a, b):
                if i not in self.nodes:
                    self.nodes[i] = {"s": i, "fill": None, "shape": "round", "size": None, "color": None}
        kids: Dict[str, List[str]] = {i: [] for i in self.nodes}
        par: Dict[str, str] = {}
        for a, b, _s, _d, tree in self.edges:
            if a != b and b not in kids[a]:
                kids[a].append(b)
            if tree:
                par[b] = a
        is_tree = bool(par) and all(e[4] for e in self.edges)
        kind = self.kind or ("mindmap" if is_tree else "down")
        mind = "mind" in kind or "radial" in kind
        right = kind.startswith("right")
        depth = self._ranks(kids)
        roots = [i for i in self.nodes if i not in {b for _a, b, *_r in self.edges}] or [next(iter(self.nodes))]
        branch: Dict[str, int] = {}
        for k, c in enumerate(c for r in roots for c in kids[r]):
            stack = [c]
            while stack:
                i = stack.pop()
                if i in branch:
                    continue
                branch[i] = k
                stack += kids[i]
        for i, n in self.nodes.items():
            root = i in roots and (is_tree or mind)
            n["pt"] = float(n["size"] or (13 if root else 11 if depth[i] <= 1 else 10))
            n["kind"] = "bold" if root or (mind and depth[i] == 1) else "text"
            n["lines"] = _wrap(n["s"], n["pt"], n["kind"], 150 if not mind or depth[i] < 2 else 130)
            w = max(_text_w(x, n["pt"], n["kind"]) for x in n["lines"])
            h = len(n["lines"]) * n["pt"] * 1.28
            grow = 1.45 if n["shape"] in ("diamond", "oval") else 1.0
            n["w"], n["h"] = max(34.0, w * grow + 18), h * grow + 11
            base = PALETTE[branch.get(i, 0) % len(PALETTE)]
            n["base"] = base
            if n["fill"] is None:
                n["fill"] = "#1F4E79" if root else (_mix(base, 0.82) if is_tree or mind else "#EAF2F8")
            n["ink"] = n["color"] or ("#FFFFFF" if _dark(n["fill"]) else INK)
        if mind:
            self._mindmap(roots[0], kids)
            loose = [i for i in self.nodes if "x" not in self.nodes[i]]
            if loose:
                raise FigureError("心智圖只能有一個中心；這些節點沒有接到中心：" + "、".join(loose[:5]))
        elif is_tree and len(roots) == 1:
            self._tree(roots[0], kids, right)
        else:
            self._layers(depth, kids, right)
        for i, n in self.nodes.items():
            x, y, w, h = n["x"], n["y"], n["w"], n["h"]
            if n["shape"] == "diamond":
                pts = [Vec(q) for q in ((x, y + h / 2), (x + w / 2, y), (x, y - h / 2), (x - w / 2, y))]
            elif n["shape"] == "oval":
                pts = self._arc_pts((x, y), w / 2, h / 2, 0, 360)
            else:
                pts = _round_rect(x - w / 2, y - h / 2, w, h, 5 if n["shape"] == "round" else 0)
            self.fills.append((pts, n["fill"], 1.0))
            self._stroke([*pts, pts[0]], n["base"] if is_tree or mind else "#5D7F9A", 1.1, avoid=False)
            self.texts.append(_Text(Vec((x, y)), n["s"], n["pt"], n["ink"], n["kind"], lines=n["lines"]))
        self._draw_edges(mind, is_tree, right)

    def _ranks(self, kids) -> Dict[str, int]:
        """每個節點在第幾層（最長路徑；有迴圈的邊不算）。"""
        order, state = [], {}
        back = set()
        for start in self.nodes:
            if start in state:
                continue
            stack = [(start, iter(kids[start]))]
            state[start] = 1
            while stack:
                i, it = stack[-1]
                nxt = next(it, None)
                if nxt is None:
                    state[i] = 2
                    order.append(i)
                    stack.pop()
                elif nxt not in state:
                    state[nxt] = 1
                    stack.append((nxt, iter(kids[nxt])))
                elif state[nxt] == 1:
                    back.add((i, nxt))
        rank = {i: 0 for i in self.nodes}
        for i in reversed(order):
            for c in kids[i]:
                if (i, c) not in back:
                    rank[c] = max(rank[c], rank[i] + 1)
        self.back = back
        return rank

    def _mindmap(self, root, kids) -> None:
        N = self.nodes

        def tall(i) -> float:
            return max(N[i]["h"] + 8, sum(tall(c) for c in kids[i]))

        def put(i, x, y, side) -> None:
            n = N[i]
            n["x"], n["y"], n["side"] = x + side * n["w"] / 2, y, side
            top = y + sum(tall(c) for c in kids[i]) / 2
            for c in kids[i]:
                h = tall(c)
                put(c, x + side * (n["w"] + 26), top - h / 2, side)
                top -= h
        hs = [(c, tall(c)) for c in kids[root]]
        total, acc, right, left = sum(h for _c, h in hs), 0.0, [], []
        for c, h in hs:
            (right if acc + h / 2 <= total / 2 or not right else left).append((c, h))
            acc += h
        r = N[root]
        r["x"] = r["y"] = 0.0
        r["side"] = 0
        for grp, side in ((right, 1), (left[::-1], -1)):
            top = sum(h for _c, h in grp) / 2
            for c, h in grp:
                put(c, side * (r["w"] / 2 + 34), top - h / 2, side)
                top -= h

    def _tree(self, root, kids, right) -> None:
        N, k = self.nodes, ("h" if right else "w")

        def span(i) -> float:
            return max(N[i][k] + 14, sum(span(c) for c in kids[i]))
        lev: Dict[int, float] = {}

        def deep(i, d) -> None:
            lev[d] = max(lev.get(d, 0), N[i]["w" if right else "h"])
            for c in kids[i]:
                deep(c, d + 1)
        deep(root, 0)

        def put(i, a, d, off) -> None:
            n = N[i]
            if right:
                n["x"], n["y"] = off + lev[d] / 2, -a
            else:
                n["x"], n["y"] = a, -(off + lev[d] / 2)
            at = a - sum(span(c) for c in kids[i]) / 2
            for c in kids[i]:
                s = span(c)
                put(c, at + s / 2, d + 1, off + lev[d] + 28)
                at += s
        put(root, 0.0, 0, 0.0)

    def _layers(self, rank, kids, right) -> None:
        N = self.nodes
        rows: Dict[int, List[str]] = {}
        for i in N:
            rows.setdefault(rank[i], []).append(i)
        near: Dict[str, List[str]] = {i: [] for i in N}
        for a in kids:
            for b in kids[a]:
                near[a].append(b)
                near[b].append(a)
        for sweep in range(8):                      # 依鄰居平均位置重排，減少連線交叉
            for r in sorted(rows, reverse=bool(sweep % 2)):
                pos = {i: k / max(1, len(row)) for row in rows.values() for k, i in enumerate(row)}
                other = r - 1 if sweep % 2 == 0 else r + 1
                rows[r].sort(key=lambda i: (lambda q: sum(q) / len(q) if q else pos[i])([pos[j] for j in near[i] if rank[j] == other]))
        labelled = any(e[2] for e in self.edges)
        off = 0.0
        for r in sorted(rows):
            row = rows[r]
            along, across = ("h", "w") if right else ("w", "h")
            thick = max(N[i][across] for i in row)
            length = sum(N[i][along] for i in row) + 24 * (len(row) - 1)
            at = -length / 2
            for i in row:
                c = at + N[i][along] / 2
                N[i]["x"], N[i]["y"] = (off + thick / 2, -c) if right else (c, -(off + thick / 2))
                at += N[i][along] + 24
            off += thick + (44 if labelled else 32)

    def _draw_edges(self, mind, is_tree, right) -> None:
        N = self.nodes
        for a, b, s, dash, _t in self.edges:
            p, q = N[a], N[b]
            if a == b:
                continue
            if mind:
                sd = q["side"] or 1
                x0, x1 = p["x"] + (sd * p["w"] / 2), q["x"] - sd * q["w"] / 2
                pts = [Vec((x0 + (x1 - x0) * t, p["y"] + (q["y"] - p["y"]) * (3 * t * t - 2 * t ** 3))) for t in [k / 16 for k in range(17)]]
                self._stroke(pts, q["base"], 1.6, dash)
            elif is_tree:
                if right:
                    x0, x1 = p["x"] + p["w"] / 2, q["x"] - q["w"] / 2
                    m = x1 - 14
                    pts = [(x0, p["y"]), (m, p["y"]), (m, q["y"]), (x1, q["y"])]
                else:
                    y0, y1 = p["y"] - p["h"] / 2, q["y"] + q["h"] / 2
                    m = y1 + 14
                    pts = [(p["x"], y0), (p["x"], m), (q["x"], m), (q["x"], y1)]
                self._stroke(pts, "#5D7F9A", 1.2, dash)
            else:
                pts = self._route(a, b, right)
                self._stroke(pts, "#5D7F9A", 1.2, dash, "end")
                if s:
                    k = max(range(len(pts) - 1), key=lambda j: math.dist(pts[j], pts[j + 1]))
                    self.texts.append(_Text(mid(pts[k], pts[k + 1]), s, 9.0, "#334E68", "text", auto="auto", gap=3.0, halo=True))

    def _route(self, a, b, right) -> List[Vec]:
        """方塊之間的連線：直接連；會穿過別的方塊（或往回走）就從旁邊繞。"""
        N = self.nodes
        p, q = N[a], N[b]

        def edge_pt(n, to):
            dx, dy = to[0] - n["x"], to[1] - n["y"]
            if n["shape"] == "diamond":
                k = 1 / max(1e-9, abs(dx) / (n["w"] / 2) + abs(dy) / (n["h"] / 2))
            elif n["shape"] == "oval":
                k = 1 / max(1e-9, math.hypot(dx / (n["w"] / 2), dy / (n["h"] / 2)))
            else:
                k = min(n["w"] / 2 / abs(dx) if dx else 1e9, n["h"] / 2 / abs(dy) if dy else 1e9)
            return Vec((n["x"] + dx * k, n["y"] + dy * k))
        s, e = edge_pt(p, (q["x"], q["y"])), edge_pt(q, (p["x"], p["y"]))

        def blocked(u, v):
            return any(_seg_rect(u, v, (n["x"] - n["w"] / 2 - 3, n["y"] - n["h"] / 2 - 3, n["x"] + n["w"] / 2 + 3, n["y"] + n["h"] / 2 + 3))
                       for i, n in N.items() if i not in (a, b))
        twin = any(x[0] == b and x[1] == a for x in self.edges)
        if not blocked(s, e) and not (twin and (a, b) in self.back):
            return [s, e]
        self.lane = getattr(self, "lane", 0) + 1
        if right:
            y = min(n["y"] - n["h"] / 2 for n in N.values()) - 12 * self.lane
            return [Vec((p["x"], p["y"] - p["h"] / 2)), Vec((p["x"], y)), Vec((q["x"], y)), Vec((q["x"], q["y"] - q["h"] / 2))]
        x = max(n["x"] + n["w"] / 2 for n in N.values()) + 14 * self.lane
        return [Vec((p["x"] + p["w"] / 2, p["y"])), Vec((x, p["y"])), Vec((x, q["y"])), Vec((q["x"] + q["w"] / 2, q["y"]))]

    # ---- 排版完成 → 圖檔
    def finish(self) -> Dict[str, Any]:
        if self.nodes:
            if self.fills or self.strokes or self.boxes or self.texts:
                self.warnings.append("節點圖（node）會自動排版，同一張圖裡自己指定座標的圖形已略過")
                self.fills, self.strokes, self.boxes, self.texts, self.dots, self.late = [], [], [], [], [], []
            self._place_nodes()
            self.size = None
            self._fit()
            self.sx = self.sy = 1.0
        else:
            self._fit()
        for f in self.late:
            f()
        self._boxes()
        segs = [(self.dev(p), self.dev(q)) for pts, *_r, av in self.strokes if av for p, q in zip(pts, pts[1:])]
        self._place_labels(segs)
        xs0, ys0, xs1, ys1 = [], [], [], []
        for pts in [f[0] for f in self.fills] + [s[0] for s in self.strokes]:
            d = [self.dev(p) for p in pts]
            xs0.append(min(p[0] for p in d)); xs1.append(max(p[0] for p in d))
            ys0.append(min(p[1] for p in d)); ys1.append(max(p[1] for p in d))
        for t in self.texts:
            xs0.append(t.rect[0]); ys0.append(t.rect[1]); xs1.append(t.rect[2]); ys1.append(t.rect[3])
        for d in self.dots:
            x, y = self.dev(d[0])
            xs0.append(x - 3); xs1.append(x + 3); ys0.append(y - 3); ys1.append(y + 3)
        pad = 6.0
        bx0, by0 = min(xs0) - pad, min(ys0) - pad
        w, h = max(xs1) + pad - bx0, max(ys1) + pad - by0
        shrink = min(1.0, MAX_W / w, MAX_H / h)
        small = min((t.pt for t in self.texts), default=99) * shrink
        if small < MIN_PT:
            self.warnings.append(f"圖太大，縮進頁面後最小的字只有 {small:.1f} 點，看不清楚：請減少內容、換 layout 方向，或拆成兩張圖")
        for i, a in enumerate(self.texts):
            for b in self.texts[i + 1:]:
                ov = _overlap(a.rect, b.rect)
                gap = max(a.rect[0], b.rect[0]) - min(a.rect[2], b.rect[2])
                level = min(a.rect[3], b.rect[3]) - max(a.rect[1], b.rect[1])
                if ov == 0 and gap < 3 and level > 0.7 * min(a.rect[3] - a.rect[1], b.rect[3] - b.rect[1]) and a.auto is None and b.auto is None:
                    self.warnings.append(f"「{a.s[:12]}」和「{b.s[:12]}」左右黏在一起，看起來像同一句：請拉開距離")
                if ov > 0.12 * min(_area(a.rect), _area(b.rect)):
                    self.warnings.append(f"文字重疊：「{a.s[:12]}」和「{b.s[:12]}」，請拉開位置或縮短文字")
                    if len(self.warnings) > 8:
                        break
            if len(self.warnings) > 8:
                break
        for t in self.texts:                               # 自己指定位置的文字被線壓過去（自動標籤會避開、有白邊的看得清楚）
            if t.auto is None and not t.halo and not t.rot and len(self.warnings) < 8:
                x0, y0, x1, y1 = t.rect
                inner = (x0 + 1, y0 + 0.2 * (y1 - y0), x1 - 1, y1 - 0.2 * (y1 - y0))
                if any(_seg_rect(p, q, inner) for p, q in segs):
                    self.warnings.append(f"線條壓到文字「{t.s[:12]}」，請把字移開")
        self.warnings = [f"和條件不符：{why}" for ok, why in self.checks if not ok] + self.warnings
        return {"png": self._paint(bx0, by0, w, h, shrink), "w_pt": w * shrink, "h_pt": h * shrink, "title": self.caption,
                "checks": len(self.checks), "warnings": self.warnings[:10]}

    def _boxes(self) -> None:
        for x, y, w, h, s, o in self.boxes:
            rr = float(o["radius"] or 0)
            pts = _round_rect(x, y, w, h, 0) if not rr else _round_rect(x, y, w, h, rr / self.sx, rr / self.sy)
            if _on(o["fill"]):
                self.fills.append((pts, o["fill"], 1.0))
            if _on(o["color"]):
                self._stroke([*pts, pts[0]], o["color"], o["width"], avoid=False)
            if s:
                pw, ph = w * self.sx - 6, h * self.sy - 2
                pt, kind = o["size"], "bold" if o["bold"] else "text"
                while True:
                    lines = _wrap(s, pt, kind, max(8.0, pw))
                    if pt <= MIN_PT or (len(lines) * pt * 1.28 <= ph and max(_text_w(q, pt, kind) for q in lines) <= pw + 0.5):
                        break
                    pt -= 0.5
                if len(lines) * pt * 1.28 > ph + 3 or max(_text_w(q, pt, kind) for q in lines) > pw + 5:
                    self.warnings.append(f"方塊太小，放不下「{s[:14]}」：把方塊加大，或把字放到外面")
                ink = o["text_color"] or ("#FFFFFF" if _on(o["fill"]) and _dark(o["fill"]) else INK)
                ax = {"left": 0.0, "right": 1.0}.get(str(o["align"]), 0.5)
                px = x + w * ax + (3 / self.sx if ax == 0 else -3 / self.sx if ax == 1 else 0)
                self.texts.append(_Text(Vec((px, y + h / 2)), s, pt, ink, kind, ax, 0.5, lines=lines))

    def _place_labels(self, segs) -> None:
        dirs = {"right": (1, 0), "left": (-1, 0), "up": (0, -1), "down": (0, 1), "ne": (.71, -.71), "nw": (-.71, -.71),
                "se": (.71, .71), "sw": (-.71, .71)}
        alias = {"e": "right", "w": "left", "n": "up", "s": "down", "top": "up", "above": "up", "bottom": "down", "below": "down",
                 "center": "", "middle": ""}
        placed = []

        def rect(t, d, k=1.0):
            w, h = t.size()
            x, y = self.dev(t.p)
            if d is None:
                return (x - w * t.ax, y - h * t.ay, x + w * (1 - t.ax), y + h * (1 - t.ay))
            cx, cy = x + d[0] * (w / 2 + t.gap * k), y + d[1] * (h / 2 + (t.gap - 2) * k)
            return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
        for t in self.texts:
            if t.auto is None:
                t.rect = rect(t, None)
            elif t.auto.startswith("fixed-"):
                t.rect = rect(t, dirs[t.auto[6:]])
            else:
                continue
            placed.append(t.rect)
        dots = [self.dev(d[0]) for d in self.dots]
        for t in self.texts:
            if t.auto is None or t.auto.startswith("fixed-"):
                continue
            want = alias.get(t.auto.lower(), t.auto.lower())
            here = self.dev(t.p)
            ax = ay = 0.0                                  # 離開接在這一點上的線
            for a, b in segs:
                for u, v in ((a, b), (b, a)):
                    if math.dist(u, here) < 0.5 and math.dist(u, v) > 1e-6:
                        ax -= (v[0] - u[0]) / math.dist(u, v)
                        ay -= (v[1] - u[1]) / math.dist(u, v)
            best = None
            for name, d in dirs.items():
                for k in (1.0, 2.2, 4.0):
                    r = rect(t, d, k)
                    inner = (r[0] + 1, r[1] + 2, r[2] - 1, r[3] - 2)
                    cost = 6 * sum(1 for a, b in segs if _seg_rect(a, b, inner)) + 40 * sum(_overlap(r, q) / _area(r) for q in placed)
                    cost += 8 * sum(1 for q in dots if r[0] < q[0] < r[2] and r[1] < q[1] < r[3])
                    cost += (k - 1) * 0.9 - 0.8 * (d[0] * ax + d[1] * ay) - (3.0 if name == want else 0) + (0.2 if abs(d[0]) == .71 else 0)
                    if best is None or cost < best[0]:
                        best = (cost, r)
            t.rect = best[1]
            placed.append(t.rect)

    def _paint(self, x0, y0, w, h, shrink) -> bytes:
        from PIL import Image, ImageDraw
        ss = 2
        k = 300 / 72 * shrink * ss
        W, H = max(8, round(w * k)), max(8, round(h * k))
        img = Image.new("RGB", (W, H), "white")
        dr = ImageDraw.Draw(img)

        def px(p):
            d = self.dev(p)
            return (d[0] - x0) * k, (d[1] - y0) * k
        for a, b in self.grid:
            dr.line([px(a), px(b)], fill=(217, 224, 230), width=max(1, round(0.7 * k)))
        for pts, col, op in self.fills:
            q = [px(p) for p in pts]
            if op >= 0.99:
                dr.polygon(q, fill=_rgb(col))
            else:
                mask = Image.new("L", (W, H), 0)
                ImageDraw.Draw(mask).polygon(q, fill=int(255 * max(0.0, op)))
                img.paste(Image.new("RGB", (W, H), _rgb(col)), (0, 0), mask)
        for pts, col, wd, dash, arrow, _av in self.strokes:
            q, c, lw = [px(p) for p in pts], _rgb(col), max(1, round(wd * k))
            for end, on in ((-1, arrow in ("end", "both", "->", "right")), (0, arrow in ("both", "start", "<->"))):
                if on:
                    tip, back = q[end], q[-2] if end == -1 else q[1]
                    L = math.dist(tip, back)
                    if L > 1e-6:
                        ux, uy, a = (tip[0] - back[0]) / L, (tip[1] - back[1]) / L, min(7.0 * k, L * 0.8)
                        dr.polygon([tip, (tip[0] - ux * a - uy * a * .38, tip[1] - uy * a + ux * a * .38),
                                    (tip[0] - ux * a + uy * a * .38, tip[1] - uy * a - ux * a * .38)], fill=c)
                        q[end] = (tip[0] - ux * a * .7, tip[1] - uy * a * .7)
            for seg in (_dashes(q, 4.5 * k, 3.2 * k) if dash else [q]):
                dr.line(seg, fill=c, width=lw, joint="curve")
        for p, col, r in self.dots:
            x, y = px(p)
            dr.ellipse((x - r * k, y - r * k, x + r * k, y + r * k), fill=_rgb(col))
        for t in self.texts:
            self._ink(img, dr, t, x0, y0, k)
        img = img.resize((max(4, W // ss), max(4, H // ss)), Image.LANCZOS)
        out = io.BytesIO()
        img.quantize(256, dither=Image.Dither.NONE).save(out, "PNG", dpi=(300, 300), optimize=True)
        return out.getvalue()

    @staticmethod
    def _ink(img, dr, t: _Text, x0, y0, k) -> None:
        from PIL import Image, ImageDraw
        px = max(6, round(t.pt * k))
        lh = t.pt * 1.28 * k
        rx0, ry0, rx1, ry1 = ((t.rect[0] - x0) * k, (t.rect[1] - y0) * k, (t.rect[2] - x0) * k, (t.rect[3] - y0) * k)
        target, d2 = img, dr
        if t.rot % 360:
            target = Image.new("L", (max(1, round(ry1 - ry0)), max(1, round(rx1 - rx0))) if t.rot % 180 else (round(rx1 - rx0), round(ry1 - ry0)), 0)
            d2, ox, oy, bw = ImageDraw.Draw(target), 0.0, 0.0, target.size[0]
        else:
            ox, oy, bw = rx0, ry0, rx1 - rx0
        for n, ln in enumerate(t.lines):
            runs = _runs(ln, t.kind)
            lw = sum(_font(f, px).getlength(s) for f, s in runs)
            x, y = ox + (bw - lw) * t.ax, oy + lh * n + lh * 0.8
            for f, s in runs:
                kw = {"stroke_width": max(1, round(1.4 * k)), "stroke_fill": "white"} if t.halo and target is img else {}
                if kw:
                    d2.text((x, y), s, font=_font(f, px), fill="white", anchor="ls", **kw)
                d2.text((x, y), s, font=_font(f, px), fill=_rgb(t.color) if target is img else 255, anchor="ls")
                x += _font(f, px).getlength(s)
        if target is not img:
            m = target.rotate(t.rot % 360, expand=True)
            img.paste(Image.new("RGB", m.size, _rgb(t.color)), (round(rx0), round(ry0)), m)


# ---------------------------------------------------------------- 小工具
def _nice(x: float) -> float:
    e = 10 ** math.floor(math.log10(max(x, 1e-12)))
    return next(m * e for m in (1, 2, 5, 10) if m * e >= x * 0.999)


def _round_rect(x, y, w, h, rx, ry=None) -> List[Vec]:
    ry = rx if ry is None else ry
    if rx <= 0:
        return [Vec(p) for p in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]
    rx, ry = min(rx, w / 2), min(ry, h / 2)
    out = []
    for cx, cy, a in ((x + w - rx, y + ry, -90), (x + w - rx, y + h - ry, 0), (x + rx, y + h - ry, 90), (x + rx, y + ry, 180)):
        out += [Vec((cx + rx * math.cos(math.radians(a + j * 15)), cy + ry * math.sin(math.radians(a + j * 15)))) for j in range(7)]
    return out


def _area(r) -> float:
    return max(1e-6, (r[2] - r[0]) * (r[3] - r[1]))


def _overlap(a, b) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _seg_rect(p, q, r) -> bool:
    """線段有沒有穿過矩形。"""
    t0, t1 = 0.0, 1.0
    for i in (0, 1):
        d = q[i] - p[i]
        if abs(d) < 1e-12:
            if not r[i] <= p[i] <= r[i + 2]:
                return False
            continue
        a, b = sorted(((r[i] - p[i]) / d, (r[i + 2] - p[i]) / d))
        t0, t1 = max(t0, a), min(t1, b)
        if t0 > t1:
            return False
    return True


def _dashes(q, on, off) -> List[List[tuple]]:
    out, left, draw, cur = [], on, True, [q[0]]
    for a, b in zip(q, q[1:]):
        L, at = math.dist(a, b), 0.0
        while L - at > left:
            at += left
            p = (a[0] + (b[0] - a[0]) * at / L, a[1] + (b[1] - a[1]) * at / L)
            if draw:
                out.append(cur + [p])
            draw, left, cur = not draw, off if draw else on, [p]
        left -= L - at
        if draw:
            cur.append(b)
    return out + ([cur] if draw and len(cur) > 1 else [])


def _rgb(c) -> Tuple[int, int, int]:
    from PIL import ImageColor
    if isinstance(c, int) and not isinstance(c, bool):
        c = PALETTE[c % len(PALETTE)]
    try:
        return ImageColor.getrgb(str(c).strip())[:3]
    except ValueError:
        raise FigureError(f"不認得的顏色：{c}（用 #RRGGBB 或英文色名）") from None


def _mix(c, k) -> str:
    return "#%02X%02X%02X" % tuple(round(v + (255 - v) * k) for v in _rgb(c))


def _dark(c) -> bool:
    r, g, b = _rgb(c)
    return 0.299 * r + 0.587 * g + 0.114 * b < 150


def _env(cv: Canvas, g: _Guard) -> Dict[str, Any]:
    def rng(*a):
        r = range(*(int(x) for x in a))
        if len(r) > MAX_ITEMS:
            raise FigureError("range 太大")
        return r

    def rad(f):
        return lambda x: f(math.radians(x))
    env: Dict[str, Any] = {
        "__builtins__": {}, "_vec": _vec, "_tick": g.tick, "_it": g.it, "_add": g.add, "_mul": g.mul, "_pow": g.pow, "_mod": g.mod, "_eq": g.eq,
        "_fmt": g.fmt, "_method": g.method, "_attr": g.attr, "True": True, "False": False, "None": None, "pi": math.pi, "e": math.e,
        "range": rng, "len": len, "abs": abs, "min": min, "max": max, "sum": sum, "round": round, "int": int, "float": float,
        "str": lambda x="": str(x)[:2000], "bool": bool, "list": list, "tuple": lambda x=(): _vec(*x), "dict": dict, "sorted": sorted,
        "zip": zip, "enumerate": enumerate, "reversed": reversed, "any": any, "all": all, "map": map,
        "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos, "atan": math.atan, "atan2": math.atan2,
        "sind": rad(math.sin), "cosd": rad(math.cos), "tand": rad(math.tan), "sqrt": math.sqrt, "log": math.log, "ln": math.log,
        "log10": math.log10, "exp": math.exp, "floor": math.floor, "ceil": math.ceil, "degrees": math.degrees, "radians": math.radians,
        "hypot": math.hypot, "Line": Line, "Circle": Circle, "dist": dist, "mid": mid, "foot": foot, "angle": angle, "rotate": rotate,
        "polar": polar, "tri": tri, "area": area, "centroid": centroid, "circumcenter": circumcenter, "incenter": incenter,
        "orthocenter": orthocenter, "intersect": intersect, "tangents": tangents, "close": g.eq,
        "reflect": lambda p, a, b: foot(p, a, b) * 2 - Vec(p),
        "p3": lambda x, y, z: Vec((x + y * 0.42, z + y * 0.32)), "palette": list(PALETTE),
    }
    for n in ("line", "polygon", "circle", "ellipse", "arc", "sector", "plot", "point", "label", "text", "box", "mark_angle",
              "right_angle", "ticks", "dim", "axes", "node", "edge", "layout", "canvas", "title", "check"):
        env[n] = getattr(cv, n)
    return env


def render(code: str) -> Dict[str, Any]:
    """描述 → {png, w_pt, h_pt, title, checks, warnings}；描述有錯丟 FigureError（訊息說得出第幾行）。"""
    code = str(code or "").replace("\r\n", "\n").replace("\t", "    ")
    if len(code) > 40_000:
        raise FigureError("描述太長")
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError) as e:
        raise FigureError(f"第 {getattr(e, 'lineno', '?')} 行語法錯誤：{getattr(e, 'msg', e)}") from None
    cv, g = Canvas(), _Guard()
    try:
        tree = ast.fix_missing_locations(_Rewrite().visit(tree))
        exec(compile(tree, "<figure>", "exec"), _env(cv, g))      # noqa: S102 — 只剩白名單語法與上面的函式
        return cv.finish()
    except FigureError as e:
        raise FigureError(_where(e, str(e))) from None
    except RecursionError:
        raise FigureError("函式呼叫太深") from None
    except NameError as e:
        raise FigureError(_where(e, f"沒有這個名稱：{getattr(e, 'name', '') or e}")) from None
    except Exception as e:  # noqa: BLE001
        raise FigureError(_where(e, f"{type(e).__name__}：{str(e)[:160]}")) from None


def _where(e: BaseException, msg: str) -> str:
    tb, line = e.__traceback__, None
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == "<figure>":
            line = tb.tb_lineno
        tb = tb.tb_next
    return msg if line is None or msg.startswith("第 ") else f"第 {line} 行：{msg}"
