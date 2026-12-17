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

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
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
