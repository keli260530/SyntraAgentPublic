# -*- coding: utf-8 -*-
"""
安全預覽：在 AppContainer 沙箱「裡面」執行的轉圖程式（由 core/safe_preview.py 複製進沙箱執行）。

這支程式不 import 專案的任何東西，只用標準函式庫＋pymupdf。它會碰到不可信的檔案，所以：
- 只在沙箱裡跑：不能連網、讀不到使用者檔案、寫不到沙箱外、受記憶體／行程數／時間限制；
- 輸出只有「原始像素」：每頁一個 .rgb 檔（檔頭 SPV1 + 寬 + 高，接著 寬×高×3 位元組 RGB），
  外面的主程式只把像素組回圖片，完全不解析原本的檔案格式，就算這裡被攻破也只能交出一張圖。

用法：python -I -E -s -B spv_worker.py <輸入檔> <輸出資料夾> <最多頁數> <最長邊像素>
"""
import json
import os
import re
import struct
import sys
import zipfile

MAGIC = b"SPV1"

# MuPDF 能直接開啟的格式（副檔名 → filetype）
MUPDF_TYPES = {
    ".pdf": "pdf", ".xps": "xps", ".oxps": "xps", ".epub": "epub", ".mobi": "mobi", ".fb2": "fb2",
    ".cbz": "cbz", ".svg": "svg", ".txt": "txt", ".md": "txt", ".csv": "txt", ".log": "txt",
    ".json": "txt", ".xml": "txt", ".py": "txt", ".js": "txt", ".ts": "txt", ".ps1": "txt", ".sh": "txt",
    ".html": "html", ".htm": "html", ".xhtml": "html",
    ".docx": "docx", ".docm": "docx", ".dotx": "docx", ".dotm": "docx",
    ".xlsx": "xlsx", ".xlsm": "xlsx", ".xltx": "xlsx", ".xltm": "xlsx",
    ".pptx": "pptx", ".pptm": "pptx", ".potx": "pptx", ".potm": "pptx", ".ppsx": "pptx", ".ppsm": "pptx",
    ".png": "png", ".jpg": "jpg", ".jpeg": "jpg", ".gif": "gif", ".bmp": "bmp", ".tif": "tiff",
    ".tiff": "tiff", ".webp": "webp", ".jxr": "jxr",
}
TEXT_TYPES = {"txt"}
OFFICE_TEXT_PARTS = {
    "docx": re.compile(r"^word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$"),
    "pptx": re.compile(r"^ppt/slides/slide\d+\.xml$"),
    "xlsx": re.compile(r"^xl/(sharedStrings|worksheets/sheet\d+)\.xml$"),
}


def write_page(out_dir, idx, pix):
    if pix.n != 3 or pix.alpha:
        import pymupdf
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix) if pix.n != 3 else pymupdf.Pixmap(pix, 0)
    data = pix.samples
    w, h = pix.width, pix.height
    if len(data) != w * h * 3:   # 有些 pixmap 每列有對齊填充，逐列取出
        stride = pix.stride
        data = b"".join(data[y * stride: y * stride + w * 3] for y in range(h))
    with open(os.path.join(out_dir, f"p{idx:04d}.rgb"), "wb") as f:
        f.write(MAGIC + struct.pack("<II", w, h))
        f.write(data)


def office_text(path, kind):
    """MuPDF 打不開的 Office 檔：只抽出文字（不執行、不載入任何內嵌物件）。"""
    pat = OFFICE_TEXT_PARTS[kind]
    chunks = []
    with zipfile.ZipFile(path) as z:
        names = sorted((n for n in z.namelist() if pat.match(n)),
                       key=lambda n: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", n)])
        for n in names:
            info = z.getinfo(n)
            if info.file_size > 50 * 1024 * 1024:
                continue
            xml = z.read(n).decode("utf-8", "replace")
            xml = re.sub(r"</(w:p|a:p|row|si)>", "\n", xml)
            xml = re.sub(r"<(w:tab|c)\b[^>]*/?>", "\t", xml)
            text = re.sub(r"<[^>]+>", "", xml)
            for a, b in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"), ("&amp;", "&")):
                text = text.replace(a, b)
            if kind == "pptx":
                chunks.append(f"── {n.rsplit('/', 1)[-1]} ──")
            chunks.append(text.strip())
    return "\n".join(c for c in chunks if c)


def text_doc(text):
    """把純文字排成 A4 頁面（內建 CJK 字型，不需要讀系統字型）。"""
    import pymupdf
    doc = pymupdf.open()
    lines = text.splitlines() or [""]
    per_page = 55
    for i in range(0, len(lines), per_page):
        page = doc.new_page(width=595, height=842)
        y = 40
        for ln in lines[i:i + per_page]:
            page.insert_text((36, y), ln[:110], fontsize=10, fontname="china-t")
            y += 14
    return doc


def main():
    src, out_dir, max_pages, max_side = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    os.makedirs(out_dir, exist_ok=True)
    meta = {"mode": "render", "page_count": 0, "rendered": 0, "truncated": False, "note": ""}
    ext = os.path.splitext(src)[1].lower()
    ftype = MUPDF_TYPES.get(ext)
    if not ftype:
        meta.update(error=f"不支援的格式：{ext or '沒有副檔名'}")
        print(json.dumps(meta, ensure_ascii=False))
        return 3

    try:
        import pymupdf
    except ImportError:
        meta.update(error="這台電腦沒有安裝 pymupdf（安全預覽的選配元件，AGPL 授權）")
        print(json.dumps(meta, ensure_ascii=False))
        return 7
    pymupdf.TOOLS.mupdf_display_errors(False)
    doc = None
    try:
        doc = pymupdf.open(src, filetype=ftype)
        if doc.needs_pass:
            meta.update(error="檔案有密碼保護，無法預覽")
            print(json.dumps(meta, ensure_ascii=False))
            return 4
        if doc.page_count == 0:
            raise ValueError("沒有頁面")
    except Exception as e:
        if ftype in OFFICE_TEXT_PARTS:
            try:
                doc = text_doc(office_text(src, ftype))
                meta["mode"] = "text"
                meta["note"] = f"版面無法直接繪製（{type(e).__name__}），改為只顯示文字內容"
            except Exception as e2:
                meta.update(error=f"無法開啟檔案（{type(e2).__name__}）")
                print(json.dumps(meta, ensure_ascii=False))
                return 5
        else:
            meta.update(error=f"無法開啟檔案（{type(e).__name__}）")
            print(json.dumps(meta, ensure_ascii=False))
            return 5

    meta["page_count"] = doc.page_count
    n = min(doc.page_count, max_pages)
    meta["truncated"] = doc.page_count > max_pages
    for i in range(n):
        page = doc[i]
        rect = page.rect
        longest = max(rect.width, rect.height, 1)
        zoom = min(max_side / longest, 3.0)     # 最長邊不超過 max_side，也不放大超過 3 倍
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, annots=True)
        write_page(out_dir, i + 1, pix)
        meta["rendered"] = i + 1
    print(json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except MemoryError:
        print(json.dumps({"error": "檔案太大，超過沙箱記憶體上限"}, ensure_ascii=False))
        sys.exit(6)
