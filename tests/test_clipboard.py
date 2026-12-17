"""Tests for native Win32 clipboard helpers."""

from core.clipboard import get_clipboard_text, set_clipboard_text


def test_clipboard_roundtrip_unicode():
    old = get_clipboard_text()
    try:
        sample = "青欣翻译 Qingxin\n第二行 second line"
        assert set_clipboard_text(sample) is True
        assert get_clipboard_text() == sample
        assert set_clipboard_text("") is True
        assert get_clipboard_text() == ""
    finally:
        set_clipboard_text(old)
