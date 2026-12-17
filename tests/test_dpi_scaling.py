"""Cross-monitor DPI scaling tests for bubble and auxiliary windows."""

import ui.windows.bubble_window as bubble_mod
import ui.windows.hover_window as hover_mod
import ui.windows.tray_window as tray_mod
from ui.windows.bubble_window import BubbleWindowMixin
from ui.windows.dpi import clamp_into_area, screen_scale_at
from ui.windows.hover_window import HoverWindowMixin
from ui.windows.tray_window import TrayWindowMixin


class FakeUser32:
    def __init__(self, rect=(-10000, -10000, -9980, -9972),
                 virtual=(0, 0, 5120, 2000)):
        self.rect = list(rect)
        self.virtual = list(virtual)
        self.moves = []
        self.styles = {}

    def GetWindowRect(self, hwnd, ptr):
        r = ptr._obj
        r.left, r.top, r.right, r.bottom = self.rect
        return 1

    def MoveWindow(self, hwnd, x, y, w, h, repaint):
        self.rect = [x, y, x + w, y + h]
        self.moves.append((x, y, w, h))
        return 1

    def ShowWindow(self, hwnd, cmd):
        return 1

    def SetWindowPos(self, hwnd, insert_after, x, y, cx, cy, flags):
        return 1

    def GetWindowLongW(self, hwnd, index):
        return self.styles.get(hwnd, 0)

    def SetWindowLongW(self, hwnd, index, value):
        self.styles[hwnd] = value
        return 0

    def GetSystemMetrics(self, index):
        mapping = {
            76: self.virtual[0], 77: self.virtual[1],
            78: self.virtual[2], 79: self.virtual[3],
            0: self.virtual[2], 1: self.virtual[3],
        }
        return mapping.get(index, 0)


def _dpi_by_x(x):
    return 192 if x >= 1920 else 96


class DummyBubble(BubbleWindowMixin):
    def __init__(self):
        self._bubble_transparent = True
        self._bubble_logical_w = 0
        self._bubble_logical_h = 0
        self._bubble_target = None
        self._bubble_layout_event = type("E", (), {"set": lambda self: None})()

    def _find_bubble_hwnd(self):
        return 1234

    def _screen_dpi_at(self, x, y):
        return _dpi_by_x(x)



class DummyTray(TrayWindowMixin):
    def __init__(self):
        self._tray_menu_logical_size = None
        self._tray_menu_target = None
        self._tray_tooltip_logical_size = None
        self._tray_tooltip_target = None
        self._tray_menu_ready_event = type("E", (), {"set": lambda self: None})()
        self._tooltip_layout_event = type("E", (), {"set": lambda self: None})()

    def _find_tray_menu_hwnd(self):
        return 11

    def _find_tray_tooltip_hwnd(self):
        return 22

    def _screen_dpi_at(self, x, y):
        return _dpi_by_x(x)


class DummyHover(HoverWindowMixin):
    def __init__(self):
        self._hover_btn_logical_size = None
        self._hover_btn_target = None
        self._hover_btn_layout_event = type("E", (), {"set": lambda self: None})()

    def _find_hover_btn_hwnd(self):
        return 33

    def _screen_dpi_at(self, x, y):
        return _dpi_by_x(x)


def test_dpi_helpers_scale_and_clamp():
    class Owner:
        def _screen_dpi_at(self, x, y):
            return _dpi_by_x(x)

    assert screen_scale_at(Owner(), 100, 100) == 1.0
    assert screen_scale_at(Owner(), 2200, 100) == 2.0
    assert screen_scale_at(object(), 2200, 100) == 1.0
    assert clamp_into_area(-50, 5000, 200, 100, 0, 0, 1920, 1080) == (0, 980)
    assert clamp_into_area(1900, -100, 200, 100, 0, 0, 1920, 1080) == (1720, 0)


def test_bubble_resize_and_show_follow_target_monitor_dpi(monkeypatch):
    fake = FakeUser32(rect=(-10000, -10000, -9980, -9940))
    monkeypatch.setattr(bubble_mod, "win32_user32", fake)
    b = DummyBubble()
    b._bubble_target = (2200, 1200)
    b.resize_bubble(200, 100)

    assert (b._bubble_logical_w, b._bubble_logical_h) == (200, 100)
    assert fake.moves[-1] == (-10000, -10000, 400, 200)

    fake.moves.clear()
    b._bubble_target = (2200, 1200)
    assert b._win32_show_bubble(2300, 1300) is True
    assert fake.moves[-1] == (2300, 1300, 400, 200)
    assert b._bubble_target is None


def test_tray_menu_resize_and_show_follow_target_dpi(monkeypatch):
    fake = FakeUser32()
    monkeypatch.setattr(tray_mod, "win32_user32", fake)
    t = DummyTray()
    t._tray_menu_target = (3000, 1000)
    t.resize_tray_menu(210, 400)
    assert t._tray_menu_logical_size == (210, 400)
    assert fake.moves[-1][2:] == (420, 800)

    assert t._win32_show_tray_menu(3000, 1000) is True
    # 200% 下菜单宽度 420、高度 800，向上间距 8*2=16
    assert fake.moves[-1] == (3000, 184, 420, 800)


def test_tray_tooltip_resize_and_show_follow_target_dpi(monkeypatch):
    fake = FakeUser32()
    monkeypatch.setattr(tray_mod, "win32_user32", fake)
    t = DummyTray()
    t._tray_tooltip_target = (3000, 1000)
    t.resize_tray_tooltip(120, 32)
    assert t._tray_tooltip_logical_size == (120, 32)
    assert fake.moves[-1][2:] == (240, 64)

    assert t._win32_show_tray_tooltip(3000, 1000) is True
    # 偏移 48*2=96、42*2=84
    assert fake.moves[-1] == (2904, 852, 240, 64)


def test_hover_btn_resize_and_show_follow_target_dpi(monkeypatch):
    fake = FakeUser32()
    monkeypatch.setattr(hover_mod, "win32_user32", fake)
    h = DummyHover()
    h._hover_btn_target = (3000, 1000)
    h.resize_hover_btn(56, 28)
    assert h._hover_btn_logical_size == (56, 28)
    assert fake.moves[-1][2:] == (112, 56)

    assert h._win32_show_hover_btn(3000, 1000) is True
    assert fake.moves[-1][2:] == (112, 56)
    assert fake.moves[-1][:2] == (3028, 1020)


class _ResizeFakeUser32:
    def __init__(self, rect=(777, 402, 1297, 804)):
        self.rect = list(rect)
        self.set_window_pos_calls = []

    def GetWindowRect(self, hwnd, ptr):
        r = ptr._obj
        r.left, r.top, r.right, r.bottom = self.rect
        return 1

    def SetWindowPos(self, hwnd, insert_after, x, y, cx, cy, flags):
        self.set_window_pos_calls.append((hwnd, x, y, cx, cy, flags))
        self.rect = [x, y, x + cx, y + cy]
        return 1


class _DummyMainWindow:
    def __init__(self):
        self.resize_calls = []
        self.native = type("Native", (), {"Handle": type(
            "H", (), {"ToInt64": lambda self: 4242})()})()

    def resize(self, w, h):
        self.resize_calls.append((w, h))


def test_api_resize_uses_current_win32_position_and_monitor_dpi(monkeypatch):
    import api as api_mod
    from api import Api

    fake = _ResizeFakeUser32((777, 402, 1297, 804))
    monkeypatch.setattr(api_mod, "win32_user32", fake)
    a = Api.__new__(Api)
    a._window = _DummyMainWindow()
    a._main_logical_size = None
    a._screen_dpi_at = lambda x, y: 192 if x >= 1920 else 96

    # 100% 屏：保留 Win32 当前位置，物理尺寸 = 逻辑尺寸
    a.resize(520, 402)
    assert fake.set_window_pos_calls[-1] == (4242, 777, 402, 520, 402, 0x0014)
    assert a._window.resize_calls == []

    # 200% 屏：仍保留当前左上角，物理尺寸翻倍（不依赖 WinForms 缓存 Location）
    fake.rect = [2000, 100, 2520, 502]
    a.resize(520, 402)
    assert fake.set_window_pos_calls[-1] == (4242, 2000, 100, 1040, 804, 0x0014)


def test_api_resize_defers_while_parked_offscreen(monkeypatch):
    import api as api_mod
    from api import Api

    fake = _ResizeFakeUser32((-10000, -10000, -9480, -9598))
    monkeypatch.setattr(api_mod, "win32_user32", fake)
    a = Api.__new__(Api)
    a._window = _DummyMainWindow()
    a._main_logical_size = None
    a._screen_dpi_at = lambda x, y: 192 if x >= 1920 else 96

    a.resize(520, 402)
    assert fake.set_window_pos_calls == []
    assert a._main_logical_size == (520, 402)
    assert a._window.resize_calls == []

    # _on_main_loaded 把窗口移到保存位置后，再按目标屏 DPI 应用尺寸
    fake.rect = [2100, 300, 2620, 702]
    a.apply_main_resize()
    assert fake.set_window_pos_calls[-1] == (4242, 2100, 300, 1040, 804, 0x0014)
    assert a._window.resize_calls == []
