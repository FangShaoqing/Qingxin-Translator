# -*- coding: utf-8 -*-
"""验证：PostMessage 向焦点窗口投递 Ctrl+C 对 IDEA(Java AWT) 是否有效"""
import ctypes
import sys
import time
from ctypes import wintypes

user32 = ctypes.windll.user32

# 1. 前台窗口
fg = user32.GetForegroundWindow()
pid = wintypes.DWORD()
user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
title = ctypes.create_unicode_buffer(256)
user32.GetWindowTextW(fg, title, 256)
print(f"前台窗口: hwnd={fg} pid={pid.value} title={title.value!r}")

# 2. 焦点窗口（线程的 focus owner）
class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                ("rcCaret", wintypes.RECT)]
gui = GUITHREADINFO()
gui.cbSize = ctypes.sizeof(GUITHREADINFO)
tid = user32.GetWindowThreadProcessId(fg, None)
ok = user32.GetGUIThreadInfo(tid, ctypes.byref(gui))
focus = gui.hwndFocus if ok else 0
print(f"焦点窗口: hwnd={focus} (GetGUIThreadInfo ok={bool(ok)})")
if not focus:
    focus = fg

# 3. 基线剪贴板
try:
    import pyperclip
    base = pyperclip.paste()
    print(f"基线剪贴板: {base[:40]!r}")
except Exception as e:
    print(f"pyperclip 基线失败: {e}")
    sys.exit(1)

# 4. PostMessage Ctrl+C（WM_KEYDOWN/UP，lParam 含扫描码）
VK_CONTROL = 0x11
VK_C = 0x43
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101

def scan(vk):
    return user32.MapVirtualKeyW(vk, 0)

# 先清空剪贴板
try:
    pyperclip.copy("")
except Exception:
    pass
time.sleep(0.1)

# Ctrl down → C down → C up → Ctrl up（lParam: 扫描码<<16 | repeat=1）
user32.PostMessageW(focus, WM_KEYDOWN, VK_CONTROL, (scan(VK_CONTROL) << 16) | 1)
user32.PostMessageW(focus, WM_KEYDOWN, VK_C, (scan(VK_C) << 16) | 1)
user32.PostMessageW(focus, WM_KEYUP, VK_C, (scan(VK_C) << 16) | 0xC0000001)
user32.PostMessageW(focus, WM_KEYUP, VK_CONTROL, (scan(VK_CONTROL) << 16) | 0xC0000001)
print("已 PostMessage Ctrl+C 到焦点窗口")

# 5. 等待并检查剪贴板
for i in range(50):
    time.sleep(0.02)
    try:
        t = pyperclip.paste()
        if t and t.strip():
            print(f"✅ PostMessage 复制成功 ({i * 20}ms): {t[:50]!r}")
            sys.exit(0)
    except Exception:
        pass
print("❌ PostMessage 后剪贴板仍为空")
sys.exit(1)
