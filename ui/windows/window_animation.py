"""Window opacity animation helpers (Win32 WS_EX_LAYERED fade).

WebView2 windows do not play the native DWM minimize/restore animation when
they are frameless, so the main window fades through layered alpha while the
frontend plays a matching scale/fade for the content.
"""

import time

from ui.windows import win32


def _ease(t: float, kind: str) -> float:
    t = max(0.0, min(1.0, t))
    if kind == "in":
        return t * t
    if kind == "in_out":
        return t * t * (3.0 - 2.0 * t)
    return 1.0 - (1.0 - t) ** 3


def fade_window_alpha(hwnd, start_alpha: int, end_alpha: int,
                      duration_ms: int = 160, easing: str = "out",
                      cancelled=None, clock=time.perf_counter,
                      sleep=time.sleep) -> bool:
    """Fade a top-level window from start_alpha to end_alpha.

    Returns True when the target alpha was reached; False when the window is
    invalid, Win32 calls fail, or `cancelled()` requests interruption (in which
    case the layered state is left untouched for the replacement animation).
    """
    if not hwnd:
        return False
    if not win32.set_window_alpha(hwnd, start_alpha):
        return False
    duration_s = max(0.0, float(duration_ms) / 1000.0)
    if duration_s <= 0:
        return bool(win32.set_window_alpha(hwnd, end_alpha))

    start = max(0, min(255, int(start_alpha)))
    end = max(0, min(255, int(end_alpha)))
    last = start
    t0 = clock()
    while True:
        if cancelled is not None and cancelled():
            return False
        elapsed = clock() - t0
        t = min(1.0, elapsed / duration_s)
        alpha = int(round(start + (end - start) * _ease(t, easing)))
        alpha = max(0, min(255, alpha))
        if alpha != last:
            if not win32.set_window_alpha(hwnd, alpha):
                return False
            last = alpha
        if t >= 1.0:
            break
        sleep(0.008)
    if last != end:
        if not win32.set_window_alpha(hwnd, end):
            return False
    return True
