"""Tests for T2: field-level settings validation (used by Api.save_settings)."""

import sys
import types
from unittest.mock import Mock

from app.config import ConfigStore, validate_settings_updates


class TestFieldLevelValidation:
    def test_general_toggle_succeeds_even_if_model_empty(self):
        valid, errors = validate_settings_updates({"auto_copy": True, "api_model": ""})
        assert valid.get("auto_copy") is True
        assert "api_model" not in valid
        assert "api_model" in errors

    def test_empty_model_alone_returns_error(self):
        valid, errors = validate_settings_updates({"api_model": ""})
        assert valid == {}
        assert "api_model" in errors
        assert "未选择模型" in errors["api_model"]

    def test_partial_valid_fields_are_saved(self):
        valid, errors = validate_settings_updates({
            "selection_hover_button": True,
            "clipboard_auto_translate": False,
            "debounce_ms": "bad",
        })
        assert valid == {"selection_hover_button": True, "clipboard_auto_translate": False}
        assert "debounce_ms" in errors

    def test_type_and_enum_validation(self):
        valid, errors = validate_settings_updates({
            "auto_copy": "yes",
            "debounce_ms": 300,
            "translate_mode": "evil",
            "selection_display_mode": "bubble",
            "hotkey": "Ctrl+Alt+S",
        })
        assert valid == {
            "debounce_ms": 300,
            "selection_display_mode": "bubble",
            "hotkey": "Ctrl+Alt+S",
        }
        assert "auto_copy" in errors
        assert "translate_mode" in errors

    def test_unknown_field_reported_not_saved(self):
        valid, errors = validate_settings_updates({"evil_field": 1})
        assert valid == {}
        assert "evil_field" in errors

    def test_empty_api_url_and_key_do_not_overwrite(self):
        valid, errors = validate_settings_updates({"api_url": "", "api_key": ""})
        assert valid == {}
        assert errors == {}

    def test_engine_online_ok_other_rejected(self):
        valid, errors = validate_settings_updates({"engine": "online"})
        assert valid == {} and errors == {}
        valid, errors = validate_settings_updates({"engine": "offline"})
        assert "engine" in errors

    def test_non_dict_rejected(self):
        valid, errors = validate_settings_updates("not a dict")
        assert valid == {}
        assert "_" in errors

    def test_model_whitespace_stripped(self):
        valid, errors = validate_settings_updates({"api_model": "  deepseek-flash  "})
        assert valid == {"api_model": "deepseek-flash"}
        assert errors == {}

    def test_theme_enum_accepts_system_light_dark(self):
        for mode in ("system", "light", "dark"):
            valid, errors = validate_settings_updates({"theme": mode})
            assert valid == {"theme": mode}
            assert errors == {}

    def test_theme_enum_rejects_unknown(self):
        valid, errors = validate_settings_updates({"theme": "sepia"})
        assert valid == {}
        assert "theme" in errors


class TestMinimizeToTrayTraySync:
    def _make_api(self, tmp_path):
        from api import Api
        from services.settings import SettingsService
        cfg_path = tmp_path / "config.json"
        cfg_path.write_text("{}", encoding="utf-8")
        store = ConfigStore(cfg_path)
        obj = Api.__new__(Api)
        obj._config = store
        obj._settings_service = SettingsService(config_store=store)
        return obj, store

    def test_save_settings_syncs_tray_lifecycle(self, tmp_path, monkeypatch):
        calls = []
        fake_main = types.ModuleType("main")
        fake_main._sync_tray_for_setting = lambda enabled: calls.append(enabled)
        monkeypatch.setitem(sys.modules, "main", fake_main)
        obj, store = self._make_api(tmp_path)
        res = obj.save_settings({"minimize_to_tray": False})
        assert res["success"] is True
        assert store.get("minimize_to_tray") is False
        res = obj.save_settings({"minimize_to_tray": True})
        assert res["success"] is True
        assert store.get("minimize_to_tray") is True
        assert calls == [False, True]

    def test_close_window_starts_tray_before_hiding(self, tmp_path, monkeypatch):
        fake_main = types.ModuleType("main")
        fake_main._start_tray = Mock(return_value=True)
        fake_main._animate_main_window_hide = Mock(return_value=True)
        monkeypatch.setitem(sys.modules, "main", fake_main)
        obj, _store = self._make_api(tmp_path)
        win = Mock()
        obj._window = win
        obj.close_window()
        fake_main._start_tray.assert_called_once()
        fake_main._animate_main_window_hide.assert_called_once_with(win)
        assert fake_main._window_visible is False
        win.destroy.assert_not_called()

    def test_close_window_minimizes_when_tray_unavailable(self, tmp_path, monkeypatch):
        fake_main = types.ModuleType("main")
        fake_main._start_tray = Mock(return_value=False)
        fake_main._animate_main_window_hide = Mock(return_value=True)
        monkeypatch.setitem(sys.modules, "main", fake_main)
        obj, _store = self._make_api(tmp_path)
        win = Mock()
        obj._window = win
        obj.close_window()
        win.minimize.assert_called_once()
        win.hide.assert_not_called()
        win.destroy.assert_not_called()
        fake_main._animate_main_window_hide.assert_not_called()
