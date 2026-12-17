"""Build the Qingxin Translator installer with the custom Qt-style setup/uninstall UI.

Pipeline:
1. Compile installer_ui/InstallerUi.cs into QingxinSetupUI.exe and QingxinUninstall.exe
   using the .NET Framework 4.x csc compiler bundled with Windows.
2. Compile installer.iss with Inno Setup into a silent payload engine.
3. Append the payload to QingxinSetupUI.exe with a small footer
   (8-byte little-endian payload length + ASCII magic "QXSETUP1").
4. Write installer_output/QingxinTranslator-Setup-<version>.exe.

Usage:
    python build_installer.py                 # production installer (version from app/constants.py)
    python build_installer.py --test          # isolated test build with a separate AppId
"""

from __future__ import annotations

import argparse
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UI_DIR = ROOT / "installer_ui"
BUILD_DIR = ROOT / "build" / "installer_ui"
UI_BIN_DIR = UI_DIR / "bin"
DEFAULT_APP_GUID = "A1B2C3D4-E5F6-7890-ABCD-EF1234567890"
TEST_APP_GUID = "9C6E5A11-2B7D-4F3A-8E61-0D4A7B2C9E55"
APP_NAME = "青欣翻译"
APP_NAME_EN = "Qingxin Translator"
EXE_NAME = "QingxinTranslator.exe"
FOOTER_MAGIC = b"QXSETUP1"


def read_version() -> str:
    text = (ROOT / "app" / "constants.py").read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', text)
    if not m:
        raise RuntimeError("无法从 app/constants.py 读取 APP_VERSION")
    return m.group(1)


def numeric_version(version: str) -> str:
    parts = []
    for piece in version.split("."):
        digits = re.sub(r"\D", "", piece)
        parts.append(int(digits) if digits else 0)
    while len(parts) < 4:
        parts.append(0)
    return ".".join(str(p) for p in parts[:4])


def find_csc() -> Path:
    candidates = [
        Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
        Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise RuntimeError("未找到 .NET Framework 4.x 的 csc.exe")


def find_iscc() -> Path:
    candidates = [
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    found = shutil.which("ISCC.exe") or shutil.which("iscc")
    if found:
        return Path(found)
    raise RuntimeError("未找到 Inno Setup 6 的 ISCC.exe")


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True)
    def decode(data: bytes) -> str:
        for enc in ("utf-8", "mbcs"):
            try:
                return data.decode(enc)
            except Exception:
                pass
        return data.decode("utf-8", errors="replace")
    out = decode(proc.stdout)
    err = decode(proc.stderr)
    if proc.returncode != 0:
        raise RuntimeError(
            "命令失败 (%s):\n%s\n%s\n%s" % (proc.returncode, " ".join(cmd), out, err)
        )
    return proc


def write_build_info(app_guid: str, version: str) -> Path:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    path = BUILD_DIR / "BuildInfo.cs"
    av = numeric_version(version)
    content = f'''using System.Reflection;

#if UNINSTALL_MODE
[assembly: AssemblyTitle("{APP_NAME} 卸载程序")]
#else
[assembly: AssemblyTitle("{APP_NAME} 安装程序")]
#endif
[assembly: AssemblyProduct("{APP_NAME}")]
[assembly: AssemblyCompany("Qingxin")]
[assembly: AssemblyDescription("{APP_NAME} 安装/卸载程序")]
[assembly: AssemblyCopyright("Copyright (C) 2024 Qingxin")]
[assembly: AssemblyVersion("{av}")]
[assembly: AssemblyFileVersion("{av}")]

namespace QingxinSetup
{{
    internal static class BuildInfo
    {{
        public const string AppName = "{APP_NAME}";
        public const string AppNameEn = "{APP_NAME_EN}";
        public const string Version = "{version}";
        public const string AppGuid = "{app_guid}";
        public const string ExeName = "{EXE_NAME}";
    }}
}}
'''
    path.write_text(content, encoding="utf-8-sig")
    return path


def compile_ui(csc: Path, build_info: Path, test: bool = False) -> tuple[Path, Path]:
    UI_BIN_DIR.mkdir(parents=True, exist_ok=True)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    setup_exe = BUILD_DIR / "QingxinSetupUI.exe"
    uninstall_exe = UI_BIN_DIR / "QingxinUninstall.exe"
    icon = ROOT / "resources" / "icons" / "app.ico"
    logo = ROOT / "resources" / "icons" / "app_128.png"
    manifest = UI_DIR / "app.manifest"
    source = UI_DIR / "InstallerUi.cs"
    common = [
        str(csc),
        "/nologo",
        "/codepage:65001",
        "/target:winexe",
        "/optimize+",
        "/platform:anycpu",
        "/win32icon:" + str(icon),
        "/win32manifest:" + str(manifest),
        "/resource:%s,QingxinSetup.logo.png" % logo,
        "/r:System.dll",
        "/r:System.Core.dll",
        "/r:System.Drawing.dll",
        "/r:System.Windows.Forms.dll",
    ]
    if test:
        common.append("/define:TEST_BUILD")
    sources = [str(source), str(build_info)]
    run(common + ["/out:" + str(setup_exe)] + sources)
    run(common + ["/define:UNINSTALL_MODE", "/out:" + str(uninstall_exe)] + sources)
    return setup_exe, uninstall_exe


def compile_payload(iscc: Path, version: str, app_guid: str, work_dir: Path,
                    test: bool = False) -> Path:
    payload_dir = work_dir / "payload"
    if payload_dir.exists():
        shutil.rmtree(payload_dir)
    payload_dir.mkdir(parents=True, exist_ok=True)
    base_name = "QingxinTranslator-Payload-%s" % version
    extra_defines = []
    if test:
        extra_defines = ["/DMyAppName=青欣翻译测试", "/DMyAppGroup=青欣翻译测试", "/DTestBuild=1"]
    run([
        str(iscc),
        "/Qp",
        "/DMyAppGuid=" + app_guid,
        *extra_defines,
        "/O" + str(payload_dir),
        "/F" + base_name,
        str(ROOT / "installer.iss"),
    ])
    payload = payload_dir / (base_name + ".exe")
    if not payload.exists():
        raise RuntimeError("Inno Setup 未生成 payload: %s" % payload)
    return payload


def assemble_installer(setup_exe: Path, payload: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    ui_bytes = setup_exe.read_bytes()
    payload_bytes = payload.read_bytes()
    with output.open("wb") as fh:
        fh.write(ui_bytes)
        fh.write(payload_bytes)
        fh.write(struct.pack("<Q", len(payload_bytes)))
        fh.write(FOOTER_MAGIC)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建青欣翻译自定义安装程序")
    parser.add_argument("--test", action="store_true", help="构建使用独立 AppId 的隔离测试版")
    parser.add_argument("--app-guid", default=None, help="覆盖 AppId 的 GUID（不含花括号）")
    parser.add_argument("--output-dir", default=None, help="输出目录")
    args = parser.parse_args(argv)

    dist_exe = ROOT / "dist" / "QingxinTranslator" / EXE_NAME
    if not dist_exe.exists():
        print("未找到 %s，请先运行 python build.py --mode onedir" % dist_exe, file=sys.stderr)
        return 1

    version = read_version()
    app_guid = args.app_guid or (TEST_APP_GUID if args.test else DEFAULT_APP_GUID)
    app_guid = app_guid.strip("{}")

    csc = find_csc()
    iscc = find_iscc()
    print("版本 %s，AppId {%s}" % (version, app_guid))

    build_info = write_build_info(app_guid, version)
    setup_exe, _ = compile_ui(csc, build_info, test=args.test)
    print("已编译自定义安装/卸载界面")

    work_dir = ROOT / "build" / ("installer_test" if args.test else "installer_ui")
    work_dir.mkdir(parents=True, exist_ok=True)
    payload = compile_payload(iscc, version, app_guid, work_dir, test=args.test)
    print("已编译 Inno 安装引擎 payload: %.1f MB" % (payload.stat().st_size / 1024 / 1024))

    if args.output_dir:
        out_dir = Path(args.output_dir)
    elif args.test:
        out_dir = work_dir
    else:
        out_dir = ROOT / "installer_output"
    if args.test:
        filename = "QingxinTranslator-Setup-Test-%s.exe" % version
    else:
        filename = "QingxinTranslator-Setup-%s.exe" % version
    output = out_dir / filename
    assemble_installer(setup_exe, payload, output)
    shutil.rmtree(work_dir / "payload", ignore_errors=True)
    print("安装程序已生成: %s (%.1f MB)" % (output, output.stat().st_size / 1024 / 1024))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
