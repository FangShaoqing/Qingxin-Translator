/**
 * Qingxin Translator - History & favorites page (F1)
 */

import { state, elements } from './state.js';
import { callApi } from './api.js';
import { showToast, showConfirm } from './ui.js';
import { initSelects } from './components.js';

const HISTORY_COPY_ICON = `
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
        <rect x="9" y="9" width="13" height="13" rx="2" ry="2"/>
        <path d="M5 15H4a2 2 0 01-2-2V4a2 2 0 012-2h9a2 2 0 012 2v1"/>
    </svg>`;
const HISTORY_DELETE_ICON = `
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
        <polyline points="3 6 5 6 21 6"/>
        <path d="M19 6v14a2 2 0 01-2 2H7a2 2 0 01-2-2V6m3 0V4a2 2 0 012-2h4a2 2 0 012 2v2"/>
        <line x1="10" y1="11" x2="10" y2="17"/>
        <line x1="14" y1="11" x2="14" y2="17"/>
    </svg>`;
const HISTORY_STAR_ICON = `
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
        <polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>
    </svg>`;

let _searchTimer = null;

export function formatTime(isoString) {
    try {
        const date = new Date(isoString);
        return date.toLocaleString('zh-CN', {
            year: 'numeric', month: '2-digit', day: '2-digit',
            hour: '2-digit', minute: '2-digit',
        });
    } catch (e) {
        return isoString || '';
    }
}

function createActionButton(className, action, label, iconSvg, active = false) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'history-action-btn qx-icon-btn qx-icon-btn-sm qx-icon-btn-ghost ' + className + (active ? ' active' : '');
    btn.dataset.action = action;
    btn.title = label;
    btn.setAttribute('aria-label', label);
    btn.innerHTML = iconSvg; // static trusted SVG only
    return btn;
}

export function renderHistoryList(records) {
    state.historyRecords = Array.isArray(records) ? records : [];
    elements.historyList.textContent = '';

    if (state.historyRecords.length === 0) {
        const empty = document.createElement('div');
        empty.className = 'empty-state';
        const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        icon.setAttribute('class', 'empty-state-icon');
        icon.setAttribute('viewBox', '0 0 24 24');
        icon.setAttribute('fill', 'none');
        icon.setAttribute('stroke', 'currentColor');
        icon.setAttribute('stroke-width', '1.5');
        icon.innerHTML = '<path d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/>';
        const text = document.createElement('div');
        text.className = 'empty-state-text';
        text.textContent = state.favoriteGroupId ? '该分组暂无收藏' : (state.favoritesOnly ? '暂无收藏记录' : '暂无历史记录');
        empty.appendChild(icon);
        empty.appendChild(text);
        elements.historyList.appendChild(empty);
        return;
    }

    const fragment = document.createDocumentFragment();
    state.historyRecords.forEach((record, index) => {
        const item = document.createElement('div');
        item.className = 'history-item qx-card';
        item.dataset.id = String(record.id);
        // Stagger the first screenful for a soft list unfold.
        item.style.animationDelay = Math.min(index, 10) * 22 + 'ms';

        const header = document.createElement('div');
        header.className = 'history-item-header';
        const time = document.createElement('span');
        time.className = 'history-time';
        time.textContent = formatTime(record.created_at);
        header.appendChild(time);
        if (record.engine === 'bing') {
            const engine = document.createElement('span');
            engine.className = 'history-engine-badge qx-badge';
            engine.textContent = 'Bing';
            header.appendChild(engine);
        }
        if (record.is_favorited) {
            const favBadge = document.createElement('span');
            favBadge.className = 'history-engine-badge history-fav-badge qx-badge';
            favBadge.textContent = '已收藏';
            header.appendChild(favBadge);
        }

        const original = document.createElement('div');
        original.className = 'history-original';
        original.textContent = record.source_text ?? '';

        const translated = document.createElement('div');
        translated.className = 'history-translated';
        translated.textContent = record.translated_text ?? '';

        const actions = document.createElement('div');
        actions.className = 'history-actions';
        if (record.is_favorited && state.favoriteGroups.length > 0) {
            const groupSelect = document.createElement('select');
            groupSelect.className = 'qx-select qx-select-sm history-group-select';
            groupSelect.setAttribute('aria-label', '收藏分组');
            state.favoriteGroups.forEach((group) => {
                const opt = document.createElement('option');
                opt.value = String(group.id);
                opt.textContent = group.name;
                if (String(group.id) === String(record.group_id)) opt.selected = true;
                groupSelect.appendChild(opt);
            });
            groupSelect.addEventListener('change', () => {
                changeFavoriteGroup(record, groupSelect.value);
            });
            actions.appendChild(groupSelect);
        }
        actions.appendChild(createActionButton('copy-btn', 'copy', '复制译文', HISTORY_COPY_ICON));
        actions.appendChild(createActionButton(
            'history-star-btn', 'favorite',
            record.is_favorited ? '取消收藏' : '收藏',
            HISTORY_STAR_ICON, !!record.is_favorited));
        actions.appendChild(createActionButton('delete-btn', 'delete', '删除', HISTORY_DELETE_ICON));

        item.appendChild(header);
        item.appendChild(original);
        item.appendChild(translated);
        item.appendChild(actions);
        fragment.appendChild(item);
    });
    elements.historyList.appendChild(fragment);
    initSelects(elements.historyList);
}

export async function loadHistory() {
    const keyword = elements.searchInput ? elements.searchInput.value.trim() : '';
    try {
        if (!state.favoriteGroups.length) await loadFavoriteGroups();
        if (state.favoriteGroupId) {
            const res = await callApi('get_favorites', keyword, Number(state.favoriteGroupId));
            const favorites = (res && res.favorites) || [];
            const mapped = favorites.map((f) => ({
                ...f,
                is_favorited: true,
                _favoriteOnly: true,
                favoriteId: f.id,
                id: 'f' + f.id,
            }));
            renderHistoryList(mapped);
        } else {
            const records = await callApi('get_history', keyword || null, !!state.favoritesOnly);
            renderHistoryList(Array.isArray(records) ? records : []);
        }
    } catch (error) {
        console.error('加载历史记录失败:', error);
    }
}

async function copyHistoryText(text) {
    try {
        await navigator.clipboard.writeText(text || '');
        showToast('已复制到剪贴板', 'success');
    } catch (error) {
        const r = await callApi('copy_text', text || '');
        showToast(r && r.success ? '已复制到剪贴板' : '复制失败', r && r.success ? 'success' : 'error');
    }
}

async function toggleFavorite(record) {
    try {
        const groupId = state.favoriteGroupId ? Number(state.favoriteGroupId) : null;
        const result = await callApi(
            'toggle_favorite',
            record.source_text || '',
            record.translated_text || '',
            record.source_lang || '',
            record.target_lang || '',
            groupId,
        );
        if (result && result.success) {
            showToast(result.favorited ? '已收藏' : '已取消收藏', 'success');
            if (result.favorited) await loadFavoriteGroups();
            await loadHistory();
        } else {
            showToast((result && result.error) || '收藏操作失败', 'error');
        }
    } catch (e) {
        showToast('收藏操作失败', 'error');
    }
}

async function changeFavoriteGroup(record, groupId) {
    try {
        const result = await callApi('update_favorite_group', record.source_text || '', Number(groupId));
        if (result && result.success) {
            showToast('分组已更新', 'success');
            await loadFavoriteGroups();
        } else {
            showToast((result && result.error) || '修改分组失败', 'error');
        }
        await loadHistory();
    } catch (e) {
        showToast('修改分组失败', 'error');
        await loadHistory();
    }
}

async function deleteRecord(record) {
    try {
        let result;
        if (record._favoriteOnly) {
            result = await callApi('remove_favorite', record.favoriteId, null);
        } else {
            result = await callApi('delete_history', Number(record.id));
        }
        if (result && result.success) {
            showToast(record._favoriteOnly ? '已取消收藏' : '已删除', 'success');
            await loadHistory();
        } else {
            showToast((result && result.error) || '删除失败', 'error');
        }
    } catch (e) {
        showToast('删除失败', 'error');
    }
}

async function handleHistoryListClick(e) {
    const btn = e.target.closest('.history-action-btn');
    if (!btn) return;
    const item = btn.closest('.history-item');
    if (!item) return;
    const record = state.historyRecords.find((r) => String(r.id) === item.dataset.id);
    if (!record) return;
    if (btn.dataset.action === 'copy') {
        copyHistoryText(record.translated_text || '');
    } else if (btn.dataset.action === 'favorite') {
        toggleFavorite(record);
    } else if (btn.dataset.action === 'delete') {
        deleteRecord(record);
    }
}

async function clearHistory() {
    const confirmed = await showConfirm('确定要清空所有历史记录吗？收藏夹不受影响。此操作不可撤销。', '清空历史');
    if (!confirmed) return;
    try {
        const result = await callApi('clear_history');
        if (result && result.success) {
            showToast('已清空历史记录', 'success');
            loadHistory();
        } else {
            showToast((result && result.error) || '清空失败', 'error');
        }
    } catch (e) {
        showToast('清空失败', 'error');
    }
}

export async function loadFavoriteGroups() {
    try {
        const result = await callApi('get_favorite_groups');
        state.favoriteGroups = (result && result.groups) || [];
    } catch (e) {
        state.favoriteGroups = [];
    }
    const select = elements.favoriteGroupFilter;
    if (select) {
        const current = select.value;
        select.textContent = '';
        const all = document.createElement('option');
        all.value = '';
        all.textContent = '全部分组';
        select.appendChild(all);
        state.favoriteGroups.forEach((group) => {
            const opt = document.createElement('option');
            opt.value = String(group.id);
            opt.textContent = group.name;
            select.appendChild(opt);
        });
        select.value = current;
        if (select.value !== current) {
            select.value = '';
            state.favoriteGroupId = '';
        }
    }
}

export function initHistory() {
    loadFavoriteGroups();
    elements.historyList.addEventListener('click', handleHistoryListClick);
    elements.clearBtn.addEventListener('click', clearHistory);
    elements.searchInput.addEventListener('input', () => {
        clearTimeout(_searchTimer);
        _searchTimer = setTimeout(loadHistory, 300);
    });
    if (elements.favoritesFilterBtn) {
        elements.favoritesFilterBtn.addEventListener('click', () => {
            state.favoritesOnly = !state.favoritesOnly;
            elements.favoritesFilterBtn.classList.toggle('active', state.favoritesOnly);
            elements.favoritesFilterBtn.setAttribute('aria-pressed', String(state.favoritesOnly));
            loadHistory();
        });
    }
    if (elements.favoriteGroupFilter) {
        elements.favoriteGroupFilter.addEventListener('change', () => {
            state.favoriteGroupId = elements.favoriteGroupFilter.value;
            loadHistory();
        });
    }
}
