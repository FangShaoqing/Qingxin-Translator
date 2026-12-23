"""
Qingxin Translator - Backup Validation
备份包内容校验与安全落地（T7）

- 仅读取固定成员 config.json / history.db（按成员名读取，天然无 Zip Slip）
- 限制解压大小与压缩比，拒绝加密/重复成员
- config.json 按字段白名单与严格类型校验，api_url 须为 https（本机例外）
- history.db 校验 SQLite 文件头、表结构白名单与完整性
- 校验全部通过后才允许覆盖现有文件（先备份 .bak，再原子替换）
"""

import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from app.constants import PROVIDER_IDS
from app.validation import is_allowed_api_url

MAX_CONFIG_BYTES = 1 * 1024 * 1024          # 1MB
MAX_HISTORY_BYTES = 50 * 1024 * 1024        # 50MB
MAX_COMPRESSION_RATIO = 100
ALLOWED_TABLES = {"history", "favorite", "favorite_group", "usage_record"}


class BackupValidationError(ValueError):
    """备份包校验失败"""


_BOOL_FIELDS = {
    "auto_copy", "minimize_to_tray", "launch_at_startup", "disable_thinking",
    "use_streaming", "window_on_top", "selection_hover_button",
    "clipboard_auto_translate", "debug_log_text", "bing_fallback_enabled",
    "use_builtin_terminology", "history_dedupe",
}
_INT_RANGES = {
    "debounce_ms": (0, 5000),
    "font_size": (8, 32),
    "window_width": (100, 10000),
    "window_height": (100, 10000),
    "max_tokens_cap": (256, 32768),
    "history_retention_days": (0, 3650),
}
_NULLABLE_INT_RANGES = {
    "window_x": (-100000, 100000),
    "window_y": (-100000, 100000),
}
_ENUM_FIELDS = {
    "engine": {"online"},
    "translate_mode": {"literal", "paraphrase", "polish"},
    "theme": {"light", "dark"},
    "selection_display_mode": {"bubble", "window"},
    "provider_id": set(PROVIDER_IDS),
}
_STR_FIELDS = {
    "api_url": 2048,
    "api_key": 4096,
    "api_key_enc": 8192,
    "api_key_portable": 8192,
    "api_model": 200,
    "source_lang": 20,
    "target_lang": 20,
    "font_family": 200,
    "hotkey": 100,
    "selection_translate_hotkey": 100,
    "screenshot_hotkey": 100,
    "theme": 20,
}
_MAX_TERMINOLOGY = 200
_MAX_PROVIDER_MODELS = 200


def _validate_provider_configs_field(value) -> dict:
    if not isinstance(value, dict):
        raise BackupValidationError("config.json 字段 provider_configs 格式非法")
    if len(value) > len(PROVIDER_IDS):
        raise BackupValidationError("config.json 字段 provider_configs 条目过多")
    result = {}
    for pid, entry in value.items():
        if pid not in PROVIDER_IDS or not isinstance(entry, dict):
            raise BackupValidationError("config.json 字段 provider_configs 格式非法")
        clean = {"provider_id": pid}
        for key, item in entry.items():
            if key == "provider_id":
                continue
            if key == "api_url":
                if not isinstance(item, str) or len(item) > 2048:
                    raise BackupValidationError("config.json 的供应商 api_url 格式非法")
                if item.strip() and not is_allowed_api_url(item):
                    raise BackupValidationError(
                        "config.json 的供应商 api_url 必须为 https 地址（仅本机地址允许 http）")
                clean[key] = item
            elif key in ("api_model",):
                if not isinstance(item, str) or len(item) > 200:
                    raise BackupValidationError(f"config.json 的供应商 {key} 格式非法")
                clean[key] = item
            elif key in ("api_key", "api_key_enc", "api_key_portable"):
                if not isinstance(item, str) or len(item) > 8192:
                    raise BackupValidationError(f"config.json 的供应商 {key} 格式非法")
                clean[key] = item
            elif key == "models":
                if not isinstance(item, list) or len(item) > _MAX_PROVIDER_MODELS:
                    raise BackupValidationError("config.json 的供应商 models 格式非法")
                models = []
                seen = set()
                for model_id in item:
                    if not isinstance(model_id, str) or len(model_id) > 200:
                        raise BackupValidationError("config.json 的供应商 models 格式非法")
                    model_id = model_id.strip()
                    if model_id and model_id not in seen:
                        seen.add(model_id)
                        models.append(model_id)
                clean[key] = models
            else:
                # 忽略公开投影中的 has_api_key / api_key_masked 等展示字段
                continue
        result[pid] = clean
    return result


def _validate_terminology_field(value) -> list:
    if not isinstance(value, list) or len(value) > _MAX_TERMINOLOGY:
        raise BackupValidationError("config.json 字段 custom_terminology 格式非法")
    result = []
    for item in value:
        if not isinstance(item, dict):
            raise BackupValidationError("config.json 字段 custom_terminology 格式非法")
        src = item.get("source")
        tgt = item.get("target")
        if not isinstance(src, str) or not isinstance(tgt, str):
            raise BackupValidationError("config.json 字段 custom_terminology 格式非法")
        if len(src) > 100 or len(tgt) > 100:
            raise BackupValidationError("config.json 字段 custom_terminology 过长")
        result.append({"source": src, "target": tgt})
    return result


def validate_config(data) -> tuple[dict, list]:
    """按白名单校验 config.json 内容，返回 (sanitized_config, warnings)。"""
    if not isinstance(data, dict):
        raise BackupValidationError("config.json 必须为 JSON 对象")

    sanitized = {}
    warnings = []
    for key, value in data.items():
        if key in _ENUM_FIELDS:
            if not isinstance(value, str) or value not in _ENUM_FIELDS[key]:
                raise BackupValidationError(f"config.json 字段 {key} 的值非法")
            sanitized[key] = value
        elif key in _BOOL_FIELDS:
            if type(value) is not bool:
                raise BackupValidationError(f"config.json 字段 {key} 必须为布尔值")
            sanitized[key] = value
        elif key in _INT_RANGES:
            if type(value) is not int:
                raise BackupValidationError(f"config.json 字段 {key} 必须为整数")
            lo, hi = _INT_RANGES[key]
            if not (lo <= value <= hi):
                raise BackupValidationError(f"config.json 字段 {key} 超出允许范围")
            sanitized[key] = value
        elif key in _NULLABLE_INT_RANGES:
            if value is None:
                sanitized[key] = None
            elif type(value) is int:
                lo, hi = _NULLABLE_INT_RANGES[key]
                if not (lo <= value <= hi):
                    raise BackupValidationError(f"config.json 字段 {key} 超出允许范围")
                sanitized[key] = value
            else:
                raise BackupValidationError(f"config.json 字段 {key} 必须为整数或 null")
        elif key == "custom_terminology":
            sanitized[key] = _validate_terminology_field(value)
        elif key == "provider_configs":
            sanitized[key] = _validate_provider_configs_field(value)
        elif key in _STR_FIELDS:
            if not isinstance(value, str):
                raise BackupValidationError(f"config.json 字段 {key} 必须为字符串")
            if len(value) > _STR_FIELDS[key]:
                raise BackupValidationError(f"config.json 字段 {key} 过长")
            if key == "api_url" and value.strip() and not is_allowed_api_url(value):
                raise BackupValidationError("config.json 的 api_url 必须为 https 地址（仅本机地址允许 http）")
            sanitized[key] = value
        else:
            warnings.append(f"已忽略未知配置字段：{key}")

    if not sanitized:
        raise BackupValidationError("config.json 不包含可识别的配置字段")
    return sanitized, warnings


def validate_history_db(data: bytes) -> int:
    """校验 history.db：SQLite 文件头、表白名单、关键列与 integrity_check。返回历史条数。"""
    if not data:
        raise BackupValidationError("history.db 为空")
    if len(data) > MAX_HISTORY_BYTES:
        raise BackupValidationError("history.db 超过大小限制")
    if data[:16] != b"SQLite format 3\x00":
        raise BackupValidationError("history.db 不是有效的 SQLite 数据库")

    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as tmp:
            tmp.write(data)
            tmp_name = tmp.name
        conn = sqlite3.connect(tmp_name)
        try:
            rows = conn.execute(
                "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            ).fetchall()
            for obj_type, name in rows:
                if obj_type != "table":
                    raise BackupValidationError("history.db 包含不允许的数据库对象")
                if name not in ALLOWED_TABLES:
                    raise BackupValidationError(f"history.db 包含未知数据表：{name}")
            tables = {name for _, name in rows}
            if "history" not in tables:
                raise BackupValidationError("history.db 缺少 history 表")
            cols = {r[1] for r in conn.execute("PRAGMA table_info(history)").fetchall()}
            if not {"source_text", "translated_text"} <= cols:
                raise BackupValidationError("history 表结构不完整")
            integrity = conn.execute("PRAGMA integrity_check").fetchone()
            if not integrity or str(integrity[0]).lower() != "ok":
                raise BackupValidationError("history.db 完整性检查失败")
            count = conn.execute("SELECT COUNT(*) FROM history").fetchone()[0]
            return int(count)
        finally:
            conn.close()
    except BackupValidationError:
        raise
    except sqlite3.Error as e:
        raise BackupValidationError(f"history.db 校验失败：{e}")
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except Exception:
                pass


def _check_member(info: zipfile.ZipInfo, limit: int, name: str) -> None:
    if info.flag_bits & 0x1:
        raise BackupValidationError("不支持加密的备份包")
    if info.file_size > limit:
        raise BackupValidationError(f"{name} 超过大小限制")
    if info.compress_size > 0 and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
        raise BackupValidationError("备份包压缩比异常，已拒绝")


def _read_member(zf: zipfile.ZipFile, name: str, limit: int) -> bytes:
    info = zf.getinfo(name)
    _check_member(info, limit, name)
    with zf.open(info) as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise BackupValidationError(f"{name} 超过大小限制")
    return data


def read_and_validate_backup(zip_path) -> dict:
    """读取并完整校验备份包，不改动任何现有文件。

    Returns:
        {"config": dict|None, "history": bytes|None, "warnings": list[str],
         "history_count": int}
    """
    path = Path(zip_path)
    if not path.is_file():
        raise BackupValidationError("备份文件不存在")
    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile:
        raise BackupValidationError("不是有效的 zip 备份文件")
    except Exception as e:
        raise BackupValidationError(f"无法读取备份文件：{e}")

    with zf:
        names = zf.namelist()
        for target in ("config.json", "history.db"):
            if names.count(target) > 1:
                raise BackupValidationError(f"备份包包含重复成员：{target}")

        result = {"config": None, "history": None, "warnings": [], "history_count": 0}

        if "config.json" in names:
            raw = _read_member(zf, "config.json", MAX_CONFIG_BYTES)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise BackupValidationError("config.json 不是有效的 JSON")
            cfg, warnings = validate_config(data)
            result["config"] = cfg
            result["warnings"].extend(warnings)

        if "history.db" in names:
            raw = _read_member(zf, "history.db", MAX_HISTORY_BYTES)
            result["history_count"] = validate_history_db(raw)
            result["history"] = raw

        if result["config"] is None and result["history"] is None:
            raise BackupValidationError("备份包不包含 config.json 或 history.db")
        return result


def _atomic_write(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        raise


def apply_backup(validated: dict, config_file, database_file) -> list:
    """把已校验的数据写入目标位置：先备份当前文件为 .bak，再原子替换。"""
    config_file = Path(config_file)
    database_file = Path(database_file)
    for f in (config_file, database_file):
        if f.exists():
            try:
                shutil.copy2(f, f.with_suffix(f.suffix + ".bak"))
            except Exception:
                pass

    restored = []
    if validated.get("config") is not None:
        data = json.dumps(validated["config"], ensure_ascii=False, indent=2).encode("utf-8")
        _atomic_write(config_file, data)
        restored.append("config.json")
    if validated.get("history") is not None:
        _atomic_write(database_file, validated["history"])
        restored.append("history.db")
    return restored
