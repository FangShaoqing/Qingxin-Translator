"""
Qingxin Translator - Screenshot Region Capture (F5)

Uses Pillow ImageGrab for pixels and a lightweight tkinter overlay for region
selection. Runs in the calling background thread (hotkey callback thread).
Returns PNG bytes, or None when the user cancels / capture is unavailable.
"""

import io


class ScreenshotUnavailable(RuntimeError):
    """Raised when tkinter/Pillow is not available in this environment."""


def _grab_all():
    from PIL import ImageGrab
    try:
        return ImageGrab.grab(all_screens=True)
    except TypeError:
        return ImageGrab.grab()


def _make_dim_preview(image, target_size):
    from PIL import ImageEnhance
    rgb = image.convert("RGB")
    dim = ImageEnhance.Brightness(rgb).enhance(0.55)
    if dim.size != target_size:
        dim = dim.resize(target_size)
    return dim


def capture_region_png(timeout_ms: int = 60_000) -> bytes:
    """Show a fullscreen crosshair selection overlay; return cropped PNG bytes."""
    try:
        import tkinter as tk
        from PIL import ImageTk
    except Exception as e:
        raise ScreenshotUnavailable(f"截图组件不可用：{e}") from e

    try:
        import ctypes
        user32 = ctypes.windll.user32
        vx = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        vy = user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
        vw = user32.GetSystemMetrics(78)  # SM_CXVIRTUALSCREEN
        vh = user32.GetSystemMetrics(79)  # SM_CYVIRTUALSCREEN
    except Exception:
        vx = vy = 0
        vw = vh = 0

    screen = _grab_all()
    if vw <= 0 or vh <= 0:
        vx, vy = 0, 0
        vw, vh = screen.size

    dim_image = _make_dim_preview(screen, (vw, vh))

    root = tk.Tk()
    root.overrideredirect(True)
    root.configure(bg="#000000")
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    root.geometry(f"{vw}x{vh}+{vx}+{vy}")
    canvas = tk.Canvas(root, cursor="crosshair", bg="#000000", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    background_photo = ImageTk.PhotoImage(dim_image, master=root)
    canvas.create_image(0, 0, image=background_photo, anchor="nw")

    state = {"start": None, "items": [], "result": None}

    def _finish(value):
        state["result"] = value
        try:
            root.quit()
            root.destroy()
        except Exception:
            pass

    def _clamp_point(x, y):
        return max(0, min(int(x), vw - 1)), max(0, min(int(y), vh - 1))

    def _clear_items():
        for item in state["items"]:
            canvas.delete(item)
        state["items"] = []

    def _draw_selection(x0, y0, x1, y1):
        _clear_items()
        left, right = sorted((x0, x1))
        top, bottom = sorted((y0, y1))
        # 高对比双层边框：深色外沿 + 亮粉内线，在亮/暗背景上都清晰可见
        state["items"].append(canvas.create_rectangle(
            left, top, right, bottom, outline="#171012", width=4))
        state["items"].append(canvas.create_rectangle(
            left, top, right, bottom, outline="#FF6B8A", width=2))
        if right - left >= 12 and bottom - top >= 12:
            handle = 7
            half = handle / 2
            for cx, cy in ((left, top), (right, top), (left, bottom), (right, bottom)):
                state["items"].append(canvas.create_rectangle(
                    cx - half, cy - half, cx + half, cy + half,
                    fill="#FF6B8A", outline="#171012", width=1))

    def on_press(event):
        state["start"] = _clamp_point(event.x, event.y)
        _clear_items()

    def on_drag(event):
        if not state["start"]:
            return
        x, y = _clamp_point(event.x, event.y)
        x0, y0 = state["start"]
        _draw_selection(x0, y0, x, y)

    def on_release(event):
        if not state["start"]:
            return
        x0, y0 = state["start"]
        x1, y1 = _clamp_point(event.x, event.y)
        if abs(x1 - x0) < 4 or abs(y1 - y0) < 4:
            _finish(None)
            return
        left, right = sorted((x0, x1))
        top, bottom = sorted((y0, y1))
        try:
            img_w, img_h = screen.size
            sx = img_w / vw if vw else 1.0
            sy = img_h / vh if vh else 1.0
            crop_box = (
                int(round(left * sx)), int(round(top * sy)),
                int(round(right * sx)), int(round(bottom * sy)),
            )
            region = screen.crop(crop_box)
            buf = io.BytesIO()
            region.save(buf, format="PNG")
            _finish(buf.getvalue())
        except Exception:
            _finish(None)

    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_release)
    root.bind("<Escape>", lambda e: _finish(None))
    try:
        root.after(timeout_ms, lambda: _finish(None))
    except Exception:
        pass
    try:
        root.focus_force()
    except Exception:
        pass
    try:
        root.mainloop()
    except Exception:
        pass
    return state["result"]
