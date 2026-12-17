"""Tests for bubble auto-hide guards (speaking / hover / pinned) and hide cleanup."""

from ui.windows.bubble_window import BubbleWindowMixin


class FakeController:
    def __init__(self, owner):
        self.owner = owner
        self.scheduled = []
        self.cancel_count = 0
        self.pinned = False

    def cancel(self):
        self.cancel_count += 1
        self.owner._bubble_timer = None

    def schedule(self, delay):
        self.owner._bubble_timer = object()
        self.scheduled.append(delay)
        return self.owner._bubble_timer


class DummyBubble(BubbleWindowMixin):
    def __init__(self):
        self._bubble_visible = True
        self._bubble_pinned = False
        self._bubble_speaking = False
        self._bubble_hovered = False
        self._bubble_timer = None
        self._bubble_controller = FakeController(self)
        self.js_calls = []
        self.hide_calls = 0

    def _safe_js(self, code):
        self.js_calls.append(code)

    def _win32_hide_bubble(self):
        self.hide_calls += 1
        return True


def test_speaking_pauses_auto_hide_and_resumes_after_end():
    b = DummyBubble()
    b.bubble_set_speaking(True)
    assert b._bubble_speaking is True
    assert b._bubble_timer is None
    assert b._bubble_controller.scheduled == []

    b.bubble_set_speaking(False)
    assert b._bubble_speaking is False
    assert b._bubble_controller.scheduled == [3.0]


def test_speaking_end_keeps_bubble_while_hovered_then_leaving_resumes():
    b = DummyBubble()
    b.bubble_interacting(True)
    b.bubble_set_speaking(True)
    b.bubble_set_speaking(False)
    assert b._bubble_timer is None
    assert b._bubble_controller.scheduled == []

    b.bubble_interacting(False)
    assert b._bubble_controller.scheduled == [3.0]


def test_pinned_and_speaking_combination():
    b = DummyBubble()
    b.bubble_set_pinned(True)
    assert b._bubble_controller.pinned is True
    assert b._bubble_timer is None

    b.bubble_set_pinned(False)
    assert b._bubble_controller.scheduled == [3.0]

    b.bubble_set_speaking(True)
    b.bubble_set_pinned(True)
    b.bubble_set_pinned(False)
    assert b._bubble_timer is None
    assert b._bubble_controller.scheduled == [3.0]

    b.bubble_set_speaking(False)
    assert b._bubble_controller.scheduled == [3.0, 3.0]


def test_hide_bubble_stops_speech_and_resets_state():
    b = DummyBubble()
    b.bubble_set_speaking(True)
    b.bubble_set_pinned(True)
    b.hide_bubble()
    assert any("__onBubbleHidden" in js for js in b.js_calls)
    assert b._bubble_speaking is False
    assert b._bubble_pinned is False
    assert b._bubble_hovered is False
    assert b._bubble_visible is False
    assert b.hide_calls == 1
