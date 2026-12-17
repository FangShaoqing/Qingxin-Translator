"""
Qingxin Translator - Clipboard Monitor
剪贴板监听：复制文本后自动触发翻译（"复制即翻译"）

- 后台线程每 500ms 轮询剪贴板内容（哈希对比）
- 检测到文本变化且距上次复制 > 2s → 回调翻译
- 过滤：纯数字/短文本(<2字符)/纯空白/URL/重复内容
"""

import hashlib
import re
import threading
import time
from typing import Callable, Optional

from core.clipboard import get_clipboard_text
from core.logger import log

# 过滤规则：URL / 纯数字 / 纯空白
_URL_RE = re.compile(r'^https?://\S+$', re.IGNORECASE)
_NUM_RE = re.compile(r'^[\d\s.,%+-]+$')

# 敏感内容启发式（P2：复制 Key/Token/验证码不外发翻译）
_SENSITIVE_PREFIX_RE = re.compile(
    r'(^|[\s:="\'])(sk-[A-Za-z0-9._-]{12,}|sk_[A-Za-z0-9._-]{12,}|'
    r'gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|'
    r'xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{20,}|'
    r'Bearer\s+[A-Za-z0-9._\-]{12,}|'
    r'(?i:api[_-]?key|token|password|passwd|secret|authorization)\s*[:=]\s*\S{6,})'
)
_RANDOM_TOKEN_RE = re.compile(r'^[A-Za-z0-9_\-+/=]{32,}$')
_OTP_RE = re.compile(
    r'(?i)(验证码|校验码|动态码|verification\s*code|security\s*code|\botp\b|\bcode\b)'
    r'[^\d]{0,8}\d{4,8}'
)


def is_sensitive_text(text: str) -> bool:
    """判断文本是否疑似密钥/Token/验证码/长随机串（命中则跳过自动翻译）。"""
    s = (text or "").strip()
    if not s:
        return False
    if _SENSITIVE_PREFIX_RE.search(s):
        return True
    if _RANDOM_TOKEN_RE.match(s) and any(c.isdigit() for c in s) and any(c.isalpha() for c in s):
        return True
    if _OTP_RE.search(s):
        return True
    if re.fullmatch(r'\d{4,8}', s):
        return True
    return False


class ClipboardMonitor:
    """剪贴板监听器"""

    def __init__(self):
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._on_text: Optional[Callable] = None
        self._last_hash = None
        self._last_time = 0.0
        self._interval = 0.5      # 轮询间隔（秒）
        self._min_gap = 2.0       # 两次触发最小间隔（秒）
        self._last_text = ""
        self._processing = False  # 翻译处理中标志（抑制连锁触发）
        self._paused = False      # 临时暂停（保留监听线程，不触发翻译）

    @property
    def is_paused(self) -> bool:
        return self._paused

    def pause(self) -> None:
        """临时暂停自动翻译（托盘/设置页使用，下次复制不触发）。"""
        self._paused = True
        log.info("Clipboard monitor paused")

    def resume(self) -> None:
        """恢复自动翻译。"""
        self._paused = False
        self._last_hash = None
        log.info("Clipboard monitor resumed")

    def start(self, on_text: Callable) -> bool:
        """启动剪贴板监听

        启动时把当前剪贴板内容标记为"已处理"——开启功能后只有剪贴板
        【更新】为新内容才触发翻译，不会因旧内容立即触发一次。
        """
        try:
            if self._running and self._thread and self._thread.is_alive():
                self._on_text = on_text
                return True
            self._on_text = on_text
            self._running = True
            self._stop_event.clear()
            # 记录当前剪贴板内容（视为已处理）
            try:
                cur = get_clipboard_text()
                if cur and cur.strip():
                    self._last_hash = hashlib.md5(
                        cur.strip().encode("utf-8", errors="ignore")).hexdigest()
                    self._last_time = time.time()
            except Exception:
                pass
            self._thread = threading.Thread(target=self._run, daemon=True, name="ClipboardMonitor")
            self._thread.start()
            log.info("Clipboard monitor started")
            return True
        except Exception as e:
            log.error(f"Clipboard monitor start failed: {e}")
            return False

    def stop(self):
        """停止剪贴板监听"""
        try:
            self._running = False
            self._stop_event.set()
            thread = self._thread
            if thread and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=1.0)
            log.info("Clipboard monitor stopped")
        except Exception as e:
            log.error(f"Clipboard monitor stop failed: {e}")

    def mark_handled(self, text: str):
        """标记某文本已被处理（auto-copy 写入剪贴板时调用，避免连锁触发）"""
        try:
            stripped = (text or "").strip()
            if stripped:
                self._last_hash = hashlib.md5(stripped.encode("utf-8", errors="ignore")).hexdigest()
                self._last_time = time.time()
        except Exception:
            pass

    def _run(self):
        current = threading.current_thread()
        try:
            while self._running and not self._stop_event.is_set():
                try:
                    # 翻译处理中/已暂停：跳过检测（避免 auto-copy 译文触发连锁翻译）
                    if self._processing or self._paused:
                        self._stop_event.wait(self._interval)
                        continue
                    text = get_clipboard_text()
                    if text and text.strip():
                        self._check_text(text)
                except Exception:
                    pass  # 剪贴板被占用等瞬时错误，静默跳过
                if self._stop_event.wait(self._interval):
                    break
        except Exception as e:
            log.error(f"Clipboard monitor thread error: {e}")
        finally:
            if self._thread is current:
                self._running = False

    def _check_text(self, text: str):
        """检查剪贴板文本是否应触发翻译"""
        try:
            stripped = text.strip()
            # 过滤：太短
            if len(stripped) < 2:
                return
            # 过滤：纯数字 / URL / 纯空白
            if _NUM_RE.match(stripped) or _URL_RE.match(stripped):
                return
            # 过滤：疑似密钥/Token/验证码/长随机串，避免外发敏感内容
            if is_sensitive_text(stripped):
                log.info("Clipboard text skipped (sensitive pattern)")
                return
            # 去重：同一内容只触发一次（剪贴板内容不变则不重复翻译）
            # 关键：不依赖时间窗——用户复制后剪贴板保持该内容，轮询不应再次触发；
            # 只有内容变化（用户复制了新文本）才触发
            h = hashlib.md5(stripped.encode("utf-8", errors="ignore")).hexdigest()
            if h == self._last_hash:
                return
            self._last_hash = h
            self._last_time = time.time()
            # 触发翻译（处理期间抑制检测，防止 auto-copy 连锁）
            if self._on_text:
                self._processing = True
                try:
                    self._on_text(stripped)
                except Exception as e:
                    log.error(f"Clipboard on_text callback failed: {e}")
                finally:
                    self._processing = False
        except Exception as e:
            log.debug(f"Clipboard check error: {e}")


# 全局实例
clipboard_monitor = ClipboardMonitor()
