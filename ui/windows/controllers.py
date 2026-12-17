"""
Window controllers (A2): keep auto-hide/pin orchestration out of Api.

Each controller holds a reference to the Api shell (for JS push / Win32
primitives exposed by adapters) and owns one window's timer/lifecycle policy.
The public pywebview method names on Api stay unchanged.
"""

import threading


class _TimerController:
    timer_attr = ""

    def __init__(self, api, hide_callback):
        self._api = api
        self._hide_callback = hide_callback

    @property
    def timer(self):
        return getattr(self._api, self.timer_attr, None)

    @timer.setter
    def timer(self, value):
        setattr(self._api, self.timer_attr, value)

    def cancel(self):
        timer = self.timer
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass
            self.timer = None

    def schedule(self, delay: float):
        self.cancel()
        timer = threading.Timer(delay, self._hide_callback)
        timer.daemon = True
        self.timer = timer
        timer.start()
        return timer


class BubbleController(_TimerController):
    """Bubble window lifecycle: auto-hide timer + pin state (I5)."""

    timer_attr = "_bubble_timer"

    def __init__(self, api):
        super().__init__(api, api.hide_bubble)
        self.pinned = False

    def schedule_hide(self, delay: float):
        if self.pinned:
            self.cancel()
            return None
        return self.schedule(delay)

    def set_pinned(self, pinned: bool):
        self.pinned = bool(pinned)
        if self.pinned:
            self.cancel()
        elif getattr(self._api, "_bubble_visible", False) and self.timer is None:
            self.schedule(3.0)
        return self.pinned


class TrayController(_TimerController):
    """Tray tooltip auto-hide timer and visibility watchdog coordination."""

    timer_attr = "_tray_tooltip_timer"

    def __init__(self, api):
        super().__init__(api, lambda: api.hide_tray_tooltip())


class HoverButtonController(_TimerController):
    """Selection hover button auto-hide timer."""

    timer_attr = "_hover_btn_timer"

    def __init__(self, api):
        super().__init__(api, lambda: api.hide_hover_btn())
