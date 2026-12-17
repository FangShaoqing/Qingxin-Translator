"""
Generate SHA256SUMS.txt for Qingxin Translator release installers.

用法：
    python release_checksums.py [目录，默认 installer_output]

发布前运行，并把生成的 SHA256SUMS.txt 与 Setup exe 一起上传到 GitHub Release；
客户端 check_update 会下载它并校验更新包 SHA-256，缺少校验文件的版本将只能手动下载安装。
"""

import hashlib
import sys
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def generate_checksums(directory: Path) -> Path:
    directory = Path(directory)
    installers = sorted(directory.glob("QingxinTranslator-Setup-*.exe"))
    if not installers:
        raise FileNotFoundError(f"No Setup exe found in {directory}")
    lines = [f"{sha256_file(p)}  {p.name}" for p in installers]
    out = directory / "SHA256SUMS.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("installer_output")
    try:
        result = generate_checksums(target)
        print(f"SHA256SUMS generated: {result}")
    except Exception as exc:
        print(f"Failed: {exc}", file=sys.stderr)
        sys.exit(1)
