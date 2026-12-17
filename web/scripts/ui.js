/**
 * Qingxin Translator - UI helpers (toast, confirm/prompt modals, theme/fonts)
 */

import { elements } from './state.js';
import { DEFAULT_FONT_STACK } from './constants.js';

let _toastTimer = null;
let _themeTimer = null;

export function showToast(message, type = 'info', duration = 3000) {
    if (!elements.toast) return;
    elements.toast.textContent = message;
    const wasVisible = elements.toast.classList.contains('show');
    elements.toast.className = 'toast ' + type + ' show';
    if (wasVisible) {
        // Replay the enter transition when a second toast arrives mid-display.
        elements.toast.classList.remove('show');
        void elements.toast.offsetWidth;
        elements.toast.classList.add('show');
    }
    if (_toastTimer) clearTimeout(_toastTimer);
    _toastTimer = setTimeout(() => {
        elements.toast.className = 'toast ' + type;
    }, duration);
}

export function resizeModalWindow(overlay, prevWinH) {
    const dialog = overlay && overlay.querySelector('.modal-dialog');
    if (!dialog) return null;
    const apply = () => {
        try {
            const need = dialog.offsetHeight + 24;
            if (need > prevWinH && window.pywebview && window.pywebview.api) {
                window.pywebview.api.resize(520, Math.min(need + 20, 640));
            }
        } catch (e) {}
    };
    apply();
    if (typeof ResizeObserver === 'function') {
        const ro = new ResizeObserver(apply);
        ro.observe(dialog);
        return ro;
    }
    return null;
}

export function showConfirm(message, title = '确认操作', okText = '确定', cancelText = '取消') {
    return new Promise((resolve) => {
        const overlay = elements.modalOverlay;
        const titleEl = document.getElementById('confirm-title');
        const messageEl = document.getElementById('confirm-message');
        const cancelBtn = document.getElementById('confirm-cancel');
        const okBtn = document.getElementById('confirm-ok');
        const prevWinH = window.innerHeight;

        titleEl.textContent = title;
        messageEl.textContent = message;
        okBtn.textContent = okText;
        cancelBtn.textContent = cancelText;
        overlay.classList.add('show');
        const ro = resizeModalWindow(overlay, prevWinH);
        const dialog = overlay.querySelector('.modal-dialog');
        if (dialog) dialog.focus();
        else okBtn.focus();

        function cleanup() {
            overlay.classList.remove('show');
            if (ro) ro.disconnect();
            try {
                if (window.pywebview && window.pywebview.api) {
                    window.pywebview.api.resize(520, prevWinH);
                }
            } catch (e) {}
            cancelBtn.removeEventListener('click', onCancel);
            okBtn.removeEventListener('click', onOk);
            overlay.removeEventListener('click', onOverlay);
            document.removeEventListener('keydown', onKeydown);
        }
        function onCancel() { cleanup(); resolve(false); }
        function onOk() { cleanup(); resolve(true); }
        function onOverlay(e) { if (e.target === overlay) { cleanup(); resolve(false); } }
        function onKeydown(e) {
            if (e.key === 'Escape') { cleanup(); resolve(false); }
            else if (e.key === 'Enter') { cleanup(); resolve(true); }
        }
        cancelBtn.addEventListener('click', onCancel);
        okBtn.addEventListener('click', onOk);
        overlay.addEventListener('click', onOverlay);
        document.addEventListener('keydown', onKeydown);
    });
}

/**
 * Prompt modal returning string or null when cancelled.
 * options: { password: boolean }
 */
export function showPrompt(message, title = '请输入', defaultValue = '', options = {}) {
    return new Promise((resolve) => {
        const overlay = elements.promptOverlay;
        const titleEl = document.getElementById('prompt-title');
        const messageEl = document.getElementById('prompt-message');
        const input = document.getElementById('prompt-input');
        const cancelBtn = document.getElementById('prompt-cancel');
        const okBtn = document.getElementById('prompt-ok');
        const prevWinH = window.innerHeight;

        titleEl.textContent = title;
        messageEl.textContent = message;
        input.type = options.password === false ? 'text' : 'password';
        input.value = defaultValue || '';
        overlay.classList.add('show');
        const ro = resizeModalWindow(overlay, prevWinH);
        input.focus();

        function cleanup() {
            overlay.classList.remove('show');
            if (ro) ro.disconnect();
            try {
                if (window.pywebview && window.pywebview.api) {
                    window.pywebview.api.resize(520, prevWinH);
                }
            } catch (e) {}
            cancelBtn.removeEventListener('click', onCancel);
            okBtn.removeEventListener('click', onOk);
            overlay.removeEventListener('click', onOverlay);
            input.removeEventListener('keydown', onKeydown);
            document.removeEventListener('keydown', onEsc);
        }
        function onCancel() { cleanup(); resolve(null); }
        function onOk() { const v = input.value; cleanup(); resolve(v); }
        function onOverlay(e) { if (e.target === overlay) onCancel(); }
        function onKeydown(e) {
            if (e.key === 'Enter') { e.preventDefault(); onOk(); }
        }
        function onEsc(e) {
            if (e.key === 'Escape') { e.preventDefault(); onCancel(); }
        }
        cancelBtn.addEventListener('click', onCancel);
        okBtn.addEventListener('click', onOk);
        overlay.addEventListener('click', onOverlay);
        input.addEventListener('keydown', onKeydown);
        document.addEventListener('keydown', onEsc);
    });
}

let _themeMode = 'light';
const _themeMedia = (typeof window !== 'undefined' && typeof window.matchMedia === 'function')
    ? window.matchMedia('(prefers-color-scheme: dark)')
    : null;

function normalizeThemeMode(theme) {
    return theme === 'system' || theme === 'dark' ? theme : 'light';
}

export function resolveTheme(theme) {
    const mode = normalizeThemeMode(theme);
    if (mode === 'system') return _themeMedia && _themeMedia.matches ? 'dark' : 'light';
    return mode;
}

let _lastAppliedTheme = null;

export function applyTheme(theme) {
    _themeMode = normalizeThemeMode(theme);
    const value = resolveTheme(_themeMode);
    const root = document.documentElement;
    const changed = _lastAppliedTheme !== null && _lastAppliedTheme !== value;
    if (changed) {
        root.classList.add('theme-transitioning');
        if (_themeTimer) clearTimeout(_themeTimer);
        _themeTimer = setTimeout(() => {
            root.classList.remove('theme-transitioning');
            _themeTimer = null;
        }, 300);
    }
    _lastAppliedTheme = value;
    root.dataset.theme = value;
    root.setAttribute('data-theme', value);
}

function onSystemThemeChange() {
    if (_themeMode === 'system') applyTheme('system');
}

if (_themeMedia) {
    if (typeof _themeMedia.addEventListener === 'function') {
        _themeMedia.addEventListener('change', onSystemThemeChange);
    } else if (typeof _themeMedia.addListener === 'function') {
        _themeMedia.addListener(onSystemThemeChange);
    }
}

export function applyAppearance(settings) {
    if (!settings) return;
    applyTheme(settings.theme);
    const family = settings.font_family || DEFAULT_FONT_STACK;
    document.documentElement.style.setProperty('--font-sans', family);
    const size = Number(settings.font_size) || 14;
    document.documentElement.style.setProperty('--font-size-base', size + 'px');
    document.body.style.fontSize = size + 'px';
}

if (typeof window !== 'undefined') {
    window.__applyTheme = applyTheme;
}
