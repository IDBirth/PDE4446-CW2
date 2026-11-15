"""Small runtime measurements shared by the tools and the tracker."""

from __future__ import annotations

import time


class FpsMeter:
    """Frames per second, smoothed with an exponential moving average.

    Call ``tick()`` once per processed frame. ``alpha`` sets how quickly the
    reading follows changes (higher = faster, noisier).
    """

    def __init__(self, alpha: float = 0.1) -> None:
        self.alpha = alpha
        self.fps = 0.0
        self._last: float | None = None

    def tick(self, now: float | None = None) -> float:
        """Record one frame and return the smoothed frame rate."""
        now = time.perf_counter() if now is None else now
        if self._last is not None:
            dt = now - self._last
            if dt > 0:
                instant = 1.0 / dt
                self.fps = instant if self.fps == 0.0 else (
                    self.alpha * instant + (1 - self.alpha) * self.fps)
        self._last = now
        return self.fps
