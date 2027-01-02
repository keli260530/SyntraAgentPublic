# -*- coding: utf-8 -*-
"""管好 Syntra 叫起來的本機模型，不要把記憶體吃滿。

- 用完一分鐘沒再用、電腦要睡眠、關閉 Syntra、開始玩遊戲或電腦吃緊時，把用過的移出記憶體。
  （模型留在顯示卡裡就進入睡眠，喚醒時顯示卡要把好幾 GB 搬回來，容易卡住。）
- 要換另一個本機模型、記憶體放不下兩個時，先等前一個用完並釋放，再載入新的。
- 連續失敗時不會把使用者裝的模型一個個全載入（有人裝了十幾個，會直接把記憶體塞爆）。

Ollama 用完模型後預設還會留在記憶體約 5 分鐘，剛好這時開遊戲就會又卡又吃滿記憶體。
只釋放「Syntra 自己叫起來的」：使用者在別的程式已經載入的模型不碰；正在回答時也不碰。
其他本機服務（LM Studio、llama.cpp）沒有共通的釋放指令，維持它們自己的規則。
"""
from __future__ import annotations

import collections
import contextlib
import re
import threading
import time
from typing import Dict, List, Tuple

from . import local_model_profile as _lmp

IDLE_RELEASE = 60.0           # 用完多久就釋放；太短的話連續問問題每次都要重新載入
_FORGET_AFTER = 3600.0       # 一小時沒再用：服務自己早就釋放了
_lock = threading.Lock()
_used: Dict[Tuple[str, str], float] = {}     # (服務網址, 模型) → 最後使用時間
_busy: "collections.Counter[Tuple[str, str]]" = collections.Counter()
_failed: Dict[Tuple[str, str], Tuple[float, bool]] = {}      # 剛失敗的本機模型 → (時間, 是不是記憶體不足)
TRY_AT_MOST, TRY_WINDOW = 2, 180.0
_NO_MEMORY = re.compile(r"memory|記憶體|\boom\b|insufficient|cannot allocate", re.I)


def _loaded(root: str) -> List[str]:
    data = _lmp._get_json(f"{root}/api/ps", 1.0) or {}
    return [str(n) for m in data.get("models") or [] for n in {m.get("name"), m.get("model")} if n]


def _same(model: str, names: List[str]) -> bool:
    return model in names or f"{model}:latest" in names


def note_used(base_url: str, model: str) -> None:
    """要用本機模型之前呼叫。已經被別的程式載入的不記，之後也就不會去釋放它。（會連線，請在背景執行緒呼叫）"""
    from .api_manager import is_local_endpoint
    if not model or not is_local_endpoint(base_url):
        return
    key = (_lmp._ollama_root(base_url), model)
    with _lock:
        mine = time.time() - _used.get(key, 0.0) < _FORGET_AFTER
    if mine or not _same(model, _loaded(key[0])):
        with _lock:
            _used[key] = time.time()


def _size(key: Tuple[str, str]) -> int:
    return int(_lmp.model_profile(key[0], key[1]).get("size") or 0)


def may_try(base_url: str, model: str) -> str:
    """自動換模型時，可不可以再載入這個本機模型。可以回空字串，不行回原因。（第一次會連線查大小）"""
    from .api_manager import is_local_endpoint
    if not is_local_endpoint(base_url):
        return ""
    key = (_lmp._ollama_root(base_url), model)
    with _lock:
        recent = {k: v for k, v in _failed.items() if time.time() - v[0] < TRY_WINDOW}
    if not recent or key in recent:         # 剛試過的再試一次不會多載入
        return ""
    if len(recent) >= TRY_AT_MOST:
        return "本機模型剛才連續失敗，不再載入其他的，避免吃滿記憶體"
    mine = _size(key)
    if any(mem and mine and mine >= (_size(k) or mine + 1) for k, (_t, mem) in recent.items()):
        return "剛才記憶體不足，不再載入更大的本機模型"
    return ""


def note_result(base_url: str, model: str, ok: bool, error: str = "") -> None:
    from .api_manager import is_local_endpoint
    if not is_local_endpoint(base_url):
        return
    with _lock:
        if ok:
            _failed.clear()
        else:
            _failed[(_lmp._ollama_root(base_url), model)] = (time.time(), bool(_NO_MEMORY.search(error or "")))


def _has_room(key: Tuple[str, str], others: List[Tuple[str, str]]) -> bool:
    """目前的記憶體放得下再多一個嗎？要留 30% 給使用者。others：正在用、可能還沒載入完的。"""
    size = _size(key)
    if not size:
        return False
    try:
        import psutil
        vm = psutil.virtual_memory()
        return vm.available - 1.2 * (size + sum(_size(k) for k in others)) > vm.total * 0.3
    except Exception:
        return False


def _make_room(key: Tuple[str, str]) -> None:
    with _lock:
        others = [k for k in _used if k != key and not _busy[k]]
    if not others or _same(key[1], _loaded(key[0])) or _has_room(key, []):
        return
    for root, model in others:
        if _same(model, _loaded(root)):
            _lmp._post_json(f"{root}/api/generate", {"model": model, "keep_alive": 0}, 10.0)
        with _lock:
            _used.pop((root, model), None)


@contextlib.asynccontextmanager
async def using(base_url: str, model: str):
    """包住一次模型呼叫；雲端模型完全不多做事。"""
    from .api_manager import is_local_endpoint
    if not is_local_endpoint(base_url):
        yield
        return
    import asyncio
    key = (_lmp._ollama_root(base_url), model)
    while True:             # 另一個本機模型還在回答、又放不下兩個：等它答完（同一個模型可以同時用）
        with _lock:
            others = [k for k in _busy if k != key and _busy[k] > 0]
            if not others:
                _busy[key] += 1
                break
        if await asyncio.to_thread(_has_room, key, others):
            with _lock:
                _busy[key] += 1
            break
        await asyncio.sleep(0.25)
    try:
        await asyncio.to_thread(_make_room, key)
        await asyncio.to_thread(note_used, base_url, model)
        yield
    finally:
        with _lock:
            _busy[key] -= 1
            if _busy[key] <= 0:
                del _busy[key]
            if key in _used:
                _used[key] = time.time()        # 從「用完」開始算閒置，不是從開始用


def has_work() -> bool:
    return bool(_used) and not _busy


def is_idle() -> bool:
    """用過的本機模型已經閒置夠久，可以釋放了。"""
    with _lock:
        return bool(_used) and not _busy and time.time() - max(_used.values()) >= IDLE_RELEASE


def release_now(wait: float = 1.5) -> None:
    """電腦要睡眠或 Syntra 要關閉：馬上釋放，就算正在回答也一樣；最多等 wait 秒，不拖住睡眠或關閉。"""
    with _lock:
        todo = list(_used)
        _used.clear()
    ts = [threading.Thread(target=_lmp._post_json, daemon=True,
                           args=(f"{root}/api/generate", {"model": model, "keep_alive": 0}, wait)) for root, model in todo]
    for t in ts:
        t.start()
    end = time.monotonic() + wait
    for t in ts:
        t.join(max(0.0, end - time.monotonic()))


def release_all() -> List[str]:
    """釋放 Syntra 叫起來的模型，回傳釋放了哪些。（會連線，請在背景執行緒呼叫）"""
    with _lock:
        if _busy:
            return []
        now = time.time()
        todo = [k for k, t in _used.items() if now - t < _FORGET_AFTER]
        _used.clear()
    done = []
    for root, model in todo:
        if _same(model, _loaded(root)) and _lmp._post_json(f"{root}/api/generate", {"model": model, "keep_alive": 0}, 10.0):
            done.append(model)
    return done
