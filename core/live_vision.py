"""動作後即時畫面：代理每做完一個畫面動作（點擊、打字、按鍵、捲動、拖曳、開程式），
就等畫面「穩定下來」的那一刻截圖，直接附在工具結果裡給模型看。

以前的流程：點一下 → 模型再呼叫截圖工具 → 截圖工具還要另外問一次看圖模型 → 主模型才看到結果
（每一步要問模型三次）。現在：點一下 → 畫面一穩定就截圖 → 主模型下一次就直接看到（每一步問一次）。

- 不固定等幾秒：每 60 毫秒看一次縮小的畫面，連續兩次沒變就算穩定（最少 0.12 秒、最多 2 秒；開程式最多 4 秒）。
  一直在動（影片、轉圈圈）就等到上限，並告訴模型「畫面還在變」。
- 順便比對動作前後：幾乎沒變就明講「這一下可能沒點到」，模型不用猜。
- 隱私：截圖一律經過 SecurityGuard.redact_screenshot（密碼管理器、網銀、錢包等視窗會塗黑）；
  前景就是敏感視窗時整張不送。設定 live_vision=False 可以整個關掉（回到要模型自己呼叫截圖）。
- 只用 Pillow／Windows 內建的擷取（有 WGC 就用 WGC），不加任何套件。
"""
from __future__ import annotations

import asyncio
import ctypes
import time
from typing import Any, Callable, Dict, Optional, Tuple

# 會改變畫面、做完值得馬上看一眼的工具
ACTION_TOOLS = frozenset({
    "click_screen", "type_text", "computer_key", "computer_scroll", "computer_drag",
    "ui_click", "ui_invoke", "ui_type", "type_in_app", "use_app_feature",
    "launch_application", "open_file_in_app",
})
SLOW_TOOLS = frozenset({"launch_application", "open_file_in_app"})   # 開程式要比較久才畫好

PROBE_SIZE = (160, 90)
PIXEL_DELTA = 24            # 灰階差這麼多才算「這個點變了」
STILL_TOL = 0.002           # 兩次之間變的點少於 0.2% 就算沒在動（游標閃爍不算）
NO_CHANGE = 0.0015          # 動作前後變不到 0.15%：大概沒點到
INTERVAL = 0.06


def enabled(brain) -> bool:
    if getattr(brain, "desktop", None) is None:
        return False
    try:
        raw = brain.settings_manager.get_raw()
    except Exception:
        raw = {}
    return bool((raw or {}).get("live_vision", True))


def _mon_count() -> int:
    try:
        return int(ctypes.windll.user32.GetSystemMetrics(80) or 1)
    except Exception:
        return 1


def probe():
    """很快地抓一張縮小的灰階畫面（只拿來比對有沒有變，不會送出去）。失敗回傳 None。"""
    img = None
    try:
        if _mon_count() <= 1:
            from core.wgc_capture import capture_monitor_wgc
            img = capture_monitor_wgc(monitor_index=1, include_cursor=False, timeout=0.6, persistent=True)
    except Exception:
        img = None
    if img is None:
        try:
            from PIL import ImageGrab
            img = ImageGrab.grab(all_screens=True)
        except Exception:
            return None
    try:
        return img.convert("L").resize(PROBE_SIZE)
    except Exception:
        return None


class Baseline:
    """動作前的畫面：一張縮圖，加上「動作前就一直在動」的區域（影片、遊戲、動畫廣告、轉圈圈）。
    之後比對時跳過這些區域，只看動作造成的變化，不然畫面上有影片就永遠等不到「穩定」。"""

    def __init__(self, frame, moving: Optional[bytes] = None):
        self.frame = frame
        self.moving = moving


def _moving_mask(a, b) -> Optional[bytes]:
    if a is None or b is None or a.size != b.size:
        return None
    da, db = a.tobytes(), b.tobytes()
    n = len(da)
    w, h = a.size
    m = bytearray(n)
    for i in range(n):
        if abs(da[i] - db[i]) > PIXEL_DELTA:          # 動的點往四周擴一格（影片邊緣會晃）
            y, x = divmod(i, w)
            for yy in (y - 1, y, y + 1):
                if 0 <= yy < h:
                    for xx in (x - 1, x, x + 1):
                        if 0 <= xx < w:
                            m[yy * w + xx] = 1
    return bytes(m) if any(m) else None


def probe_baseline(gap: float = 0.05, grab=None, sleep=time.sleep) -> Optional[Baseline]:
    """動作前：隔 gap 秒抓兩張，記下本來就在動的區域。"""
    grab = grab or probe
    a = grab()
    if a is None:
        return None
    sleep(gap)
    b = grab()
    return Baseline(b if b is not None else a, _moving_mask(a, b))


def diff(a, b, mask: Optional[bytes] = None) -> float:
    """兩張縮圖有多少比例的點明顯變了（mask 標成 1 的點不算）；不能比回傳 -1。"""
    if isinstance(a, Baseline):
        mask = a.moving if mask is None else mask
        a = a.frame
    if a is None or b is None:
        return -1.0
    try:
        if a.size != b.size:
            return -1.0
        da, db = a.tobytes(), b.tobytes()
        n = len(da)
        if mask is None:
            changed = sum(1 for i in range(0, n, 2) if abs(da[i] - db[i]) > PIXEL_DELTA)
            return changed / max(1, (n + 1) // 2)
        idx = [i for i in range(0, n, 2) if not mask[i]]
        if not idx:
            return 0.0
        changed = sum(1 for i in idx if abs(da[i] - db[i]) > PIXEL_DELTA)
        return changed / len(idx)
    except Exception:
        return -1.0


def wait_settle(before, stop: Callable[[], bool] = lambda: False, min_s: float = 0.12, max_s: float = 2.0,
                interval: float = INTERVAL, still_needed: int = 2, grab=probe,
                sleep=time.sleep, clock=time.monotonic) -> Dict[str, Any]:
    """等到畫面不再變動。回傳 {settled, waited, changed（跟動作前比）, frame（最後一張縮圖）}。"""
    t0 = clock()
    mask = before.moving if isinstance(before, Baseline) else None
    prev, cur, still = None, None, 0
    while True:
        sleep(interval)
        cur = grab()
        el = clock() - t0
        if prev is not None and cur is not None:
            d = diff(prev, cur, mask)                  # 本來就在動的地方（影片等）不算
            still = still + 1 if 0 <= d < STILL_TOL else 0
        prev = cur
        if el >= min_s and still >= still_needed:
            return {"settled": True, "waited": round(el, 2), "changed": diff(before, cur), "frame": cur}
        if el >= max_s or stop():
            return {"settled": False, "waited": round(el, 2), "changed": diff(before, cur), "frame": cur}


def _foreground_sensitive(brain) -> bool:
    try:
        import win32gui
        title = (win32gui.GetWindowText(win32gui.GetForegroundWindow()) or "").lower()
        keys = getattr(brain.security_guard, "SENSITIVE_WINDOW_KEYWORDS", []) or []
        return bool(title) and any(k in title for k in keys)
    except Exception:
        return False


def _shoot(brain) -> Tuple[Optional[str], str, int]:
    """截一張要給模型看的畫面：遮敏感視窗、畫座標格線、標元件編號。回傳 (base64, 編號說明, 遮了幾個視窗)。"""
    desk = brain.desktop
    img, meta = desk.capture_desktop(draw_grid=True)
    legend = ""
    if hasattr(desk, "annotate_image_with_som"):
        try:
            origin = meta.get("origin") or (0, 0)
            img2, legend, _ = desk.annotate_image_with_som(img, 0, (origin[0], origin[1]))
            if img2 is not None:
                img = img2
        except Exception:
            legend = ""
    return desk.image_to_base64(img), legend or "", len(meta.get("redacted_windows") or [])


def describe(tool: str, st: Dict[str, Any]) -> str:
    ch = st.get("changed", -1.0)
    w = st.get("waited", 0)
    if ch is not None and 0 <= ch < NO_CHANGE:
        head = ("⚠️ 動作後畫面幾乎沒有變化：這一下很可能沒有點到／按到（或要等的東西還沒出現）。"
                "請看附圖確認，再決定要換位置、換方式還是稍等。")
    elif not st.get("settled"):
        head = f"畫面有變化，但等了 {w} 秒還在動（可能在載入或播放動畫）；附圖是目前的樣子。"
    else:
        pct = "" if ch is None or ch < 0 else f"約 {max(1, round(ch * 100))}% 改變，"
        head = f"畫面已更新（{pct}{w} 秒後穩定）。"
    return "【動作後即時畫面】" + head + "最新截圖已附上，請直接看它決定下一步，不必再另外截圖。"


async def after_action(brain, tool: str, before, stop: Callable[[], bool] = lambda: False
                       ) -> Tuple[str, Optional[str]]:
    """工具做完後呼叫：等畫面穩定、截圖。回傳 (要接在工具結果後面的說明, 圖片 base64 或 None)。"""
    max_s = 4.0 if tool in SLOW_TOOLS else 2.0
    st = await asyncio.to_thread(wait_settle, before, stop, 0.12, max_s)
    if _foreground_sensitive(brain):
        return ("【動作後即時畫面】前景是敏感視窗（密碼、金融、錢包等），為了保護隱私不附截圖；"
                "需要的話請改讀無障礙結構樹。"), None
    try:
        b64, legend, hidden = await asyncio.wait_for(asyncio.to_thread(_shoot, brain), timeout=4.0)
    except Exception:
        return "", None
    note = describe(tool, st)
    if hidden:
        note += f"（截圖裡已自動遮住 {hidden} 個敏感視窗）"
    if legend:
        note += "\n" + legend
    return note, b64


# ───────── 穩：不為了附圖而換掉這一輪的主模型 ─────────

def model_sees_images(brain, full_id: str) -> bool:
    """這一輪的主模型看不看得懂圖。不知道是哪個模型（還沒問過）就當看得懂（路由會挑看得懂的）。"""
    full_id = str(full_id or "")
    if not full_id or full_id in ("auto", "auto_router", "default"):
        return True
    try:
        router = brain.model_router
        vec = router.inspect_capability_vector(full_id.split(":", 1)[-1], full_id=full_id)
        return float(getattr(vec, "vision", 0.0)) >= 0.5
    except Exception:
        return True


def keep_model(full_id: str) -> None:
    """附了截圖後，下一次還是優先用同一個主模型（失敗照樣換備援，不鎖死）；團隊已分派模型時不插手。"""
    full_id = str(full_id or "")
    if not full_id or full_id in ("auto", "auto_router", "default"):
        return
    try:
        from core.team_roster import SOFT_PREFERRED
        if not SOFT_PREFERRED.get():
            SOFT_PREFERRED.set(full_id)
    except Exception:
        pass


DESCRIBE_TIMEOUT = 20.0


async def describe_for_text_model(brain, b64: str, legend: str, goal: str = "") -> str:
    """主模型看不懂圖：請看圖模型把畫面說清楚，交給主模型判斷（判斷權留在最強的那個）。最多等 20 秒。"""
    prompt = ("請用繁體中文精確描述這張螢幕截圖，給另一個要決定下一步的 AI 看：\n"
              "1. 前景是哪個視窗、目前在什麼狀態\n2. 有沒有彈窗、錯誤訊息、載入中\n"
              "3. 可以操作的重要元件：#編號、文字、中心 (X, Y) 座標\n只描述看到的，不要猜。")
    if goal:
        prompt += f"\n\n使用者的目標：{goal[:300]}"
    if legend:
        prompt += "\n\n" + legend
    try:
        res = await asyncio.wait_for(brain.call_llm(
            messages=[{"role": "system", "content": "你是螢幕畫面描述員。"}, {"role": "user", "content": prompt}],
            model_full_id="auto_router", task_type="vision", image_b64=b64), timeout=DESCRIBE_TIMEOUT)
        text = str((res or {}).get("content") or "").strip()
    except Exception:
        text = ""
    return text
