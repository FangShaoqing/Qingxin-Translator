"""
Qingxin Translator - Logger
日志记录模块
"""

import hashlib
import sys
import logging
import threading
from logging.handlers import RotatingFileHandler


# 日志目录（使用 constants 中的 DATA_DIR，自动适配打包环境）
from app.constants import DATA_DIR
LOG_DIR = DATA_DIR / "logs"

# 日志文件路径
LOG_FILE = LOG_DIR / "app.log"


class Logger:
    """日志管理器（首次使用时才创建目录与处理器，避免导入副作用）"""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
            cls._instance._logger_obj = None
            cls._instance._lock = threading.Lock()
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

    def initialize(self):
        """显式初始化日志处理器（幂等）"""
        self._ensure_logger()

    def _ensure_logger(self):
        if self._logger_obj is not None:
            return self._logger_obj
        with self._lock:
            if self._logger_obj is not None:
                return self._logger_obj
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            logger = logging.getLogger("QingxinTranslator")
            logger.setLevel(logging.DEBUG)
            if not logger.handlers:
                self._setup_handlers(logger)
            self._logger_obj = logger
            return logger

    @property
    def _logger(self):
        return self._ensure_logger()

    def _setup_handlers(self, logger):
        """设置日志处理器"""
        # 控制台处理器（简洁格式）
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)
        console_format = logging.Formatter(
            '%(asctime)s | %(levelname)-8s | %(module)s | %(message)s',
            datefmt='%H:%M:%S'
        )
        console_handler.setFormatter(console_format)

        # 文件处理器（详细格式，自动轮转）
        file_handler = RotatingFileHandler(
            str(LOG_FILE),
            maxBytes=5 * 1024 * 1024,  # 5MB
            backupCount=7,
            encoding='utf-8'
        )
        file_handler.setLevel(logging.DEBUG)
        file_format = logging.Formatter(
            '%(asctime)s | %(levelname)-8s | %(module)s:%(funcName)s:%(lineno)d | %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        file_handler.setFormatter(file_format)

        logger.addHandler(console_handler)
        logger.addHandler(file_handler)

    def debug(self, msg, *args, **kwargs):
        self._ensure_logger().debug(msg, *args, **kwargs)

    def info(self, msg, *args, **kwargs):
        self._ensure_logger().info(msg, *args, **kwargs)

    def warning(self, msg, *args, **kwargs):
        self._ensure_logger().warning(msg, *args, **kwargs)

    def error(self, msg, *args, **kwargs):
        self._ensure_logger().error(msg, *args, **kwargs)

    def exception(self, msg, *args, **kwargs):
        self._ensure_logger().exception(msg, *args, **kwargs)

    def get_log_file(self):
        """获取日志文件路径"""
        return LOG_FILE

    def clear_log_file(self) -> None:
        """清空当前日志文件（关闭并重开文件处理器，兼容 Windows 文件占用）。"""
        handlers = list(self._ensure_logger().handlers)
        for handler in handlers:
            if isinstance(handler, RotatingFileHandler):
                try:
                    if handler.stream:
                        handler.acquire()
                        try:
                            handler.stream.close()
                        finally:
                            handler.release()
                        handler.stream = None
                except Exception:
                    pass
        try:
            with open(LOG_FILE, "w", encoding="utf-8"):
                pass
        except Exception:
            pass


# 全局日志器
log = Logger()


def redact_text(value, lang: str = None) -> str:
    """返回文本的元数据描述（长度 / 可选语言 / sha256 前 8 位），不包含正文。"""
    text = "" if value is None else str(value)
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:8]
    lang_part = f" lang={lang}" if lang else ""
    return f"len={len(text)}{lang_part} sha256={digest}"


def debug_log_text_enabled() -> bool:
    """是否显式开启正文调试日志（默认关闭，读取 config.debug_log_text）。"""
    try:
        from app.config import config as app_config
        return bool(app_config.get("debug_log_text", False))
    except Exception:
        return False


def log_debug_text(label: str, value) -> None:
    """仅在显式开启 debug_log_text 时以 DEBUG 级别记录正文（默认不落盘）。"""
    if debug_log_text_enabled():
        log.debug(f"{label}: {value}")


# 导出
__all__ = ["log", "Logger", "redact_text", "debug_log_text_enabled", "log_debug_text"]
