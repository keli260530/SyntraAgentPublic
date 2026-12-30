"""即時濾雜訊（只用 numpy，不下載模型、聲音不離開電腦）。

- Denoiser：壓掉持續的底噪（風扇、冷氣、電流聲）。一直追蹤每個頻率最安靜時有多大聲當作雜訊，再從聲音裡扣掉。
- VoiceGate：只放人聲過去。鍵盤、敲桌子、關門這種突然的聲音扣不掉，但聲帶沒有規律振動，所以整塊換成靜音。
- 旁人講話、電視裡的人聲一樣是人聲，這裡分不出來。
"""
from __future__ import annotations

import collections
from typing import Deque, List

RATE = 16000
_N, _HOP = 512, 256                # 32 毫秒一格，每 16 毫秒算一次


def voiced_frames(x, rate: int = RATE, floor: float = 60.0):
    """每 20 毫秒一格：是不是人聲（聲帶規律振動，每秒 80～400 次）。"""
    import numpy as np
    n, hop = int(rate * 0.04), int(rate * 0.02)
    if len(x) < n:
        return np.zeros(0, dtype=bool)
    lo, hi = int(rate / 400), int(rate / 80)
    fr = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
    fr = fr - fr.mean(axis=1, keepdims=True)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    ac = np.fft.irfft(np.abs(np.fft.rfft(fr, 2 * n, axis=1)) ** 2, 2 * n, axis=1)
    norm = n / (n - np.arange(lo, hi))                       # 位移越大重疊越少：補回來
    peak = (ac[:, lo:hi] * norm).max(axis=1) / np.maximum(ac[:, 0], 1.0)
    return (peak > 0.6) & (rms > floor)


class Denoiser:
    """一塊進、一樣長的一塊出（延遲 32 毫秒）。floor：最多壓到原本的幾分之幾。
    實測壓太重（0.1）語音會失真，辨識反而變差；0.35（約降 9 分貝）在輕、中度雜音都比不處理準。"""

    def __init__(self, floor: float = 0.35):
        import numpy as np
        self.np, self.floor = np, floor
        self.win = np.sqrt(np.hanning(_N + 1)[:_N])
        self.inp = np.zeros(0)
        self.tail = np.zeros(_N)
        self.out = np.zeros(_N)
        bins = _N // 2 + 1
        self.smooth = None
        self.mins: Deque = collections.deque(maxlen=8)       # 每段約 0.2 秒的最小值，共約 1.5 秒
        self.cur = np.full(bins, np.inf)
        self.count = 0
        self.loud = 9.0                                      # 這一塊比底噪大幾倍（VoiceGate 用）
        self.prev = np.ones(bins)                            # 上一格的乾淨訊號／雜訊比，讓增益平順、不會有水聲

    def __call__(self, chunk: bytes) -> bytes:
        np = self.np
        x = np.frombuffer(chunk[: len(chunk) // 2 * 2], dtype="<i2").astype(np.float64)
        self.inp = np.concatenate([self.inp, x])
        done: List = []
        loud = 0.0
        while len(self.inp) >= _N:
            spec = np.fft.rfft(self.inp[:_N] * self.win)
            self.inp = self.inp[_HOP:]
            p = spec.real ** 2 + spec.imag ** 2 + 1.0
            self.smooth = p if self.smooth is None else 0.8 * self.smooth + 0.2 * p
            self.cur = np.minimum(self.cur, self.smooth)
            self.count += 1
            if self.count % 12 == 0:
                self.mins.append(self.cur)
                self.cur = self.smooth.copy()
            noise = 1.8 * np.minimum.reduce([self.cur, *self.mins])      # 最小值比平均低，補回來
            loud = max(loud, float(self.smooth[4:128].sum() / noise[4:128].sum()))      # 125～4000 Hz
            post = p / noise
            prio = 0.96 * self.prev + 0.04 * np.maximum(post - 1.0, 0.0)
            gain = np.maximum(prio / (1.0 + prio), self.floor)
            self.prev = gain ** 2 * post
            self.tail += np.fft.irfft(spec * gain, _N) * self.win
            done.append(self.tail[:_HOP].copy())
            self.tail = np.concatenate([self.tail[_HOP:], np.zeros(_HOP)])
        if done:
            self.loud = loud
        self.out = np.concatenate([self.out, *done])
        y, self.out = self.out[: len(x)], self.out[len(x):]
        return np.clip(np.rint(y), -32768, 32767).astype("<i2").tobytes()


class VoiceGate:
    """有人聲才放行，其餘換成靜音。開口前 0.4 秒會補送、停頓 0.8 秒內不關，字頭字尾不會被切掉。"""

    def __init__(self, hold_s: float = 0.8, need_frames: int = 2):
        self.hold, self.need = hold_s, need_frames
        self.held: Deque[bytes] = collections.deque(maxlen=4)
        self.open_until = 0.0
        self.last = b""

    def is_voice(self, chunk: bytes) -> bool:
        import numpy as np
        both = self.last + chunk                             # 帶上一塊的尾巴，跨兩塊的短音也抓得到
        self.last = chunk[-640:]
        x = np.frombuffer(both[: len(both) // 2 * 2], dtype="<i2").astype(np.float32)
        return int(voiced_frames(x).sum()) >= self.need

    def __call__(self, chunk: bytes, now: float, loud: float = 9.0) -> List[bytes]:
        """loud：這一塊比底噪大幾倍（Denoiser.loud）；跟底噪差不多大的一定不是在講話。"""
        opened = now < self.open_until
        if self.is_voice(chunk) and loud > 1.6:
            self.open_until = now + self.hold
            out = [chunk] if opened else list(self.held) + [chunk]
            self.held.clear()
            return out
        if opened:
            return [chunk]
        self.held.append(chunk)
        return [bytes(len(chunk))]
