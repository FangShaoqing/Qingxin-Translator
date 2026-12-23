"""
Qingxin Translator - Python/JS API Bridge
pywebview API 桥接模块
"""

import json
import threading
import time
from typing import Optional, List

import webview
from ui.windows import (
    WindowManager, CardRendererFactory, BubbleController, TrayController,
    HoverButtonController, user32 as win32_user32,
)
from app.config import config
from app.constants import APP_NAME, APP_VERSION
from core.clipboard import set_clipboard_text
from core.logger import log, redact_text, log_debug_text
from core.llm_translator import llm_translator
from models.database import init_db, close_db
from services.translation import TranslationService
from services.settings import SettingsService
from services.records import HistoryService, FavoriteService
from services.backup import BackupService
from services.update import UpdateService
from services.billing import BillingService
from core.provider_catalog import (
    PROVIDERS, auth_headers, balance_request, detect_provider, get_provider_meta,
    list_providers, lookup_model_pricing, parse_balance,
    parse_token_plan_quota, token_plan_requests, token_plan_price_options,
    PRICING_UPDATED, provider_name,
)
from app.errors import ERROR_MESSAGES, localize_error_message
from app.validation import validate_api_url


from ui.windows.bubble_window import BubbleWindowMixin
from ui.windows.tray_window import TrayWindowMixin
from ui.windows.hover_window import HoverWindowMixin


class _StreamChunkPusher:
    """流式分块合并器：首块立即推送，之后每 interval 秒合并推送一次。"""

    def __init__(self, emit, interval: float = 0.04, clock=None):
        self._emit = emit
        self._interval = float(interval)
        self._clock = clock or time.monotonic
        self._buffer = []
        self._first_flushed = False
        self._last_flush = None

    def push(self, chunk: str) -> None:
        if not chunk:
            return
        self._buffer.append(chunk)
        now = self._clock()
        if (not self._first_flushed or self._last_flush is None
                or now - self._last_flush >= self._interval):
            self.flush(now)

    def flush(self, now=None) -> None:
        if not self._buffer:
            return
        text = "".join(self._buffer)
        self._buffer.clear()
        self._first_flushed = True
        self._last_flush = self._clock() if now is None else now
        try:
            self._emit(text)
        except Exception:
            pass


class Api(BubbleWindowMixin, TrayWindowMixin, HoverWindowMixin):
    """Python与JS通信的API类"""

    def __init__(self, config_store=None, translation_service=None,
                 settings_service=None, history_service=None,
                 favorite_service=None, backup_service=None, update_service=None,
                 billing_service=None):
        self._window = None
        self._main_logical_size = None
        # True while our own programmatic minimize/restore runs (WndProc passthrough)
        self._main_anim_passthrough = False
        self._bubble_window = None
        self._tray_menu_window = None
        self._aux_factory = None
        self._hotkey_manager = None
        self._bubble_timer = None
        self._bubble_visible = False  # 自维护气泡可见状态
        self._bubble_pos = None       # 热键触发瞬间记录的鼠标位置 (x, y)
        self._bubble_transparent = False  # 气泡窗口不透明（真透明在 WebView2 不可靠，渲染成黑底）
        self._bubble_pinned = False
        self._bubble_speaking = False
        self._bubble_hovered = False
        self._bubble_drag_state = None
        self._bubble_logical_w = 0
        self._bubble_logical_h = 0
        self._bubble_target = None
        self._tray_menu_logical_size = None
        self._tray_menu_target = None
        self._tray_tooltip_logical_size = None
        self._tray_tooltip_target = None
        self._hover_btn_logical_size = None
        self._hover_btn_target = None
        self._last_bubble_source = ""
        self._tray_tooltip_window = None
        self._tray_tooltip_timer = None
        self._tray_tooltip_visible = False
        self._tray_tooltip_anchor = None
        self._tray_tooltip_pos = None
        self._tray_tooltip_shown_at = 0.0
        # 选区悬浮翻译按钮
        self._hover_btn_window = None
        self._hover_btn_timer = None
        self._hover_btn_visible = False
        self._hover_btn_pos = None
        # 最近一次划词翻译活动时间（剪贴板监听防双触发）
        self._last_selection_ts = 0.0
        # Skia 自绘卡片（惰性创建）
        self._glass_btn = None
        self._glass_tip = None
        self._glass_menu = None          # Skia 托盘菜单
        self._glass_menu_items = []      # 菜单数据
        self._glass_menu_rows = []       # 布局行（hover 命中用）
        self._glass_menu_hover_idx = -1  # 当前 hover 项（注意：勿与 _glass_menu_hover 方法重名）
        self._glass_menu_action = None   # 动作分发函数
        # 悬浮按钮 worker 线程（probe/显示不阻塞鼠标钩子回调；窗口创建在有消息循环的线程）
        self._hover_queue = None
        self._hover_worker_started = False
        # 组合根注入的服务（缺省时按默认适配器构造）
        self._config = config_store or config
        self._favorite_service = favorite_service or FavoriteService()
        self._history_service = history_service or HistoryService(
            config_store=self._config, favorite_service=self._favorite_service)
        self._billing_service = billing_service or BillingService(
            config_store=self._config)
        self._translation_service = translation_service or TranslationService(
            config_store=self._config,
            history_sink=self._history_service.add_async,
            auto_copy=self._auto_copy_result,
            usage_sink=self._billing_service.record_result,
        )
        self._settings_service = settings_service or SettingsService(
            config_store=self._config,
            startup_check=self._is_startup_registered,
            startup_setter=self._set_startup_registered,
        )
        self._backup_service = backup_service or BackupService(
            config_store=self._config,
            close_db=close_db, init_db=init_db,
            reload_config=self._config.load,
        )
        self._update_service = update_service or UpdateService(
            on_quit=self._quit_for_update)
        self._translate_cancels = {}
        self._translate_lock = threading.Lock()
        # 前端布局握手事件（替代固定 sleep，带超时兜底）
        self._bubble_layout_event = threading.Event()
        self._tray_menu_ready_event = threading.Event()
        self._tooltip_layout_event = threading.Event()
        self._hover_btn_ready = False
        self._hover_btn_ready_event = threading.Event()
        self._hover_btn_layout_event = threading.Event()
        # 惰性窗口页面加载完成事件
        self._bubble_loaded_event = threading.Event()
        self._tray_menu_loaded_event = threading.Event()
        self._tray_tooltip_loaded_event = threading.Event()
        self._hover_btn_loaded_event = threading.Event()
        # 桌面外壳适配器（A2/A3）：Win32 指标、卡片渲染选择与窗口控制器集中到 ui/windows
        self._windows = WindowManager()
        self._card_renderer = CardRendererFactory(self)
        self._bubble_controller = BubbleController(self)
        self._tray_controller = TrayController(self)
        self._hover_controller = HoverButtonController(self)

    def configure_services(self, config_store=None, translation_service=None,
                           settings_service=None, history_service=None,
                           favorite_service=None, backup_service=None,
                           update_service=None, billing_service=None):
        """Composition root (main.py) 显式注入依赖；未提供的保持现有实例。"""
        if favorite_service is not None:
            self._favorite_service = favorite_service
        if history_service is not None:
            self._history_service = history_service
        if billing_service is not None:
            self._billing_service = billing_service
        if translation_service is not None:
            self._translation_service = translation_service
        if settings_service is not None:
            self._settings_service = settings_service
        if backup_service is not None:
            self._backup_service = backup_service
        if update_service is not None:
            self._update_service = update_service
        return self

    @staticmethod
    def _is_startup_registered() -> bool:
        try:
            from core.startup_manager import is_launch_at_startup
            return bool(is_launch_at_startup())
        except Exception:
            return False

    def _set_startup_registered(self, enable: bool) -> bool:
        from core.startup_manager import set_launch_at_startup
        return bool(set_launch_at_startup(enable, config_store=self._config))

    def _quit_for_update(self):
        try:
            import main as main_module
            threading.Thread(target=main_module._quit_app, daemon=True).start()
        except Exception as e:
            log.warning(f"Quit for update failed: {e}")

    def _screen_dpi_at(self, x: int, y: int) -> int:
        """返回屏幕坐标 (x, y) 所在显示器的 DPI（委托 WindowManager）"""
        return self._windows.screen_dpi_at(x, y)
    
    def _capture_mouse_pos(self):
        """记录当前鼠标位置（热键触发瞬间调用，供翻译完成后定位气泡）"""
        try:
            import ctypes
            from ctypes import wintypes
            class POINT(ctypes.Structure):
                _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]
            pt = POINT()
            win32_user32.GetCursorPos(ctypes.byref(pt))
            self._bubble_pos = (pt.x, pt.y)
            log.info(f"Mouse position captured: {self._bubble_pos}")
        except Exception as e:
            log.debug(f"Capture mouse pos failed: {e}")
            self._bubble_pos = None
        
    def set_window(self, window):
        """设置pywebview窗口引用"""
        self._window = window

    def set_aux_window_factory(self, factory):
        """注入辅助窗口惰性工厂（composition root 调用）。"""
        self._aux_factory = factory

    def ensure_bubble_window(self):
        if self._bubble_window is not None:
            return self._bubble_window
        if self._aux_factory is None:
            return None
        try:
            return self._aux_factory.ensure_bubble()
        except Exception as e:
            log.warning(f"ensure_bubble_window failed: {e}")
            return None

    def ensure_tray_menu_window(self):
        if self._tray_menu_window is not None:
            return self._tray_menu_window
        if self._aux_factory is None:
            return None
        try:
            return self._aux_factory.ensure_tray_menu()
        except Exception as e:
            log.warning(f"ensure_tray_menu_window failed: {e}")
            return None

    def ensure_tray_tooltip_window(self):
        if self._tray_tooltip_window is not None:
            return self._tray_tooltip_window
        if self._aux_factory is None:
            return None
        try:
            return self._aux_factory.ensure_tray_tooltip()
        except Exception as e:
            log.warning(f"ensure_tray_tooltip_window failed: {e}")
            return None

    def ensure_hover_btn_window(self):
        if self._hover_btn_window is not None:
            return self._hover_btn_window
        if self._aux_factory is None:
            return None
        try:
            return self._aux_factory.ensure_hover_btn()
        except Exception as e:
            log.warning(f"ensure_hover_btn_window failed: {e}")
            return None

    def start_main_dpi_follow(self, window):
        """主窗口跨屏 DPI 自适应（per-monitor v2 下调用）

        轮询检测窗口中心所在屏 DPI，跨屏时物理尺寸 = 逻辑尺寸 × dpi/96，
        并保持鼠标在窗口内的相对位置（拖动跨屏瞬间鼠标不脱离标题栏）：
        - 内容 1:1 渲染（unaware 的 DWM 位图缩放会模糊）
        - 实时调整（无拖动检测延迟，否则拖动跨屏后窗口保持旧尺寸会缩小/偏移）
        不用 WM_DPICHANGED 子类化：pywebview/WinForms 自身已处理第一次缩放，
        子类化会导致二次缩放（建议值翻倍/减半）。
        """
        try:
            import ctypes
            from ctypes import wintypes
            u32 = win32_user32
            shcore = ctypes.WinDLL('shcore')
            class POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            stop = threading.Event()

            def _follow():
                last_dpi = None
                logical_w = None
                logical_h = None
                while not stop.wait(0.12):
                    try:
                        if window is None:
                            continue
                        hwnd = self._window_hwnd_of(window)
                        if not hwnd:
                            continue
                        rect = RECT()
                        if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
                            continue
                        # 窗口中心点所在屏的 DPI
                        cx = (rect.left + rect.right) // 2
                        cy = (rect.top + rect.bottom) // 2
                        mon = u32.MonitorFromPoint(POINT(cx, cy), 2)
                        dx, dy = wintypes.UINT(), wintypes.UINT()
                        dpi = 96
                        if shcore.GetDpiForMonitor(mon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                            dpi = int(dx.value)
                        cur_w = rect.right - rect.left
                        cur_h = rect.bottom - rect.top
                        if last_dpi is not None and dpi != last_dpi and logical_w:
                            # 跨屏：按旧逻辑基准 × 新 dpi/96 调整物理尺寸
                            new_w = max(100, int(round(logical_w * dpi / 96)))
                            new_h = max(60, int(round(logical_h * dpi / 96)))
                            try:
                                pt = POINT()
                                u32.GetCursorPos(ctypes.byref(pt))
                                inside = (rect.left <= pt.x < rect.right
                                          and rect.top <= pt.y < rect.bottom)
                                if inside and cur_w > 0 and cur_h > 0:
                                    # 保持鼠标在窗口内的相对位置（拖动跨屏不脱离标题栏）
                                    rel_x = (pt.x - rect.left) / cur_w
                                    rel_y = (pt.y - rect.top) / cur_h
                                    new_left = int(pt.x - rel_x * new_w)
                                    new_top = int(pt.y - rel_y * new_h)
                                else:
                                    new_left, new_top = int(rect.left), int(rect.top)
                                u32.MoveWindow(hwnd, new_left, new_top, new_w, new_h, True)
                                log.info(f"Main window DPI adaptive: {last_dpi}->{dpi}, "
                                         f"resize {new_w}x{new_h} at ({new_left},{new_top})")
                            except Exception as e:
                                log.debug(f"Main window DPI adaptive resize failed: {e}")
                            last_dpi = dpi
                            continue  # 下一轮用新尺寸更新逻辑基准
                        # 同 DPI：逻辑基准 = 当前物理 / (dpi/96)（跟随用户手动调整）
                        last_dpi = dpi
                        logical_w = cur_w * 96 / dpi
                        logical_h = cur_h * 96 / dpi
                    except Exception as e:
                        log.debug(f"Main DPI follow error: {e}")
            threading.Thread(target=_follow, daemon=True, name="MainDpiFollow").start()
            log.info("Main window DPI follow started")
        except Exception as e:
            log.warning(f"Main window DPI follow init failed: {e}")

    
    def set_bubble_window(self, window):
        """设置划词翻译气泡窗口引用"""
        self._bubble_window = window
    
    def set_tray_menu_window(self, window):
        """设置自定义托盘菜单窗口引用"""
        self._tray_menu_window = window
    
    def set_tray_tooltip_window(self, window):
        """设置自定义托盘 tooltip 窗口引用"""
        self._tray_tooltip_window = window
        self._tray_tooltip_timer = None
    
    def set_hover_btn_window(self, window):
        """设置选区悬浮翻译按钮窗口引用"""
        self._hover_btn_window = window
    
    # ========== 划词翻译气泡 ==========

    @staticmethod
    def _js_call(func_name: str, *args) -> str:
        """构造带 JSON 序列化参数的 JS 调用，避免任意文本破坏或注入 evaluate_js。"""
        args_js = ", ".join(json.dumps(arg, ensure_ascii=False) for arg in args)
        return f"window.{func_name} && window.{func_name}({args_js})"

    def _safe_js(self, code: str):
        """向气泡窗口安全推送 JS（失败静默）"""
        if not self._bubble_window:
            return
        try:
            self._bubble_window.evaluate_js(code)
        except Exception as e:
            log.debug(f"Bubble evaluate_js failed: {e}")
    
    
    
    




    
    
    
    
    def download_update(self) -> dict:
        """后台下载更新安装包（仅使用 check_update 记录的可信地址与 SHA-256）"""
        return self._update_service.download_update(
            on_done=lambda path: self._safe_update_js(self._js_call("__onUpdateDownloaded", path)),
            on_error=lambda msg: self._safe_update_js(self._js_call("__onUpdateDownloadFailed", msg)),
            on_progress=lambda payload: self._safe_update_js(
                self._js_call("__onUpdateDownloadProgress", payload)),
            on_cancelled=lambda: self._safe_update_js(
                self._js_call("__onUpdateDownloadCancelled")),
        )

    def cancel_update_download(self) -> dict:
        """取消正在进行的更新下载"""
        return self._update_service.cancel_download()

    def _safe_update_js(self, code: str):
        """向主窗口推送 JS（失败静默）"""
        try:
            if self._window:
                self._window.evaluate_js(code)
        except Exception as e:
            log.debug(f"Update evaluate_js failed: {e}")

    def install_update(self, now: bool) -> dict:
        """安装已下载的更新（now=True 立即覆盖安装并重启，False 退出时安装）"""
        return self._update_service.install_update(now)

    def get_app_info(self) -> dict:
        """获取应用信息"""
        import sys
        # 仅开发环境（未打包）标记，用于显示诊断功能
        is_dev = not getattr(sys, 'frozen', False)
        return {
            "name": APP_NAME,
            "version": APP_VERSION,
            "is_dev": is_dev
        }
    
    def open_log_file(self) -> dict:
        """
        打开日志文件（仅开发环境可用，用于反馈 BUG）
        正式打包版本返回失败，不暴露此功能
        """
        import sys
        if getattr(sys, 'frozen', False):
            return {"success": False, "error": "开发环境专用功能"}
        
        try:
            import os
            from core.logger import log
            log_file = log.get_log_file()
            if os.path.exists(str(log_file)):
                os.startfile(str(log_file))  # 用默认文本编辑器打开
                return {"success": True}
            return {"success": False, "error": "日志文件不存在"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_logs(self, count: int = 300, keyword: str = "") -> dict:
        """获取日志尾部内容（应用内日志查看器使用，仅开发环境——正式版不暴露诊断功能）"""
        import sys
        if getattr(sys, 'frozen', False):
            return {"success": False, "error": "开发环境专用功能"}
        try:
            from core.logger import log
            log_file = log.get_log_file()
            if not log_file.exists():
                return {"success": True, "lines": [], "error": "日志文件不存在"}
            # 读取文件尾部（避免大文件全量读取）
            with open(log_file, "r", encoding="utf-8", errors="ignore") as f:
                # 读取最后 count*2 行（粗读，再截取）
                lines = f.readlines()
            lines = [l.rstrip("\n") for l in lines]
            if keyword:
                kw = keyword.lower()
                lines = [l for l in lines if kw in l.lower()]
            tail = lines[-count:] if count > 0 else lines
            return {"success": True, "lines": tail}
        except Exception as e:
            log.error(f"get_logs failed: {e}")
            return {"success": False, "error": str(e)}

    def clear_logs(self) -> dict:
        """清空日志文件（本地敏感数据留存治理入口）"""
        try:
            from core.logger import log as app_log
            app_log.clear_log_file()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def copy_text(self, text: str) -> dict:
        """复制文本到剪贴板（日志查看器/复制按钮使用）"""
        try:
            if not set_clipboard_text(text or ""):
                return {"success": False, "error": "剪贴板被占用，请重试"}
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def save_file_dialog(self, default_name: str = "") -> dict:
        """弹出保存文件对话框，返回选择的路径（取消返回空）"""
        try:
            import webview
            window = self._window or (webview.windows[0] if webview.windows else None)
            if not window:
                return {"success": False, "error": "窗口不可用"}
            # OPEN_DIALOG=1, SAVE_DIALOG=2; SAVE 需要 file_types
            result = window.create_file_dialog(
                webview.SAVE_DIALOG,
                save_filename=default_name,
                file_types=("ZIP files (*.zip)", "All files (*.*)")
            )
            if result and len(result) > 0:
                return {"success": True, "path": result[0] if isinstance(result, (list, tuple)) else result}
            return {"success": False, "cancelled": True}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def open_file_dialog(self, file_types=("ZIP files (*.zip)", "All files (*.*)")) -> dict:
        """弹出打开文件对话框，返回选择的路径（取消返回空）"""
        try:
            import webview
            window = self._window or (webview.windows[0] if webview.windows else None)
            if not window:
                return {"success": False, "error": "窗口不可用"}
            result = window.create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=False,
                file_types=file_types
            )
            if result and len(result) > 0:
                return {"success": True, "path": result[0] if isinstance(result, (list, tuple)) else result}
            return {"success": False, "cancelled": True}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    # ========== 配置备份/导出 ==========

    def export_backup(self, target_path: str = "", password: str = "") -> dict:
        """导出配置 + 历史记录为 zip 备份包；可选备份密码加密 Key（F3）。"""
        self.flush_pending_history()
        return self._backup_service.export_backup(target_path, password)

    def preview_backup(self, file_path: str, password: str = "") -> dict:
        """校验备份包并返回关键配置变更摘要（不修改任何现有文件）"""
        return self._backup_service.preview_backup(file_path, password)

    def import_backup(self, file_path: str, password: str = "") -> dict:
        """校验通过后从 zip 备份包恢复配置 + 历史记录（先备份当前文件，重启生效）"""
        self.flush_pending_history()
        return self._backup_service.import_backup(file_path, password)
    
    def translate(self, text: str, source_lang: str = None, target_lang: str = None,
                  request_id: str = None) -> dict:
        """翻译文本（流式显示；支持取消 request_id）"""
        if not text or not text.strip():
            return {"success": False, "error": ERROR_MESSAGES["empty_text"],
                    "error_code": "empty_text"}

        log.info(f"Translate request: {redact_text(text)}")
        log_debug_text("Translate request text", text)

        cancel_event = threading.Event() if request_id is not None else None
        if cancel_event is not None:
            with self._translate_lock:
                self._translate_cancels[request_id] = cancel_event

        def _emit_chunk(chunk_text: str):
            try:
                if self._window:
                    self._window.evaluate_js(
                        self._js_call("__onTranslateChunk", chunk_text, request_id))
            except Exception:
                pass  # 推送失败不影响翻译

        pusher = _StreamChunkPusher(_emit_chunk)

        def on_chunk(chunk: str):
            pusher.push(chunk)

        try:
            result = self._translation_service.translate(
                text, source_lang=source_lang, target_lang=target_lang,
                on_chunk=on_chunk, cancel_event=cancel_event,
            )
        except Exception as e:
            pusher.flush()
            log.error(f"Translation failed: {e}", exc_info=True)
            code, message = localize_error_message(str(e))
            try:
                if self._window:
                    self._window.evaluate_js(
                        self._js_call("__onTranslateError", message, code, request_id))
            except Exception:
                pass
            return {"success": False, "error": message, "error_code": code}
        finally:
            if request_id is not None:
                with self._translate_lock:
                    self._translate_cancels.pop(request_id, None)

        pusher.flush()
        if result.success:
            log.info(f"Translation success: {redact_text(result.translated_text, result.target_lang)}")
            log_debug_text("Translation result", result.translated_text)
            try:
                if self._window:
                    if result.used_fallback:
                        self._window.evaluate_js(
                            self._js_call("__onTranslateFallback", result.engine, request_id))
                    self._window.evaluate_js(
                        self._js_call("__onTranslateDone", request_id) if request_id is not None
                        else "window.__onTranslateDone && window.__onTranslateDone()")
            except Exception:
                pass
            return {
                "success": True,
                "translation": result.translated_text,
                "source_lang": result.source_lang,
                "target_lang": result.target_lang,
                "engine": result.engine,
                "fallback": bool(result.used_fallback),
            }

        if result.cancelled:
            try:
                if self._window:
                    self._window.evaluate_js(
                        self._js_call("__onTranslateCancelled", request_id) if request_id is not None
                        else "window.__onTranslateCancelled && window.__onTranslateCancelled()")
            except Exception:
                pass
            return {
                "success": False,
                "cancelled": True,
                "error": result.error_message or ERROR_MESSAGES["cancelled"],
                "error_code": "cancelled",
            }

        try:
            if self._window:
                self._window.evaluate_js(self._js_call(
                    "__onTranslateError", result.error_message, result.error_code, request_id))
        except Exception:
            pass
        return {
            "success": False,
            "error": result.error_message,
            "error_code": result.error_code,
        }

    def cancel_translate(self, request_id: str) -> dict:
        """取消正在进行的流式翻译（I2）。"""
        with self._translate_lock:
            event = self._translate_cancels.get(request_id)
        if event is None:
            return {"success": False, "error": "没有可取消的翻译请求"}
        event.set()
        return {"success": True}

    def _auto_copy_result(self, translation: str) -> None:
        """翻译成功后自动复制译文（auto_copy 开启时）"""
        try:
            if not self._config.get("auto_copy", False):
                return
            if not translation:
                return
            if not set_clipboard_text(translation):
                log.debug("Auto copy failed: clipboard unavailable")
                return
            log.info(f"Translation auto-copied: {redact_text(translation)}")
            try:
                from core.clipboard_monitor import clipboard_monitor
                clipboard_monitor.mark_handled(translation)
            except Exception:
                pass
        except Exception as e:
            log.debug(f"Auto copy failed: {e}")
    
    # ========== 图片翻译（OCR） ==========
    
    def ocr_image(self, image_base64: str) -> dict:
        """
        识别图片中的文字（Windows 自带 OCR）
        
        Args:
            image_base64: 图片的 base64 数据（不含 data: 前缀）
            
        Returns:
            dict: {"success": bool, "text": str, "error": str}
        """
        try:
            import base64
            
            if not image_base64:
                return {"success": False, "error": "图片数据为空"}
            
            # 解码 base64
            image_bytes = base64.b64decode(image_base64)
            if not image_bytes:
                return {"success": False, "error": "图片数据无效"}
            
            log.info(f"OCR request: {len(image_bytes)} bytes")
            
            from core.ocr import ocr_engine
            text = ocr_engine.ocr_image(image_bytes)
            
            if not text:
                return {"success": False, "error": "未识别到文字，请换一张更清晰的图片"}
            
            return {"success": True, "text": text}
            
        except Exception as e:
            log.error(f"OCR error: {e}", exc_info=True)
            return {"success": False, "error": f"OCR 识别失败: {e}"}
    
    def translate_image(self, image_base64: str) -> dict:
        """
        图片翻译：OCR 识别 → 自动翻译

        Args:
            image_base64: 图片的 base64 数据（不含 data: 前缀）

        Returns:
            dict: 翻译结果（含识别文本）
        """
        try:
            ocr_result = self.ocr_image(image_base64)
            if not ocr_result.get("success"):
                return ocr_result

            text = ocr_result.get("text", "")

            # 复用主翻译流程
            result = self.translate(text)
            if result.get("success"):
                result["source_text"] = text
            return result

        except Exception as e:
            log.error(f"translate_image error: {e}", exc_info=True)
            return {"success": False, "error": str(e)}

    def screenshot_translate(self, display: bool = True) -> dict:
        """截图翻译（F5）：框选屏幕区域 → OCR → 翻译；display=True 时显示在划词气泡/窗口。"""
        try:
            from core.screenshot import capture_region_png, ScreenshotUnavailable
            try:
                png_bytes = capture_region_png()
            except ScreenshotUnavailable as e:
                return {"success": False, "error": str(e)}
            if not png_bytes:
                return {"success": False, "cancelled": True, "error": "已取消截图"}
            import base64
            ocr_result = self.ocr_image(base64.b64encode(png_bytes).decode("ascii"))
            if not ocr_result.get("success"):
                return ocr_result
            text = ocr_result.get("text", "")
            if display:
                self._capture_mouse_pos()
                self._show_selection_loading(text)
            result = self._translation_service.translate(text, on_chunk=None)
            if result.success:
                if display:
                    self._update_selection_result(text, result.translated_text)
                return {
                    "success": True,
                    "translation": result.translated_text,
                    "source_text": text,
                    "source_lang": result.source_lang,
                    "target_lang": result.target_lang,
                    "engine": result.engine,
                    "fallback": bool(result.used_fallback),
                }
            if display:
                self._show_selection_error(result.error_message or "截图翻译失败")
            return {"success": False, "error": result.error_message,
                    "error_code": result.error_code, "cancelled": bool(result.cancelled)}
        except Exception as e:
            log.error(f"screenshot_translate error: {e}", exc_info=True)
            code, message = localize_error_message(str(e))
            return {"success": False, "error": message, "error_code": code}
    
    def get_history(self, keyword: Optional[str] = None,
                    favorites_only: bool = False, limit: int = 100) -> List[dict]:
        """获取翻译历史（含 is_favorited 标记，支持仅收藏筛选）"""
        try:
            return self._history_service.get_history(
                keyword=keyword, favorites_only=bool(favorites_only), limit=int(limit))
        except Exception as e:
            log.debug(f"get_history failed: {e}")
            return []

    def flush_pending_history(self, timeout: float = 2.0) -> bool:
        """等待后台历史写入队列清空（退出前调用）。"""
        try:
            if hasattr(self._history_service, "flush"):
                return bool(self._history_service.flush(timeout=timeout))
        except Exception as e:
            log.debug(f"flush_pending_history failed: {e}")
        return True

    def clear_history(self) -> dict:
        """清空历史记录"""
        try:
            self._history_service.clear_all()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_history(self, record_id: int) -> dict:
        """删除单条历史记录"""
        try:
            self._history_service.delete_by_id(record_id)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ========== 收藏夹 API（F1） ==========

    def get_favorites(self, keyword: str = "", group_id: int = None) -> dict:
        try:
            return {"success": True, "favorites": self._favorite_service.list_favorites(
                keyword=keyword or None, group_id=group_id)}
        except Exception as e:
            return {"success": False, "error": str(e), "favorites": []}

    def toggle_favorite(self, source_text: str, translated_text: str = "",
                        source_lang: str = "", target_lang: str = "",
                        group_id: int = None) -> dict:
        try:
            favorited = self._favorite_service.toggle(
                source_text, translated_text, source_lang, target_lang, group_id=group_id)
            return {"success": True, "favorited": bool(favorited)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def remove_favorite(self, favorite_id: int = None, source_text: str = None) -> dict:
        try:
            removed = self._favorite_service.remove(
                favorite_id=favorite_id, source_text=source_text)
            return {"success": True, "removed": bool(removed)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_favorite_groups(self) -> dict:
        try:
            return {"success": True, "groups": self._favorite_service.list_groups()}
        except Exception as e:
            return {"success": False, "error": str(e), "groups": []}

    def add_favorite_group(self, name: str) -> dict:
        try:
            group = self._favorite_service.create_group(name)
            return {"success": True, "group": group}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_favorite_group(self, group_id: int) -> dict:
        try:
            deleted = self._favorite_service.delete_group(group_id)
            return {"success": bool(deleted), "error": "" if deleted else "分组不存在"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def update_favorite_group(self, source_text: str, group_id: int) -> dict:
        """把收藏移动到指定分组"""
        try:
            moved = self._favorite_service.set_group(source_text, group_id)
            if not moved:
                return {"success": False, "error": "收藏记录不存在"}
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_settings(self) -> dict:
        """获取设置（安全投影：不含明文 API Key，返回 has_api_key/api_key_masked）"""
        try:
            return self._settings_service.get_public_settings()
        except Exception as e:
            log.debug(f"get_settings failed: {e}")
            return {"success": False, "error": str(e)}

    def set_startup(self, enable: bool) -> dict:
        """设置开机自启动（操作 Windows 注册表 + 更新配置）"""
        try:
            success = self._settings_service.set_startup(bool(enable))
            if success:
                log.info(f"Launch at startup set to: {enable}")
                return {"success": True, "launch_at_startup": bool(enable)}
            return {"success": False, "error": "设置开机自启失败，请检查系统权限"}
        except Exception as e:
            log.error(f"set_startup error: {e}")
            return {"success": False, "error": str(e)}

    # ========== 托盘自定义菜单 API ==========

    def tray_get_state(self) -> dict:
        """获取托盘菜单需要的状态（置顶、自启、划词模式、剪贴板暂停）"""
        try:
            from core.startup_manager import is_launch_at_startup
            paused = False
            try:
                from core.clipboard_monitor import clipboard_monitor
                paused = bool(clipboard_monitor.is_paused)
            except Exception:
                pass
            # 置顶状态以 config 为准（用户意愿）——唤起窗口时会临时置顶再恢复，
            # 检测 WS_EX_TOPMOST 会因临时置顶而误报勾选。
            on_top = bool(self._config.get("window_on_top", False))
            return {
                "on_top": on_top,
                "startup": is_launch_at_startup(),
                "display_mode": self._config.get("selection_display_mode", "bubble"),
                "clipboard_paused": paused,
                "clipboard_enabled": bool(self._config.get("clipboard_auto_translate", False)),
            }
        except Exception as e:
            return {"on_top": False, "startup": False, "display_mode": "bubble",
                    "clipboard_paused": False, "clipboard_enabled": False, "error": str(e)}
    
    def tray_toggle_on_top(self) -> dict:
        """托盘菜单：切换窗口置顶（原子操作：读当前状态→取反→设置→同步主窗口图钉）

        置顶后同时唤起主窗口，让用户立即看到置顶效果（否则窗口隐藏时置顶无感知）。
        """
        try:
            current = bool(config.get("window_on_top", False))
            new_val = not current
            self.set_on_top(new_val)
            self.main_set_pinned_state(new_val)
            log.info(f"Tray toggle on_top: {current} -> {new_val}")
            # 切换置顶后唤起主窗口（立即看到效果）
            try:
                u32 = win32_user32
                hwnd = u32.FindWindowW(None, APP_NAME)
                import main as main_module
                if hwnd and not u32.IsWindowVisible(hwnd):
                    main_module._show_window()
            except Exception:
                pass
            return {"success": True, "on_top": new_val}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def tray_toggle_startup(self) -> dict:
        """托盘菜单：切换开机自启（原子操作：读当前状态→取反→设置）"""
        try:
            from core.startup_manager import is_launch_at_startup, set_launch_at_startup
            current = is_launch_at_startup()
            new_val = not current
            ok = set_launch_at_startup(new_val)
            log.info(f"Tray toggle startup: {current} -> {new_val} (ok={ok})")
            return {"success": ok, "startup": new_val}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    # ========== 自定义托盘菜单窗口（独立小窗口，主窗口隐藏时也可见） ==========




















    # ========== 自定义托盘 tooltip（应用风格小卡片） ==========












    # ========== 选区悬浮翻译按钮 ==========
















    def hover_btn_clicked(self) -> dict:
        """悬浮翻译按钮被点击：触发划词翻译"""
        try:
            log.info("Hover button clicked, triggering selection translate")
            self.hide_hover_btn()
            # 标记划词活动时间（剪贴板监听防双触发）
            self._last_selection_ts = time.time()
            # 记录按钮位置作为气泡定位锚点（按钮出现在选区末尾附近）
            if self._hover_btn_pos:
                self._bubble_pos = self._hover_btn_pos
            # 使用显示按钮时缓存的选中文本（点击按钮时选区可能已消失，
            # 且 probe_selection 已恢复剪贴板——直接用缓存文本翻译）
            text = getattr(self, "_hover_btn_text", "") or ""
            if not text:
                # 兜底：重新获取选中文本
                from core.selection_translator import selection_translator
                text = selection_translator.get_selected_text() or ""
            if not text:
                self._show_selection_error("未获取到选中文本，请重新选择")
                return {"success": False, "error": "自动复制未生效"}
            self._show_selection_loading(text)
            result = self._do_translate(text)
            if result and result.get("success"):
                self._update_selection_result(text, result.get("translation", ""))
            elif result and not result.get("success"):
                self._show_selection_error(result.get("error", "划词翻译失败"))
            return result or {"success": False, "error": "翻译失败"}
        except Exception as e:
            log.error(f"hover_btn_clicked error: {e}", exc_info=True)
            return {"success": False, "error": str(e)}

    def set_hover_button_enabled(self, enable: bool) -> dict:
        """启用/停用选区悬浮翻译按钮（设置页即时生效）"""
        try:
            from core.mouse_hook import mouse_selection_hook
            if enable:
                if not mouse_selection_hook._running:
                    mouse_selection_hook.start(on_select=self.show_hover_btn)
                    log.info("Hover button enabled")
            else:
                mouse_selection_hook.stop()
                self.hide_hover_btn()
                log.info("Hover button disabled")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def set_clipboard_monitor_enabled(self, enable: bool) -> dict:
        """启用/停用剪贴板监听翻译（设置页即时生效）"""
        try:
            from core.clipboard_monitor import clipboard_monitor
            if enable:
                if not clipboard_monitor.is_paused and clipboard_monitor._running:
                    return {"success": True, "paused": False}
                if clipboard_monitor.is_paused:
                    clipboard_monitor.resume()
                if not clipboard_monitor._running:
                    clipboard_monitor.start(on_text=self._on_clipboard_text)
                    log.info("Clipboard monitor enabled")
            else:
                clipboard_monitor.stop()
                log.info("Clipboard monitor disabled")
            return {"success": True, "paused": clipboard_monitor.is_paused}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def set_clipboard_monitor_paused(self, paused: bool) -> dict:
        """临时暂停/恢复剪贴板自动翻译（不停止后台监听线程）"""
        try:
            from core.clipboard_monitor import clipboard_monitor
            if paused:
                clipboard_monitor.pause()
            else:
                clipboard_monitor.resume()
            return {"success": True, "paused": bool(paused)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _on_clipboard_text(self, text: str):
        """剪贴板出现新文本：自动翻译（按划词模式显示）"""
        try:
            # 防御：避免与划词翻译（Ctrl+C 复制选区）双触发——若 1.5s 内有划词活动则跳过
            now = time.time()
            if now - getattr(self, "_last_selection_ts", 0) < 1.5:
                log.debug("Clipboard text ignored (selection translate active)")
                return
            log.info(f"Clipboard text detected: {redact_text(text)}")
            log_debug_text("Clipboard text", text)
            # 记录当前鼠标位置（供气泡定位）
            self._capture_mouse_pos()
            self._show_selection_loading(text)
            result = self._do_translate(text)
            if result and result.get("success"):
                self._update_selection_result(text, result.get("translation", ""))
            elif result and not result.get("success"):
                self._show_selection_error(result.get("error", "自动翻译失败"))
        except Exception as e:
            log.error(f"Clipboard translate error: {e}", exc_info=True)

    def _begin_main_minimize_animation(self) -> bool:
        """WndProc hook: animate taskbar/keyboard minimize before minimizing."""
        try:
            import main as main_module
            return bool(main_module._animate_main_window_minimize(self._window))
        except Exception as e:
            log.debug(f"Begin main minimize animation failed: {e}")
            return False

    def _begin_main_restore_animation(self) -> bool:
        """WndProc hook: animate taskbar restore before restoring."""
        try:
            import main as main_module
            return bool(main_module._animate_main_window_restore(self._window))
        except Exception as e:
            log.debug(f"Begin main restore animation failed: {e}")
            return False

    def activate_main_window(self) -> None:
        """WndProc hook: another instance asked us to show/raise the window."""
        try:
            import main as main_module
            main_module._show_window()
        except Exception as e:
            log.debug(f"Activate main window failed: {e}")

    def show_window_from_tray(self) -> dict:
        """托盘菜单：显示主窗口"""
        try:
            import main as main_module
            main_module._show_window()
            return {"success": True}
        except Exception as e:
            log.error(f"show_window_from_tray error: {e}")
            return {"success": False, "error": str(e)}

    def tray_hide_window(self) -> dict:
        """托盘菜单：隐藏主窗口"""
        try:
            if self._window:
                try:
                    import main as main_module
                    if not main_module._animate_main_window_hide(self._window):
                        self._window.hide()
                    main_module._window_visible = False
                except Exception:
                    self._window.hide()
                log.info("Tray menu: window hidden")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def tray_quit(self) -> dict:
        """托盘菜单：退出应用"""
        try:
            import main as main_module
            threading.Thread(target=main_module._quit_app, daemon=True).start()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def save_settings(self, settings: dict) -> dict:
        """保存设置（字段级校验、快捷键验证/冲突回滚、自启真实状态反馈）"""
        try:
            if not isinstance(settings, dict):
                return {"success": False, "error": "设置格式无效",
                        "errors": {"_": "设置格式无效"}, "saved": []}
            from core.hotkey_manager import hotkey_manager

            prepared = dict(settings)
            errors = {}
            # 快捷键格式/冲突前置校验：非法值不落盘，保留旧值（I6）
            for key in ("hotkey", "selection_translate_hotkey", "screenshot_hotkey"):
                if key not in prepared:
                    continue
                val = prepared.get(key)
                if isinstance(val, str) and val.strip():
                    ok, reason = hotkey_manager.validate_hotkey(val)
                    if not ok:
                        errors[key] = reason
                        prepared.pop(key, None)
                elif isinstance(val, str):
                    prepared[key] = ""

            old_hotkey = self._config.get("hotkey", "")
            old_sel_hotkey = self._config.get("selection_translate_hotkey", "")
            old_screenshot_hotkey = self._config.get("screenshot_hotkey", "")
            old_startup = bool(self._config.get("launch_at_startup", False))

            result = self._settings_service.save(prepared)
            all_errors = dict(result.get("errors") or {})
            all_errors.update(errors)
            valid = dict(result.get("valid") or {})
            saved = list(result.get("saved") or [])

            # 开机自启以真实注册表写入结果为准
            if "launch_at_startup" in valid:
                want = bool(valid["launch_at_startup"])
                ok_startup = False
                try:
                    ok_startup = bool(self._settings_service.set_startup(want))
                except Exception as e:
                    all_errors["launch_at_startup"] = str(e)
                if not ok_startup:
                    all_errors.setdefault(
                        "launch_at_startup", "设置开机自启失败，请检查系统权限")
                    try:
                        self._config.set("launch_at_startup", old_startup)
                        self._config.save()
                    except Exception:
                        pass
                    if "launch_at_startup" in saved:
                        saved.remove("launch_at_startup")

            # 关闭窗口行为变化时同步托盘图标（关闭时依赖托盘）
            if "minimize_to_tray" in valid:
                try:
                    import main as main_module
                    main_module._sync_tray_for_setting(bool(valid["minimize_to_tray"]))
                except Exception as e:
                    log.warning(f"Sync tray setting failed: {e}")

            # 划词显示模式变化时更新托盘提示
            if "selection_display_mode" in valid:
                self._update_tray_tooltip(valid.get("selection_display_mode"))

            # 主题变化：同步广播到所有辅助窗口（U1）
            if "theme" in valid:
                self._broadcast_theme(valid.get("theme", "light"))

            # 保留期变化：立即清理过期历史（P2）
            if "history_retention_days" in valid:
                try:
                    self._history_service.purge_expired()
                except Exception as e:
                    log.debug(f"History retention purge failed: {e}")

            # 快捷键变化时同步重新注册；失败则回滚配置并保留旧快捷键
            new_hotkey = self._config.get("hotkey", "")
            new_sel_hotkey = self._config.get("selection_translate_hotkey", "")
            new_screenshot_hotkey = self._config.get("screenshot_hotkey", "")
            hotkey_changed = (
                new_hotkey != old_hotkey
                or new_sel_hotkey != old_sel_hotkey
                or new_screenshot_hotkey != old_screenshot_hotkey
            )
            if hotkey_changed:
                error = self._apply_hotkeys(
                    new_hotkey, new_sel_hotkey, new_screenshot_hotkey)
                if error:
                    for key, old_val, new_val in (
                        ("hotkey", old_hotkey, new_hotkey),
                        ("selection_translate_hotkey", old_sel_hotkey, new_sel_hotkey),
                        ("screenshot_hotkey", old_screenshot_hotkey, new_screenshot_hotkey),
                    ):
                        if new_val != old_val:
                            all_errors[key] = error
                            try:
                                self._config.set(key, old_val)
                                self._config.save()
                            except Exception:
                                pass
                            if key in saved:
                                saved.remove(key)
                    self._apply_hotkeys(
                        old_hotkey, old_sel_hotkey, old_screenshot_hotkey)

            if all_errors:
                first_error = next(iter(all_errors.values()))
                return {"success": False, "error": first_error,
                        "errors": all_errors, "saved": saved}
            return {"success": True, "errors": {}, "saved": saved}
        except Exception as e:
            return {"success": False, "error": str(e), "errors": {"_": str(e)}, "saved": []}

    def _sync_theme_to_window(self, window, theme: str = None) -> None:
        """把当前主题模式推送到指定窗口（隐藏窗口广播失败时，显示前再同步一次）。"""
        if window is None:
            return
        mode = theme if theme in ("system", "light", "dark") else None
        if mode is None:
            try:
                mode = self._config.get("theme", "light")
            except Exception:
                mode = "light"
        try:
            window.evaluate_js(self._js_call("__applyTheme", mode))
        except Exception as e:
            log.debug(f"Theme sync to window failed: {e}")

    def _broadcast_theme(self, theme: str) -> None:
        """把主题设置推送到主窗口与所有辅助窗口（U1）。"""
        for win in (self._window, self._bubble_window, self._tray_menu_window,
                    self._tray_tooltip_window, self._hover_btn_window):
            self._sync_theme_to_window(win, theme)

    def _apply_hotkeys(self, hotkey: str, selection_hotkey: str = "",
                       screenshot_hotkey: str = "") -> str:
        """同步注册主窗口/划词/截图快捷键；返回错误原因（空串表示成功）。"""
        try:
            from core.hotkey_manager import hotkey_manager
            hotkey_manager.stop()
            if hotkey:
                try:
                    import main as main_module
                    cb = main_module._toggle_window
                except Exception:
                    cb = self._toggle_window
                hid, err = hotkey_manager.register_hotkey(hotkey, cb)
                if err:
                    return err
            if selection_hotkey:
                try:
                    import main as main_module
                    cb = main_module._trigger_selection_translate
                except Exception:
                    cb = self._trigger_selection_translate_local
                hid, err = hotkey_manager.register_hotkey(selection_hotkey, cb)
                if err:
                    hotkey_manager.stop()
                    return err
            if screenshot_hotkey:
                try:
                    import main as main_module
                    cb = main_module._trigger_screenshot_translate
                except Exception:
                    cb = lambda: threading.Thread(
                        target=self.screenshot_translate, daemon=True).start()
                hid, err = hotkey_manager.register_hotkey(screenshot_hotkey, cb)
                if err:
                    hotkey_manager.stop()
                    return err
            log.info(
                f"Hotkeys updated: main={hotkey}, selection={selection_hotkey}, "
                f"screenshot={screenshot_hotkey}")
            return ""
        except Exception as e:
            log.error(f"Failed to update hotkey: {e}")
            return f"快捷键注册失败：{e}"
    
    def _update_tray_tooltip(self, display_mode: str = None) -> None:
        """更新托盘图标提示（显示当前划词模式）"""
        try:
            from core.tray_manager import tray_manager
            mode = display_mode or config.get("selection_display_mode", "bubble")
            mode_text = "气泡" if mode == "bubble" else "窗口"
            tray_manager.update_tooltip(f"{APP_NAME} · 划词：{mode_text}模式")
            log.info(f"Tray tooltip updated: 划词={mode_text}模式")
        except Exception as e:
            log.debug(f"Update tray tooltip failed: {e}")
    
    def _update_hotkey(self, hotkey: str, selection_hotkey: str = ""):
        """更新全局快捷键（兼容旧调用；错误写入日志）"""
        screenshot_hotkey = ""
        try:
            screenshot_hotkey = self._config.get("screenshot_hotkey", "")
        except Exception:
            pass
        err = self._apply_hotkeys(hotkey, selection_hotkey, screenshot_hotkey)
        if err:
            log.error(f"Failed to update hotkey: {err}")
    
    def _toggle_window(self):
        """切换窗口显示/隐藏（备用方案，当无法使用 main._toggle_window 时使用）"""
        try:
            window = self._window or (webview.windows[0] if webview.windows else None)
            if not window:
                return
            
            if window.hidden:
                # 显示窗口
                window.show()
                window.restore()
                # 更新 main 模块状态
                try:
                    import main as main_module
                    main_module._window_visible = True
                except ImportError:
                    pass
                log.info("Toggle: window shown")
            else:
                # 隐藏窗口
                minimize_to_tray = config.get("minimize_to_tray", True)
                if minimize_to_tray:
                    window.hide()
                    try:
                        import main as main_module
                        main_module._window_visible = False
                    except ImportError:
                        pass
                    log.info("Toggle: window hidden to tray")
                else:
                    window.minimize()
                    log.info("Toggle: window minimized")
        except Exception as e:
            log.error(f"Toggle window error: {e}")
    
    def _trigger_selection_translate_local(self):
        """划词翻译（备用方案）"""
        self.translate_selection()
    
    def _resolve_saved_api_key(self, api_url: str = "", provider_id: str = "") -> str:
        """按供应商配置解析已保存的 API Key（显式 provider_id 优先，兼容旧配置）。"""
        pid = str(provider_id or "").strip().lower()
        if pid and hasattr(self._config, "get_provider_config"):
            try:
                info = self._config.get_provider_config(pid) or {}
                return info.get("api_key", "") or ""
            except Exception:
                return ""
        if api_url and hasattr(self._config, "get_provider_config"):
            try:
                detected = detect_provider(api_url)
                info = self._config.get_provider_config(detected) or {}
                if info.get("api_key"):
                    return info["api_key"]
            except Exception:
                pass
        try:
            return self._config.get("api_key", "") or ""
        except Exception:
            return ""

    def test_connection(self, api_url: str, api_key: str, model: str,
                        provider_id: str = "") -> dict:
        """测试API连接（不修改持久化配置；空 api_key 时使用对应供应商已保存密钥）"""
        try:
            api_url = (api_url or "").strip()
            model = (model or "").strip()
            api_key = api_key or ""
            if api_url:
                url_error = validate_api_url(api_url)
                if url_error:
                    return {"success": False, "error": url_error}
            if not api_key:
                api_key = self._resolve_saved_api_key(api_url, provider_id)
            if not api_url or not api_key or not model:
                return {"success": False, "error": "请填写完整的API配置"}

            success, message = llm_translator.test_connection(api_url, api_key, model)
            return {"success": success, "message": message}
        except Exception as e:
            code, message = localize_error_message(str(e))
            return {"success": False, "error": message, "error_code": code}

    def save_provider_config(self, provider_id: str, fields: dict) -> dict:
        """保存单个模型供应商配置（多供应商独立保存）。"""
        try:
            return self._settings_service.save_provider_config(provider_id, fields)
        except Exception as e:
            return {"success": False, "error": str(e),
                    "errors": {"_": str(e)}, "saved": []}

    def select_model(self, provider_id: str, model: str) -> dict:
        """切换翻译页面当前使用的模型（供应商 + 模型）。"""
        try:
            return self._settings_service.select_model(provider_id, model)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_providers(self) -> dict:
        """返回预置供应商、Base URL 与内置价格快照（不含密钥）。"""
        return {
            "success": True,
            "providers": list_providers(),
            "pricing_updated": PRICING_UPDATED,
        }

    def get_model_pricing(self, provider_id: str, model: str) -> dict:
        """查询指定供应商 + 模型的内置单价与峰谷规则。"""
        try:
            data = self._billing_service.get_model_pricing(provider_id, model)
            data["success"] = True
            return data
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _build_models_url(self, api_url: str) -> str:
        from urllib.parse import urlsplit, urlunsplit
        parts = urlsplit(api_url)
        path = parts.path.rstrip("/")
        if path.endswith("/models"):
            new_path = path
        elif path.endswith("/chat/completions"):
            new_path = path[:-len("/chat/completions")] + "/models"
        elif path:
            new_path = path + "/models"
        else:
            new_path = "/v1/models"
        return urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, ""))

    @staticmethod
    def _parse_models_payload(payload) -> list:
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            items = payload.get("data")
            if not isinstance(items, list):
                items = payload.get("models")
            if not isinstance(items, list):
                items = []
        else:
            items = []
        seen = set()
        ids = []
        for item in items:
            if isinstance(item, str):
                model_id = item.strip()
            elif isinstance(item, dict):
                model_id = str(
                    item.get("id") or item.get("name") or item.get("model") or ""
                ).strip()
            else:
                model_id = ""
            if model_id and model_id not in seen:
                seen.add(model_id)
                ids.append(model_id)
        return ids

    def _plan_price_options(self, provider_id: str) -> list:
        overrides = self._config.get("provider_plan_price_overrides", {})
        raw = overrides.get(provider_id) if isinstance(overrides, dict) else None
        return token_plan_price_options(provider_id, raw)

    def _build_billing_info(self, provider_id: str, balance=None,
                            quota=None) -> dict:
        meta = get_provider_meta(provider_id)
        pricing_models = {}
        for model_id in meta.get("models", {}):
            info = lookup_model_pricing(provider_id, model_id)
            if info is not None:
                pricing_models[model_id] = info
        return {
            "provider_id": meta["id"],
            "provider_name": meta["name"],
            "currency": "CNY",
            "unit": "CNY / 1M tokens",
            "pricing_url": meta.get("pricing_url", ""),
            "pricing_updated": meta.get("pricing_updated", ""),
            "peak_policy": meta.get("peak_policy", ""),
            "models": pricing_models,
            "aliases": dict(meta.get("aliases", {})),
            "plan_type": "token_plan" if quota else "pay_as_you_go",
            "plan_prices": self._plan_price_options(provider_id),
            "balance": balance,
            "quota": quota,
        }

    @staticmethod
    def _plan_info_from_quota(quota) -> dict:
        if not isinstance(quota, dict):
            return {}
        info = {}
        for source_key, target_key in (
            ("plan_name", "plan_name"),
            ("plan_tier", "plan_tier"),
            ("plan_price_cny", "price_cny"),
            ("plan_total_credits", "total_credits"),
            ("price_source", "price_source"),
            ("total_source", "total_source"),
        ):
            value = quota.get(source_key)
            if value is not None and value != "":
                info[target_key] = value
        return info

    def _saved_plan_info(self, provider_id: str) -> dict:
        try:
            info_map = self._config.get("provider_plan_info", {})
            if isinstance(info_map, dict) and isinstance(info_map.get(provider_id), dict):
                return dict(info_map[provider_id])
        except Exception:
            pass
        return {}

    def _remember_provider_plan(self, provider_id: str, plan_type: str,
                                quota=None) -> None:
        if not provider_id or provider_id == "custom":
            return
        if plan_type not in ("token_plan", "pay_as_you_go"):
            return
        try:
            plans = self._config.get("provider_plan_types", {})
            if not isinstance(plans, dict):
                plans = {}
            if plans.get(provider_id) != plan_type:
                updated = dict(plans)
                updated[provider_id] = plan_type
                self._config.set("provider_plan_types", updated)
            info_map = self._config.get("provider_plan_info", {})
            if not isinstance(info_map, dict):
                info_map = {}
            if plan_type == "token_plan":
                info = self._plan_info_from_quota(quota)
                if info and info_map.get(provider_id) != info:
                    updated_info = dict(info_map)
                    updated_info[provider_id] = info
                    self._config.set("provider_plan_info", updated_info)
            elif provider_id in info_map:
                updated_info = dict(info_map)
                updated_info.pop(provider_id, None)
                self._config.set("provider_plan_info", updated_info)
        except Exception:
            pass

    def _query_token_plan_quota(self, client, provider_id: str,
                                api_url: str, api_key: str):
        for quota_req in token_plan_requests(provider_id, api_url, api_key):
            headers = auth_headers(quota_req.get("auth", "bearer"), api_key)
            try:
                quota_resp = client.get(quota_req["url"], headers=headers, timeout=5.0)
                if quota_resp.status_code == 200:
                    quota = parse_token_plan_quota(
                        quota_resp.json(),
                        quota_req.get("parser", provider_id))
                    if quota:
                        saved = self._saved_plan_info(provider_id)
                        if quota.get("plan_price_cny"):
                            quota["price_source"] = "auto"
                        elif saved.get("price_cny"):
                            quota["plan_price_cny"] = saved["price_cny"]
                            if saved.get("price_source") == "manual":
                                quota["price_source"] = "manual"
                        if quota.get("plan_total_credits"):
                            quota["total_source"] = "auto"
                        elif saved.get("total_credits"):
                            quota["plan_total_credits"] = saved["total_credits"]
                            if saved.get("total_source") == "manual":
                                quota["total_source"] = "manual"
                        return quota
            except Exception:
                continue
        return None

    def save_provider_plan_price(self, provider_id: str, price_cny) -> dict:
        """保存用户为无法自动识别档位的套餐手动选择的月费档位。"""
        try:
            import math
            pid = str(provider_id or "").strip().lower()
            if pid not in PROVIDERS:
                return {"success": False, "error": "不支持的模型供应商"}
            price = float(price_cny)
            if not math.isfinite(price) or price <= 0 or price > 100000:
                return {"success": False, "error": "套餐价格无效"}
            info_map = self._config.get("provider_plan_info", {})
            if not isinstance(info_map, dict):
                info_map = {}
            info = dict(info_map.get(pid) or {})
            info["price_cny"] = round(price, 2)
            info["price_source"] = "manual"
            updated = dict(info_map)
            updated[pid] = info
            self._config.set("provider_plan_info", updated)
            return {"success": True, "provider_id": pid, "price_cny": info["price_cny"]}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def save_provider_plan_total_credits(self, provider_id: str, total_credits) -> dict:
        """保存用户手动填写的套餐周期总积分，用于按套餐价格换算费用。"""
        try:
            import math
            pid = str(provider_id or "").strip().lower()
            if pid not in PROVIDERS:
                return {"success": False, "error": "不支持的模型供应商"}
            total = float(total_credits)
            if not math.isfinite(total) or total <= 0 or total > 1e18:
                return {"success": False, "error": "套餐总积分无效"}
            info_map = self._config.get("provider_plan_info", {})
            if not isinstance(info_map, dict):
                info_map = {}
            info = dict(info_map.get(pid) or {})
            info["total_credits"] = total
            info["total_source"] = "manual"
            updated = dict(info_map)
            updated[pid] = info
            self._config.set("provider_plan_info", updated)
            return {"success": True, "provider_id": pid, "total_credits": total}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def save_provider_plan_price_options(self, provider_id: str, prices) -> dict:
        """保存用户自定义的可选套餐档位月费列表；空列表表示恢复内置档位。"""
        try:
            pid = str(provider_id or "").strip().lower()
            if pid not in PROVIDERS:
                return {"success": False, "error": "不支持的模型供应商"}
            if isinstance(prices, str):
                prices = [p for p in prices.replace("，", ",").replace("、", ",").split(",")]
            if not isinstance(prices, (list, tuple)):
                return {"success": False, "error": "套餐档位价格无效"}
            cleaned = []
            for item in prices:
                value = float(item)
                if not (0 < value <= 100000):
                    return {"success": False, "error": "套餐档位价格无效"}
                cleaned.append(round(value, 2))
            cleaned = sorted(set(cleaned))
            if len(cleaned) > 20:
                return {"success": False, "error": "套餐档位数量过多"}
            overrides = self._config.get("provider_plan_price_overrides", {})
            if not isinstance(overrides, dict):
                overrides = {}
            updated = dict(overrides)
            if cleaned:
                updated[pid] = cleaned
            else:
                updated.pop(pid, None)
            self._config.set("provider_plan_price_overrides", updated)
            return {
                "success": True,
                "provider_id": pid,
                "plan_prices": self._plan_price_options(pid),
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    def reset_provider_plan_pricing(self, provider_id: str) -> dict:
        """清除手动价格/总积分覆盖，恢复自动识别。"""
        try:
            pid = str(provider_id or "").strip().lower()
            if pid not in PROVIDERS:
                return {"success": False, "error": "不支持的模型供应商"}
            info_map = self._config.get("provider_plan_info", {})
            if not isinstance(info_map, dict):
                info_map = {}
            info = dict(info_map.get(pid) or {})
            if info.get("price_source") == "manual":
                info.pop("price_cny", None)
                info.pop("price_source", None)
            if info.get("total_source") == "manual":
                info.pop("total_credits", None)
                info.pop("total_source", None)
            updated = dict(info_map)
            if info:
                updated[pid] = info
            else:
                updated.pop(pid, None)
            self._config.set("provider_plan_info", updated)
            return {"success": True, "provider_id": pid}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _query_balance(self, client, provider_id: str, req: dict, api_key: str):
        auth_modes = [req.get("auth", "bearer")]
        if provider_id == "glm":
            auth_modes = ["bearer", "bare"]
        elif provider_id == "mimo":
            auth_modes = ["bearer", "mimo"]
        for auth_mode in auth_modes:
            try:
                bal_resp = client.get(
                    req["url"], headers=auth_headers(auth_mode, api_key), timeout=5.0)
                if bal_resp.status_code == 200:
                    balance = parse_balance(
                        req["kind"], bal_resp.json(),
                        fallback_currency=req.get("currency", "CNY"))
                    if balance:
                        return balance
            except Exception:
                continue
        return None

    def get_models(self, api_url: str, api_key: str = "",
                   provider_id: str = "") -> dict:
        """获取供应商模型列表、余额（如可用）与计费详情（空 api_key 使用已保存密钥）。"""
        try:
            import datetime
            import httpx

            api_url = (api_url or "").strip()
            if not api_url:
                return {"success": False, "error": "请先填写 API URL"}
            url_error = validate_api_url(api_url)
            if url_error:
                return {"success": False, "error": url_error}
            resolved_pid = detect_provider(api_url, provider_id)
            if not api_key:
                api_key = self._resolve_saved_api_key(api_url, provider_id or resolved_pid)
            if not api_key:
                return {"success": False, "error": "请先填写 API Key"}

            meta = get_provider_meta(resolved_pid)
            url = self._build_models_url(api_url)
            catalog_ids = list(meta.get("models", {}).keys())

            from core.proxy_manager import get_proxy_url
            proxy = get_proxy_url()
            headers = {"Authorization": f"Bearer {api_key}"}
            model_ids = []
            source = "live"
            warning = ""
            balance = None
            quota = None
            request_error = None

            with httpx.Client(timeout=10.0, proxy=proxy) as client:
                try:
                    response = client.get(url, headers=headers)
                    if response.status_code >= 400:
                        api_err = ""
                        try:
                            err_body = response.json()
                            api_err = err_body.get("error", {}).get("message", "")
                        except Exception:
                            api_err = response.text[:200]
                        if response.status_code in (404, 405) and catalog_ids:
                            model_ids = catalog_ids
                            source = "catalog"
                            warning = "供应商未提供模型列表接口，已使用内置模型列表"
                        else:
                            message = api_err or f"HTTP {response.status_code}"
                            request_error = (response.status_code, message)
                    else:
                        model_ids = self._parse_models_payload(response.json())
                        if not model_ids and catalog_ids:
                            model_ids = catalog_ids
                            source = "catalog"
                            warning = "供应商未返回模型列表，已使用内置模型列表"
                except Exception as exc:
                    if catalog_ids and resolved_pid in PROVIDERS:
                        model_ids = catalog_ids
                        source = "catalog"
                        warning = "获取模型列表失败，已使用内置模型列表"
                    else:
                        raise exc
                    request_error = None
                    log.debug(f"Model list request failed, using catalog: {exc}")

                if resolved_pid in PROVIDERS:
                    if request_error is not None:
                        maybe_quota = self._query_token_plan_quota(
                            client, resolved_pid, api_url, api_key)
                        if maybe_quota and catalog_ids:
                            quota = maybe_quota
                            request_error = None
                            model_ids = catalog_ids
                            source = "catalog"
                            warning = (
                                f"已识别为 {maybe_quota.get('plan_name', '套餐')}，"
                                "已使用内置模型列表"
                            )
                    if request_error is None:
                        if quota is None:
                            quota = self._query_token_plan_quota(
                                client, resolved_pid, api_url, api_key)
                        if quota is None:
                            req = balance_request(resolved_pid, api_url)
                            if req:
                                balance = self._query_balance(
                                    client, resolved_pid, req, api_key)

            if request_error is not None:
                status_code, message = request_error
                code, localized = localize_error_message(
                    f"API error ({status_code}): {message}")
                return {
                    "success": False,
                    "error": localized or message,
                    "error_code": code,
                }

            billing = self._build_billing_info(resolved_pid, balance=balance, quota=quota)
            billing["fetched_at"] = datetime.datetime.now().isoformat(timespec="seconds")
            if quota is not None or balance is not None:
                self._remember_provider_plan(resolved_pid, billing["plan_type"], quota=quota)
            models = [
                {
                    "id": model_id,
                    "pricing": lookup_model_pricing(resolved_pid, model_id),
                }
                for model_id in model_ids
            ]
            result = {
                "success": True,
                "models": models,
                "source": source,
                "provider": {
                    "id": resolved_pid,
                    "name": provider_name(resolved_pid),
                    "base_url": meta.get("base_url", ""),
                    "is_custom": resolved_pid == "custom",
                },
                "billing": billing,
            }
            if warning:
                result["warning"] = warning
            return result
        except Exception as e:
            code, message = localize_error_message(str(e))
            return {"success": False, "error": message, "error_code": code}

    def _ensure_active_provider_plan(self) -> None:
        """首次进入计费页时补探测当前 Key 类型与套餐档位信息，结果持久化到配置。"""
        try:
            api_url = str(self._config.get("api_url", "") or "").strip()
            provider_id = self._config.get("provider_id", "")
            resolved_pid = detect_provider(api_url, provider_id)
            if resolved_pid not in ("minimax", "kimi", "glm", "mimo"):
                return
            plans = self._config.get("provider_plan_types", {})
            known_type = plans.get(resolved_pid) if isinstance(plans, dict) else ""
            if known_type == "pay_as_you_go":
                return
            info_map = self._config.get("provider_plan_info", {})
            if (known_type == "token_plan" and isinstance(info_map, dict)
                    and info_map.get(resolved_pid)):
                return
            api_key = self._config.get("api_key", "")
            if not api_url or not api_key:
                return
            import httpx
            from core.proxy_manager import get_proxy_url
            with httpx.Client(timeout=5.0, proxy=get_proxy_url()) as client:
                quota = self._query_token_plan_quota(
                    client, resolved_pid, api_url, api_key)
                if quota:
                    self._remember_provider_plan(resolved_pid, "token_plan", quota=quota)
                    return
                req = balance_request(resolved_pid, api_url)
                if req:
                    balance = self._query_balance(client, resolved_pid, req, api_key)
                    if balance is not None:
                        self._remember_provider_plan(resolved_pid, "pay_as_you_go")
        except Exception:
            pass

    def get_billing_summary(self, days: int = 30) -> dict:
        """获取模型计费聚合数据（近 7/30 天或全部）。"""
        try:
            self._ensure_active_provider_plan()
            data = self._billing_service.get_summary(days)
            data["success"] = True
            return data
        except Exception as e:
            log.error(f"get_billing_summary failed: {e}")
            return {"success": False, "error": str(e)}

    def clear_billing_records(self) -> dict:
        """清空本地模型计费记录。"""
        try:
            deleted = self._billing_service.clear()
            return {"success": True, "deleted": deleted}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def import_history_estimates(self) -> dict:
        """把旧翻译历史按字符估算 token 并回算费用导入计费记录。"""
        try:
            data = self._billing_service.import_history_estimates()
            data["success"] = True
            return data
        except Exception as e:
            log.error(f"import_history_estimates failed: {e}")
            return {"success": False, "error": str(e)}
    
    def minimize_window(self) -> None:
        """最小化窗口（带收起动画）"""
        if self._window:
            try:
                import main as main_module
                if main_module._animate_main_window_minimize(self._window):
                    return
            except Exception as e:
                log.debug(f"Animated minimize failed, fallback: {e}")
            self._window.minimize()
    
    def set_on_top(self, on_top: bool) -> None:
        """
        设置窗口是否置顶。

        用 Win32 SetWindowPos 直接设置（对隐藏窗口也有效，实测稳定持久），
        并持久化到 config（唤起窗口时按此恢复，避免复选框状态漂移）。
        不依赖 pywebview 的 on_top 属性（其 setter 需 GUI 线程，跨线程调用可能死锁或
        静默失败；Win32 直设已完全可靠）。
        """
        if not self._window:
            return
        # 持久化用户意愿
        try:
            config.set("window_on_top", bool(on_top))
            config.save()
        except Exception:
            pass
        
        def _apply():
            try:
                import ctypes
                # hWndInsertAfter 必须是 64 位指针值——直接传 -1 会被 ctypes 按 32 位 c_int
                # 截断，SetWindowPos 收到错误句柄导致置顶无效。用 c_void_p(-1) 保证 64 位。
                u32 = win32_user32
                SWP_NOMOVE = 0x0002
                SWP_NOSIZE = 0x0001
                hwnd = u32.FindWindowW(None, APP_NAME)
                if hwnd:
                    flag = ctypes.c_void_p(-1) if on_top else ctypes.c_void_p(-2)
                    ok = u32.SetWindowPos(hwnd, flag, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
                    log.info(f"Window on_top={on_top} via Win32 (hwnd={hwnd:#x}, ok={ok})")
            except Exception as e:
                log.warning(f"set_on_top error: {e}")
        
        import threading
        threading.Thread(target=_apply, daemon=True).start()
    
    def close_window(self) -> None:
        """关闭窗口（根据设置决定是否最小化到托盘）"""
        minimize_to_tray = config.get("minimize_to_tray", True)
        log.info(f"close_window called, minimize_to_tray={minimize_to_tray}")
        if minimize_to_tray and self._window:
            try:
                import main as main_module
                if not main_module._start_tray():
                    log.warning("Tray unavailable; minimizing window instead of hiding")
                    self._window.minimize()
                    return
                if not main_module._animate_main_window_hide(self._window):
                    self._window.hide()
                main_module._window_visible = False
            except Exception as e:
                log.warning(f"close_window tray/hide error: {e}")
                self._window.hide()
                try:
                    import main as main_module
                    main_module._window_visible = False
                except ImportError:
                    pass
            # 手动关闭窗口 = 取消置顶（窗口已隐藏，置顶无意义；
            # 避免托盘菜单"窗口置顶"仍显示开启状态，下次唤起不会意外置顶）
            try:
                if bool(config.get("window_on_top", False)):
                    self.set_on_top(False)
                    self.main_set_pinned_state(False)
                    log.info("Window closed: topmost cleared")
            except Exception:
                pass
            log.info("Window hidden to system tray")
        elif self._window:
            log.info("Destroying window")
            self._window.destroy()
    
    def resize(self, width: int, height: int) -> None:
        """记录并应用主窗口逻辑尺寸（JS 内容自适应调用）。

        不能用 pywebview window.resize：它以 WinForms 缓存的 Location 为锚点，
        而启动时 _on_main_loaded 跨线程 SetWindowPos 后缓存可能仍是 (-10000,-10000)，
        会把刚恢复位置的窗口重新移回屏幕外。这里改用 Win32 当前物理 rect。
        """
        if not self._window:
            return
        try:
            w = max(1, int(round(width)))
            h = max(1, int(round(height)))
        except Exception:
            return
        self._main_logical_size = (w, h)
        self.apply_main_resize()

    def apply_main_resize(self) -> None:
        """按主窗口当前所在屏 DPI 应用最近一次逻辑尺寸（保留左上角）。"""
        if not self._window:
            return
        size = getattr(self, "_main_logical_size", None)
        if not size:
            return
        logical_w, logical_h = size
        try:
            hwnd = self._window_hwnd_of(self._window)
            if hwnd:
                import ctypes

                class RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                rect = RECT()
                if win32_user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    left, top = int(rect.left), int(rect.top)
                    # 仍在屏幕外初始化位置：等 _on_main_loaded 定位后再按目标屏 DPI 应用
                    if left <= -9000 and top <= -9000:
                        return
                    from ui.windows.dpi import screen_scale_at
                    scale = screen_scale_at(
                        self, (left + int(rect.right)) // 2,
                        (top + int(rect.bottom)) // 2)
                    phys_w = max(1, int(round(logical_w * scale)))
                    phys_h = max(1, int(round(logical_h * scale)))
                    win32_user32.SetWindowPos(
                        hwnd, None, left, top, phys_w, phys_h,
                        0x0004 | 0x0010)  # NOZORDER | NOACTIVATE
                    return
        except Exception as e:
            log.debug(f"Main win32 resize failed, fallback to pywebview: {e}")
        try:
            self._window.resize(logical_w, logical_h)
        except Exception as e:
            log.error(f"Resize window error: {e}")
    
    def get_position(self) -> dict:
        """获取窗口位置"""
        if self._window:
            try:
                return {"x": self._window.x, "y": self._window.y}
            except Exception:
                return {"x": 0, "y": 0}
        return {"x": 0, "y": 0}
    
    def move_window(self, x: int, y: int) -> None:
        """移动窗口到指定位置"""
        if self._window:
            try:
                self._window.move(x, y)
            except Exception as e:
                log.error(f"Move window error: {e}")
    
    def move_relative(self, dx: int, dy: int) -> None:
        """相对移动主窗口（dx/dy 为 CSS 逻辑像素，跨屏按当前屏 DPI 换算物理位移）"""
        if self._window:
            try:
                hwnd = self._window_hwnd_of(self._window)
                if hwnd:
                    import ctypes
                    from ui.windows.dpi import screen_scale_at

                    class RECT(ctypes.Structure):
                        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                    rect = RECT()
                    if win32_user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                        scale = screen_scale_at(
                            self, (rect.left + rect.right) // 2,
                            (rect.top + rect.bottom) // 2)
                        px = int(round(dx * scale))
                        py = int(round(dy * scale))
                        win32_user32.SetWindowPos(
                            hwnd, None, int(rect.left) + px, int(rect.top) + py,
                            0, 0, 0x0001 | 0x0004 | 0x0010)
                        return
                x = self._window.x
                y = self._window.y
                self._window.move(x + dx, y + dy)
            except Exception as e:
                log.error(f"Move relative error: {e}")

    # ========== 划词翻译 ==========
    
    def translate_selection(self) -> dict:
        """
        划词翻译（备用方法，从热键管理器调用）
        """
        try:
            # 热键触发瞬间记录鼠标位置（供翻译完成后定位气泡）
            self._capture_mouse_pos()
            # 标记划词活动时间（剪贴板监听防双触发）
            self._last_selection_ts = time.time()
            
            from core.selection_translator import selection_translator, wait_user_copy
            selection_translator.set_translate_callback(self._do_translate)
            
            # 先获取选中文本（UIA 直读 → SendInput 自动复制）
            text = selection_translator.get_selected_text()
            if not text:
                # 目标应用免疫注入（IDEA 等 Java 应用/浏览器）：
                # 提示用户手动 Ctrl+C，并自动等待剪贴板变化后继续翻译
                log.info("Selection auto-copy failed, waiting for manual Ctrl+C")
                self._show_selection_error(
                    "自动复制未生效：请在目标应用中按 Ctrl+C 复制，将自动继续翻译…")
                text = wait_user_copy(timeout=8)
                if not text:
                    self._show_selection_error(
                        "自动复制未生效，请先 Ctrl+C 复制，再按快捷键")
                    return {"success": False, "error": "自动复制未生效"}
            
            # 立即显示"翻译中..."（气泡/窗口），翻译完成后更新内容
            self._show_selection_loading(text)
            
            result = self._do_translate(text)
            
            if result and result.get("success"):
                self._update_selection_result(text, result.get("translation", ""))
            elif result and not result.get("success"):
                self._show_selection_error(result.get("error", "划词翻译失败"))
            
            return result
        except Exception as e:
            log.error(f"translate_selection error: {e}", exc_info=True)
            return {"success": False, "error": str(e)}
    
    def translate_selection_callback(self, text: str) -> dict:
        """
        划词翻译回调（从键盘钩子调用）
        翻译文本 → 按配置显示结果（气泡或窗口）
        
        Args:
            text: 要翻译的文本
            
        Returns:
            dict: 翻译结果
        """
        try:
            # 回调触发时记录鼠标位置（供翻译完成后定位气泡）
            self._capture_mouse_pos()
            # 标记划词活动时间（剪贴板监听防双触发）
            self._last_selection_ts = time.time()
            
            if not text or not text.strip():
                self._show_selection_error("未获取到选中文本")
                return {"success": False, "error": "未获取到选中文本"}
            
            # 立即显示"翻译中..."（气泡/窗口），翻译完成后更新内容
            self._show_selection_loading(text)
            
            result = self._do_translate(text)
            
            if result and result.get("success"):
                self._update_selection_result(text, result.get("translation", ""))
            elif result and not result.get("success"):
                self._show_selection_error(result.get("error", "划词翻译失败"))
            
            return result
        except Exception as e:
            log.error(f"translate_selection_callback error: {e}", exc_info=True)
            return {"success": False, "error": str(e)}
    
    def _show_selection_loading(self, source_text: str) -> None:
        """立即显示"翻译中..."（气泡或窗口），提升响应速度"""
        display_mode = config.get("selection_display_mode", "bubble")
        if display_mode == "window":
            self._fallback_show_main(source_text, "翻译中...")
        else:
            self.show_bubble(source_text, "翻译中...")
            # loading 状态不自动隐藏（翻译可能超过 5 秒），等结果更新后再计时
            if self._bubble_timer:
                self._bubble_timer.cancel()
                self._bubble_timer = None
    
    def _update_selection_result(self, source_text: str, translation: str) -> None:
        """翻译完成后更新显示内容（气泡或窗口）"""
        display_mode = config.get("selection_display_mode", "bubble")
        if display_mode == "window":
            # 更新主窗口译文区内容
            self._push_selection_result(source_text, translation)
        else:
            # 更新气泡内容（不重新定位，保持当前位置）
            self._safe_js(self._js_call("__setBubbleContent", source_text, translation))
            # 重置自动隐藏定时器（翻译耗时可能超过 loading 的 5 秒）
            if self._bubble_timer:
                self._bubble_timer.cancel()
            import threading
            self._bubble_timer = threading.Timer(5.0, self.hide_bubble)
            self._bubble_timer.daemon = True
            self._bubble_timer.start()
            log.info("Bubble content updated with final result")
    
    def _show_selection_result(self, source_text: str, translation: str) -> None:
        """按配置的划词翻译窗口样式显示结果"""
        display_mode = config.get("selection_display_mode", "bubble")
        if display_mode == "window":
            log.info("Selection result shown in main window (mode=window)")
            self._fallback_show_main(source_text, translation)
        else:
            self.show_bubble(source_text, translation)
    
    def _show_selection_error(self, message: str) -> None:
        """按配置的划词翻译窗口样式显示错误"""
        display_mode = config.get("selection_display_mode", "bubble")
        if display_mode == "window":
            # 窗口模式：错误显示在主窗口（通过 toast 无法直接调用，显示在译文区）
            log.info(f"Selection error in main window mode: {redact_text(message)}")
            try:
                if self._window:
                    import main as main_module
                    anim_token, anim_hwnd = main_module._prepare_main_fade_in(self._window)
                    main_module._programmatic_show(self._window)
                    main_module._window_visible = True
                    # 显示错误到译文区
                    self._window.evaluate_js(self._js_call("__onTranslateError", str(message)))
                    main_module._finish_main_fade_in(self._window, anim_token, anim_hwnd)
            except Exception as e:
                log.debug(f"Window mode error display failed: {e}")
        else:
            self.show_bubble_error(message)
    
    def _do_translate(self, text: str) -> dict:
        """执行翻译（内部方法，供 selection_translator / 划词 / 剪贴板回调使用，非流式）"""
        try:
            result = self._translation_service.translate(text, on_chunk=None)
            if result.success:
                log.info(f"Selection translate success: {redact_text(result.translated_text, result.target_lang)}")
                return {
                    "success": True,
                    "translation": result.translated_text,
                    "source_text": text,
                    "source_lang": result.source_lang,
                    "target_lang": result.target_lang,
                    "engine": result.engine,
                    "fallback": bool(result.used_fallback),
                }
            code = result.error_code or localize_error_message(result.error_message)[0]
            log.warning(f"Selection translate failed: code={code}")
            return {"success": False, "error": result.error_message,
                    "error_code": code, "cancelled": bool(result.cancelled)}
        except Exception as e:
            log.error(f"_do_translate error: {e}", exc_info=True)
            code, message = localize_error_message(str(e))
            return {"success": False, "error": message, "error_code": code}

    def _show_window_for_selection(self):
        """显示主窗口（划词翻译时调用），临时置顶（按用户意愿恢复）"""
        try:
            if self._window:
                log.info("Showing window for selection translate...")
                import main as main_module
                anim_token, anim_hwnd = main_module._prepare_main_fade_in(self._window)
                main_module._programmatic_show(self._window)
                main_module._window_visible = True

                # 用 Win32 API 临时置顶（从 pywebview 线程调用，有正确的上下文）
                try:
                    import ctypes
                    u32 = win32_user32
                    SW_RESTORE = 9
                    SWP_NOMOVE = 0x0002
                    SWP_NOSIZE = 0x0001
                    HWND_TOPMOST = ctypes.c_void_p(-1)  # 64 位指针值
                    HWND_NOTOPMOST = ctypes.c_void_p(-2)
                    
                    hwnd = u32.FindWindowW(None, APP_NAME)
                    if hwnd:
                        u32.ShowWindow(hwnd, SW_RESTORE)
                        u32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
                        u32.SetForegroundWindow(hwnd)
                        # 按用户意愿恢复（未开启置顶则取消，避免复选框恒勾选）
                        if not bool(config.get("window_on_top", False)):
                            u32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
                        log.info(f"Window set topmost (hwnd={hwnd:#x})")
                except Exception as e:
                    log.debug(f"Win32 topmost failed: {e}")
                
                main_module._finish_main_fade_in(self._window, anim_token, anim_hwnd)
                log.info("Window shown and restored for selection translate")
            else:
                log.warning("_show_window_for_selection: no window available")
        except Exception as e:
            log.error(f"Failed to show window: {e}", exc_info=True)
    
    def _push_selection_result(self, source_text: str, translation: str):
        """
        将划词翻译结果推送到前端

        通过 evaluate_js 调用前端的 __onSelectionTranslate 回调
        """
        if not self._window:
            log.warning("_push_selection_result: no window available")
            return
        
        try:
            # 统一 JSON 序列化，避免 JS 注入问题
            js_code = self._js_call("__onSelectionTranslate", source_text, translation)

            log.info(f"Pushing selection result via evaluate_js: source_len={len(source_text)}, translation_len={len(translation)}")
            self._window.evaluate_js(js_code)
            log.info("Selection translate result pushed to frontend successfully")
            
        except Exception as e:
            log.error(f"Failed to push selection result to frontend: {e}", exc_info=True)

    # ========== 更新 ==========
    
    def check_update(self, force: bool = False) -> dict:
        """检查 GitHub 最新版本（限流/网络错误转中文提示）并解析校验值。"""
        try:
            return self._update_service.check_update(force=force)
        except TypeError:
            return self._update_service.check_update()

    def open_download_page(self, url: str) -> dict:
        """在浏览器中打开下载页面（仅允许 http/https）"""
        try:
            from app.validation import is_allowed_open_url
            if not is_allowed_open_url(url):
                return {"success": False, "error": "只允许打开 http/https 链接"}
            import webbrowser
            webbrowser.open(str(url))
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}


# 全局API实例
api = Api()
