"""
Qingxin Translator - Backup Service (services layer)

导出 / 预览 / 恢复备份：复用 T7 校验逻辑，支持可移植密码备份（F3）与旧版 DPAPI 备份兼容。
"""

import json
import os
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from app.config import DEFAULT_CONFIG
from core.backup_validation import (
    BackupValidationError, apply_backup, read_and_validate_backup,
)
from core.logger import log, redact_text


class BackupPasswordRequired(BackupValidationError):
    """备份使用密码加密，需要用户输入备份密码。"""


class BackupService:
    def __init__(self, config_store=None, config_file=None, database_file=None,
                 close_db=None, init_db=None, reload_config=None):
        self._config = config_store
        self._config_file = config_file
        self._database_file = database_file
        self._close_db = close_db
        self._init_db = init_db
        self._reload_config = reload_config

    @property
    def config(self):
        if self._config is None:
            from app.config import config as global_config
            self._config = global_config
        return self._config

    @property
    def config_file(self):
        if self._config_file is None:
            from app.constants import CONFIG_FILE
            self._config_file = CONFIG_FILE
        return Path(self._config_file)

    @property
    def database_file(self):
        if self._database_file is None:
            from app.constants import DATABASE_FILE
            self._database_file = DATABASE_FILE
        return Path(self._database_file)

    def export_backup(self, target_path: str = "", password: str = "") -> dict:
        """导出配置 + 历史记录为 zip 备份包；password 非空时使用 PBKDF2+AES-GCM 加密 Key。"""
        try:
            if target_path:
                out = Path(target_path)
            else:
                downloads = Path.home() / "Downloads"
                downloads.mkdir(exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                out = downloads / f"青欣翻译备份-{stamp}.zip"
            out.parent.mkdir(parents=True, exist_ok=True)

            config_bytes = None
            if password:
                cfg = self.config.public_dict()
                cfg.pop("has_api_key", None)
                cfg.pop("api_key_masked", None)
                cfg.pop("config_warnings", None)
                cfg.pop("api_key_enc", None)
                plain_key = self.config.get("api_key", "")
                cfg["api_key"] = ""
                if plain_key:
                    from core.secret import encrypt_with_password
                    cfg["api_key_portable"] = encrypt_with_password(plain_key, password)
                else:
                    cfg.pop("api_key_portable", None)
                provider_configs = {}
                for pid, public_entry in (cfg.get("provider_configs") or {}).items():
                    entry = {
                        "provider_id": pid,
                        "api_url": public_entry.get("api_url", ""),
                        "api_model": public_entry.get("api_model", ""),
                        "models": list(public_entry.get("models") or []),
                    }
                    plain_provider_key = ""
                    if hasattr(self.config, "get_provider_config"):
                        plain_provider_key = (
                            self.config.get_provider_config(pid) or {}).get("api_key", "")
                    if plain_provider_key:
                        from core.secret import encrypt_with_password
                        entry["api_key_portable"] = encrypt_with_password(
                            plain_provider_key, password)
                    provider_configs[pid] = entry
                cfg["provider_configs"] = provider_configs
                config_bytes = json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf-8")
            elif self.config_file.exists():
                config_bytes = self.config_file.read_bytes()
            else:
                cfg = self.config.storage_dict()
                config_bytes = json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf-8")

            fd, tmp_name = tempfile.mkstemp(dir=str(out.parent), prefix=out.name + ".", suffix=".tmp")
            os.close(fd)
            try:
                with zipfile.ZipFile(tmp_name, "w", zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr("config.json", config_bytes)
                    if self.database_file.exists():
                        zf.write(self.database_file, "history.db")
                os.replace(tmp_name, out)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except Exception:
                    pass
                raise

            log.info(f"Backup exported: {out} (password={bool(password)})")
            return {"success": True, "path": str(out), "password_protected": bool(password)}
        except Exception as e:
            log.error(f"export_backup failed: {e}")
            return {"success": False, "error": str(e)}

    def _prepare_validated(self, file_path: str, password: str = "", decrypt_key: bool = True) -> dict:
        validated = read_and_validate_backup(Path(file_path))
        cfg = validated.get("config")
        provider_configs = cfg.get("provider_configs") if isinstance(cfg, dict) else None
        provider_portable = bool(
            isinstance(provider_configs, dict)
            and any(isinstance(e, dict) and e.get("api_key_portable")
                    for e in provider_configs.values()))
        password_protected = bool(
            cfg is not None and (cfg.get("api_key_portable") or provider_portable))
        validated["_password_protected"] = password_protected
        if password_protected:
            if not password:
                raise BackupPasswordRequired("该备份使用密码加密，请输入备份密码")
            from core.secret import decrypt_with_password, encrypt
            if cfg.get("api_key_portable"):
                plain = decrypt_with_password(cfg.get("api_key_portable"), password)
                if plain is None:
                    raise BackupValidationError("备份密码错误，无法解密 API Key")
                cfg.pop("api_key_portable", None)
                cfg["api_key"] = ""
                enc = encrypt(plain)
                if enc:
                    cfg["api_key_enc"] = enc
                else:
                    cfg["api_key"] = plain
            if isinstance(provider_configs, dict):
                for pid, entry in provider_configs.items():
                    if not isinstance(entry, dict) or not entry.get("api_key_portable"):
                        continue
                    plain = decrypt_with_password(entry.get("api_key_portable"), password)
                    if plain is None:
                        raise BackupValidationError("备份密码错误，无法解密 API Key")
                    entry.pop("api_key_portable", None)
                    entry["api_key"] = ""
                    enc = encrypt(plain)
                    if enc:
                        entry["api_key_enc"] = enc
                    else:
                        entry["api_key"] = plain
            validated["config"] = cfg
        return validated

    def preview_backup(self, file_path: str, password: str = "") -> dict:
        """校验备份包并返回关键配置变更摘要（不修改任何现有文件）。"""
        try:
            validated = self._prepare_validated(file_path, password)
            changes = []
            cfg = validated.get("config")
            if cfg is not None:
                labels = [
                    ("api_url", "API URL"),
                    ("api_model", "模型"),
                    ("launch_at_startup", "开机自启动"),
                    ("minimize_to_tray", "最小化到托盘"),
                    ("selection_display_mode", "划词窗口样式"),
                    ("hotkey", "窗口快捷键"),
                    ("selection_translate_hotkey", "划词快捷键"),
                    ("theme", "主题"),
                ]

                def _fmt(key, value):
                    if value is None:
                        return "未设置"
                    if isinstance(value, bool):
                        return "开启" if value else "关闭"
                    if key == "selection_display_mode":
                        return "气泡" if value == "bubble" else "窗口"
                    s = str(value)
                    return s if len(s) <= 120 else s[:117] + "..."

                for key, label in labels:
                    if key not in cfg:
                        continue
                    current = self.config.get(key, DEFAULT_CONFIG.get(key))
                    incoming = cfg.get(key)
                    if current != incoming:
                        changes.append({
                            "field": key,
                            "label": label,
                            "current": _fmt(key, current),
                            "incoming": _fmt(key, incoming),
                        })

                current_has_key = bool(self.config.get("api_key", ""))
                incoming_has_key = bool(cfg.get("api_key") or cfg.get("api_key_enc"))
                if isinstance(cfg.get("provider_configs"), dict):
                    incoming_has_key = incoming_has_key or any(
                        isinstance(entry, dict) and (
                            entry.get("api_key") or entry.get("api_key_enc")
                            or entry.get("api_key_portable"))
                        for entry in cfg["provider_configs"].values())
                if current_has_key != incoming_has_key:
                    changes.append({
                        "field": "api_key",
                        "label": "API Key",
                        "current": "已配置" if current_has_key else "未配置",
                        "incoming": "已配置（来自备份）" if incoming_has_key else "未配置",
                    })

            return {
                "success": True,
                "changes": changes,
                "warnings": validated.get("warnings", []),
                "has_config": cfg is not None,
                "has_history": validated.get("history") is not None,
                "history_count": validated.get("history_count", 0),
                "password_protected": bool(validated.get("_password_protected")),
            }
        except BackupPasswordRequired as e:
            return {"success": False, "need_password": True, "error": str(e)}
        except Exception as e:
            log.warning(f"preview_backup failed: {redact_text(e)}")
            return {"success": False, "error": str(e)}

    def import_backup(self, file_path: str, password: str = "") -> dict:
        """校验通过后恢复配置与历史（先备份 .bak，再原子替换，重启生效）。"""
        try:
            src = Path(file_path)
            if not src.exists():
                return {"success": False, "error": "备份文件不存在"}
            validated = self._prepare_validated(file_path, password)

            history_to_restore = validated.get("history") is not None
            if history_to_restore and self._close_db is not None:
                try:
                    self._close_db()
                except Exception as e:
                    log.debug(f"close_db before restore failed: {e}")
            try:
                restored = apply_backup(validated, self.config_file, self.database_file)
            finally:
                if history_to_restore and self._init_db is not None:
                    try:
                        self._init_db(self.database_file)
                    except Exception as e:
                        log.error(f"Re-init database after restore failed: {e}")

            if validated.get("config") is not None:
                if self._reload_config is not None:
                    self._reload_config()
                else:
                    self.config.load()

            log.info(f"Backup restored from {src.name}: {restored}")
            return {
                "success": True,
                "restored": restored,
                "warnings": validated.get("warnings", []),
                "history_count": validated.get("history_count", 0),
            }
        except BackupPasswordRequired as e:
            return {"success": False, "need_password": True, "error": str(e)}
        except Exception as e:
            log.error(f"import_backup failed: {e}")
            return {"success": False, "error": str(e)}
