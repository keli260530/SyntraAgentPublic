# -*- coding: utf-8 -*-
"""判斷檔案「被改成什麼樣」：是被勒索病毒加密，還是使用者自己改的。

只用 Python 標準函式庫（不依賴 pywin32），所以 Windows 修復環境裡的離線救援工具也能用同一套判斷。
- 被加密：檔頭格式標記壞掉（Word 不再是 Word）、內容變成亂碼、文字檔讀不出字。
- 使用者改的：格式完整、還能正常打開。
- 分不出來：交給使用者決定。
"""
import math
import os
import re
import zipfile
from pathlib import Path
from typing import Optional, Tuple

MAGIC = {
    (".docx", ".xlsx", ".pptx", ".zip", ".odt", ".ods", ".odp", ".epub"): [b"PK\x03\x04", b"PK\x05\x06"],
    (".doc", ".xls", ".ppt", ".msg"): [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
    (".pdf",): [b"%PDF"],
    (".png",): [b"\x89PNG\r\n\x1a\n"],
    (".jpg", ".jpeg"): [b"\xff\xd8\xff"],
    (".gif",): [b"GIF87a", b"GIF89a"],
    (".rtf",): [b"{\\rtf"],
    (".7z",): [b"7z\xbc\xaf\x27\x1c"],
    (".rar",): [b"Rar!\x1a\x07"],
    (".mp4", ".mov", ".m4a"): [b"ftyp"],          # 在第 4 個位元組開始
}
ZIP_EXTS = (".docx", ".xlsx", ".pptx", ".zip", ".odt", ".ods", ".odp", ".epub")
TEXT_EXTS = {".txt", ".md", ".csv", ".json", ".xml", ".html", ".htm", ".py", ".js", ".ts", ".css", ".ini",
             ".log", ".yaml", ".yml", ".tex", ".bat", ".ps1", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs"}
RANSOM_EXT_RE = r"\.(locked|lock|encrypted|enc|crypt\w*|crypted|cry|locky|zepto|cerber\d?|wnry|wncry|wcry|" \
                r"ryk|ryuk|conti|lockbit|abcd|phobos|djvu|stop|[a-z0-9]{5,10})$"


def entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in counts if c)


def expected_magic(ext: str):
    for exts, magics in MAGIC.items():
        if ext in exts:
            return magics
    return None


def content_state(path: Path, head: Optional[bytes] = None) -> str:
    """這份檔案現在的樣子：'ok'（格式正常）、'broken'（看起來被加密／破壞）、'unknown'（看不出來）。
    只讀開頭 64 KB。"""
    path = Path(path)
    ext = path.suffix.lower()
    try:
        if head is None:
            with open(path, "rb") as f:
                head = f.read(65536)
    except Exception:
        return "unknown"
    if not head:
        return "unknown"
    magics = expected_magic(ext)
    if magics:
        if ext in (".mp4", ".mov", ".m4a"):
            good = head[4:8] in magics
        else:
            good = any(head.startswith(m) for m in magics)
        if not good:
            return "broken"
        if ext in ZIP_EXTS:
            try:
                with zipfile.ZipFile(path) as z:
                    # 只讀目錄（檔尾）就知道是不是完整的 zip；小檔才逐一驗證內容，避免大檔整個讀一遍
                    if not z.namelist():
                        return "broken"
                    if path.stat().st_size < 20 * 1024 * 1024 and z.testzip() is not None:
                        return "broken"
            except Exception:
                return "broken"
        return "ok"
    if ext in TEXT_EXTS:
        for enc in ("utf-8", "utf-16", "cp950", "gbk", "latin-1"):
            try:
                txt = head.decode(enc)
            except Exception:
                continue
            printable = sum(1 for ch in txt if ch.isprintable() or ch in "\r\n\t")
            if enc != "latin-1" and printable / max(1, len(txt)) > 0.95:
                return "ok"
        return "broken" if entropy(head) > 7.0 else "unknown"
    return "unknown"


def classify(current: Path, backup: Optional[Path]) -> Tuple[str, str]:
    """檔案跟備份不一樣時，判斷是誰改的。回傳 (結論, 原因)：
    'virus'：像被勒索病毒加密；'user'：像使用者自己改的；'unsure'：分不出來。"""
    current = Path(current)
    state = content_state(current)
    old_state = "unknown"
    try:
        if backup and Path(backup).exists():
            old_state = content_state(Path(backup))
    except Exception:
        pass
    # 備份時本來就不是標準格式（例如副檔名取錯）的檔案，「格式不對」不能當成被加密的證據
    if state == "broken" and old_state != "broken":
        return "virus", "檔案格式被破壞、內容變成亂碼（勒索病毒加密的樣子）"
    if state == "broken":
        state = "unknown"
    if state == "ok":
        return "user", "格式完整、還能正常打開（像是用一般程式改的）"
    # 看不出格式的檔案：跟備份比亂度——原本有規律、現在變成全亂，就是被加密
    try:
        with open(current, "rb") as f:
            now_e = entropy(f.read(65536))
        with open(backup, "rb") as f:
            old_e = entropy(f.read(65536))
        if now_e > 7.8 and old_e < 7.0:
            return "virus", f"內容亂度從 {old_e:.1f} 跳到 {now_e:.1f}（被加密的樣子）"
    except Exception:
        pass
    return "unsure", "看不出是誰改的"


def find_ransom_renamed(p: Path) -> Optional[Path]:
    """勒索病毒常把 報告.docx 改成 報告.docx.locked：原檔不見、旁邊多一個「原檔名＋怪副檔名」。"""
    p = Path(p)
    try:
        for sib in p.parent.iterdir():
            if sib.name.lower().startswith(p.name.lower() + ".") and \
                    re.search(RANSOM_EXT_RE, sib.name[len(p.name):].lower()):
                return sib
    except Exception:
        pass
    return None
