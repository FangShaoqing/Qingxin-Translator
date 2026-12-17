"""Tests for auxiliary window taskbar-exclusion lifecycle hooks."""

from unittest.mock import MagicMock

from ui.windows import aux_lifecycle


class _Event:
    def __init__(self):
        self.items = []

    def __iadd__(self, fn):
        self.items.append(fn)
        return self

    def fire(self):
        for fn in self.items:
            fn()


class _Events:
    def __init__(self):
        self.before_show = _Event()
        self.shown = _Event()
        self.loaded = _Event()

    def fire(self, name):
        getattr(self, name).fire()


class _Window:
    def __init__(self):
        self.events = _Events()


def _patch(monkeypatch, hwnd=0x1234):
    fake_user32 = MagicMock()
    set_tool = MagicMock(return_value=True)
    set_round = MagicMock(return_value=True)
    get_hwnd = MagicMock(return_value=hwnd)
    monkeypatch.setattr(aux_lifecycle, 'win32_user32', fake_user32)
    monkeypatch.setattr(aux_lifecycle, 'set_tool_window', set_tool)
    monkeypatch.setattr(aux_lifecycle, 'set_round_corners', set_round)
    monkeypatch.setattr(aux_lifecycle, 'get_native_hwnd', get_hwnd)
    return fake_user32, set_tool, get_hwnd


def test_before_show_marks_tool_window(monkeypatch):
    fake_user32, set_tool, get_hwnd = _patch(monkeypatch)
    win = _Window()
    aux_lifecycle.configure_aux_window(win, 'QXTest')

    assert win.events.before_show.items and win.events.shown.items and win.events.loaded.items
    win.events.fire('before_show')
    fake_user32.FindWindowW.assert_not_called()
    get_hwnd.assert_called_with(win)
    set_tool.assert_called_once_with(0x1234)
    aux_lifecycle.set_round_corners.assert_called_once_with(0x1234)


def test_loaded_hides_window_once(monkeypatch):
    fake_user32, set_tool, _ = _patch(monkeypatch)
    win = _Window()
    aux_lifecycle.configure_aux_window(win, 'QXTest')

    win.events.fire('loaded')
    fake_user32.ShowWindow.assert_called_once_with(0x1234, 0)
    win.events.fire('loaded')
    assert fake_user32.ShowWindow.call_count == 1


def test_loaded_keeps_active_window_visible(monkeypatch):
    fake_user32, _, _ = _patch(monkeypatch)
    win = _Window()
    aux_lifecycle.configure_aux_window(win, 'QXTest', is_active=lambda: True)

    win.events.fire('loaded')
    fake_user32.ShowWindow.assert_not_called()


def test_falls_back_to_title_when_native_handle_missing(monkeypatch):
    fake_user32, set_tool, _ = _patch(monkeypatch, hwnd=0)
    fake_user32.FindWindowW.return_value = 0x5678
    win = _Window()
    aux_lifecycle.configure_aux_window(win, 'QXTest')

    win.events.fire('shown')
    fake_user32.FindWindowW.assert_called_once_with(None, 'QXTest')
    set_tool.assert_called_once_with(0x5678)
    aux_lifecycle.set_round_corners.assert_called_once_with(0x5678)
