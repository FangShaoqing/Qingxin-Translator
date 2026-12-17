"""
Qingxin Translator - Version Utilities (domain)
版本号解析与比较（纯 Python）。
"""

import re


def parse_version(value) -> tuple:
    """把 'v0.3.15' / '0.3.15-beta' 解析为整数元组（容错）。"""
    text = str(value or "").strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    parts = []
    for token in re.split(r"[.\-_]", text):
        m = re.match(r"^(\d+)", token)
        if m:
            parts.append(int(m.group(1)))
    return tuple(parts) if parts else (0,)


def compare_versions(a, b) -> int:
    """返回 -1/0/1（a < b / a == b / a > b）。"""
    va, vb = parse_version(a), parse_version(b)
    n = max(len(va), len(vb))
    va = va + (0,) * (n - len(va))
    vb = vb + (0,) * (n - len(vb))
    if va < vb:
        return -1
    if va > vb:
        return 1
    return 0


def is_newer_version(remote, local) -> bool:
    return compare_versions(remote, local) > 0
