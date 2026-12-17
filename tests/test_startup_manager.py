"""Tests for startup manager quoting (P2) and default config (I4)."""

import sys
from unittest.mock import MagicMock

from app.config import DEFAULT_CONFIG
from core import startup_manager


class TestStartupCommand:
    def test_frozen_path_quoted(self, monkeypatch):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", r"C:\Program Files\Qingxin Translator\app.exe")
        assert startup_manager.get_startup_command() == \
            r'"C:\Program Files\Qingxin Translator\app.exe"'

    def test_dev_command_quotes_both_paths(self, monkeypatch):
        monkeypatch.setattr(sys, "frozen", False, raising=False)
        monkeypatch.setattr(sys, "executable", r"C:\Python 312\python.exe")
        cmd = startup_manager.get_startup_command()
        assert cmd.startswith('"C:\\Python 312\\python.exe" "')
        assert cmd.endswith('main.py"')


class TestStartupRegistry:
    def test_enable_writes_quoted_command(self, monkeypatch):
        fake_key = object()
        fake_winreg = MagicMock()
        fake_winreg.OpenKey.return_value = fake_key
        fake_winreg.HKEY_CURRENT_USER = "HKCU"
        fake_winreg.KEY_WRITE = 1
        monkeypatch.setattr(startup_manager, "winreg", fake_winreg)
        cfg = MagicMock()
        ok = startup_manager.set_launch_at_startup(True, config_store=cfg)
        assert ok is True
        args = fake_winreg.SetValueEx.call_args[0]
        assert args[4].startswith('"')
        cfg.set.assert_called_once_with("launch_at_startup", True)

    def test_failure_returns_false_and_closes_key(self, monkeypatch):
        fake_key = object()
        fake_winreg = MagicMock()
        fake_winreg.OpenKey.return_value = fake_key
        fake_winreg.SetValueEx.side_effect = PermissionError("denied")
        monkeypatch.setattr(startup_manager, "winreg", fake_winreg)
        assert startup_manager.set_launch_at_startup(True, config_store=MagicMock()) is False
        fake_winreg.CloseKey.assert_called_once_with(fake_key)


def test_launch_at_startup_default_false_and_theme_default():
    assert DEFAULT_CONFIG["launch_at_startup"] is False
    assert DEFAULT_CONFIG["theme"] in ("system", "light", "dark")
    assert DEFAULT_CONFIG["bing_fallback_enabled"] is False
