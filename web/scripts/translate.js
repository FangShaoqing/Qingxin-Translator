/**
 * Qingxin Translator - Translation page (I1/I2/I3/I5/F5/U5)
 */

import { state, elements } from './state.js';
import { callApi, copyText } from './api.js';
import { showToast } from './ui.js';
import { LANGUAGES, TRANSLATE_MODES, SPEECH_LANG } from './constants.js';
import { syncTranslateWindow } from './layout.js';
import { saveSettings, focusModelConfig } from './settings.js';

let _currentTranslateMode = 'literal';
let _lastTargetLang = 'zh';
let _debounceTimer = null;

function populateLanguageSelects() {
    if (!elements.sourceLang || !elements.targetLang) return;
    elements.sourceLang.textContent = '';
    elements.targetLang.textContent = '';
    LANGUAGES.forEach(({ code, label }) => {
        const opt = document.createElement('option');
        opt.value = code;
        opt.textContent = label;
        elements.sourceLang.appendChild(opt);
        if (code !== 'auto') {
            const opt2 = document.createElement('option');
            opt2.value = code;
            opt2.textContent = label;
            elements.targetLang.appendChild(opt2);
        }
    });
}

export function setLanguageSelects(sourceLang, targetLang) {
    if (elements.sourceLang) elements.sourceLang.value = sourceLang || 'auto';
    if (elements.targetLang) {
        const tgt = targetLang && targetLang !== 'auto' ? targetLang : 'zh';
        elements.targetLang.value = LANGUAGES.some((l) => l.code === tgt && tgt !== 'auto') ? tgt : 'zh';
    }
}

export function updateTranslateModeHighlight(mode) {
    if (mode && TRANSLATE_MODES[mode]) _currentTranslateMode = mode;
    const pills = document.querySelectorAll('.translation-mode-pill');
    const slider = document.getElementById('translation-mode-slider');
    pills.forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.mode === _currentTranslateMode);
    });
    if (slider) {
        const activeBtn = document.querySelector('.translation-mode-pill.active');
        const wrap = document.getElementById('translation-mode-wrap');
        if (activeBtn && wrap) {
            const btnRect = activeBtn.getBoundingClientRect();
            const wrapRect = wrap.getBoundingClientRect();
            if (btnRect.width > 0 && wrapRect.width > 0) {
                slider.style.left = (btnRect.left - wrapRect.left - wrap.clientLeft + wrap.scrollLeft) + 'px';
                slider.style.width = btnRect.width + 'px';
            }
        }
    }
}

async function selectTranslateMode(mode) {
    if (!TRANSLATE_MODES[mode] || mode === _currentTranslateMode) return;
    _currentTranslateMode = mode;
    updateTranslateModeHighlight();
    await saveSettings({ translate_mode: mode }, false);
    if (state.isTranslating) await cancelActiveTranslation();
    const text = elements.sourceText.value;
    if (text && text.trim()) translate(text);
}

function getProviderDisplayName(pid) {
    const provider = (state.providers || []).find((p) => p.id === pid);
    if (provider) return provider.name;
    if (pid === 'custom') return '自定义';
    return pid || '未知供应商';
}

export function refreshTranslateModelPicker() {
    const select = elements.translateModelSelect;
    if (!select) return;
    const wrapper = elements.translateModelPicker || select.closest('.model-picker');
    const configs = (state.providerConfigs && typeof state.providerConfigs === 'object')
        ? state.providerConfigs : {};
    const order = (state.providers || []).map((p) => p.id);
    Object.keys(configs).forEach((pid) => {
        if (!order.includes(pid)) order.push(pid);
    });
    const settings = state.settings || {};
    const activePid = settings.provider_id || 'deepseek';
    const activeModel = settings.api_model || '';
    select.textContent = '';
    let optionCount = 0;
    let activeValue = '';

    order.forEach((pid) => {
        const cfg = configs[pid];
        if (!cfg || !cfg.has_api_key) return;
        const models = [];
        const seen = new Set();
        const addModel = (raw) => {
            const m = typeof raw === 'string' ? raw.trim() : '';
            if (m && !seen.has(m)) {
                seen.add(m);
                models.push(m);
            }
        };
        (Array.isArray(cfg.models) ? cfg.models : []).forEach(addModel);
        addModel(cfg.api_model);
        if (!models.length) return;
        const name = getProviderDisplayName(pid);
        const group = document.createElement('optgroup');
        group.label = name;
        models.forEach((model) => {
            const option = document.createElement('option');
            option.value = `${pid}::${model}`;
            option.textContent = model;
            group.appendChild(option);
            optionCount += 1;
            if (pid === activePid && model === activeModel) activeValue = option.value;
        });
        select.appendChild(group);
    });

    // Legacy fallback (settings without provider_configs projection)
    if (!optionCount && activePid && activeModel && state.hasApiKey) {
        const option = document.createElement('option');
        option.value = `${activePid}::${activeModel}`;
        option.textContent = activeModel;
        select.appendChild(option);
        optionCount += 1;
        activeValue = option.value;
    }

    if (!optionCount) {
        const placeholder = document.createElement('option');
        placeholder.value = '';
        placeholder.textContent = '未配置模型';
        placeholder.disabled = true;
        placeholder.selected = true;
        select.appendChild(placeholder);
        select.disabled = true;
        select.title = '请先在 设置 → 翻译引擎 配置模型供应商';
        if (wrapper) wrapper.title = select.title;
        return;
    }

    select.disabled = false;
    if (!activeValue) {
        const placeholder = document.createElement('option');
        placeholder.value = '';
        placeholder.textContent = '选择模型';
        placeholder.disabled = true;
        placeholder.selected = true;
        select.insertBefore(placeholder, select.firstChild);
        select.value = '';
    } else {
        select.value = activeValue;
    }
    const activeLabel = activeValue
        ? `${getProviderDisplayName(activePid)} · ${activeModel}`
        : '选择翻译模型';
    select.title = `翻译模型：${activeLabel}`;
    if (wrapper) wrapper.title = `翻译模型：${activeLabel}`;
}

async function onTranslateModelChange() {
    const select = elements.translateModelSelect;
    const raw = select ? select.value : '';
    const sep = raw.indexOf('::');
    if (sep <= 0) return;
    const pid = raw.slice(0, sep);
    const model = raw.slice(sep + 2);
    if (!pid || !model) return;
    select.disabled = true;
    let result;
    try {
        result = await callApi('select_model', pid, model);
    } finally {
        if (elements.translateModelSelect) elements.translateModelSelect.disabled = false;
    }
    if (!result || !result.success) {
        showToast((result && result.error) || '切换模型失败', 'error');
        refreshTranslateModelPicker();
        return;
    }
    if (result.settings) {
        state.settings = result.settings;
        state.providerConfigs = (result.settings.provider_configs && typeof result.settings.provider_configs === 'object')
            ? result.settings.provider_configs : state.providerConfigs;
        state.hasApiKey = !!result.settings.has_api_key;
    } else if (state.settings) {
        state.settings.provider_id = pid;
        state.settings.api_model = model;
    }
    updateOnboardingFromSettings(state.settings);
    refreshTranslateModelPicker();
    if (state.isTranslating) await cancelActiveTranslation();
    const providerName = result.provider_name || getProviderDisplayName(pid);
    showToast(`已切换为 ${providerName} · ${model}`, 'success', 2200);
}

function _finishUI() {
    state.isTranslating = false;
    if (elements.stopTranslation) {
        elements.stopTranslation.classList.add('hidden');
        elements.stopTranslation.disabled = false;
    }
}

function _showError(message, code) {
    if (elements.translatedText) {
        elements.translatedText.textContent = message;
        elements.translatedText.className = 'error';
    }
    if (elements.retryTranslation) elements.retryTranslation.classList.remove('hidden');
    if (code === 'missing_api_config') showOnboarding(true);
    syncTranslateWindow();
}

function _hideOnboardingOnSuccess() {
    if (elements.onboardingCard) elements.onboardingCard.classList.add('hidden');
}

export function showOnboarding(visible) {
    if (!elements.onboardingCard) return;
    elements.onboardingCard.classList.toggle('hidden', !visible);
    syncTranslateWindow();
}

export function updateOnboardingFromSettings(settings) {
    const missingKey = !settings || !settings.has_api_key;
    showOnboarding(missingKey);
}

export async function cancelActiveTranslation() {
    const rid = state.activeRequestId;
    if (!rid) return { success: false };
    if (elements.stopTranslation) elements.stopTranslation.disabled = true;
    return callApi('cancel_translate', rid);
}

async function translate(text, animate = true) {
    if (!text || !text.trim()) {
        if (elements.outputArea) elements.outputArea.classList.remove('visible');
        syncTranslateWindow();
        return;
    }
    if (state.isTranslating) return;

    const requestId = `req-${Date.now()}-${++state.requestSeq}`;
    state.activeRequestId = requestId;
    state.isTranslating = true;
    state.streamingText = '';
    state.disableAutoNext = false;

    if (elements.stopTranslation) {
        elements.stopTranslation.classList.remove('hidden');
        elements.stopTranslation.disabled = false;
    }
    if (elements.retryTranslation) elements.retryTranslation.classList.add('hidden');
    if (elements.translationModeWrap) elements.translationModeWrap.classList.add('hidden');
    elements.translatedText.textContent = '';
    elements.translatedText.className = 'translating';
    elements.outputArea.classList.add('visible');
    syncTranslateWindow();

    const sourceLang = elements.sourceLang ? elements.sourceLang.value : 'auto';
    const targetLang = elements.targetLang ? elements.targetLang.value : 'zh';

    try {
        const result = await callApi('translate', text, sourceLang, targetLang, requestId);
        if (state.activeRequestId !== requestId) return;
        if (result && result.success) {
            elements.translatedText.textContent = result.translation;
            elements.translatedText.className = '';
            elements.translationModeWrap.classList.remove('hidden');
            _lastTargetLang = result.target_lang || targetLang;
            _hideOnboardingOnSuccess();
            updateTranslateModeHighlight();
        } else if (result && result.cancelled) {
            elements.translatedText.textContent = result.error || '已停止生成';
            elements.translatedText.className = '';
            if (elements.retryTranslation) elements.retryTranslation.classList.remove('hidden');
        } else {
            const err = (result && result.error) || '翻译失败';
            _showError(err, result && result.error_code);
        }
        if (result && result.fallback) {
            showToast('主引擎失败，已降级至 Bing', 'info', 3500);
        }
    } catch (error) {
        if (state.activeRequestId === requestId) {
            _showError('翻译请求失败: ' + (error && error.message ? error.message : '未知错误'), '');
        }
    } finally {
        if (state.activeRequestId === requestId) {
            _finishUI();
            syncTranslateWindow();
        }
    }
}

export function retryTranslation() {
    const text = elements.sourceText ? elements.sourceText.value : '';
    if (text && text.trim()) translate(text);
}

function flashCopyFeedback(btn) {
    if (!btn) return;
    btn.classList.remove('copied');
    void btn.offsetWidth;
    btn.classList.add('copied');
    clearTimeout(btn._copyFlashTimer);
    btn._copyFlashTimer = setTimeout(() => btn.classList.remove('copied'), 900);
}

async function copyTranslation() {
    const text = elements.translatedText.textContent;
    if (!text || text === '翻译中...' || elements.translatedText.classList.contains('error')) return;
    const copyBtn = document.getElementById('copy-translation');
    if (navigator.clipboard && navigator.clipboard.writeText) {
        try {
            await navigator.clipboard.writeText(text);
            flashCopyFeedback(copyBtn);
            showToast('已复制到剪贴板', 'success');
            return;
        } catch (e) {}
    }
    const r = await copyText(text);
    if (r && r.success) flashCopyFeedback(copyBtn);
    showToast(r && r.success ? '已复制到剪贴板' : '复制失败', r && r.success ? 'success' : 'error');
}

function speakTranslation() {
    const text = elements.translatedText.textContent;
    if (!text || elements.translatedText.classList.contains('error')) return;
    try {
        if ('speechSynthesis' in window) {
            window.speechSynthesis.cancel();
            const utterance = new SpeechSynthesisUtterance(text);
            utterance.lang = SPEECH_LANG[_lastTargetLang] || 'en-US';
            window.speechSynthesis.speak(utterance);
            showToast('正在朗读...', 'info', 2000);
        } else {
            showToast('当前环境不支持语音合成', 'error');
        }
    } catch (error) {
        showToast('朗读失败', 'error');
    }
}

export function handleImageFile(file) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async (e) => {
        const base64 = e.target.result.split(',')[1];
        if (!base64) {
            showToast('图片读取失败', 'error');
            return;
        }
        showToast('正在识别图片文字...', 'info', 2000);
        try {
            const result = await callApi('translate_image', base64);
            if (result && result.success) {
                elements.sourceText.value = result.source_text || result.translation;
                elements.sourceText.dispatchEvent(new Event('input'));
                elements.translatedText.textContent = result.translation;
                elements.translatedText.className = '';
                elements.outputArea.classList.add('visible');
                elements.translationModeWrap.classList.remove('hidden');
                updateTranslateModeHighlight();
                _hideOnboardingOnSuccess();
                syncTranslateWindow();
                showToast('图片翻译完成', 'success', 2000);
            } else {
                showToast((result && result.error) || '图片翻译失败', 'error');
            }
        } catch (error) {
            showToast('图片翻译失败: ' + error.message, 'error');
        }
    };
    reader.onerror = () => showToast('图片读取失败', 'error');
    reader.readAsDataURL(file);
}

async function screenshotTranslate() {
    if (state.isTranslating) return;
    if (elements.screenshotBtn) elements.screenshotBtn.disabled = true;
    try {
        const result = await callApi('screenshot_translate', false);
        if (!result || (result.cancelled)) return;
        if (result.success) {
            elements.sourceText.value = result.source_text || '';
            elements.translatedText.textContent = result.translation;
            elements.translatedText.className = '';
            elements.outputArea.classList.add('visible');
            elements.translationModeWrap.classList.remove('hidden');
            updateTranslateModeHighlight();
            _hideOnboardingOnSuccess();
            syncTranslateWindow();
        } else {
            showToast(result.error || '截图翻译失败', 'error');
        }
    } finally {
        if (elements.screenshotBtn) elements.screenshotBtn.disabled = false;
    }
}

// ---------- Python evaluate_js callbacks (request-id aware, I2) ----------

window.__onTranslateChunk = function (chunk, requestId) {
    if (requestId != null && requestId !== state.activeRequestId) return;
    state.streamingText += chunk;
    if (elements.translatedText) {
        elements.translatedText.textContent = state.streamingText;
        elements.translatedText.className = state.isTranslating ? 'translating' : '';
    }
};

window.__onTranslateDone = function (requestId) {
    if (requestId != null && requestId !== state.activeRequestId) return;
    if (typeof requestId === 'undefined' || requestId === null) _finishUI();
    if (elements.translatedText) elements.translatedText.className = '';
};

window.__onTranslateError = function (error, code, requestId) {
    if (requestId != null && requestId !== state.activeRequestId) return;
    if (state.activeRequestId === null) {
        state.isTranslating = true;
    }
    _showError(error || '翻译失败', code);
};

window.__onTranslateCancelled = function (requestId) {
    if (requestId != null && requestId !== state.activeRequestId) return;
    _finishUI();
    if (elements.translatedText) {
        elements.translatedText.textContent = '已停止生成';
        elements.translatedText.className = '';
    }
    if (elements.retryTranslation) elements.retryTranslation.classList.remove('hidden');
    syncTranslateWindow();
};

window.__onTranslateFallback = function (engine, requestId) {
    if (requestId != null && requestId !== state.activeRequestId) return;
    showToast('主引擎失败，已降级至 ' + (engine === 'bing' ? 'Bing' : (engine || '备用引擎')), 'info', 3500);
};

window.__onSelectionTranslate = function (sourceText, translation) {
    if (typeof window.__switchPage === 'function') window.__switchPage('translate');
    elements.sourceText.value = sourceText || '';
    elements.outputArea.classList.add('visible');
    elements.translatedText.textContent = translation || '';
    elements.translatedText.className = '';
    elements.translationModeWrap.classList.remove('hidden');
    updateTranslateModeHighlight();
    _lastTargetLang = elements.targetLang ? elements.targetLang.value : 'zh';
    syncTranslateWindow();
    window.focus();
};

export function initTranslate() {
    populateLanguageSelects();
    updateTranslateModeHighlight();

    let isComposing = false;
    elements.sourceText.addEventListener('compositionstart', () => { isComposing = true; });
    elements.sourceText.addEventListener('compositionend', (e) => {
        isComposing = false;
        clearTimeout(_debounceTimer);
        _debounceTimer = setTimeout(() => translate(e.target.value), 100);
    });
    elements.sourceText.addEventListener('input', (e) => {
        if (isComposing) return;
        clearTimeout(_debounceTimer);
        const delay = (state.settings && Number(state.settings.debounce_ms)) || 300;
        _debounceTimer = setTimeout(() => translate(e.target.value), Math.max(0, delay));
    });
    elements.sourceText.addEventListener('paste', (e) => {
        const items = e.clipboardData && e.clipboardData.items;
        if (!items) return;
        for (const item of items) {
            if (item.type && item.type.startsWith('image/')) {
                e.preventDefault();
                const file = item.getAsFile();
                if (file) handleImageFile(file);
                break;
            }
        }
    });

    const onLangChange = async () => {
        const source = elements.sourceLang.value;
        const target = elements.targetLang.value;
        await saveSettings({ source_lang: source, target_lang: target }, false);
        if (state.isTranslating) await cancelActiveTranslation();
        const text = elements.sourceText.value;
        if (text && text.trim()) translate(text);
    };
    if (elements.sourceLang) elements.sourceLang.addEventListener('change', onLangChange);
    if (elements.targetLang) elements.targetLang.addEventListener('change', onLangChange);
    if (elements.swapLangsBtn) {
        elements.swapLangsBtn.addEventListener('click', async () => {
            elements.swapLangsBtn.classList.remove('spin');
            void elements.swapLangsBtn.offsetWidth;
            elements.swapLangsBtn.classList.add('spin');
            setTimeout(() => elements.swapLangsBtn && elements.swapLangsBtn.classList.remove('spin'), 380);
            const src = elements.sourceLang.value;
            const tgt = elements.targetLang.value;
            const newSrc = tgt;
            const newTarget = src === 'auto' ? 'zh' : src;
            setLanguageSelects(newSrc, newTarget === newSrc ? 'en' : newTarget);
            await saveSettings({
                source_lang: elements.sourceLang.value,
                target_lang: elements.targetLang.value,
            }, false);
            if (state.isTranslating) await cancelActiveTranslation();
            const text = elements.sourceText.value;
            if (text && text.trim()) translate(text);
        });
    }

    if (elements.stopTranslation) elements.stopTranslation.addEventListener('click', cancelActiveTranslation);
    if (elements.retryTranslation) elements.retryTranslation.addEventListener('click', retryTranslation);
    document.getElementById('copy-translation').addEventListener('click', copyTranslation);
    document.getElementById('speak-translation').addEventListener('click', speakTranslation);
    document.querySelectorAll('.translation-mode-pill').forEach((btn) => {
        btn.addEventListener('click', () => selectTranslateMode(btn.dataset.mode));
    });

    const fileBtn = document.getElementById('image-file-btn');
    if (fileBtn && elements.imageFileInput) {
        fileBtn.addEventListener('click', () => elements.imageFileInput.click());
        elements.imageFileInput.addEventListener('change', (e) => {
            const file = e.target.files && e.target.files[0];
            if (file) handleImageFile(file);
            e.target.value = '';
        });
    }
    if (elements.screenshotBtn) elements.screenshotBtn.addEventListener('click', screenshotTranslate);
    if (elements.translateModelSelect) {
        elements.translateModelSelect.addEventListener('change', onTranslateModelChange);
    }
    refreshTranslateModelPicker();
    const onboardingBtn = document.getElementById('onboarding-open-settings');
    if (onboardingBtn) {
        onboardingBtn.addEventListener('click', () => {
            if (typeof window.__switchPage === 'function') window.__switchPage('settings');
            focusModelConfig();
        });
    }
}
