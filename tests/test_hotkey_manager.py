"""Tests for hotkey parsing/validation (T: RegisterHotKey backend)."""

import pytest

from core.hotkey_manager import HotkeyManager


class TestValidateHotkey:
    def setup_method(self):
        self.mgr = HotkeyManager()

    @pytest.mark.parametrize("hk", [
        "Ctrl+Alt+S", "ctrl+shift+x", "Alt+F4", "Win+Space", "Ctrl+Alt+1",
    ])
    def test_valid(self, hk):
        ok, reason = self.mgr.validate_hotkey(hk)
        assert ok is True and reason == ""

    @pytest.mark.parametrize("hk,keyword", [
        ("", "不能为空"),
        ("S", "修饰键"),
        ("Ctrl+Shift", "主键"),
        ("Ctrl+A+B", "一个主键"),
        ("Ctrl+UnknownKey", "无法识别"),
    ])
    def test_invalid(self, hk, keyword):
        ok, reason = self.mgr.validate_hotkey(hk)
        assert ok is False
        assert keyword in reason

    def test_parse_register(self):
        assert self.mgr._parse_register_hotkey("Ctrl+Alt+S")[1] == ord("S")
        assert self.mgr._parse_register_hotkey("Ctrl+Alt+S")[0] & 0x0002
        assert self.mgr._parse_register_hotkey("bad") is None

    def test_parse_vks(self):
        vks = self.mgr._parse_hotkey("Ctrl+Alt+X")
        assert vks is not None and len(vks) == 3
        assert self.mgr._parse_hotkey("") is None
