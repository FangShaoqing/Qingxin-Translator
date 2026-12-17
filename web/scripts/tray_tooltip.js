/* Qingxin Translator - Tray tooltip window (U1/U4) */
(function () {
    function loadTheme() {
        if (!window.pywebview || !window.pywebview.api) return;
        try {
            window.pywebview.api.get_settings().then(function (s) {
                if (s && window.__applyTheme) window.__applyTheme(s.theme);
            }).catch(function () {});
        } catch (e) {}
    }

    function fitTooltip() {
        try {
            if (!window.pywebview || !window.pywebview.api) return;
            const text = document.getElementById('tooltip-text');
            const style = window.getComputedStyle(text);
            const canvas = document.createElement('canvas');
            const ctx = canvas.getContext('2d');
            ctx.font = style.font;
            const textWidth = ctx.measureText(text.textContent).width;
            const width = Math.max(72, Math.ceil(textWidth) + 27);
            window.pywebview.api.resize_tray_tooltip(width, 28);
        } catch (e) {}
    }

    function replayIn(node) {
        if (!node) return;
        node.style.animation = 'none';
        void node.offsetWidth;
        node.style.animation = '';
    }

    window.__playTooltipIn = function () {
        replayIn(document.querySelector('.tooltip'));
    };

    window.__setTooltip = function (text) {
        const el = document.getElementById('tooltip-text');
        if (text) el.textContent = text;
        fitTooltip();
    };

    document.addEventListener('mousedown', function (e) {
        e.preventDefault();
        try {
            if (window.pywebview && window.pywebview.api) window.pywebview.api.hide_tray_tooltip();
        } catch (err) {}
    });
    ['click', 'contextmenu', 'dblclick'].forEach(function (evt) {
        document.addEventListener(evt, function (e) { e.preventDefault(); });
    });

    window.addEventListener('pywebviewready', loadTheme);
    window.addEventListener('DOMContentLoaded', function () { loadTheme(); fitTooltip(); });
    if (document.readyState !== 'loading') { loadTheme(); fitTooltip(); }
})();
