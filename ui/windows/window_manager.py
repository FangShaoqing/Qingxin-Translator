"""WindowManager: HWND lookup, screen/DPI metrics and cursor helpers."""

from ui.windows import win32


class WindowManager:
    """Shared desktop metrics and HWND helpers used by window controllers."""

    @staticmethod
    def screen_dpi_at(x: int, y: int) -> int:
        """Return monitor DPI at screen coordinate (physical pixels)."""
        try:
            import ctypes
            from ctypes import wintypes
            u32 = win32.user32
            pt = win32.POINT(int(x), int(y))
            mon = u32.MonitorFromPoint(pt, 2)
            shcore = ctypes.WinDLL("shcore")
            dx, dy = wintypes.UINT(), wintypes.UINT()
            if shcore.GetDpiForMonitor(mon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                return int(dx.value)
        except Exception:
            pass
        return 96

    @staticmethod
    def cursor_pos() -> tuple:
        return win32.get_cursor_pos()

    @staticmethod
    def screen_size() -> tuple:
        return win32.get_screen_size()

    @staticmethod
    def find_window(title: str):
        return win32.find_window_by_title(title)

    @staticmethod
    def find_window_containing(title: str):
        try:
            import ctypes
            found = [0]
            WNDENUMPROC = ctypes.WINFUNCTYPE(
                ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

            def cb(hwnd_l, _):
                length = win32.user32.GetWindowTextLengthW(hwnd_l)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    win32.user32.GetWindowTextW(hwnd_l, buf, length + 1)
                    if title in buf.value:
                        found[0] = hwnd_l
                return True

            win32.user32.EnumWindows(WNDENUMPROC(cb), 0)
            return found[0]
        except Exception:
            return 0

    @staticmethod
    def post_message(hwnd, msg, wparam, lparam) -> bool:
        return win32.post_message(hwnd, msg, wparam, lparam)

    @staticmethod
    def is_visible(hwnd) -> bool:
        return win32.is_window_visible(hwnd)
