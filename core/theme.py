"""Qingxin Translator - Theme helpers (system/light/dark resolution)."""

import sys


def get_system_theme() -> str:
    """Return the Windows app theme: 'dark' or 'light'."""
    if sys.platform != "win32":
        return "light"
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "light" if int(value) else "dark"
    except Exception:
        return "light"


def resolve_theme(mode: str) -> str:
    """Resolve configured theme mode ('system'/'light'/'dark') to 'light' or 'dark'."""
    if mode == "dark":
        return "dark"
    if mode == "system":
        return get_system_theme()
    return "light"
