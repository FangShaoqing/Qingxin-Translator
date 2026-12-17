"""Tests for dragging a pinned selection bubble via Win32 coordinates."""

import ui.windows.bubble_window as bubble_mod
from ui.windows.bubble_window import BubbleWindowMixin


class FakeController:
    def __init__(self, owner):
        self.owner = owner
        self.pinned = False
        self.scheduled = []

    def cancel(self):
        self.owner._bubble_timer = None

    def schedule(self, delay):
        self.owner._bubble_timer = object()
        self.scheduled.append(delay)
        return self.owner._bubble_timer


class FakeHandle:
    def ToInt64(self):
        return 1234


class FakeNative:
    Handle = FakeHandle()


class FakeWindow:
    native = FakeNative()


class FakeWin32:
    def __init__(self, cursor=(100, 100), rect=(200, 300, 400, 400),
                 virtual=(0, 0, 1920, 1080)):
        self.cursor = list(cursor)
        self.rect = list(rect)
        self.virtual = list(virtual)
        self.moves = []
        self.sizes = []
        self.is_window = True

    def GetCursorPos(self, ptr):
        ptr._obj.x, ptr._obj.y = self.cursor
        return 1

    def GetWindowRect(self, hwnd, ptr):
        r = ptr._obj
        r.left, r.top, r.right, r.bottom = self.rect
        return 1

    def SetWindowPos(self, hwnd, insert_after, x, y, cx, cy, flags):
        self.moves.append((hwnd, x, y, flags))
        self.sizes.append((cx, cy))
        w = cx or (self.rect[2] - self.rect[0])
        h = cy or (self.rect[3] - self.rect[1])
        self.rect = [x, y, x + w, y + h]
        return 1

    def GetSystemMetrics(self, index):
        mapping = {
            76: self.virtual[0], 77: self.virtual[1],
            78: self.virtual[2], 79: self.virtual[3],
            0: self.virtual[2], 1: self.virtual[3],
        }
        return mapping.get(index, 0)

    def IsWindow(self, hwnd):
        return self.is_window


class DummyBubble(BubbleWindowMixin):
    def __init__(self):
        self._bubble_visible = True
        self._bubble_pinned = False
        self._bubble_speaking = False
        self._bubble_hovered = False
        self._bubble_timer = None
        self._bubble_drag_state = None
        self._bubble_window = FakeWindow()
        self._bubble_controller = FakeController(self)

    def _safe_js(self, code):
        pass

    def _win32_hide_bubble(self):
        return True



def test_drag_requires_pin_and_moves_by_cursor_delta(monkeypatch):
    fake = FakeWin32()
    monkeypatch.setattr(bubble_mod, "win32_user32", fake)
    b = DummyBubble()

    assert b.bubble_drag_start()["success"] is False
    b.bubble_set_pinned(True)
    assert b.bubble_drag_start()["success"] is True

    fake.cursor = [150, 130]
    out = b.bubble_drag_move()
    assert out["success"] is True
    assert (out["x"], out["y"]) == (250, 330)
    hwnd, x, y, flags = fake.moves[-1]
    assert (hwnd, x, y) == (1234, 250, 330)
    assert flags == (0x0001 | 0x0004 | 0x0010)  # NOSIZE | NOZORDER | NOACTIVATE

    ended = b.bubble_drag_end()
    assert ended == {"success": True, "x": 250, "y": 330}
    assert b._bubble_drag_state is None
    assert b.bubble_drag_move()["success"] is False


def test_drag_clamps_to_virtual_screen(monkeypatch):
    fake = FakeWin32(rect=(200, 300, 400, 400))
    monkeypatch.setattr(bubble_mod, "win32_user32", fake)
    b = DummyBubble()
    b.bubble_set_pinned(True)
    assert b.bubble_drag_start()["success"] is True

    fake.cursor = [5000, -5000]
    out = b.bubble_drag_move()
    assert out["success"] is True
    assert out["x"] == 1720  # 1920 - 200
    assert out["y"] == 0
    b.bubble_drag_end()


def test_unpin_and_hide_clear_drag_state(monkeypatch):
    fake = FakeWin32()
    monkeypatch.setattr(bubble_mod, "win32_user32", fake)
    b = DummyBubble()
    b.bubble_set_pinned(True)
    assert b.bubble_drag_start()["success"] is True
    b.bubble_set_pinned(False)
    assert b._bubble_drag_state is None
    assert b.bubble_drag_move()["success"] is False

    b.bubble_set_pinned(True)
    assert b.bubble_drag_start()["success"] is True
    b.hide_bubble()
    assert b._bubble_drag_state is None


def test_drag_start_fails_without_window(monkeypatch):
    fake = FakeWin32()
    monkeypatch.setattr(bubble_mod, "win32_user32", fake)
    b = DummyBubble()
    b.bubble_set_pinned(True)
    b._find_bubble_hwnd = lambda: 0
    out = b.bubble_drag_start()
    assert out["success"] is False
    assert b._bubble_drag_state is None


def test_drag_rescales_bubble_across_different_dpi_monitors(monkeypatch):
    fake = FakeWin32(cursor=(300, 350), rect=(200, 300, 356, 422),
                     virtual=(-1000, -500, 5000, 2500))
    monkeypatch.setattr(bubble_mod, "win32_user32", fake)
    b = DummyBubble()
    b._bubble_logical_w = 156
    b._bubble_logical_h = 122
    b._screen_dpi_at = lambda x, y: 192 if x >= 1920 else 96
    b.bubble_set_pinned(True)
    assert b.bubble_drag_start()["success"] is True

    fake.cursor = [2200, 650]
    out = b.bubble_drag_move()
    assert out["success"] is True
    # 156x122 @100% -> 312x244 @200%，光标在窗口内相对位置保持不变
    assert (out["width"], out["height"]) == (312, 244)
    assert (out["x"], out["y"]) == (2000, 550)
    assert fake.sizes[-1] == (312, 244)
    assert fake.moves[-1][3] == (0x0004 | 0x0010)  # NOZORDER | NOACTIVATE，允许改尺寸

    fake.cursor = [500, 400]
    out = b.bubble_drag_move()
    assert (out["width"], out["height"]) == (156, 122)
    assert (out["x"], out["y"]) == (400, 350)
    assert fake.sizes[-1] == (156, 122)
    assert fake.rect == [400, 350, 556, 472]
    b.bubble_drag_end()


def test_drag_stops_when_window_destroyed(monkeypatch):
    fake = FakeWin32()
    monkeypatch.setattr(bubble_mod, "win32_user32", fake)
    b = DummyBubble()
    b.bubble_set_pinned(True)
    assert b.bubble_drag_start()["success"] is True
    fake.is_window = False
    assert b.bubble_drag_move()["success"] is False
    assert b._bubble_drag_state is None
