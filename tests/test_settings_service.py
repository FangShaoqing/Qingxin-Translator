"""Tests for settings security projection, URL validation and service save."""

import pytest

from app.config import Config, validate_settings_updates
from app.validation import is_allowed_api_url, validate_api_url
from services.settings import SettingsService


@pytest.fixture
def cfg(tmp_path):
    orig = Config._instance
    Config._instance = None
    c = Config(tmp_path / "config.json")
    try:
        yield c
    finally:
        Config._instance = orig


class TestPublicProjection:
    def test_get_settings_masks_key_and_hides_plaintext(self, cfg):
        cfg.update({"api_key": "sk-super-secret-key-1234"})
        svc = SettingsService(config_store=cfg, startup_check=lambda: True)
        data = svc.get_public_settings()
        dumped = str(data)
        assert "sk-super-secret-key-1234" not in dumped
        assert "api_key_enc" not in data
        assert data["api_key"] == ""
        assert data["has_api_key"] is True
        assert data["api_key_masked"].startswith("••••") or "1234" in data["api_key_masked"]
        assert data["launch_at_startup"] is True

    def test_no_key_reports_false(self, cfg):
        svc = SettingsService(config_store=cfg, startup_check=lambda: False)
        data = svc.get_public_settings()
        assert data["has_api_key"] is False
        assert data["launch_at_startup"] is False


class TestHttpRejection:
    def test_url_rules(self):
        assert is_allowed_api_url("https://api.example.com/v1") is True
        assert is_allowed_api_url("http://localhost:11434/v1") is True
        assert is_allowed_api_url("http://127.0.0.1:8000/v1") is True
        assert is_allowed_api_url("http://[::1]:8000/v1") is True
        assert is_allowed_api_url("http://api.example.com/v1") is False
        assert is_allowed_api_url("ftp://example.com") is False
        assert validate_api_url("http://api.example.com/v1")

    def test_validate_settings_rejects_http(self):
        valid, errors = validate_settings_updates({"api_url": "http://api.example.com/v1"})
        assert valid == {}
        assert "api_url" in errors


class TestSettingsServiceSave:
    def test_save_validates_and_batches(self, cfg, monkeypatch):
        calls = []
        orig_update = cfg.update

        def spy_update(values):
            calls.append(dict(values))
            return orig_update(values)

        monkeypatch.setattr(cfg, "update", spy_update)
        svc = SettingsService(config_store=cfg)
        result = svc.save({"auto_copy": True, "debounce_ms": 999999,
                           "api_key": "sk-new-key"})
        assert result["success"] is False
        assert "debounce_ms" in result["errors"]
        assert set(result["saved"]) == {"auto_copy", "api_key"}
        assert len(calls) == 1
        assert cfg.get("auto_copy") is True
        assert cfg.get("api_key") == "sk-new-key"

    def test_set_startup_uses_injected_setter(self, cfg):
        seen = []
        svc = SettingsService(config_store=cfg, startup_setter=lambda en: seen.append(en) or True)
        assert svc.set_startup(True) is True
        assert seen == [True]
