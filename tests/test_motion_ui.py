"""Static guards for the global interaction motion system and hotkey font fix."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
STYLES = WEB / "styles"
SCRIPTS = WEB / "scripts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_hotkey_inputs_use_global_sans_font():
    css = _read(STYLES / "main.css")
    assert ".hotkey-input {" in css
    hotkey_block = css.split(".hotkey-input {", 1)[1].split("}", 1)[0]
    assert "var(--font-sans)" in hotkey_block
    assert "var(--font-mono)" not in hotkey_block
    assert "--font-size-base" in hotkey_block
    recording_block = css.split(".hotkey-input.recording {", 1)[1].split("}", 1)[0]
    assert "var(--font-sans)" in recording_block
    assert "@keyframes hotkeyRecording" in css


def test_motion_tokens_and_reduced_motion_present():
    tokens = _read(STYLES / "tokens.css")
    for token in ("--motion-fast", "--motion-base", "--motion-slow",
                  "--ease-out", "--ease-in", "--ease-in-out", "--ease-spring",
                  "--transition-fast", "--transition-normal", "--transition-spring"):
        assert token in tokens
    components = _read(STYLES / "components.css")
    assert "@media (prefers-reduced-motion: reduce)" in components
    reduced = components.split("@media (prefers-reduced-motion: reduce)", 1)[1]
    assert "animation-duration: 0.01ms !important" in reduced
    assert "transition-duration: 0.01ms !important" in reduced


def test_window_and_page_transitions_defined():
    main_css = _read(STYLES / "main.css")
    for needle in ("html.qx-window-exit body", "html.qx-window-enter body",
                   "@keyframes windowExit", "@keyframes windowEnter",
                   "@keyframes pageInForward", "@keyframes pageInBack",
                   "pageInForward", "pageInBack",
                   "@keyframes swapSpin", "@keyframes copiedPop",
                   "theme-transitioning"):
        assert needle in main_css
    assert "animation: windowExit" in main_css
    assert "animation: windowEnter" in main_css
    assert "animation: pageIn" in main_css
    assert "html {\n    background: var(--background);" in main_css


def test_item_entrance_and_select_animations_defined():
    components = _read(STYLES / "components.css")
    main_css = _read(STYLES / "main.css")
    assert "@keyframes qxItemIn" in components
    assert "@keyframes qxSelectIn" in components
    assert "@keyframes qxSelectOut" in components
    assert ".qx-select-menu.closing" in components
    assert ".qx-select-trigger:active" in components
    assert ".qx-btn:active" in components
    assert "scale(0.98)" in components
    assert ".history-item" in main_css
    assert "animation: qxItemIn" in main_css
    assert ".page.active .settings-tab-panel.active .settings-card" in main_css
    assert "animationDelay" in _read(SCRIPTS / "history.js")


def test_motion_js_wires_native_window_events():
    motion = _read(SCRIPTS / "motion.js")
    assert "export function playWindowExit" in motion
    assert "export function playWindowEnter" in motion
    assert "window.__qxWindowExit = playWindowExit" in motion
    assert "window.__qxWindowEnter = playWindowEnter" in motion
    assert "visibilitychange" in motion
    app_js = _read(SCRIPTS / "app.js")
    assert "initMotion()" in app_js
    assert "dataset.pageDir" in app_js


def test_aux_windows_replay_entrance_animations():
    for filename, hook in (
        ("bubble.js", "__playBubbleIn"),
        ("hover_button.js", "__playHoverBtnIn"),
        ("tray_menu.js", "__playTrayMenuIn"),
        ("tray_tooltip.js", "__playTooltipIn"),
    ):
        assert hook in _read(SCRIPTS / filename)
    hover_window = _read(ROOT / "ui" / "windows" / "hover_window.py")
    bubble_window = _read(ROOT / "ui" / "windows" / "bubble_window.py")
    tray_window = _read(ROOT / "ui" / "windows" / "tray_window.py")
    assert "__playHoverBtnIn" in hover_window
    assert "__playBubbleIn" in bubble_window
    assert "__playTrayMenuIn" in tray_window
    assert "__playTooltipIn" in tray_window


def test_main_window_motion_hooks_present():
    hover_py = _read(ROOT / "ui" / "windows" / "hover_window.py")
    assert "ensure_minimize_box(hwnd)" in hover_py
    assert "WS_MINIMIZEBOX" in _read(ROOT / "ui" / "windows" / "win32.py")
    assert "WM_SYSCOMMAND" in hover_py and "SC_MINIMIZE" in hover_py and "SC_RESTORE" in hover_py
    assert "_main_anim_passthrough" in hover_py
    assert "WM_SHOW_MAIN" in hover_py
    main_py = _read(ROOT / "main.py")
    for name in ("_prepare_main_fade_in", "_finish_main_fade_in",
                 "_animate_main_window_minimize", "_animate_main_window_hide",
                 "_animate_main_window_restore"):
        assert f"def {name}(" in main_py
    assert "set_window_alpha" in main_py
    assert "clear_window_alpha" in main_py
    assert "window.__qxWindowEnter" in main_py
    assert "window.__qxWindowExit" in main_py
    assert "0x0400 + 13" in main_py
    api_py = _read(ROOT / "api.py")
    assert "def _begin_main_minimize_animation" in api_py
    assert "def _begin_main_restore_animation" in api_py
    assert "def activate_main_window" in api_py
