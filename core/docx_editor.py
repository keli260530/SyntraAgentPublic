# -*- coding: utf-8 -*-
"""直接改 .docx 檔案內容（不需要開 Word、不動游標、不搶畫面）。

支援的動作（照順序執行）：
  {"replace": "舊字", "with": "新字"}            取代文字；同一段裡被拆成好幾段格式（例如一半粗體）也找得到，
                                                保留第一個字的格式。可加 "expect": 次數 做檢查。
  {"append": "Markdown"}                       接在文件最後面（Markdown 轉成真的標題、表格、清單）
  {"insert_after": "段落裡的字", "text": "Markdown"}   插在第一個含有這段字的段落後面
  {"insert_before": "段落裡的字", "text": "Markdown"}  插在前面
  {"delete": "段落裡的字"}                      刪掉含有這段字的段落（只刪第一個；"all": true 刪全部）

範圍：本文、表格、頁首、頁尾、註腳。追蹤修訂裡已刪除的字不算。
寫入方式：先寫暫存檔再取代原檔，失敗不會弄壞原本的檔案。
"""
from __future__ import annotations

import copy
import os
import re
import tempfile
import threading
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_PART_RE = re.compile(r"^word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$")


def _q(tag: str) -> str:
    return f"{{{W}}}{tag}"


def _texts(p) -> List[Any]:
    """段落裡會顯示的 <w:t>（不含追蹤修訂已刪除的、不含欄位代碼）。"""
    out = []
    for t in p.iter(_q("t")):
        anc = t.getparent()
        skip = False
        while anc is not None and anc is not p:
            if anc.tag in (_q("del"), _q("moveFrom")):
                skip = True
                break
            anc = anc.getparent()
        if not skip:
            out.append(t)
    return out


def para_text(p) -> str:
    return "".join(t.text or "" for t in _texts(p))


def _paragraphs(root) -> List[Any]:
    return list(root.iter(_q("p")))


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _replace_in_para(p, old: str, new: str) -> int:
    """在一個段落裡取代所有 old（可以跨好幾個 <w:t>）；回傳取代次數。"""
    ts = _texts(p)
    if not ts or not old:
        return 0
    full = "".join(t.text or "" for t in ts)
    if old not in full:
        return 0
    # 每個字屬於哪個 <w:t>
    owner: List[Tuple[int, int]] = []
    for i, t in enumerate(ts):
        for j in range(len(t.text or "")):
            owner.append((i, j))
    hits = []
    start = 0
    while True:
        k = full.find(old, start)
        if k < 0:
            break
        hits.append(k)
        start = k + len(old)
    # 從後面往前改，前面的位置才不會跑掉
    chars = [list(t.text or "") for t in ts]
    for k in reversed(hits):
        first_t, first_j = owner[k]
        for pos in range(k, k + len(old)):
            ti, tj = owner[pos]
            chars[ti][tj] = ""
        chars[first_t][first_j] = new
    for t, cs in zip(ts, chars):
        txt = "".join(cs)
        t.text = txt
        if txt != txt.strip() or "  " in txt:
            t.set(XML_SPACE, "preserve")
    return len(hits)


def _picture_para(media: List[bytes], data: bytes, alt: str) -> Any:
    """圖片段落；圖檔先放進 media，存檔時才寫進 .docx（rId 名稱固定為 rIdSyntraFig{n}）。"""
    from .docx_writer import EMU_PER_IN, R_NS, W_NS
    from io import BytesIO
    from xml.sax.saxutils import quoteattr
    from PIL import Image
    with Image.open(BytesIO(data)) as im:
        w, h = im.size
    media.append(data)
    n = len(media)
    w_in = min(6.0, w / 300)
    cx, cy = int(w_in * EMU_PER_IN), int(w_in * h / w * EMU_PER_IN)
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    pic = "http://schemas.openxmlformats.org/drawingml/2006/picture"
    wp = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
    return etree.fromstring(
        f'<w:p xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:wp="{wp}" xmlns:a="{a}" xmlns:pic="{pic}">'
        '<w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
        f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{90000 + n}" name="Figure {n}" descr={quoteattr(alt)}/>'
        f'<a:graphic><a:graphicData uri="{pic}"><pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="figure{n}.png"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="rIdSyntraFig{n}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')


def _add_media(parts: Dict[str, bytes], media: List[bytes]) -> Dict[str, bytes]:
    """把圖檔、關聯、內容類型加進 .docx；回傳新增的檔案。已經插過圖的文件重新編號，不會蓋掉舊圖。"""
    from .docx_writer import REL_BASE
    rel, ct, body = "word/_rels/document.xml.rels", "[Content_Types].xml", "word/document.xml"
    pr = "http://schemas.openxmlformats.org/package/2006/relationships"
    root = etree.fromstring(parts[rel]) if rel in parts else etree.Element(f"{{{pr}}}Relationships", nsmap={None: pr})
    used = {e.get("Id") for e in root} | {n.lower() for n in parts}
    new: Dict[str, bytes] = {}
    k = 0
    for n, data in enumerate(media, start=1):
        k += 1
        while f"rIdFig{k}" in used or f"word/media/figure{k}.png" in used:
            k += 1
        new[f"word/media/figure{k}.png"] = data
        etree.SubElement(root, f"{{{pr}}}Relationship", Id=f"rIdFig{k}", Type=f"{REL_BASE}/image", Target=f"media/figure{k}.png")
        parts[body] = parts[body].replace(f'"rIdSyntraFig{n}"'.encode(), f'"rIdFig{k}"'.encode())
    parts[rel] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    if rel not in used:
        new[rel] = parts[rel]
    types = etree.fromstring(parts[ct])
    ns = etree.QName(types).namespace
    if not any(e.get("Extension", "").lower() == "png" for e in types):
        types.insert(0, etree.Element(f"{{{ns}}}Default", Extension="png", ContentType="image/png"))
        parts[ct] = etree.tostring(types, xml_declaration=True, encoding="UTF-8", standalone=True)
    return new


def _markdown_paras(markdown: str, media: Optional[List[bytes]] = None, notes: Optional[List[str]] = None) -> List[Any]:
    """Markdown → 段落／表格元素。media 有給才會畫圖（圖檔放進去，由存檔那一步寫入）。"""
    from . import doc_blocks
    slots: List[Tuple[str, bytes]] = []
    with doc_blocks.prepare(markdown, draw=media is not None) as pre:
        def _slot(m: "re.Match[str]") -> str:
            with open(m.group(2), "rb") as f:
                slots.append((m.group(1), f.read()))
            return f"\n\ue010{len(slots) - 1}\ue011\n"
        text = re.sub(r"^!\[([^\]]*)\]\(([^)]*syntra_fig_\d+\.png)\)$", _slot, pre.md, flags=re.M)
        if notes is not None:
            notes += pre.warnings
    els = _markdown_elements(text)
    for k, el in enumerate(els):
        m = re.fullmatch("\ue010(\\d+)\ue011", para_text(el).strip()) if el.tag == _q("p") else None
        if m:
            alt, data = slots[int(m.group(1))]
            els[k] = _picture_para(media, data, alt)
    return els


def _markdown_elements(markdown: str) -> List[Any]:
    """Markdown → 段落／表格元素（沿用產生 Word 檔的轉換：標題、表格是真格式）。
    清單改成「• 」「1. 」開頭的一般段落：原檔的編號定義不一定有，硬套 numId 會變成怪編號。"""
    from .oxml_writer import markdown_to_document_xml
    from . import omml
    markdown, maths = omml.mask(markdown)
    doc_xml, _nums = markdown_to_document_xml(markdown)
    doc_xml = omml.inject(doc_xml.replace("<w:document ", f'<w:document xmlns:m="{omml.M_NS}" ', 1), maths)
    root = etree.fromstring(doc_xml.encode("utf-8"))
    body = root.find(_q("body"))
    out = []
    counters: Dict[str, int] = {}
    for el in list(body):
        if el.tag == _q("sectPr"):
            continue
        if el.tag == _q("p"):
            ppr = el.find(_q("pPr"))
            num = ppr.find(_q("numPr")) if ppr is not None else None
            if num is not None:
                nid = num.find(_q("numId")).get(_q("val"))
                ppr.remove(num)
                st = ppr.find(_q("pStyle"))
                if st is not None:
                    ppr.remove(st)
                ind = etree.SubElement(ppr, _q("ind"))
                ind.set(_q("left"), "360")
                if nid == "1":
                    mark = "• "
                else:
                    counters[nid] = counters.get(nid, 0) + 1
                    mark = f"{counters[nid]}. "
                ts = _texts(el)
                if ts:
                    ts[0].text = mark + (ts[0].text or "")
                    ts[0].set(XML_SPACE, "preserve")
        out.append(el)
    # 結尾多出來的空段落（表格後面補的）只留一個
    while len(out) > 1 and out[-1].tag == _q("p") and not para_text(out[-1]).strip() and out[-2].tag == _q("p"):
        out.pop()
    return out


def _match_para(paras: List[Any], needle: str) -> List[Any]:
    n = _norm(needle)
    return [p for p in paras if n and n in _norm(para_text(p))]


def _ensure_styles(parts: Dict[str, bytes], markdown_used: bool) -> None:
    """新加的段落用到標題（Heading1…）或表格（TableGrid）樣式時，原檔沒有就補上定義（沿用產生 Word 檔的樣式）。"""
    if not markdown_used or "word/styles.xml" not in parts:
        return
    from .oxml_writer import _STYLES
    try:
        cur = etree.fromstring(parts["word/styles.xml"])
        new = etree.fromstring(_STYLES.encode("utf-8"))
    except Exception:
        return
    have = {st.get(_q("styleId")) for st in cur.iter(_q("style"))}
    added = False
    for st in new.iter(_q("style")):
        if st.get(_q("styleId")) not in have:
            cur.append(copy.deepcopy(st))
            added = True
    if added:
        parts["word/styles.xml"] = etree.tostring(cur, xml_declaration=True, encoding="UTF-8", standalone=True)


# 同一份 .docx 的「讀出→修改→寫回」要排隊：多代理同時改同一份檔案時，沒排隊會只剩最後寫入的那一份修改
# （實測 4 個代理同時各改一章，每次只有 1 章留下，其他不是被蓋掉就是寫回失敗）
_PATH_LOCKS: Dict[str, threading.RLock] = {}
_PATH_LOCKS_GUARD = threading.Lock()


def _path_lock(path: str) -> threading.RLock:
    key = os.path.normcase(os.path.abspath(path))
    with _PATH_LOCKS_GUARD:
        lk = _PATH_LOCKS.get(key)
        if lk is None:
            lk = _PATH_LOCKS[key] = threading.RLock()
        return lk


def apply_edits(path: str, actions: List[Dict[str, Any]], dry_run: bool = False) -> Dict[str, Any]:
    """照順序執行 actions，全部成功才寫回檔案（有任何一個找不到就不寫，回報哪一個）。
    同一份檔案的修改會排隊一個一個做，每一個都以前一個改完的內容為基礎。"""
    with _path_lock(path):
        return _apply_edits_unlocked(path, actions, dry_run)


def _apply_edits_unlocked(path: str, actions: List[Dict[str, Any]], dry_run: bool = False) -> Dict[str, Any]:
    if not os.path.isfile(path):
        return {"ok": False, "error": f"找不到檔案：{path}"}
    if not path.lower().endswith(".docx"):
        return {"ok": False, "error": "只支援 .docx（舊版 .doc 請先在 Word 另存成 .docx）"}
    if not actions:
        return {"ok": False, "error": "沒有要做的修改（actions 是空的）"}
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        return {"ok": False, "error": "檔案不是有效的 .docx"}
    with z:
        raw = {n: z.read(n) for n in z.namelist()}
    trees: Dict[str, Any] = {}
    for n, b in raw.items():
        if _PART_RE.match(n):
            try:
                trees[n] = etree.fromstring(b)
            except Exception:
                pass
    doc = trees.get("word/document.xml")
    if doc is None:
        return {"ok": False, "error": "讀不到 word/document.xml"}
    body = doc.find(_q("body"))
    results: List[Dict[str, Any]] = []
    problems: List[str] = []
    md_used = False
    media: List[bytes] = []
    notes: List[str] = []
    for i, a in enumerate(actions, start=1):
        a = a or {}
        if "replace" in a:
            old, new = str(a.get("replace") or ""), str(a.get("with") if a.get("with") is not None else "")
            if not old:
                problems.append(f"第 {i} 個動作：replace 不能是空的")
                continue
            n = 0
            for t in trees.values():
                for p in _paragraphs(t):
                    n += _replace_in_para(p, old, new)
            results.append({"action": "replace", "old": old, "new": new, "count": n})
            if n == 0:
                near = [para_text(p) for p in _paragraphs(doc) if old[:2] and old[:2] in para_text(p)][:3]
                problems.append(f"第 {i} 個動作：找不到「{old}」" + (f"（相近的段落：{' ／ '.join(near)}）" if near else ""))
            elif a.get("expect") not in (None, "") and int(a["expect"]) != n:
                problems.append(f"第 {i} 個動作：「{old}」找到 {n} 處，和預期的 {a['expect']} 處不同")
        elif "append" in a:
            els = _markdown_paras(str(a.get("append") or ""), media, notes)
            if not els:
                problems.append(f"第 {i} 個動作：append 沒有內容")
                continue
            md_used = True
            sect = body.find(_q("sectPr"))
            for el in els:
                if sect is not None:
                    sect.addprevious(el)
                else:
                    body.append(el)
            results.append({"action": "append", "paragraphs": len(els)})
        elif "insert_after" in a or "insert_before" in a:
            after = "insert_after" in a
            needle = str(a.get("insert_after" if after else "insert_before") or "")
            hits = _match_para(_paragraphs(body), needle)
            els = _markdown_paras(str(a.get("text") or ""), media, notes)
            if not hits:
                problems.append(f"第 {i} 個動作：找不到含有「{needle}」的段落")
                continue
            if not els:
                problems.append(f"第 {i} 個動作：text 沒有內容")
                continue
            md_used = True
            anchor = hits[0]
            # 表格裡的段落：插在整個表格前後
            tbl = anchor
            while tbl is not None and tbl.tag != _q("tbl") and tbl.getparent() is not body:
                tbl = tbl.getparent()
            if tbl is not None and tbl.getparent() is body:
                anchor = tbl
            if after:
                for el in reversed(els):
                    anchor.addnext(el)
            else:
                for el in els:
                    anchor.addprevious(el)
            results.append({"action": "insert_after" if after else "insert_before", "anchor": para_text(hits[0]),
                            "paragraphs": len(els)})
        elif "delete" in a:
            needle = str(a.get("delete") or "")
            hits = _match_para(_paragraphs(body), needle)
            if not hits:
                problems.append(f"第 {i} 個動作：找不到含有「{needle}」的段落")
                continue
            if not a.get("all"):
                hits = hits[:1]
            gone = []
            for p in hits:
                gone.append(para_text(p))
                parent = p.getparent()
                ppr = p.find(_q("pPr"))
                sect = ppr.find(_q("sectPr")) if ppr is not None else None
                last_in_cell = parent is not None and parent.tag == _q("tc") and len(parent.findall(_q("p"))) <= 1
                if sect is not None or last_in_cell:
                    # 帶分節設定的段落（刪了會合併兩節、版面跑掉）或儲存格裡唯一的段落（規格要求至少一段）：
                    # 只清掉文字內容，保留段落本身與它的格式設定
                    for child in list(p):
                        if child.tag != _q("pPr"):
                            p.remove(child)
                else:
                    parent.remove(p)
            results.append({"action": "delete", "removed": gone})
        else:
            problems.append(f"第 {i} 個動作看不懂：{a}（可用 replace／append／insert_after／insert_before／delete）")
    if problems:
        return {"ok": False, "error": "；".join(problems) + "。檔案沒有改動。", "results": results}
    preview = [para_text(p) for p in _paragraphs(body) if para_text(p).strip()]
    if dry_run:
        return {"ok": True, "dry_run": True, "results": results, "preview": preview[:60], **({"warnings": notes} if notes else {})}
    parts = dict(raw)
    for n, t in trees.items():
        parts[n] = etree.tostring(t, xml_declaration=True, encoding="UTF-8", standalone=True)
    _ensure_styles(parts, md_used)
    added = _add_media(parts, media) if media else {}
    fd, tmp = tempfile.mkstemp(suffix=".docx", dir=os.path.dirname(os.path.abspath(path)))
    os.close(fd)
    try:
        with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
            for info in src.infolist():
                out.writestr(info, parts[info.filename])
            for n, data in added.items():
                out.writestr(n, data)
        os.replace(tmp, path)
    except Exception as e:  # noqa: BLE001
        try:
            os.remove(tmp)
        except OSError:
            pass
        return {"ok": False, "error": f"寫回檔案失敗：{e}。原本的檔案沒有改動。"}
    return {"ok": True, "path": path, "results": results, "paragraphs_now": len(preview),
            "preview": preview[:60], **({"drawn": len(media)} if media else {}), **({"warnings": notes} if notes else {})}


def describe(actions: List[Dict[str, Any]]) -> str:
    """給批准視窗看的說明（不寫「刪除檔案」這種字，避免和刪檔混淆）。"""
    lines = []
    for a in actions or []:
        if "replace" in a:
            lines.append(f"把「{a.get('replace')}」改成「{a.get('with', '')}」")
        elif "append" in a:
            lines.append(f"在最後加上：{str(a.get('append'))[:80]}")
        elif "insert_after" in a:
            lines.append(f"在「{a.get('insert_after')}」那段後面插入：{str(a.get('text'))[:80]}")
        elif "insert_before" in a:
            lines.append(f"在「{a.get('insert_before')}」那段前面插入：{str(a.get('text'))[:80]}")
        elif "delete" in a:
            lines.append(f"拿掉含有「{a.get('delete')}」的段落")
    return "\n".join(lines)
