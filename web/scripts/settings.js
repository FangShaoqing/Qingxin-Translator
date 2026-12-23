/**
 * Qingxin Translator - Settings page (T2/P2/I1/I3/I4/I6/F1/F3/F4)
 */

import { state, elements } from './state.js';
import { callApi } from './api.js';
import {
    showToast, showConfirm, showPrompt, applyAppearance, applyTheme,
} from './ui.js';
import { DEFAULT_FONT_STACK } from './constants.js';
import { loadFavoriteGroups } from './history.js';
import {
    setLanguageSelects, updateOnboardingFromSettings, updateTranslateModeHighlight,
    refreshTranslateModelPicker,
} from './translate.js';
import {
    formatPlanLabel, formatQuotaPercent, renderQuotaUsage,
} from './quota.js';
import { refreshSelect } from './components.js';

const SETTINGS_TABS = ['general', 'hotkeys', 'engine', 'terms', 'backup'];
let _currentSelectionMode = 'bubble';
let _currentThemeMode = 'light';
let _saveTimers = {};
let _modelsReqSeq = 0;
let _liveBillingByProvider = {};
let _expandedProviderId = '';
let _addProviderOpen = false;
let _renderedProviderKey = '';
let _closeBehaviorMinimize = true;
const _pendingKeyPids = new Set();

export function setSettingsTab(tab) {
    if (!SETTINGS_TABS.includes(tab)) tab = 'general';
    document.querySelectorAll('.settings-tab-btn').forEach((btn) => {
        const active = btn.dataset.settingsTab === tab;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-selected', active ? 'true' : 'false');
        btn.tabIndex = active ? 0 : -1;
    });
    document.querySelectorAll('.settings-tab-panel').forEach((panel) => {
        panel.classList.toggle('active', panel.dataset.settingsTabPanel === tab);
        panel.setAttribute('aria-hidden', panel.dataset.settingsTabPanel === tab ? 'false' : 'true');
    });
    const scroll = document.querySelector('.settings-scroll');
    if (scroll) scroll.scrollTop = 0;
    requestAnimationFrame(() => {
        positionSegmentedSlider('settings-tabs', 'settings-tabs-slider', '.settings-tab-btn.active');
        if (tab === 'general') {
            updateThemeModeHighlight();
            updateSelectionModeHighlight();
            updateCloseBehaviorHighlight();
        }
    });
}

function positionSegmentedSlider(wrapId, sliderId, activeSelector) {
    const slider = document.getElementById(sliderId);
    const wrap = document.getElementById(wrapId);
    const activeBtn = document.querySelector(activeSelector);
    if (!slider || !wrap || !activeBtn) return;
    const btnRect = activeBtn.getBoundingClientRect();
    const wrapRect = wrap.getBoundingClientRect();
    if (btnRect.width > 0 && wrapRect.width > 0) {
        slider.style.left = (btnRect.left - wrapRect.left - wrap.clientLeft + wrap.scrollLeft) + 'px';
        slider.style.width = btnRect.width + 'px';
    }
}

function updateSelectionModeHighlight(mode) {
    if (mode) _currentSelectionMode = mode;
    const btns = document.querySelectorAll('.pill-group-btn');
    btns.forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.mode === _currentSelectionMode);
    });
    positionSegmentedSlider('selection-mode-wrap', 'selection-mode-slider', '.pill-group-btn.active');
}

function updateThemeModeHighlight(mode) {
    if (mode === 'system' || mode === 'light' || mode === 'dark') _currentThemeMode = mode;
    const btns = document.querySelectorAll('.theme-mode-btn');
    btns.forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.themeMode === _currentThemeMode);
    });
    positionSegmentedSlider('theme-mode-wrap', 'theme-mode-slider', '.theme-mode-btn.active');
}

async function selectSelectionMode(mode) {
    if (mode !== 'bubble' && mode !== 'window') return;
    if (mode === _currentSelectionMode) return;
    _currentSelectionMode = mode;
    updateSelectionModeHighlight();
    await saveSettings({ selection_display_mode: mode }, true);
}

function updateCloseBehaviorHighlight(minimize) {
    if (typeof minimize === 'boolean') _closeBehaviorMinimize = minimize;
    document.querySelectorAll('.close-behavior-btn').forEach((btn) => {
        const active = (btn.dataset.minimize === 'true') === _closeBehaviorMinimize;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
    positionSegmentedSlider('close-behavior-wrap', 'close-behavior-slider', '.close-behavior-btn.active');
}

async function selectCloseBehavior(minimize) {
    if (typeof minimize !== 'boolean' || minimize === _closeBehaviorMinimize) return;
    const previous = _closeBehaviorMinimize;
    _closeBehaviorMinimize = minimize;
    updateCloseBehaviorHighlight();
    const res = await saveSettings({ minimize_to_tray: minimize }, true);
    if (!res || !res.success) {
        _closeBehaviorMinimize = previous;
        updateCloseBehaviorHighlight();
    }
}

export async function saveSettings(fields = {}, showNotification = false) {
    if (!fields || Object.keys(fields).length === 0) return { success: true };
    try {
        const result = await callApi('save_settings', fields);
        if (!result || !result.success) {
            const msg = (result && result.error) || '保存失败';
            showToast('设置保存失败: ' + msg, 'error', 4000);
            return result || { success: false, error: msg };
        }
        Object.assign(state.settings, fields);
        if ('theme' in fields || 'font_family' in fields || 'font_size' in fields) {
            applyAppearance(state.settings);
        }
        if ('api_key' in fields && fields.api_key) {
            state.hasApiKey = true;
        }
        if (showNotification) showToast('设置已保存', 'success');
        return result;
    } catch (error) {
        const msg = error && error.message ? error.message : '未知错误';
        showToast('设置保存失败: ' + msg, 'error', 4000);
        return { success: false, error: msg };
    }
}

function providerById(id) {
    return (state.providers || []).find((p) => p.id === id) || null;
}

function findModelPricing(providerId, modelId) {
    const provider = providerById(providerId);
    if (!provider || provider.is_custom || !modelId) return null;
    const live = state.liveBilling;
    const source = (live && live.provider_id === providerId) ? live : provider;
    const models = source.models || {};
    const aliases = source.aliases || {};
    let canonical = Object.prototype.hasOwnProperty.call(models, modelId) ? modelId : null;
    if (!canonical) {
        const lower = String(modelId).toLowerCase();
        canonical = Object.keys(models).find((k) => k.toLowerCase() === lower) || null;
        if (!canonical) {
            const aliasKey = Object.keys(aliases).find((k) => k.toLowerCase() === lower);
            if (aliasKey && models[aliases[aliasKey]]) canonical = aliases[aliasKey];
        }
    }
    if (!canonical) return null;
    return {
        ...models[canonical],
        provider_id: provider.id,
        provider_name: provider.name,
        model: canonical,
        pricing_url: source.pricing_url || provider.pricing_url || '',
        pricing_updated: source.pricing_updated || provider.pricing_updated || '',
        peak_policy: source.peak_policy || provider.peak_policy || '',
    };
}

function currencySymbol(currency) {
    const cur = String(currency || 'CNY').toUpperCase();
    if (cur === 'CNY') return '¥';
    if (cur === 'USD') return '$';
    return cur + ' ';
}

function formatRate(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return '—';
    return String(Number(n.toFixed(4)));
}

function formatBalance(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return '0.00';
    return n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function providerConfig(providerId) {
    const configs = state.providerConfigs || {};
    return configs[providerId] || null;
}

function providerHasKey(providerId) {
    const cfg = providerConfig(providerId);
    if (cfg) return !!cfg.has_api_key;
    return !!(state.settings && state.settings.provider_id === providerId && state.hasApiKey);
}

function providerMaskedKey(providerId) {
    const cfg = providerConfig(providerId);
    if (cfg && cfg.has_api_key) return cfg.api_key_masked || '••••••••';
    if (state.settings && state.settings.provider_id === providerId && state.hasApiKey) {
        return state.settings.api_key_masked || '••••••••';
    }
    return '';
}

function setActiveLiveBilling(providerId) {
    state.liveBilling = (providerId && _liveBillingByProvider[providerId]) || null;
}

function providerDisplayName(providerId) {
    const provider = providerById(providerId);
    return provider ? provider.name : providerId;
}

function configuredProviderIds() {
    const configs = state.providerConfigs || {};
    const ordered = (state.providers || [])
        .map((p) => p.id)
        .filter((id) => configs[id]);
    Object.keys(configs).forEach((id) => {
        if (!ordered.includes(id)) ordered.push(id);
    });
    const active = state.settings ? state.settings.provider_id : '';
    if (active && !ordered.includes(active) && providerHasKey(active)) ordered.push(active);
    return ordered;
}

function renderAddProviderOptions() {
    const options = elements.addProviderOptions;
    const btn = elements.addProviderBtn;
    if (!options || !btn) return;
    options.classList.toggle('hidden', !_addProviderOpen);
    btn.setAttribute('aria-expanded', _addProviderOpen ? 'true' : 'false');
    btn.classList.toggle('open', _addProviderOpen);
    options.textContent = '';
    if (!_addProviderOpen) return;
    const configured = new Set(configuredProviderIds());
    const available = (state.providers || []).filter((p) => !configured.has(p.id));
    if (!available.length) {
        const empty = document.createElement('div');
        empty.className = 'provider-add-empty';
        empty.textContent = '所有供应商均已添加';
        options.appendChild(empty);
        return;
    }
    available.forEach((provider) => {
        const option = document.createElement('button');
        option.type = 'button';
        option.className = 'provider-add-option';
        option.textContent = provider.name;
        option.addEventListener('click', () => addProvider(provider.id));
        options.appendChild(option);
    });
}

function renderProviderConfigList(force = false) {
    const list = elements.providerList;
    if (!list) return;
    const ids = configuredProviderIds();
    if (_expandedProviderId && !ids.includes(_expandedProviderId)) _expandedProviderId = '';
    const key = ids.join('|') + '::' + _expandedProviderId;
    if (!force && key === _renderedProviderKey) {
        renderAddProviderOptions();
        return;
    }
    _renderedProviderKey = key;
    const editor = elements.providerEditor;
    if (editor && editor.parentNode) editor.remove();
    list.textContent = '';
    if (!ids.length) {
        const empty = document.createElement('div');
        empty.className = 'provider-empty';
        empty.textContent = '尚未添加模型供应商';
        list.appendChild(empty);
    }
    ids.forEach((pid) => {
        const expanded = pid === _expandedProviderId;
        const item = document.createElement('div');
        item.className = 'provider-item' + (expanded ? ' expanded' : '');
        item.dataset.providerId = pid;
        const header = document.createElement('button');
        header.type = 'button';
        header.className = 'provider-item-header';
        header.setAttribute('aria-expanded', expanded ? 'true' : 'false');
        const name = document.createElement('span');
        name.className = 'provider-item-name';
        name.textContent = providerDisplayName(pid);
        const chevron = document.createElement('span');
        chevron.className = 'provider-item-chevron';
        chevron.setAttribute('aria-hidden', 'true');
        header.appendChild(name);
        header.appendChild(chevron);
        header.addEventListener('click', () => {
            if (_expandedProviderId === pid) {
                collapseProvider();
            } else {
                expandProvider(pid);
            }
        });
        item.appendChild(header);
        const detail = document.createElement('div');
        detail.className = 'provider-item-detail';
        if (expanded && editor) {
            detail.appendChild(editor);
            editor.hidden = false;
            editor.classList.remove('hidden');
        } else {
            detail.hidden = true;
        }
        item.appendChild(detail);
        list.appendChild(item);
    });
    if (editor && !editor.parentNode) {
        editor.hidden = true;
        editor.classList.add('hidden');
    }
    renderAddProviderOptions();
}

function collapseProvider() {
    if (!_expandedProviderId) return;
    _expandedProviderId = '';
    renderProviderConfigList();
}

function expandProvider(providerId, opts = {}) {
    if (!providerById(providerId)) return;
    _expandedProviderId = providerId;
    renderProviderConfigList();
    applyProviderToForm(providerId);
    const cfg = providerConfig(providerId);
    const url = (cfg && cfg.api_url)
        || (state.settings && state.settings.provider_id === providerId ? state.settings.api_url : '');
    if (!opts.skipRefresh && providerHasKey(providerId) && url) {
        refreshModels(cfg ? (cfg.api_model || null) : null, { silent: true });
    }
}

function toggleAddProviderOptions() {
    _addProviderOpen = !_addProviderOpen;
    renderAddProviderOptions();
}

async function addProvider(providerId) {
    const provider = providerById(providerId);
    if (!provider) return;
    _addProviderOpen = false;
    const fields = provider.is_custom
        ? { models: [] }
        : {
            api_url: provider.base_url || '',
            models: provider.models ? Object.keys(provider.models) : [],
        };
    if (!provider.is_custom && fields.models.length) fields.api_model = fields.models[0];
    const res = await saveProviderConfig(providerId, fields, false);
    if (!res || !res.success) {
        renderAddProviderOptions();
        return;
    }
    expandProvider(providerId, { skipRefresh: true });
}

export function focusModelConfig(providerId = '') {
    setSettingsTab('engine');
    const ids = configuredProviderIds();
    const active = (state.settings && state.settings.provider_id) || '';
    const target = providerId || (ids.includes(active) ? active : (ids[0] || active || 'deepseek'));
    if (target) {
        expandProvider(target);
    } else {
        renderProviderConfigList();
    }
    requestAnimationFrame(() => {
        if (elements.apiKey) elements.apiKey.focus();
    });
}

function liveTokenPlanQuota(providerId) {
    const live = state.liveBilling;
    if (!live || live.provider_id !== providerId) return null;
    const quota = live.quota;
    if (!quota || quota.plan_type !== 'token_plan') return null;
    if (!Array.isArray(quota.windows) || quota.windows.length === 0) return null;
    return quota;
}

function renderProviderBalance(providerId) {
    const badge = elements.providerBalanceBadge;
    const select = elements.providerPlanTierSelect;
    if (!badge) return;
    const setSelectHidden = (hidden) => {
        if (!select) return;
        const root = select.closest('.qx-select') || select;
        select.classList.toggle('hidden', hidden);
        root.classList.toggle('hidden', hidden);
    };
    const hideSelect = () => {
        if (!select) return;
        setSelectHidden(true);
        select.onchange = null;
    };
    const quota = liveTokenPlanQuota(providerId);
    if (quota) {
        const live = state.liveBilling;
        const priceOptions = (live && live.provider_id === providerId
            && Array.isArray(live.plan_prices)) ? live.plan_prices : [];
        const hasPrice = Number(quota.plan_price_cny) > 0;
        if (!hasPrice && priceOptions.length && select) {
            badge.textContent = '';
            badge.removeAttribute('title');
            badge.classList.remove('is-quota');
            badge.classList.add('hidden');
            select.textContent = '';
            const placeholder = document.createElement('option');
            placeholder.value = '';
            placeholder.textContent = formatPlanLabel(quota);
            placeholder.disabled = true;
            placeholder.selected = true;
            select.appendChild(placeholder);
            priceOptions.forEach((price) => {
                const value = Number(price);
                if (!Number.isFinite(value) || value <= 0) return;
                const option = document.createElement('option');
                option.value = String(value);
                option.textContent = formatPlanLabel({ ...quota, plan_price_cny: value });
                select.appendChild(option);
            });
            select.title = '选择当前套餐档位月费';
            select.onchange = async () => {
                const price = Number(select.value);
                if (!Number.isFinite(price) || price <= 0) return;
                const res = await callApi('save_provider_plan_price', providerId, price);
                if (res && res.success) {
                    quota.plan_price_cny = Number(res.price_cny || price);
                    quota.price_source = 'manual';
                    renderModelPricing();
                    showToast(`已保存套餐档位：${formatPlanLabel(quota)}`, 'success', 2400);
                } else {
                    showToast((res && res.error) || '保存套餐档位失败', 'error');
                }
            };
            select.value = '';
            refreshSelect(select);
            setSelectHidden(false);
            return;
        }
        hideSelect();
        badge.textContent = formatPlanLabel(quota);
        badge.title = quota.windows
            .map((w) => `${w.label || ''}额度已用 ${formatQuotaPercent(w.used_percent)}%`)
            .join(' · ');
        badge.classList.add('is-quota');
        badge.classList.remove('hidden');
        return;
    }
    hideSelect();
    badge.classList.remove('is-quota');
    const live = state.liveBilling;
    const balance = live && live.provider_id === providerId ? live.balance : null;
    if (!balance || balance.available === null || balance.available === undefined) {
        badge.classList.add('hidden');
        badge.textContent = '';
        badge.removeAttribute('title');
        return;
    }
    const symbol = currencySymbol(balance.currency);
    badge.textContent = `账户余额 ${symbol}${formatBalance(balance.available)}`;
    const details = [];
    const detailLabels = {
        granted: '赠金', topped_up: '充值', voucher: '代金券', cash: '现金',
        gift: '赠金', credit: '信用额度', frozen: '冻结',
    };
    Object.entries(balance.details || {}).forEach(([key, value]) => {
        if (value === null || value === undefined) return;
        details.push(`${detailLabels[key] || key} ${symbol}${formatBalance(value)}`);
    });
    badge.title = details.join(' · ') || '供应商账户可用余额';
    badge.classList.remove('hidden');
}

function createPricingGroup(label, rates) {
    const group = document.createElement('div');
    group.className = 'pricing-rate-group';
    const heading = document.createElement('div');
    heading.className = 'pricing-rate-heading';
    heading.textContent = label;
    group.appendChild(heading);
    const row = document.createElement('div');
    row.className = 'pricing-rate-items';
    const items = [
        ['输入（未命中缓存）', rates.cache_miss],
        ['输入（缓存命中）', rates.cache_hit],
        ['输出', rates.output],
    ];
    items.forEach(([name, value]) => {
        const item = document.createElement('div');
        item.className = 'pricing-rate-item';
        const nameEl = document.createElement('span');
        nameEl.className = 'pricing-rate-name';
        nameEl.textContent = name;
        const valEl = document.createElement('span');
        valEl.className = 'pricing-rate-value';
        valEl.textContent = '¥' + formatRate(value);
        item.appendChild(nameEl);
        item.appendChild(valEl);
        row.appendChild(item);
    });
    group.appendChild(row);
    return group;
}

function planPricingNote(quota) {
    const base = `${quota.plan_name || '套餐'} 按套餐额度消耗计费，不扣账户余额；额度用尽需等待窗口重置。`;
    const hasPrice = Number(quota.plan_price_cny) > 0;
    const hasTotal = Number(quota.plan_total_credits) > 0;
    if (hasPrice && hasTotal) {
        return base + '费用按已用积分占套餐总积分比例折算。';
    }
    if (!hasPrice) {
        return base + '请选择套餐档位价格，未选择时费用暂按目录价折算。';
    }
    return base + '缺少套餐总积分，费用暂按目录价折算，可点击“设置总积分”补充。';
}

function renderPlanActions(providerId, quota) {
    const wrap = document.createElement('div');
    wrap.className = 'model-plan-actions';

    const addAction = (label, title, onClick) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'qx-btn qx-btn-ghost qx-btn-xs model-plan-action';
        btn.textContent = label;
        btn.title = title;
        btn.addEventListener('click', onClick);
        wrap.appendChild(btn);
    };

    const saveTotal = async () => {
        const current = Number(quota.plan_total_credits);
        const defaultValue = current > 0 ? String(Number(current)) : '';
        const entered = await showPrompt(
            '输入套餐周期的总积分（用于按“已消耗积分 / 套餐总积分 × 套餐价格”折算费用）：',
            '设置套餐总积分', defaultValue, { password: false });
        if (entered === null) return;
        const normalized = String(entered).replace(/[,，\s]/g, '');
        const total = Number(normalized);
        if (!Number.isFinite(total) || total <= 0) {
            showToast('请输入大于 0 的套餐总积分', 'error');
            return;
        }
        const res = await callApi('save_provider_plan_total_credits', providerId, total);
        if (res && res.success) {
            quota.plan_total_credits = Number(res.total_credits || total);
            quota.total_source = 'manual';
            renderModelPricing();
            showToast('已保存套餐总积分', 'success', 2400);
        } else {
            showToast((res && res.error) || '保存套餐总积分失败', 'error');
        }
    };

    const editPrices = async () => {
        const live = state.liveBilling;
        const current = (live && live.provider_id === providerId && Array.isArray(live.plan_prices))
            ? live.plan_prices : [];
        const defaultValue = current.map((price) => String(Number(price))).join('、');
        const entered = await showPrompt(
            '用逗号或顿号分隔多个档位月费（元），留空可恢复内置档位：',
            '编辑套餐价格档位', defaultValue, { password: false });
        if (entered === null) return;
        const parts = String(entered).split(/[\s,，、]+/).map((part) => part.trim()).filter(Boolean);
        if (parts.length > 20) {
            showToast('套餐档位数量过多', 'error');
            return;
        }
        const prices = [];
        for (const part of parts) {
            const value = Number(part);
            if (!Number.isFinite(value) || value <= 0 || value > 100000) {
                showToast(`档位价格无效：${part}`, 'error');
                return;
            }
            prices.push(value);
        }
        const res = await callApi('save_provider_plan_price_options', providerId, prices);
        if (res && res.success) {
            const liveBilling = state.liveBilling;
            if (liveBilling && liveBilling.provider_id === providerId) {
                liveBilling.plan_prices = Array.isArray(res.plan_prices) ? res.plan_prices : [];
            }
            renderModelPricing();
            showToast(prices.length ? '已保存套餐价格档位' : '已恢复内置价格档位', 'success', 2400);
        } else {
            showToast((res && res.error) || '保存套餐价格档位失败', 'error');
        }
    };

    const resetAuto = async () => {
        const res = await callApi('reset_provider_plan_pricing', providerId);
        if (!res || !res.success) {
            showToast((res && res.error) || '恢复自动识别失败', 'error');
            return;
        }
        if (quota.price_source === 'manual') {
            delete quota.plan_price_cny;
            delete quota.price_source;
        }
        if (quota.total_source === 'manual') {
            delete quota.plan_total_credits;
            delete quota.total_source;
        }
        renderModelPricing();
        showToast('已恢复自动识别，正在刷新套餐信息', 'success', 2200);
        await refreshModels(null, { silent: true });
    };

    addAction('设置总积分', '设置套餐周期总积分，用于按套餐比例换算费用', saveTotal);
    addAction('编辑价格档位', '自定义可选套餐月费档位，留空可恢复内置档位', editPrices);
    if (quota.price_source === 'manual' || quota.total_source === 'manual') {
        addAction('恢复自动识别', '清除手动价格和总积分，恢复自动识别', resetAuto);
    }
    return wrap;
}

function renderModelPricing() {
    const card = elements.modelPricingCard;
    const body = elements.modelPricingBody;
    const note = elements.modelPricingNote;
    if (!card || !body || !note) return;
    const providerId = _expandedProviderId;
    const modelId = elements.modelSelect ? elements.modelSelect.value : '';
    const provider = providerById(providerId);
    const quota = liveTokenPlanQuota(providerId);
    if (elements.modelPricingTitle) {
        elements.modelPricingTitle.textContent = quota ? '套餐额度' : '模型计费详情';
    }
    renderProviderBalance(providerId);
    body.textContent = '';
    note.textContent = '';

    const message = (text) => {
        const p = document.createElement('p');
        p.className = 'pricing-message';
        p.textContent = text;
        body.appendChild(p);
    };

    if (!provider) {
        message('选择供应商并刷新模型后，将在此显示当前模型的计费详情。');
        return;
    }
    if (quota) {
        body.appendChild(renderQuotaUsage(quota));
        body.appendChild(renderPlanActions(providerId, quota));
        note.textContent = planPricingNote(quota);
        return;
    }
    if (provider.is_custom) {
        message('自定义供应商暂无内置价格；用量仍会记录，费用按 ¥0 显示。');
        note.textContent = '如需自动计费，请选择预置供应商。';
        return;
    }
    if (!modelId) {
        message('请选择模型查看计费详情。');
        note.textContent = provider.peak_policy || '';
        return;
    }
    const pricing = findModelPricing(providerId, modelId);
    if (!pricing) {
        message(`模型 ${modelId} 暂无内置价格，将记录 Token 用量，费用按 ¥0 显示。`);
        note.textContent = provider.peak_policy || '';
        return;
    }
    const peak = pricing.peak || {};
    const offPeak = pricing.off_peak || peak;
    const hasPeak = !!pricing.peak_schedule
        && (Number(peak.cache_hit) !== Number(offPeak.cache_hit)
            || Number(peak.cache_miss) !== Number(offPeak.cache_miss)
            || Number(peak.output) !== Number(offPeak.output));
    const rates = document.createElement('div');
    rates.className = 'pricing-rates' + (hasPeak ? ' has-peak' : '');
    if (hasPeak) {
        rates.appendChild(createPricingGroup('高峰价', peak));
        rates.appendChild(createPricingGroup('低谷价', offPeak));
    } else {
        rates.appendChild(createPricingGroup('统一单价', peak));
    }
    body.appendChild(rates);

    const noteParts = [];
    noteParts.push(`单位：元 / 百万 tokens · 价格快照 ${pricing.pricing_updated || provider.pricing_updated}`);
    if (pricing.note) noteParts.push(pricing.note);
    if (provider.peak_policy) noteParts.push(provider.peak_policy);
    note.textContent = noteParts.join(' ');
}

function populateModelSelect(modelIds, selectModel = null, opts = {}) {
    const select = elements.modelSelect;
    if (!select) return { previous: '', value: '', fallback: false, count: 0 };
    const autoSelect = opts.autoSelect !== false;
    const previous = select.value;
    const unique = [];
    const seen = new Set();
    (modelIds || []).forEach((raw) => {
        const id = typeof raw === 'string' ? raw.trim() : String((raw && raw.id) || '').trim();
        if (id && !seen.has(id)) {
            seen.add(id);
            unique.push(id);
        }
    });
    select.textContent = '';
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = '请选择模型';
    select.appendChild(placeholder);
    unique.forEach((id) => {
        const option = document.createElement('option');
        option.value = id;
        option.textContent = id;
        select.appendChild(option);
    });
    let fallback = false;
    if (selectModel && unique.includes(selectModel)) {
        select.value = selectModel;
    } else if (autoSelect && unique.length > 0) {
        select.value = unique[0];
        fallback = true;
    } else {
        select.value = '';
    }
    return { previous, value: select.value, fallback, count: unique.length };
}

function sameModelList(a, b) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 1) {
        if (a[i] !== b[i]) return false;
    }
    return true;
}

function updateProviderKeyDisplay(providerId) {
    const hasKey = providerHasKey(providerId);
    const masked = providerMaskedKey(providerId);
    if (elements.apiKey) {
        elements.apiKey.placeholder = hasKey ? `已保存 ${masked || '••••••••'}` : '请输入 API Key';
    }
}

function syncSettingsFromResult(settings) {
    if (!settings || typeof settings !== 'object') return;
    state.settings = settings;
    state.providerConfigs = (settings.provider_configs && typeof settings.provider_configs === 'object')
        ? settings.provider_configs : {};
    state.hasApiKey = !!settings.has_api_key;
    updateOnboardingFromSettings(settings);
    refreshTranslateModelPicker();
    renderProviderConfigList();
    if (_expandedProviderId) updateProviderKeyDisplay(_expandedProviderId);
}

function collectProviderFormFields(providerId, baseFields = {}) {
    const cfg = providerConfig(providerId) || {};
    const fields = { ...baseFields };
    const url = elements.apiUrl ? elements.apiUrl.value.trim() : '';
    if (url && cfg.api_url !== url) fields.api_url = url;
    const model = elements.modelSelect ? elements.modelSelect.value : '';
    if (model && cfg.api_model !== model) fields.api_model = model;
    if (!Array.isArray(cfg.models) || !cfg.models.length) {
        const ids = Array.from(elements.modelSelect ? elements.modelSelect.options : [])
            .map((opt) => opt.value)
            .filter(Boolean);
        if (ids.length) fields.models = ids;
    }
    return fields;
}

async function saveProviderConfig(providerId, fields = {}, showNotification = false) {
    if (!providerId || !fields || Object.keys(fields).length === 0) return { success: true };
    try {
        const result = await callApi('save_provider_config', providerId, fields);
        if (!result || !result.success) {
            const msg = (result && result.error) || '保存失败';
            showToast('配置保存失败: ' + msg, 'error', 4000);
            return result || { success: false, error: msg };
        }
        if (result.settings) syncSettingsFromResult(result.settings);
        if (showNotification) showToast('设置已保存', 'success');
        return result;
    } catch (error) {
        const msg = error && error.message ? error.message : '未知错误';
        showToast('配置保存失败: ' + msg, 'error', 4000);
        return { success: false, error: msg };
    }
}

function applyProviderToForm(providerId) {
    const provider = providerById(providerId);
    if (!provider) return;
    const cfg = providerConfig(providerId) || {};
    const isActive = !!(state.settings && state.settings.provider_id === providerId);
    const fallbackUrl = (!provider.is_custom && provider.base_url) ? provider.base_url : '';
    const activeUrl = isActive ? (state.settings.api_url || '') : '';
    const url = cfg.api_url || activeUrl || fallbackUrl || '';
    if (elements.apiUrl) {
        elements.apiUrl.value = url;
        elements.apiUrl.placeholder = provider.is_custom
            ? 'https://api.example.com/v1'
            : (provider.base_url || 'https://api.example.com/v1');
    }
    if (elements.apiKey) {
        elements.apiKey.value = '';
        elements.apiKey.type = 'password';
    }
    updateProviderKeyDisplay(providerId);

    const savedModels = [];
    const seen = new Set();
    const pushModel = (m) => {
        const id = typeof m === 'string' ? m.trim() : '';
        if (id && !seen.has(id)) {
            seen.add(id);
            savedModels.push(id);
        }
    };
    (Array.isArray(cfg.models) ? cfg.models : []).forEach(pushModel);
    let currentModel = cfg.api_model || (isActive ? (state.settings.api_model || '') : '') || '';
    if (!savedModels.length && provider.models) {
        Object.keys(provider.models).forEach(pushModel);
    }
    if (!currentModel && savedModels.length) currentModel = savedModels[0];
    if (currentModel && !seen.has(currentModel)) {
        savedModels.unshift(currentModel);
        seen.add(currentModel);
    }
    populateModelSelect(savedModels, currentModel || null, { autoSelect: false });
    setActiveLiveBilling(providerId);
    renderModelPricing();
}

async function loadProviders() {
    try {
        const result = await callApi('get_providers');
        if (result && result.success && Array.isArray(result.providers)) {
            state.providers = result.providers;
            renderProviderConfigList();
        }
    } catch (e) {
        console.error('加载供应商目录失败:', e);
    }
}

async function refreshModels(selectModel = null, opts = {}) {
    const silent = !!opts.silent;
    const pid = _expandedProviderId;
    const apiUrl = elements.apiUrl ? elements.apiUrl.value.trim() : '';
    const apiKey = elements.apiKey ? elements.apiKey.value : '';
    if (!apiUrl || !pid) return;
    const previousModel = elements.modelSelect ? elements.modelSelect.value : '';
    const reqSeq = ++_modelsReqSeq;
    if (elements.refreshModelsBtn) elements.refreshModelsBtn.disabled = true;
    try {
        const result = await callApi('get_models', apiUrl, apiKey, pid);
        if (reqSeq !== _modelsReqSeq) return;
        if (_expandedProviderId !== pid) return;
        if (result && result.success && result.models) {
            const ids = result.models.map((m) => (typeof m === 'string' ? m : m.id)).filter(Boolean);
            const targetModel = selectModel || previousModel || null;
            const populated = populateModelSelect(ids, targetModel);
            if (result.billing) {
                _liveBillingByProvider[pid] = result.billing;
                state.liveBilling = result.billing;
            }
            const cfg = providerConfig(pid) || {};
            const modelToSave = elements.modelSelect ? elements.modelSelect.value : '';
            const saveFields = {};
            if (apiUrl && cfg.api_url !== apiUrl) saveFields.api_url = apiUrl;
            if (!sameModelList(cfg.models || [], ids)) saveFields.models = ids;
            if (modelToSave && cfg.api_model !== modelToSave) saveFields.api_model = modelToSave;
            if (apiKey && _pendingKeyPids.has(pid)) saveFields.api_key = apiKey;
            if (Object.keys(saveFields).length) {
                if (saveFields.api_key) clearTimeout(_saveTimers.apiKey);
                const saveResult = await saveProviderConfig(pid, saveFields, false);
                if (saveResult && saveResult.success && saveFields.api_key) {
                    _pendingKeyPids.delete(pid);
                }
            }
            setActiveLiveBilling(pid);
            renderModelPricing();
            if (result.warning && !silent) {
                showToast(result.warning, 'info', 4200);
            }
            if (!silent && populated.fallback && targetModel && targetModel !== elements.modelSelect.value) {
                showToast(`原模型 ${targetModel} 已不可用，已切换为 ${elements.modelSelect.value}`, 'error', 5000);
            }
        } else if (!silent && result && !result.success) {
            showToast(result.error || '获取模型列表失败', 'error');
        } else if (!silent) {
            showToast('获取模型列表失败', 'error');
        }
    } catch (error) {
        if (!silent) {
            console.error('获取模型列表失败:', error);
            showToast('获取模型列表失败', 'error');
        }
    } finally {
        if (reqSeq === _modelsReqSeq && elements.refreshModelsBtn) {
            elements.refreshModelsBtn.disabled = false;
        }
    }
}

async function testConnection() {
    const pid = _expandedProviderId;
    const apiUrl = elements.apiUrl ? elements.apiUrl.value.trim() : '';
    const apiKey = elements.apiKey ? elements.apiKey.value : '';
    const model = elements.modelSelect ? elements.modelSelect.value : '';
    if (!pid || !apiUrl || !model || (!apiKey && !providerHasKey(pid))) {
        showToast('请填写完整的 API 配置（URL、API Key、模型）', 'error');
        return;
    }
    try {
        const result = await callApi('test_connection', apiUrl, apiKey, model, pid);
        if (result && result.success) {
            showToast(result.message || '连接测试成功', 'success');
            const activeIsThis = !!(state.settings && state.settings.provider_id === pid);
            updateOnboardingFromSettings({
                ...state.settings,
                has_api_key: state.hasApiKey || (activeIsThis && !!apiKey),
            });
        } else {
            showToast((result && (result.error || result.message)) || '连接测试失败', 'error');
        }
    } catch (error) {
        showToast('连接测试失败', 'error');
    }
}

function toggleApiKeyVisibility() {
    elements.apiKey.type = elements.apiKey.type === 'password' ? 'text' : 'password';
}

// ---------- Hotkey recording (I6) ----------

let activeRecordingInput = null;
let recordingField = '';
let recordingPrevValue = '';

function startHotkeyRecording(input, field) {
    if (!input) return;
    state.isRecordingHotkey = true;
    activeRecordingInput = input;
    recordingField = field;
    recordingPrevValue = input.value;
    input.value = '请按下快捷键...';
    input.classList.add('recording');
    input.dataset.prevValue = recordingPrevValue;
}

function stopHotkeyRecording() {
    state.isRecordingHotkey = false;
    if (activeRecordingInput) {
        activeRecordingInput.classList.remove('recording');
        activeRecordingInput = null;
    }
    recordingField = '';
}

function handleKeydown(e) {
    if (!state.isRecordingHotkey || !activeRecordingInput) return;
    e.preventDefault();
    e.stopPropagation();
    const input = activeRecordingInput;
    const field = recordingField;
    const prevValue = recordingPrevValue;

    if ((e.key === 'Backspace' || e.key === 'Delete') &&
        !e.ctrlKey && !e.shiftKey && !e.altKey && !e.metaKey) {
        input.value = '';
        stopHotkeyRecording();
        saveSettings({ [field]: '' }, true);
        return;
    }

    const keys = [];
    if (e.ctrlKey) keys.push('Ctrl');
    if (e.shiftKey) keys.push('Shift');
    if (e.altKey) keys.push('Alt');
    if (e.metaKey) keys.push('Cmd');

    const key = e.key;
    const modifierKeys = ['Control', 'Shift', 'Alt', 'Meta'];
    if (!modifierKeys.includes(key)) {
        let keyName = key;
        if (key === ' ') keyName = 'Space';
        else if (key === 'ArrowUp') keyName = 'Up';
        else if (key === 'ArrowDown') keyName = 'Down';
        else if (key === 'ArrowLeft') keyName = 'Left';
        else if (key === 'ArrowRight') keyName = 'Right';
        else if (key === 'Escape') keyName = 'Esc';
        else if (key.length === 1) keyName = key.toUpperCase();
        keys.push(keyName);
        if (keys.length >= 2) {
            input.value = keys.join('+');
            stopHotkeyRecording();
            saveSettings({ [field]: input.value }, true).then((res) => {
                if (!res || !res.success) {
                    input.value = prevValue || '';
                    showToast((res && res.error) || '快捷键注册失败，已保留原快捷键', 'error', 4500);
                }
            });
        }
    }
}

// ---------- Terminology (F1) ----------

function renderTermsList() {
    if (!elements.termList) return;
    elements.termList.textContent = '';
    if (!state.customTerms.length) {
        const hint = document.createElement('div');
        hint.className = 'hint-text qx-hint term-empty';
        hint.textContent = '暂无自定义术语';
        elements.termList.appendChild(hint);
        return;
    }
    state.customTerms.forEach((term, index) => {
        const row = document.createElement('div');
        row.className = 'term-row';
        const text = document.createElement('span');
        text.className = 'term-row-text';
        text.textContent = `${term.source}  =>  ${term.target}`;
        const del = document.createElement('button');
        del.type = 'button';
        del.className = 'small-icon-btn qx-icon-btn qx-icon-btn-sm qx-icon-btn-ghost';
        del.textContent = '×';
        del.title = '删除术语';
        del.setAttribute('aria-label', '删除术语 ' + term.source);
        del.addEventListener('click', () => removeTerm(index));
        row.appendChild(text);
        row.appendChild(del);
        elements.termList.appendChild(row);
    });
}

async function addTerm() {
    const source = (elements.termSourceInput.value || '').trim();
    const target = (elements.termTargetInput.value || '').trim();
    if (!source || !target) {
        showToast('请填写术语原文和译文', 'error');
        return;
    }
    if (source.length > 100 || target.length > 100) {
        showToast('单条术语不能超过 100 字符', 'error');
        return;
    }
    const existing = state.customTerms.findIndex((t) => t.source === source);
    if (existing >= 0) {
        state.customTerms[existing] = { source, target };
    } else {
        if (state.customTerms.length >= 200) {
            showToast('自定义术语最多 200 条', 'error');
            return;
        }
        state.customTerms.push({ source, target });
    }
    const res = await saveSettings({ custom_terminology: state.customTerms }, true);
    if (res && res.success) {
        elements.termSourceInput.value = '';
        elements.termTargetInput.value = '';
        renderTermsList();
    }
}

async function removeTerm(index) {
    const next = state.customTerms.slice();
    next.splice(index, 1);
    const res = await saveSettings({ custom_terminology: next }, true);
    if (res && res.success) {
        state.customTerms = next;
        renderTermsList();
    }
}

// ---------- Favorite groups (F1) ----------

function renderGroupsList() {
    if (!elements.groupList) return;
    elements.groupList.textContent = '';
    if (!state.favoriteGroups.length) {
        const hint = document.createElement('div');
        hint.className = 'hint-text qx-hint term-empty';
        hint.textContent = '暂无收藏分组';
        elements.groupList.appendChild(hint);
        return;
    }
    state.favoriteGroups.forEach((group) => {
        const row = document.createElement('div');
        row.className = 'group-row';
        const text = document.createElement('span');
        text.className = 'term-row-text';
        text.textContent = `${group.name}（${group.count ?? 0}）`;
        row.appendChild(text);
        if (group.name !== '默认分组') {
            const del = document.createElement('button');
            del.type = 'button';
            del.className = 'small-icon-btn qx-icon-btn qx-icon-btn-sm qx-icon-btn-ghost';
            del.textContent = '×';
            del.title = '删除分组（同时删除组内收藏）';
            del.setAttribute('aria-label', '删除分组 ' + group.name);
            del.addEventListener('click', async () => {
                const ok = await showConfirm(
                    `确定删除分组“${group.name}”吗？组内收藏也会被删除。`, '删除分组');
                if (!ok) return;
                const res = await callApi('delete_favorite_group', group.id);
                if (res && res.success) {
                    showToast('分组已删除', 'success');
                    await refreshGroups();
                } else {
                    showToast((res && res.error) || '删除分组失败', 'error');
                }
            });
            row.appendChild(del);
        }
        elements.groupList.appendChild(row);
    });
}

async function refreshGroups() {
    await loadFavoriteGroups();
    renderGroupsList();
}

async function addGroup() {
    const name = (elements.groupNameInput.value || '').trim();
    if (!name) {
        showToast('请输入分组名称', 'error');
        return;
    }
    const res = await callApi('add_favorite_group', name);
    if (res && res.success) {
        elements.groupNameInput.value = '';
        showToast('分组已添加', 'success');
        await refreshGroups();
    } else {
        showToast((res && res.error) || '添加分组失败', 'error');
    }
}

// ---------- Logs (P2) ----------

export async function loadLogs() {
    const viewer = elements.logViewer;
    if (!viewer) return;
    try {
        const result = await callApi('get_logs', 300, state.logKeyword || '');
        if (result && result.success) {
            viewer.textContent = result.lines && result.lines.length ? result.lines.join('\n') : '（无日志）';
            viewer.scrollTop = viewer.scrollHeight;
        } else {
            viewer.textContent = '加载日志失败: ' + ((result && result.error) || '');
        }
    } catch (e) {
        viewer.textContent = '加载日志失败';
    }
}

function copyLogs() {
    const text = (elements.logViewer && elements.logViewer.textContent) || '';
    if (!text) return;
    callApi('copy_text', text).then((r) => {
        showToast(r && r.success ? '日志已复制' : '复制失败', r && r.success ? 'success' : 'error');
    });
}

async function clearLogs() {
    const ok = await showConfirm('确定清空应用日志吗？此操作不可撤销。', '清空日志');
    if (!ok) return;
    const res = await callApi('clear_logs');
    if (res && res.success) {
        showToast('日志已清空', 'success');
        loadLogs();
    } else {
        showToast((res && res.error) || '清空日志失败', 'error');
    }
}

// ---------- Backup / restore (F3) ----------

async function exportBackup() {
    try {
        const dlg = await callApi('save_file_dialog', '青欣翻译备份.zip');
        if (!dlg || !dlg.success) {
            if (dlg && dlg.cancelled) return;
            showToast('打开保存对话框失败', 'error');
            return;
        }
        const password = (elements.backupPassword && elements.backupPassword.value) || '';
        const result = await callApi('export_backup', dlg.path, password);
        if (result && result.success) {
            showToast('备份已导出: ' + result.path, 'success');
        } else {
            showToast('导出失败: ' + ((result && result.error) || ''), 'error');
        }
    } catch (e) {
        showToast('导出失败', 'error');
    }
}

async function restoreBackup() {
    try {
        const dlg = await callApi('open_file_dialog');
        if (!dlg || !dlg.success) {
            if (dlg && dlg.cancelled) return;
            showToast('打开文件对话框失败', 'error');
            return;
        }
        let password = (elements.backupPassword && elements.backupPassword.value) || '';
        let preview = await callApi('preview_backup', dlg.path, password);
        if (preview && !preview.success && preview.need_password) {
            const entered = await showPrompt('该备份使用密码加密，请输入备份密码：', '输入备份密码', '', { password: true });
            if (entered === null) return;
            password = entered;
            preview = await callApi('preview_backup', dlg.path, password);
        }
        if (!preview || !preview.success) {
            showToast('备份文件校验失败: ' + ((preview && preview.error) || '未知错误'), 'error', 5000);
            return;
        }
        const lines = ['恢复备份将覆盖当前配置和历史记录（当前文件会先备份为 .bak），并需重启应用生效。'];
        if (preview.password_protected) lines.push('该备份使用密码加密。');
        if (preview.changes && preview.changes.length) {
            lines.push('', '关键配置变化：');
            preview.changes.forEach((c) => lines.push(`${c.label}: ${c.current} → ${c.incoming}`));
        } else {
            lines.push('', '关键配置无变化。');
        }
        if (preview.has_history) {
            lines.push(`历史记录：将恢复 ${preview.history_count} 条。`);
        }
        if (preview.warnings && preview.warnings.length) {
            lines.push('', '提示：');
            preview.warnings.forEach((w) => lines.push('· ' + w));
        }
        lines.push('', '继续恢复？');
        const ok = await showConfirm(lines.join('\n'), '恢复备份');
        if (!ok) return;
        let result = await callApi('import_backup', dlg.path, password);
        if (result && !result.success && result.need_password) {
            const entered = await showPrompt('该备份使用密码加密，请输入备份密码：', '输入备份密码', '', { password: true });
            if (entered === null) return;
            result = await callApi('import_backup', dlg.path, entered);
        }
        if (result && result.success) {
            showToast('备份已恢复，请重启应用生效', 'success');
        } else {
            showToast('恢复失败: ' + ((result && result.error) || ''), 'error');
        }
    } catch (e) {
        showToast('恢复失败', 'error');
    }
}

// ---------- Load settings ----------

export async function loadSettings() {
    try {
        if (!state.providers.length) await loadProviders();
        const settings = await callApi('get_settings');
        if (!settings || settings.success === false) return;
        state.settings = settings;
        state.hasApiKey = !!settings.has_api_key;
        state.providerConfigs = (settings.provider_configs && typeof settings.provider_configs === 'object')
            ? settings.provider_configs : {};
        applyAppearance(settings);
        updateOnboardingFromSettings(settings);
        refreshTranslateModelPicker();

        // General
        elements.autoCopy.checked = settings.auto_copy !== false;
        elements.launchAtStartup.checked = settings.launch_at_startup === true;
        updateCloseBehaviorHighlight(settings.minimize_to_tray !== false);
        updateThemeModeHighlight(settings.theme || 'light');
        if (elements.fontSizeSelect) {
            const size = String(settings.font_size || 14);
            if (!Array.from(elements.fontSizeSelect.options).some((o) => o.value === size)) {
                const opt = document.createElement('option');
                opt.value = size;
                opt.textContent = size + 'px';
                elements.fontSizeSelect.appendChild(opt);
            }
            elements.fontSizeSelect.value = size;
        }
        if (elements.fontFamilySelect) {
            const family = settings.font_family || DEFAULT_FONT_STACK;
            const value = family === DEFAULT_FONT_STACK ? 'default' : family;
            if (!Array.from(elements.fontFamilySelect.options).some((o) => o.value === value)) {
                const opt = document.createElement('option');
                opt.value = value;
                opt.textContent = family;
                elements.fontFamilySelect.appendChild(opt);
            }
            elements.fontFamilySelect.value = value;
        }
        updateSelectionModeHighlight(settings.selection_display_mode || 'bubble');
        if (elements.hoverToggle) elements.hoverToggle.checked = settings.selection_hover_button !== false;
        if (elements.clipboardToggle) elements.clipboardToggle.checked = settings.clipboard_auto_translate === true;
        if (elements.bingFallbackToggle) elements.bingFallbackToggle.checked = settings.bing_fallback_enabled === true;
        if (elements.builtinTerminologyToggle) elements.builtinTerminologyToggle.checked = settings.use_builtin_terminology === true;
        if (elements.historyDedupeToggle) elements.historyDedupeToggle.checked = settings.history_dedupe !== false;
        if (elements.historyRetentionSelect) {
            const days = String(settings.history_retention_days || 0);
            if (!Array.from(elements.historyRetentionSelect.options).some((o) => o.value === days)) {
                const opt = document.createElement('option');
                opt.value = days;
                opt.textContent = days + ' 天';
                elements.historyRetentionSelect.appendChild(opt);
            }
            elements.historyRetentionSelect.value = days;
        }

        // Shortcuts
        elements.hotkey.value = settings.hotkey || '';
        elements.selectionHotkey.value = settings.selection_translate_hotkey || '';
        if (elements.screenshotHotkey) elements.screenshotHotkey.value = settings.screenshot_hotkey || '';

        // Translate mode & languages
        updateTranslateModeHighlight(settings.translate_mode || 'literal');
        setLanguageSelects(settings.source_lang, settings.target_lang);

        // Engine (multi-provider; never expose plaintext key)
        let providerId = (settings.provider_id && providerById(settings.provider_id))
            ? settings.provider_id : 'deepseek';
        if (!providerById(providerId)) providerId = 'deepseek';
        if (_expandedProviderId && !configuredProviderIds().includes(_expandedProviderId)) {
            _expandedProviderId = '';
        }
        renderProviderConfigList();
        if (_expandedProviderId) {
            applyProviderToForm(_expandedProviderId);
            const cfg = providerConfig(_expandedProviderId);
            const url = (cfg && cfg.api_url)
                || (settings.provider_id === _expandedProviderId ? (settings.api_url || '') : '');
            if (url && providerHasKey(_expandedProviderId)) {
                refreshModels((cfg && cfg.api_model) || null, { silent: true });
            }
        }
        if (settings.config_warnings && settings.config_warnings.length && !state._warnedConfig) {
            state._warnedConfig = true;
            showToast(settings.config_warnings.join(' '), 'error', 6000);
        }
        requestAnimationFrame(() => {
            positionSegmentedSlider('settings-tabs', 'settings-tabs-slider', '.settings-tab-btn.active');
        });

        // Terminology
        state.customTerms = (settings.custom_terminology || []).map((t) => ({
            source: t.source || '', target: t.target || '',
        }));
        renderTermsList();

        // Favorite groups
        await refreshGroups();

        // Logs (dev only)
        if (elements.logCard && elements.logCard.style.display !== 'none') {
            loadLogs();
        }
    } catch (error) {
        console.error('加载设置失败:', error);
    }
}

export function initSettings() {
    // Settings tabs (secondary navigation)
    const tabBtns = Array.from(document.querySelectorAll('.settings-tab-btn'));
    tabBtns.forEach((btn, index) => {
        btn.addEventListener('click', () => setSettingsTab(btn.dataset.settingsTab));
        btn.addEventListener('keydown', (e) => {
            if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
            e.preventDefault();
            const delta = e.key === 'ArrowRight' ? 1 : -1;
            const next = tabBtns[(index + delta + tabBtns.length) % tabBtns.length];
            if (!next) return;
            setSettingsTab(next.dataset.settingsTab);
            next.focus();
        });
    });
    setSettingsTab('general');

    // Selection mode pills
    document.querySelectorAll('.pill-group-btn').forEach((btn) => {
        btn.addEventListener('click', () => selectSelectionMode(btn.dataset.mode));
    });

    // Close window behavior segmented control
    document.querySelectorAll('.close-behavior-btn').forEach((btn) => {
        btn.addEventListener('click', () => selectCloseBehavior(btn.dataset.minimize === 'true'));
    });

    // Simple toggles
    const simpleCheckboxes = [
        [elements.autoCopy, 'auto_copy'],
        [elements.historyDedupeToggle, 'history_dedupe'],
        [elements.bingFallbackToggle, 'bing_fallback_enabled'],
        [elements.builtinTerminologyToggle, 'use_builtin_terminology'],
    ];
    simpleCheckboxes.forEach(([input, field]) => {
        if (!input) return;
        input.addEventListener('change', async () => {
            const prev = !input.checked;
            const res = await saveSettings({ [field]: input.checked }, true);
            if (!res || !res.success) input.checked = prev;
        });
    });

    if (elements.historyRetentionSelect) {
        elements.historyRetentionSelect.addEventListener('change', () => {
            saveSettings({ history_retention_days: parseInt(elements.historyRetentionSelect.value, 10) || 0 }, true);
        });
    }

    document.querySelectorAll('.theme-mode-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
            const mode = btn.dataset.themeMode;
            if (!['system', 'light', 'dark'].includes(mode) || mode === _currentThemeMode) return;
            const previous = _currentThemeMode;
            _currentThemeMode = mode;
            updateThemeModeHighlight();
            applyTheme(mode);
            const result = await saveSettings({ theme: mode }, true);
            if (!result || !result.success) {
                _currentThemeMode = previous;
                updateThemeModeHighlight();
                applyTheme(previous);
            }
        });
    });
    if (elements.fontSizeSelect) {
        elements.fontSizeSelect.addEventListener('change', async () => {
            const size = parseInt(elements.fontSizeSelect.value, 10) || 14;
            applyAppearance({ ...state.settings, font_size: size });
            await saveSettings({ font_size: size }, true);
        });
    }
    if (elements.fontFamilySelect) {
        elements.fontFamilySelect.addEventListener('change', async () => {
            const value = elements.fontFamilySelect.value;
            const family = value === 'default' ? DEFAULT_FONT_STACK : value;
            applyAppearance({ ...state.settings, font_family: family });
            await saveSettings({ font_family: family }, true);
        });
    }

    if (elements.hoverToggle) {
        elements.hoverToggle.addEventListener('change', async (e) => {
            const enable = e.target.checked;
            const saved = await saveSettings({ selection_hover_button: enable }, true);
            if (!saved || !saved.success) {
                e.target.checked = !enable;
                return;
            }
            await callApi('set_hover_button_enabled', enable);
        });
    }

    if (elements.clipboardToggle) {
        elements.clipboardToggle.addEventListener('change', async (e) => {
            const enable = e.target.checked;
            if (enable) {
                const ok = await showConfirm(
                    '开启后，应用会每 0.5 秒读取一次剪贴板，并将新复制的文本发送到你配置的翻译 API（若开启 Bing 降级，失败时可能发送至微软端点）。\n\n疑似密钥、验证码、长随机串会自动跳过；可在托盘菜单临时暂停。\n\n是否开启？',
                    '开启剪贴板自动翻译');
                if (!ok) {
                    e.target.checked = false;
                    return;
                }
            }
            const saved = await saveSettings({ clipboard_auto_translate: enable }, true);
            if (!saved || !saved.success) {
                e.target.checked = !enable;
                return;
            }
            await callApi('set_clipboard_monitor_enabled', enable);
        });
    }

    if (elements.launchAtStartup) {
        elements.launchAtStartup.addEventListener('change', async (e) => {
            const enable = e.target.checked;
            const result = await callApi('set_startup', enable);
            if (!result || !result.success) {
                e.target.checked = !enable;
                showToast((result && result.error) || '设置开机自启失败', 'error');
            } else {
                state.settings.launch_at_startup = enable;
            }
        });
    }

    if (elements.addProviderBtn) {
        elements.addProviderBtn.addEventListener('click', toggleAddProviderOptions);
    }
    if (elements.modelSelect) {
        elements.modelSelect.addEventListener('change', async () => {
            const pid = _expandedProviderId;
            const model = elements.modelSelect.value;
            renderModelPricing();
            if (!pid || !model) return;
            await saveProviderConfig(pid, collectProviderFormFields(pid, { api_model: model }), true);
        });
    }
    if (elements.refreshModelsBtn) {
        elements.refreshModelsBtn.addEventListener('click', () => {
            const current = elements.modelSelect ? elements.modelSelect.value : null;
            refreshModels(current, { silent: false });
        });
    }
    if (elements.testConnectionBtn) {
        elements.testConnectionBtn.addEventListener('click', testConnection);
    }
    if (elements.toggleKeyVisibility) {
        elements.toggleKeyVisibility.addEventListener('click', toggleApiKeyVisibility);
    }

    // API URL / Key input debounce (saved per expanded provider)
    if (elements.apiUrl) {
        const handler = () => {
            const pid = _expandedProviderId;
            const val = elements.apiUrl.value.trim();
            if (!pid || !val) return;
            clearTimeout(_saveTimers.apiUrl);
            _saveTimers.apiUrl = setTimeout(async () => {
                const res = await saveProviderConfig(pid, { api_url: val }, false);
                if (res && res.success && _expandedProviderId === pid) {
                    renderModelPricing();
                }
            }, 600);
        };
        elements.apiUrl.addEventListener('input', handler);
        elements.apiUrl.addEventListener('change', handler);
    }
    if (elements.apiKey) {
        const handler = () => {
            const pid = _expandedProviderId;
            const val = elements.apiKey.value;
            if (!pid || !val) return;
            _pendingKeyPids.add(pid);
            const snapshot = collectProviderFormFields(pid, { api_key: val });
            clearTimeout(_saveTimers.apiKey);
            _saveTimers.apiKey = setTimeout(async () => {
                const sameProvider = _expandedProviderId === pid;
                const fields = sameProvider
                    ? collectProviderFormFields(pid, { api_key: val })
                    : snapshot;
                const res = await saveProviderConfig(pid, fields, false);
                if (res && res.success) _pendingKeyPids.delete(pid);
            }, 700);
        };
        elements.apiKey.addEventListener('input', handler);
        elements.apiKey.addEventListener('change', handler);
    }

    // Hotkey inputs
    if (elements.hotkey) {
        elements.hotkey.addEventListener('click', () => startHotkeyRecording(elements.hotkey, 'hotkey'));
    }
    if (elements.selectionHotkey) {
        elements.selectionHotkey.addEventListener('click', () => startHotkeyRecording(elements.selectionHotkey, 'selection_translate_hotkey'));
    }
    if (elements.screenshotHotkey) {
        elements.screenshotHotkey.addEventListener('click', () => startHotkeyRecording(elements.screenshotHotkey, 'screenshot_hotkey'));
    }
    document.addEventListener('keydown', handleKeydown);

    // Terminology
    const termAdd = document.getElementById('term-add-btn');
    if (termAdd) termAdd.addEventListener('click', addTerm);
    [elements.termSourceInput, elements.termTargetInput].forEach((input) => {
        if (input) input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') { e.preventDefault(); addTerm(); }
        });
    });

    // Groups
    const groupAdd = document.getElementById('group-add-btn');
    if (groupAdd) groupAdd.addEventListener('click', addGroup);
    if (elements.groupNameInput) {
        elements.groupNameInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') { e.preventDefault(); addGroup(); }
        });
    }

    // Logs
    const logRefresh = document.getElementById('log-refresh');
    const logCopy = document.getElementById('log-copy');
    const logClear = document.getElementById('log-clear');
    const logSearch = document.getElementById('log-search');
    if (logRefresh) logRefresh.addEventListener('click', loadLogs);
    if (logCopy) logCopy.addEventListener('click', copyLogs);
    if (logClear) logClear.addEventListener('click', clearLogs);
    if (logSearch) {
        let timer;
        logSearch.addEventListener('input', () => {
            clearTimeout(timer);
            timer = setTimeout(() => {
                state.logKeyword = logSearch.value.trim();
                loadLogs();
            }, 400);
        });
    }

    // Backup
    const backupBtn = document.getElementById('backup-btn');
    const restoreBtn = document.getElementById('restore-btn');
    if (backupBtn) backupBtn.addEventListener('click', exportBackup);
    if (restoreBtn) restoreBtn.addEventListener('click', restoreBackup);
}
