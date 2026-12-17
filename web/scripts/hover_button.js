/* Qingxin Translator - Selection hover button window (U1/U4) */
(function () {
    let _lastClickTs = 0;

    function loadTheme() {
        if (!window.pywebview || !window.pywebview.api) return;
        try {
            window.pywebview.api.get_settings().then(function (s) {
                if (s && window.__applyTheme) window.__applyTheme(s.theme);
            }).catch(function () {});
        } catch (e) {}
    }

    const btn = document.getElementById('hover-btn');

    function replayIn(node) {
        if (!node) return;
        node.style.animation = 'none';
        void node.offsetWidth;
        node.style.animation = '';
    }

    window.__playHoverBtnIn = function () {
        replayIn(btn);
    };

    btn.addEventListener('mousedown', function (e) {
        e.preventDefault();
        e.stopPropagation();
    });
    document.addEventListener('mouseup', function () {
        const now = Date.now();
        if (now - _lastClickTs < 300) return;
        _lastClickTs = now;
        try {
            if (window.pywebview && window.pywebview.api) window.pywebview.api.hover_btn_clicked();
        } catch (err) {}
    });

    window.__fitHoverBtn = function () {
        try {
            if (window.pywebview && window.pywebview.api && window.pywebview.api.resize_hover_btn) {
                window.pywebview.api.resize_hover_btn(56, 28);
            }
        } catch (e) {}
    };

    window.addEventListener('pywebviewready', function () {
        loadTheme();
        window.__fitHoverBtn();
    });
    window.addEventListener('DOMContentLoaded', function () {
        loadTheme();
        window.__fitHoverBtn();
    });
    if (document.readyState !== 'loading') {
        loadTheme();
        window.__fitHoverBtn();
    }
})();
