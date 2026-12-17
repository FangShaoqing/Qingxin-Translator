"""Lifecycle hooks that keep pywebview auxiliary windows out of the taskbar.

pywebview creates child windows only after the main window is shown, so hide
calls issued before webview.start() run before those native windows exist.
Hooking each child's own events works reliably: mark it as a tool window
before its first Show, then hide it after its page has loaded.

Note: do NOT set WinForms' native.ShowInTaskbar here. Changing it after the
handle exists can recreate the window handle and aborts WebView2 controller
initialization (CreateCoreWebView2ControllerAsync returns E_ABORT). Win32
WS_EX_TOOLWINDOW via set_tool_window is sufficient and WebView2-safe.
"""

from core.logger import log
from ui.windows.win32 import (
    get_native_hwnd, set_round_corners, set_tool_window, user32 as win32_user32,
)


def configure_aux_window(window, title: str, is_active=None) -> None:
    """Exclude an auxiliary window from the taskbar and park it off-screen.

    is_active: optional predicate checked when the page finishes loading; if it
    returns True (the window was already needed), keep it visible.
    """

    def _apply_tool_style():
        hwnd = get_native_hwnd(window)
        if not hwnd:
            hwnd = win32_user32.FindWindowW(None, title)
        if hwnd:
            set_tool_window(hwnd)
            set_round_corners(hwnd)
        return hwnd

    def _on_before_show():
        _apply_tool_style()

    def _on_shown():
        _apply_tool_style()

    loaded_handled = {'done': False}

    def _on_loaded():
        if loaded_handled['done']:
            return
        loaded_handled['done'] = True
        try:
            if is_active is not None:
                try:
                    if is_active():
                        return
                except Exception:
                    pass
            hwnd = _apply_tool_style()
            if hwnd:
                win32_user32.ShowWindow(hwnd, 0)  # SW_HIDE
        except Exception as e:
            log.debug(f"Hide auxiliary window failed ({title}): {e}")

    try:
        window.events.before_show += _on_before_show
        window.events.shown += _on_shown
        window.events.loaded += _on_loaded
    except Exception as e:
        log.debug(f"Register auxiliary window hooks failed ({title}): {e}")
