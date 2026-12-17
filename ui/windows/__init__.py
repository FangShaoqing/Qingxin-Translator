"""Windows desktop shell adapters (Win32 helpers, controllers, card renderers)."""

from ui.windows.win32 import user32, kernel32  # noqa: F401
from ui.windows.window_manager import WindowManager  # noqa: F401
from ui.windows.card_renderer import (  # noqa: F401
    CardRenderer, SkiaRenderer, WebViewRenderer, CardRendererFactory,
)
from ui.windows.controllers import (  # noqa: F401
    BubbleController, TrayController, HoverButtonController,
)

__all__ = [
    "user32", "kernel32", "WindowManager",
    "CardRenderer", "SkiaRenderer", "WebViewRenderer", "CardRendererFactory",
    "BubbleController", "TrayController", "HoverButtonController",
]
