"""Tests for screenshot overlay helpers (non-GUI pieces)."""

from PIL import Image

from core.screenshot import _make_dim_preview


def test_dim_preview_darkens_and_resizes():
    src = Image.new("RGB", (40, 20), (200, 200, 200))
    out = _make_dim_preview(src, (20, 10))
    assert out.size == (20, 10)
    r, g, b = out.getpixel((10, 5))
    assert 90 <= r <= 130
    assert r == g == b
