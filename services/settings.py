"""
Qingxin Translator - Settings Service (services layer)

公开配置投影（不含明文 Key）、字段级保存、真实开机自启状态读取。
"""

from app.config import validate_settings_updates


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

    def set_startup(self, enable: bool) -> bool:
        if self._startup_setter is not None:
            return bool(self._startup_setter(enable))
        from core.startup_manager import set_launch_at_startup
        return bool(set_launch_at_startup(enable, config_store=self.config))
