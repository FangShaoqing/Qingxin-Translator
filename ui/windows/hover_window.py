"""Hover translate button adapter (A2): Win32 bridge, worker and positioning."""

import threading

from core.logger import log
from ui.windows.dpi import (
    screen_scale_at,
    work_area_at,
    clamp_into_area,
)
from ui.windows.win32 import user32 as win32_user32, set_tool_window


class HoverWindowMixin:
    def _find_hover_btn_hwnd(self):
        """查找悬浮翻译按钮窗口的 Win32 句柄"""
        try:
            try:
                native = getattr(self._hover_btn_window, 'native', None)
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
            hwnd = user32.FindWindowW(None, "QingxinHoverBtn")
            if hwnd:
                return hwnd
        except Exception:
            return 0
        return 0

    def _win32_show_hover_btn(self, x: int, y: int) -> bool:
        """用 Win32 API 在鼠标位置旁显示悬浮翻译按钮

        注意：窗口在屏幕外创建后 WebView2 可能报告异常尺寸（如 120x1），
        不能依赖初始 GetWindowRect——直接用固定目标尺寸（与页面内容匹配）。
        v2 下坐标为物理像素；高 DPI 屏按钮物理尺寸 = 逻辑尺寸 × dpi/96（否则显示过小）。
        """
        try:
            import ctypes
            user32 = win32_user32
            hwnd = self._find_hover_btn_hwnd()
            if not hwnd:
                return False
            # 目标逻辑尺寸：窗口 56x28 = 卡片尺寸（与 100% DPI Skia 卡片一致）
            scale = screen_scale_at(self, x, y)
            logical = getattr(self, "_hover_btn_logical_size", None) or (56, 28)
            w = max(1, int(round(max(56, logical[0]) * scale)))
            h = max(1, int(round(max(28, logical[1]) * scale)))

            # 定位：按钮显示在鼠标右下方（选区末尾附近），超界则翻转
            ax, ay, aw, ah = work_area_at(user32, x, y)
            off_x = int(round(14 * scale))
            off_y = int(round(10 * scale))
            mx, my = x + off_x, y + off_y
            if mx + w > ax + aw:
                mx = x - w - off_x
            if my + h > ay + ah:
                my = y - h - off_y
            mx, my = clamp_into_area(mx, my, w, h, ax, ay, aw, ah)

            # 无任务栏按钮 + 不激活 + 清除 APPWINDOW
            set_tool_window(hwnd, no_activate=True)

            # 保持普通窗口 + Win11 系统圆角（四角真透明露桌面，与 tooltip/菜单一致；
            # 系统圆角自带的淡投影跟随系统主题）
            user32.ShowWindow(hwnd, 5)   # SW_SHOW
            user32.ShowWindow(hwnd, 9)   # SW_RESTORE
            user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0001 | 0x0002)  # TOPMOST
            user32.MoveWindow(hwnd, mx, my, w, h, True)
            try:
                if getattr(self, "_hover_btn_window", None):
                    self._hover_btn_window.evaluate_js(
                        "window.__playHoverBtnIn && window.__playHoverBtnIn()")
            except Exception:
                pass
            log.debug(f"Hover btn shown at ({mx}, {my}) size={w}x{h} scale={scale:.2f}")
            return True
        except Exception as e:
            log.debug(f"Win32 hover btn show failed: {e}")
            return False

    def _win32_hide_hover_btn(self) -> bool:
        """用 Win32 API 隐藏悬浮翻译按钮"""
        try:
            user32 = win32_user32
            hwnd = self._find_hover_btn_hwnd()
            if not hwnd:
                return False
            # 无任务栏按钮 + 不激活 + 清除 APPWINDOW（创建后立即隐藏时也生效）
            set_tool_window(hwnd, no_activate=True)
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
            return True
        except Exception as e:
            log.debug(f"Win32 hover btn hide failed: {e}")
            return False

    def resize_hover_btn(self, width: int, height: int) -> None:
        """按内容自适应调整悬浮翻译按钮窗口尺寸（JS 测量后调用，保持左上角）"""
        try:
            import ctypes
            user32 = win32_user32
            hwnd = self._find_hover_btn_hwnd()
            if not hwnd:
                return
            # 读取当前位置
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            rect = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            # 内容精确尺寸（含边框），最小兜底
            logical_w = max(int(width), 56)
            logical_h = max(int(height), 28)
            self._hover_btn_logical_size = (logical_w, logical_h)
            target = getattr(self, "_hover_btn_target", None)
            if target:
                tx, ty = target
            else:
                tx = (rect.left + rect.right) // 2
                ty = (rect.top + rect.bottom) // 2
            scale = screen_scale_at(self, tx, ty)
            w = max(1, int(round(logical_w * scale)))
            h = max(1, int(round(logical_h * scale)))
            user32.MoveWindow(hwnd, rect.left, rect.top, w, h, True)
            log.debug(f"Hover btn resize to {logical_w}x{logical_h} scale={scale:.2f} -> {w}x{h}")
        except Exception as e:
            log.debug(f"resize_hover_btn failed: {e}")
        finally:
            self._hover_btn_layout_event.set()

    def _start_hover_worker(self):
        """启动悬浮按钮 worker 线程（常驻、GetMessageW 阻塞消息循环）

        为什么需要独立线程 + GetMessageW 阻塞循环：
        1. probe_selection 的 SendInput Ctrl+C 在 WH_MOUSE_LL 钩子回调内注入不可靠
           （低级钩子回调中注入键击会被系统忽略/延迟 → 探测失败、按钮不显示），
           且会阻塞全局钩子回调导致系统卡顿；
        2. glass 窗口必须由【阻塞在 GetMessage 的线程】创建：DWM 合成 ULW 内容
           依赖窗口线程处于 GetMessage 等待状态（PeekMessage 轮询泵实测内容透明）。
        任务入队用 PostThreadMessage 唤醒 GetMessage。
        """
        try:
            if self._hover_worker_started:
                return
            import queue
            self._hover_queue = queue.Queue()
            self._hover_worker_started = True
            import ctypes
            from ctypes import wintypes
            u32 = win32_user32
            k32 = ctypes.windll.kernel32
            WAKE_MSG = 0x0400  # WM_USER
            self._hover_wake_msg = WAKE_MSG
            self._hover_worker_tid = [0]

            def _process_queue():
                """处理队列里积压的任务（取最新一次划词）"""
                try:
                    x, y = self._hover_queue.get_nowait()
                except Exception:
                    return
                try:
                    while True:
                        nx, ny = self._hover_queue.get_nowait()
                        x, y = nx, ny
                except Exception:
                    pass
                try:
                    import time as _t
                    # 等目标应用完成选区/复制状态稳定（不阻塞钩子回调）
                    _t.sleep(0.15)
                    # 关键：探测是否真的选中了文本——空白拖动/拖动窗口/桌面拖动都没有选区，
                    # Ctrl+C 探测（完成后恢复剪贴板），有内容才显示按钮
                    from core.selection_translator import selection_translator
                    selected = selection_translator.probe_selection()
                    if not selected:
                        log.debug("Hover btn suppressed: no text selected")
                        return
                    self._hover_btn_text = selected
                    # 100% 屏优先 PostMessage 到主窗口 UI 线程创建 Skia 卡片；
                    # 高 DPI 屏或 bridge 不可用时由 renderer 工厂选择 WebView2/Skia
                    shown = False
                    if self._screen_dpi_at(x, y) <= 100:
                        hwnd = getattr(self, "_hover_bridge_hwnd", 0)
                        msg = getattr(self, "_hover_glass_msg", 0)
                        if hwnd:
                            try:
                                win32_user32.PostMessageW(hwnd, msg, x, y)
                                shown = True
                            except Exception as e:
                                log.debug(f"hover glass post failed: {e}")
                    if not shown:
                        self._card_renderer.show_button(x, y)
                except Exception as e:
                    log.debug(f"hover worker task error: {e}")

            def _run():
                self._hover_worker_tid[0] = k32.GetCurrentThreadId()
                # 启动竞态兜底：首次入队可能发生在 tid 设置/唤醒消息之前，先处理一次
                _process_queue()
                msg = wintypes.MSG()
                while True:
                    # 阻塞等待消息（DWM 合成 ULW 内容要求窗口线程处于 GetMessage 等待）
                    r = u32.GetMessageW(ctypes.byref(msg), 0, 0, 0)
                    if r == 0:      # WM_QUIT
                        break
                    if r == -1:
                        log.debug("hover worker GetMessage failed")
                        continue
                    u32.TranslateMessage(ctypes.byref(msg))
                    u32.DispatchMessageW(ctypes.byref(msg))
                    # 每次消息后处理队列（唤醒消息/窗口消息都触发）
                    _process_queue()

            threading.Thread(target=_run, daemon=True, name="HoverBtnWorker").start()
            log.info("Hover button worker started")
        except Exception as e:
            log.warning(f"Hover worker start failed: {e}")

    def _wake_hover_worker(self):
        """投递任务并唤醒 worker 线程（GetMessage 阻塞中）"""
        try:
            u32 = win32_user32
            tid = getattr(self, "_hover_worker_tid", [0])[0]
            wake = getattr(self, "_hover_wake_msg", 0x0400)
            if tid:
                u32.PostThreadMessageW(tid, wake, 0, 0)
        except Exception:
            pass

    def show_hover_btn(self, x: int, y: int) -> None:
        """显示选区悬浮翻译按钮（鼠标拖选松开后由钩子调用），3 秒后自动隐藏

        仅做快速检查，实际 probe + 显示投递到 worker 线程——
        不在 WH_MOUSE_LL 钩子回调里执行 SendInput/窗口操作（不可靠且阻塞系统）。
        """
        try:
            # 菜单/tooltip 可见时不显示（避免遮挡）
            if self._tray_menu_visible() or self._tray_tooltip_visible:
                return
            # 排除应用自身窗口上的拖选（拖动标题栏/窗口等误触发）：
            # 鼠标位置若在应用任一窗口内（主窗口/气泡/菜单/tooltip/悬浮按钮），不显示
            if self._is_mouse_on_own_window(x, y):
                return
            self._start_hover_worker()
            if self._hover_queue is not None:
                self._hover_queue.put((x, y))
                self._wake_hover_worker()
        except Exception as e:
            log.debug(f"show_hover_btn error: {e}")

    def _ensure_glass_btn(self):
        """确保悬浮按钮 glass 窗口有效；失效（创建线程退出销毁）则重建

        注意：窗口必须由【有消息循环的线程】创建（MouseHookThread 等），
        否则 ULW 内容不合成（透明）；线程退出也会销毁窗口。
        """
        try:
            user32 = win32_user32
            if self._glass_btn is not None:
                hwnd = self._glass_btn.hwnd
                if hwnd and user32.IsWindow(hwnd):
                    return True
                # 窗口已销毁（如创建线程退出）：销毁旧对象重建
                try:
                    self._glass_btn.destroy()
                except Exception:
                    pass
                self._glass_btn = None
            # 注意：glass 按钮点击回调在 UI 线程（主窗口消息循环）执行——
            # 翻译必须放到独立线程，否则同步网络翻译会阻塞 UI 线程
            # （快捷键/托盘菜单/退出全部失效）。点击后立即隐藏按钮，翻译异步执行。
            def _glass_click():
                try:
                    self.hide_hover_btn()
                except Exception:
                    pass
                threading.Thread(target=self.hover_btn_clicked, daemon=True,
                                 name="GlassClickTranslate").start()
            from core.glass_card import GlassCard
            self._glass_btn = GlassCard("QingxinGlassBtn", on_click=_glass_click)
            ok = self._glass_btn.create(120, 70)
            log.info(f"Hover btn (glass) recreated hwnd={self._glass_btn.hwnd}")
            return bool(ok)
        except Exception as e:
            log.debug(f"ensure glass btn failed: {e}")
            return False

    def _is_mouse_on_own_window(self, x: int, y: int) -> bool:
        """判断屏幕坐标 (x, y) 是否落在应用自身窗口内（排除误触发）

        注意：WebView2 内容窗口属于渲染子进程（PID 不同），不能按 PID 判断。
        改为沿父窗口链向上查找，判断是否属于应用任一顶层窗口的后代。
        """
        try:
            import ctypes
            from ctypes import wintypes
            user32 = win32_user32
            # WindowFromPoint 需要 POINT 结构（按值传参）
            class POINT(ctypes.Structure):
                _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]
            pt = POINT(x, y)
            hwnd = user32.WindowFromPoint(pt)
            if not hwnd:
                return False
            # 应用自身顶层窗口集合
            own_tops = set()
            for w in (self._window, self._bubble_window, self._tray_menu_window,
                      self._tray_tooltip_window, self._hover_btn_window):
                if w is None:
                    continue
                h = self._window_hwnd_of(w)
                if h:
                    own_tops.add(h)
            # 沿父链向上（最多 20 层），判断是否属于应用顶层窗口的后代
            cur = hwnd
            for _ in range(20):
                if cur in own_tops:
                    return True
                cur = user32.GetAncestor(cur, 1)  # GA_PARENT
                if not cur:
                    break
            return False
        except Exception:
            return False

    def _window_hwnd_of(self, window) -> int:
        """获取 pywebview 窗口对象的 Win32 句柄"""
        try:
            native = getattr(window, 'native', None)
            if native is not None:
                handle = getattr(native, 'Handle', None)
                if handle is not None:
                    try:
                        return handle.ToInt64()
                    except Exception:
                        return int(handle)
            return 0
        except Exception:
            return 0

    def hide_hover_btn(self) -> None:
        """隐藏选区悬浮翻译按钮（Skia 与 WebView2 两种都隐藏）"""
        try:
            if self._hover_btn_timer:
                try:
                    self._hover_btn_timer.cancel()
                except Exception:
                    pass
                self._hover_btn_timer = None
            self._hover_btn_visible = False
            if self._glass_btn is not None:
                try:
                    self._glass_btn.hide()
                except Exception:
                    pass
            if self._hover_btn_window:
                self._win32_hide_hover_btn()
        except Exception as e:
            log.debug(f"hide_hover_btn error: {e}")

    def start_main_hover_bridge(self, window):
        """子类化主窗口 WndProc，用自定义消息在 UI 线程创建/显示 glass 按钮

        ULW 内容合成要求窗口创建线程具备 UI 线程环境（GetMessage 循环 + DWM 协调）：
        - worker 线程创建实测内容透明
        - evaluate_js 的 js_api 回调在 pywebview bridge 线程（也透明）
        - pywebview UI 线程（on_started 回调）实测 white=1158 正常
        方案：worker 探测成功后 PostMessage(主窗口, WM_USER+10, x, y)，
        主窗口 UI 线程消息循环收到后由本 WndProc 处理 → 在 UI 线程创建 glass。
        只处理自定义消息，其余全部转发 WinForms 原窗口过程（不影响 pywebview）。
        """
        try:
            # on_started 线程可能早于主窗口原生句柄创建，先等主窗口真正显示
            try:
                if not window.events.shown.wait(timeout=5):
                    log.warning("Hover bridge: main window shown timeout")
            except Exception:
                pass
            import ctypes
            from ctypes import wintypes
            u32 = ctypes.WinDLL('user32')
            u32.SetWindowLongPtrW.restype = ctypes.c_longlong
            u32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_longlong]
            u32.GetWindowLongPtrW.restype = ctypes.c_longlong
            u32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            u32.CallWindowProcW.restype = ctypes.c_longlong
            u32.CallWindowProcW.argtypes = [ctypes.c_longlong, wintypes.HWND, wintypes.UINT,
                                            wintypes.WPARAM, wintypes.LPARAM]

            GWLP_WNDPROC = -4
            WM_HOVER_GLASS = 0x0400 + 10  # WM_USER+10（悬浮按钮）
            WM_MENU_GLASS = 0x0400 + 11   # WM_USER+11（托盘菜单）
            WM_TIP_GLASS = 0x0400 + 12    # WM_USER+12（托盘 tooltip）
            WM_SHOW_MAIN = 0x0400 + 13    # WM_USER+13（单实例唤起主窗口）
            WM_SYSCOMMAND = 0x0112
            SC_MINIMIZE = 0xF020
            SC_RESTORE = 0xF120
            self._hover_glass_msg = WM_HOVER_GLASS
            self._hover_menu_msg = WM_MENU_GLASS
            self._hover_tip_msg = WM_TIP_GLASS
            self._hover_show_msg = WM_SHOW_MAIN

            hwnd = self._window_hwnd_of(window)
            if not hwnd:
                log.warning("Hover bridge: main hwnd not found")
                return
            try:
                from ui.windows.win32 import ensure_minimize_box
                ensure_minimize_box(hwnd)
            except Exception:
                pass
            old_proc = u32.GetWindowLongPtrW(hwnd, GWLP_WNDPROC)
            if not old_proc:
                log.warning("Hover bridge: GetWindowLongPtrW failed")
                return
            self._hover_bridge_old = old_proc

            WNDPROC = ctypes.WINFUNCTYPE(
                ctypes.c_longlong, wintypes.HWND, wintypes.UINT,
                wintypes.WPARAM, wintypes.LPARAM)

            def _proc(h, msg, wparam, lparam):
                if msg == WM_SYSCOMMAND and not getattr(self, "_main_anim_passthrough", False):
                    try:
                        cmd = int(wparam) & 0xFFF0
                        if cmd == SC_MINIMIZE and u32.IsWindowVisible(h) and not u32.IsIconic(h):
                            if self._begin_main_minimize_animation():
                                return 0
                        elif cmd == SC_RESTORE and u32.IsIconic(h):
                            if self._begin_main_restore_animation():
                                return 0
                    except Exception as e:
                        log.debug(f"main syscommand animation hook error: {e}")
                if msg == WM_SHOW_MAIN:
                    try:
                        threading.Thread(target=self.activate_main_window,
                                         daemon=True, name="SingleInstanceShow").start()
                    except Exception as e:
                        log.debug(f"single instance show dispatch error: {e}")
                    return 0
                if msg == WM_HOVER_GLASS:
                    try:
                        if not self._card_renderer.show_button(int(wparam), int(lparam)):
                            log.warning("Hover button failed in bridge")
                        return 0
                    except Exception as e:
                        log.debug(f"hover bridge error: {e}")
                if msg == WM_MENU_GLASS:
                    try:
                        if not self._card_renderer.show_menu(int(wparam), int(lparam)):
                            log.warning("Tray menu failed in bridge")
                        return 0
                    except Exception as e:
                        log.debug(f"menu bridge error: {e}")
                if msg == WM_TIP_GLASS:
                    try:
                        tip_text = getattr(self, "_pending_tip_text", "") or "青欣翻译"
                        if not self._card_renderer.show_tooltip(
                                int(wparam), int(lparam), tip_text):
                            log.warning("Tray tooltip failed in bridge")
                        return 0
                    except Exception as e:
                        log.debug(f"tip bridge error: {e}")
                return u32.CallWindowProcW(self._hover_bridge_old, h, msg, wparam, lparam)

            self._hover_bridge_proc = WNDPROC(_proc)  # 保持引用防 GC
            new_addr = ctypes.cast(self._hover_bridge_proc, ctypes.c_void_p).value
            if not u32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, new_addr):
                log.warning("Hover bridge: SetWindowLongPtrW failed")
                return
            self._hover_bridge_hwnd = hwnd
            log.info("Hover bridge started (WM_USER+10 subclass)")
        except Exception as e:
            log.warning(f"Hover bridge init failed: {e}")

    def hover_bridge_show(self, x: int, y: int) -> None:
        """由主窗口 JS 调用（pywebview 主线程执行）——在主线程显示悬浮按钮

        ULW 内容合成要求窗口创建线程具备 pywebview UI 线程环境
        （GetMessage 循环 + DWM 合成协调），worker 线程实测内容透明。
        """
        try:
            if not self._card_renderer.show_button(x, y):
                log.warning("Hover button failed (js bridge)")
        except Exception as e:
            log.debug(f"hover_bridge_show error: {e}")
