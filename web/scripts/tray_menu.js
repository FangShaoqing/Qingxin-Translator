/* Qingxin Translator - Tray menu window (U1/U2/P2) */
(function () {
    let _state = { clipboard_paused: false };

    function loadTheme() {
        if (!window.pywebview || !window.pywebview.api) return;
        try {
            window.pywebview.api.get_settings().then(function (s) {
                if (s && window.__applyTheme) window.__applyTheme(s.theme);
            }).catch(function () {});
        } catch (e) {}
    }

    window.__fitTrayMenu = function () {
        try {
            if (!window.pywebview || !window.pywebview.api) return;
            const menu = document.getElementById('tray-menu');
            const w = Math.ceil(menu.scrollWidth) + 2;
            const h = Math.ceil(menu.scrollHeight) + 2;
            window.pywebview.api.resize_tray_menu(w, h);
        } catch (e) {}
    };

    function replayIn(node) {
        if (!node) return;
        node.style.animation = 'none';
        void node.offsetWidth;
        node.style.animation = '';
    }

    window.__playTrayMenuIn = function () {
        replayIn(document.getElementById('tray-menu'));
    };

    window.__showTrayMenu = async function () {
        try {
            if (!window.pywebview || !window.pywebview.api) return;
            const state = await window.pywebview.api.tray_get_state();
            if (state) {
                _state = state;
                document.getElementById('tray-mode-bubble').classList.toggle('checked', state.display_mode !== 'window');
                document.getElementById('tray-mode-window').classList.toggle('checked', state.display_mode === 'window');
                document.getElementById('tray-check-on-top').classList.toggle('checked', !!state.on_top);
                document.getElementById('tray-check-startup').classList.toggle('checked', !!state.startup);
                const paused = !!state.clipboard_paused;
                const label = document.getElementById('tray-clipboard-label');
                if (label) label.textContent = paused ? '恢复剪贴板翻译' : '暂停剪贴板翻译';
                const item = document.querySelector('[data-action="clipboard-pause"]');
                if (item) item.style.opacity = state.clipboard_enabled ? '1' : '0.5';
            }
            window.__fitTrayMenu();
            window.__playTrayMenuIn();
        } catch (e) {}
    };

    function runAction(action) {
        if (!window.pywebview || !window.pywebview.api) return;
        const api = window.pywebview.api;
        switch (action) {
            case 'show': api.show_window_from_tray(); break;
            case 'hide': api.tray_hide_window(); break;
            case 'mode-bubble': api.save_settings({ selection_display_mode: 'bubble' }); break;
            case 'mode-window': api.save_settings({ selection_display_mode: 'window' }); break;
            case 'on-top': api.tray_toggle_on_top(); break;
            case 'startup': api.tray_toggle_startup(); break;
            case 'clipboard-pause': api.set_clipboard_monitor_paused(!_state.clipboard_paused); break;
            case 'clear-history': api.clear_history(); break;
            case 'quit': api.tray_quit(); break;
        }
        try { api.hide_tray_menu(); } catch (err) {}
    }

    document.getElementById('tray-menu').addEventListener('click', function (e) {
        const item = e.target.closest('[data-action]');
        if (!item) return;
        runAction(item.dataset.action);
    });
    document.getElementById('tray-menu').addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ') {
            const item = e.target.closest('[data-action]');
            if (item) { e.preventDefault(); runAction(item.dataset.action); }
        }
    });

    window.addEventListener('blur', function () {
        try {
            if (window.pywebview && window.pywebview.api) window.pywebview.api.hide_tray_menu();
        } catch (e) {}
    });
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') {
            try {
                if (window.pywebview && window.pywebview.api) window.pywebview.api.hide_tray_menu();
            } catch (err) {}
        }
    });

    window.addEventListener('pywebviewready', loadTheme);
    window.addEventListener('DOMContentLoaded', function () { loadTheme(); window.__fitTrayMenu(); });
    if (document.readyState !== 'loading') { loadTheme(); window.__fitTrayMenu(); }
})();
