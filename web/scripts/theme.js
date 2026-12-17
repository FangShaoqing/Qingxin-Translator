/* Qingxin Translator - Shared theme resolver for auxiliary windows */
(function () {
    let mode = 'light';
    const media = (typeof window !== 'undefined' && typeof window.matchMedia === 'function')
        ? window.matchMedia('(prefers-color-scheme: dark)')
        : null;

    function normalize(value) {
        return value === 'system' || value === 'dark' ? value : 'light';
    }

    function resolve(value) {
        const m = normalize(value);
        if (m === 'system') return media && media.matches ? 'dark' : 'light';
        return m;
    }

    function applyTheme(value) {
        mode = normalize(value);
        const resolved = resolve(mode);
        document.documentElement.dataset.theme = resolved;
        document.documentElement.setAttribute('data-theme', resolved);
    }

    window.__applyTheme = applyTheme;
    window.__qxResolveTheme = resolve;

    if (media) {
        const onChange = function () {
            if (mode === 'system') applyTheme('system');
        };
        if (typeof media.addEventListener === 'function') media.addEventListener('change', onChange);
        else if (typeof media.addListener === 'function') media.addListener(onChange);
    }
})();
