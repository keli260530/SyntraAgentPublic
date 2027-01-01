# -*- coding: utf-8 -*-
import hashlib
import io
import os
import posixpath
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from PIL import Image


class CDRRefused(Exception):
    """這個檔案不能安全地解除武裝：不產出任何輸出檔，回報 ok=False。"""


class CDREngine:
    """
    CDR (Content Disarm and Reconstruction) 內容威脅消除與重構引擎。
    
    針對不可信外部檔案進行深度檢測、剝離潛在惡意載荷（巨集、內嵌腳本、Exploit、隱寫術等），
    並以純淨安全架構重構檔案，保障本機安全。
    
    支援能力：
    1. 圖片 CDR：重繪像素點陣、剝離 EXIF/XMP/IPTC 隱寫術與多重檔案結構 (Polyglot) 惡意代碼。
    2. Office/壓縮檔案 CDR：解包檢驗、強制拔除 VBA 巨集（依檔名、關聯類型與 OLE 檔頭判斷）、
       可執行檔、清理外部 DDE 與惡意連結；啟用巨集的格式（.docm/.xlsm/.pptm…）輸出成一般格式。
    3. PDF CDR：用 pypdf 解析後重建，移除 /JavaScript、/Launch、/OpenAction、/AA、/EmbeddedFiles、/XFA、
       危險動作與附件註解（名稱跳脫與壓縮物件串流都會先還原再檢查）；無法解析的 PDF 拒絕處理。
    5. Office 外部關聯（遠端範本、外部圖片／框架）改指向 about:blank；Word DDE／INCLUDE 欄位與 Excel DDE 公式清除。
    6. 壓縮檔：巢狀 zip／Office／PDF 遞迴處理（最多 3 層）、無法檢查的壓縮格式移除、解壓大小與壓縮比上限防壓縮炸彈。
    4. 腳本與文字 CDR：清除 Unicode 雙向欺騙 (Bidi Trojan Source)、零寬字元 (Zero-Width)、ANSI Escape 序列注入。

    不能安全處理的檔案一律拒絕（ok=False、不產出檔案），絕不把原檔複製一份當成「乾淨檔」：
    - 內容是可執行檔（PE / ELF）、或副檔名本身是可執行類型
    - 副檔名和實際內容不符（例如執行檔改名成 .pdf）
    - 舊版 Office（.doc/.xls/.ppt/.rtf…）與其他無法解除武裝的格式
    """

    # 一律小寫比對（檔名在比對前會先轉小寫）
    DANGEROUS_OFFICE_PARTS = [
        "vbaproject.bin",
        "vbadata.xml",
        "vbaprojectsignature",
    ]

    # .rels 裡代表巨集的關聯類型（Type 屬性的結尾）
    MACRO_REL_TYPES = (
        "/vbaproject", "/vbaprojectsignature", "/vbaprojectsignatureagile", "/vbaprojectsignaturev3",
        "/wordvbadata", "/keymapcustomizations",
    )

    DANGEROUS_EXTENSIONS_IN_ARCHIVE = {
        ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse",
        ".wsf", ".wsh", ".scr", ".pif", ".hta", ".cpl", ".msc", ".jar",
        ".dll", ".sys", ".com", ".svg", ".one", ".onepkg", ".wsc", ".sct", ".inf", ".ins", ".isp",
        ".mde", ".mda", ".shs", ".ps1xml", ".vb", ".jnlp", ".htm", ".html", ".xhtml", ".mht", ".mhtml",
    }

    # 本身就是可執行／會被系統直接執行的類型：不能解除武裝，直接拒絕
    EXECUTABLE_EXTENSIONS = {
        ".exe", ".dll", ".sys", ".scr", ".com", ".pif", ".cpl", ".msc", ".msi", ".msp", ".msix", ".appx",
        ".appxbundle", ".msixbundle", ".hta", ".lnk", ".jar", ".xll", ".wsf", ".wsh", ".vbs", ".vbe", ".jse",
        ".bat", ".cmd", ".reg", ".scf", ".application", ".gadget", ".ocx", ".drv", ".efi", ".url",
        ".library-ms", ".settingcontent-ms", ".chm", ".iso", ".img", ".vhd", ".vhdx", ".psm1", ".psd1",
    }

    OFFICE_OOXML = {".docx", ".xlsx", ".pptx"}
    # 啟用巨集或範本格式：處理後改成對應的一般格式輸出
    OFFICE_MACRO_TO_PLAIN = {
        ".docm": ".docx", ".dotm": ".docx", ".dotx": ".docx",
        ".xlsm": ".xlsx", ".xltm": ".xlsx", ".xltx": ".xlsx", ".xlam": ".xlsx",
        ".pptm": ".pptx", ".potm": ".pptx", ".potx": ".pptx", ".ppsm": ".pptx", ".ppsx": ".pptx", ".ppam": ".pptx",
    }
    OFFICE_LEGACY = {".doc", ".dot", ".xls", ".xlt", ".xla", ".ppt", ".pot", ".pps", ".ppa", ".rtf", ".xlsb", ".mht", ".mhtml"}

    IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
    TEXT_EXTENSIONS = {".txt", ".py", ".js", ".ts", ".json", ".html", ".md", ".sh", ".ps1"}

    # 啟用巨集的主文件內容類型 → 一般內容類型
    _MACRO_CONTENT_TYPES = [
        (re.compile(rb"application/vnd\.ms-word\.(?:document|template)\.macroEnabled(?:Template)?\.main\+xml", re.I),
         b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"),
        (re.compile(rb"application/vnd\.openxmlformats-officedocument\.wordprocessingml\.template\.main\+xml", re.I),
         b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"),
        (re.compile(rb"application/vnd\.ms-excel\.(?:sheet|template|addin)\.macroEnabled(?:\.main)?\+xml", re.I),
         b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"),
        (re.compile(rb"application/vnd\.openxmlformats-officedocument\.spreadsheetml\.template\.main\+xml", re.I),
         b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"),
        (re.compile(rb"application/vnd\.ms-powerpoint\.(?:presentation|template|slideshow|addin)\.macroEnabled(?:\.main)?\+xml", re.I),
         b"application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"),
        (re.compile(rb"application/vnd\.openxmlformats-officedocument\.presentationml\.(?:template|slideshow)\.main\+xml", re.I),
         b"application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"),
    ]

    OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

    # Bidi Override 字符 (Trojan Source 攻擊)
    BIDI_CHARS = ["\u202A", "\u202B", "\u202C", "\u202D", "\u202E", "\u2066", "\u2067", "\u2068", "\u2069"]
    # 零寬字元 (隱藏混淆)
    ZERO_WIDTH_CHARS = ["\u200B", "\u200C", "\u200D", "\uFEFF"]

    def __init__(self, output_dir: Optional[Path] = None):
        if output_dir is None:
            from core import runtime_paths as _rp
            output_dir = _rp.local_appdata_dir() / "Syntra_Runtime" / "cdr_cleaned"
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def calculate_sha256(filepath: Path) -> str:
        h = hashlib.sha256()
        with open(filepath, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()

    # ------------------------------------------------------------------ 類型判斷
    @staticmethod
    def sniff_type(head: bytes) -> Optional[str]:
        """看檔頭判斷實際內容類型；認不出來回傳 None。"""
        if head[:2] == b"MZ":
            # 真正的 PE：e_lfanew 指向 "PE\0\0"；否則有 NUL 位元組的 MZ 也當成 DOS 執行檔（純文字開頭剛好是 MZ 不算）
            lfanew = int.from_bytes(head[60:64], "little") if len(head) >= 64 else -1
            if 0 < lfanew <= len(head) - 4 and head[lfanew:lfanew + 4] == b"PE\0\0":
                return "pe"
            if b"\x00" in head[:64]:
                return "pe"
        if head[:4] == b"\x7fELF":
            return "elf"
        if head[:8] == CDREngine.OLE_MAGIC:
            return "ole"
        if head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
            return "zip"
        if b"%PDF-" in head[:1024]:
            return "pdf"
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return "png"
        if head[:3] == b"\xff\xd8\xff":
            return "jpeg"
        if head[:6] in (b"GIF87a", b"GIF89a"):
            return "gif"
        if head[:2] == b"BM":
            return "bmp"
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "webp"
        if head[:5] == b"{\\rtf":
            return "rtf"
        return None

    def _clean_output_name(self, name: str) -> str:
        """輸出檔名：只取檔名本身（不能帶路徑），去掉 Bidi／零寬／控制字元，避免 txt.exe 反轉欺騙。"""
        name = Path(str(name).replace("\\", "/")).name
        bad = set(self.BIDI_CHARS) | set(self.ZERO_WIDTH_CHARS)
        name = "".join(c for c in name if c not in bad and ord(c) >= 32)
        name = name.strip(" .")
        return name or "cdr_safe_output"

    def _preflight(self, src: Path, ext: str) -> str:
        """回傳要走的流程名稱；不能安全處理就丟 CDRRefused。"""
        with open(src, "rb") as f:
            head = f.read(2048)
        kind = self.sniff_type(head)

        if kind in ("pe", "elf"):
            raise CDRRefused("內容是可執行檔（" + ("Windows PE" if kind == "pe" else "ELF") +
                             "），不論副檔名為何都不能解除武裝；請不要開啟這個檔案")
        if ext in self.EXECUTABLE_EXTENSIONS:
            raise CDRRefused(f"「{ext}」是可執行或會被系統直接執行的類型，無法解除武裝；請不要開啟這個檔案")
        if ext in self.OFFICE_LEGACY or kind == "ole" or (kind == "rtf" and ext not in self.TEXT_EXTENSIONS):
            raise CDRRefused("舊版 Office／RTF／OLE 格式可能藏有巨集或內嵌物件，無法安全解除武裝；"
                             "請在受保護的檢視中另存成 .docx/.xlsx/.pptx 或 PDF 後再處理")
        if ext in self.IMAGE_EXTENSIONS:
            if kind not in ("png", "jpeg", "gif", "bmp", "webp"):
                raise CDRRefused(f"副檔名是 {ext}，但內容不是圖片（偵測為 {kind or '未知格式'}），疑似偽裝檔")
            return "image"
        if ext in self.OFFICE_OOXML or ext in self.OFFICE_MACRO_TO_PLAIN:
            if kind != "zip":
                raise CDRRefused(f"副檔名是 {ext}，但內容不是 Office OpenXML（偵測為 {kind or '未知格式'}），疑似偽裝檔")
            return "office"
        if ext == ".zip":
            if kind != "zip":
                raise CDRRefused(f"副檔名是 .zip，但內容不是 zip（偵測為 {kind or '未知格式'}），疑似偽裝檔")
            return "zip"
        if ext == ".pdf":
            if kind != "pdf":
                raise CDRRefused(f"副檔名是 .pdf，但內容不是 PDF（偵測為 {kind or '未知格式'}），疑似偽裝檔")
            return "pdf"
        if ext in self.TEXT_EXTENSIONS:
            # bmp（"BM"）與 rtf 的檔頭太短，純文字開頭剛好相同很常見，不當成偽裝
            if kind is not None and kind not in ("bmp", "rtf"):
                raise CDRRefused(f"副檔名是 {ext}，但內容是二進位的 {kind} 格式，疑似偽裝檔")
            return "text"
        raise CDRRefused(f"「{ext or '沒有副檔名'}」這種格式目前無法解除武裝（沒有產出任何檔案，原檔不代表安全）")

    def disarm_and_reconstruct(self, file_path: str, custom_output_name: Optional[str] = None) -> Dict[str, Any]:
        """
        對指定檔案進行 CDR 無害化重構。
        """
        src = Path(file_path).resolve()
        if not src.exists() or not src.is_file():
            return {"ok": False, "error": f"找不到來源檔案：{file_path}"}

        original_sha256 = self.calculate_sha256(src)
        ext = src.suffix.lower()

        try:
            route = self._preflight(src, ext)
        except CDRRefused as e:
            return {
                "ok": False,
                "status": "REFUSED",
                "error": f"CDR 拒絕處理：{e}",
                "source_file": str(src),
                "original_sha256": original_sha256,
                "clean_file_path": None,
            }

        out_ext = self.OFFICE_MACRO_TO_PLAIN.get(ext, ext)
        clean_name = self._clean_output_name(custom_output_name or f"cdr_safe_{src.stem}{out_ext}")
        if route == "office" and Path(clean_name).suffix.lower() != out_ext:
            clean_name = Path(clean_name).stem + out_ext   # 不允許用自訂檔名把輸出又改回 .docm
        dest = self.output_dir / clean_name

        report: Dict[str, Any] = {
            "source_file": str(src),
            "original_sha256": original_sha256,
            "disarmed_actions": [],
            "status": "PROCESSED",
            "clean_file_path": None,
            "reconstructed_sha256": None,
        }

        try:
            if route == "image":
                dest_path, actions = self._reconstruct_image(src, dest, ext)
            elif route in ("office", "zip"):
                dest_path, actions = self._reconstruct_archive_or_office(src, dest, office=(route == "office"))
                if out_ext != ext:
                    actions.append(f"已把啟用巨集／範本格式 {ext} 轉成一般格式 {out_ext} 輸出")
            elif route == "pdf":
                dest_path, actions = self._reconstruct_pdf(src, dest)
            else:
                dest_path, actions = self._reconstruct_text_or_script(src, dest)

            report["disarmed_actions"] = actions
            report["clean_file_path"] = str(dest_path)
            report["reconstructed_sha256"] = self.calculate_sha256(dest_path)
            report["ok"] = True
            return report

        except CDRRefused as e:
            for leftover in (dest, dest.with_suffix(".tmp.zip")):
                try:
                    if leftover.exists():
                        leftover.unlink()
                except Exception:
                    pass
            return {
                "ok": False,
                "status": "REFUSED",
                "error": f"CDR 拒絕處理：{e}",
                "source_file": str(src),
                "original_sha256": original_sha256,
                "clean_file_path": None,
            }
        except Exception as e:
            for leftover in (dest, dest.with_suffix(".tmp.zip")):
                try:
                    if leftover.exists():
                        leftover.unlink()
                except Exception:
                    pass
            return {
                "ok": False,
                "error": f"CDR 重構失敗：{str(e)}",
                "source_file": str(src),
                "original_sha256": original_sha256,
            }

    def _reconstruct_image(self, src: Path, dest: Path, ext: str) -> Tuple[Path, List[str]]:
        """
        圖片 CDR：
        使用 PIL 解碼原始圖像像素流，丟棄所有 EXIF/XMP/IPTC/註解等非圖像二進制結構，
        在記憶體內重新繪製至全新的純淨畫布並重新編碼存檔。
        """
        actions = []
        with Image.open(src) as img:
            has_exif = hasattr(img, "_getexif") and img._getexif() is not None
            if has_exif or getattr(img, "info", None):
                actions.append("已移除所有 EXIF 元數據、相機資訊、GPS 定位與未驗證的 XMP 標記")

            # 檢驗多重檔案頭/Polyglot 特徵 (例如圖片尾部附加可執行碼或 ZIP 壓縮檔)
            raw_bytes = src.read_bytes()
            if b"PK\x03\x04" in raw_bytes[16:] or b"MZ" in raw_bytes[16:]:
                actions.append("偵測到疑似圖片後門隱寫術 (Polyglot 嵌入 Zip/PE 結構)，已被徹底切除")

            # 轉換為標準 RGB 或 RGBA，強制重新採樣
            target_mode = "RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB"
            clean_canvas = Image.new(target_mode, img.size)
            clean_canvas.paste(img)

            fmt = "PNG" if ext in [".png", ".webp"] else "JPEG"
            if fmt == "JPEG" and clean_canvas.mode == "RGBA":
                clean_canvas = clean_canvas.convert("RGB")

            # 重新編碼輸出，不帶入任何原始 raw info
            clean_canvas.save(dest, format=fmt, quality=95, optimize=True)
            actions.append(f"像素矩陣已完成光柵化解構，以安全 {fmt} 格式重新編碼輸出")

        return dest, actions

    # ------------------------------------------------------------------ Office / zip
    _REL_RE = re.compile(rb"<Relationship\b[^>]*?/>|<Relationship\b[^>]*?>.*?</Relationship>", re.S | re.I)

    # 壓縮檔上限（防 zip bomb）：單一項目、總解壓大小、項目數、巢狀深度
    MAX_ENTRY_BYTES = 256 * 1024 * 1024
    MAX_TOTAL_BYTES = 1024 * 1024 * 1024
    MAX_ENTRIES = 10000
    MAX_RATIO = 200          # 壓縮比超過這個且大於 MIN_RATIO_CHECK 才算炸彈
    MIN_RATIO_CHECK = 16 * 1024 * 1024
    MAX_NEST_DEPTH = 3
    # 認得是壓縮檔、但無法往裡面檢查的格式：整個移除
    UNINSPECTABLE_ARCHIVES = {".7z", ".rar", ".cab", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".arj",
                              ".lzh", ".ace", ".wim", ".dmg"}
    # 超連結只保留這些協定；其他（file:、UNC、javascript: …）一律改成 about:blank
    SAFE_LINK_SCHEMES = ("http://", "https://", "mailto:")
    # Word 欄位中會抓外部資料或執行程式的指令
    _DANGEROUS_FIELD_RE = re.compile(r"\b(DDEAUTO|DDE|INCLUDETEXT|INCLUDEPICTURE|IMPORT)\b", re.I)
    _FIELD_SPAN_RE = re.compile(rb"<w:fldChar\b[^>]*w:fldCharType\s*=\s*\"begin\"[^>]*/>.*?"
                                rb"<w:fldChar\b[^>]*w:fldCharType\s*=\s*\"end\"[^>]*/>", re.S)
    _INSTR_RE = re.compile(rb"(<w:instrText\b[^>]*>)(.*?)(</w:instrText>)", re.S)
    _FLDSIMPLE_RE = re.compile(rb"(<w:fldSimple\b[^>]*?\bw:instr\s*=\s*\")([^\"]*)(\")", re.S)

    @staticmethod
    def _attr(tag: bytes, name: bytes) -> Optional[str]:
        m = re.search(rb"\b" + name + rb"\s*=\s*([\"'])(.*?)\1", tag, re.S | re.I)
        return m.group(2).decode("utf-8", "replace") if m else None

    @staticmethod
    def _set_attr(tag: bytes, name: bytes, value: bytes) -> bytes:
        return re.sub(rb"(\b" + name + rb"\s*=\s*)([\"'])(.*?)\2", lambda m: m.group(1) + b'"' + value + b'"',
                      tag, count=1, flags=re.S | re.I)

    @staticmethod
    def _rels_base(rels_name: str) -> str:
        """word/_rels/document.xml.rels → word/；_rels/.rels → 根目錄"""
        d = posixpath.dirname(rels_name)          # word/_rels
        return posixpath.dirname(d)               # word

    @staticmethod
    def _resolve_target(base: str, target: str) -> str:
        target = target.split("#", 1)[0]
        if target.startswith("/"):
            return posixpath.normpath(target.lstrip("/")).lower()
        return posixpath.normpath(posixpath.join(base, target)).lower()

    def _read_limited(self, zin: zipfile.ZipFile, item: zipfile.ZipInfo, budget: List[int]) -> bytes:
        """讀出一個項目，不相信 zip 宣告的大小：實際讀超過上限就拒絕（防 zip bomb）。"""
        limit = min(self.MAX_ENTRY_BYTES, budget[0])
        with zin.open(item) as fh:
            data = fh.read(limit + 1)
        if len(data) > limit:
            raise CDRRefused(f"壓縮檔內的「{item.filename}」解壓後過大（超過 {limit // (1024 * 1024)} MB），疑似壓縮炸彈")
        budget[0] -= len(data)
        if (len(data) > self.MIN_RATIO_CHECK and item.compress_size
                and len(data) / max(1, item.compress_size) > self.MAX_RATIO):
            raise CDRRefused(f"壓縮檔內的「{item.filename}」壓縮比異常（{len(data) // max(1, item.compress_size)} 倍），疑似壓縮炸彈")
        return data

    def _reconstruct_archive_or_office(self, src: Path, dest: Path, office: bool = True) -> Tuple[Path, List[str]]:
        """
        Office (OpenXML) 與 Zip CDR（檔案版）：實際處理在 _disarm_zip_bytes。
        """
        temp_dest = dest.with_suffix(".tmp.zip")
        data, actions = self._disarm_zip_bytes(src.read_bytes(), office=office, depth=0, label="")
        temp_dest.write_bytes(data)
        if not actions:
            actions.append("檔案結構檢驗合格，已重組校正目錄哈希")
        if dest.exists():
            dest.unlink()
        temp_dest.rename(dest)
        return dest, actions

    def _disarm_zip_bytes(self, raw: bytes, office: bool, depth: int, label: str,
                          budget: Optional[List[int]] = None) -> Tuple[bytes, List[str]]:
        """
        解壓縮並重組，強制剔除所有 VBA 巨集二進制、清除惡意指令、拔除壓縮包內可執行檔。
        巨集的判斷不只看檔名：.rels 裡關聯類型是 vbaProject 的目標、以及任何 OLE 檔頭的組件都會被移除，
        並同步清掉指向被移除組件的關聯與內容類型，讓 Office 仍能正常開啟。
        Office 另外處理：外部關聯（遠端範本、外部圖片、框架）、Word 的 DDE／INCLUDE 欄位、Excel 的 DDE 公式。
        壓縮檔裡再包的 zip／Office／PDF 會往下遞迴處理（最多 MAX_NEST_DEPTH 層）。
        """
        if budget is None:
            budget = [self.MAX_TOTAL_BYTES]
        pre = f"{label}/" if label else ""
        actions: List[str] = []
        out_buf = io.BytesIO()

        with zipfile.ZipFile(io.BytesIO(raw), "r") as zin:
            infos = zin.infolist()
            if len(infos) > self.MAX_ENTRIES:
                raise CDRRefused(f"壓縮檔項目數過多（{len(infos)} 個），疑似壓縮炸彈")
            removed: Set[str] = set()   # 小寫、正規化後的組件名稱
            reasons: Dict[str, str] = {}
            contents: Dict[str, bytes] = {}

            # 第 1 輪：依檔名、副檔名、檔頭決定要移除的組件
            for item in infos:
                if item.is_dir():
                    continue
                raw_name = item.filename
                shown = pre + raw_name
                lname = raw_name.lower()
                norm = posixpath.normpath(lname.replace("\\", "/"))
                if norm.startswith("../") or norm == ".." or norm.startswith("/") or re.match(r"^[a-z]:", norm):
                    removed.add(norm)
                    reasons[raw_name] = f"【攔截路徑穿越】已移除含上層或絕對路徑的項目：{shown}"
                    continue
                if any(bad in lname for bad in self.DANGEROUS_OFFICE_PARTS):
                    removed.add(norm)
                    reasons[raw_name] = f"【攔截巨集】已剔除 Office 惡意 VBA 巨集組件：{shown}"
                    continue
                stripped = lname.rstrip(" .")
                _, sub_ext = os.path.splitext(stripped)
                if sub_ext in self.DANGEROUS_EXTENSIONS_IN_ARCHIVE or sub_ext in self.EXECUTABLE_EXTENSIONS:
                    removed.add(norm)
                    reasons[raw_name] = f"【攔截高危執行檔】已從壓縮檔內拔除高危險檔案：{shown}"
                    continue
                if sub_ext in self.UNINSPECTABLE_ARCHIVES:
                    removed.add(norm)
                    reasons[raw_name] = f"【攔截無法檢查的壓縮檔】無法檢查內容的壓縮格式已移除：{shown}"
                    continue
                if sub_ext in self.OFFICE_LEGACY:
                    removed.add(norm)
                    reasons[raw_name] = f"【攔截舊版 Office】可能含巨集的舊版格式已移除：{shown}"
                    continue
                data = self._read_limited(zin, item, budget)
                head = data[:2048]
                kind = self.sniff_type(head)
                if kind in ("pe", "elf"):
                    removed.add(norm)
                    reasons[raw_name] = f"【攔截偽裝執行檔】內容是可執行檔，已拔除：{shown}"
                    continue
                if kind == "ole":
                    removed.add(norm)
                    reasons[raw_name] = (f"【攔截 OLE 組件】已移除可能含巨集或內嵌程式的 OLE 二進位組件：{shown}" if office
                                         else f"【攔截舊版 Office／OLE】可能含巨集的 OLE 檔已移除：{shown}")
                    continue
                contents[raw_name] = data

            # 第 2 輪（Office）：.rels 裡巨集類型關聯指到的組件，就算改名也一併移除
            if office:
                for item in infos:
                    if item.filename not in contents or not item.filename.lower().endswith(".rels"):
                        continue
                    base = self._rels_base(item.filename.replace("\\", "/"))
                    for tag in self._REL_RE.findall(contents[item.filename]):
                        rtype = (self._attr(tag, b"Type") or "").lower()
                        target = self._attr(tag, b"Target") or ""
                        mode = (self._attr(tag, b"TargetMode") or "").lower()
                        if mode == "external" or not target:
                            continue
                        if rtype.endswith(self.MACRO_REL_TYPES):
                            t = self._resolve_target(base, target)
                            if t not in removed:
                                removed.add(t)
                                reasons[t] = f"【攔截巨集】已剔除以巨集關聯指向的組件（即使改名也會被找出）：{pre}{t}"

            actions.extend(reasons.values())

            with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for item in infos:
                    if item.is_dir():
                        continue
                    norm = posixpath.normpath(item.filename.lower().replace("\\", "/"))
                    if norm in removed or item.filename not in contents:
                        continue
                    content = contents[item.filename]
                    lname = item.filename.lower()
                    name_out = item.filename

                    if office and lname.endswith(".rels"):
                        content, n = self._strip_rels(content, self._rels_base(item.filename.replace("\\", "/")), removed)
                        if n:
                            actions.append(f"【清除巨集關聯】已從 {pre}{item.filename} 移除 {n} 個巨集或失效關聯")
                        content, n_ext = self._neutralize_external_rels(content)
                        if n_ext:
                            actions.append(f"【中和外部連結】已停用 {pre}{item.filename} 中 {n_ext} 個外部關聯"
                                           f"（遠端範本、外部圖片／框架、非 http 超連結）")
                    elif office and lname == "[content_types].xml":
                        content, changed = self._clean_content_types(content, removed)
                        if changed:
                            actions.append("【改成一般格式】已把啟用巨集的內容類型改成一般文件類型，並移除巨集內容類型宣告")
                    elif office and lname.startswith("word/") and lname.endswith(".xml"):
                        content, n_f = self._neutralize_word_fields(content)
                        if n_f:
                            actions.append(f"【中和 DDE 欄位】已停用 {pre}{item.filename} 中 {n_f} 個 DDE／INCLUDE 類欄位")
                    elif office and lname.startswith("xl/worksheets/") and lname.endswith(".xml"):
                        content, n_x = self._neutralize_excel_dde(content)
                        if n_x:
                            actions.append(f"【中和 DDE 公式】已移除 {pre}{item.filename} 中 {n_x} 個 DDE 外部指令公式（保留顯示值）")

                    # 若為 XML 內容，過濾外部 DDE / 惡意超連結參照
                    if lname.endswith(".xml") or lname.endswith(".rels"):
                        if b"ddeService" in content or b"ddeItem" in content:
                            content = content.replace(b"ddeService", b"disarmedService")
                            actions.append(f"【中和 DDE】已解除 {pre}{item.filename} 中的動態資料交換 (DDE) 攻擊標記")

                    # 巢狀檔案：zip／Office／PDF 往下遞迴處理
                    # （Office 內嵌的套件，例如 word/embeddings/*.xlsx 也會處理；但 Office 內部不改名，否則關聯會失效）
                    if True:
                        sub_ext = os.path.splitext(lname.rstrip(" ."))[1]
                        kind = self.sniff_type(content[:2048])
                        if kind == "zip":
                            if depth + 1 > self.MAX_NEST_DEPTH:
                                actions.append(f"【攔截過深巢狀】超過 {self.MAX_NEST_DEPTH} 層的壓縮檔已移除：{pre}{item.filename}")
                                continue
                            is_office = sub_ext in self.OFFICE_OOXML or sub_ext in self.OFFICE_MACRO_TO_PLAIN
                            try:
                                content, sub_actions = self._disarm_zip_bytes(content, office=is_office, depth=depth + 1,
                                                                              label=pre + item.filename, budget=budget)
                            except CDRRefused:
                                raise
                            except Exception:
                                actions.append(f"【攔截損毀壓縮檔】無法解析的內層壓縮檔已移除：{pre}{item.filename}")
                                continue
                            actions.extend(sub_actions)
                            if not office and sub_ext in self.OFFICE_MACRO_TO_PLAIN:
                                name_out = item.filename[: len(item.filename.rstrip(" .")) - len(sub_ext)] + self.OFFICE_MACRO_TO_PLAIN[sub_ext]
                                actions.append(f"【改成一般格式】內層 {pre}{item.filename} 已改名為 {name_out}")
                        elif kind == "pdf" or sub_ext == ".pdf":
                            try:
                                content, sub_actions = self._disarm_pdf_bytes(content)
                            except CDRRefused as e:
                                actions.append(f"【攔截 PDF】內層 PDF 無法安全處理已移除：{pre}{item.filename}（{e}）")
                                continue
                            actions.extend(f"{pre}{item.filename}：{a}" for a in sub_actions)

                    zi = zipfile.ZipInfo(name_out, date_time=item.date_time)
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    zi.external_attr = item.external_attr
                    zout.writestr(zi, content)

        return out_buf.getvalue(), actions

    def _strip_rels(self, content: bytes, base: str, removed: Set[str]) -> Tuple[bytes, int]:
        """移除巨集類型的關聯，以及目標已被移除的關聯。"""
        count = 0

        def repl(m):
            nonlocal count
            tag = m.group(0)
            rtype = (self._attr(tag, b"Type") or "").lower()
            target = self._attr(tag, b"Target") or ""
            mode = (self._attr(tag, b"TargetMode") or "").lower()
            if rtype.endswith(self.MACRO_REL_TYPES):
                count += 1
                return b""
            if mode != "external" and target and self._resolve_target(base, target) in removed:
                count += 1
                return b""
            return tag
        return self._REL_RE.sub(repl, content), count

    def _neutralize_external_rels(self, content: bytes) -> Tuple[bytes, int]:
        """外部關聯：超連結只留 http/https/mailto；其他（遠端範本、外部圖片、框架、外部 OLE…）目標改成 about:blank。
        保留關聯本身（文件裡還有 r:id 參照），只讓它指向無害的位置，Office 仍可正常開啟。"""
        count = 0

        def repl(m):
            nonlocal count
            tag = m.group(0)
            if (self._attr(tag, b"TargetMode") or "").lower() != "external":
                return tag
            target = (self._attr(tag, b"Target") or "").strip()
            rtype = (self._attr(tag, b"Type") or "").lower()
            if rtype.endswith("/hyperlink") and target.lower().startswith(self.SAFE_LINK_SCHEMES):
                return tag
            if target == "about:blank":
                return tag
            count += 1
            return self._set_attr(tag, b"Target", b"about:blank")
        return self._REL_RE.sub(repl, content), count

    def _neutralize_word_fields(self, content: bytes) -> Tuple[bytes, int]:
        """Word 欄位：把 DDE／DDEAUTO／INCLUDETEXT／INCLUDEPICTURE／IMPORT 欄位的指令清空。
        攻擊者常把指令拆成好幾段 instrText（例如 "DD" + "EAUTO"），所以整個欄位合起來判斷。"""
        count = 0

        def field_repl(m):
            nonlocal count
            span = m.group(0)
            instr = b"".join(x.group(2) for x in self._INSTR_RE.finditer(span))
            text = re.sub(r"\s+", " ", instr.decode("utf-8", "replace"))
            # 拆段後的指令合起來看，也看去掉所有空白後的開頭（避免 "DD EAUTO" 這類拆法）
            squashed = re.sub(r"\s", "", text)
            if not self._DANGEROUS_FIELD_RE.search(text) and not re.match(
                    r"(DDEAUTO|DDE|INCLUDETEXT|INCLUDEPICTURE|IMPORT)", squashed, re.I):
                return span
            count += 1
            return self._INSTR_RE.sub(lambda x: x.group(1) + x.group(3), span)

        content = self._FIELD_SPAN_RE.sub(field_repl, content)

        # 沒有完整起訖標記的單獨指令文字也檢查（格式不完整的文件、或被拆到別處的片段）
        def lone_repl(m):
            nonlocal count
            raw_t = m.group(2).decode("utf-8", "replace")
            if self._DANGEROUS_FIELD_RE.search(raw_t) or re.match(
                    r"(DDEAUTO|DDE|INCLUDETEXT|INCLUDEPICTURE|IMPORT)", re.sub(r"\s", "", raw_t), re.I):
                count += 1
                return m.group(1) + m.group(3)
            return m.group(0)
        content = self._INSTR_RE.sub(lone_repl, content)

        def simple_repl(m):
            nonlocal count
            if self._DANGEROUS_FIELD_RE.search(m.group(2).decode("utf-8", "replace")):
                count += 1
                return m.group(1) + b"" + m.group(3)
            return m.group(0)
        content = self._FLDSIMPLE_RE.sub(simple_repl, content)
        return content, count

    def _neutralize_excel_dde(self, content: bytes) -> Tuple[bytes, int]:
        """Excel 公式 =程式|'參數'!儲存格 會透過 DDE 執行外部程式：移除公式、保留快取的顯示值。"""
        count = 0

        def repl(m):
            nonlocal count
            f = m.group(0)
            body = re.sub(rb"<[^>]+>", b"", f)
            if re.search(rb"[A-Za-z0-9_.]+\s*\|\s*['\"]?[^!]*['\"]?\s*!", body):
                count += 1
                return b""
            return f
        content = re.sub(rb"<f\b[^>]*>.*?</f>", repl, content, flags=re.S)
        return content, count

    def _clean_content_types(self, content: bytes, removed: Set[str]) -> Tuple[bytes, bool]:
        orig = content
        for pat, plain in self._MACRO_CONTENT_TYPES:
            content = pat.sub(plain, content)
        # 移除 vbaProject 的預設內容類型宣告，以及已移除組件的 Override
        content = re.sub(rb"<Default\b[^>]*ContentType\s*=\s*[\"'][^\"']*vbaProject[^\"']*[\"'][^>]*/>", b"", content, flags=re.I)

        def drop_override(m):
            part = self._attr(m.group(0), b"PartName") or ""
            if part and posixpath.normpath(part.lstrip("/")).lower() in removed:
                return b""
            if re.search(rb"vbaProject|vbaData|macroEnabled", m.group(0), re.I):
                return b""
            return m.group(0)
        content = re.sub(rb"<Override\b[^>]*/>", drop_override, content, flags=re.I)
        return content, content != orig

    # ------------------------------------------------------------------ PDF
    # 字典裡出現就整個刪掉的鍵（pypdf 解析時已把 #xx 跳脫名稱還原、也會展開壓縮物件串流）
    PDF_REMOVE_KEYS = {"/OpenAction", "/AA", "/JS", "/JavaScript", "/EmbeddedFiles", "/RichMedia",
                       "/RichMediaContent", "/XFA", "/NeedsRendering", "/Launch", "/ImportData"}
    # 動作類型：/A、/Next 指向這些動作就移除
    PDF_DANGEROUS_ACTIONS = {"/JavaScript", "/Launch", "/ImportData", "/SubmitForm", "/GoToR", "/GoToE",
                             "/RichMediaExecute", "/Rendition", "/Sound", "/Movie", "/ResetForm", "/Hide",
                             "/SetOCGState", "/Trans", "/GoTo3DView"}
    # 註解類型：這些會帶附件或播放多媒體，整個從頁面移除
    PDF_DANGEROUS_ANNOTS = {"/FileAttachment", "/RichMedia", "/Screen", "/Movie", "/Sound", "/3D"}

    def _reconstruct_pdf(self, src: Path, dest: Path) -> Tuple[Path, List[str]]:
        """
        PDF CDR：用 pypdf 解析後重建，逐一走訪所有物件刪除自動執行與外部動作，再重新寫出。
        解析時名稱跳脫（/J#61vaScript）已被還原、壓縮物件串流（ObjStm）也已展開，所以不會被字串比對騙過。
        無法解析的 PDF 一律拒絕，不再用「原檔改字串」湊合。
        """
        data, actions = self._disarm_pdf_bytes(src.read_bytes())
        dest.write_bytes(data)
        return dest, actions

    def _disarm_pdf_bytes(self, raw: bytes) -> Tuple[bytes, List[str]]:
        try:
            from pypdf import PdfReader, PdfWriter
            from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject, TextStringObject
        except Exception:
            raise CDRRefused("缺少 pypdf，無法安全重建 PDF")
        try:
            reader = PdfReader(io.BytesIO(raw), strict=False)
            if reader.is_encrypted:
                try:
                    reader.decrypt("")
                except Exception:
                    raise CDRRefused("PDF 有密碼保護，無法檢查內容")
            writer = PdfWriter(clone_from=reader)
        except CDRRefused:
            raise
        except Exception as e:
            raise CDRRefused(f"PDF 結構無法解析（{type(e).__name__}），無法安全重建")

        stats: Dict[str, int] = {}

        def bump(k):
            stats[k] = stats.get(k, 0) + 1

        def resolve(o):
            try:
                return o.get_object() if isinstance(o, IndirectObject) else o
            except Exception:
                return None

        def is_dangerous_action(o) -> bool:
            d = resolve(o)
            if isinstance(d, ArrayObject):
                return any(is_dangerous_action(x) for x in d)
            if not isinstance(d, DictionaryObject):
                return False
            s = str(d.get("/S", ""))
            if s in self.PDF_DANGEROUS_ACTIONS:
                return True
            if s == "/URI":
                uri = str(resolve(d.get("/URI")) or "")
                return not uri.lower().startswith(self.SAFE_LINK_SCHEMES)
            return False

        seen: Set[int] = set()

        def clean(o):
            d = resolve(o)
            if d is None or id(d) in seen:
                return
            seen.add(id(d))
            if isinstance(d, DictionaryObject):
                for k in list(d.keys()):
                    if k in self.PDF_REMOVE_KEYS:
                        del d[k]
                        bump(k)
                    elif k in ("/A", "/Next") and is_dangerous_action(d[k]):
                        del d[k]
                        bump("dangerous_action")
                    elif k == "/Annots":
                        arr = resolve(d[k])
                        if isinstance(arr, ArrayObject):
                            keep = ArrayObject()
                            for a in arr:
                                ad = resolve(a)
                                if isinstance(ad, DictionaryObject) and str(ad.get("/Subtype", "")) in self.PDF_DANGEROUS_ANNOTS:
                                    bump("annot")
                                    continue
                                keep.append(a)
                            if len(keep) != len(arr):
                                d[NameObject(k)] = keep
                            for a in keep:
                                clean(a)
                    else:
                        clean(d[k])
                # 動作字典本身也可能被其他地方直接引用：把危險動作的類型改掉
                if str(d.get("/S", "")) in self.PDF_DANGEROUS_ACTIONS:
                    d[NameObject("/S")] = NameObject("/NoOp")
                    bump("dangerous_action")
            elif isinstance(d, ArrayObject):
                for x in d:
                    clean(x)

        clean(writer._root_object)
        for obj in list(getattr(writer, "_objects", [])):
            clean(obj)
        if "/Names" in writer._root_object:
            names = resolve(writer._root_object["/Names"])
            if isinstance(names, DictionaryObject):
                for k in ("/JavaScript", "/EmbeddedFiles"):
                    if k in names:
                        del names[k]
                        bump(k)

        buf = io.BytesIO()
        writer.write(buf)
        out = buf.getvalue()

        labels = {
            "/OpenAction": "移除 /OpenAction 開檔自動執行動作",
            "/AA": "移除 /AA 自動觸發動作（開頁、關閉、滑鼠事件等）",
            "/JS": "移除 /JS 內嵌 JavaScript",
            "/JavaScript": "移除 /JavaScript 腳本或腳本名稱樹",
            "/EmbeddedFiles": "封印 /EmbeddedFiles 內嵌附件",
            "/RichMedia": "移除 /RichMedia 多媒體內容",
            "/RichMediaContent": "移除 /RichMediaContent 多媒體內容",
            "/XFA": "移除 /XFA 動態表單",
            "/NeedsRendering": "移除 /NeedsRendering 動態表單旗標",
            "/Launch": "中和 /Launch 本機程式啟動",
            "/ImportData": "移除 /ImportData 匯入資料動作",
            "dangerous_action": "停用危險動作（JavaScript／Launch／SubmitForm／GoToR／非 http 的 URI 等）",
            "annot": "移除帶附件或多媒體的註解（FileAttachment／RichMedia／Screen 等）",
        }
        actions = [f"【PDF 防護】{labels.get(k, k)}（{n} 處）" for k, n in stats.items()]
        actions.append("已用 pypdf 解析並重新寫出整份 PDF（名稱跳脫已還原、壓縮物件串流已展開後才檢查）")
        return out, actions

    def _reconstruct_text_or_script(self, src: Path, dest: Path) -> Tuple[Path, List[str]]:
        """
        文字與腳本 CDR：
        清除 Trojan Source Bidi 欺騙符號、隱形零寬字元、ANSI Escape Injection 序列。
        """
        actions = []
        raw_text = src.read_text(encoding="utf-8", errors="replace")

        # 1. 檢查 Bidi 字元
        has_bidi = any(c in raw_text for c in self.BIDI_CHARS)
        if has_bidi:
            for c in self.BIDI_CHARS:
                raw_text = raw_text.replace(c, "")
            actions.append("【清除 Bidi 欺騙】已移除 Trojan Source (U+202E 等) 視覺方向翻轉字符")

        # 2. 檢查零寬字元
        has_zw = any(c in raw_text for c in self.ZERO_WIDTH_CHARS)
        if has_zw:
            for c in self.ZERO_WIDTH_CHARS:
                raw_text = raw_text.replace(c, "")
            actions.append("【清除零寬混淆】已剝離 Zero-Width 隱寫與文字混淆符號")

        # 3. 移除 ANSI Escape 終端機注入碼
        ansi_pattern = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
        if ansi_pattern.search(raw_text):
            raw_text = ansi_pattern.sub("", raw_text)
            actions.append("【過濾 ANSI 注入】已過濾惡意終端機跳脫序列")

        dest.write_text(raw_text, encoding="utf-8")
        if not actions:
            actions.append("文字與代碼編碼無異常，已完成 UTF-8 規範化重構")

        return dest, actions
