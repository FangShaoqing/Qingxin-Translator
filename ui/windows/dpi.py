"""DPI and monitor geometry helpers shared by window adapters."""


def screen_scale_at(owner, x: int, y: int) -> float:
    """Return the monitor scale factor (dpi / 96) at physical point (x, y)."""
    fn = getattr(owner, "_screen_dpi_at", None)
    if callable(fn):
        try:
            dpi = float(fn(int(x), int(y)))
            if dpi > 0:
                return max(0.5, dpi / 96.0)
        except Exception:
            pass
    return 1.0


def virtual_screen_metrics(user32) -> tuple:
    """Return (vx, vy, width, height) of the virtual desktop in physical px."""
    try:
        vx = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
        vy = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
        vw = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
        vh = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
        if vw > 0 and vh > 0:
            return vx, vy, vw, vh
    except Exception:
        pass
    try:
        return 0, 0, int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
    except Exception:
        return 0, 0, 1920, 1080


def monitor_work_area_at(user32, x: int, y: int):
    """Return (left, top, width, height) of the work area at physical (x, y)."""
    try:
        import ctypes
        from ctypes import wintypes

        class POINT(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD),
                        ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        mon = user32.MonitorFromPoint(POINT(int(x), int(y)), 2)  # MONITOR_DEFAULTTONEAREST
        if mon:
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                w = mi.rcWork
                ww = int(w.right - w.left)
                wh = int(w.bottom - w.top)
                if ww > 0 and wh > 0:
                    return int(w.left), int(w.top), ww, wh
    except Exception:
        pass
    return None


def work_area_at(user32, x: int, y: int) -> tuple:
    """Monitor work area at (x, y), falling back to the virtual desktop bounds."""
    area = monitor_work_area_at(user32, x, y)
    if area is not None:
        return area
    return virtual_screen_metrics(user32)


def clamp_into_area(x: int, y: int, w: int, h: int,
                    area_left: int, area_top: int, area_w: int, area_h: int) -> tuple:
    """Clamp a window rect so it stays inside the given work area when possible."""
    max_x = area_left + max(0, area_w - w)
    max_y = area_top + max(0, area_h - h)
    return max(area_left, min(int(x), max_x)), max(area_top, min(int(y), max_y))
