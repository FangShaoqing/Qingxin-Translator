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
} from './translate.js';

let _currentSelectionMode = 'bubble';
let _currentThemeMode = 'light';
let _saveTimers = {};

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
            if (elements.apiKeyStatus) {
                elements.apiKeyStatus.textContent = 'API Key 已保存';
            }
        }
        if (showNotification) showToast('设置已保存', 'success');
        return result;
    } catch (error) {
        const msg = error && error.message ? error.message : '未知错误';
        showToast('设置保存失败: ' + msg, 'error', 4000);
        return { success: false, error: msg };
    }
}

async function refreshModels(selectModel = null, opts = {}) {
    const silent = !!opts.silent;
    const apiUrl = elements.apiUrl ? elements.apiUrl.value.trim() : '';
    const apiKey = elements.apiKey ? elements.apiKey.value : '';
    if (!apiUrl) return;
    const previousModel = elements.modelSelect.value;
    try {
        const result = await callApi('get_models', apiUrl, apiKey);
        if (result && result.success && result.models) {
            elements.modelSelect.textContent = '';
            const placeholder = document.createElement('option');
            placeholder.value = '';
            placeholder.textContent = '请选择模型';
            elements.modelSelect.appendChild(placeholder);
            result.models.forEach((model) => {
                const option = document.createElement('option');
                option.value = model.id;
                option.textContent = model.id;
                elements.modelSelect.appendChild(option);
            });
            let fallback = false;
            if (selectModel && result.models.some((m) => m.id === selectModel)) {
                elements.modelSelect.value = selectModel;
            } else if (result.models.length > 0) {
                elements.modelSelect.value = result.models[0].id;
                fallback = true;
            }
            const changed = elements.modelSelect.value && elements.modelSelect.value !== previousModel;
            if (changed) {
                await saveSettings({ api_model: elements.modelSelect.value }, false);
            }
            if (!silent && fallback && selectModel && selectModel !== elements.modelSelect.value) {
                showToast(`原模型 ${selectModel} 已不可用，已切换为 ${elements.modelSelect.value}`, 'error', 5000);
            }
        } else if (!silent && result && !result.success) {
            showToast(result.error || '获取模型列表失败', 'error');
        }
    } catch (error) {
        if (!silent) console.error('获取模型列表失败:', error);
    }
}

async function testConnection() {
    const apiUrl = elements.apiUrl ? elements.apiUrl.value.trim() : '';
    const apiKey = elements.apiKey ? elements.apiKey.value : '';
    const model = elements.modelSelect ? elements.modelSelect.value : '';
    if (!apiUrl || !model || (!apiKey && !state.hasApiKey)) {
        showToast('请填写完整的 API 配置（URL、API Key、模型）', 'error');
        return;
    }
    try {
        const result = await callApi('test_connection', apiUrl, apiKey, model);
        if (result && result.success) {
            showToast(result.message || '连接测试成功', 'success');
            updateOnboardingFromSettings({ ...state.settings, has_api_key: state.hasApiKey || !!apiKey });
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
        const settings = await callApi('get_settings');
        if (!settings || settings.success === false) return;
        state.settings = settings;
        state.hasApiKey = !!settings.has_api_key;
        applyAppearance(settings);
        updateOnboardingFromSettings(settings);

        // General
        elements.autoCopy.checked = settings.auto_copy !== false;
        elements.minimizeToTray.checked = settings.minimize_to_tray !== false;
        elements.launchAtStartup.checked = settings.launch_at_startup === true;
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

        // Engine (never expose plaintext key)
        elements.apiUrl.value = settings.api_url || '';
        elements.apiKey.value = '';
        elements.apiKey.placeholder = state.hasApiKey
            ? `已保存 ${settings.api_key_masked || '••••••••'}`
            : '请输入 API Key';
        if (elements.apiKeyStatus) {
            elements.apiKeyStatus.textContent = state.hasApiKey
                ? `已保存密钥：${settings.api_key_masked || '••••••••'}`
                : '尚未配置 API Key';
        }
        if (settings.config_warnings && settings.config_warnings.length && !state._warnedConfig) {
            state._warnedConfig = true;
            showToast(settings.config_warnings.join(' '), 'error', 6000);
        }

        // Models
        if (elements.modelSelect) {
            elements.modelSelect.textContent = '';
            const placeholder = document.createElement('option');
            placeholder.value = '';
            placeholder.textContent = settings.api_model || '请选择模型';
            elements.modelSelect.appendChild(placeholder);
            if (settings.api_model) {
                const saved = document.createElement('option');
                saved.value = settings.api_model;
                saved.textContent = settings.api_model;
                elements.modelSelect.appendChild(saved);
                elements.modelSelect.value = settings.api_model;
            }
        }
        if (settings.api_url && state.hasApiKey) {
            await refreshModels(settings.api_model, { silent: true });
        }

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
    // Selection mode pills
    document.querySelectorAll('.pill-group-btn').forEach((btn) => {
        btn.addEventListener('click', () => selectSelectionMode(btn.dataset.mode));
    });

    // Simple toggles
    const simpleCheckboxes = [
        [elements.autoCopy, 'auto_copy'],
        [elements.minimizeToTray, 'minimize_to_tray'],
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

    if (elements.modelSelect) {
        elements.modelSelect.addEventListener('change', () => {
            saveSettings({ api_model: elements.modelSelect.value }, true);
        });
    }
    if (elements.refreshModelsBtn) {
        elements.refreshModelsBtn.addEventListener('click', () => refreshModels());
    }
    if (elements.testConnectionBtn) {
        elements.testConnectionBtn.addEventListener('click', testConnection);
    }
    if (elements.toggleKeyVisibility) {
        elements.toggleKeyVisibility.addEventListener('click', toggleApiKeyVisibility);
    }

    // API URL / Key input debounce
    if (elements.apiUrl) {
        const handler = () => {
            clearTimeout(_saveTimers.apiUrl);
            _saveTimers.apiUrl = setTimeout(() => {
                const val = elements.apiUrl.value.trim();
                if (val) saveSettings({ api_url: val }, false);
            }, 600);
        };
        elements.apiUrl.addEventListener('input', handler);
        elements.apiUrl.addEventListener('change', handler);
    }
    if (elements.apiKey) {
        const handler = () => {
            clearTimeout(_saveTimers.apiKey);
            _saveTimers.apiKey = setTimeout(() => {
                const val = elements.apiKey.value;
                if (val) saveSettings({ api_key: val }, false);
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
