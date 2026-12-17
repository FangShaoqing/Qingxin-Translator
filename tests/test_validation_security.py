"""Tests for P2 security helpers (open URL protocol, API URL, masking, log clear)."""

import pytest

from app.config import mask_secret
from app.validation import is_allowed_api_url, is_allowed_open_url, validate_api_url


class TestOpenUrl:
    @pytest.mark.parametrize("url", ["http://example.com", "https://github.com/a/b"])
    def test_http_https_allowed(self, url):
        assert is_allowed_open_url(url) is True

    @pytest.mark.parametrize("url", [
        "file:///C:/Windows/System32/notepad.exe",
        "javascript:alert(1)",
        "ms-settings:privacy",
        "ftp://example.com/file",
        "",
        "https://",
        None,
    ])
    def test_other_protocols_rejected(self, url):
        assert is_allowed_open_url(url) is False


class TestMaskSecret:
    def test_never_returns_full_key(self):
        key = "sk-1234567890abcdef"
        masked = mask_secret(key)
        assert key not in masked
        assert masked.endswith("cdef")
        assert "••••" in masked

    def test_short_and_empty(self):
        assert mask_secret("") == ""
        assert mask_secret("abc") == "••••••••"


class TestApiUrl:
    def test_https_only_except_localhost(self):
        assert is_allowed_api_url("https://api.deepseek.com/v1")
        assert is_allowed_api_url("http://localhost:11434/v1")
        assert not is_allowed_api_url("http://api.deepseek.com/v1")
        assert validate_api_url("http://api.deepseek.com/v1") != ""


def test_logger_clear_log_file(tmp_path, monkeypatch):
    from core import logger as logger_mod
    log_file = tmp_path / "app.log"
    log_file.write_text("line1\nline2\n", encoding="utf-8")
    monkeypatch.setattr(logger_mod, "LOG_FILE", log_file)
    logger_mod.log.clear_log_file()
    assert log_file.read_text(encoding="utf-8") == ""
