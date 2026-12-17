"""Static guards for consistent UI fonts and slim, stable scroll areas."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
STYLES = WEB / "styles"
SCRIPTS = WEB / "scripts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_installer_bold_text_uses_gdi_plus_clear_type():
    src = _read(ROOT / "installer_ui" / "InstallerUi.cs")
    assert "TextRenderingHint.ClearTypeGridFit" in src
    assert "if (font.Bold && !wrap)" in src
    assert "StringFormat.GenericTypographic" in src
    assert "StringTrimming.EllipsisCharacter" in src
    assert "if (font.Bold)" in src  # MeasureTextWidth uses the same GDI+ metrics
    # Regular body/button text keeps GDI TextRenderer for crisp hinting.
    assert "TextRenderer.DrawText(g, text ?? \"\", font, pr, color, flags);" in src


def test_web_buttons_and_hover_control_inherit_global_font():
    components = _read(STYLES / "components.css")
    windows = _read(STYLES / "windows.css")
    assert "button { font-family: inherit; }" in components
    assert "button { font-family: inherit; }" in windows
    hover_block = windows.split(".hover-btn {", 1)[1].split("}", 1)[0]
    assert "font-family: inherit;" in hover_block
    main_css = _read(STYLES / "main.css")
    hotkey_block = main_css.split(".hotkey-input {", 1)[1].split("}", 1)[0]
    assert "var(--font-sans)" in hotkey_block
    assert "var(--font-mono)" not in hotkey_block


def test_scrollbars_are_slim_and_select_menu_has_compact_scrollbar():
    components = _read(STYLES / "components.css")
    assert "::-webkit-scrollbar { width: 6px; height: 6px; }" in components
    assert "::-webkit-scrollbar-corner { background: transparent; }" in components
    assert ".qx-select-menu::-webkit-scrollbar { width: 5px; height: 5px; }" in components
    menu_block = components.split(".qx-select-menu {", 1)[1].split("}", 1)[0]
    assert "overflow-y: auto;" in menu_block
    assert "overflow-x: hidden;" in menu_block
    assert "overscroll-behavior: contain;" in menu_block


def test_scroll_containers_use_stable_gutter_and_contain_overscroll():
    main_css = _read(STYLES / "main.css")
    for selector in (".translation-content {", ".history-list {", ".settings-scroll {",
                     ".log-viewer {", ".update-notes {"):
        block = main_css.split(selector, 1)[1].split("}", 1)[0]
        assert "scrollbar-gutter: stable;" in block, selector
        assert "overscroll-behavior: contain;" in block, selector
    history_block = main_css.split(".history-list {", 1)[1].split("}", 1)[0]
    assert "overflow-y: auto;" in history_block
    windows = _read(STYLES / "windows.css")
    bubble_trans = windows.split("#bubble-translation {", 1)[1].split("}", 1)[0]
    assert "overscroll-behavior: contain;" in bubble_trans


def test_select_menu_measurement_and_scroll_handler_prevent_jitter():
    js = _read(SCRIPTS / "components.js")
    assert "const keepScroll = menu.scrollTop;" in js
    assert "const naturalH = Math.min(menu.offsetHeight + 1, 420);" in js
    assert "menu.style.maxHeight = maxHeight + 'px';\n            menu.scrollTop = keepScroll;" in js
    assert "target === portalMenu" in js
    assert "inline: 'nearest'" in js
    assert "menu.scrollHeight" not in js.split("position() {", 1)[1].split("highlight(", 1)[0]


def test_select_menu_never_resizes_main_window():
    js = _read(SCRIPTS / "components.js")
    # Dropdown expansion used to call api.resize() and restore the old height on
    # close; opening a selector must stay fully inside the current viewport.
    assert "expandedFromHeight" not in js
    assert "stableViewportHeight" not in js
    assert "allowExpand" not in js
    position_block = js.split("position() {", 1)[1].split("highlight(", 1)[0]
    assert "api.resize" not in position_block
    assert "window.screen" not in position_block
    assert "const maxTop = Math.max(margin, viewportH - margin - maxHeight);" in position_block
    close_block = js.split("close(restoreFocus = false) {", 1)[1].split("if (restoreFocus)", 1)[0]
    assert "api.resize" not in close_block
