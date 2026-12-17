"""Tests for layered-window opacity animation helpers."""

import pytest

from ui.windows import window_animation
from ui.windows.window_animation import _ease, fade_window_alpha


class _Clock:
    def __init__(self, step=0.01):
        self.now = 0.0
        self.step = step

    def __call__(self):
        return self.now

    def sleep(self, _seconds):
        self.now += self.step


@pytest.mark.parametrize("kind", ["out", "in", "in_out", "other"])
def test_ease_stays_in_unit_range_and_hits_endpoints(kind):
    assert _ease(0.0, kind) == pytest.approx(0.0)
    assert _ease(1.0, kind) == pytest.approx(1.0)
    assert _ease(-1.0, kind) == pytest.approx(0.0)
    assert _ease(2.0, kind) == pytest.approx(1.0)
    mid = _ease(0.5, kind)
    assert 0.0 <= mid <= 1.0


def test_fade_window_alpha_rejects_missing_hwnd(monkeypatch):
    calls = []
    monkeypatch.setattr(window_animation.win32, "set_window_alpha",
                        lambda hwnd, alpha: calls.append((hwnd, alpha)) or True)
    assert fade_window_alpha(0, 0, 255) is False
    assert calls == []


def test_fade_window_alpha_zero_duration_sets_start_and_end(monkeypatch):
    calls = []
    monkeypatch.setattr(window_animation.win32, "set_window_alpha",
                        lambda hwnd, alpha: calls.append((hwnd, alpha)) or True)
    assert fade_window_alpha(0x1234, 255, 0, duration_ms=0) is True
    assert calls == [(0x1234, 255), (0x1234, 0)]


def test_fade_window_alpha_returns_false_when_win32_fails(monkeypatch):
    calls = []

    def fail(hwnd, alpha):
        calls.append(alpha)
        return False

    monkeypatch.setattr(window_animation.win32, "set_window_alpha", fail)
    assert fade_window_alpha(0x1234, 255, 0, duration_ms=50) is False
    assert calls == [255]


def test_fade_window_alpha_interpolates_and_reaches_end(monkeypatch):
    calls = []
    monkeypatch.setattr(window_animation.win32, "set_window_alpha",
                        lambda hwnd, alpha: calls.append((hwnd, alpha)) or True)
    clock = _Clock(step=0.01)
    assert fade_window_alpha(
        0x1234, 255, 0, duration_ms=100, easing="in",
        clock=clock, sleep=clock.sleep) is True
    alphas = [a for _, a in calls]
    assert all(hwnd == 0x1234 for hwnd, _ in calls)
    assert alphas[0] == 255
    assert alphas[-1] == 0
    assert len(set(alphas)) > 3
    assert all(a >= b for a, b in zip(alphas, alphas[1:]))


def test_fade_window_alpha_fade_in_is_monotonic(monkeypatch):
    calls = []
    monkeypatch.setattr(window_animation.win32, "set_window_alpha",
                        lambda hwnd, alpha: calls.append(alpha) or True)
    clock = _Clock(step=0.012)
    assert fade_window_alpha(
        0x1234, 0, 255, duration_ms=80, easing="out",
        clock=clock, sleep=clock.sleep) is True
    assert calls[0] == 0 and calls[-1] == 255
    assert all(a <= b for a, b in zip(calls, calls[1:]))


def test_fade_window_alpha_cancel_leaves_replacement_untouched(monkeypatch):
    calls = []
    monkeypatch.setattr(window_animation.win32, "set_window_alpha",
                        lambda hwnd, alpha: calls.append(alpha) or True)
    clock = _Clock(step=0.02)
    checks = {"n": 0}

    def cancelled():
        checks["n"] += 1
        return checks["n"] > 2

    assert fade_window_alpha(
        0x1234, 255, 0, duration_ms=200, cancelled=cancelled,
        clock=clock, sleep=clock.sleep) is False
    assert 0 < len(calls) < 5
    assert calls[-1] != 0
