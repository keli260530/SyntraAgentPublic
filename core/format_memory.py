# -*- coding: utf-8 -*-
"""文件與圖形的「自己學」：做成功的圖和報表記成範本，下次做同一類就拿來參考，越做越熟。

- 不內建任何一種報表或圖的範本；第一次做某一類時，請 AI 先查標準格式，做成功（程式檢查全過）才記下來。
- 只記「長相」：數字換成示意值、人名與文字換成代號，不留使用者的實際資料；只存在這台電腦。
- 使用者按 👎 的那次會忘掉。
"""
from __future__ import annotations

import ast
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import runtime_paths as _rp
from .app_experience import similarity
from core import safe_io

_DIR = _rp.writable_data_dir("document_formats")
MAX_KEEP, MAX_CHARS = 200, 3500
_KW_KEEP = {"color", "fill", "arrow", "shape", "align", "valign", "at", "text_color"}


def _file(d: Optional[Path]) -> Path:
    return Path(d or _DIR) / "formats.jsonl"


def load(data_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    out = []
    try:
        for line in _file(data_dir).read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                e = json.loads(line)
                if isinstance(e, dict) and e.get("sample"):
                    out.append(e)
            except ValueError:
                continue
    except OSError:
        pass
    return out


def _save(items: List[Dict[str, Any]], data_dir: Optional[Path]) -> None:
    f = _file(data_dir)
    f.parent.mkdir(parents=True, exist_ok=True)
    items = sorted(items, key=lambda e: (e.get("uses", 1), e.get("last", "")))[-MAX_KEEP:]
    tmp = f.with_suffix(".tmp")
    safe_io.write_text(tmp, "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in items), encoding="utf-8")
    tmp.replace(f)


class _Blank(ast.NodeTransformer):
    """描述裡的文字與資料換成示意內容，保留畫法。"""

    def __init__(self):
        self.names: Dict[str, str] = {}
        self.deep = 0

    def visit_keyword(self, node):
        return node if node.arg in _KW_KEEP else self.generic_visit(node)

    def _seq(self, node):
        self.deep += 1
        self.generic_visit(node)
        self.deep -= 1
        return node

    visit_List = visit_Dict = _seq

    def visit_JoinedStr(self, node):
        for v in node.values:
            if isinstance(v, ast.FormattedValue):
                v.value = self.visit(v.value)
        return node

    def visit_Call(self, node):
        fn = node.func.id if isinstance(node.func, ast.Name) else ""
        if fn in ("layout", "edge") or (fn == "node" and node.args):
            keep = {"layout": 1, "edge": 2, "node": 1}[fn]
            node.args = node.args[:keep] + [self.visit(a) for a in node.args[keep:]]
            node.keywords = [k if k.arg == "parent" else self.visit(k) for k in node.keywords]
            return node
        return self.generic_visit(node)

    def visit_Constant(self, node):
        v = node.value
        if isinstance(v, str) and len(v) > 1 and not v.startswith("#"):
            return ast.copy_location(ast.Constant(self.names.setdefault(v, f"文字{len(self.names) + 1}")), node)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and (abs(v) >= 1000 or (self.deep and abs(v) >= 20)):
            return ast.copy_location(ast.Constant(100 if v > 0 else -100), node)
        return node


def blank_figure(code: str) -> Optional[str]:
    try:
        return ast.unparse(_Blank().visit(ast.parse(code)))[:MAX_CHARS]
    except (SyntaxError, ValueError, RecursionError):
        return None


def _heading(line: str) -> Optional[str]:
    m = re.match(r"^#{1,4}\s+(.+?)\s*#*$", line.strip())
    return m.group(1) if m else None


_GENERIC = re.compile(r"(收入|成本|費用|支出|利益|淨利|毛利|損益|資產|負債|權益|股利|現金|存貨|帳款|設備|折舊|攤銷|稅|率|額|目標|實際|差異|預算)$")
_WHO = re.compile(r"公司|商行|企業|先生|小姐|女士|客戶|[A-Za-z]{2,}\s")


def _keep_label(cells: List[str], row_no: int) -> bool:
    """列名可不可以留：加總別列的列（合計、毛利…）和通用科目名稱可以；其他可能是人名、客戶名，換成代號。"""
    label = cells[0].strip("* ")
    if _WHO.search(label) or len(label) > 12:
        return False
    refs = {int(x) for c in cells[1:] if c.strip("* ").startswith("=") for x in re.findall(r"[A-Z]\$?(\d+)", c)}
    return bool(refs - {row_no}) or bool(_GENERIC.search(label))


def report_parts(md: str, title: str = "") -> List[Tuple[str, str]]:
    """每個有公式的表格 → (名稱, 表頭＋公式)。名稱用表格上面最近的標題。
    第一欄可能是人名、客戶名，不能確定是通用名稱的一律換成代號。"""
    out: List[Tuple[str, List[str]]] = []
    name, lines, fence, i = title, md.replace("\r\n", "\n").split("\n"), False, 0
    while i < len(lines):
        s = lines[i].strip()
        i += 1
        if s.startswith(("```", "~~~")):
            fence = not fence
            continue
        if fence:
            continue
        if _heading(s):
            name = _heading(s) or name
        elif s.startswith("|") and i < len(lines) and re.fullmatch(r"\|?[\s:\-|]*-[\s:\-|]*\|?", lines[i].strip()):
            rows, n = [s, lines[i].strip()], 0
            i += 1
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip().replace("`", "") for c in lines[i].strip().strip("|").split("|")]
                row_no = len(rows)                    # 表頭是第 1 列，這一列的列號剛好等於 rows 目前的長度
                n += 1
                body = [c if c.strip("* ").startswith("=") else ("0" if re.search(r"\d", c) else "…" if c else "") for c in cells[1:]]
                rows.append("| " + " | ".join([cells[0] if _keep_label(cells, row_no) else f"項目{n}", *body]) + " |")
                i += 1
            if any("| =" in r or "| **=" in r for r in rows):
                out.append((name, rows))
        elif out and re.match(r"^(核對|檢查|check)\s*[:：]", s, re.I):
            out[-1][1].append(s[:80])
    return [(n, "\n".join(r)[:MAX_CHARS]) for n, r in out]


def _add(kind: str, name: str, sample: Optional[str], data_dir: Optional[Path]) -> bool:
    name = re.sub(r"\s+", " ", re.sub(r"\d{2,}|[#*`]", "", name or "")).strip()[:60]
    if not sample or len(name) < 2:
        return False
    items = load(data_dir)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for e in items:
        if e.get("kind") == kind and similarity(e.get("name", ""), name) >= 0.6:
            e.update(uses=int(e.get("uses", 1)) + 1, last=now, sample=sample)
            break
    else:
        items.append({"kind": kind, "name": name, "sample": sample, "uses": 1, "last": now})
    _save(items, data_dir)
    return True


def learn(title: str, md: str, prepared: Any, data_dir: Optional[Path] = None) -> int:
    """檔案寫成功而且沒有任何警告時呼叫。回傳記了幾個。"""
    if prepared.warnings:
        return 0
    n = 0
    m = re.search(r"^#\s+(.+)$", md, re.M)
    title = (m.group(1) if m else "") or title
    for code in prepared.codes[:6]:
        t = re.search(r"\btitle\(\s*[\"'](.+?)[\"']", code)
        n += _add("figure", t.group(1) if t else title, blank_figure(code), data_dir)
    for name, sample in report_parts(md, title)[:6]:
        n += _add("report", name, sample, data_dir)
    return n


def find(query: str, k: int = 2, data_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    q = str(query or "")

    def score(e) -> float:
        n = e.get("name", "")
        return similarity(n, q) + (0.5 if n and (n in q or q in n) else 0)
    hits = sorted(((score(e), e) for e in load(data_dir)), key=lambda x: -x[0])
    return [e for s, e in hits if s >= 0.2][:k]


def judge(request: str, liked: bool, data_dir: Optional[Path] = None) -> int:
    """👎：最近一小時內做的、和這次要求像的範本忘掉。"""
    if liked:
        return 0
    items = load(data_dir)
    limit = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 3600))
    keep = [e for e in items if not (e.get("last", "") >= limit and
                                     (e.get("name", "") in request or similarity(e.get("name", ""), request) >= 0.2))]
    if len(keep) != len(items):
        _save(keep, data_dir)
    return len(items) - len(keep)


# ---------------------------------------------------------------- 給 AI 用的工具
TOOL_SPECS = [{
    "name": "document_format_guide",
    "description": ("要在文件、簡報、試算表裡放圖（幾何圖、函數圖、立體圖、心智圖、流程圖、組織圖、時間軸、甘特圖、瀑布圖、儀表…任何圖）"
                    "或做報表（財報、績效表、預算、對帳…）之前先呼叫：回傳繪圖語言的寫法、報表公式寫法，"
                    "以及以前做成功的同類範本。"),
    "parameters": {"type": "object", "properties": {
        "kind": {"type": "string", "description": "要做什麼，例如「損益表」「員工績效表」「魚骨圖」"}}, "required": ["kind"]},
}, {
    "name": "draw_figure",
    "description": ("用繪圖語言畫一張圖並看到成品（寫法先用 document_format_guide 查）。回傳圖片、條件核對結果與警告；"
                    "有警告就修正描述再畫一次。確認沒問題後，把同一段描述放進文件的 ```figure 區塊；"
                    "只要圖檔時給 path（.png）存檔。"),
    "parameters": {"type": "object", "properties": {
        "code": {"type": "string", "description": "繪圖描述"},
        "path": {"type": "string", "description": "可選：另存成 .png 的完整路徑"}}, "required": ["code"]},
}]
TOOL_NAMES = {t["name"] for t in TOOL_SPECS}

REPORT_GUIDE = """【報表】寫 Markdown 表格。要計算的格子一律寫公式，不要自己算：=SUM(B2:B5)、=B2-B3、=C2/B2-1（表頭是第 1 列、第一欄是 A）。
 Word／PPT／PDF 由程式算好數字填入，Excel 保留成真的公式。欄名或列名有「率、占比、%」會顯示成百分比。
 必須相等的地方，在表格下面加一行「核對: B6 = B12」（不會出現在文件裡，不相等會回報）。
 公式和核對那行都直接寫，不要加反引號或 ``` 區塊（check() 只能用在 ```figure 裡）。
 使用者沒給的數字不要編造：留白或標明「範例數字」。"""


def guide(kind: str, data_dir: Optional[Path] = None) -> Dict[str, Any]:
    from .figure import GUIDE
    got = find(kind, data_dir=data_dir)
    res: Dict[str, Any] = {"ok": True, "kind": kind, "how_to_draw": GUIDE, "how_to_report": REPORT_GUIDE}
    if got:
        res["learned"] = [{k: e.get(k) for k in ("name", "kind", "uses", "sample")} for e in got]
        res["next"] = "learned 是以前做成功的同類範本（內容已換成示意值）：參考它的結構，換成這次的內容。"
    else:
        res["next"] = ("還沒做過這一類。如果你不確定標準格式、必要欄位或計算方式，先用 web_search 查「" + str(kind)[:40] +
                       " 格式」再做。圖要符合那一種圖公認的樣子，不要用別種圖代替；使用者沒要的圖不要加。做成功後會自動記住，下次直接用。")
    return res


async def run_tool(name: str, args: Dict[str, Any], brain: Any = None):
    import asyncio
    import base64
    if name == "document_format_guide":
        return json.dumps(await asyncio.to_thread(guide, str(args.get("kind") or "")), ensure_ascii=False, indent=1), None
    from . import figure
    code = re.sub(r"^\s*```\w*\n|\n```\s*$", "", str(args.get("code") or ""))
    try:
        r = await asyncio.to_thread(figure.render, code)
    except figure.FigureError as e:
        return json.dumps({"ok": False, "error": str(e), "note": "修正描述後再畫一次。"}, ensure_ascii=False), None
    res: Dict[str, Any] = {"ok": not r["warnings"], "checks_passed": r["checks"] - sum(w.startswith("和條件不符") for w in r["warnings"]),
                           "warnings": r["warnings"],
                           "note": "附圖就是成品，請看一眼是否符合需求。" + ("先修正 warnings 再使用。" if r["warnings"] else "")}
    path = str(args.get("path") or "").strip()
    if path and not r["warnings"]:
        from .app_skills import _approve_write, expand_path
        path = expand_path(path)
        if not path.lower().endswith(".png"):
            path += ".png"
        p = Path(path)
        ok, why = await _approve_write(brain, path, code, p.exists())
        if ok:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(r["png"])
            res["path"] = path
        else:
            res.update(ok=False, blocked_by_security=True, message=why or "使用者拒絕了這個操作。")
    return json.dumps(res, ensure_ascii=False), base64.b64encode(r["png"]).decode()
