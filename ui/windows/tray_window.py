"""Tray menu / tooltip window adapter (A2): Win32 + Skia/WebView2 positioning."""

import threading

from core.logger import log
from ui.windows.dpi import (
    screen_scale_at,
    work_area_at,
    clamp_into_area,
)
from ui.windows.win32 import user32 as win32_user32, set_tool_window


class TrayWindowMixin:
    def _find_tray_menu_hwnd(self):
        """查找托盘菜单窗口的 Win32 句柄"""
        try:
            try:
                native = getattr(self._tray_menu_window, 'native', None)
                if native is not None:
                    handle = getattr(native, 'Handle', None)
                    if handle is not None:
                        try:
                            hwnd = handle.ToInt64()
                        except Exception:
                            hwnd = int(handle)
                        if hwnd and hwnd > 0:
                            return hwnd
            except Exception:
                pass
            try:
                gui = getattr(self._tray_menu_window, 'gui', None)
                if gui is not None:
                    handle = getattr(gui, 'Handle', None)
                    if handle is not None:
                        try:
                            hwnd = handle.ToInt64()
                        except Exception:
                            hwnd = int(handle)
                        if hwnd and hwnd > 0:
                            return hwnd
            except Exception:
                pass
            user32 = win32_user32
            hwnd = user32.FindWindowW(None, "QingxinTrayMenu")
            if hwnd:
                return hwnd
        except Exception:
            return 0
        return 0

    def _win32_show_tray_menu(self, x: int, y: int) -> bool:
        """用 Win32 API 在托盘图标旁显示托盘菜单窗口

        行为与原生菜单一致：检测任务栏方向，菜单贴着任务栏内侧展开，
        绝不覆盖托盘区域（任务栏在底部→菜单在其上方；左侧→右侧；右侧→左侧；顶部→下方）。
        """
        try:
            import ctypes
            user32 = win32_user32
            hwnd = self._find_tray_menu_hwnd()
            if not hwnd:
                log.warning("Tray menu hwnd not found")
                return False

            # 按目标屏幕 DPI 缩放逻辑尺寸（JS 传入 CSS 像素）
            scale = screen_scale_at(self, x, y)
            logical = getattr(self, "_tray_menu_logical_size", None)
            if logical:
                w = max(1, int(round(logical[0] * scale)))
                h = max(1, int(round(logical[1] * scale)))
            else:
                class RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                rect = RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w <= 0 or h <= 0:
                    w = max(1, int(round(200 * scale)))
                    h = max(1, int(round(320 * scale)))

            # 鼠标所在显示器的工作区（支持多显示器）
            wx, wy, sw, sh = work_area_at(user32, x, y)
            gap = int(round(8 * scale))
            edge = int(round(4 * scale))

            # 计算菜单位置：以鼠标位置为基准，菜单显示在鼠标上方（原生托盘菜单行为）
            # 关键：绝不覆盖鼠标位置（托盘图标就在鼠标处）
            mx, my = x, y - h - gap
            if my < wy:
                # 上方空间不足：改为显示在鼠标下方
                my = y + gap
            if mx + w > wx + sw:
                mx = wx + sw - w - edge
            if my + h > wy + sh:
                my = wy + sh - h - edge
            mx, my = clamp_into_area(mx, my, w, h, wx, wy, sw, sh)

            # 移除任务栏图标 + 移除 APPWINDOW 强制任务栏样式
            set_tool_window(hwnd)

            # 不使用 WS_EX_LAYERED、不禁用系统圆角：保持普通窗口 + Win11 系统圆角
            # （四角真透明露桌面；系统圆角自带的淡投影跟随系统主题；CSS box-shadow 已移除）
            user32.ShowWindow(hwnd, 5)   # SW_SHOW
            user32.ShowWindow(hwnd, 9)   # SW_RESTORE
            # 置顶（只置顶不移动；勿声明 argtypes——进程级共享 windll；hWndInsertAfter 用 64 位指针）
            user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0001 | 0x0002)  # TOPMOST | NOSIZE | NOMOVE
            moved = user32.MoveWindow(hwnd, mx, my, w, h, True)
            try:
                if getattr(self, "_tray_menu_window", None):
                    self._tray_menu_window.evaluate_js(
                        "window.__playTrayMenuIn && window.__playTrayMenuIn()")
            except Exception:
                pass
            log.info(f"Tray menu shown at ({mx}, {my}) size={w}x{h}, ok={moved}")
            return True
        except Exception as e:
            log.debug(f"Win32 tray menu show failed: {e}")
            return False

    def _win32_hide_tray_menu(self) -> bool:
        """用 Win32 API 隐藏托盘菜单窗口"""
        try:
            user32 = win32_user32
            hwnd = self._find_tray_menu_hwnd()
            if not hwnd:
                return False
            # 确保无任务栏按钮（TOOLWINDOW + 清除 APPWINDOW）
            set_tool_window(hwnd)
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
            return True
        except Exception as e:
            log.debug(f"Win32 tray menu hide failed: {e}")
            return False

    def _build_glass_menu_items(self) -> list:
        """构建 Skia 菜单数据（含当前状态）"""
        try:
            from core.startup_manager import is_launch_at_startup
            display_mode = self._config.get("selection_display_mode", "bubble")
            on_top = bool(self._config.get("window_on_top", False))
            startup = False
            try:
                startup = is_launch_at_startup()
            except Exception:
                pass
            clipboard_paused = False
            try:
                from core.clipboard_monitor import clipboard_monitor
                clipboard_paused = bool(clipboard_monitor.is_paused)
            except Exception:
                pass
            clipboard_enabled = bool(self._config.get("clipboard_auto_translate", False))
            return [
                {"type": "header", "text": "青欣翻译"},
                {"type": "item", "text": "显示窗口", "action": "show", "icon": "show"},
                {"type": "item", "text": "隐藏窗口", "action": "hide", "icon": "hide"},
                {"type": "sep"},
                {"type": "label", "text": "划词模式"},
                {"type": "item", "text": "气泡", "action": "mode-bubble",
                 "sub": True, "radio": True, "checked": display_mode != "window"},
                {"type": "item", "text": "窗口", "action": "mode-window",
                 "sub": True, "radio": True, "checked": display_mode == "window"},
                {"type": "item", "text": "窗口置顶", "action": "on-top",
                 "sub": True, "checked": on_top},
                {"type": "item", "text": "开机自启", "action": "startup",
                 "sub": True, "checked": startup},
                {"type": "item",
                 "text": "恢复剪贴板翻译" if clipboard_paused else "暂停剪贴板翻译",
                 "action": "clipboard-pause", "sub": True,
                 "disabled": not clipboard_enabled},
                {"type": "sep"},
                {"type": "item", "text": "清空历史记录", "action": "clear-history", "icon": "trash"},
                {"type": "sep"},
                {"type": "item", "text": "退出", "action": "quit", "icon": "power", "quit": True},
            ]
        except Exception as e:
            log.debug(f"build glass menu failed: {e}")
            return []

    def _glass_menu_action_handler(self, action: str) -> None:
        """执行托盘菜单动作（在 UI 线程回调中调用）"""
        try:
            if action == "show":
                self.show_window_from_tray()
            elif action == "hide":
                self.tray_hide_window()
            elif action == "mode-bubble":
                self.save_settings({"selection_display_mode": "bubble"})
            elif action == "mode-window":
                self.save_settings({"selection_display_mode": "window"})
            elif action == "on-top":
                self.tray_toggle_on_top()
            elif action == "startup":
                self.tray_toggle_startup()
            elif action == "clipboard-pause":
                from core.clipboard_monitor import clipboard_monitor
                self.set_clipboard_monitor_paused(not bool(clipboard_monitor.is_paused))
            elif action == "clear-history":
                self.clear_history()
            elif action == "quit":
                self.tray_quit()
            log.info(f"Tray menu action: {action}")
        except Exception as e:
            log.debug(f"tray menu action failed ({action}): {e}")

    def _ensure_glass_menu(self):
        """确保托盘菜单 glass 窗口有效；失效重建"""
        try:
            user32 = win32_user32
            if self._glass_menu is not None:
                hwnd = self._glass_menu.hwnd
                if hwnd and user32.IsWindow(hwnd):
                    return True
                try:
                    self._glass_menu.destroy()
                except Exception:
                    pass
                self._glass_menu = None
            from core.glass_card import GlassCard
            self._glass_menu = GlassCard(
                "QingxinGlassMenu",
                on_hover=self._glass_menu_hover,
                on_leave=self._glass_menu_leave,
                on_mouse_down=self._glass_menu_click)
            ok = self._glass_menu.create(210, 400)
            return bool(ok)
        except Exception as e:
            log.debug(f"ensure glass menu failed: {e}")
            return False

    def _glass_menu_hover(self, x: int, y: int) -> None:
        """菜单 hover：高亮当前项并重渲染"""
        try:
            from core.glass_card import hit_test_menu
            idx = hit_test_menu(self._glass_menu_rows, x, y)
            if idx is not None and idx != self._glass_menu_hover_idx:
                self._glass_menu_hover_idx = idx
                self._render_glass_menu()
        except Exception as e:
            log.debug(f"glass menu hover error: {e}")

    def _glass_menu_leave(self) -> None:
        """菜单 hover 离开：清除高亮"""
        try:
            if self._glass_menu_hover_idx != -1:
                self._glass_menu_hover_idx = -1
                self._render_glass_menu()
        except Exception as e:
            log.debug(f"glass menu leave error: {e}")

    def _glass_menu_click(self, x: int, y: int) -> None:
        """菜单点击：命中项执行动作"""
        try:
            from core.glass_card import hit_test_menu
            idx = hit_test_menu(self._glass_menu_rows, x, y)
            if idx is None:
                return
            if 0 <= idx < len(self._glass_menu_items):
                item = self._glass_menu_items[idx]
                action = item.get("action")
                if action:
                    self.hide_tray_menu()
                    # 动作在独立线程执行（避免阻塞 UI 线程；与悬浮按钮点击同策略）
                    threading.Thread(target=self._glass_menu_action_handler,
                                     args=(action,), daemon=True,
                                     name="GlassMenuAction").start()
        except Exception as e:
            log.debug(f"glass menu click error: {e}")

    def _render_glass_menu(self) -> bool:
        """渲染菜单卡片并更新窗口内容——成功返回 True（失败时调用方应回退 WebView2）"""
        try:
            from core.glass_card import render_menu
            from core.theme import resolve_theme
            theme = resolve_theme(self._config.get("theme", "light"))
            data, w, h, rows = render_menu(
                self._glass_menu_items, hover_idx=self._glass_menu_hover_idx, theme=theme)
            self._glass_menu_rows = rows
            ok = self._glass_menu.render(data, w, h)
            if not ok:
                log.warning("Glass menu render FAILED")
                return False
            return True
        except Exception as e:
            log.debug(f"render glass menu error: {e}")
            return False

    def show_tray_menu(self, x: int, y: int) -> None:
        """显示自定义托盘菜单（右键托盘图标时由 main 调用）"""
        try:
            # 菜单显示前先隐藏 tooltip（两者不应同时出现）
            self.hide_tray_tooltip()
            # 100% DPI 屏用 Skia 自绘（自定义圆角+阴影）；高 DPI 屏回退 WebView2
            if self._screen_dpi_at(x, y) <= 100:
                # 必须在 UI 线程创建/显示 glass（ULW 内容合成要求）——PostMessage 到主窗口
                # （失焦监听由 SkiaRenderer.show_menu 内部启动）
                hwnd = getattr(self, "_hover_bridge_hwnd", 0)
                msg = getattr(self, "_hover_menu_msg", 0)
                if hwnd and msg:
                    win32_user32.PostMessageW(hwnd, msg, x, y)
                    return
            self._card_renderer.show_menu(x, y)
        except Exception as e:
            log.error(f"show_tray_menu error: {e}", exc_info=True)

    def _start_menu_lost_focus_watch(self):
        """监听菜单失焦：前台窗口不再是菜单窗口时隐藏菜单（点击外部关闭）"""
        def _watch():
            try:
                user32 = win32_user32
                # 先激活菜单窗口，确保"点击外部"必然导致前台切换
                try:
                    hwnd = self._find_tray_menu_hwnd()
                    if hwnd:
                        user32.SetForegroundWindow(hwnd)
                except Exception:
                    pass
                menu_hwnd = self._find_tray_menu_hwnd()
                checked = 0
                while menu_hwnd and self._tray_menu_visible():
                    if self._tray_menu_ready_event.wait(timeout=0.2):
                        self._tray_menu_ready_event.clear()
                    checked += 1
                    # 前台窗口不是菜单窗口（且不是我们自己的主窗口/辅助窗口）→ 已失焦
                    fg = user32.GetForegroundWindow()
                    if fg and fg != menu_hwnd:
                        # 排除应用自身窗口（主窗口、气泡、tooltip、菜单）
                        self.hide_tray_menu()
                        return
                    if checked > 150:  # 30 秒兜底
                        self.hide_tray_menu()
                        return
            except Exception:
                pass
        import threading
        t = threading.Thread(target=_watch, daemon=True)
        t.start()

    def _tray_menu_visible(self) -> bool:
        """菜单窗口当前是否可见（含玻璃菜单）"""
        try:
            if self._glass_menu is not None and self._glass_menu.visible:
                return True
            user32 = win32_user32
            hwnd = self._find_tray_menu_hwnd()
            return bool(hwnd and user32.IsWindowVisible(hwnd))
        except Exception:
            return False

    def hide_tray_menu(self) -> None:
        """隐藏自定义托盘菜单（点击菜单项/失焦/Esc 时调用）"""
        try:
            # 玻璃菜单隐藏
            if self._glass_menu is not None:
                try:
                    self._glass_menu.hide()
                except Exception:
                    pass
            if not self._tray_menu_window:
                return
            self._win32_hide_tray_menu()
            log.info("Tray menu hidden")
        except Exception as e:
            log.debug(f"hide_tray_menu error: {e}")

    def _start_overlay_menu_lost_focus_watch(self):
        """玻璃菜单失焦监听：点击菜单外任意区域 / 按 Esc 时隐藏菜单

        玻璃菜单是 WS_EX_NOACTIVATE，永远不成为前台窗口，不能用前台判断失焦——
        改为检测"左键按下且位置在菜单矩形外"（菜单内点击由 WndProc 处理）。
        """
        def _watch():
            try:
                import ctypes
                user32 = win32_user32
                # PostMessage 是异步的：先等菜单对象创建并显示（visible=True）再监听
                menu = None
                wait = 0
                while wait < 120:  # 6 秒上限
                    menu = self._glass_menu
                    if menu is not None and menu.hwnd and menu.visible:
                        break
                    self._tray_menu_ready_event.wait(timeout=0.05)
                    wait += 1
                if menu is None or not menu.hwnd:
                    return
                menu_hwnd = menu.hwnd
                class POINT(ctypes.Structure):
                    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
                class RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                prev_down = False
                checked = 0
                while menu is not None and menu.visible:
                    self._tray_menu_ready_event.wait(timeout=0.1)
                    self._tray_menu_ready_event.clear()
                    checked += 1
                    # Esc 关闭
                    if user32.GetAsyncKeyState(0x1B) & 0x0001:  # VK_ESCAPE 边沿
                        self.hide_tray_menu()
                        return
                    # 左键按下边沿（刚按下时 prev_down=False）
                    down = bool(user32.GetAsyncKeyState(0x01) & 0x8000)  # VK_LBUTTON
                    if down and not prev_down:
                        pt = POINT()
                        user32.GetCursorPos(ctypes.byref(pt))
                        rect = RECT()
                        user32.GetWindowRect(menu_hwnd, ctypes.byref(rect))
                        # 点击在菜单外 → 隐藏（菜单内点击由 WndProc 处理动作）
                        if not (rect.left <= pt.x <= rect.right
                                and rect.top <= pt.y <= rect.bottom):
                            self.hide_tray_menu()
                            return
                    prev_down = down
                    if checked > 300:  # 30 秒兜底
                        self.hide_tray_menu()
                        return
            except Exception:
                pass
        threading.Thread(target=_watch, daemon=True).start()

    def resize_tray_menu(self, width: int, height: int) -> None:
        """按内容自适应调整托盘菜单窗口尺寸（保持左上角）"""
        try:
            import ctypes
            user32 = win32_user32
            hwnd = self._find_tray_menu_hwnd()
            if not hwnd:
                return
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            rect = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            width = max(100, int(width))
            height = max(100, int(height))
            self._tray_menu_logical_size = (width, height)
            target = getattr(self, "_tray_menu_target", None)
            if target:
                tx, ty = target
            else:
                tx = (rect.left + rect.right) // 2
                ty = (rect.top + rect.bottom) // 2
            scale = screen_scale_at(self, tx, ty)
            phys_w = max(1, int(round(width * scale)))
            phys_h = max(1, int(round(height * scale)))
            user32.MoveWindow(hwnd, rect.left, rect.top, phys_w, phys_h, True)
            log.debug(f"Tray menu resize to {width}x{height} scale={scale:.2f} -> {phys_w}x{phys_h}")
        except Exception as e:
            log.debug(f"resize_tray_menu failed: {e}")
        finally:
            self._tray_menu_ready_event.set()

    def main_set_pinned_state(self, pinned: bool) -> None:
        """同步主窗口的图钉按钮状态（托盘菜单切换置顶后调用）"""
        try:
            if self._window:
                self._window.evaluate_js(
                    f"window.__setPinnedState && window.__setPinnedState({1 if pinned else 0})"
                )
        except Exception as e:
            log.debug(f"main_set_pinned_state failed: {e}")

    def _find_tray_tooltip_hwnd(self):
        """查找托盘 tooltip 窗口的 Win32 句柄"""
        try:
            try:
                native = getattr(self._tray_tooltip_window, 'native', None)
                if native is not None:
                    handle = getattr(native, 'Handle', None)
                    if handle is not None:
                        try:
                            hwnd = handle.ToInt64()
                        except Exception:
                            hwnd = int(handle)
                        if hwnd and hwnd > 0:
                            return hwnd
            except Exception:
                pass
            user32 = win32_user32
            hwnd = user32.FindWindowW(None, "QingxinTooltip")
            if hwnd:
                return hwnd
        except Exception:
            return 0
        return 0

    def _win32_show_tray_tooltip(self, x: int, y: int) -> bool:
        """用 Win32 API 在托盘图标旁显示 tooltip（固定显示在图标上方）"""
        try:
            import ctypes
            user32 = win32_user32
            hwnd = self._find_tray_tooltip_hwnd()
            if not hwnd:
                return False
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            rect = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            scale = screen_scale_at(self, x, y)
            logical = getattr(self, "_tray_tooltip_logical_size", None)
            if logical:
                w = max(1, int(round(logical[0] * scale)))
                h = max(1, int(round(logical[1] * scale)))
            else:
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                # 兜底：离屏/未渲染时 WebView2 可能报告 1px 高布局（或 0）
                if h <= 0 or h < 10:
                    w = max(1, int(round(150 * scale)))
                    h = max(1, int(round(32 * scale)))

            # 定位：以鼠标位置为基准，tooltip 显示在鼠标上方（原生 tooltip 行为）。
            # 间距 42px；水平往左挪 48px；偏移量按目标屏 DPI 缩放。
            ax, ay, aw, ah = work_area_at(user32, x, y)
            off_x = int(round(48 * scale))
            off_y = int(round(42 * scale))
            edge = int(round(4 * scale))
            mx, my = x - off_x, y - h - off_y
            if my < ay:
                my = y + int(round(16 * scale))
            if mx + w > ax + aw:
                mx = ax + aw - w - edge
            if my + h > ay + ah:
                my = ay + ah - h - edge
            mx, my = clamp_into_area(mx, my, w, h, ax, ay, aw, ah)

            # 移除任务栏图标 + 禁止激活（WS_EX_TOOLWINDOW + WS_EX_NOACTIVATE）
            set_tool_window(hwnd, no_activate=True)

            # 不使用 WS_EX_LAYERED、不禁用系统圆角：保持普通窗口 + Win11 系统圆角
            # （四角真透明露桌面；系统圆角自带的淡投影跟随系统主题）
            user32.ShowWindow(hwnd, 5)   # SW_SHOW
            user32.ShowWindow(hwnd, 9)   # SW_RESTORE
            user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0001 | 0x0002)  # TOPMOST
            user32.MoveWindow(hwnd, mx, my, w, h, True)
            try:
                if getattr(self, "_tray_tooltip_window", None):
                    self._tray_tooltip_window.evaluate_js(
                        "window.__playTooltipIn && window.__playTooltipIn()")
            except Exception:
                pass
            log.debug(f"Tray tooltip shown at ({mx}, {my}) size={w}x{h}")
            return True
        except Exception as e:
            log.debug(f"Win32 tray tooltip show failed: {e}")
            return False

    def _win32_hide_tray_tooltip(self) -> bool:
        """用 Win32 API 隐藏托盘 tooltip"""
        try:
            user32 = win32_user32
            hwnd = self._find_tray_tooltip_hwnd()
            if not hwnd:
                return False
            # 确保无任务栏按钮 + 禁止激活（WS_EX_TOOLWINDOW + WS_EX_NOACTIVATE）
            set_tool_window(hwnd, no_activate=True)
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
            return True
        except Exception as e:
            log.debug(f"Win32 tray tooltip hide failed: {e}")
            return False

    def show_tray_tooltip(self, x: int, y: int, text: str = None) -> None:
        """显示自定义托盘 tooltip（鼠标悬停托盘图标时调用）

        - 固定显示在鼠标（托盘图标）上方，与鼠标进入方向无关
        - 鼠标移开托盘图标后自动消失（监视线程检测鼠标位置）
        - 3 秒最大显示时长兜底
        """
        try:
            # 托盘菜单可见期间屏蔽 tooltip：右键菜单打开后鼠标仍停在托盘图标上，
            # WM_MOUSEMOVE 会持续触发，tooltip 弹出会遮挡菜单
            if self._tray_menu_visible():
                self.hide_tray_tooltip()
                return
            # 已显示：仅重置隐藏 timer，不重新定位（tooltip 固定）
            if self._tray_tooltip_visible:
                if self._tray_tooltip_timer:
                    try:
                        self._tray_tooltip_timer.cancel()
                    except Exception:
                        pass
                self._tray_tooltip_timer = threading.Timer(3.0, self.hide_tray_tooltip)
                self._tray_tooltip_timer.daemon = True
                self._tray_tooltip_timer.start()
                return
            # 未显示：若鼠标还在上次锚点附近（同一图标上），复用上次位置（保持固定）；
            # 否则用当前位置作为新锚点
            if (self._tray_tooltip_anchor
                    and abs(x - self._tray_tooltip_anchor[0]) < 100
                    and abs(y - self._tray_tooltip_anchor[1]) < 100):
                sx, sy = self._tray_tooltip_anchor
            else:
                sx, sy = x, y
                self._tray_tooltip_anchor = (x, y)
            # 高 DPI 屏（>100%）用 WebView2 回退；100% 屏用 Skia 自绘（自定义圆角+阴影）
            if self._screen_dpi_at(sx, sy) <= 100:
                # 必须在 UI 线程创建/显示 glass（ULW 内容合成要求，托盘线程创建内容透明
                # 显示为黑框）——PostMessage 到主窗口，text 经 _pending_tip_text 传递
                hwnd = getattr(self, "_hover_bridge_hwnd", 0)
                msg = getattr(self, "_hover_tip_msg", 0)
                if hwnd and msg:
                    try:
                        self._pending_tip_text = text or "青欣翻译"
                        win32_user32.PostMessageW(hwnd, msg, sx, sy)
                        return
                    except Exception as e:
                        log.debug(f"tip glass post failed: {e}")
            # 工厂内部负责 Skia 失败时回退 WebView2
            self._card_renderer.show_tooltip(sx, sy, text or "青欣翻译")
        except Exception as e:
            log.debug(f"show_tray_tooltip error: {e}")

    def _ensure_glass_tip(self):
        """确保托盘 tooltip glass 窗口有效；失效则重建（创建线程退出销毁窗口）"""
        try:
            user32 = win32_user32
            if self._glass_tip is not None:
                hwnd = self._glass_tip.hwnd
                if hwnd and user32.IsWindow(hwnd):
                    return True
                try:
                    self._glass_tip.destroy()
                except Exception:
                    pass
                self._glass_tip = None
            from core.glass_card import GlassCard
            self._glass_tip = GlassCard("QingxinGlassTip")
            ok = self._glass_tip.create(200, 100)
            return bool(ok)
        except Exception:
            return False

    def _start_tooltip_watchdog(self):
        """启动监视线程：鼠标移开托盘图标区域（锚点 40px 内）则隐藏 tooltip"""
        def _watch():
            try:
                while self._tray_tooltip_visible:
                    import ctypes
                    class POINT(ctypes.Structure):
                        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
                    pt = POINT()
                    win32_user32.GetCursorPos(ctypes.byref(pt))
                    ax, ay = self._tray_tooltip_anchor or (pt.x, pt.y)
                    # 距锚点超过 40px 视为鼠标已移开托盘图标（图标约 16-32px）
                    if abs(pt.x - ax) > 40 or abs(pt.y - ay) > 40:
                        log.debug(f"Tooltip watchdog hide: mouse=({pt.x},{pt.y}) anchor=({ax},{ay})")
                        self.hide_tray_tooltip()
                        return
                    self._tooltip_layout_event.wait(timeout=0.15)
            except Exception:
                pass
        t = threading.Thread(target=_watch, daemon=True)
        t.start()

    def hide_tray_tooltip(self) -> None:
        """隐藏自定义托盘 tooltip（Skia 与 WebView2 两种都隐藏）"""
        try:
            if self._tray_tooltip_timer:
                try:
                    self._tray_tooltip_timer.cancel()
                except Exception:
                    pass
                self._tray_tooltip_timer = None
            self._tray_tooltip_visible = False
            if self._glass_tip is not None:
                try:
                    self._glass_tip.hide()
                except Exception:
                    pass
            if self._tray_tooltip_window:
                self._win32_hide_tray_tooltip()
        except Exception as e:
            log.debug(f"hide_tray_tooltip error: {e}")

    def resize_tray_tooltip(self, width: int, height: int) -> None:
        """按内容自适应调整托盘 tooltip 窗口尺寸（保持左上角）"""
        try:
            import ctypes
            user32 = win32_user32
            hwnd = self._find_tray_tooltip_hwnd()
            if not hwnd:
                return
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            rect = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            width = max(80, int(width))
            height = max(26, int(height))
            self._tray_tooltip_logical_size = (width, height)
            target = getattr(self, "_tray_tooltip_target", None)
            if target:
                tx, ty = target
            else:
                tx = (rect.left + rect.right) // 2
                ty = (rect.top + rect.bottom) // 2
            scale = screen_scale_at(self, tx, ty)
            phys_w = max(1, int(round(width * scale)))
            phys_h = max(1, int(round(height * scale)))
            user32.MoveWindow(hwnd, rect.left, rect.top, phys_w, phys_h, True)
            log.debug(f"Tray tooltip resize to {width}x{height} scale={scale:.2f} -> {phys_w}x{phys_h}")
        except Exception as e:
            log.debug(f"resize_tray_tooltip failed: {e}")
        finally:
            self._tooltip_layout_event.set()
