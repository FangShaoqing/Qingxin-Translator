"""Bubble window adapter (A2): Win32 positioning and lifecycle for selection bubble."""

from core.logger import log, redact_text, log_debug_text
from ui.windows.dpi import (
    screen_scale_at,
    virtual_screen_metrics,
    work_area_at,
    clamp_into_area,
)
from ui.windows.win32 import user32 as win32_user32, set_tool_window


class BubbleWindowMixin:
    def _find_bubble_hwnd(self):
        """查找气泡窗口的 Win32 句柄"""
        try:
            # 优先：window.native.Handle（pywebview 后端设置的本地窗口对象，最可靠）
            try:
                native = getattr(self._bubble_window, 'native', None)
                if native is not None:
                    handle = getattr(native, 'Handle', None)
                    if handle is not None:
                        try:
                            hwnd = handle.ToInt64()
                        except Exception:
                            hwnd = int(handle)
                        if hwnd and hwnd > 0:
                            return hwnd
            except Exception as e:
                log.debug(f"Bubble native handle failed: {e}")
            
            # 其次：从 pywebview 窗口对象的 GUI 句柄获取
            try:
                gui = getattr(self._bubble_window, 'gui', None)
                if gui is not None:
                    handle = getattr(gui, 'Handle', None)
                    if handle is not None:
                        try:
                            hwnd = handle.ToInt64()
                        except Exception:
                            hwnd = int(handle)
                        if hwnd and hwnd > 0:
                            return hwnd
            except Exception as e:
                log.debug(f"Bubble gui handle failed: {e}")
            
            # 兜底：按窗口标题查找（包含匹配）
            import ctypes
            user32 = win32_user32
            
            hwnd = user32.FindWindowW(None, "QingxinBubble")
            if hwnd:
                return hwnd
            
            # 备用：枚举窗口查找（兼容旧标题"翻译气泡"）
            found = [0]
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
            
            def enum_callback(hwnd_l, _):
                length = user32.GetWindowTextLengthW(hwnd_l)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd_l, buf, length + 1)
                    if "QingxinBubble" in buf.value or "翻译气泡" in buf.value:
                        found[0] = hwnd_l
                return True
            
            user32.EnumWindows(WNDENUMPROC(enum_callback), 0)
            return found[0]
        except Exception:
            return 0

    def _win32_show_bubble(self, x: int, y: int) -> bool:
        """用 Win32 API 显示并移动气泡窗口"""
        try:
            import ctypes
            user32 = win32_user32
            hwnd = self._find_bubble_hwnd()
            if not hwnd:
                log.warning("Bubble hwnd not found")
                return False
            
            SW_SHOW = 5
            SW_RESTORE = 9
            HWND_TOPMOST = ctypes.c_void_p(-1)  # 64 位指针值：直接传 -1 会被按 32 位截断
            
            # 强制窗口不透明（仅非透明窗口需要；透明窗口依赖 per-pixel alpha，不能强制）
            if not self._bubble_transparent:
                try:
                    GWL_EXSTYLE = -20
                    WS_EX_LAYERED = 0x00080000
                    LWA_ALPHA = 0x00000002
                    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                    if ex_style & WS_EX_LAYERED:
                        # 设置 alpha=255（完全不透明）
                        user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
                        log.info("Bubble alpha forced to opaque")
                except Exception as e:
                    log.debug(f"Bubble alpha fix failed: {e}")
            
            # 移除任务栏图标（WS_EX_TOOLWINDOW），只显示在屏幕上
            set_tool_window(hwnd)

            user32.ShowWindow(hwnd, SW_SHOW)
            user32.ShowWindow(hwnd, SW_RESTORE)
            
            # 置顶（SetWindowPos 只做置顶，不移动）
            # 注意：不要声明 argtypes——ctypes.windll 是全局共享的，
            # pywebview 内部 SetWindowPos(handle, None, x, y, None, None, flags) 依赖默认的 None→NULL 转换
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, 0x0001 | 0x0002)  # NOSIZE|NOMOVE
            
            # 按目标屏幕 DPI 计算物理尺寸：逻辑尺寸 × 缩放，保证跨屏显示一致
            scale = screen_scale_at(self, x, y)
            logical_w = getattr(self, "_bubble_logical_w", 0) or 120
            logical_h = getattr(self, "_bubble_logical_h", 0) or 60
            w = max(60, int(round(logical_w * scale)))
            h = max(40, int(round(logical_h * scale)))

            moved = user32.MoveWindow(hwnd, x, y, w, h, True)
            # 不设置 SetWindowRgn：WebView2 不透明窗口被 rgn 裁掉的四角会渲染成
            # 黑色小三角；窗口保持矩形，由页面背景色与 CSS 圆角呈现圆角卡片
            self._bubble_target = None
            try:
                if getattr(self, "_bubble_window", None):
                    self._bubble_window.evaluate_js(
                        "window.__playBubbleIn && window.__playBubbleIn()")
            except Exception:
                pass
            log.info(f"Bubble moved to ({x}, {y}) size={w}x{h} scale={scale:.2f}, ok={moved}")
            return True
        except Exception as e:
            log.debug(f"Win32 bubble show failed: {e}")
            return False

    def _win32_hide_bubble(self) -> bool:
        """用 Win32 API 隐藏气泡窗口"""
        try:
            user32 = win32_user32
            hwnd = self._find_bubble_hwnd()
            if not hwnd:
                return False
            # 确保无任务栏按钮（TOOLWINDOW + 清除 APPWINDOW）
            set_tool_window(hwnd)
            SW_HIDE = 0
            user32.ShowWindow(hwnd, SW_HIDE)
            return True
        except Exception as e:
            log.debug(f"Win32 bubble hide failed: {e}")
            return False

    def resize_bubble(self, width: int, height: int) -> None:
        """按内容自适应调整气泡窗口尺寸（保持当前位置）

        JS 测量的 width/height 是 CSS 像素；per-monitor v2 下 WebView2 的
        devicePixelRatio = dpi/96，物理窗口尺寸必须 = CSS × dpi/96，
        否则高 DPI 屏（如笔记本 200%）上内容溢出被截断。
        """
        try:
            import ctypes
            user32 = win32_user32
            hwnd = self._find_bubble_hwnd()
            if not hwnd:
                log.warning(f"resize_bubble: hwnd not found (w={width}, h={height})")
                return
            # 读取当前位置
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            rect = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            width = max(1, int(width))
            height = max(1, int(height))
            self._bubble_logical_w = width
            self._bubble_logical_h = height
            # 目标点优先（首次显示/跨屏拖动时），否则按窗口中心所在屏 DPI 缩放
            target = getattr(self, "_bubble_target", None)
            if target:
                scale_x, scale_y = target
            else:
                scale_x = (rect.left + rect.right) // 2
                scale_y = (rect.top + rect.bottom) // 2
            scale = screen_scale_at(self, scale_x, scale_y)
            phys_w = max(60, int(round(width * scale)))
            phys_h = max(40, int(round(height * scale)))
            cur_w = rect.right - rect.left
            cur_h = rect.bottom - rect.top
            if cur_w == phys_w and cur_h == phys_h:
                # 尺寸未变时不重复 MoveWindow，避免无意义的窗口重绘/闪烁
                ok = True
                actual_w, actual_h = cur_w, cur_h
            else:
                # 调整尺寸（保持左上角不变）
                ok = user32.MoveWindow(hwnd, rect.left, rect.top, phys_w, phys_h, True)
                # 验证实际尺寸（MoveWindow 后立即读回）
                rect2 = RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect2))
                actual_w = rect2.right - rect2.left
                actual_h = rect2.bottom - rect2.top
            log.info(f"Bubble resize: css={width}x{height} scale={scale:.2f} -> "
                     f"{phys_w}x{phys_h}, actual={actual_w}x{actual_h}, pos=({rect.left},{rect.top}), ok={ok}")
        except Exception as e:
            log.error(f"Bubble resize failed: {e}")
        finally:
            self._bubble_layout_event.set()

    def show_bubble(self, source_text: str, translation: str, keep_position: bool = False) -> None:
        """在鼠标附近显示翻译气泡，5 秒后自动隐藏；气泡不可用时降级到主窗口显示

        keep_position=True 时沿用气泡当前窗口左上角（重试翻译场景），不再读取鼠标位置。
        """
        if not self._bubble_window and hasattr(self, "ensure_bubble_window"):
            try:
                self.ensure_bubble_window()
            except Exception as e:
                log.debug(f"Ensure bubble window failed: {e}")
        if not self._bubble_window:
            log.warning("Bubble window not available, falling back to main window")
            self._fallback_show_main(source_text, translation)
            return
        try:
            self._bubble_loaded_event.wait(timeout=1.5)
        except Exception:
            pass
        
        # 取消之前的自动隐藏定时器
        if self._bubble_timer:
            self._bubble_timer.cancel()
            self._bubble_timer = None
        self._bubble_pinned = False
        self._bubble_controller.pinned = False
        self._bubble_speaking = False
        self._bubble_drag_state = None

        # 先确定目标点，使内容布局阶段的 resize_bubble 就按目标屏 DPI 缩放
        anchor = None
        in_place = False
        try:
            import ctypes
            from ctypes import wintypes
            if keep_position:
                hwnd = self._find_bubble_hwnd()
                if hwnd:
                    class RECT(ctypes.Structure):
                        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                    rect = RECT()
                    if win32_user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                        anchor = (int(rect.left), int(rect.top))
                        pt_x = (int(rect.left) + int(rect.right)) // 2
                        pt_y = (int(rect.top) + int(rect.bottom)) // 2
                        is_visible = getattr(win32_user32, "IsWindowVisible", lambda _h: 1)
                        in_place = bool(is_visible(hwnd))
            if anchor is None:
                if self._bubble_pos:
                    pt_x, pt_y = self._bubble_pos
                    self._bubble_pos = None  # 用完即清
                else:
                    class POINT(ctypes.Structure):
                        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]
                    pt = POINT()
                    win32_user32.GetCursorPos(ctypes.byref(pt))
                    pt_x, pt_y = int(pt.x), int(pt.y)
        except Exception:
            anchor = None
            in_place = False
            pt_x, pt_y = 0, 0
        self._bubble_target = (int(pt_x), int(pt_y))

        # 推送内容到气泡（统一 JSON 序列化）
        self._bubble_layout_event.clear()
        self._sync_theme_to_window(self._bubble_window)
        content_js = self._js_call("__setBubbleContent", source_text, translation)
        self._safe_js(content_js)

        # 等待 JS 端 fitBubbleHeight 调用 resize_bubble 完成布局（带超时兜底）
        self._bubble_layout_event.wait(timeout=0.35)

        # 定位到鼠标位置（优先使用热键触发瞬间记录的位置）；重试时保持原位置
        try:
            if anchor is not None:
                x, y = anchor
            else:
                scale = screen_scale_at(self, pt_x, pt_y)
                width = max(60, int(round((getattr(self, "_bubble_logical_w", 0) or 120) * scale)))
                height = max(40, int(round((getattr(self, "_bubble_logical_h", 0) or 60) * scale)))
                area_x, area_y, area_w, area_h = work_area_at(win32_user32, pt_x, pt_y)
                gap = int(round(16 * scale))

                # 默认放在鼠标右下（偏移 16px），超界则翻转到左侧/上方，并夹在工作区内
                x = pt_x + gap
                y = pt_y + gap
                if x + width > area_x + area_w:
                    x = pt_x - width - gap
                if y + height > area_y + area_h:
                    y = pt_y - height - gap
                x, y = clamp_into_area(x, y, width, height, area_x, area_y, area_w, area_h)

            if in_place:
                # 已可见气泡原位更新：内容布局阶段的 resize_bubble 已保持左上角调好尺寸，
                # 不再调用 ShowWindow/MoveWindow 定位，也不重播 popIn 入场动画，避免闪现。
                self._bubble_target = None
                log.info(f"Bubble updated in place at ({x}, {y})")
            elif not self._win32_show_bubble(x, y):
                # 兜底：pywebview 方法
                try:
                    self._bubble_window.show()
                    self._bubble_window.restore()
                    self._bubble_window.move(x, y)
                except Exception as e:
                    log.debug(f"pywebview bubble show fallback failed: {e}")
            if not in_place:
                self._bubble_target = None
                # 显示后立即同步一次主题，避免隐藏期间广播失败导致首帧仍是旧主题
                self._sync_theme_to_window(self._bubble_window)

            # 验证气泡是否真的显示了（句柄存在且可见）
            user32_ = win32_user32
            bubble_hwnd = self._find_bubble_hwnd()
            if not bubble_hwnd or not user32_.IsWindowVisible(bubble_hwnd):
                log.warning("Bubble failed to show, falling back to main window")
                self._fallback_show_main(source_text, translation)
                return
            
            # 检查气泡窗口是否真的可见（透明窗口跳过 alpha 检查——per-pixel alpha 读取值不可靠）
            if not self._bubble_transparent:
                try:
                    import ctypes as _ct
                    GWL_EXSTYLE = -20
                    WS_EX_LAYERED = 0x00080000
                    LWA_ALPHA = 0x00000002
                    ex_style = user32_.GetWindowLongW(bubble_hwnd, GWL_EXSTYLE)
                    if ex_style & WS_EX_LAYERED:
                        # 读取 alpha 值
                        alpha = _ct.c_ubyte(0)
                        user32_.GetLayeredWindowAttributes(bubble_hwnd, None, _ct.byref(alpha), None)
                        if alpha.value == 0:
                            log.warning("Bubble is transparent (alpha=0), forcing opaque")
                            user32_.SetLayeredWindowAttributes(bubble_hwnd, 0, 255, LWA_ALPHA)
                            # 强制后再次检查
                            user32_.GetLayeredWindowAttributes(bubble_hwnd, None, _ct.byref(alpha), None)
                            if alpha.value == 0:
                                log.warning("Bubble still transparent, falling back to main window")
                                self._fallback_show_main(source_text, translation)
                                return
                except Exception as e:
                    log.debug(f"Bubble transparency check failed: {e}")
            
            self._bubble_visible = True
            if not in_place:
                log.info(f"Bubble shown at ({x}, {y})")
            
            # 显示后延迟重新推送内容（窗口隐藏时 WebView2 可能未就绪，evaluate_js 会失败）
            # 二次推送确保内容可见，避免空气泡
            def _re_push():
                try:
                    self._sync_theme_to_window(self._bubble_window)
                    self._safe_js(content_js)
                    # 验证内容已设置（读取气泡页面返回值）
                    log.info("Bubble content re-pushed after show")
                    
                    # 诊断：验证气泡页面是否真实渲染（查询 DOM 内容 + 窗口矩形）
                    try:
                        import ctypes as _ct2
                        u32 = win32_user32
                        # 窗口矩形（确认在屏幕内）
                        class RECT(_ct2.Structure):
                            _fields_ = [("left", _ct2.c_long), ("top", _ct2.c_long),
                                        ("right", _ct2.c_long), ("bottom", _ct2.c_long)]
                        rect = RECT()
                        h = self._find_bubble_hwnd()
                        if h:
                            u32.GetWindowRect(h, _ct2.byref(rect))
                            screen_w = u32.GetSystemMetrics(0)
                            screen_h = u32.GetSystemMetrics(1)
                            log.info(f"Bubble rect: ({rect.left},{rect.top})-({rect.right},{rect.bottom}), screen: {screen_w}x{screen_h}")
                        # 页面渲染状态
                        self._safe_js(
                            "console.log('Bubble DOM check:', "
                            "document.getElementById('bubble-translation').textContent)"
                        )
                    except Exception as e:
                        log.debug(f"Bubble diagnostic failed: {e}")
                except Exception as e:
                    log.debug(f"Bubble re-push failed: {e}")
            import threading as _threading
            _threading.Timer(0.3, _re_push).start()
            
        except Exception as e:
            self._bubble_target = None
            log.debug(f"Bubble positioning failed: {e}")
            self._fallback_show_main(source_text, translation)
            return
        
        self._last_bubble_source = source_text or ""
        self._bubble_pinned = False
        self._bubble_controller.pinned = False
        self._bubble_drag_state = None
        # 长译文延长停留时间（5~20 秒）；朗读/悬停/钉住期间不自动隐藏
        stay_seconds = max(5.0, min(20.0, 4.0 + len(translation or "") / 40.0))
        self._arm_bubble_hide(stay_seconds)

        log.info(f"Bubble shown: source {redact_text(source_text)}, translation {redact_text(translation)}")
        log_debug_text("Bubble source", source_text)
        log_debug_text("Bubble translation", translation)

    def _arm_bubble_hide(self, delay: float) -> None:
        """按钉住/朗读/悬停状态决定是否启动自动隐藏计时。"""
        if self._bubble_pinned or self._bubble_speaking or self._bubble_hovered:
            self._bubble_controller.cancel()
            return
        self._bubble_controller.schedule(delay)

    def bubble_interacting(self, active: bool) -> None:
        """
        气泡交互状态（由气泡页面 JS 调用）
        - 鼠标悬停/选中内容时：暂停自动隐藏
        - 鼠标移开：恢复自动隐藏计时（若已钉住/朗读中则保持显示）
        """
        try:
            self._bubble_hovered = bool(active)
            if active or self._bubble_pinned or self._bubble_speaking:
                self._bubble_controller.cancel()
                log.debug("Bubble: auto-hide paused")
            else:
                if self._bubble_visible and self._bubble_timer is None:
                    self._bubble_controller.schedule(3.0)
                log.debug("Bubble: mouse left, auto-hide resumed")
        except Exception as e:
            log.debug(f"Bubble interacting error: {e}")

    def bubble_set_pinned(self, pinned: bool) -> dict:
        """钉住/取消钉住气泡（I5：钉住后不自动隐藏）"""
        self._bubble_pinned = bool(pinned)
        self._bubble_controller.pinned = self._bubble_pinned
        if not self._bubble_pinned:
            self._bubble_drag_state = None
        if self._bubble_pinned or self._bubble_speaking or self._bubble_hovered or not self._bubble_visible:
            self._bubble_controller.cancel()
        elif self._bubble_timer is None:
            self._bubble_controller.schedule(3.0)
        return {"success": True, "pinned": self._bubble_pinned}

    def bubble_drag_start(self) -> dict:
        """开始拖动钉住的气泡：记录光标与窗口物理坐标起点。"""
        if not getattr(self, "_bubble_pinned", False):
            return {"success": False, "error": "请先钉住气泡"}
        try:
            import ctypes
            from ctypes import wintypes
            hwnd = self._find_bubble_hwnd()
            if not hwnd:
                return {"success": False, "error": "气泡窗口不可用"}

            class POINT(ctypes.Structure):
                _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            pt = POINT()
            rect = RECT()
            if not win32_user32.GetCursorPos(ctypes.byref(pt)):
                return {"success": False, "error": "无法读取鼠标位置"}
            if not win32_user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return {"success": False, "error": "无法读取气泡位置"}

            scale = screen_scale_at(self, (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
            win_w = max(1, int(rect.right - rect.left))
            win_h = max(1, int(rect.bottom - rect.top))
            logical_w = getattr(self, "_bubble_logical_w", 0) or max(1, int(round(win_w / scale)))
            logical_h = getattr(self, "_bubble_logical_h", 0) or max(1, int(round(win_h / scale)))
            self._bubble_drag_state = {
                "hwnd": int(hwnd),
                "rel_x": (int(pt.x) - rect.left) / win_w,
                "rel_y": (int(pt.y) - rect.top) / win_h,
                "logical_w": int(logical_w), "logical_h": int(logical_h),
                "width": win_w, "height": win_h,
                "dpi": int(round(scale * 96)),
                "last_x": int(rect.left), "last_y": int(rect.top),
            }
            log.debug(f"Bubble drag start: cursor=({pt.x},{pt.y}) win=({rect.left},{rect.top}) "
                      f"logical={logical_w}x{logical_h} scale={scale:.2f}")
            return {"success": True}
        except Exception as e:
            self._bubble_drag_state = None
            log.debug(f"Bubble drag start failed: {e}")
            return {"success": False, "error": str(e)}

    def bubble_drag_move(self) -> dict:
        """按光标位置移动钉住的气泡，跨屏时按目标屏 DPI 重算物理尺寸。"""
        state = getattr(self, "_bubble_drag_state", None)
        if not state:
            return {"success": False}
        try:
            import ctypes
            from ctypes import wintypes
            hwnd = state["hwnd"]
            if not win32_user32.IsWindow(hwnd):
                self._bubble_drag_state = None
                return {"success": False}

            class POINT(ctypes.Structure):
                _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

            pt = POINT()
            if not win32_user32.GetCursorPos(ctypes.byref(pt)):
                return {"success": False}
            scale = screen_scale_at(self, int(pt.x), int(pt.y))
            new_w = max(1, int(round(state["logical_w"] * scale)))
            new_h = max(1, int(round(state["logical_h"] * scale)))
            new_x = int(round(int(pt.x) - state["rel_x"] * new_w))
            new_y = int(round(int(pt.y) - state["rel_y"] * new_h))

            vx, vy, vw, vh = virtual_screen_metrics(win32_user32)
            if vw > 0 and vh > 0:
                max_x = vx + max(0, vw - new_w)
                max_y = vy + max(0, vh - new_h)
                new_x = max(vx, min(new_x, max_x))
                new_y = max(vy, min(new_y, max_y))

            size_changed = (new_w != state["width"] or new_h != state["height"])
            # SWP_NOZORDER | SWP_NOACTIVATE；尺寸未变时加 SWP_NOSIZE 减少重绘
            flags = 0x0004 | 0x0010
            if not size_changed:
                flags |= 0x0001
            ok = win32_user32.SetWindowPos(
                hwnd, ctypes.c_void_p(0), int(new_x), int(new_y),
                int(new_w) if size_changed else 0,
                int(new_h) if size_changed else 0,
                flags)
            if ok and size_changed:
                log.info(f"Bubble DPI adaptive on drag: {state['width']}x{state['height']} -> "
                         f"{new_w}x{new_h} (dpi {state.get('dpi')}->{int(round(scale * 96))})")
                state["width"], state["height"] = new_w, new_h
                state["dpi"] = int(round(scale * 96))
            state["last_x"], state["last_y"] = int(new_x), int(new_y)
            return {"success": bool(ok), "x": int(new_x), "y": int(new_y),
                    "width": int(new_w), "height": int(new_h)}
        except Exception as e:
            log.debug(f"Bubble drag move failed: {e}")
            return {"success": False}

    def bubble_drag_end(self) -> dict:
        """结束气泡拖动并记录最终位置。"""
        state = getattr(self, "_bubble_drag_state", None)
        self._bubble_drag_state = None
        if not state:
            return {"success": False}
        try:
            import ctypes

            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            rect = RECT()
            x, y = int(state.get("last_x", 0)), int(state.get("last_y", 0))
            if win32_user32.GetWindowRect(state["hwnd"], ctypes.byref(rect)):
                x, y = int(rect.left), int(rect.top)
            log.info(f"Bubble dragged to ({x}, {y})")
            return {"success": True, "x": x, "y": y}
        except Exception as e:
            log.debug(f"Bubble drag end failed: {e}")
            return {"success": False}

    def bubble_set_speaking(self, speaking: bool) -> dict:
        """朗读状态同步：朗读期间保持气泡显示，结束后恢复自动隐藏。"""
        self._bubble_speaking = bool(speaking)
        if self._bubble_speaking or self._bubble_pinned or self._bubble_hovered or not self._bubble_visible:
            self._bubble_controller.cancel()
        elif self._bubble_timer is None:
            self._bubble_controller.schedule(3.0)
        log.debug(f"Bubble speaking: {self._bubble_speaking}")
        return {"success": True, "speaking": self._bubble_speaking}

    def retry_bubble(self) -> dict:
        """重试上一次气泡翻译（I5）"""
        text = self._last_bubble_source
        if not text or not text.strip():
            return {"success": False, "error": "没有可重试的原文"}
        result = self._translation_service.translate(text, on_chunk=None)
        if result.success:
            self.show_bubble(text, result.translated_text, keep_position=True)
            return {"success": True, "translation": result.translated_text}
        self.show_bubble_error(result.error_message or "翻译失败", keep_position=True)
        return {"success": False, "error": result.error_message}

    def show_bubble_error(self, message: str, keep_position: bool = False) -> None:
        """在气泡中显示错误信息；keep_position=True 时保持当前窗口位置"""
        if not self._bubble_window and hasattr(self, "ensure_bubble_window"):
            try:
                self.ensure_bubble_window()
            except Exception as e:
                log.debug(f"Ensure bubble window failed: {e}")
        if not self._bubble_window:
            return
        try:
            self._bubble_loaded_event.wait(timeout=1.5)
        except Exception:
            pass
        anchor = None
        in_place = False
        try:
            import ctypes
            from ctypes import wintypes
            if keep_position:
                hwnd = self._find_bubble_hwnd()
                if hwnd:
                    class RECT(ctypes.Structure):
                        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                    rect = RECT()
                    if win32_user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                        anchor = (int(rect.left), int(rect.top))
                        pt_x = (int(rect.left) + int(rect.right)) // 2
                        pt_y = (int(rect.top) + int(rect.bottom)) // 2
                        is_visible = getattr(win32_user32, "IsWindowVisible", lambda _h: 1)
                        in_place = bool(is_visible(hwnd))
            if anchor is None:
                class POINT(ctypes.Structure):
                    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]
                pt = POINT()
                win32_user32.GetCursorPos(ctypes.byref(pt))
                pt_x, pt_y = int(pt.x), int(pt.y)
        except Exception:
            anchor = None
            in_place = False
            pt_x, pt_y = 0, 0
        self._bubble_target = (pt_x, pt_y)
        self._sync_theme_to_window(self._bubble_window)
        self._safe_js(self._js_call("__setBubbleError", message))

        # 显示（保持在当前位置，或跟随鼠标）
        try:
            if in_place:
                # 已可见气泡原位显示错误：由 JS fitBubbleHeight -> resize_bubble 调整尺寸，
                # 不重新 ShowWindow/MoveWindow，也不重播 popIn 入场动画。
                x, y = anchor
                self._bubble_target = None
                self._bubble_visible = True
            else:
                if anchor is not None:
                    x, y = anchor
                else:
                    scale = screen_scale_at(self, pt_x, pt_y)
                    gap = int(round(16 * scale))
                    width = max(60, int(round((getattr(self, "_bubble_logical_w", 0) or 120) * scale)))
                    height = max(40, int(round((getattr(self, "_bubble_logical_h", 0) or 60) * scale)))
                    area_x, area_y, area_w, area_h = work_area_at(win32_user32, pt_x, pt_y)
                    x, y = clamp_into_area(pt_x + gap, pt_y + gap, width, height,
                                           area_x, area_y, area_w, area_h)
                if not self._win32_show_bubble(x, y):
                    try:
                        self._bubble_window.show()
                        self._bubble_window.restore()
                    except Exception:
                        pass
                self._bubble_target = None
                self._bubble_visible = True
        except Exception:
            self._bubble_target = None
        
        self._bubble_pinned = False
        self._bubble_controller.pinned = False
        self._bubble_speaking = False
        self._bubble_drag_state = None
        self._arm_bubble_hide(8.0)

    def _fallback_show_main(self, source_text: str, translation: str) -> None:
        """降级方案：气泡不可用时，显示主窗口并推送结果"""
        log.info("Fallback: showing main window with result")
        try:
            # 显示主窗口
            if self._window:
                try:
                    import main as main_module
                    token, hwnd = main_module._prepare_main_fade_in(self._window)
                    main_module._programmatic_show(self._window)
                    main_module._window_visible = True
                    main_module._finish_main_fade_in(self._window, token, hwnd)
                except Exception:
                    try:
                        self._window.show()
                        self._window.restore()
                    except Exception:
                        pass
                    try:
                        import main as main_module
                        main_module._window_visible = True
                    except Exception:
                        pass
                # 推送结果到主窗口
                self._push_selection_result(source_text, translation)
        except Exception as e:
            log.error(f"Fallback show main failed: {e}")

    def hide_bubble(self) -> None:
        """隐藏气泡窗口（同时停止气泡内正在进行的朗读）"""
        self._bubble_controller.cancel()
        # 通知气泡页面停止朗读并重置交互状态，避免窗口消失后声音仍在播放
        self._safe_js("window.__onBubbleHidden && window.__onBubbleHidden()")
        self._bubble_pinned = False
        self._bubble_controller.pinned = False
        self._bubble_speaking = False
        self._bubble_hovered = False
        self._bubble_drag_state = None

        # 用自维护状态判断，避免依赖 window.hidden（该属性不会随 show/hide 更新）
        if not self._bubble_visible:
            # 仍然尝试 Win32 隐藏（保险）
            self._win32_hide_bubble()
            return

        # Win32 隐藏（最可靠）
        hidden = self._win32_hide_bubble()
        if not hidden:
            # 兜底：pywebview 方法
            try:
                self._bubble_window.hide()
            except Exception as e:
                log.debug(f"pywebview bubble hide fallback failed: {e}")

        self._bubble_visible = False
        log.info("Bubble hidden")
