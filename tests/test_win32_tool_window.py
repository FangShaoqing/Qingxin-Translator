"""Tests for taskbar-exclusion helper used by auxiliary windows."""

from unittest.mock import MagicMock

from ui.windows import win32 as win32_mod


def test_get_native_hwnd_reads_pywebview_handle():
    class Handle:
        def ToInt64(self):
            return 0x1234

    class Window:
        native = MagicMock(Handle=Handle())

    assert win32_mod.get_native_hwnd(Window()) == 0x1234
    assert win32_mod.get_native_hwnd(object()) == 0


def test_set_tool_window_clears_appwindow_and_frame_changes(monkeypatch):
    fake = MagicMock()
    fake.GetWindowLongW.return_value = win32_mod.WS_EX_APPWINDOW | 0x100
    monkeypatch.setattr(win32_mod, "user32", fake)

    assert win32_mod.set_tool_window(0x1234) is True
    args = fake.SetWindowLongW.call_args.args
    assert args[0] == 0x1234 and args[1] == win32_mod.GWL_EXSTYLE
    new_style = args[2]
    assert new_style & win32_mod.WS_EX_TOOLWINDOW
    assert not (new_style & win32_mod.WS_EX_APPWINDOW)
    assert not (new_style & win32_mod.WS_EX_NOACTIVATE)
    swp = fake.SetWindowPos.call_args.args
    assert swp[6] & 0x0020  # SWP_FRAMECHANGED


def test_set_tool_window_no_activate(monkeypatch):
    fake = MagicMock()
    fake.GetWindowLongW.return_value = win32_mod.WS_EX_APPWINDOW
    monkeypatch.setattr(win32_mod, "user32", fake)

    assert win32_mod.set_tool_window(0x1234, no_activate=True) is True
    new_style = fake.SetWindowLongW.call_args.args[2]
    assert new_style & win32_mod.WS_EX_TOOLWINDOW
    assert new_style & win32_mod.WS_EX_NOACTIVATE
    assert not (new_style & win32_mod.WS_EX_APPWINDOW)


def test_set_tool_window_invalid_hwnd():
    assert win32_mod.set_tool_window(0) is False
