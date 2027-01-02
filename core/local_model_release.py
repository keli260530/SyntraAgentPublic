# -*- coding: utf-8 -*-
"""開始玩遊戲時，把 Syntra 用過的本機模型移出記憶體。

Ollama 用完模型後預設還會留在記憶體約 5 分鐘，剛好這時開遊戲就會又卡又吃滿記憶體。
只釋放「Syntra 自己叫起來的」：使用者在別的程式已經載入的模型不碰；正在回答時也不碰。
其他本機服務（LM Studio、llama.cpp）沒有共通的釋放指令，維持它們自己的規則。
"""
from __future__ import annotations

import contextlib
import threading
import time
from typing import Dict, List, Tuple

from . import local_model_profile as _lmp

_FORGET_AFTER = 3600.0       # 一小時沒再用：服務自己早就釋放了
_lock = threading.Lock()
_used: Dict[Tuple[str, str], float] = {}     # (服務網址, 模型) → 最後使用時間
_busy = 0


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


@contextlib.asynccontextmanager
async def using(base_url: str, model: str):
    """包住一次模型呼叫；雲端模型完全不多做事。"""
    global _busy
    from .api_manager import is_local_endpoint
    if not is_local_endpoint(base_url):
        yield
        return
    import asyncio
    with _lock:
        _busy += 1
    try:
        await asyncio.to_thread(note_used, base_url, model)
        yield
    finally:
        with _lock:
            _busy -= 1


def has_work() -> bool:
    return bool(_used) and not _busy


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
