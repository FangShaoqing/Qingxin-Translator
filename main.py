"""
Qingxin Translator - Main Entry Point (pywebview)
青欣翻译 - 程序入口
"""

import os

# 防御性限制数值库线程池：若开发环境或未来依赖间接导入 numpy，避免 OpenBLAS
# 默认线程池额外提交约 380MB 私有内存（打包版已通过 Skia raster surface 去除 numpy）。
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import sys
import threading
from pathlib import Path

# 声明 per-monitor v2 DPI 感知（必须在创建任何窗口前）：
# - 钩子/窗口坐标统一为物理像素（unaware 下笔记本 200% 屏按钮偏移 2 倍、主窗口模糊）
# - 主窗口跨屏时由 _dpi_follow_main_window 按逻辑尺寸×dpi/96 调整物理尺寸（防挤压/模糊）
try:
    import ctypes
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    pass

# 区分打包环境与开发环境
if getattr(sys, 'frozen', False):
    # PyInstaller --onefile 打包后，资源在临时解压目录
    ROOT_DIR = Path(sys._MEIPASS)
else:
    ROOT_DIR = Path(__file__).parent

sys.path.insert(0, str(ROOT_DIR))

from core.proxy_manager import setup_proxy
from core.logger import log, redact_text


def _verify_packaged_components():
    """打包版启动时校验关键组件完整性（skia）。

    背景：v0.3.3 起 Skia 自绘窗口依赖 skia.pyd；应用内更新/手动安装若被中断
    （复制到一半），会出现主程序已更新但 Skia 组件缺失 → 玻璃菜单/按钮/tooltip
    全部渲染失败。这里在启动早期检测并弹窗提示用户重新安装（v0.3.5 新增）。
    v0.3.17 起玻璃渲染改用 Skia raster surface，不再依赖 numpy。
    """
    try:
        if not getattr(sys, 'frozen', False):
            return  # 开发环境无需校验
        internal = Path(sys._MEIPASS)  # onefile 解压目录 / onedir 的 _internal
        missing = []
        if not (internal / "skia.cp314-win_amd64.pyd").exists():
            missing.append("Skia 渲染组件")
        if missing:
            log.warning(f"Packaged components MISSING: {missing} "
                        f"(install incomplete at {internal})")
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    None,
                    "青欣翻译安装不完整：缺少 " + "、".join(missing) + "。\n"
                    "这通常是因为安装被中断。请重新运行安装包完成安装，"
                    "否则部分功能（悬浮按钮/托盘菜单样式）将不可用。",
                    "青欣翻译 - 安装不完整", 0x10 | 0x40000)  # MB_ICONERROR | MB_SETFOREGROUND
            except Exception:
                pass
    except Exception as e:
        log.warning(f"Component check failed: {e}")


import webview
from api import api
from app.config import config
from app.constants import APP_NAME, APP_VERSION, DATA_DIR
from models.database import init_db, close_db
from core.translator import translator_manager
from core.llm_translator import llm_translator
from ui.windows.aux_factory import AuxWindowFactory

# 窗口可见状态追踪
_window_visible = True
_real_quit = False

# 主窗口引用（供后台线程使用主线程操作）
_main_window = None

# ---------- Main window motion (fade + content expand/collapse) ----------
_MAIN_FADE_OUT_MS = 150
_MAIN_FADE_IN_MS = 190
_main_anim_lock = threading.Lock()
_main_anim_token = 0


def _main_anim_new_token():
    global _main_anim_token
    with _main_anim_lock:
        _main_anim_token += 1
        return _main_anim_token


def _main_anim_is_current(token):
    with _main_anim_lock:
        return token == _main_anim_token


def _set_main_anim_passthrough(active):
    """Let programmatic minimize/restore/close bypass the WndProc animation hook."""
    try:
        from api import api as api_instance
        api_instance._main_anim_passthrough = bool(active)
    except Exception:
        pass


def _resolve_main_window(window=None):
    if window is not None:
        return window
    try:
        from api import api as api_instance
        win = getattr(api_instance, "_window", None)
        if win is not None:
            return win
    except Exception:
        pass
    try:
        return webview.windows[0] if webview.windows else None
    except Exception:
        return None


def _main_window_hwnd(window=None):
    try:
        from ui.windows.win32 import get_native_hwnd
        hwnd = get_native_hwnd(window or _resolve_main_window())
        if hwnd:
            return hwnd
    except Exception:
        pass
    try:
        return _find_window_hwnd()
    except Exception:
        return 0


def _eval_main_js(window, script):
    win = window or _resolve_main_window()
    if win is None:
        return
    try:
        win.evaluate_js(script)
    except Exception as e:
        log.debug(f"Main window JS failed: {e}")


def _prepare_main_fade_in(window=None):
    """Start a new transition generation and make the window transparent."""
    token = _main_anim_new_token()
    hwnd = _main_window_hwnd(window)
    if hwnd:
        try:
            from ui.windows.win32 import set_window_alpha
            set_window_alpha(hwnd, 0)
        except Exception as e:
            log.debug(f"Prepare main fade-in failed: {e}")
    return token, hwnd


def _finish_main_fade_in(window=None, token=None, hwnd=None, play_js=True):
    win = _resolve_main_window(window)
    if token is None:
        return
    if hwnd is None:
        hwnd = _main_window_hwnd(win)

    def _worker():
        try:
            if play_js:
                _eval_main_js(win, "window.__qxWindowEnter && window.__qxWindowEnter()")
            if hwnd and _main_anim_is_current(token):
                from ui.windows.window_animation import fade_window_alpha
                ok = fade_window_alpha(
                    hwnd, 0, 255, _MAIN_FADE_IN_MS, easing="out",
                    cancelled=lambda: not _main_anim_is_current(token))
                if ok and _main_anim_is_current(token):
                    from ui.windows.win32 import clear_window_alpha
                    clear_window_alpha(hwnd)
        except Exception as e:
            log.debug(f"Main fade-in failed: {e}")
            try:
                if hwnd:
                    from ui.windows.win32 import clear_window_alpha
                    clear_window_alpha(hwnd)
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True, name="MainWindowFadeIn").start()


def _programmatic_show(window):
    _set_main_anim_passthrough(True)
    try:
        window.show()
        window.restore()
    finally:
        _set_main_anim_passthrough(False)


def _animate_main_window_minimize(window=None):
    """Play exit motion, fade out, then minimize to the taskbar."""
    win = _resolve_main_window(window)
    if win is None:
        return False
    token = _main_anim_new_token()
    hwnd = _main_window_hwnd(win)

    def _worker():
        global _window_visible
        try:
            _eval_main_js(win, "window.__qxWindowExit && window.__qxWindowExit()")
            ok = True
            if hwnd:
                from ui.windows.window_animation import fade_window_alpha
                ok = fade_window_alpha(
                    hwnd, 255, 0, _MAIN_FADE_OUT_MS, easing="in",
                    cancelled=lambda: not _main_anim_is_current(token))
            if not ok or not _main_anim_is_current(token):
                return
            _set_main_anim_passthrough(True)
            try:
                win.minimize()
            finally:
                _set_main_anim_passthrough(False)
            _window_visible = False
            if hwnd:
                try:
                    from ui.windows.win32 import clear_window_alpha
                    clear_window_alpha(hwnd)
                except Exception:
                    pass
        except Exception as e:
            log.debug(f"Main minimize animation failed: {e}")
            _set_main_anim_passthrough(True)
            try:
                win.minimize()
            except Exception:
                pass
            finally:
                _set_main_anim_passthrough(False)
            if hwnd:
                try:
                    from ui.windows.win32 import clear_window_alpha
                    clear_window_alpha(hwnd)
                except Exception:
                    pass

    threading.Thread(target=_worker, daemon=True, name="MainWindowMinimize").start()
    return True


def _animate_main_window_hide(window=None, on_hidden=None):
    """Play exit motion, fade out, then hide to the system tray."""
    win = _resolve_main_window(window)
    if win is None:
        return False
    token = _main_anim_new_token()
    hwnd = _main_window_hwnd(win)

    def _worker():
        global _window_visible
        try:
            _eval_main_js(win, "window.__qxWindowExit && window.__qxWindowExit()")
            ok = True
            if hwnd:
                from ui.windows.window_animation import fade_window_alpha
                ok = fade_window_alpha(
                    hwnd, 255, 0, _MAIN_FADE_OUT_MS, easing="in",
                    cancelled=lambda: not _main_anim_is_current(token))
            if not ok or not _main_anim_is_current(token):
                return
            _set_main_anim_passthrough(True)
            try:
                win.hide()
            finally:
                _set_main_anim_passthrough(False)
            _window_visible = False
            if hwnd:
                try:
                    from ui.windows.win32 import clear_window_alpha
                    clear_window_alpha(hwnd)
                except Exception:
                    pass
            if on_hidden:
                try:
                    on_hidden()
                except Exception:
                    pass
        except Exception as e:
            log.debug(f"Main hide animation failed: {e}")
            try:
                win.hide()
            except Exception:
                pass
            _window_visible = False
            if hwnd:
                try:
                    from ui.windows.win32 import clear_window_alpha
                    clear_window_alpha(hwnd)
                except Exception:
                    pass

    threading.Thread(target=_worker, daemon=True, name="MainWindowHide").start()
    return True


def _animate_main_window_restore(window=None):
    """Animated restore for OS-driven taskbar clicks (WM_SYSCOMMAND SC_RESTORE)."""
    win = _resolve_main_window(window)
    if win is None:
        return False
    token, hwnd = _prepare_main_fade_in(win)

    def _worker():
        global _window_visible
        try:
            _programmatic_show(win)
            _window_visible = True
            if hwnd:
                try:
                    import ctypes
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
                except Exception:
                    pass
            _finish_main_fade_in(win, token, hwnd)
        except Exception as e:
            log.debug(f"Main restore animation failed: {e}")
            _set_main_anim_passthrough(False)
            if hwnd:
                try:
                    from ui.windows.win32 import clear_window_alpha
                    clear_window_alpha(hwnd)
                except Exception:
                    pass

    threading.Thread(target=_worker, daemon=True, name="MainWindowRestore").start()
    return True


def setup_app():
    """初始化应用（Composition root：显式构造服务并注入 Api）"""
    log.info("Initializing application...")

    # 初始化数据库
    init_db()
    log.info("Database initialized")

    # 历史保留期清理（history_retention_days=0 表示永久保留）
    try:
        from services.records import HistoryService
        purged = HistoryService(config_store=config).purge_expired()
        if purged:
            log.info(f"Purged {purged} expired history records")
    except Exception as e:
        log.warning(f"History retention purge failed: {e}")

    # 显式组合依赖并注入 Api（不依赖模块级隐式单例的替换）
    try:
        from services.translation import TranslationService
        from services.settings import SettingsService
        from services.records import FavoriteService, HistoryService
        from services.backup import BackupService
        from services.update import UpdateService
        from services.billing import BillingService
        fav_service = FavoriteService()
        history_service = HistoryService(config_store=config, favorite_service=fav_service)
        billing_service = BillingService(config_store=config)
        api.configure_services(
            config_store=config,
            favorite_service=fav_service,
            history_service=history_service,
            billing_service=billing_service,
            translation_service=TranslationService(
                config_store=config,
                history_sink=history_service.add_async,
                auto_copy=api._auto_copy_result,
                usage_sink=billing_service.record_result,
            ),
            settings_service=SettingsService(
                config_store=config,
                startup_check=api._is_startup_registered,
                startup_setter=api._set_startup_registered,
            ),
            backup_service=BackupService(
                config_store=config,
                close_db=close_db,
                init_db=init_db,
                reload_config=config.load,
            ),
            update_service=UpdateService(
                on_quit=api._quit_for_update,
                cache_path=DATA_DIR / "update_check_cache.json",
            ),
        )
        log.info("Services composed and injected into Api")
    except Exception as e:
        log.warning(f"Service composition failed, using Api defaults: {e}")

    # 注册翻译引擎
    translator_manager.register_engine(llm_translator)

    # 注册 Bing 备用引擎（主引擎失败且设置开启降级时使用）
    try:
        from core.bing_translator import bing_translator
        translator_manager.register_engine(bing_translator)
        log.info("Bing fallback engine registered")
    except Exception as e:
        log.warning(f"Failed to register Bing engine: {e}")

    # 打印可用引擎
    available = translator_manager.get_available_engines()
    log.info(f"Available translation engines: {available}")
    log.info(f"LLM available: {llm_translator.is_available()}")

    log.info(f"{APP_NAME} v{APP_VERSION} initialized")
    log.info(f"Config: {config.config_path}")


def cleanup_app():
    """清理应用资源"""
    log.info("Cleaning up...")
    
    # 停止系统托盘
    try:
        from core.tray_manager import tray_manager
        tray_manager.stop()
    except Exception as e:
        log.warning(f"Failed to stop tray: {e}")
    
    # 停止快捷键
    try:
        from core.hotkey_manager import hotkey_manager
        hotkey_manager.stop()
    except Exception as e:
        log.warning(f"Failed to stop hotkey: {e}")
    
    # 关闭 LLM 翻译器 HTTP 客户端
    try:
        from core.llm_translator import llm_translator
        llm_translator.close()
    except Exception as e:
        log.warning(f"Failed to close LLM translator: {e}")

    # 关闭 OCR 常驻 PowerShell 会话
    try:
        from core.ocr import ocr_engine
        ocr_engine.close()
    except Exception as e:
        log.warning(f"Failed to close OCR worker: {e}")

    # 关闭更新检查复用 HTTP 客户端
    try:
        from core.update_manager import close_update_http_client
        close_update_http_client()
    except Exception as e:
        log.debug(f"Failed to close update HTTP client: {e}")

    # 等待后台历史写入完成后关闭数据库
    try:
        from api import api as api_instance
        api_instance.flush_pending_history(timeout=2.0)
    except Exception as e:
        log.debug(f"Flush pending history failed: {e}")
    close_db()
    
    log.info(f"{APP_NAME} exited")


def _choose_webview_http_port(default_port: int = 42001) -> int:
    """选择本地静态资源服务端口：优先稳定端口，冲突时退回随机空闲端口。"""
    import socket
    for port in (default_port, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", port))
                return int(sock.getsockname()[1])
        except OSError:
            continue
    return 0


def _find_window_hwnd():
    """查找主窗口的 Win32 句柄"""
    import ctypes
    user32 = ctypes.windll.user32
    
    hwnd = user32.FindWindowW(None, APP_NAME)
    if hwnd:
        return hwnd
    
    # 备用：通过枚举窗口查找
    found = [0]
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    
    def enum_callback(hwnd_l, _):
        length = user32.GetWindowTextLengthW(hwnd_l)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd_l, buf, length + 1)
            if APP_NAME in buf.value:
                found[0] = hwnd_l
        return True
    
    user32.EnumWindows(WNDENUMPROC(enum_callback), 0)
    return found[0]


def _save_window_position(window) -> None:
    """保存主窗口位置和大小到配置（下次启动恢复）

    坐标保存为 Win32 物理像素（虚拟桌面），以兼容不同 DPI 的多显示器：
    pywebview 的 window.x/y 是按当前屏缩放后的逻辑坐标，在跨屏恢复时会落到错误位置。
    """
    try:
        import ctypes
        user32 = ctypes.windll.user32
        w = window.width
        h = window.height
        x = y = None
        try:
            handle = window.native.Handle
            hwnd = handle.ToInt64() if hasattr(handle, "ToInt64") else int(handle)
            if hwnd:
                class RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                rect = RECT()
                if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    x, y = int(rect.left), int(rect.top)
        except Exception:
            pass
        if x is None or y is None:
            x, y = window.x, window.y
        if x is None or y is None:
            return
        vx = int(user32.GetSystemMetrics(76))
        vy = int(user32.GetSystemMetrics(77))
        vw = int(user32.GetSystemMetrics(78))
        vh = int(user32.GetSystemMetrics(79))
        if vw <= 0 or vh <= 0:
            vx, vy = 0, 0
            vw, vh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        # 避免保存在虚拟桌面外或几乎完全离屏的位置
        if x < vx - 80 or y < vy - 80 or x > vx + vw - 80 or y > vy + vh - 80:
            return
        config.update({
            "window_x": int(x),
            "window_y": int(y),
            "window_width": int(w),
            "window_height": int(h),
        })
        log.info(f"Window position saved: ({x}, {y}) {w}x{h}")
    except Exception as e:
        log.debug(f"Save window position failed: {e}")


def _toggle_window():
    """
    切换窗口显示/隐藏（从快捷键调用）
    - 窗口隐藏时：显示窗口并置顶
    - 窗口可见时：隐藏窗口到托盘
    """
    global _window_visible
    try:
        window = webview.windows[0] if webview.windows else None
        if not window:
            log.warning("No window available for toggle")
            return
        
        # 用 Win32 检测窗口实际可见性（状态最可靠，避免 _window_visible 漂移）
        hwnd = _find_window_hwnd()
        if hwnd:
            try:
                import ctypes
                user32 = ctypes.windll.user32
                # IsWindowVisible 检测实际可见性 + 非最小化状态
                actually_visible = bool(user32.IsWindowVisible(hwnd)) and not user32.IsIconic(hwnd)
                if actually_visible != _window_visible:
                    log.info(f"Window state resynced: _window_visible {_window_visible} -> {actually_visible}")
                    _window_visible = actually_visible
            except Exception:
                pass
        
        # 判断窗口是否隐藏（以实际可见性为准）
        is_hidden = not _window_visible
        
        if is_hidden:
            # ---- 显示窗口 ----
            log.info("Toggle: showing window...")
            anim_token, anim_hwnd = _prepare_main_fade_in(window)

            # pywebview 方法
            try:
                _programmatic_show(window)
            except Exception:
                pass
            
            # Win32 API 强制置顶
            try:
                import ctypes
                user32 = ctypes.windll.user32
                kernel32 = ctypes.windll.kernel32
                
                hwnd = _find_window_hwnd()
                if hwnd:
                    SW_RESTORE = 9
                    SW_SHOW = 5
                    SWP_NOMOVE = 0x0002
                    SWP_NOSIZE = 0x0001
                    HWND_TOPMOST = ctypes.c_void_p(-1)

                    user32.ShowWindow(hwnd, SW_RESTORE)
                    user32.ShowWindow(hwnd, SW_SHOW)
                    # 临时置顶（拿前台用），稍后按用户意愿恢复
                    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)

                    # 强制窗口置顶 + 前台（多级保障）
                    try:
                        # 1) 总是先做 Alt 键击解锁（模拟"最近有输入"，允许 SetForegroundWindow）
                        user32.keybd_event(0x12, 0, 0, 0)          # Alt down
                        user32.keybd_event(0x12, 0, 0x0002, 0)     # Alt up
                        
                        # 2) AttachThreadInput：必须 attach【当前调用线程】与【前台线程】
                        #    （SetForegroundWindow 检查的是调用线程与前台线程的连接）
                        fg = user32.GetForegroundWindow()
                        fg_tid = user32.GetWindowThreadProcessId(fg, None)
                        my_tid = kernel32.GetCurrentThreadId()  # 当前调用（热键回调）线程
                        attached = False
                        if fg and fg_tid != my_tid and fg_tid != 0:
                            attached = user32.AttachThreadInput(my_tid, fg_tid, True)
                        
                        # 3) 设置前台 + 置顶
                        ok = user32.SetForegroundWindow(hwnd)
                        user32.BringWindowToTop(hwnd)
                        
                        if attached:
                            user32.AttachThreadInput(my_tid, fg_tid, False)
                        
                        # 4) 验证是否真的成为前台窗口，失败则再重试一次
                        if not ok or user32.GetForegroundWindow() != hwnd:
                            user32.keybd_event(0x12, 0, 0, 0)
                            user32.keybd_event(0x12, 0, 0x0002, 0)
                            ok2 = user32.SetForegroundWindow(hwnd)
                            user32.BringWindowToTop(hwnd)
                            log.info(f"SetForegroundWindow retry: ok={ok2}, fg={user32.GetForegroundWindow()==hwnd}")
                        else:
                            log.info(f"SetForegroundWindow ok (my_tid={my_tid}, fg_tid={fg_tid})")
                    except Exception as e:
                        log.debug(f"Foreground set failed: {e}")
                        user32.BringWindowToTop(hwnd)

                    # 闪烁任务栏
                    class FLASHWINFO(ctypes.Structure):
                        _fields_ = [
                            ("cbSize", ctypes.wintypes.UINT),
                            ("hwnd", ctypes.wintypes.HWND),
                            ("dwFlags", ctypes.wintypes.DWORD),
                            ("uCount", ctypes.wintypes.UINT),
                            ("dwTimeout", ctypes.wintypes.DWORD),
                        ]
                    fw = FLASHWINFO()
                    fw.cbSize = ctypes.sizeof(FLASHWINFO)
                    fw.hwnd = hwnd
                    fw.dwFlags = 0x3 | 0x0C
                    fw.uCount = 3
                    fw.dwTimeout = 0
                    user32.FlashWindowEx(ctypes.byref(fw))

                    log.info(f"Window forced to front (hwnd={hwnd:#x})")
                else:
                    log.warning("Could not find window handle")
            except Exception as e:
                log.debug(f"Win32 show failed: {e}")
            
            # 延迟一次置顶（窗口完全显示后再补一次，配合正确的线程 attach）
            try:
                import threading
                hwnd2 = _find_window_hwnd()
                if hwnd2:
                    def _re_topmost():
                        try:
                            import ctypes
                            user32_ = ctypes.windll.user32
                            SWP_NOMOVE = 0x0002
                            SWP_NOSIZE = 0x0001
                            # 临时置顶拿前台
                            user32_.SetWindowPos(hwnd2, ctypes.c_void_p(-1), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
                            # 延迟置顶后再尝试一次前台
                            fg2 = user32_.GetForegroundWindow()
                            fg2_tid = user32_.GetWindowThreadProcessId(fg2, None)
                            t2_tid = user32_.GetWindowThreadProcessId(hwnd2, None)
                            if fg2_tid != t2_tid:
                                user32_.AttachThreadInput(t2_tid, fg2_tid, True)
                            user32_.SetForegroundWindow(hwnd2)
                            if fg2_tid != t2_tid:
                                user32_.AttachThreadInput(t2_tid, fg2_tid, False)
                            # 按用户意愿恢复置顶（未开启则取消，避免复选框恒勾选）
                            if not bool(config.get("window_on_top", False)):
                                user32_.SetWindowPos(hwnd2, ctypes.c_void_p(-2), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
                            log.info(f"Window re-topmost (hwnd={hwnd2:#x})")
                        except Exception:
                            pass
                    threading.Timer(0.3, _re_topmost).start()
            except Exception:
                pass
            
            _finish_main_fade_in(window, anim_token, anim_hwnd)
            _window_visible = True

        else:
            # ---- 隐藏窗口 ----
            log.info("Toggle: hiding window to tray...")

            # 保存窗口位置（下次启动恢复）
            _save_window_position(window)

            minimize_to_tray = config.get("minimize_to_tray", True)
            if minimize_to_tray:
                if not _animate_main_window_hide(window):
                    try:
                        window.hide()
                    except Exception:
                        pass
                _window_visible = False
                log.info("Window hidden to system tray")
            else:
                # 不启用托盘时最小化窗口
                if not _animate_main_window_minimize(window):
                    try:
                        window.minimize()
                    except Exception:
                        pass
                _window_visible = False
                log.info("Window minimized")
    
    except Exception as e:
        log.error(f"Toggle window error: {e}")


def _show_window():
    """
    显示窗口（从托盘左键/菜单调用）
    强制前台+置顶（与热键唤起一致），确保在第三方 Dock 环境下也能可靠唤起
    """
    global _window_visible
    try:
        window = webview.windows[0] if webview.windows else None
        if not window:
            log.warning("No window available to show")
            return
        
        log.info("Showing window from tray...")
        anim_token, anim_hwnd = _prepare_main_fade_in(window)
        _programmatic_show(window)
        _window_visible = True
        _force_window_foreground()
        _finish_main_fade_in(window, anim_token, anim_hwnd)
        log.info("Window shown and restored")
    except Exception as e:
        log.error(f"Show window error: {e}")


def _force_window_foreground():
    """强制主窗口置顶+前台（Alt 解锁 + AttachThreadInput + 验证重试）

    注意：置顶是【临时】的——拿完前台后按用户意愿（config.window_on_top）恢复，
    否则每次唤起窗口都会永久置顶，导致托盘菜单"窗口置顶"复选框永远勾选。
    """
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = _find_window_hwnd()
        if not hwnd:
            return
        SW_RESTORE = 9
        SW_SHOW = 5
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        HWND_TOPMOST = ctypes.c_void_p(-1)  # 64 位指针值
        HWND_NOTOPMOST = ctypes.c_void_p(-2)

        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.ShowWindow(hwnd, SW_SHOW)
        # 临时置顶，确保拿到前台
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)

        # 强制前台（多级保障）：Alt 键击解锁 + attach 当前线程
        import threading
        kernel32 = ctypes.windll.kernel32
        try:
            # 1) Alt 键击解锁（模拟"最近有输入"）
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 0x0002, 0)
            # 2) AttachThreadInput 当前调用线程与前台线程
            fg = user32.GetForegroundWindow()
            fg_tid = user32.GetWindowThreadProcessId(fg, None)
            my_tid = kernel32.GetCurrentThreadId()
            attached = False
            if fg and fg_tid != my_tid and fg_tid != 0:
                attached = user32.AttachThreadInput(my_tid, fg_tid, True)
            # 3) 设置前台
            ok = user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
            if attached:
                user32.AttachThreadInput(my_tid, fg_tid, False)
            # 4) 验证，失败重试一次
            if not ok or user32.GetForegroundWindow() != hwnd:
                user32.keybd_event(0x12, 0, 0, 0)
                user32.keybd_event(0x12, 0, 0x0002, 0)
                user32.SetForegroundWindow(hwnd)
                user32.BringWindowToTop(hwnd)
        except Exception as e:
            log.debug(f"Foreground set failed: {e}")
            user32.BringWindowToTop(hwnd)

        # 按用户意愿恢复置顶状态（未开启置顶则取消 topmost，避免复选框恒勾选）
        try:
            want_top = bool(config.get("window_on_top", False))
            if not want_top:
                user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        except Exception as e:
            log.debug(f"Restore topmost failed: {e}")

        # 延迟 0.3s 补一次前台（窗口完全显示后）
        try:
            def _re_topmost():
                try:
                    user32_ = ctypes.windll.user32
                    SWP_NOMOVE = 0x0002
                    SWP_NOSIZE = 0x0001
                    # 临时置顶拿前台
                    user32_.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
                    user32_.SetForegroundWindow(hwnd)
                    # 按用户意愿恢复
                    if not bool(config.get("window_on_top", False)):
                        user32_.SetWindowPos(hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
                    log.info(f"Window re-topmost (hwnd={hwnd:#x})")
                except Exception:
                    pass
            threading.Timer(0.3, _re_topmost).start()
        except Exception:
            pass
        log.info(f"Window forced to front (hwnd={hwnd:#x})")
    except Exception as e:
        log.debug(f"Win32 show failed: {e}")


def _quit_app():
    """
    真正退出应用（从托盘调用）
    """
    global _real_quit
    log.info("Real quit requested from tray")
    _real_quit = True
    
    # 保存窗口位置（退出前）
    try:
        window = webview.windows[0] if webview.windows else None
        if window:
            _save_window_position(window)
    except Exception:
        pass
    
    # 检查待安装更新（"稍后安装"：退出时静默执行安装程序覆盖原程序）
    try:
        from core.update_manager import run_pending_install
        run_pending_install()
    except Exception:
        pass
    
    # 先停止托盘和快捷键
    try:
        from core.tray_manager import tray_manager
        tray_manager.stop()
    except Exception:
        pass
    
    try:
        from core.hotkey_manager import hotkey_manager
        hotkey_manager.stop()
    except Exception:
        pass
    
    # 停止鼠标拖选钩子
    try:
        from core.mouse_hook import mouse_selection_hook
        mouse_selection_hook.stop()
    except Exception:
        pass
    
    # 停止剪贴板监听
    try:
        from core.clipboard_monitor import clipboard_monitor
        clipboard_monitor.stop()
    except Exception:
        pass
    
    # 销毁所有窗口（pywebview 需全部窗口关闭后才退出事件循环）
    # 注意：必须先销毁气泡和托盘菜单窗口，否则事件循环永不退出
    try:
        from api import api as api_instance
        if api_instance._bubble_window:
            try:
                api_instance._bubble_window.destroy()
                log.info("Bubble window destroyed")
            except Exception as e:
                log.warning(f"Bubble destroy failed: {e}")
        if api_instance._tray_menu_window:
            try:
                api_instance._tray_menu_window.destroy()
                log.info("Tray menu window destroyed")
            except Exception as e:
                log.warning(f"Tray menu destroy failed: {e}")
        if api_instance._tray_tooltip_window:
            try:
                api_instance._tray_tooltip_window.destroy()
                log.info("Tray tooltip window destroyed")
            except Exception as e:
                log.warning(f"Tray tooltip destroy failed: {e}")
        if api_instance._hover_btn_window:
            try:
                api_instance._hover_btn_window.destroy()
                log.info("Hover button window destroyed")
            except Exception as e:
                log.warning(f"Hover button destroy failed: {e}")
    except Exception:
        pass
    
    # 销毁主窗口（触发 pywebview 退出循环）
    try:
        window = webview.windows[0] if webview.windows else None
        if window:
            window.destroy()
    except Exception as e:
        log.error(f"Quit app error: {e}")


def _trigger_selection_translate():
    """
    触发划词翻译（从热键管理器调用）
    读取剪贴板 → 翻译 → 显示窗口并推送结果
    """
    log.info("Selection translate hotkey triggered")
    try:
        from api import api
        result = api.translate_selection()
        if result and not result.get("success"):
            log.warning(f"Selection translate failed: {redact_text(result.get('error', 'unknown'))}")
    except Exception as e:
        log.error(f"Selection translate error: {e}", exc_info=True)


def _trigger_screenshot_translate():
    """截图翻译快捷键触发：框选屏幕 → OCR → 翻译（F5）"""
    try:
        from api import api as api_instance
        threading.Thread(
            target=api_instance.screenshot_translate,
            daemon=True, name="ScreenshotTranslate").start()
    except Exception as e:
        log.error(f"Screenshot translate error: {e}", exc_info=True)


def _setup_hotkey(window):
    """设置全局快捷键"""
    try:
        from core.hotkey_manager import hotkey_manager

        # 主窗口切换快捷键
        hotkey = config.get("hotkey", "")
        if hotkey:
            hid, err = hotkey_manager.register_hotkey(hotkey, _toggle_window)
            if err:
                log.warning(f"Window toggle hotkey failed: {hotkey} ({err})")
            else:
                log.info(f"Window toggle hotkey registered: {hotkey} (id={hid})")
        else:
            log.info("No window toggle hotkey configured")

        # 划词翻译快捷键（使用原热键管理器 + 剪贴板读取）
        selection_hotkey = config.get("selection_translate_hotkey", "")
        if selection_hotkey:
            try:
                from api import api
                from core.selection_translator import selection_translator
                selection_translator.set_translate_callback(api.translate_selection_callback)

                hid, err = hotkey_manager.register_hotkey(
                    selection_hotkey, _trigger_selection_translate)
                if err:
                    log.warning(f"Selection hotkey failed: {selection_hotkey} ({err})")
                else:
                    log.info(f"Selection translate hotkey registered: {selection_hotkey} (id={hid})")
            except Exception as e:
                log.error(f"Failed to register selection hotkey: {e}", exc_info=True)
        else:
            log.info("No selection translate hotkey configured")

        # 截图翻译快捷键（可选）
        screenshot_hotkey = config.get("screenshot_hotkey", "")
        if screenshot_hotkey:
            hid, err = hotkey_manager.register_hotkey(
                screenshot_hotkey, _trigger_screenshot_translate)
            if err:
                log.warning(f"Screenshot hotkey failed: {screenshot_hotkey} ({err})")
            else:
                log.info(f"Screenshot hotkey registered: {screenshot_hotkey} (id={hid})")

        # 检查监听器状态
        log.info(f"Hotkey manager running: {hotkey_manager._running}")
        log.info(f"Registered hotkeys: {list(hotkey_manager._callbacks.keys())}")

    except Exception as e:
        log.error(f"Failed to setup hotkeys: {e}", exc_info=True)


def _on_tray_right_click(x: int, y: int):
    """
    托盘右键点击回调：显示自定义菜单（独立小窗口渲染，风格与应用一致）
    """
    try:
        from api import api as api_instance
        api_instance.show_tray_menu(x, y)
        log.info(f"Tray right-click at ({x}, {y}), custom menu requested")
    except Exception as e:
        log.error(f"Tray right-click failed: {e}")


def _on_tray_hover(x: int, y: int):
    """
    托盘图标鼠标悬停回调：显示自定义 tooltip（应用风格小卡片）
    """
    try:
        from api import api as api_instance
        mode = config.get("selection_display_mode", "bubble")
        mode_text = "气泡模式" if mode == "bubble" else "窗口模式"
        api_instance.show_tray_tooltip(x, y, mode_text)
    except Exception as e:
        log.debug(f"Tray hover failed: {e}")


def _start_tray():
    """确保系统托盘图标已启动，返回是否可用。"""
    try:
        from core.tray_manager import tray_manager
        started = tray_manager.start(
            on_show=_show_window,
            on_quit=_quit_app,
            on_right_click=_on_tray_right_click,
            on_hover=_on_tray_hover
        )
        if started:
            # 设置初始托盘提示（显示当前划词模式）
            try:
                from api import api as api_instance
                api_instance._update_tray_tooltip()
            except Exception:
                pass
            log.info("System tray initialized")
        return bool(started)
    except Exception as e:
        log.warning(f"Failed to start system tray: {e}")
        return False


def _sync_tray_for_setting(enabled):
    """设置变更时同步托盘图标生命周期。"""
    if enabled:
        return _start_tray()
    try:
        from core.tray_manager import tray_manager
        tray_manager.stop()
    except Exception as e:
        log.warning(f"Failed to stop system tray: {e}")
    return False


def _setup_tray(window):
    """设置系统托盘"""
    if config.get("minimize_to_tray", True):
        _start_tray()
    else:
        log.info("System tray disabled by config")


def _on_closing(window):
    """
    窗口关闭事件处理（处理 Alt+F4 或 OS 关闭按钮）
    """
    global _window_visible, _real_quit

    # 如果是真正的退出（托盘退出），允许关闭
    if _real_quit:
        log.info("Closing: real quit, allowing close")
        return True

    minimize_to_tray = config.get("minimize_to_tray", True)
    if minimize_to_tray:
        if not _start_tray():
            log.warning("Tray unavailable; closing instead of hiding")
            return True
        log.info("Closing: minimize to tray instead of quit")
        if not _animate_main_window_hide(window):
            try:
                window.hide()
            except Exception:
                pass
        _window_visible = False
        return False  # 阻止默认关闭行为

    log.info("Closing: allowing close")
    return True  # 允许关闭


# 单实例互斥体句柄（模块级保持引用，防止 GC 提前释放导致互斥失效）
_MUTEX_HANDLE = None


def _acquire_single_instance() -> bool:
    """单实例控制：创建命名互斥体。

    - 互斥体已存在（ERROR_ALREADY_EXISTS=183）→ 已有实例在运行：
      唤起其主窗口（如果找到）并返回 False（调用方退出）
    - 创建成功 → 本实例持有互斥体，返回 True
    - 创建失败（权限等异常）→ 不阻塞，放行（返回 True）

    开发版（python main.py）与安装版（exe）使用同一互斥体名，互相排斥。
    Mutex 由进程持有，进程退出时自动释放。
    """
    global _MUTEX_HANDLE
    try:
        import ctypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        MUTEX_NAME = "Local\\QingxinTranslator_SingleInstance"
        _MUTEX_HANDLE = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not _MUTEX_HANDLE:
            log.debug("Single instance mutex creation failed, allowing start")
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            # 已有实例：唤起其主窗口（尽力而为），本实例退出
            try:
                import ctypes as _c
                user32 = _c.windll.user32
                hwnd = user32.FindWindowW(None, APP_NAME)
                if hwnd:
                    # 优先通知已有实例走统一的展开动画（WM_USER+13）
                    posted = user32.PostMessageW(hwnd, 0x0400 + 13, 0, 0)
                    if not posted:
                        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                        user32.ShowWindow(hwnd, 5)  # SW_SHOW
                        user32.SetForegroundWindow(hwnd)
                    log.info("Existing instance found, its window activated; new instance exits")
                else:
                    log.info("Existing instance found (window not found); new instance exits")
            except Exception as e:
                log.debug(f"Activate existing window failed: {e}")
            return False
        return True
    except Exception as e:
        log.debug(f"Single instance check failed: {e}")
        return True


def main():
    """主函数"""
    proxy = setup_proxy()
    log.info("=" * 50)
    log.info("Qingxin Translator starting...")
    log.info(f"Proxy: {proxy or 'None'}")
    _verify_packaged_components()
    # 单实例控制：已有一个实例时唤起其窗口并退出
    if not _acquire_single_instance():
        return
    log.info("Starting main function...")
    
    # 初始化应用
    setup_app()
    
    # 获取窗口配置
    window_config = config.get("window", {})
    width = window_config.get("width", 520)
    height = window_config.get("height", 200)  # 初始高度，JS会动态调整
    min_width = window_config.get("min_width", 420)
    min_height = window_config.get("min_height", 120)
    
    # 读取上次保存的窗口位置（优先恢复，否则屏幕外创建等 loaded 后居中）
    saved_x = config.get("window_x")
    saved_y = config.get("window_y")
    saved_w = config.get("window_width")
    saved_h = config.get("window_height")
    
    # 创建主窗口 - 使用js_api参数传递API
    # 屏幕外创建（避免 WebView2 初始化时的白屏/黑屏闪烁），页面加载完成后移到上次位置或屏幕中央
    window = webview.create_window(
        title=APP_NAME,
        url=str(ROOT_DIR / "web" / "index.html") + "?v=" + str(int(__import__('time').time())),  # 时间戳防 WebView2 缓存旧 CSS
        width=saved_w if saved_w else width,
        height=saved_h if saved_h else height,
        min_size=(min_width, min_height),
        resizable=True,
        frameless=True,
        easy_drag=False,  # 禁用全局拖动，只允许标题栏拖动
        on_top=False,
        x=-10000,  # 屏幕外创建，加载完成后再显示（避免启动闪烁）
        y=-10000,
        background_color="#FFFFFF",
        # 禁用 pywebview 的 DWM 1px 玻璃边框/阴影 hack：Windows 11 下会在
        # 圆角 WebView 内容的四个角渲染出深色小角（浅色背景尤其明显）
        shadow=False,
        js_api=api
    )
    
    # 页面加载完成后移到上次位置或屏幕中央（避免 WebView2 白/黑屏闪烁）
    def _on_main_loaded():
        try:
            import ctypes
            user32 = ctypes.windll.user32
            screen_w = user32.GetSystemMetrics(0)
            screen_h = user32.GetSystemMetrics(1)
            win_w = window.width
            win_h = window.height

            # 优先恢复上次保存的位置（物理像素，支持多显示器/不同 DPI/负坐标）
            if saved_x is not None and saved_y is not None:
                vx = int(user32.GetSystemMetrics(76))
                vy = int(user32.GetSystemMetrics(77))
                vw = int(user32.GetSystemMetrics(78))
                vh = int(user32.GetSystemMetrics(79))
                if vw <= 0 or vh <= 0:
                    vx, vy = 0, 0
                    vw, vh = screen_w, screen_h
                sx = max(vx, min(int(saved_x), vx + vw - 100))
                sy = max(vy, min(int(saved_y), vy + vh - 100))
                moved = False
                try:
                    handle = window.native.Handle
                    hwnd = handle.ToInt64() if hasattr(handle, "ToInt64") else int(handle)
                    if hwnd:
                        moved = bool(user32.SetWindowPos(
                            hwnd, None, sx, sy, 0, 0,
                            0x0001 | 0x0004 | 0x0010))  # NOSIZE | NOZORDER | NOACTIVATE
                except Exception:
                    moved = False
                if not moved:
                    window.move(sx, sy)
                log.info(f"Main window restored to ({sx}, {sy})")
            else:
                # 无保存位置：屏幕居中
                cx = max(0, (screen_w - win_w) // 2)
                cy = max(0, (screen_h - win_h) // 2)
                window.move(cx, cy)
                log.info(f"Main window moved to center ({cx}, {cy})")

            # 请求 DWM 原生圆角：与 shadow=False 配合，四角真正透明裁圆，
            # 不带浅色/深色壁纸上的方角或 DWM 深色边框
            try:
                from ui.windows.win32 import get_native_hwnd, set_round_corners, ensure_minimize_box
                main_hwnd = get_native_hwnd(window) or _find_window_hwnd()
                set_round_corners(main_hwnd)
                # 无边框 Form 默认缺少 WS_MINIMIZEBOX，任务栏点击不会最小化
                ensure_minimize_box(main_hwnd)
            except Exception as e:
                log.debug(f"Apply main rounded corners failed: {e}")

            # 页面加载早期 JS 可能已调用 api.resize（记录逻辑尺寸）；定位后按
            # 目标屏 DPI 应用一次，避免沿用屏幕外初始化位置的 DPI 或尺寸
            try:
                api.apply_main_resize()
            except Exception as e:
                log.debug(f"Apply main resize after positioning failed: {e}")

            # 显式显示并置于前台：窗口此前在 (-10000,-10000) 创建，确保移动到
            # 可见位置后不会只剩任务栏图标
            anim_token, anim_hwnd = _prepare_main_fade_in(window)
            try:
                _programmatic_show(window)
            except Exception as e:
                log.debug(f"Show main window after positioning failed: {e}")
            _force_window_foreground()
            _finish_main_fade_in(window, anim_token, anim_hwnd)
        except Exception as e:
            log.debug(f"Position window failed: {e}")
    window.events.loaded += _on_main_loaded
    
    # 设置窗口引用
    api.set_window(window)

    # 辅助窗口（气泡/托盘菜单/托盘 tooltip/悬浮按钮）按需惰性创建：
    # 100% DPI 下托盘卡片走 Skia 自绘，无需为它们常驻 WebView2 进程
    api.set_aux_window_factory(AuxWindowFactory(
        api, ROOT_DIR, is_real_quit=lambda: _real_quit))

    # 注册窗口关闭事件（处理 Alt+F4 等 OS 级关闭）
    window.events.closing += _on_closing
    
    # 启动后的初始化函数
    def on_started():
        log.info("pywebview started, initializing components...")

        # 设置快捷键（RegisterHotKey 后端自带就绪握手，无需固定 sleep）
        _setup_hotkey(window)
        
        # 主窗口跨屏 DPI 自适应（per-monitor v2）：
        # 拖动到不同 DPI 屏幕时，窗口物理尺寸 = 逻辑尺寸 × dpi/96，内容 1:1 渲染不模糊/不挤压
        try:
            from api import api as api_instance
            api_instance.start_main_dpi_follow(window)
        except Exception as e:
            log.warning(f"Main window DPI follow failed: {e}")
        
        # 设置系统托盘（先于悬浮桥接，避免被其等待主窗口 shown 阻塞）
        _setup_tray(window)

        # 启动鼠标拖选钩子（选区悬浮翻译按钮，配置开关控制）
        try:
            if config.get("selection_hover_button", True):
                from core.mouse_hook import mouse_selection_hook
                from api import api as api_instance
                mouse_selection_hook.start(on_select=api_instance.show_hover_btn)
                log.info("Mouse selection hook started (hover button)")
            else:
                log.info("Hover button disabled by config")
        except Exception as e:
            log.warning(f"Mouse selection hook failed: {e}")

        # 启动剪贴板监听（复制即翻译，配置开关控制，默认关闭）
        try:
            if config.get("clipboard_auto_translate", False):
                from core.clipboard_monitor import clipboard_monitor
                from api import api as api_instance
                clipboard_monitor.start(on_text=api_instance._on_clipboard_text)
                log.info("Clipboard monitor started (auto translate)")
            else:
                log.info("Clipboard monitor disabled by config")
        except Exception as e:
            log.warning(f"Clipboard monitor failed: {e}")

        # 悬浮按钮 UI 线程桥：worker 探测成功后 PostMessage 到主窗口，
        # 子类化 WndProc 在 UI 线程创建 glass（ULW 内容合成要求 UI 线程）
        try:
            from api import api as api_instance
            api_instance.start_main_hover_bridge(window)
        except Exception as e:
            log.warning(f"Main window hover bridge failed: {e}")

        log.info("All components initialized")

    # 运行应用（持久化 WebView2 配置目录，避免每次启动重建临时 profile）
    webview_storage_dir = DATA_DIR / "webview2"
    try:
        webview_storage_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        log.warning(f"Create WebView2 storage dir failed: {e}")
    log.info("Starting pywebview...")
    webview.start(
        debug=config.get("debug", False),
        func=on_started,
        private_mode=False,
        storage_path=str(webview_storage_dir),
        http_port=_choose_webview_http_port(),
    )
    
    # 清理
    cleanup_app()


if __name__ == "__main__":
    # 关键：把 __main__ 注册为 'main' 模块别名。
    # api.py 中 `import main as main_module` 依赖此别名拿到同一个模块对象；
    # 否则 main.py 会被二次加载（两个模块实例），_real_quit 等全局变量分裂，
    # 导致托盘退出时 closing 回调读到的 _real_quit 永远是 False、窗口无法关闭。
    sys.modules['main'] = sys.modules['__main__']
    main()
