/**
 * Qingxin Translator - Motion helpers for the main window shell.
 *
 * Native window opacity/minimize is driven by Python; this module keeps the
 * WebView content in sync so show/hide reads as one continuous expand/collapse
 * instead of an abrupt appear/disappear.
 */

const root = document.documentElement;
let _enterTimer = null;
let _lastEnterAt = 0;
let _wasHidden = false;
let _windowVisible = true;

export function playWindowExit() {
    if (_enterTimer) {
        clearTimeout(_enterTimer);
        _enterTimer = null;
    }
    root.classList.remove('qx-window-enter');
    root.classList.add('qx-window-exit');
    _windowVisible = false;
    // The exit class intentionally stays applied while hidden so the first
    // frame after a native show is still transparent until enter runs.
}

export function playWindowEnter() {
    const now = Date.now();
    if (_windowVisible && now - _lastEnterAt < 180) return;
    _lastEnterAt = now;
    _windowVisible = true;
    if (_enterTimer) {
        clearTimeout(_enterTimer);
        _enterTimer = null;
    }
    root.classList.remove('qx-window-exit');
    root.classList.remove('qx-window-enter');
    // Force a reflow so replaying the enter animation restarts cleanly.
    void document.body.offsetWidth;
    root.classList.add('qx-window-enter');
    _enterTimer = setTimeout(() => {
        root.classList.remove('qx-window-enter');
        _enterTimer = null;
    }, 300);
}

function handleVisibilityChange() {
    if (document.hidden) {
        _wasHidden = true;
        playWindowExit();
        return;
    }
    if (_wasHidden) {
        _wasHidden = false;
        playWindowEnter();
    }
}

export function initMotion() {
    document.addEventListener('visibilitychange', handleVisibilityChange);
}

if (typeof window !== 'undefined') {
    window.__qxWindowExit = playWindowExit;
    window.__qxWindowEnter = playWindowEnter;
}
