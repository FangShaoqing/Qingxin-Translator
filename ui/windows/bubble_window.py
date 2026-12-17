"""Bubble window adapter (A2): Win32 positioning and lifecycle for selection bubble."""

from core.logger import log, redact_text, log_debug_text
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
            
            # 移动窗口：读取当前尺寸（JS 已 resize 后的值），避免显示时闪大气泡
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            rect = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w <= 0 or h <= 0:
                w, h = 120, 60
            
            moved = user32.MoveWindow(hwnd, x, y, w, h, True)
            # 圆角窗口区域（四角透明，只留卡片——与 tooltip 一致）
            self._apply_round_region(hwnd, w, h)
            log.info(f"Bubble moved to ({x}, {y}) size={w}x{h}, ok={moved}")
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
            # CSS → 物理像素（按气泡中心所在屏 DPI 缩放）
            scale = self._screen_dpi_at(
                rect.left + max(width, 1) // 2,
                rect.top + max(height, 1) // 2) / 96.0
            phys_w = max(60, int(round(width * scale)))
            phys_h = max(40, int(round(height * scale)))
            # 调整尺寸（保持左上角不变）
            ok = user32.MoveWindow(hwnd, rect.left, rect.top, phys_w, phys_h, True)
            # 圆角窗口区域随尺寸更新（四角透明，只留卡片）
            self._apply_round_region(hwnd, phys_w, phys_h)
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

    def show_bubble(self, source_text: str, translation: str) -> None:
        """在鼠标附近显示翻译气泡，5 秒后自动隐藏；气泡不可用时降级到主窗口显示"""
        if not self._bubble_window:
            log.warning("Bubble window not available, falling back to main window")
            self._fallback_show_main(source_text, translation)
            return
        
        # 取消之前的自动隐藏定时器
        if self._bubble_timer:
            self._bubble_timer.cancel()
            self._bubble_timer = None
        self._bubble_pinned = False
        self._bubble_controller.pinned = False
        self._bubble_speaking = False

        # 推送内容到气泡（统一 JSON 序列化）
        self._bubble_layout_event.clear()
        self._sync_theme_to_window(self._bubble_window)
        content_js = self._js_call("__setBubbleContent", source_text, translation)
        self._safe_js(content_js)

        # 等待 JS 端 fitBubbleHeight 调用 resize_bubble 完成布局（带超时兜底）
        self._bubble_layout_event.wait(timeout=0.35)
        
        # 定位到鼠标位置（优先使用热键触发瞬间记录的位置）
        try:
            import ctypes
            from ctypes import wintypes
            
            if self._bubble_pos:
                # 使用触发时记录的位置（用户选中文本时的鼠标位置）
                pt_x, pt_y = self._bubble_pos
                self._bubble_pos = None  # 用完即清
            else:
                # 兜底：获取当前鼠标位置
                class POINT(ctypes.Structure):
                    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]
                pt = POINT()
                win32_user32.GetCursorPos(ctypes.byref(pt))
                pt_x, pt_y = pt.x, pt.y
            
            # 气泡窗口当前尺寸（JS 自适应后的尺寸，用于边界翻转判断）
            width = 120
            height = 60
            try:
                bubble_hwnd = self._find_bubble_hwnd()
                if bubble_hwnd:
                    class _RECT(ctypes.Structure):
                        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                    _rect = _RECT()
                    if win32_user32.GetWindowRect(bubble_hwnd, ctypes.byref(_rect)):
                        w_now = _rect.right - _rect.left
                        h_now = _rect.bottom - _rect.top
                        if w_now > 0 and h_now > 0:
                            width, height = w_now, _rect.bottom - _rect.top
            except Exception:
                pass

            # 屏幕尺寸
            screen_w = win32_user32.GetSystemMetrics(0)
            screen_h = win32_user32.GetSystemMetrics(1)
            
            # 默认放在鼠标右下（偏移 16px），超界则翻转到左侧/上方
            x = pt_x + 16
            y = pt_y + 16
            if x + width > screen_w:
                x = pt_x - width - 16
            if y + height > screen_h:
                y = pt_y - height - 16
            x = max(0, x)
            y = max(0, y)
            
            # 用 Win32 显示 + 定位（最可靠，不依赖 pywebview 事件）
            if not self._win32_show_bubble(x, y):
                # 兜底：pywebview 方法
                try:
                    self._bubble_window.show()
                    self._bubble_window.restore()
                    self._bubble_window.move(x, y)
                except Exception as e:
                    log.debug(f"pywebview bubble show fallback failed: {e}")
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
            log.debug(f"Bubble positioning failed: {e}")
            self._fallback_show_main(source_text, translation)
            return
        
        self._last_bubble_source = source_text or ""
        self._bubble_pinned = False
        self._bubble_controller.pinned = False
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
        if self._bubble_pinned or self._bubble_speaking or self._bubble_hovered or not self._bubble_visible:
            self._bubble_controller.cancel()
        elif self._bubble_timer is None:
            self._bubble_controller.schedule(3.0)
        return {"success": True, "pinned": self._bubble_pinned}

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
            self.show_bubble(text, result.translated_text)
            return {"success": True, "translation": result.translated_text}
        self.show_bubble_error(result.error_message or "翻译失败")
        return {"success": False, "error": result.error_message}

    def show_bubble_error(self, message: str) -> None:
        """在气泡中显示错误信息"""
        if not self._bubble_window:
            return
        self._sync_theme_to_window(self._bubble_window)
        self._safe_js(self._js_call("__setBubbleError", message))
        
        # 显示（保持在当前位置，或居中屏幕）
        try:
            import ctypes
            from ctypes import wintypes
            class POINT(ctypes.Structure):
                _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]
            pt = POINT()
            win32_user32.GetCursorPos(ctypes.byref(pt))
            if not self._win32_show_bubble(pt.x + 16, pt.y + 16):
                try:
                    self._bubble_window.show()
                    self._bubble_window.restore()
                except Exception:
                    pass
            self._bubble_visible = True
        except Exception:
            pass
        
        self._bubble_pinned = False
        self._bubble_controller.pinned = False
        self._bubble_speaking = False
        self._arm_bubble_hide(8.0)

    def _fallback_show_main(self, source_text: str, translation: str) -> None:
        """降级方案：气泡不可用时，显示主窗口并推送结果"""
        log.info("Fallback: showing main window with result")
        try:
            # 显示主窗口
            if self._window:
                try:
                    self._window.show()
                    self._window.restore()
                except Exception:
                    pass
                # 同步主窗口状态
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
