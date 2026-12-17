"""
Qingxin Translator - Configuration Manager
配置管理模块

- ConfigStore：可注入路径的独立配置存储（原子写、线程锁、DPAPI 迁移）
- Config：兼容旧代码的模块级单例包装（无参数 Config() 返回同一实例）
"""

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

from app.constants import (
    CONFIG_FILE, FONT_STACK, LANGUAGES,
)
from app.validation import is_allowed_api_url, validate_api_url

# 默认配置（首次启动的开箱默认值）
# ⚠️ 切勿在此提交真实 API Key：本文件受版本控制并公开发布，
#    写入密钥等于把它交给所有人（v0.3.15 安全修复）。api_key 必须留空，
#    由用户在「设置 → 翻译引擎」里自行填写。
DEFAULT_CONFIG = {
    # 翻译引擎
    "engine": "online",
    "api_url": "https://api.deepseek.com/v1",
    "api_key": "",
    "api_model": "deepseek-flash",

    # 语言设置
    "source_lang": "auto",
    "target_lang": "zh",

    # 行为设置
    "auto_copy": False,          # 翻译后自动复制译文
    "minimize_to_tray": True,    # 关闭时最小化到托盘
    "launch_at_startup": False,  # 开机自启（默认关闭，勾选状态读取真实注册表）

    # 性能设置
    "disable_thinking": True,    # 禁用模型思考模式（加速响应）
    "use_streaming": True,       # 使用流式传输（实时显示）
    "debounce_ms": 300,          # 输入防抖延迟（毫秒）
    "max_tokens_cap": 4096,      # 单次翻译 max_tokens 上限（长文防截断）
    "debug_log_text": False,     # 仅排障时开启：DEBUG 日志记录正文（默认不记录）

    # 翻译设置
    "translate_mode": "literal", # 译文质量：literal直译 / paraphrase意译 / polish润色
    "bing_fallback_enabled": False,  # 主引擎失败时是否允许降级到 Bing（隐私默认关闭）
    "use_builtin_terminology": False,  # 是否启用内置术语表 Prompt 注入
    "custom_terminology": [],    # 自定义术语：[{"source": "...", "target": "..."}]

    # 记录设置
    "history_dedupe": True,      # 历史记录去重（相同原文+译文保留最近一条）
    "history_retention_days": 0, # 历史保留天数（0=永久保留）

    # 界面设置
    "theme": "light",            # "system" / "light" / "dark"
    "font_size": 14,
    "font_family": FONT_STACK,

    # 窗口位置（None = 使用屏幕居中）
    "window_x": None,            # 上次窗口 X 坐标
    "window_y": None,            # 上次窗口 Y 坐标
    "window_width": 520,         # 上次窗口宽度
    "window_height": 200,        # 上次窗口高度
    "window_on_top": False,      # 窗口置顶（用户意愿，托盘菜单/图钉切换）

    # 快捷键
    "hotkey": "Ctrl+Alt+S",
    "screenshot_hotkey": "",     # 截图翻译快捷键（空=未启用）

    # 划词翻译
    "selection_translate_hotkey": "Ctrl+Alt+X",  # 划词翻译快捷键
    "selection_display_mode": "bubble",          # 划词翻译结果展示：bubble气泡 / window窗口
    "selection_hover_button": True,              # 拖选文本后显示悬浮翻译按钮
    "clipboard_auto_translate": False,           # 复制文本后自动翻译（剪贴板监听）
}


# 允许通过设置页 save_settings 更新的字段及规则（逐字段校验，避免一项失败拖累其它项）
_SETTINGS_BOOL_FIELDS = {
    "auto_copy", "minimize_to_tray", "launch_at_startup", "selection_hover_button",
    "clipboard_auto_translate", "disable_thinking", "use_streaming", "window_on_top",
    "debug_log_text", "bing_fallback_enabled", "use_builtin_terminology", "history_dedupe",
}
_SETTINGS_INT_RANGES = {
    "debounce_ms": (0, 5000),
    "font_size": (8, 32),
    "window_width": (100, 10000),
    "window_height": (100, 10000),
    "max_tokens_cap": (256, 32768),
    "history_retention_days": (0, 3650),
}
_SETTINGS_INT_FIELDS = set(_SETTINGS_INT_RANGES.keys())
_SETTINGS_ENUM_FIELDS = {
    "translate_mode": {"literal", "paraphrase", "polish"},
    "theme": {"system", "light", "dark"},
    "selection_display_mode": {"bubble", "window"},
    "source_lang": set(LANGUAGES.keys()),
    "target_lang": set(LANGUAGES.keys()),
}
_SETTINGS_STR_FIELDS = {
    "hotkey": 100,
    "selection_translate_hotkey": 100,
    "screenshot_hotkey": 100,
    "api_url": 2048,
    "api_key": 4096,
    "api_model": 200,
    "font_family": 200,
}
_MAX_TERMINOLOGY_ITEMS = 200
_MAX_TERM_LENGTH = 100


def _validate_terminology(value) -> tuple[list, str]:
    if not isinstance(value, list):
        return [], "custom_terminology 必须为列表"
    if len(value) > _MAX_TERMINOLOGY_ITEMS:
        return [], f"自定义术语最多 {_MAX_TERMINOLOGY_ITEMS} 条"
    normalized = []
    for item in value:
        if isinstance(item, dict):
            src = item.get("source")
            tgt = item.get("target")
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            src, tgt = item
        else:
            return [], "自定义术语条目格式无效"
        if not isinstance(src, str) or not isinstance(tgt, str):
            return [], "自定义术语原文/译文必须为字符串"
        src = src.strip()
        tgt = tgt.strip()
        if not src or not tgt:
            continue
        if len(src) > _MAX_TERM_LENGTH or len(tgt) > _MAX_TERM_LENGTH:
            return [], f"单条术语长度不能超过 {_MAX_TERM_LENGTH} 字符"
        normalized.append({"source": src, "target": tgt})
    return normalized, ""


def validate_settings_updates(settings: dict) -> tuple:
    """校验设置更新请求，返回 (valid_updates, errors)。

    - 只接受白名单字段；未知字段记入 errors 且不落盘
    - api_model 为空时报错；api_url/api_key 为空时跳过（避免覆盖已有值）
    - api_url 非空时要求 https（仅本机允许 http）
    - 各字段独立校验，合法字段仍可保存
    """
    valid = {}
    errors = {}
    if not isinstance(settings, dict):
        return {}, {"_": "设置格式无效"}

    for key, value in settings.items():
        if key == "engine":
            if value != "online":
                errors[key] = "不支持的翻译引擎"
            continue  # engine 固定为 online
        if key in _SETTINGS_BOOL_FIELDS:
            if type(value) is not bool:
                errors[key] = f"{key} 必须为布尔值"
            else:
                valid[key] = value
        elif key in _SETTINGS_INT_FIELDS:
            if type(value) is not int:
                errors[key] = f"{key} 必须为整数"
            else:
                lo, hi = _SETTINGS_INT_RANGES[key]
                if not (lo <= value <= hi):
                    errors[key] = f"{key} 超出允许范围（{lo}–{hi}）"
                else:
                    valid[key] = value
        elif key in _SETTINGS_ENUM_FIELDS:
            if not isinstance(value, str) or value not in _SETTINGS_ENUM_FIELDS[key]:
                errors[key] = f"{key} 的值非法"
            else:
                valid[key] = value
        elif key in _SETTINGS_STR_FIELDS:
            if not isinstance(value, str):
                errors[key] = f"{key} 必须为字符串"
                continue
            if len(value) > _SETTINGS_STR_FIELDS[key]:
                errors[key] = f"{key} 过长"
                continue
            if key == "api_model":
                if not value.strip():
                    errors[key] = "未选择模型，设置未保存（请先在“模型列表”中选择一个模型）"
                else:
                    valid[key] = value.strip()
            elif key in ("api_url", "api_key"):
                if value == "":
                    continue  # 空值不覆盖已有配置（前端回填可能为空）
                if key == "api_url":
                    stripped = value.strip()
                    url_error = validate_api_url(stripped)
                    if url_error:
                        errors[key] = url_error
                    else:
                        valid[key] = stripped
                else:
                    valid[key] = value
            else:
                valid[key] = value
        elif key == "custom_terminology":
            normalized, err = _validate_terminology(value)
            if err:
                errors[key] = err
            else:
                valid[key] = normalized
        else:
            errors[key] = f"未知设置字段：{key}"

    return valid, errors


def mask_secret(secret: str) -> str:
    """对密钥做展示用掩码（永不返回完整密钥）。"""
    value = secret or ""
    if not value:
        return ""
    if len(value) >= 4:
        return "••••••••" + value[-4:]
    return "••••••••"


class ConfigStore:
    """
    配置存储（可独立实例化、可注入路径）
    支持读取、写入、监听配置变化；写入使用线程锁 + 原子替换。
    """

    def __init__(self, config_path: Optional[Path] = None):
        self.config_path = Path(config_path) if config_path else CONFIG_FILE
        self.data: dict = DEFAULT_CONFIG.copy()
        self.config_warnings: list = []
        self._listeners: list = []
        self._lock = threading.RLock()
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.load()

    def load(self) -> None:
        """从文件加载配置，优先读取用户目录，否则复制预置配置"""
        with self._lock:
            self.data = DEFAULT_CONFIG.copy()
            self.config_warnings = []

            if self.config_path.exists():
                try:
                    with open(self.config_path, "r", encoding="utf-8") as f:
                        saved_config = json.load(f)
                    if not isinstance(saved_config, dict):
                        raise ValueError("config file root is not an object")
                    self.data.update(saved_config)
                except (json.JSONDecodeError, OSError, ValueError) as e:
                    print(f"Warning: Failed to load config, using defaults: {e}")
            else:
                try:
                    from app.constants import PRESET_CONFIG_FILE
                    if PRESET_CONFIG_FILE.exists() and PRESET_CONFIG_FILE != self.config_path:
                        with open(PRESET_CONFIG_FILE, "r", encoding="utf-8") as f:
                            saved_config = json.load(f)
                        if isinstance(saved_config, dict):
                            self.data.update(saved_config)
                            print(f"Loaded preset config from: {PRESET_CONFIG_FILE}")
                        try:
                            self.save()
                            print(f"Preset config copied to: {self.config_path}")
                        except Exception:
                            pass
                except (json.JSONDecodeError, OSError, ImportError, ValueError):
                    pass

            valid_engines = {"online"}
            if self.data.get("engine") not in valid_engines:
                self.data["engine"] = "online"

            # 旧配置检测：非 https 外网 API URL 给出迁移提示（不自动改动）
            api_url = self.data.get("api_url", "")
            if isinstance(api_url, str) and api_url.strip() and not is_allowed_api_url(api_url):
                self.config_warnings.append(
                    "当前 API URL 使用明文 http 或格式无效，请改为 https://（仅本机允许 http://）")

            # 兼容迁移：旧版明文 api_key → 加密存储
            self._migrate_api_key()

    def _migrate_api_key(self):
        """旧版明文 api_key 自动迁移为加密存储（api_key_enc）"""
        try:
            plain = self.data.get("api_key", "")
            if self.data.get("api_key_enc"):
                if plain:
                    self.data["api_key"] = ""
                return
            if plain:
                from core.secret import encrypt
                enc = encrypt(plain)
                if enc:
                    self.data["api_key_enc"] = enc
                    self.data["api_key"] = ""
                    try:
                        self.save()
                        print("API key migrated to encrypted storage")
                    except Exception:
                        pass
        except Exception as e:
            print(f"Warning: API key migration failed: {e}")

    def save(self) -> None:
        """保存配置到文件（线程锁 + 临时文件原子替换；api_key 加密存储）"""
        with self._lock:
            tmp_path = None
            try:
                plain = self.data.get("api_key", "")
                if plain:
                    from core.secret import encrypt
                    enc = encrypt(plain)
                    if enc:
                        self.data["api_key_enc"] = enc
                        self.data["api_key"] = ""

                self.config_path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_path = tempfile.mkstemp(
                    dir=str(self.config_path.parent),
                    prefix=self.config_path.name + ".",
                    suffix=".tmp")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, self.config_path)
                tmp_path = None
                self._notify_listeners()
            except Exception as e:
                print(f"Warning: Failed to save config: {e}")
                if tmp_path:
                    try:
                        os.unlink(tmp_path)
                    except Exception:
                        pass
                    tmp_path = None

    def get(self, key: str, default: Any = None) -> Any:
        """获取配置值（api_key 解密返回明文，仅供后端内部使用）"""
        with self._lock:
            if key == "api_key":
                plain = self.data.get("api_key", "")
                if plain:
                    return plain
                enc = self.data.get("api_key_enc", "")
                if enc:
                    from core.secret import decrypt
                    dec = decrypt(enc)
                    if dec is not None:
                        return dec
                    return ""
                return default
            return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """设置配置值（api_key 保存时加密）"""
        with self._lock:
            self.data[key] = value
            self.save()

    def update(self, updates: dict) -> None:
        """批量更新配置（一次写入磁盘）"""
        with self._lock:
            self.data.update(updates)
            self.save()

    def reset(self) -> None:
        """重置为默认配置"""
        with self._lock:
            self.data = DEFAULT_CONFIG.copy()
            self.save()

    def add_listener(self, callback) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def _notify_listeners(self) -> None:
        for listener in list(self._listeners):
            try:
                listener(self.data)
            except Exception as e:
                print(f"Warning: Config listener error: {e}")

    def storage_dict(self) -> dict:
        """磁盘存储结构副本（含 api_key_enc，不含解密明文）。"""
        with self._lock:
            return self.data.copy()

    def public_dict(self, startup_registered: Optional[bool] = None) -> dict:
        """返回给前端的公开配置：不含明文 Key 与 api_key_enc，只给掩码/是否已配置。"""
        with self._lock:
            d = self.data.copy()
        plain = self.get("api_key", "")
        d.pop("api_key_enc", None)
        d["api_key"] = ""
        d["has_api_key"] = bool(plain)
        d["api_key_masked"] = mask_secret(plain)
        if startup_registered is not None:
            d["launch_at_startup"] = bool(startup_registered)
        d["config_warnings"] = list(self.config_warnings)
        return d

    def to_dict(self) -> dict:
        """兼容旧接口：返回公开安全字典（不再回传明文 Key）。"""
        return self.public_dict()

    def __repr__(self):
        return f"ConfigStore({self.config_path})"


class Config(ConfigStore):
    """模块级兼容单例：无路径参数的 Config() 返回同一实例；显式路径返回独立实例。"""

    _instance = None

    def __new__(cls, *args, **kwargs):
        explicit_path = bool(args) or bool(kwargs.get("config_path"))
        if explicit_path:
            return super().__new__(cls)
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, config_path: Optional[Path] = None):
        if getattr(self, "_initialized", False):
            return
        ConfigStore.__init__(self, config_path)
        self._initialized = True

    def __repr__(self):
        return f"Config({self.config_path})"


# 全局配置实例
config = Config()
