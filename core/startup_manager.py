"""
Qingxin Translator - Startup Manager
开机自启管理
"""

import sys
import winreg
from pathlib import Path

from app.config import config
from app.constants import APP_NAME


# 注册表路径
REGISTRY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_KEY = APP_NAME.replace(" ", "_")


def get_startup_command() -> str:
    """构建开机自启命令行；路径含空格时用双引号包裹（P2 unquoted path 修复）。"""
    exe_path = sys.executable
    if getattr(sys, 'frozen', False):
        return f'"{exe_path}"'
    script_path = Path(__file__).parent.parent / "main.py"
    return f'"{exe_path}" "{script_path}"'


def is_launch_at_startup() -> bool:
    """
    检查是否设置了开机自启

    Returns:
        bool: 是否开机自启
    """
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            REGISTRY_PATH,
            0,
            winreg.KEY_READ
        )

        try:
            value, _ = winreg.QueryValueEx(key, APP_KEY)
            return bool(value)
        except FileNotFoundError:
            return False
        finally:
            winreg.CloseKey(key)
    except Exception:
        return False


def set_launch_at_startup(enable: bool, config_store=None) -> bool:
    """
    设置开机自启

    Args:
        enable: 是否启用
        config_store: 可选配置存储（默认模块级 config）

    Returns:
        bool: 是否设置成功
    """
    key = None
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            REGISTRY_PATH,
            0,
            winreg.KEY_WRITE
        )

        if enable:
            winreg.SetValueEx(key, APP_KEY, 0, winreg.REG_SZ, get_startup_command())
        else:
            try:
                winreg.DeleteValue(key, APP_KEY)
            except FileNotFoundError:
                pass

        winreg.CloseKey(key)
        key = None

        try:
            (config_store or config).set("launch_at_startup", enable)
        except Exception:
            pass

        return True
    except Exception as e:
        if key is not None:
            try:
                winreg.CloseKey(key)
            except Exception:
                pass
        print(f"Failed to set launch at startup: {e}")
        return False


def toggle_launch_at_startup() -> bool:
    """
    切换开机自启状态
    
    Returns:
        bool: 切换后的状态
    """
    current = is_launch_at_startup()
    new_state = not current
    set_launch_at_startup(new_state)
    return new_state
