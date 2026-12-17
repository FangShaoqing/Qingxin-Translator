"""
CardRenderer adapters (A3): unify Skia / WebView2 rendering for tray menu,
tooltip and hover button cards.

Controllers/factory select a renderer based on monitor DPI:
Skia is preferred at 100% DPI (custom rounded corners + shadow); WebView2 is
used above 100% DPI or when Skia rendering fails.
"""

import ctypes
import json
from typing import Protocol, runtime_checkable

from core.logger import log
from ui.windows.dpi import work_area_at, clamp_into_area
from ui.windows.win32 import user32 as win32_user32


@runtime_checkable
class CardRenderer(Protocol):
    def show_menu(self, x: int, y: int) -> bool: ...
    def show_tooltip(self, x: int, y: int, text: str) -> bool: ...
    def show_button(self, x: int, y: int) -> bool: ...
    def hide(self, kind: str) -> None: ...


class SkiaRenderer:
    """Skia self-drawn card renderer (100% DPI path)."""

    name = "skia"

    def __init__(self, api):
        self._api = api

    def show_menu(self, x: int, y: int) -> bool:
        api = self._api
        try:
            user32 = win32_user32
            if not api._ensure_glass_menu():
                return False
            api._glass_menu_items = api._build_glass_menu_items()
            api._glass_menu_hover_idx = -1
            if not api._render_glass_menu():
                return False
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            rect = RECT()
            user32.GetWindowRect(api._glass_menu.hwnd, ctypes.byref(rect))
            cw = rect.right - rect.left
            ch = rect.bottom - rect.top
            ax, ay, aw, ah = work_area_at(user32, x, y)
            mx, my = x, y - ch - 8
            if my < ay:
                my = y + 8
            if mx + cw > ax + aw:
                mx = ax + aw - cw - 4
            if my + ch > ay + ah:
                my = ay + ah - ch - 4
            mx, my = clamp_into_area(mx, my, cw, ch, ax, ay, aw, ah)
            api._glass_menu.show(mx, my)
            log.info(f"Tray menu (glass) shown at ({mx}, {my}) size={cw}x{ch}")
            api._start_overlay_menu_lost_focus_watch()
            return True
        except Exception as e:
            log.debug(f"SkiaRenderer.show_menu error: {e}")
            return False

    def show_tooltip(self, x: int, y: int, text: str) -> bool:
        api = self._api
        try:
            from core.glass_card import render_tooltip
            from core.theme import resolve_theme
            user32 = win32_user32
            if not api._ensure_glass_tip():
                return False
            theme = resolve_theme(api._config.get("theme", "light"))
            data, w, h = render_tooltip(text, theme=theme)
            ok_render = api._glass_tip.render(data, w, h)
            if not ok_render:
                log.warning("Tray tooltip (glass) render FAILED, rebuilding...")
                api._glass_tip = None
                if not api._ensure_glass_tip():
                    return False
                ok_render = api._glass_tip.render(data, w, h)
                if not ok_render:
                    log.warning("Tray tooltip (glass) render FAILED after rebuild")
                    return False
            pad = 10
            card_h = 28
            ax, ay, aw, ah = work_area_at(user32, x, y)
            mx, my = x - 48 - pad, y - card_h - 42 - pad
            if my < ay:
                my = y + 16
            if mx + w > ax + aw:
                mx = ax + aw - w - 4
            if my + h > ay + ah:
                my = ay + ah - h - 4
            mx, my = clamp_into_area(mx, my, w, h, ax, ay, aw, ah)
            api._glass_tip.show(mx, my)
            api._tray_tooltip_visible = True
            api._tray_tooltip_anchor = (x, y)
            api._start_tooltip_watchdog()
            api._tray_controller.schedule(3.0)
            log.debug(f"Tray tooltip (glass) shown at ({mx}, {my})")
            return True
        except Exception as e:
            log.debug(f"SkiaRenderer.show_tooltip error: {e}")
            return False

    def show_button(self, x: int, y: int) -> bool:
        api = self._api
        try:
            from core.glass_card import render_button
            from core.theme import resolve_theme
            user32 = win32_user32
            if not api._ensure_glass_btn():
                return False
            theme = resolve_theme(api._config.get("theme", "light"))
            data, w, h = render_button(theme=theme)
            ok_render = api._glass_btn.render(data, w, h)
            if not ok_render:
                log.warning(f"Hover btn (glass) render FAILED at ({x},{y}), rebuilding...")
                api._glass_btn = None
                if not api._ensure_glass_btn():
                    return False
                ok_render = api._glass_btn.render(data, w, h)
                if not ok_render:
                    log.warning(f"Hover btn (glass) render FAILED after rebuild at ({x},{y})")
                    return False
            pad = 11
            card_w, card_h = 56, 28
            ax, ay, aw, ah = work_area_at(user32, x, y)
            mx, my = x + 14 - pad, y + 10 - pad
            if mx + w > ax + aw:
                mx = x - card_w - 14 - pad
            if my + h > ay + ah:
                my = y - card_h - 10 - pad
            mx, my = clamp_into_area(mx, my, w, h, ax, ay, aw, ah)
            api._glass_btn.show(mx, my)
            api._hover_btn_visible = True
            api._hover_btn_pos = (x, y)
            api._hover_controller.schedule(3.0)
            log.debug(f"Hover btn (glass) shown at ({mx}, {my}) render_ok={ok_render} hwnd={api._glass_btn.hwnd}")
            return True
        except Exception as e:
            log.debug(f"SkiaRenderer.show_button error: {e}")
            return False

    def hide(self, kind: str) -> None:
        api = self._api
        if kind == "menu":
            api.hide_tray_menu()
        elif kind == "tooltip":
            api.hide_tray_tooltip()
        elif kind == "button":
            api.hide_hover_btn()


class WebViewRenderer:
    """WebView2 fallback card renderer (high DPI / Skia failure path)."""

    name = "webview"

    def __init__(self, api):
        self._api = api

    def show_menu(self, x: int, y: int) -> bool:
        api = self._api
        try:
            if not api.ensure_tray_menu_window():
                log.warning("Tray menu window unavailable")
                return False
            try:
                api._tray_menu_loaded_event.wait(timeout=2.0)
            except Exception:
                pass
            # 先让 JS 刷新状态并自适应尺寸，等待 resize_tray_menu 握手（带超时兜底）
            api._tray_menu_target = (int(x), int(y))
            api._tray_menu_ready_event.clear()
            try:
                api._sync_theme_to_window(api._tray_menu_window)
                api._tray_menu_window.evaluate_js(
                    f"window.__showTrayMenu && window.__showTrayMenu({x}, {y})"
                )
            except Exception as e:
                log.debug(f"Tray menu refresh failed: {e}")
            api._tray_menu_ready_event.wait(timeout=0.35)
            if not api._win32_show_tray_menu(x, y):
                try:
                    api._tray_menu_window.show()
                    api._tray_menu_window.restore()
                    api._tray_menu_window.move(x, y)
                except Exception as e2:
                    log.warning(f"Tray menu fallback show failed: {e2}")
                    return False
            api._start_menu_lost_focus_watch()
            return True
        except Exception as e:
            log.error(f"WebViewRenderer.show_menu error: {e}", exc_info=True)
            return False

    def show_tooltip(self, x: int, y: int, text: str) -> bool:
        api = self._api
        try:
            if not api.ensure_tray_tooltip_window():
                return False
            try:
                api._tray_tooltip_loaded_event.wait(timeout=2.0)
            except Exception:
                pass
            api._tray_tooltip_target = (int(x), int(y))
            api._tooltip_layout_event.clear()
            api._sync_theme_to_window(api._tray_tooltip_window)
            if text:
                try:
                    safe = json.dumps(text)
                    api._tray_tooltip_window.evaluate_js(
                        f"window.__setTooltip && window.__setTooltip({safe})"
                    )
                except Exception:
                    pass
            api._tooltip_layout_event.wait(timeout=0.25)
            if api._win32_show_tray_tooltip(x, y):
                api._tray_tooltip_visible = True
                api._tray_tooltip_anchor = (x, y)
                api._start_tooltip_watchdog()
            api._tray_controller.schedule(3.0)
            return True
        except Exception as e:
            log.debug(f"WebViewRenderer.show_tooltip error: {e}")
            return False

    def show_button(self, x: int, y: int) -> bool:
        api = self._api
        try:
            if not api.ensure_hover_btn_window():
                return False
            try:
                api._hover_btn_loaded_event.wait(timeout=2.0)
            except Exception:
                pass
            if not getattr(api, "_hover_btn_ready", False):
                api._hover_btn_ready_event.wait(timeout=2.0)
            if not getattr(api, "_hover_btn_ready", False):
                try:
                    _url = getattr(api._hover_btn_window, "url", None)
                    if _url:
                        api._hover_btn_window.load_url(_url)
                    else:
                        api._hover_btn_window.evaluate_js("location.reload()")
                    log.warning("Hover btn page not ready, reloading...")
                except Exception:
                    pass
                api._hover_btn_ready_event.wait(timeout=3.0)
            if not getattr(api, "_hover_btn_ready", False):
                log.warning("Hover btn page failed to load, skip showing")
                return False
            api._hover_btn_target = (int(x), int(y))
            api._hover_btn_layout_event.clear()
            api._sync_theme_to_window(api._hover_btn_window)
            try:
                api._hover_btn_window.evaluate_js(
                    "window.__fitHoverBtn && window.__fitHoverBtn()")
            except Exception:
                pass
            api._hover_btn_layout_event.wait(timeout=0.2)
            api._win32_show_hover_btn(x, y)
            api._hover_btn_visible = True
            api._hover_btn_pos = (x, y)
            api._hover_controller.schedule(3.0)
            return True
        except Exception as e:
            log.debug(f"WebViewRenderer.show_button error: {e}")
            return False

    def hide(self, kind: str) -> None:
        api = self._api
        if kind == "menu":
            api.hide_tray_menu()
        elif kind == "tooltip":
            api.hide_tray_tooltip()
        elif kind == "button":
            api.hide_hover_btn()


class CardRendererFactory:
    """Pick a renderer for the monitor DPI at a point (DPI policy in one place)."""

    def __init__(self, api):
        self._api = api
        self._skia = SkiaRenderer(api)
        self._webview = WebViewRenderer(api)
        self._last_renderer = None

    def renderer_at(self, x: int, y: int, allow_skia: bool = True):
        if allow_skia and self._api._screen_dpi_at(x, y) <= 100:
            self._last_renderer = self._skia
            return self._skia
        self._last_renderer = self._webview
        return self._webview

    def show_menu(self, x: int, y: int) -> bool:
        renderer = self.renderer_at(x, y)
        if renderer.show_menu(x, y):
            return True
        if renderer is self._skia:
            return self._webview.show_menu(x, y)
        return False

    def show_tooltip(self, x: int, y: int, text: str) -> bool:
        renderer = self.renderer_at(x, y)
        if renderer.show_tooltip(x, y, text):
            return True
        if renderer is self._skia:
            return self._webview.show_tooltip(x, y, text)
        return False

    def show_button(self, x: int, y: int) -> bool:
        renderer = self.renderer_at(x, y)
        if renderer.show_button(x, y):
            return True
        if renderer is self._skia:
            return self._webview.show_button(x, y)
        return False
