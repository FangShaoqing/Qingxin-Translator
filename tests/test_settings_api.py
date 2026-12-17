"""Tests for T2: field-level settings validation (used by Api.save_settings)."""

from app.config import validate_settings_updates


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
