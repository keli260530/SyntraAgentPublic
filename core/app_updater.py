# -*- coding: utf-8 -*-
"""
Syntra 自動更新（從 GitHub Releases）

流程跟一般軟體一樣：
1. 背景檢查：開機一段時間後、之後每天一次，去 GitHub Releases 看有沒有新版本。
2. 背景下載：有新版就先下載安裝檔到暫存區（可續傳；玩遊戲時暫停）。
3. 驗證：大小、SHA-256、官方 Ed25519 簽章（`Syntra_Setup.exe.sig.json`）全部對才算「準備好」。
   沒有官方簽章的版本不會自動安裝，只提醒去網站下載。
4. 使用者按「更新並重開」才安裝：先存好目前的對話、關掉 Syntra，交給一個獨立的小腳本——
   備份目前的程式 → 靜默安裝 → 確認版本號真的變了 → 失敗就還原備份 → 重新打開 Syntra。
5. 使用者資料（文件\\Syntra、安裝目錄的 data\\ 設定）完全不動。

只有「安裝版」（安裝目錄有 Syntra.exe 與 runtime\\Syntra.exe）會自動安裝；
用原始碼執行（git）的只提醒有新版，不會覆蓋程式碼。
這個模組不依賴 Qt，介面在 ui/update_ui.py。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from core import safe_io

DEFAULT_REPO = "keli260530/SyntraAgentPublic"
ASSET_NAME = "Syntra_Setup.exe"
SIG_SUFFIX = ".sig.json"
USER_AGENT = "Syntra-Updater/1.0"
# 每 2 小時查一次 GitHub（未登入上限是每小時 60 次，這個頻率遠低於上限）
CHECK_INTERVAL_S = 2 * 3600

# 官方發版簽章公鑰（只能驗證，不能簽；私鑰只在發行者手上與發版流程的 secret 裡）
RELEASE_PUBKEY_PEM = b"""-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEA4J3qBCoQWWWFd9wiqTVoz7PBH2repenSbVnevpB7rTE=
-----END PUBLIC KEY-----
"""

# 設定鍵
KEY_AUTO_DOWNLOAD = "update_auto_download"     # 預設 True
KEY_INCLUDE_BETA = "update_include_beta"       # 預設：目前是測試版就 True
KEY_REPO = "update_repo"
KEY_SKIP = "update_skip_version"


# ───────────────────────── 版本 ─────────────────────────

_VER_RE = re.compile(r"[Vv]?(\d+)\.(\d+)(?:\.(\d+))?")


def parse_version(text: str) -> Optional[Tuple[int, int, int]]:
    m = _VER_RE.search(str(text or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def is_beta(text: str) -> bool:
    """版本規則 Vc.fop：最後一位是奇數＝測試版（V1.001），偶數＝正式版（V1.002）。"""
    v = parse_version(text)
    return bool(v) and v[1] % 2 == 1


def is_newer(remote: str, local: str) -> bool:
    r, l = parse_version(remote), parse_version(local)
    return bool(r and l and r > l)


def app_dir() -> Path:
    try:
        from core.runtime_paths import runtime_base_dir
        return Path(runtime_base_dir())
    except Exception:
        return Path(__file__).resolve().parent.parent


def current_version(base: Optional[Path] = None) -> str:
    try:
        return (Path(base or app_dir()) / "VERSION").read_text(encoding="utf-8").strip() or "V0.000"
    except Exception:
        return "V0.000"


def install_kind(base: Optional[Path] = None) -> str:
    """installed：安裝版，可以自動安裝；source：用原始碼執行，只提醒；unknown：其他。"""
    b = Path(base or app_dir())
    if (b / "Syntra.exe").is_file() and (b / "runtime" / "Syntra.exe").is_file():
        return "installed"
    if (b / ".git").exists() or (b / "desktop_app.py").is_file():
        return "source"
    return "unknown"


def updates_dir() -> Path:
    """下載與備份放在 %APPDATA%\\SyntraHub\\updates（解除安裝會一起清掉）。"""
    root = Path(os.environ.get("APPDATA") or Path.home()) / "SyntraHub" / "updates"
    root.mkdir(parents=True, exist_ok=True)
    return root


# ───────────────────────── 設定 ─────────────────────────

def _settings():
    try:
        from core.settings_manager import SettingsManager
        return SettingsManager()
    except Exception:
        return None


def get_pref(key: str, default: Any = None) -> Any:
    sm = _settings()
    try:
        val = sm.get(key) if sm is not None else None
    except Exception:
        val = None
    return default if val is None else val


def set_pref(key: str, value: Any) -> None:
    sm = _settings()
    if sm is None:
        return
    for name in ("set", "set_value"):
        fn = getattr(sm, name, None)
        if callable(fn):
            try:
                fn(key, value)
                return
            except TypeError:
                continue
    try:
        sm.update_settings({key: value})
    except Exception:
        pass


def auto_download_enabled() -> bool:
    return bool(get_pref(KEY_AUTO_DOWNLOAD, True))


def include_beta() -> bool:
    val = get_pref(KEY_INCLUDE_BETA, None)
    return is_beta(current_version()) if val is None else bool(val)


def repo() -> str:
    r = str(get_pref(KEY_REPO, "") or "").strip()
    return r if re.fullmatch(r"[\w.-]+/[\w.-]+", r) else DEFAULT_REPO


# ───────────────────────── 狀態檔 ─────────────────────────

def _state_path() -> Path:
    return updates_dir() / "state.json"


def load_state() -> Dict[str, Any]:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: Dict[str, Any]) -> None:
    p = _state_path()
    tmp = p.with_suffix(".tmp")
    safe_io.write_text(tmp, json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


# ───────────────────────── 查 GitHub ─────────────────────────

def _get_json(url: str, timeout: float = 15.0) -> Any:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _release_info(rel: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(rel, dict) or rel.get("draft"):
        return None
    ver = str(rel.get("tag_name") or "").strip()
    if not parse_version(ver):
        return None
    assets = {str(a.get("name")): a for a in (rel.get("assets") or []) if isinstance(a, dict)}
    exe = assets.get(ASSET_NAME)
    sig = assets.get(ASSET_NAME + SIG_SUFFIX)
    digest = str((exe or {}).get("digest") or "")
    return {
        "version": ver,
        "prerelease": bool(rel.get("prerelease")),
        "notes": str(rel.get("body") or "").strip(),
        "page": str(rel.get("html_url") or f"https://github.com/{repo()}/releases"),
        "published": str(rel.get("published_at") or ""),
        "asset_url": str((exe or {}).get("browser_download_url") or ""),
        "asset_size": int((exe or {}).get("size") or 0),
        "asset_sha256": digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else "",
        "sig_url": str((sig or {}).get("browser_download_url") or ""),
    }


def fetch_latest(repo_name: Optional[str] = None, beta: Optional[bool] = None,
                 getter: Callable[[str], Any] = _get_json) -> Optional[Dict[str, Any]]:
    """回傳 GitHub 上最新可用版本的資訊（沒有就 None）。"""
    r = repo_name or repo()
    want_beta = include_beta() if beta is None else beta
    if want_beta:
        rels = getter(f"https://api.github.com/repos/{r}/releases?per_page=15") or []
        infos = [i for i in (_release_info(x) for x in rels) if i]
    else:
        infos = [i for i in [_release_info(getter(f"https://api.github.com/repos/{r}/releases/latest"))] if i]
        infos = [i for i in infos if not i["prerelease"]]
    if not infos:
        return None
    return max(infos, key=lambda i: parse_version(i["version"]))


# ───────────────────────── 下載與驗證 ─────────────────────────

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _open_url(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 30.0):
    h = {"User-Agent": USER_AGENT}
    h.update(headers or {})
    return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout)


def download(info: Dict[str, Any], dest_dir: Optional[Path] = None,
             progress: Optional[Callable[[int, int], None]] = None,
             should_pause: Optional[Callable[[], bool]] = None,
             should_stop: Optional[Callable[[], bool]] = None,
             opener: Callable[..., Any] = _open_url) -> Path:
    """下載安裝檔（可續傳）與簽章檔。回傳安裝檔路徑；被中止會丟 InterruptedError。"""
    d = Path(dest_dir or updates_dir()) / re.sub(r"[^\w.-]", "_", info["version"])
    d.mkdir(parents=True, exist_ok=True)
    final = d / ASSET_NAME
    part = d / (ASSET_NAME + ".part")
    total = int(info.get("asset_size") or 0)
    if final.is_file() and (not total or final.stat().st_size == total):
        pass
    else:
        if not info.get("asset_url"):
            raise ValueError("這個版本沒有提供安裝檔")
        have = part.stat().st_size if part.is_file() else 0
        if total and have > total:
            part.unlink()
            have = 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        with opener(info["asset_url"], headers) as resp:
            if have and getattr(resp, "status", 200) != 206:
                have = 0                                    # 伺服器不支援續傳：重新下載
            with open(part, "ab" if have else "wb") as f:
                done = have
                while True:
                    if should_stop and should_stop():
                        raise InterruptedError("下載已中止")
                    while should_pause and should_pause():
                        if should_stop and should_stop():
                            raise InterruptedError("下載已中止")
                        time.sleep(2)
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
        os.replace(part, final)
    if info.get("sig_url"):
        with opener(info["sig_url"], {}) as resp:
            (d / (ASSET_NAME + SIG_SUFFIX)).write_bytes(resp.read(64 * 1024))
    return final


def verify_signature(sig_doc: Dict[str, Any], pubkey_pem: Optional[bytes] = None) -> Tuple[bool, str]:
    pubkey_pem = pubkey_pem or RELEASE_PUBKEY_PEM
    try:
        from cryptography.hazmat.primitives import serialization
        payload = sig_doc.get("payload") or {}
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        pub = serialization.load_pem_public_key(pubkey_pem)
        pub.verify(bytes.fromhex(str(sig_doc.get("ed25519") or "")), raw)
        return True, "官方簽章正確"
    except Exception as e:
        return False, f"官方簽章不正確：{type(e).__name__}"


def verify_download(path: Path, info: Dict[str, Any],
                    pubkey_pem: Optional[bytes] = None) -> Dict[str, Any]:
    """回傳 {"ok": 可以自動安裝, "signed": 有官方簽章, "reason": 說明}。"""
    path = Path(path)
    if not path.is_file():
        return {"ok": False, "signed": False, "reason": "找不到下載的安裝檔"}
    size = path.stat().st_size
    if info.get("asset_size") and size != int(info["asset_size"]):
        return {"ok": False, "signed": False, "reason": "下載的檔案大小不對（可能沒下載完整）"}
    digest = sha256_file(path)
    if info.get("asset_sha256") and digest != info["asset_sha256"]:
        return {"ok": False, "signed": False, "reason": "檔案內容和 GitHub 上記錄的不一樣"}
    sig_file = path.with_name(path.name + SIG_SUFFIX)
    if not sig_file.is_file():
        return {"ok": False, "signed": False,
                "reason": "這個版本沒有官方簽章，為了安全不會自動安裝，請到網站手動下載"}
    try:
        sig_doc = json.loads(sig_file.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "signed": False, "reason": "簽章檔讀不出來"}
    ok, msg = verify_signature(sig_doc, pubkey_pem)
    if not ok:
        return {"ok": False, "signed": False, "reason": msg}
    payload = sig_doc.get("payload") or {}
    if payload.get("sha256") != digest or int(payload.get("size") or -1) != size:
        return {"ok": False, "signed": True, "reason": "簽章對應的不是這個檔案"}
    if str(payload.get("version") or "") != info["version"] or payload.get("file") != ASSET_NAME:
        return {"ok": False, "signed": True, "reason": "簽章上的版本號不符"}
    return {"ok": True, "signed": True, "reason": "大小、雜湊與官方簽章都正確", "sha256": digest}


def sign_file(path: Path, version: str, private_key_pem: bytes) -> Dict[str, Any]:
    """發版用：產生 `Syntra_Setup.exe.sig.json` 的內容。"""
    from cryptography.hazmat.primitives import serialization
    path = Path(path)
    payload = {"file": path.name, "version": version, "sha256": sha256_file(path), "size": path.stat().st_size,
               "signed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    priv = serialization.load_pem_private_key(private_key_pem, password=None)
    return {"payload": payload, "ed25519": priv.sign(raw).hex(), "scheme": "Ed25519"}


# ───────────────────────── 檢查＋下載（背景） ─────────────────────────

def check_and_download(force: bool = False, download_allowed: Optional[bool] = None,
                       should_pause: Optional[Callable[[], bool]] = None,
                       should_stop: Optional[Callable[[], bool]] = None,
                       progress: Optional[Callable[[int, int], None]] = None,
                       fetcher: Callable[..., Any] = fetch_latest,
                       downloader: Callable[..., Path] = download) -> Dict[str, Any]:
    """背景執行緒呼叫。回傳並存下狀態：
    status = latest（已是最新）／available（有新版、還沒下載）／ready（下載驗證完成）／
             manual（有新版但不能自動安裝）／error。"""
    state = load_state()
    now = time.time()
    if not force and now - float(state.get("last_check") or 0) < CHECK_INTERVAL_S and state.get("status") != "available":
        return state
    cur = current_version()
    kind = install_kind()
    try:
        info = fetcher()
    except (urllib.error.URLError, OSError, ValueError) as e:
        state.update(status="error", error=f"連不上 GitHub：{e}", last_check=now)
        save_state(state)
        return state
    state["last_check"] = now
    state["current"] = cur
    if not info or not is_newer(info["version"], cur):
        state.update(status="latest", info=info, error="")
        save_state(state)
        return state
    state["info"] = info
    if kind != "installed":
        state.update(status="manual", error="", reason="你是用原始碼執行的 Syntra，請用 git pull 更新")
        save_state(state)
        return state
    if download_allowed is None:
        download_allowed = auto_download_enabled()
    if not download_allowed:
        state.update(status="available", error="")
        save_state(state)
        return state
    try:
        path = downloader(info, should_pause=should_pause, should_stop=should_stop, progress=progress)
    except InterruptedError:
        state.update(status="available", error="")
        save_state(state)
        return state
    except Exception as e:
        state.update(status="error", error=f"下載失敗：{e}")
        save_state(state)
        return state
    res = verify_download(path, info)
    if res["ok"]:
        state.update(status="ready", file=str(path), error="", reason=res["reason"])
    else:
        state.update(status="manual", file="", error="", reason=res["reason"])
        try:
            path.unlink()
        except OSError:
            pass
    save_state(state)
    return state


# ───────────────────────── 安裝（交給獨立腳本） ─────────────────────────

_APPLY_PS1 = r'''
param([int]$WaitPid, [string]$Setup, [string]$InstallDir, [string]$NewVersion, [string]$OldVersion,
      [string]$Backup, [string]$ResultFile)
$ErrorActionPreference = "Continue"
function Write-Result($ok, $msg) {
    $o = @{ ok = $ok; message = $msg; new_version = $NewVersion; old_version = $OldVersion;
            finished = (Get-Date).ToString("s"); shown = $false }
    ($o | ConvertTo-Json) | Set-Content -Path $ResultFile -Encoding UTF8
}
# 1. 等 Syntra 存好資料、自己結束（最多 90 秒）
try { $p = Get-Process -Id $WaitPid -ErrorAction Stop; $null = $p.WaitForExit(90000) } catch {}
if (Get-Process -Id $WaitPid -ErrorAction SilentlyContinue) {
    Write-Result $false "Syntra 沒有正常結束，這次先不更新"
    exit 2
}
# 2. 備份目前的程式（data、user_profile 是使用者資料，不動也不用備份）
$null = New-Item -ItemType Directory -Force -Path $Backup
robocopy "$InstallDir" "$Backup" /MIR /XD data user_profile /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Result $false "備份失敗，這次先不更新"; Start-Process -FilePath (Join-Path $InstallDir "Syntra.exe") -WorkingDirectory $InstallDir; exit 3 }
$cfg = Join-Path $InstallDir "data\install_config.json"
$cfgBak = Join-Path $Backup "install_config.json.keep"
if (Test-Path $cfg) { Copy-Item $cfg $cfgBak -Force }
# 3. 靜默安裝到同一個資料夾
$proc = Start-Process -FilePath $Setup -ArgumentList @("/S", "/D=$InstallDir") -Wait -PassThru
$verFile = Join-Path $InstallDir "VERSION"
$got = ""
if (Test-Path $verFile) { $got = (Get-Content $verFile -Raw).Trim() }
if (Test-Path $cfgBak) { Copy-Item $cfgBak $cfg -Force }
if ($proc.ExitCode -eq 0 -and $got -eq $NewVersion) {
    Write-Result $true "已更新到 $NewVersion"
} else {
    # 4. 失敗就還原備份
    robocopy "$Backup" "$InstallDir" /MIR /XD data user_profile /XF install_config.json.keep /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    Write-Result $false "安裝沒有成功（代碼 $($proc.ExitCode)），已還原到 $OldVersion"
}
# 5. 重新打開 Syntra
Start-Process -FilePath (Join-Path $InstallDir "Syntra.exe") -WorkingDirectory $InstallDir
'''


def result_path() -> Path:
    return updates_dir() / "last_result.json"


def prepare_apply(state: Optional[Dict[str, Any]] = None, wait_pid: Optional[int] = None,
                  base: Optional[Path] = None) -> Dict[str, Any]:
    """重新驗證一次，寫好腳本，回傳要執行的指令（還沒執行）。"""
    state = state or load_state()
    info = state.get("info") or {}
    path = Path(state.get("file") or "")
    if state.get("status") != "ready" or not path.is_file():
        return {"ok": False, "reason": "新版本還沒下載好"}
    res = verify_download(path, info)               # 安裝前再驗一次（檔案放著的期間可能被改）
    if not res["ok"]:
        return {"ok": False, "reason": res["reason"]}
    b = Path(base or app_dir())
    if install_kind(b) != "installed":
        return {"ok": False, "reason": "不是安裝版，不能自動安裝"}
    script = updates_dir() / "apply_update.ps1"
    script.write_text(_APPLY_PS1, encoding="utf-8-sig")
    old = current_version(b)
    safe_old = re.sub(r"[^\w.-]", "_", old)
    backup = updates_dir() / f"backup_{safe_old}"
    try:
        result_path().unlink()
    except OSError:
        pass
    cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
           "-WindowStyle", "Hidden", "-File", str(script),
           "-WaitPid", str(wait_pid or os.getpid()), "-Setup", str(path), "-InstallDir", str(b),
           "-NewVersion", info["version"], "-OldVersion", old, "-Backup", str(backup),
           "-ResultFile", str(result_path())]
    return {"ok": True, "cmd": cmd, "version": info["version"]}


def launch_apply(cmd):
    """用獨立的行程執行（Syntra 結束後它還會繼續跑）。回傳行程，Syntra 沒能結束時可以把它收掉。"""
    flags = 0x00000008 | 0x00000200 | 0x08000000     # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW
    return subprocess.Popen(cmd, creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def pop_result() -> Optional[Dict[str, Any]]:
    """開機時呼叫：上次更新的結果（只回傳一次）。"""
    p = result_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    if data.get("shown"):
        return None
    data["shown"] = True
    try:
        safe_io.write_text(p, json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    if data.get("ok"):
        st = load_state()
        st.update(status="latest", file="")
        save_state(st)
    return data


def skip_version(version: str) -> None:
    set_pref(KEY_SKIP, version)


def skipped_version() -> str:
    return str(get_pref(KEY_SKIP, "") or "")


class BackgroundUpdater:
    """在背景執行緒跑 check_and_download；介面只要讀 state 與接 on_change。"""

    def __init__(self, on_change: Optional[Callable[[Dict[str, Any]], None]] = None,
                 should_pause: Optional[Callable[[], bool]] = None):
        self.on_change = on_change
        self.should_pause = should_pause
        self._busy = threading.Lock()
        self._stop = False
        self.progress = (0, 0)

    def stop(self) -> None:
        self._stop = True

    def run_async(self, force: bool = False, download_allowed: Optional[bool] = None) -> bool:
        if not self._busy.acquire(blocking=False):
            return False

        def work():
            try:
                if sys.platform == "win32":
                    try:                                         # 低優先順序，不搶前景
                        import ctypes
                        ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), -2)
                    except Exception:
                        pass
                st = check_and_download(force=force, download_allowed=download_allowed,
                                        should_pause=self.should_pause, should_stop=lambda: self._stop,
                                        progress=lambda d, t: setattr(self, "progress", (d, t)))
            except Exception as e:
                st = dict(load_state(), status="error", error=str(e))
            finally:
                self._busy.release()
            if self.on_change and not self._stop:
                self.on_change(st)
        threading.Thread(target=work, name="Syntra-Updater", daemon=True).start()
        return True
