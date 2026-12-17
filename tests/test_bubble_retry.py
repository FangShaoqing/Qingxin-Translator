"""Tests for retrying bubble translation without moving the bubble window."""

import threading
from pathlib import Path

import ui.windows.bubble_window as bubble_mod
from ui.windows.bubble_window import BubbleWindowMixin


class ScheduledTimer:
    def cancel(self):
        pass


class FakeController:
    def __init__(self, owner):
        self.owner = owner
        self.pinned = False

    def cancel(self):
        self.owner._bubble_timer = None

    def schedule(self, delay):
        self.owner._bubble_timer = ScheduledTimer()
        return self.owner._bubble_timer


class FakeHandle:
    def ToInt64(self):
        return 1234


class FakeNative:
    Handle = FakeHandle()


class FakeWindow:
    native = FakeNative()
    js = []

    def evaluate_js(self, code):
        self.js.append(code)


class FakeEvent:
    def wait(self, timeout=None):
        return True

    def clear(self):
        pass

    def set(self):
        pass


class FakeWin32:
    def __init__(self, cursor=(500, 600), rect=(150, 220, 430, 340)):
        self.cursor = list(cursor)
        self.rect = list(rect)
        self.moves = []
        self.show_calls = []

    def GetCursorPos(self, ptr):
        ptr._obj.x, ptr._obj.y = self.cursor
        return 1

    def GetWindowRect(self, hwnd, ptr):
        r = ptr._obj
        r.left, r.top, r.right, r.bottom = self.rect
        return 1

    def MoveWindow(self, hwnd, x, y, w, h, repaint):
        self.rect = [x, y, x + w, y + h]
        self.moves.append((x, y, w, h))
        return 1

    def ShowWindow(self, hwnd, cmd):
        self.show_calls.append(cmd)
        return 1

    def SetWindowPos(self, hwnd, insert_after, x, y, cx, cy, flags):
        return 1

    def GetWindowLongW(self, hwnd, index):
        return 0

    def SetWindowLongW(self, hwnd, index, value):
        return 0

    def IsWindowVisible(self, hwnd):
        return 1

    def GetSystemMetrics(self, index):
        mapping = {0: 1920, 1: 1080, 76: 0, 77: 0, 78: 1920, 79: 1080}
        return mapping.get(index, 0)


class FakeResult:
    def __init__(self, success=True, translated_text="new", error_message=""):
        self.success = success
        self.translated_text = translated_text
        self.error_message = error_message


class FakeTranslationService:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def translate(self, text, on_chunk=None):
        self.calls.append(text)
        return self.result


class FakeTimer:
    def __init__(self, delay, func):
        self.delay = delay
        self.func = func

    def start(self):
        pass


class DummyBubble(BubbleWindowMixin):
    def __init__(self, service):
        self._bubble_window = FakeWindow()
        self._bubble_visible = True
        self._bubble_pinned = False
        self._bubble_speaking = False
        self._bubble_hovered = False
        self._bubble_transparent = True
        self._bubble_timer = None
        self._bubble_drag_state = None
        self._bubble_pos = None
        self._bubble_target = None
        self._bubble_logical_w = 280
        self._bubble_logical_h = 120
        self._bubble_layout_event = FakeEvent()
        self._bubble_loaded_event = FakeEvent()
        self._bubble_controller = FakeController(self)
        self._last_bubble_source = "hello"
        self._translation_service = service
        self.safe_calls = []

    def _find_bubble_hwnd(self):
        return 1234

    def _safe_js(self, code):
        self.safe_calls.append(code)
        if "__setBubbleContent" in code:
            self.resize_bubble(320, 150)
        elif "__setBubbleError" in code:
            self.resize_bubble(260, 110)

    def _js_call(self, name, *args):
        return f"{name}({args})"

    def _sync_theme_to_window(self, win):
        pass

    def _fallback_show_main(self, source_text, translation):
        raise AssertionError("bubble should not fall back to main window")


def test_retry_keeps_bubble_position_when_cursor_moved(monkeypatch):
    fake = FakeWin32(cursor=(500, 600), rect=(150, 220, 430, 340))
    monkeypatch.setattr(bubble_mod, "win32_user32", fake)
    monkeypatch.setattr(threading, "Timer", FakeTimer)
    b = DummyBubble(FakeTranslationService(FakeResult(True, "重试后的译文")))

    result = b.retry_bubble()

    assert result["success"] is True
    assert fake.moves, "retry should resize the bubble for new content"
    assert fake.moves[-1] == (150, 220, 320, 150)
    assert all(x == 150 and y == 220 for x, y, _w, _h in fake.moves)
    assert fake.show_calls == [], "in-place retry must not re-show the window"
    assert not any("__playBubbleIn" in code for code in b._bubble_window.js)
    assert not any("__playBubbleIn" in code for code in b.safe_calls)
    assert b._last_bubble_source == "hello"

    # 同样内容/同样尺寸重试时不应再次 MoveWindow 重绘
    moves_after_first = len(fake.moves)
    assert b.retry_bubble()["success"] is True
    assert len(fake.moves) == moves_after_first
    assert fake.show_calls == []
    assert not any("__playBubbleIn" in code for code in b._bubble_window.js)


def test_retry_error_keeps_bubble_position_when_cursor_moved(monkeypatch):
    fake = FakeWin32(cursor=(500, 600), rect=(180, 260, 460, 380))
    monkeypatch.setattr(bubble_mod, "win32_user32", fake)
    monkeypatch.setattr(threading, "Timer", FakeTimer)
    service = FakeTranslationService(FakeResult(False, error_message="网络错误"))
    b = DummyBubble(service)

    result = b.retry_bubble()

    assert result["success"] is False
    assert fake.moves, "retry error should resize the bubble for the error content"
    assert fake.moves[-1] == (180, 260, 260, 110)
    assert all(x == 180 and y == 260 for x, y, _w, _h in fake.moves)
    assert fake.show_calls == [], "in-place error must not re-show the window"
    assert not any("__playBubbleIn" in code for code in b._bubble_window.js)
    assert not any("__playBubbleIn" in code for code in b.safe_calls)
    assert any("__setBubbleError" in code for code in b.safe_calls)


def test_retry_click_shows_non_flashing_waiting_feedback():
    root = Path(__file__).resolve().parent.parent
    js = (root / "web" / "scripts" / "bubble.js").read_text(encoding="utf-8")
    css = (root / "web" / "styles" / "windows.css").read_text(encoding="utf-8")
    html = (root / "web" / "bubble.html").read_text(encoding="utf-8")

    assert "function setRetryBusy(busy)" in js
    assert "btn.classList.toggle('retrying', !!busy);" in js
    assert "btn.setAttribute('aria-busy', busy ? 'true' : 'false');" in js
    assert "btn.title = busy ? '重新翻译中…' : '重试翻译';" in js
    assert "setRetryBusy(true);" in js
    click_handler = js.split("el('bubble-retry').addEventListener('click'", 1)[1].split("});", 1)[0]
    assert "setRetryBusy(true);" in click_handler
    assert "__playBubbleIn" not in click_handler
    assert "bubble.js?v=6" in html
    assert "windows.css?v=9" in html

    assert ".bubble-action-btn.retrying:disabled {" in css
    assert ".bubble-action-btn.retrying svg {" in css
    assert "@keyframes bubbleRetrySpin" in css
    retrying_block = css.split(".bubble-action-btn.retrying svg {", 1)[1].split("}", 1)[0]
    assert "animation: bubbleRetrySpin" in retrying_block
    assert "infinite" in retrying_block
    reduced = css.split("@media (prefers-reduced-motion: reduce)", 1)[1]
    assert ".bubble-action-btn.retrying svg { animation: none; }" in reduced
