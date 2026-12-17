/* Qingxin Translator - Selection bubble window (I5/U1/U2/U4) */
(function () {
    let _sourceExpanded = false;
    let _hasSource = false;
    let _pinned = false;
    let _speaking = false;
    let _speechSeq = 0;
    let _lastTranslation = '';
    let _isError = false;
    let _lastContentKey = null;

    function api() {
        return (window.pywebview && window.pywebview.api) ? window.pywebview.api : null;
    }

    function loadTheme() {
        const a = api();
        if (!a) return;
        try {
            a.get_settings().then(function (s) {
                if (s && window.__applyTheme) window.__applyTheme(s.theme);
            }).catch(function () {});
        } catch (e) {}
    }

    function el(id) { return document.getElementById(id); }

    function updateToggleLabel() {
        const toggleEl = el('bubble-source-toggle');
        toggleEl.textContent = _sourceExpanded ? '收起原文' : '展开原文';
        toggleEl.setAttribute('aria-expanded', String(_sourceExpanded));
    }

    function updatePinUI() {
        const btn = el('bubble-pin');
        btn.classList.toggle('active', _pinned);
        btn.setAttribute('aria-pressed', String(_pinned));
        btn.title = _pinned ? '取消钉住' : '钉住气泡';
        btn.setAttribute('aria-label', btn.title);
    }

    function updateSpeakUI() {
        const btn = el('bubble-speak');
        btn.classList.toggle('speaking', _speaking);
        btn.setAttribute('aria-pressed', String(_speaking));
        btn.title = _speaking ? '停止朗读' : '朗读译文';
        btn.setAttribute('aria-label', btn.title);
    }

    function setSpeaking(value, notify) {
        const changed = _speaking !== !!value;
        _speaking = !!value;
        updateSpeakUI();
        if (changed && notify) {
            const a = api();
            if (a && a.bubble_set_speaking) {
                try { a.bubble_set_speaking(_speaking).catch(function () {}); } catch (e) {}
            }
        }
    }

    function stopSpeech(notify) {
        const wasSpeaking = _speaking;
        _speechSeq += 1;
        try {
            if ('speechSynthesis' in window) window.speechSynthesis.cancel();
        } catch (e) {}
        _speaking = false;
        updateSpeakUI();
        if (wasSpeaking && notify) {
            const a = api();
            if (a && a.bubble_set_speaking) {
                try { a.bubble_set_speaking(false).catch(function () {}); } catch (e) {}
            }
        }
    }

    function fitBubbleHeight() {
        const a = api();
        if (!a || !a.resize_bubble) return;
        try {
            const bubble = el('bubble');
            const translation = el('bubble-translation');
            const sourceEl = el('bubble-source');
            const bubbleStyle = window.getComputedStyle(bubble);
            const transStyle = window.getComputedStyle(translation);
            const sourceStyle = window.getComputedStyle(sourceEl);
            const padX = (parseFloat(bubbleStyle.paddingLeft) || 0) + (parseFloat(bubbleStyle.paddingRight) || 0);
            const borderX = (parseFloat(bubbleStyle.borderLeftWidth) || 0) + (parseFloat(bubbleStyle.borderRightWidth) || 0);
            const sourceInset = 11;

            const canvas = document.createElement('canvas');
            const ctx = canvas.getContext('2d');
            ctx.font = transStyle.fontStyle + ' ' + transStyle.fontWeight + ' ' + transStyle.fontSize + ' ' + transStyle.fontFamily;
            const transW = ctx.measureText(translation.textContent || '').width;
            ctx.font = sourceStyle.fontStyle + ' ' + sourceStyle.fontWeight + ' ' + sourceStyle.fontSize + ' ' + sourceStyle.fontFamily;
            const sourceW = _hasSource ? ctx.measureText(sourceEl.textContent || '').width + sourceInset : 0;
            const naturalW = Math.max(transW, sourceW) + padX + borderX + 2;
            const width = Math.max(156, Math.min(380, Math.ceil(naturalW)));
            const contentWidth = Math.max(80, width - padX - borderX);

            bubble.style.width = width + 'px';
            translation.style.width = contentWidth + 'px';
            sourceEl.style.width = Math.max(40, contentWidth - sourceInset) + 'px';

            if (_hasSource) {
                const wasExpanded = _sourceExpanded;
                sourceEl.classList.add('expanded');
                const fullH = sourceEl.scrollHeight;
                sourceEl.classList.toggle('expanded', wasExpanded);
                el('bubble-source-wrap').classList.toggle('has-more', fullH > 41);
            } else {
                el('bubble-source-wrap').classList.remove('has-more');
            }
            updateToggleLabel();

            bubble.style.height = 'auto';
            const height = Math.max(64, Math.min(420, Math.ceil(bubble.offsetHeight)));
            a.resize_bubble(width, height);
        } catch (e) {}
    }

    window.__setBubbleContent = function (sourceText, translation) {
        const key = String(sourceText || '') + '\u0000' + String(translation || '');
        if (key === _lastContentKey) {
            fitBubbleHeight();
            return;
        }
        _lastContentKey = key;
        stopSpeech(true);

        _isError = false;
        _lastTranslation = translation || '';
        const sourceEl = el('bubble-source');
        const transEl = el('bubble-translation');
        const divider = el('bubble-divider');
        const wrap = el('bubble-source-wrap');
        _hasSource = !!(sourceText && String(sourceText).trim());
        wrap.classList.toggle('has-source', _hasSource);
        if (_hasSource) {
            sourceEl.textContent = sourceText;
            transEl.textContent = translation || '';
            transEl.className = '';
            divider.classList.add('show');
        } else {
            sourceEl.textContent = '';
            transEl.textContent = translation || '';
            transEl.className = '';
            wrap.classList.remove('has-more');
            divider.classList.remove('show');
        }
        _sourceExpanded = false;
        sourceEl.classList.remove('expanded');
        _pinned = false;
        updatePinUI();
        el('bubble-copy').style.display = '';
        el('bubble-speak').style.display = '';
        el('bubble-retry').style.display = '';
        el('bubble-pin').style.display = '';
        updateToggleLabel();
        fitBubbleHeight();
    };

    window.__setBubbleError = function (message) {
        stopSpeech(true);
        _isError = true;
        _lastTranslation = '';
        _lastContentKey = '\u0000error:' + String(message || '');
        const sourceEl = el('bubble-source');
        const transEl = el('bubble-translation');
        const wrap = el('bubble-source-wrap');
        sourceEl.textContent = '';
        wrap.classList.remove('has-source', 'has-more');
        el('bubble-divider').classList.remove('show');
        transEl.textContent = message || '翻译失败';
        transEl.className = 'bubble-error';
        _hasSource = false;
        _sourceExpanded = false;
        _pinned = false;
        updatePinUI();
        el('bubble-copy').style.display = 'none';
        el('bubble-speak').style.display = 'none';
        el('bubble-retry').style.display = '';
        el('bubble-pin').style.display = '';
        fitBubbleHeight();
    };

    window.__stopBubbleSpeech = function () {
        stopSpeech(false);
    };

    window.__onBubbleHidden = function () {
        stopSpeech(false);
        _pinned = false;
        updatePinUI();
        _sourceExpanded = false;
        el('bubble-source').classList.remove('expanded');
        updateToggleLabel();
    };

    el('bubble-source-wrap').addEventListener('click', function () {
        if (!_hasSource) return;
        const wrap = el('bubble-source-wrap');
        if (!wrap.classList.contains('has-more')) return;
        _sourceExpanded = !_sourceExpanded;
        el('bubble-source').classList.toggle('expanded', _sourceExpanded);
        updateToggleLabel();
        fitBubbleHeight();
    });

    el('bubble-copy').addEventListener('click', function () {
        if (!_lastTranslation) return;
        const a = api();
        const btn = el('bubble-copy');
        const done = function () {
            btn.classList.add('copied');
            btn.title = '已复制';
            btn.setAttribute('aria-label', '已复制');
            clearTimeout(btn._copyTimer);
            btn._copyTimer = setTimeout(function () {
                btn.classList.remove('copied');
                btn.title = '复制译文';
                btn.setAttribute('aria-label', '复制译文');
            }, 1200);
        };
        if (a && a.copy_text) {
            a.copy_text(_lastTranslation).then(function (r) {
                if (!r || r.success !== false) done();
            }).catch(function () {});
        }
    });

    el('bubble-speak').addEventListener('click', function () {
        if (!_lastTranslation) return;
        if (!('speechSynthesis' in window)) return;
        if (_speaking) {
            stopSpeech(true);
            return;
        }
        try {
            window.speechSynthesis.cancel();
            const token = ++_speechSeq;
            const utterance = new SpeechSynthesisUtterance(_lastTranslation);
            utterance.lang = /[一-鿿]/.test(_lastTranslation) ? 'zh-CN' : 'en-US';
            utterance.onend = function () {
                if (token === _speechSeq) setSpeaking(false, true);
            };
            utterance.onerror = function () {
                if (token === _speechSeq) setSpeaking(false, true);
            };
            setSpeaking(true, true);
            window.speechSynthesis.speak(utterance);
        } catch (e) {
            setSpeaking(false, true);
        }
    });

    el('bubble-retry').addEventListener('click', function () {
        const a = api();
        if (!a || !a.retry_bubble) return;
        stopSpeech(true);
        el('bubble-retry').disabled = true;
        a.retry_bubble().then(function () {
            el('bubble-retry').disabled = false;
        }).catch(function () { el('bubble-retry').disabled = false; });
    });

    el('bubble-pin').addEventListener('click', function () {
        _pinned = !_pinned;
        updatePinUI();
        const a = api();
        if (a && a.bubble_set_pinned) a.bubble_set_pinned(_pinned);
    });

    document.addEventListener('contextmenu', function (e) {
        e.preventDefault();
        stopSpeech(false);
        const a = api();
        try {
            if (a) a.hide_bubble();
        } catch (err) {}
    });

    document.addEventListener('mouseenter', function () {
        const a = api();
        try {
            if (a) a.bubble_interacting(true);
        } catch (e) {}
    });
    document.addEventListener('mouseleave', function () {
        const a = api();
        try {
            if (a) a.bubble_interacting(false);
        } catch (e) {}
    });

    window.addEventListener('beforeunload', function () {
        stopSpeech(false);
    });

    window.addEventListener('pywebviewready', loadTheme);
    window.addEventListener('DOMContentLoaded', function () {
        loadTheme();
        updatePinUI();
        updateSpeakUI();
        updateToggleLabel();
        fitBubbleHeight();
    });
    if (document.readyState !== 'loading') {
        loadTheme();
        updatePinUI();
        updateSpeakUI();
        updateToggleLabel();
        fitBubbleHeight();
    }
})();
