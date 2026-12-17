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


def test_set_round_corners_requests_dwm_round(monkeypatch):
    fake_dwm = MagicMock()
    fake_dwm.DwmSetWindowAttribute.return_value = 0
    monkeypatch.setattr(win32_mod.ctypes, "WinDLL", lambda name: fake_dwm)

    assert win32_mod.set_round_corners(0x1234) is True
    args = fake_dwm.DwmSetWindowAttribute.call_args.args
    assert args[0] == 0x1234
    assert args[1] == win32_mod.DWMWA_WINDOW_CORNER_PREFERENCE
    assert args[2]._obj.value == win32_mod.DWMWCP_ROUND
    assert args[3] == 4


def test_set_round_corners_invalid_or_unsupported():
    assert win32_mod.set_round_corners(0) is False
    fake_dwm = MagicMock()
    fake_dwm.DwmSetWindowAttribute.return_value = -2147024809  # E_INVALIDARG (Win10)
    win32_mod.ctypes.WinDLL, orig = (lambda name: fake_dwm), win32_mod.ctypes.WinDLL
    try:
        assert win32_mod.set_round_corners(0x1234) is False
    finally:
        win32_mod.ctypes.WinDLL = orig


def test_ensure_minimize_box_adds_style_and_frame_changes(monkeypatch):
    fake = MagicMock()
    fake.GetWindowLongW.return_value = 0x10000000  # WS_VISIBLE without WS_MINIMIZEBOX
    monkeypatch.setattr(win32_mod, "user32", fake)

    assert win32_mod.ensure_minimize_box(0x1234) is True
    set_args = fake.SetWindowLongW.call_args.args
    assert set_args[0] == 0x1234 and set_args[1] == win32_mod.GWL_STYLE
    assert set_args[2] == (0x10000000 | win32_mod.WS_MINIMIZEBOX)
    swp = fake.SetWindowPos.call_args.args
    assert swp[6] & 0x0020  # SWP_FRAMECHANGED


def test_ensure_minimize_box_invalid_hwnd():
    assert win32_mod.ensure_minimize_box(0) is False


def test_set_window_alpha_enables_layered_and_clamps(monkeypatch):
    fake = MagicMock()
    fake.GetWindowLongW.return_value = 0
    fake.SetLayeredWindowAttributes.return_value = 1
    monkeypatch.setattr(win32_mod, "user32", fake)

    assert win32_mod.set_window_alpha(0x1234, 128) is True
    assert fake.SetWindowLongW.call_args.args == (0x1234, win32_mod.GWL_EXSTYLE, win32_mod.WS_EX_LAYERED)
    assert fake.SetLayeredWindowAttributes.call_args.args == (
        0x1234, 0, 128, win32_mod.LWA_ALPHA)

    win32_mod.set_window_alpha(0x1234, 999)
    assert fake.SetLayeredWindowAttributes.call_args.args[2] == 255
    win32_mod.set_window_alpha(0x1234, -5)
    assert fake.SetLayeredWindowAttributes.call_args.args[2] == 0
    assert win32_mod.set_window_alpha(0, 128) is False


def test_set_window_alpha_skips_exstyle_when_already_layered(monkeypatch):
    fake = MagicMock()
    fake.GetWindowLongW.return_value = win32_mod.WS_EX_LAYERED
    fake.SetLayeredWindowAttributes.return_value = 1
    monkeypatch.setattr(win32_mod, "user32", fake)

    assert win32_mod.set_window_alpha(0x1234, 64) is True
    fake.SetWindowLongW.assert_not_called()
    win32_mod.set_window_alpha(0x1234, 64)


def test_clear_window_alpha_restores_opaque_and_removes_layered(monkeypatch):
    fake = MagicMock()
    fake.GetWindowLongW.return_value = win32_mod.WS_EX_LAYERED | 0x100
    monkeypatch.setattr(win32_mod, "user32", fake)

    assert win32_mod.clear_window_alpha(0x1234) is True
    assert fake.SetLayeredWindowAttributes.call_args.args == (
        0x1234, 0, 255, win32_mod.LWA_ALPHA)
    set_args = fake.SetWindowLongW.call_args.args
    assert set_args[0] == 0x1234 and set_args[1] == win32_mod.GWL_EXSTYLE
    assert set_args[2] == 0x100
    assert fake.SetWindowPos.call_args.args[6] & 0x0020
    assert win32_mod.clear_window_alpha(0) is False


def test_clear_window_alpha_noop_when_not_layered(monkeypatch):
    fake = MagicMock()
    fake.GetWindowLongW.return_value = 0x100
    monkeypatch.setattr(win32_mod, "user32", fake)

    assert win32_mod.clear_window_alpha(0x1234) is True
    fake.SetLayeredWindowAttributes.assert_not_called()
    fake.SetWindowLongW.assert_not_called()
    fake.SetWindowPos.assert_not_called()
