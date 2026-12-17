"""Lazy auxiliary window factory.

Creates bubble / tray menu / tray tooltip / hover button WebView2 windows on
first use instead of at startup, cutting four renderer processes and startup
memory for the common 100% DPI Skia path.
"""

import threading
import time
from pathlib import Path

from core.logger import log
from ui.windows.aux_lifecycle import configure_aux_window


class AuxWindowFactory:
    def __init__(self, api, root_dir, is_real_quit=None, create_window=None):
        self._api = api
        self._root_dir = Path(root_dir)
        self._is_real_quit = is_real_quit or (lambda: False)
        self._create_window = create_window
        self._lock = threading.RLock()
        self._web_dir = self._root_dir / "web"

    def _get_create_window(self):
        if self._create_window is None:
            import webview
            self._create_window = webview.create_window
        return self._create_window

    @staticmethod
    def _placeholder_event():
        """测试替身窗口可能没有 events，用轻量空事件兜底。"""
        class _NoopEvent:
            def __iadd__(self, _fn):
                return self
        return _NoopEvent()

    def _bind_loaded(self, window, callback):
        try:
            events = getattr(window, "events", None)
            if events is not None and hasattr(events, "loaded"):
                events.loaded += callback
                return
        except Exception as e:
            log.debug(f"Bind aux window loaded event failed: {e}")

    def _bind_closing(self, window):
        def _on_closing():
            if self._is_real_quit():
                return True
            try:
                window.hide()
            except Exception:
                pass
            return False
        try:
            events = getattr(window, "events", None)
            if events is not None and hasattr(events, "closing"):
                events.closing += _on_closing
        except Exception as e:
            log.debug(f"Bind aux window closing event failed: {e}")

    def ensure_bubble(self):
        with self._lock:
            if self._api._bubble_window is not None:
                return self._api._bubble_window
            try:
                self._api._bubble_loaded_event.clear()
                create = self._get_create_window()
                bubble = create(
                    title="QingxinBubble",
                    url=str(self._web_dir / "bubble.html") + "?v=8",
                    width=120,
                    height=60,
                    min_size=(1, 1),
                    frameless=True,
                    on_top=True,
                    draggable=False,
                    easy_drag=False,
                    text_select=True,
                    x=-10000,
                    y=-10000,
                    background_color="#FFFFFF",
                    # 避免 pywebview DWM 1px 玻璃边框在浅色内容四角留下深色小角
                    shadow=False,
                    js_api=self._api,
                )
                if bubble is None:
                    return None
                self._api.set_bubble_window(bubble)
                configure_aux_window(
                    bubble, "QingxinBubble",
                    is_active=lambda: self._api._bubble_visible)
                self._bind_loaded(bubble, lambda: self._api._bubble_loaded_event.set())
                self._bind_closing(bubble)
                log.info("Bubble window created lazily (hidden)")
                return bubble
            except Exception as e:
                log.warning(f"Failed to create bubble window lazily: {e}")
                return None

    def ensure_tray_menu(self):
        with self._lock:
            if self._api._tray_menu_window is not None:
                return self._api._tray_menu_window
            try:
                self._api._tray_menu_loaded_event.clear()
                create = self._get_create_window()
                tray_menu = create(
                    title="QingxinTrayMenu",
                    url=str(self._web_dir / "tray_menu.html") + "?v=2",
                    width=210,
                    height=400,
                    min_size=(1, 1),
                    frameless=True,
                    on_top=True,
                    draggable=False,
                    easy_drag=False,
                    text_select=False,
                    x=-10000,
                    y=-10000,
                    background_color="#FFFFFF",
                    # 避免 pywebview DWM 1px 玻璃边框在浅色内容四角留下深色小角
                    shadow=False,
                    js_api=self._api,
                )
                if tray_menu is None:
                    return None
                self._api.set_tray_menu_window(tray_menu)
                configure_aux_window(tray_menu, "QingxinTrayMenu")
                self._bind_loaded(tray_menu, lambda: self._api._tray_menu_loaded_event.set())
                self._bind_closing(tray_menu)
                log.info("Tray menu window created lazily (hidden)")
                return tray_menu
            except Exception as e:
                log.warning(f"Failed to create tray menu window lazily: {e}")
                return None

    def ensure_tray_tooltip(self):
        with self._lock:
            if self._api._tray_tooltip_window is not None:
                return self._api._tray_tooltip_window
            try:
                self._api._tray_tooltip_loaded_event.clear()
                create = self._get_create_window()
                tooltip = create(
                    title="QingxinTooltip",
                    url=str(self._web_dir / "tray_tooltip.html") + "?v=" + str(int(time.time())),
                    width=160,
                    height=32,
                    min_size=(1, 1),
                    frameless=True,
                    on_top=True,
                    draggable=False,
                    easy_drag=False,
                    text_select=False,
                    x=-10000,
                    y=-10000,
                    background_color="#FFFFFF",
                    # 避免 pywebview DWM 1px 玻璃边框在浅色内容四角留下深色小角
                    shadow=False,
                    js_api=self._api,
                )
                if tooltip is None:
                    return None
                self._api.set_tray_tooltip_window(tooltip)
                configure_aux_window(
                    tooltip, "QingxinTooltip",
                    is_active=lambda: self._api._tray_tooltip_visible)
                self._bind_loaded(tooltip, lambda: self._api._tray_tooltip_loaded_event.set())
                self._bind_closing(tooltip)
                log.info("Tray tooltip window created lazily (hidden)")
                return tooltip
            except Exception as e:
                log.warning(f"Failed to create tray tooltip window lazily: {e}")
                return None

    def ensure_hover_btn(self):
        with self._lock:
            if self._api._hover_btn_window is not None:
                return self._api._hover_btn_window
            try:
                self._api._hover_btn_loaded_event.clear()
                self._api._hover_btn_ready_event.clear()
                self._api._hover_btn_ready = False
                create = self._get_create_window()
                hover_btn = create(
                    title="QingxinHoverBtn",
                    url=str(self._web_dir / "hover_button.html") + "?v=" + str(int(time.time())),
                    width=56,
                    height=28,
                    min_size=(1, 1),
                    frameless=True,
                    on_top=True,
                    draggable=False,
                    easy_drag=False,
                    text_select=False,
                    x=-10000,
                    y=-10000,
                    background_color="#FFFFFF",
                    # 避免 pywebview DWM 1px 玻璃边框在浅色内容四角留下深色小角
                    shadow=False,
                    js_api=self._api,
                )
                if hover_btn is None:
                    return None
                self._api.set_hover_btn_window(hover_btn)

                def _on_loaded():
                    self._api._hover_btn_ready = True
                    self._api._hover_btn_ready_event.set()
                    self._api._hover_btn_loaded_event.set()

                configure_aux_window(
                    hover_btn, "QingxinHoverBtn",
                    is_active=lambda: self._api._hover_btn_visible)
                self._bind_loaded(hover_btn, _on_loaded)
                self._bind_closing(hover_btn)
                log.info("Hover button window created lazily (hidden)")
                return hover_btn
            except Exception as e:
                log.warning(f"Failed to create hover button window lazily: {e}")
                return None
