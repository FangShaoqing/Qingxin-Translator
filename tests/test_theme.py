"""Tests for system/light/dark theme resolution."""

from unittest.mock import MagicMock

from core import theme


def test_resolve_explicit_modes(monkeypatch):
    monkeypatch.setattr(theme, "get_system_theme", lambda: "dark")
    assert theme.resolve_theme("light") == "light"
    assert theme.resolve_theme("dark") == "dark"
    assert theme.resolve_theme("system") == "dark"


def test_resolve_unknown_defaults_light(monkeypatch):
    monkeypatch.setattr(theme, "get_system_theme", lambda: "dark")
    assert theme.resolve_theme("sepia") == "light"


def test_get_system_theme_reads_registry(monkeypatch):
    fake_winreg = MagicMock()
    fake_winreg.OpenKey.return_value.__enter__.return_value = object()
    monkeypatch.setitem(__import__("sys").modules, "winreg", fake_winreg)
    monkeypatch.setattr(theme.sys, "platform", "win32")

    fake_winreg.QueryValueEx.return_value = (0, None)
    assert theme.get_system_theme() == "dark"
    fake_winreg.QueryValueEx.return_value = (1, None)
    assert theme.get_system_theme() == "light"


def test_get_system_theme_falls_back_on_error(monkeypatch):
    fake_winreg = MagicMock()
    fake_winreg.OpenKey.side_effect = OSError("missing")
    monkeypatch.setitem(__import__("sys").modules, "winreg", fake_winreg)
    monkeypatch.setattr(theme.sys, "platform", "win32")
    assert theme.get_system_theme() == "light"


def test_get_system_theme_non_windows(monkeypatch):
    monkeypatch.setattr(theme.sys, "platform", "linux")
    assert theme.get_system_theme() == "light"
