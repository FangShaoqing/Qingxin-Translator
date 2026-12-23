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
    CONFIG_FILE, FONT_STACK, LANGUAGES, PROVIDER_IDS,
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
    "provider_id": "deepseek",
    "provider_configs": {},      # 各供应商独立配置：{provider_id: {api_url, api_model, models, api_key_enc}}
    "provider_plan_types": {},   # 各供应商识别结果：{provider_id: "token_plan" | "pay_as_you_go"}
    "provider_plan_info": {},    # Token Plan 档位信息：{provider_id: {plan_name, plan_tier, price_cny, total_credits}}
    "provider_plan_price_overrides": {},  # 自定义可选套餐档位价格：{provider_id: [price_cny, ...]}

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
    "provider_id": set(PROVIDER_IDS),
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
_MAX_PROVIDER_MODELS = 200
_MAX_MODEL_ID_LENGTH = 200


def _validate_provider_models(value) -> tuple[list, str]:
    if not isinstance(value, list):
        return [], "models 必须为列表"
    if len(value) > _MAX_PROVIDER_MODELS:
        return [], f"模型列表最多 {_MAX_PROVIDER_MODELS} 个"
    models = []
    seen = set()
    for item in value:
        if not isinstance(item, str):
            return [], "模型 ID 必须为字符串"
        model_id = item.strip()
        if not model_id:
            continue
        if len(model_id) > _MAX_MODEL_ID_LENGTH:
            return [], f"单个模型 ID 不能超过 {_MAX_MODEL_ID_LENGTH} 字符"
        if model_id not in seen:
            seen.add(model_id)
            models.append(model_id)
    return models, ""


def validate_provider_config_updates(settings: dict) -> tuple:
    """校验单个供应商配置更新，返回 (valid_updates, errors)。

    允许字段：api_url / api_key / api_model / models / clear_api_key。
    空 api_url / api_key 不覆盖已有值（前端回填可能为空）。
    """
    valid = {}
    errors = {}
    if not isinstance(settings, dict):
        return {}, {"_": "设置格式无效"}
    for key, value in settings.items():
        if key == "clear_api_key":
            if type(value) is not bool:
                errors[key] = "clear_api_key 必须为布尔值"
            else:
                valid[key] = value
        elif key in ("api_url", "api_key", "api_model"):
            limit = {"api_url": 2048, "api_key": 4096, "api_model": 200}[key]
            if not isinstance(value, str):
                errors[key] = f"{key} 必须为字符串"
                continue
            if len(value) > limit:
                errors[key] = f"{key} 过长"
                continue
            if key == "api_model":
                if not value.strip():
                    errors[key] = "未选择模型，请先选择一个模型"
                else:
                    valid[key] = value.strip()
            elif key == "api_url":
                if value == "":
                    continue
                stripped = value.strip()
                url_error = validate_api_url(stripped)
                if url_error:
                    errors[key] = url_error
                else:
                    valid[key] = stripped
            else:
                if value == "":
                    continue
                valid[key] = value
        elif key == "models":
            models, err = _validate_provider_models(value)
            if err:
                errors[key] = err
            else:
                valid[key] = models
        else:
            errors[key] = f"未知供应商配置字段：{key}"
    return valid, errors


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

            self._migrate_provider_configs()

            # 兼容迁移：旧版明文 api_key → 加密存储
            self._migrate_api_key()

    @staticmethod
    def _normalize_provider_entry(provider_id: str, entry: dict) -> dict:
        out = {
            "provider_id": provider_id,
            "api_url": str(entry.get("api_url", "") or ""),
            "api_model": str(entry.get("api_model", "") or ""),
            "models": [],
        }
        models = entry.get("models")
        if isinstance(models, list):
            seen = set()
            for item in models:
                if not isinstance(item, str):
                    continue
                model_id = item.strip()
                if not model_id or len(model_id) > _MAX_MODEL_ID_LENGTH or model_id in seen:
                    continue
                seen.add(model_id)
                out["models"].append(model_id)
                if len(out["models"]) >= _MAX_PROVIDER_MODELS:
                    break
        if isinstance(entry.get("api_key"), str) and entry.get("api_key"):
            out["api_key"] = entry["api_key"]
        elif isinstance(entry.get("api_key_enc"), str) and entry.get("api_key_enc"):
            out["api_key_enc"] = entry["api_key_enc"]
        return out

    @staticmethod
    def _entry_plain_key(entry) -> str:
        if not isinstance(entry, dict):
            return ""
        plain = entry.get("api_key")
        if isinstance(plain, str) and plain:
            return plain
        enc = entry.get("api_key_enc")
        if isinstance(enc, str) and enc:
            try:
                from core.secret import decrypt
                return decrypt(enc) or ""
            except Exception:
                return ""
        return ""

    def _ensure_provider_configs(self) -> dict:
        configs = self.data.get("provider_configs")
        if not isinstance(configs, dict):
            configs = {}
            self.data["provider_configs"] = configs
        return configs

    def _migrate_provider_configs(self) -> None:
        raw = self.data.get("provider_configs")
        configs = {}
        if isinstance(raw, dict):
            for pid, entry in raw.items():
                if pid in PROVIDER_IDS and isinstance(entry, dict):
                    configs[pid] = self._normalize_provider_entry(pid, entry)
        active = self.data.get("provider_id")
        if active not in PROVIDER_IDS:
            active = "deepseek"
            self.data["provider_id"] = active
        if active not in configs:
            entry = {
                "provider_id": active,
                "api_url": str(self.data.get("api_url", "") or ""),
                "api_model": str(self.data.get("api_model", "") or ""),
                "models": [],
            }
            if self.data.get("api_key"):
                entry["api_key"] = str(self.data.get("api_key") or "")
            elif self.data.get("api_key_enc"):
                entry["api_key_enc"] = str(self.data.get("api_key_enc") or "")
            configs[active] = entry
        else:
            entry = configs[active]
            if not entry.get("api_key") and not entry.get("api_key_enc"):
                if self.data.get("api_key"):
                    entry["api_key"] = str(self.data.get("api_key"))
                elif self.data.get("api_key_enc"):
                    entry["api_key_enc"] = str(self.data.get("api_key_enc"))
            if not entry.get("api_url") and self.data.get("api_url"):
                entry["api_url"] = str(self.data.get("api_url"))
            if not entry.get("api_model") and self.data.get("api_model"):
                entry["api_model"] = str(self.data.get("api_model"))
        self.data["provider_configs"] = configs
        self._sync_active_from_provider()

    def _sync_active_from_provider(self) -> None:
        configs = self.data.get("provider_configs")
        if not isinstance(configs, dict):
            return
        entry = configs.get(self.data.get("provider_id"))
        if not isinstance(entry, dict):
            return
        self.data["api_url"] = str(entry.get("api_url", "") or "")
        self.data["api_model"] = str(entry.get("api_model", "") or "")
        if entry.get("api_key"):
            self.data["api_key"] = entry["api_key"]
            self.data["api_key_enc"] = ""
        elif entry.get("api_key_enc"):
            self.data["api_key"] = ""
            self.data["api_key_enc"] = entry["api_key_enc"]
        else:
            self.data["api_key"] = ""
            self.data["api_key_enc"] = ""

    def _encrypt_provider_keys(self) -> None:
        configs = self.data.get("provider_configs")
        if not isinstance(configs, dict):
            return
        for entry in configs.values():
            if not isinstance(entry, dict):
                continue
            plain = entry.get("api_key", "")
            if not plain:
                continue
            try:
                from core.secret import encrypt
                enc = encrypt(plain)
            except Exception:
                enc = ""
            if enc:
                entry["api_key_enc"] = enc
                entry.pop("api_key", None)

    def _migrate_api_key(self):
        """旧版明文 api_key 自动迁移为加密存储（含各供应商配置）"""
        try:
            plain = self.data.get("api_key", "")
            if plain and self.data.get("api_key_enc"):
                self.data["api_key"] = ""
            configs = self.data.get("provider_configs")
            has_plain = bool(plain) and not self.data.get("api_key_enc")
            if isinstance(configs, dict):
                for entry in configs.values():
                    if isinstance(entry, dict) and entry.get("api_key"):
                        has_plain = True
                        break
            if has_plain:
                self.save()
                print("API key migrated to encrypted storage")
        except Exception as e:
            print(f"Warning: API key migration failed: {e}")

    def save(self) -> None:
        """保存配置到文件（线程锁 + 临时文件原子替换；api_key 加密存储）"""
        with self._lock:
            tmp_path = None
            try:
                self._encrypt_provider_keys()
                self._sync_active_from_provider()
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
            if key in ("api_url", "api_key", "api_model", "provider_id"):
                self.update({key: value})
                return
            self.data[key] = value
            self.save()

    def _apply_legacy_provider_updates(self, updates: dict, old_active, old_legacy: dict) -> None:
        configs = self._ensure_provider_configs()
        active = self.data.get("provider_id")
        if active not in PROVIDER_IDS:
            active = "deepseek"
            self.data["provider_id"] = active
        legacy_fields = [k for k in ("api_url", "api_key", "api_model") if k in updates]
        switching = "provider_id" in updates and updates.get("provider_id") != old_active
        if switching and old_active in PROVIDER_IDS and old_active not in configs:
            entry = {
                "provider_id": old_active,
                "api_url": str(old_legacy.get("api_url") or ""),
                "api_model": str(old_legacy.get("api_model") or ""),
                "models": [],
            }
            if old_legacy.get("api_key"):
                entry["api_key"] = str(old_legacy.get("api_key"))
            elif old_legacy.get("api_key_enc"):
                entry["api_key_enc"] = str(old_legacy.get("api_key_enc"))
            configs[old_active] = entry
        if legacy_fields:
            entry = configs.get(active)
            if isinstance(entry, dict):
                entry = self._normalize_provider_entry(active, entry)
            else:
                entry = {
                    "provider_id": active,
                    "api_url": str(self.data.get("api_url", "") or ""),
                    "api_model": str(self.data.get("api_model", "") or ""),
                    "models": [],
                }
            if "api_url" in updates:
                entry["api_url"] = str(updates.get("api_url") or "")
            if "api_model" in updates:
                entry["api_model"] = str(updates.get("api_model") or "")
            if "api_key" in updates:
                key = str(updates.get("api_key") or "")
                if key:
                    entry["api_key"] = key
                    entry.pop("api_key_enc", None)
                else:
                    entry.pop("api_key", None)
                    entry.pop("api_key_enc", None)
            configs[active] = entry
        elif switching:
            entry = configs.get(active)
            if not isinstance(entry, dict):
                default_url = ""
                default_model = ""
                default_models = []
                try:
                    from core.provider_catalog import PROVIDERS
                    meta = PROVIDERS.get(active) or {}
                    default_url = str(meta.get("base_url", "") or "")
                    default_models = list((meta.get("models") or {}).keys())
                    default_model = default_models[0] if default_models else ""
                except Exception:
                    pass
                configs[active] = {
                    "provider_id": active,
                    "api_url": default_url,
                    "api_model": default_model,
                    "models": default_models,
                }
        self.data["provider_configs"] = configs
        if switching or legacy_fields:
            self._sync_active_from_provider()

    def update(self, updates: dict) -> None:
        """批量更新配置（一次写入磁盘）"""
        with self._lock:
            old_active = self.data.get("provider_id")
            old_legacy = {k: self.data.get(k) for k in (
                "api_url", "api_key", "api_key_enc", "api_model")}
            self.data.update(updates)
            self._apply_legacy_provider_updates(updates, old_active, old_legacy)
            self.save()

    def get_provider_config(self, provider_id: str) -> dict:
        """返回单个供应商的完整配置（含解密后的 api_key，仅后端内部使用）。"""
        pid = str(provider_id or "").strip().lower()
        with self._lock:
            configs = self.data.get("provider_configs")
            entry = configs.get(pid) if isinstance(configs, dict) else None
            plain = self._entry_plain_key(entry)
            if not isinstance(entry, dict):
                return {
                    "provider_id": pid, "api_url": "", "api_model": "", "models": [],
                    "api_key": "", "has_api_key": False, "api_key_masked": "",
                }
            return {
                "provider_id": pid,
                "api_url": str(entry.get("api_url", "") or ""),
                "api_model": str(entry.get("api_model", "") or ""),
                "models": list(entry.get("models") or []),
                "api_key": plain,
                "has_api_key": bool(plain),
                "api_key_masked": mask_secret(plain),
            }

    def _public_provider_configs(self) -> dict:
        raw = self.data.get("provider_configs")
        result = {}
        if not isinstance(raw, dict):
            return result
        for pid, entry in raw.items():
            if pid not in PROVIDER_IDS or not isinstance(entry, dict):
                continue
            plain = self._entry_plain_key(entry)
            result[pid] = {
                "provider_id": pid,
                "api_url": str(entry.get("api_url", "") or ""),
                "api_model": str(entry.get("api_model", "") or ""),
                "models": list(entry.get("models") or []),
                "has_api_key": bool(plain),
                "api_key_masked": mask_secret(plain),
            }
        return result

    def set_provider_config(self, provider_id: str, updates: dict) -> None:
        """更新单个供应商配置并保存（不会影响其它供应商）。"""
        pid = str(provider_id or "").strip().lower()
        if pid not in PROVIDER_IDS:
            raise ValueError("不支持的模型供应商")
        with self._lock:
            configs = self._ensure_provider_configs()
            existing = configs.get(pid)
            if isinstance(existing, dict):
                entry = self._normalize_provider_entry(pid, existing)
            else:
                entry = {"provider_id": pid, "api_url": "", "api_model": "", "models": []}
            if "api_url" in updates:
                entry["api_url"] = str(updates["api_url"])
            if "api_model" in updates:
                entry["api_model"] = str(updates["api_model"])
            if updates.get("clear_api_key") is True:
                entry.pop("api_key", None)
                entry.pop("api_key_enc", None)
            elif updates.get("api_key"):
                entry["api_key"] = str(updates["api_key"])
                entry.pop("api_key_enc", None)
            if "models" in updates:
                entry["models"] = list(updates["models"])
            entry["provider_id"] = pid
            configs[pid] = entry
            self.data["provider_configs"] = configs
            active = self.data.get("provider_id")
            if pid == active:
                self._sync_active_from_provider()
            elif updates.get("api_key") and entry.get("api_model"):
                active_entry = configs.get(active)
                if not self._entry_plain_key(active_entry):
                    self.data["provider_id"] = pid
                    self._sync_active_from_provider()
            self.save()

    def select_model(self, provider_id: str, model: str) -> bool:
        """把指定供应商的模型设为当前翻译模型（同步主配置字段）。"""
        pid = str(provider_id or "").strip().lower()
        model = str(model or "").strip()
        if pid not in PROVIDER_IDS or not model:
            return False
        with self._lock:
            configs = self._ensure_provider_configs()
            entry = configs.get(pid)
            if not isinstance(entry, dict):
                return False
            entry = self._normalize_provider_entry(pid, entry)
            entry["api_model"] = model
            configs[pid] = entry
            self.data["provider_configs"] = configs
            self.data["provider_id"] = pid
            self._sync_active_from_provider()
            self.save()
            return True

    def reset(self) -> None:
        """重置为默认配置"""
        with self._lock:
            self.data = DEFAULT_CONFIG.copy()
            self._migrate_provider_configs()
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
            d["provider_configs"] = self._public_provider_configs()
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
