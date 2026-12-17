"""
Qingxin Translator - Hotkey Manager
全局快捷键管理器

默认使用 Win32 RegisterHotKey + 独立线程消息队列（空闲零轮询、低 CPU）：
- 线程内 RegisterHotKey(hWnd=NULL) → WM_HOTKEY 投递到该线程消息队列
- 触发后等待组合键全部松开再回调（保留划词 auto-copy 的"松开触发"语义）
- 若设置环境变量 QINGXIN_HOTKEY_BACKEND=poll 或注册设施不可用，可回退到
  50ms 轮询实现（GetAsyncKeyState）。
"""

import ctypes
import os
import threading
import time
from ctypes import wintypes
from typing import Callable, Dict, Optional, FrozenSet, Tuple

from core.logger import log

user32 = ctypes.WinDLL('user32', use_last_error=True)

# 虚拟键码
VK_MAP = {
    'a': 0x41, 'b': 0x42, 'c': 0x43, 'd': 0x44, 'e': 0x45,
    'f': 0x46, 'g': 0x47, 'h': 0x48, 'i': 0x49, 'j': 0x4A,
    'k': 0x4B, 'l': 0x4C, 'm': 0x4D, 'n': 0x4E, 'o': 0x4F,
    'p': 0x50, 'q': 0x51, 'r': 0x52, 's': 0x53, 't': 0x54,
    'u': 0x55, 'v': 0x56, 'w': 0x57, 'x': 0x58, 'y': 0x59,
    'z': 0x5A, '0': 0x30, '1': 0x31, '2': 0x32, '3': 0x33,
    '4': 0x34, '5': 0x35, '6': 0x36, '7': 0x37, '8': 0x38,
    '9': 0x39, 'f1': 0x70, 'f2': 0x71, 'f3': 0x72, 'f4': 0x73,
    'f5': 0x74, 'f6': 0x75, 'f7': 0x76, 'f8': 0x77, 'f9': 0x78,
    'f10': 0x79, 'f11': 0x7A, 'f12': 0x7B, 'space': 0x20,
    'enter': 0x0D, 'tab': 0x09, 'esc': 0x1B, 'escape': 0x1B,
}

# 修饰键 VK 码
MODIFIER_VKS = {0x10, 0x11, 0x12, 0x5B, 0x5C}  # Shift, Ctrl, Alt, LWin, RWin
_MOD_VK_TO_REGISTER = {
    0x11: 0x0002,  # MOD_CONTROL
    0x10: 0x0004,  # MOD_SHIFT
    0x12: 0x0001,  # MOD_ALT
    0x5B: 0x0008,  # MOD_WIN
    0x5C: 0x0008,
}
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_APP_CMD = 0x8000 + 1
WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409


class HotkeyManager:
    """全局快捷键管理器"""

    _instance = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._hotkeys: Dict[int, tuple] = {}       # id -> (hotkey_str, frozenset of vks)
        self._callbacks: Dict[int, Callable] = {}
        self._hotkey_id_counter = 100
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._thread_id = None
        self._backend = (
            "poll" if os.environ.get("QINGXIN_HOTKEY_BACKEND", "").lower() == "poll"
            else "register"
        )
        self._pending_lock = threading.Lock()
        self._pending_registers = []
        self._pending_unregisters = []
        self._registered_ids = set()
        self._initialized = True

    # ---------- 公共接口（保持旧签名） ----------
    def start(self, hotkey_str: str, callback: Callable) -> bool:
        hotkey_id, _ = self.register_hotkey(hotkey_str, callback)
        return hotkey_id is not None

    def register(self, hotkey_str: str, callback: Callable) -> Optional[int]:
        hotkey_id, _ = self.register_hotkey(hotkey_str, callback)
        return hotkey_id

    def register_hotkey(self, hotkey_str: str, callback: Callable) -> Tuple[Optional[int], str]:
        """注册快捷键并返回 (hotkey_id, 错误原因)；失败时清理状态且不影响旧快捷键。"""
        ok, reason = self.validate_hotkey(hotkey_str)
        if not ok:
            log.error(f"Failed to parse hotkey '{hotkey_str}': {reason}")
            return None, reason

        vks = self._parse_hotkey(hotkey_str)
        parsed = self._parse_register_hotkey(hotkey_str)
        hotkey_id = self._hotkey_id_counter
        self._hotkey_id_counter += 1

        if self._backend == "register" and parsed is None:
            return None, "快捷键格式无效"

        if self._backend == "register":
            if not self._ensure_listener_started():
                log.warning("RegisterHotKey listener unavailable, falling back to polling")
                self._backend = "poll"

        self._hotkeys[hotkey_id] = (hotkey_str, vks)
        self._callbacks[hotkey_id] = callback

        if self._backend == "poll":
            if not self._running:
                self._start_poll_listener()
            log.info(f"Hotkey registered (poll): {hotkey_str} (id={hotkey_id})")
            return hotkey_id, ""

        entry = {"id": hotkey_id, "mods": parsed[0], "vk": parsed[1],
                 "event": threading.Event(), "ok": False, "error": ""}
        with self._pending_lock:
            self._pending_registers.append(entry)
        self._wake_listener()
        if not entry["event"].wait(timeout=2.0):
            entry["ok"] = False
            entry["error"] = "快捷键注册超时"
        if not entry["ok"]:
            self._hotkeys.pop(hotkey_id, None)
            self._callbacks.pop(hotkey_id, None)
            log.error(f"Failed to register hotkey '{hotkey_str}': {entry['error']}")
            return None, entry["error"]

        log.info(f"Hotkey registered: {hotkey_str} (id={hotkey_id}, backend=register)")
        return hotkey_id, ""

    def unregister(self, hotkey_id: int) -> bool:
        if hotkey_id not in self._callbacks:
            return False
        del self._callbacks[hotkey_id]
        self._hotkeys.pop(hotkey_id, None)
        if self._backend == "register" and self._running:
            ack = threading.Event()
            with self._pending_lock:
                self._pending_unregisters.append((hotkey_id, ack))
            self._wake_listener()
            ack.wait(timeout=1.0)
        log.info(f"Hotkey {hotkey_id} unregistered")
        if not self._callbacks:
            self._stop_listener()
        return True

    def stop(self):
        self._stop_listener()
        self._callbacks.clear()
        self._hotkeys.clear()
        log.info("Hotkey manager stopped")

    # ---------- 校验 / 解析 ----------
    def validate_hotkey(self, hotkey_str: str) -> Tuple[bool, str]:
        if not isinstance(hotkey_str, str) or not hotkey_str.strip():
            return False, "快捷键不能为空"
        parts = [p.strip().lower() for p in hotkey_str.split("+")]
        modifiers = 0
        main_keys = 0
        for part in parts:
            if part in ("ctrl", "control", "shift", "alt", "cmd", "win"):
                modifiers += 1
                continue
            if part in VK_MAP or len(part) == 1:
                main_keys += 1
                continue
            return False, f"无法识别的按键：{part}"
        if modifiers < 1:
            return False, "快捷键至少需要一个修饰键（Ctrl/Alt/Shift/Win）"
        if main_keys != 1:
            return False, "快捷键需要且只能包含一个主键"
        return True, ""

    def _parse_hotkey(self, hotkey_str: str) -> Optional[FrozenSet[int]]:
        """解析快捷键为 VK 码集合（用于轮询与触发后等待松开）"""
        try:
            parts = [p.strip().lower() for p in hotkey_str.split("+")]
            vks = set()
            for part in parts:
                if part in ('ctrl', 'control'):
                    vks.add(0x11)
                elif part == 'shift':
                    vks.add(0x10)
                elif part == 'alt':
                    vks.add(0x12)
                elif part in ('cmd', 'win'):
                    vks.add(0x5B)
                elif part in VK_MAP:
                    vks.add(VK_MAP[part])
                elif len(part) == 1:
                    vks.add(ord(part.upper()))
                else:
                    return None
            return frozenset(vks) if vks else None
        except Exception as e:
            log.error(f"Parse hotkey error: {e}")
            return None

    def _parse_register_hotkey(self, hotkey_str: str) -> Optional[Tuple[int, int]]:
        """解析为 (RegisterHotKey 修饰键掩码, 主键 VK)。"""
        try:
            parts = [p.strip().lower() for p in hotkey_str.split("+")]
            mods = 0
            main_vk = None
            for part in parts:
                if part in ('ctrl', 'control'):
                    mods |= 0x0002
                elif part == 'shift':
                    mods |= 0x0004
                elif part == 'alt':
                    mods |= 0x0001
                elif part in ('cmd', 'win'):
                    mods |= 0x0008
                elif part in VK_MAP:
                    main_vk = VK_MAP[part]
                elif len(part) == 1:
                    main_vk = ord(part.upper())
                else:
                    return None
            if not mods or main_vk is None:
                return None
            return mods, main_vk
        except Exception:
            return None

    # ---------- RegisterHotKey 后端 ----------
    def _wake_listener(self):
        if self._thread_id:
            try:
                user32.PostThreadMessageW(self._thread_id, WM_APP_CMD, 0, 0)
            except Exception as e:
                log.debug(f"Wake hotkey listener failed: {e}")

    def _ensure_listener_started(self) -> bool:
        if self._running and self._thread and self._thread.is_alive():
            return True
        self._stop_event.clear()
        self._ready_event.clear()
        self._thread = threading.Thread(
            target=self._register_loop, daemon=True, name="HotkeyRegisterHotKey")
        self._running = True
        self._thread.start()
        if not self._ready_event.wait(timeout=2.0):
            log.warning("Hotkey listener did not become ready in time")
            self._running = False
            return False
        return True

    def _register_loop(self):
        try:
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            self._thread_id = kernel32.GetCurrentThreadId()
            msg = wintypes.MSG()
            # 创建线程消息队列，确保后续 PostThreadMessage / GetMessage 可用
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
            self._ready_event.set()
            self._process_pending()
            while not self._stop_event.is_set():
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res == 0 or res == -1:
                    break
                if msg.message == WM_APP_CMD:
                    self._process_pending()
                elif msg.message == WM_HOTKEY:
                    hotkey_id = int(msg.wParam)
                    self._on_hotkey(hotkey_id)
                    self._process_pending()
                # 线程消息（hWnd=NULL）无需 Translate/Dispatch
        except Exception as e:
            log.error(f"Hotkey register loop error: {e}")
            self._ready_event.set()
        finally:
            try:
                for hid in list(self._registered_ids):
                    user32.UnregisterHotKey(None, int(hid))
            except Exception:
                pass
            self._registered_ids.clear()
            self._thread_id = None
            self._running = False

    def _process_pending(self):
        with self._pending_lock:
            registers = self._pending_registers[:]
            self._pending_registers.clear()
            unregisters = self._pending_unregisters[:]
            self._pending_unregisters.clear()
        for hid, ack in unregisters:
            try:
                user32.UnregisterHotKey(None, int(hid))
            except Exception:
                pass
            self._registered_ids.discard(int(hid))
            ack.set()
        for entry in registers:
            try:
                ok = user32.RegisterHotKey(
                    None, int(entry["id"]),
                    int(entry["mods"]) | MOD_NOREPEAT, int(entry["vk"]))
            except Exception as e:
                ok = 0
                entry["error"] = f"快捷键注册失败：{e}"
            if ok:
                self._registered_ids.add(int(entry["id"]))
                entry["ok"] = True
                entry["error"] = ""
            else:
                err = ctypes.get_last_error()
                if err == ERROR_HOTKEY_ALREADY_REGISTERED:
                    entry["error"] = "快捷键已被其他程序占用"
                else:
                    entry["error"] = f"快捷键注册失败（错误码 {err}）"
            entry["event"].set()

    def _on_hotkey(self, hotkey_id: int):
        """收到 WM_HOTKEY：等待所有组合键松开后再触发（保留划词复制语义）。"""
        entry = self._hotkeys.get(hotkey_id)
        if not entry:
            return
        hotkey_str, vks = entry
        cb = self._callbacks.get(hotkey_id)
        if not cb:
            return

        def _fire():
            try:
                deadline = time.time() + 3.0
                while time.time() < deadline:
                    if not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in vks):
                        break
                    time.sleep(0.01)
            except Exception:
                pass
            log.info(f"Hotkey triggered: {hotkey_str} (id={hotkey_id})")
            try:
                cb()
            except Exception as e:
                log.error(f"Hotkey callback failed: {e}")

        threading.Thread(target=_fire, daemon=True, name="HotkeyFire").start()

    # ---------- 轮询回退后端 ----------
    def _start_poll_listener(self):
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True, name="HotkeyPoll")
        self._thread.start()
        log.info("Hotkey poll thread started (fallback, 50ms)")

    def _stop_listener(self):
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            if self._thread_id:
                try:
                    user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
                except Exception:
                    pass
            self._thread.join(timeout=1.5)
        self._thread = None
        self._running = False
        self._thread_id = None

    def _poll_loop(self):
        """轮询按键状态（回退实现；松开全部按键后触发回调）。"""
        fired = set()
        while self._running and not self._stop_event.is_set():
            try:
                for hotkey_id, (hotkey_str, vks) in list(self._hotkeys.items()):
                    if self._all_keys_pressed(vks):
                        fired.add(hotkey_id)
                    elif hotkey_id in fired and self._all_keys_released(vks):
                        fired.discard(hotkey_id)
                        cb = self._callbacks.get(hotkey_id)
                        if cb:
                            log.info(f"Hotkey triggered (keyup): {hotkey_str} (id={hotkey_id})")
                            threading.Thread(target=cb, daemon=True).start()
            except Exception as e:
                log.error(f"Hotkey poll error: {e}")
            # 回退轮询间隔 50ms（原 15ms 忙轮询 CPU 占用高）
            self._stop_event.wait(timeout=0.05)

    def _all_keys_pressed(self, vks: FrozenSet[int]) -> bool:
        for vk in vks:
            if not (user32.GetAsyncKeyState(vk) & 0x8000):
                return False
        return True

    def _all_keys_released(self, vks: FrozenSet[int]) -> bool:
        return not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in vks)


hotkey_manager = HotkeyManager()
