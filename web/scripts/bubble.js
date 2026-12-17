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
    let _dragging = false;
    let _dragPointerId = null;
    let _dragMoveBusy = false;
    let _dragMoveQueued = false;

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

    function replayIn(node) {
        if (!node) return;
        node.style.animation = 'none';
        void node.offsetWidth;
        node.style.animation = '';
    }

    function prefersReducedMotion() {
        try {
            return window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        } catch (e) {
            return false;
        }
    }

    window.__playBubbleIn = function () {
        replayIn(el('bubble'));
    };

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
        const bubble = el('bubble');
        if (bubble) bubble.classList.toggle('pinned', _pinned);
    }

    function setRetryBusy(busy) {
        const btn = el('bubble-retry');
        if (!btn) return;
        btn.disabled = !!busy;
        btn.classList.toggle('retrying', !!busy);
        btn.setAttribute('aria-busy', busy ? 'true' : 'false');
        btn.title = busy ? '重新翻译中…' : '重试翻译';
        btn.setAttribute('aria-label', btn.title);
        const bubble = el('bubble');
        if (bubble) bubble.setAttribute('aria-busy', busy ? 'true' : 'false');
    }

    function resetDragFlags() {
        _dragging = false;
        _dragPointerId = null;
        _dragMoveQueued = false;
        document.body.classList.remove('dragging-bubble');
    }

    function requestBubbleDragMove() {
        const a = api();
        if (!a || !a.bubble_drag_move) return;
        if (_dragMoveBusy) {
            _dragMoveQueued = true;
            return;
        }
        _dragMoveBusy = true;
        let req;
        try {
            req = a.bubble_drag_move();
        } catch (e) {
            _dragMoveBusy = false;
            return;
        }
        Promise.resolve(req).catch(function () {}).then(function () {
            _dragMoveBusy = false;
            if (_dragMoveQueued && _dragging) {
                _dragMoveQueued = false;
                requestBubbleDragMove();
            }
        });
    }

    function finishBubbleDrag() {
        if (!_dragging) return;
        const pointerId = _dragPointerId;
        const bubble = el('bubble');
        resetDragFlags();
        if (bubble && bubble.releasePointerCapture && pointerId !== null) {
            try { bubble.releasePointerCapture(pointerId); } catch (e) {}
        }
        const a = api();
        if (a && a.bubble_drag_end) {
            try {
                const req = a.bubble_drag_end();
                if (req && req.catch) req.catch(function () {});
            } catch (e) {}
        }
    }

    function startBubbleDrag(e) {
        if (!_pinned || _dragging) return;
        if (e.button !== undefined && e.button !== 0) return;
        const a = api();
        if (!a || !a.bubble_drag_start) return;
        if (e.preventDefault) e.preventDefault();
        if (e.stopPropagation) e.stopPropagation();
        _dragging = true;
        _dragPointerId = e.pointerId === undefined ? null : e.pointerId;
        document.body.classList.add('dragging-bubble');
        const bubble = el('bubble');
        if (bubble && bubble.setPointerCapture && e.pointerId !== undefined) {
            try { bubble.setPointerCapture(e.pointerId); } catch (e) {}
        }
        try {
            const req = a.bubble_drag_start();
            if (req && req.then) {
                req.then(function (r) {
                    if (r && r.success === false) finishBubbleDrag();
                }).catch(function () { finishBubbleDrag(); });
            } else if (req && req.success === false) {
                finishBubbleDrag();
            }
        } catch (e) {
            finishBubbleDrag();
        }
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
            const minWidth = _pinned ? 176 : 156;
            const width = Math.max(minWidth, Math.min(380, Math.ceil(naturalW)));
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
        resetDragFlags();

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
        setRetryBusy(false);
        el('bubble-copy').style.display = '';
        el('bubble-speak').style.display = '';
        el('bubble-retry').style.display = '';
        el('bubble-pin').style.display = '';
        updateToggleLabel();
        fitBubbleHeight();
    };

    window.__setBubbleError = function (message) {
        stopSpeech(true);
        resetDragFlags();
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
        setRetryBusy(false);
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
        resetDragFlags();
        _pinned = false;
        updatePinUI();
        setRetryBusy(false);
        _sourceExpanded = false;
        el('bubble-source').classList.remove('expanded');
        updateToggleLabel();
    };

    el('bubble-source-wrap').addEventListener('click', function () {
        if (!_hasSource) return;
        const wrap = el('bubble-source-wrap');
        if (!wrap.classList.contains('has-more')) return;
        _sourceExpanded = !_sourceExpanded;
        const sourceEl = el('bubble-source');
        sourceEl.classList.toggle('expanded', _sourceExpanded);
        if (!prefersReducedMotion() && typeof sourceEl.animate === 'function') {
            sourceEl.animate(
                [{ opacity: 0.35, transform: 'translateY(-4px)' },
                 { opacity: 1, transform: 'translateY(0)' }],
                { duration: 200, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' }
            );
        }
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
        setRetryBusy(true);
        a.retry_bubble().then(function () {
            setRetryBusy(false);
        }).catch(function () { setRetryBusy(false); });
    });

    el('bubble-pin').addEventListener('click', function () {
        _pinned = !_pinned;
        updatePinUI();
        fitBubbleHeight();
        if (!_pinned) finishBubbleDrag();
        const a = api();
        if (a && a.bubble_set_pinned) a.bubble_set_pinned(_pinned);
    });

    (function initBubbleDrag() {
        const bubbleEl = el('bubble');
        const dragHandle = el('bubble-drag-handle');
        if (!bubbleEl) return;
        if (dragHandle) {
            dragHandle.addEventListener('pointerdown', function (e) {
                if (!_pinned) return;
                startBubbleDrag(e);
            });
        }
        bubbleEl.addEventListener('pointerdown', function (e) {
            if (!_pinned || _dragging) return;
            if (e.button !== undefined && e.button !== 0) return;
            const target = e.target;
            if (target && target.closest) {
                if (target.closest('button, a, input, textarea, select')) return;
                if (target.closest('#bubble-source-wrap, #bubble-translation, #bubble-drag-handle')) return;
            }
            startBubbleDrag(e);
        });
        document.addEventListener('pointermove', function (e) {
            if (!_dragging) return;
            if (_dragPointerId !== null && e.pointerId !== undefined && e.pointerId !== _dragPointerId) return;
            if (e.preventDefault) e.preventDefault();
            requestBubbleDragMove();
        }, { passive: false });
        document.addEventListener('pointerup', function (e) {
            if (_dragging) finishBubbleDrag();
        });
        document.addEventListener('pointercancel', function (e) {
            if (_dragging) finishBubbleDrag();
        });
    })();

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
    document.addEventListener('visibilitychange', function () {
        if (!document.hidden) window.__playBubbleIn();
    });
    if (document.readyState !== 'loading') {
        loadTheme();
        updatePinUI();
        updateSpeakUI();
        updateToggleLabel();
        fitBubbleHeight();
    }
})();
