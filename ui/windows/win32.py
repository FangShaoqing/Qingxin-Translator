"""
Win32 helper boundary for the UI shell.

All ctypes.windll.user32 access goes through this adapter module so Api and
controllers contain no direct Win32 DLL calls.
"""

import ctypes
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

LRESULT = ctypes.c_ssize_t

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_MINIMIZEBOX = 0x00020000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
LWA_ALPHA = 0x00000002
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
_SWP_FRAME_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED


def get_native_hwnd(window) -> int:
    """Return the Win32 HWND exposed by a pywebview window, or 0."""
    try:
        native = getattr(window, 'native', None)
        if native is None:
            return 0
        handle = getattr(native, 'Handle', None)
        if handle is None:
            return 0
        try:
            return int(handle.ToInt64())
        except Exception:
            return int(handle)
    except Exception:
        return 0


def set_tool_window(hwnd, no_activate: bool = False) -> bool:
    """Exclude a window from the taskbar / Alt-Tab while keeping it usable.

    pywebview's WinForms windows carry WS_EX_APPWINDOW by default, which forces
    taskbar buttons even for off-screen helper windows. Clearing it and adding
    WS_EX_TOOLWINDOW (plus SWP_FRAMECHANGED so the shell refreshes immediately)
    keeps those helper windows out of the taskbar and Alt-Tab list.
    """
    if not hwnd:
        return False
    try:
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        new_style = (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        if no_activate:
            new_style |= WS_EX_NOACTIVATE
        if new_style != style:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, _SWP_FRAME_FLAGS)
        return True
    except Exception:
        return False


def ensure_minimize_box(hwnd) -> bool:
    """Enable the standard taskbar minimize/restore toggle for a frameless window.

    Borderless WinForms forms omit WS_MINIMIZEBOX, so Explorer treats their
    taskbar button as non-minimizable and clicking the active button does
    nothing. Restoring the style bit keeps the custom frameless look while
    restoring native taskbar behavior (and the SC_MINIMIZE/SC_RESTORE path).
    """
    if not hwnd:
        return False
    try:
        style = user32.GetWindowLongW(hwnd, GWL_STYLE)
        new_style = style | WS_MINIMIZEBOX
        if new_style != style:
            user32.SetWindowLongW(hwnd, GWL_STYLE, new_style)
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, _SWP_FRAME_FLAGS)
        return True
    except Exception:
        return False


def set_window_alpha(hwnd, alpha: int) -> bool:
    """Set whole-window opacity (0-255), enabling WS_EX_LAYERED on demand."""
    if not hwnd:
        return False
    try:
        value = max(0, min(255, int(alpha)))
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if not (ex_style & WS_EX_LAYERED):
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style | WS_EX_LAYERED)
        return bool(user32.SetLayeredWindowAttributes(hwnd, 0, value, LWA_ALPHA))
    except Exception:
        return False


def clear_window_alpha(hwnd) -> bool:
    """Restore a non-layered opaque window after an alpha animation."""
    if not hwnd:
        return False
    try:
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex_style & WS_EX_LAYERED:
            user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style & ~WS_EX_LAYERED)
            user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, _SWP_FRAME_FLAGS)
        return True
    except Exception:
        return False


def set_round_corners(hwnd) -> bool:
    """Request DWM native rounded corners for a top-level window (Win11+).

    Combined with pywebview shadow=False, the window's rounded corners are
    genuinely transparent (backdrop + DWM shadow show through, no dark frame
    triangles), regardless of whether the desktop/app behind is light or dark.
    """
    if not hwnd:
        return False
    try:
        dwmapi = ctypes.WinDLL('dwmapi')
        fn = dwmapi.DwmSetWindowAttribute
        fn.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        fn.restype = ctypes.c_long
        pref = ctypes.c_int(DWMWCP_ROUND)
        hr = fn(int(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE,
                ctypes.byref(pref), ctypes.sizeof(pref))
        return hr == 0
    except Exception:
        return False


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG), ("top", wintypes.LONG),
        ("right", wintypes.LONG), ("bottom", wintypes.LONG),
    ]


def get_cursor_pos() -> tuple:
    pt = POINT()
    try:
        user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)
    except Exception:
        return 0, 0


def get_screen_size() -> tuple:
    try:
        return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080


def post_message(hwnd, msg, wparam, lparam) -> bool:
    try:
        return bool(user32.PostMessageW(hwnd, msg, wparam, lparam))
    except Exception:
        return False


def find_window_by_title(title: str):
    try:
        return user32.FindWindowW(None, title)
    except Exception:
        return 0


def find_window_containing(title: str):
    try:
        return user32.FindWindowW(None, title)
    except Exception:
        return 0


def is_window_visible(hwnd) -> bool:
    try:
        return bool(hwnd and user32.IsWindowVisible(hwnd))
    except Exception:
        return False


def move_window(hwnd, x: int, y: int, w: int, h: int) -> bool:
    try:
        return bool(user32.MoveWindow(hwnd, x, y, w, h, True))
    except Exception:
        return False


def get_window_rect(hwnd):
    rect = RECT()
    try:
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        return rect
    except Exception:
        return None
