/**
 * Qingxin Translator - Layout sync (U5: ResizeObserver based window sizing)
 */

import { state, elements } from './state.js';
import { PAGE_SIZES } from './constants.js';

export function resizeWindow(width, height) {
    try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.resize) {
            window.pywebview.api.resize(Math.round(width), Math.round(height));
        }
    } catch (e) {}
}

export function syncTranslateWindow() {
    if (state.currentPage !== 'translate') return;
    const TITLE_BAR = 48;
    const PADDING = 16;
    const GAP = 12;
    let height = TITLE_BAR + PADDING * 2;

    const onboarding = elements.onboardingCard;
    if (onboarding && !onboarding.classList.contains('hidden')) {
        height += onboarding.offsetHeight + 10;
    }
    const updateBar = document.getElementById('update-bar');
    if (updateBar && !updateBar.classList.contains('hidden')) {
        height += updateBar.offsetHeight + 8;
    }
    const langBar = document.querySelector('.lang-bar');
    if (langBar) {
        height += langBar.offsetHeight + 8;
    }
    const inputArea = document.querySelector('.input-area');
    if (inputArea) {
        height += inputArea.offsetHeight;
    }
    if (elements.outputArea && elements.outputArea.classList.contains('visible')) {
        height += GAP + elements.outputArea.offsetHeight;
    }
    resizeWindow(520, Math.max(220, Math.min(height, 640)));
}

let _syncScheduled = false;
function scheduleSync() {
    if (_syncScheduled) return;
    _syncScheduled = true;
    requestAnimationFrame(() => {
        _syncScheduled = false;
        syncTranslateWindow();
    });
}

export function syncActivePage() {
    if (state.currentPage === 'translate') {
        syncTranslateWindow();
    } else {
        const size = PAGE_SIZES[state.currentPage] || PAGE_SIZES.translate;
        resizeWindow(size.width, size.height);
    }
}

let _observer = null;
export function setupLayoutObservers() {
    if (typeof ResizeObserver !== 'function') {
        window.addEventListener('resize', scheduleSync);
        return;
    }
    _observer = new ResizeObserver(() => scheduleSync());
    const targets = [
        elements.onboardingCard,
        document.getElementById('update-bar'),
        document.querySelector('.lang-bar'),
        document.querySelector('.input-area'),
        elements.sourceText,
        elements.outputArea,
        elements.translatedText,
        elements.translationModeWrap,
    ].filter(Boolean);
    targets.forEach((el) => _observer.observe(el));

    // Class changes (output-area visible) do not always change border-box size;
    // observe the output area's mutation through a small observer.
    if (typeof MutationObserver === 'function' && elements.outputArea) {
        const mo = new MutationObserver(scheduleSync);
        mo.observe(elements.outputArea, { attributes: true, attributeFilter: ['class', 'style'] });
    }
    if (typeof MutationObserver === 'function' && elements.translatedText) {
        const mo2 = new MutationObserver(scheduleSync);
        mo2.observe(elements.translatedText, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['class'] });
    }
    scheduleSync();
}
