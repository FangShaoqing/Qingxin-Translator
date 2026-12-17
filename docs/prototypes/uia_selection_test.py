# -*- coding: utf-8 -*-
"""UIA 澶氳矾寰勬祴璇曪細Root/Handle 鈫?TextPattern 鈫?GetSelection"""
import ctypes

HRESULT = ctypes.c_long
ole32 = ctypes.WinDLL('ole32')
oleaut32 = ctypes.WinDLL('oleaut32')
user32 = ctypes.windll.user32
Pc_void_p = ctypes.POINTER(ctypes.c_void_p)

TextPatternId = 10017

class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

def guid(s):
    g = GUID(); p = s.strip('{}').split('-')
    g.Data1 = int(p[0],16); g.Data2 = int(p[1],16); g.Data3 = int(p[2],16)
    b = bytes.fromhex(''.join(p[3:]))
    for i in range(8): g.Data4[i] = b[i]
    return g

def call(ppv, index, restype, *argtypes):
    obj = ppv[0]
    vtbl_ptr = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))
    vtable = ctypes.cast(vtbl_ptr[0], ctypes.POINTER(ctypes.c_void_p))
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(
        ctypes.cast(vtable[index], ctypes.c_void_p).value)

fg = user32.GetForegroundWindow()
title = ctypes.create_unicode_buffer(256)
user32.GetWindowTextW(fg, title, 256)
print(f"鍓嶅彴绐楀彛: hwnd={fg} title={title.value!r}")

ole32.CoInitializeEx(None, 0x2)
pua = ctypes.c_void_p()
hr = ole32.CoCreateInstance(ctypes.byref(guid('{FF48DBA4-60EF-4201-AA87-54103EEF594E}')),
                            None, 0x17,
                            ctypes.byref(guid('{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}')),
                            ctypes.byref(pua))
if hr != 0:
    print("UIA 鍒涘缓澶辫触"); raise SystemExit(1)

def get_text_from_element(elem, name):
    """瀵瑰厓绱犲皾璇?TextPattern 鈫?GetSelection 鈫?GetText"""
    ppat = ctypes.c_void_p()
    f = call(ctypes.pointer(elem), 12, HRESULT, ctypes.c_int, Pc_void_p)  # GetCurrentPattern
    hr = f(elem, TextPatternId, ctypes.pointer(ppat))
    if hr != 0 or not ppat.value:
        print(f"{name}: 鏃?TextPattern (hr=0x{hr & 0xFFFFFFFF:08X})")
        return False
    parr = ctypes.c_void_p()
    f = call(ctypes.pointer(ppat), 5, HRESULT, Pc_void_p)  # GetSelection
    hr = f(ppat, ctypes.pointer(parr))
    if hr != 0 or not parr.value:
        print(f"{name}: GetSelection 澶辫触 (hr=0x{hr & 0xFFFFFFFF:08X})")
        return False
    n = ctypes.c_int(0)
    f = call(ctypes.pointer(parr), 3, HRESULT, ctypes.POINTER(ctypes.c_int))
    f(parr, ctypes.pointer(n))
    print(f"{name}: 閫夊尯鏁伴噺={n.value}")
    if n.value == 0:
        return False
    prange = ctypes.c_void_p()
    f = call(ctypes.pointer(parr), 4, HRESULT, ctypes.c_int, Pc_void_p)
    f(parr, 0, ctypes.pointer(prange))
    pbstr = ctypes.c_void_p()
    f = call(ctypes.pointer(prange), 12, HRESULT, ctypes.c_int, Pc_void_p)  # GetText
    hr = f(prange, -1, ctypes.pointer(pbstr))
    if hr == 0 and pbstr.value:
        text = ctypes.wstring_at(pbstr.value)
        oleaut32.SysFreeString(pbstr)
        print(f"鉁?{name} 閫変腑鏂囨湰: {text[:60]!r} (len={len(text)})")
        return True
    print(f"{name}: GetText 澶辫触 (hr=0x{hr & 0xFFFFFFFF:08X})")
    return False

# 璺緞1锛欸etFocusedElement
pelem = ctypes.c_void_p()
f = call(ctypes.pointer(pua), 6, HRESULT, Pc_void_p)
hr = f(pua, ctypes.pointer(pelem))
if hr == 0 and pelem.value:
    print(f"GetFocusedElement OK")
    get_text_from_element(pelem, "Focused")
else:
    print(f"GetFocusedElement 澶辫触 hr=0x{hr & 0xFFFFFFFF:08X}")

# 璺緞2锛欸etRootElement
proot = ctypes.c_void_p()
f = call(ctypes.pointer(pua), 5, HRESULT, Pc_void_p)
hr = f(pua, ctypes.pointer(proot))
print(f"GetRootElement hr=0x{hr & 0xFFFFFFFF:08X} root={'OK' if proot.value else 'None'}")

# 璺緞3锛欵lementFromHandle(hwnd) (vtable 7)
pelem2 = ctypes.c_void_p()
f = call(ctypes.pointer(pua), 7, HRESULT, ctypes.c_void_p, Pc_void_p)
hr = f(pua, fg, ctypes.pointer(pelem2))
print(f"ElementFromHandle hr=0x{hr & 0xFFFFFFFF:08X} elem={'OK' if pelem2.value else 'None'}")
if hr == 0 and pelem2.value:
    get_text_from_element(pelem2, "Handle")

# 璺緞4锛欵lementFromPoint锛堥紶鏍囦綅缃€斺€旂敤鎴峰湪 IDEA 鍐咃級
pt = ctypes.c_long * 2
class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
p = POINT()
user32.GetCursorPos(ctypes.byref(p))
pelem3 = ctypes.c_void_p()
f = call(ctypes.pointer(pua), 8, HRESULT, POINT, Pc_void_p)
hr = f(pua, p, ctypes.pointer(pelem3))
print(f"ElementFromPoint({p.x},{p.y}) hr=0x{hr & 0xFFFFFFFF:08X} elem={'OK' if pelem3.value else 'None'}")
if hr == 0 and pelem3.value:
    get_text_from_element(pelem3, "Point")

