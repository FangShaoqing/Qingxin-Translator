"""
Qingxin Translator - Settings Service (services layer)

公开配置投影（不含明文 Key）、字段级保存、真实开机自启状态读取。
"""

from app.config import validate_provider_config_updates, validate_settings_updates
from app.constants import PROVIDER_IDS


class SettingsService:
    def __init__(self, config_store=None, startup_check=None, startup_setter=None):
        self._config = config_store
        self._startup_check = startup_check
        self._startup_setter = startup_setter

    @property
    def config(self):
        if self._config is None:
            from app.config import config as global_config
            self._config = global_config
        return self._config

    def get_public_settings(self) -> dict:
        """返回前端安全配置：不包含明文 API Key，仅返回 has_api_key/api_key_masked。"""
        startup_registered = None
        if self._startup_check is not None:
            try:
                startup_registered = bool(self._startup_check())
            except Exception:
                startup_registered = False
        return self.config.public_dict(startup_registered=startup_registered)

    def save(self, settings: dict) -> dict:
        """字段级校验并批量写入一次；返回 valid/errors/saved。"""
        valid, errors = validate_settings_updates(settings)
        saved = []
        if valid:
            self.config.update(valid)
            saved = list(valid.keys())
        return {
            "valid": valid,
            "errors": errors,
            "saved": saved,
            "success": not errors,
            "error": next(iter(errors.values())) if errors else "",
        }

    def save_provider_config(self, provider_id: str, fields: dict) -> dict:
        """字段级校验并保存单个供应商配置，返回公开设置投影。"""
        pid = str(provider_id or "").strip().lower()
        if pid not in PROVIDER_IDS:
            return {
                "success": False, "error": "不支持的模型供应商",
                "errors": {"provider_id": "不支持的模型供应商"}, "saved": [], "provider_id": pid,
            }
        valid, errors = validate_provider_config_updates(fields)
        if valid:
            try:
                self.config.set_provider_config(pid, valid)
            except Exception as e:
                errors["_"] = str(e)
        result = {
            "success": not errors,
            "errors": errors,
            "error": next(iter(errors.values())) if errors else "",
            "saved": list(valid.keys()) if not errors else [],
            "provider_id": pid,
        }
        if not errors:
            result["settings"] = self.get_public_settings()
        return result

    def select_model(self, provider_id: str, model: str) -> dict:
        """切换翻译页当前模型（供应商 + 模型）。"""
        pid = str(provider_id or "").strip().lower()
        model_id = str(model or "").strip()
        if pid not in PROVIDER_IDS or not model_id:
            return {"success": False, "error": "未选择有效的模型"}
        if len(model_id) > 200:
            return {"success": False, "error": "模型名称过长"}
        info = None
        if hasattr(self.config, "get_provider_config"):
            info = self.config.get_provider_config(pid)
        if not info or not info.get("has_api_key"):
            return {"success": False, "error": "请先在设置中配置该模型供应商的 API Key"}
        if not hasattr(self.config, "select_model") or not self.config.select_model(pid, model_id):
            return {"success": False, "error": "该模型供应商尚未配置，请先在设置中配置"}
        result = {
            "success": True,
            "provider_id": pid,
            "api_model": model_id,
            "provider_name": info.get("provider_name", ""),
        }
        result["settings"] = self.get_public_settings()
        return result

    def set_startup(self, enable: bool) -> bool:
        if self._startup_setter is not None:
            return bool(self._startup_setter(enable))
        from core.startup_manager import set_launch_at_startup
        return bool(set_launch_at_startup(enable, config_store=self.config))
