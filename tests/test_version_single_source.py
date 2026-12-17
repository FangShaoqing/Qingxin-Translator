"""Tests for A5 single-source version and settings/code consistency."""

import re
from pathlib import Path

from app.constants import APP_VERSION, FONT_STACK, LANGUAGES, SUPPORTED_LANGUAGES

ROOT = Path(__file__).resolve().parent.parent


def test_installer_version_matches_app_version():
    version_iss = (ROOT / "version.iss").read_text(encoding="utf-8")
    m = re.search(r'#define\s+MyAppVersion\s+"([^"]+)"', version_iss)
    assert m and m.group(1) == APP_VERSION
    installer = (ROOT / "installer.iss").read_text(encoding="utf-8")
    assert '#include "version.iss"' in installer
    assert '#define MyAppVersion' not in installer


def test_font_stack_consistent_between_constants_and_css():
    tokens = (ROOT / "web" / "styles" / "tokens.css").read_text(encoding="utf-8")
    m = re.search(r'--font-sans:\s*([^;]+);', tokens)
    assert m and m.group(1).strip() == FONT_STACK
    css = (ROOT / "web" / "styles" / "main.css").read_text(encoding="utf-8")
    assert "var(--font-sans)" in css
    assert 'font-family: "HarmonyOS Sans SC"' not in css


def test_language_constants_cover_11_languages():
    assert SUPPORTED_LANGUAGES == {
        "zh", "en", "ja", "ko", "fr", "de", "es", "ru", "it", "pt", "ar"}
    assert LANGUAGES["auto"] == "自动识别"
    assert (ROOT / "web" / "index.html").is_file()
    for code in ("auto", "zh", "en", "ja", "ko", "fr", "de", "es", "ru", "it", "pt", "ar"):
        js = (ROOT / "web" / "scripts" / "constants.js").read_text(encoding="utf-8")
        assert f"'{code}'" in js


def test_no_dead_tts_module():
    assert not (ROOT / "core" / "tts.py").exists()


def test_new_frontend_modules_exist():
    for name in ("api.js", "state.js", "translate.js", "history.js",
                 "settings.js", "update.js", "layout.js", "ui.js", "constants.js"):
        assert (ROOT / "web" / "scripts" / name).is_file()
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'type="module"' in index
    assert "styles/tokens.css" in index
