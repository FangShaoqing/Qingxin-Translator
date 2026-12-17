"""Tests for P2 clipboard sensitive-content filtering and pause/resume."""

import pytest

from core.clipboard_monitor import ClipboardMonitor, is_sensitive_text


class TestSensitiveFilter:
    @pytest.mark.parametrize("text", [
        "sk-1234567890abcdefghijklmnop",
        "sk-proj-abcdefghijklmnopqrstuvwxyz",
        "ghp_abcdefghijklmnopqrstuvwxyz123456",
        "github_pat_abcdefghijklmnopqrstuvwxyz123456",
        "AKIAIOSFODNN7EXAMPLE",
        "AIzaSyA1234567890abcdefghijklmnopq",
        "Authorization: Bearer abcdefghijklmnop123",
        "api_key=abcdef123456",
        "password: hunter2secret",
        "验证码 123456",
        "Your verification code is 654321",
        "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789",
        "123456",
    ])
    def test_sensitive_detected(self, text):
        assert is_sensitive_text(text) is True

    @pytest.mark.parametrize("text", [
        "你好世界",
        "Hello world, this is a normal sentence.",
        "https://example.com/path?q=1",
        "The meeting is at 3pm tomorrow.",
        "2026-12-16",
        "",
    ])
    def test_normal_text_not_blocked(self, text):
        assert is_sensitive_text(text) is False


class TestPauseState:
    def test_pause_resume_toggle(self):
        monitor = ClipboardMonitor()
        assert monitor.is_paused is False
        monitor.pause()
        assert monitor.is_paused is True
        monitor._last_hash = "abc"
        monitor.resume()
        assert monitor.is_paused is False
        assert monitor._last_hash is None
