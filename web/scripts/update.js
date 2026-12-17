/**
 * Qingxin Translator - Update flow (F4)
 * 更新提示条、应用内下载进度弹窗与覆盖安装确认。
 */

import { state, elements } from './state.js';
import { callApi } from './api.js';
import { showToast, resizeModalWindow } from './ui.js';

let modal = null;
let modalMode = 'idle';
let modalPrevWinH = null;
let modalResizeObserver = null;
let actionHandlers = { primary: null, secondary: null };

function getModalEls() {
    if (modal) return modal;
    const overlay = document.getElementById('update-modal');
    if (!overlay) return null;
    modal = {
        overlay,
        dialog: overlay.querySelector('.update-dialog'),
        icon: document.getElementById('update-modal-icon'),
        iconDownload: document.getElementById('update-icon-download'),
        iconCheck: document.getElementById('update-icon-check'),
        iconAlert: document.getElementById('update-icon-alert'),
        title: document.getElementById('update-title'),
        message: document.getElementById('update-message'),
        notes: document.getElementById('update-notes'),
        progress: document.getElementById('update-progress'),
        track: document.getElementById('update-progress-track'),
        fill: document.getElementById('update-progress-fill'),
        percent: document.getElementById('update-progress-percent'),
        size: document.getElementById('update-progress-size'),
        status: document.getElementById('update-progress-status'),
        actions: document.getElementById('update-actions'),
        secondary: document.getElementById('update-secondary-btn'),
        primary: document.getElementById('update-primary-btn'),
    };
    return modal;
}

function setUpdateBarVisible(visible) {
    const bar = document.getElementById('update-bar');
    if (bar) bar.classList.toggle('hidden', !visible);
}

function showUpdateBarForCurrentInfo() {
    const info = state.updateInfo;
    if (!info) return;
    const text = document.getElementById('update-bar-text');
    if (text) {
        text.textContent = `发现新版本 v${info.version}`;
    }
    setUpdateBarVisible(true);
}

function formatBytes(bytes) {
    const n = Math.max(0, Number(bytes) || 0);
    if (n < 1024) return `${Math.round(n)} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function formatSpeed(bytesPerSec) {
    const n = Number(bytesPerSec) || 0;
    if (n <= 0) return '';
    return `${formatBytes(n)}/s`;
}

function formatReleaseNotes(text) {
    return String(text || '')
        .split(/\r?\n/)
        .map((line) => line
            .replace(/^#{1,6}\s+/, '')
            .replace(/^[-*]\s+/, '• ')
            .replace(/\*\*(.+?)\*\*/g, '$1'))
        .join('\n')
        .trim();
}

function setModalIcon(kind) {
    const m = getModalEls();
    if (!m) return;
    m.icon.classList.toggle('modal-icon-info', kind === 'download');
    m.icon.classList.toggle('modal-icon-success', kind === 'check');
    m.iconDownload.classList.toggle('hidden', kind !== 'download');
    m.iconCheck.classList.toggle('hidden', kind !== 'check');
    m.iconAlert.classList.toggle('hidden', kind !== 'alert');
}

function setActions(secondary, primary) {
    const m = getModalEls();
    if (!m) return;
    actionHandlers = {
        primary: primary && primary.handler ? primary.handler : null,
        secondary: secondary && secondary.handler ? secondary.handler : null,
    };
    const hasAny = !!(secondary || primary);
    m.actions.classList.toggle('hidden', !hasAny);
    if (secondary) {
        m.secondary.classList.remove('hidden');
        m.secondary.textContent = secondary.label;
        m.secondary.disabled = false;
    } else {
        m.secondary.classList.add('hidden');
    }
    if (primary) {
        m.primary.classList.remove('hidden');
        m.primary.textContent = primary.label;
        m.primary.disabled = false;
    } else {
        m.primary.classList.add('hidden');
    }
}

function focusPrimary() {
    const m = getModalEls();
    if (!m) return;
    const target = (!m.primary.classList.contains('hidden') && !m.primary.disabled)
        ? m.primary
        : m.dialog;
    try { target.focus(); } catch (e) {}
}

function openModal() {
    const m = getModalEls();
    if (!m) return;
    if (m.overlay.classList.contains('show')) return;
    modalPrevWinH = window.innerHeight;
    m.overlay.classList.add('show');
    modalResizeObserver = resizeModalWindow(m.overlay, modalPrevWinH);
    focusPrimary();
}

function closeModal() {
    const m = getModalEls();
    if (!m) return;
    const previousMode = modalMode;
    m.overlay.classList.remove('show');
    if (modalResizeObserver) {
        modalResizeObserver.disconnect();
        modalResizeObserver = null;
    }
    const prevH = modalPrevWinH;
    modalPrevWinH = null;
    modalMode = 'idle';
    actionHandlers = { primary: null, secondary: null };
    if (prevH) {
        try {
            if (window.pywebview && window.pywebview.api && window.pywebview.api.resize) {
                window.pywebview.api.resize(520, prevH);
            }
        } catch (e) {}
    }
    if (previousMode !== 'installing' && state.updateInfo) {
        showUpdateBarForCurrentInfo();
    }
}

function resetProgress(statusText, indeterminate) {
    const m = getModalEls();
    if (!m) return;
    m.progress.classList.remove('hidden');
    m.track.classList.toggle('indeterminate', !!indeterminate);
    m.fill.style.width = '';
    m.track.setAttribute('aria-valuenow', '0');
    m.percent.classList.remove('hidden');
    m.percent.textContent = '0%';
    m.size.textContent = '';
    m.status.textContent = statusText || '';
}

function hideProgress() {
    const m = getModalEls();
    if (!m) return;
    m.progress.classList.add('hidden');
    m.track.classList.remove('indeterminate');
    m.fill.style.width = '0%';
}

function renderAvailable(info) {
    const m = getModalEls();
    if (!m) return;
    modalMode = 'available';
    setModalIcon('download');
    m.title.textContent = `发现新版本 v${info.version}`;
    const cur = info.current_version ? `当前版本 v${info.current_version}` : '';
    m.message.textContent = cur
        ? `${cur}，新版本 v${info.version} 已发布。`
        : `新版本 v${info.version} 已发布。`;
    if (info.notes && info.notes.trim()) {
        m.notes.textContent = formatReleaseNotes(info.notes);
        m.notes.classList.remove('hidden');
    } else {
        m.notes.classList.add('hidden');
    }
    hideProgress();
    setActions(
        { label: '稍后再说', handler: () => closeModal() },
        { label: '下载更新', handler: () => startDownloadFlow() }
    );
    openModal();
    focusPrimary();
}

function renderFallback(info) {
    const m = getModalEls();
    if (!m) return;
    modalMode = 'fallback';
    setModalIcon('alert');
    m.title.textContent = '需要手动更新';
    const reason = (info && info.error) || '当前版本暂不提供应用内更新，请前往 GitHub 手动下载安装包。';
    const versionText = info && info.version ? `新版本 v${info.version} 已发布。\n` : '';
    m.message.textContent = `${versionText}${reason}`;
    m.notes.classList.add('hidden');
    hideProgress();
    setActions(
        { label: '关闭', handler: () => closeModal() },
        info && info.manual_url
            ? { label: '前往 GitHub 下载', handler: () => openManualDownload() }
            : null
    );
    openModal();
    focusPrimary();
}

function renderError({ title, message, secondary, primary }) {
    const m = getModalEls();
    if (!m) return;
    modalMode = 'error';
    setModalIcon('alert');
    m.title.textContent = title || '更新失败';
    m.message.textContent = message || '发生未知错误';
    m.notes.classList.add('hidden');
    hideProgress();
    setActions(secondary || null, primary || null);
    openModal();
    focusPrimary();
}

function renderReady() {
    const m = getModalEls();
    if (!m) return;
    modalMode = 'ready';
    setModalIcon('check');
    const info = state.updateInfo || {};
    const version = info.version ? `v${info.version}` : '新版本';
    m.title.textContent = '更新已就绪';
    m.message.textContent = `${version} 已下载完成并通过完整性校验。\n是否立即覆盖安装并重启应用？`;
    m.notes.classList.add('hidden');
    hideProgress();
    setActions(
        { label: '稍后安装', handler: () => installLater() },
        { label: '立即安装并重启', handler: () => installNow() }
    );
    openModal();
    focusPrimary();
}

function downloadErrorSecondaryAction() {
    const info = state.updateInfo;
    if (info && info.manual_url) {
        return { label: '手动下载', handler: () => openManualDownload() };
    }
    return { label: '关闭', handler: () => closeModal() };
}

async function openManualDownload() {
    const info = state.updateInfo;
    if (!info || !info.manual_url) {
        showToast('暂无手动下载地址', 'error');
        return;
    }
    const result = await callApi('open_download_page', info.manual_url);
    if (result && result.success) {
        closeModal();
    } else {
        showToast('无法打开下载页面', 'error');
    }
}

async function startDownloadFlow() {
    const info = state.updateInfo;
    if (!info) return;
    if (info.can_auto_update === false || !info.download_url) {
        renderFallback(info);
        return;
    }
    const m = getModalEls();
    if (!m) return;
    modalMode = 'downloading';
    setUpdateBarVisible(false);
    setModalIcon('download');
    m.title.textContent = `正在下载 v${info.version}`;
    m.message.textContent = '安装包正在下载，完成后可选择立即覆盖安装并重启。';
    m.notes.classList.add('hidden');
    resetProgress('正在连接下载服务器…', true);
    m.percent.textContent = '';
    setActions({ label: '取消下载', handler: () => cancelDownload() }, null);
    openModal();
    focusPrimary();
    const result = await callApi('download_update');
    if (modalMode !== 'downloading') return;
    if (!result || !result.success) {
        renderError({
            title: '更新下载失败',
            message: `${(result && result.error) || '下载启动失败'}\n\n请检查网络后重试，或手动下载安装包。`,
            secondary: downloadErrorSecondaryAction(),
            primary: { label: '重试下载', handler: () => startDownloadFlow() },
        });
    }
}

async function cancelDownload() {
    if (modalMode !== 'downloading') return;
    const m = getModalEls();
    modalMode = 'cancelling';
    if (m) {
        m.secondary.disabled = true;
        m.secondary.textContent = '正在取消…';
        m.status.textContent = '正在取消下载…';
    }
    const result = await callApi('cancel_update_download');
    if (!result || !result.success) {
        if (modalMode === 'cancelling') closeModal();
    }
}

async function installNow() {
    if (modalMode !== 'ready' && modalMode !== 'error') return;
    const m = getModalEls();
    if (!m) return;
    modalMode = 'installing';
    setModalIcon('download');
    m.title.textContent = '正在安装更新';
    m.message.textContent = '应用即将关闭，安装完成后会自动重新启动。';
    m.notes.classList.add('hidden');
    m.progress.classList.remove('hidden');
    m.track.classList.add('indeterminate');
    m.fill.style.width = '';
    m.percent.textContent = '';
    m.size.textContent = '';
    m.status.textContent = '正在启动安装程序…';
    setActions(null, null);
    focusPrimary();
    const result = await callApi('install_update', true);
    if (modalMode !== 'installing') return;
    if (!result || !result.success) {
        renderError({
            title: '安装启动失败',
            message: `${(result && result.error) || '启动安装程序失败'}\n\n请重试，或选择稍后安装。`,
            secondary: { label: '稍后安装', handler: () => installLater() },
            primary: { label: '重试安装', handler: () => installNow() },
        });
    }
}

async function installLater() {
    if (modalMode !== 'ready' && modalMode !== 'error') return;
    const m = getModalEls();
    if (!m) return;
    m.primary.disabled = true;
    m.secondary.disabled = true;
    const result = await callApi('install_update', false);
    if (!result || !result.success) {
        m.primary.disabled = false;
        m.secondary.disabled = false;
        showToast('设置稍后安装失败: ' + ((result && result.error) || '未知错误'), 'error');
        return;
    }
    state.updateInfo = null;
    closeModal();
    showToast('将在退出应用时自动安装', 'success');
}

window.__onUpdateDownloadProgress = function (payload) {
    if (!modal || modalMode !== 'downloading' || !payload) return;
    const m = modal;
    const phase = payload.phase;
    if (phase === 'connecting') {
        const attempt = Number(payload.attempt) || 1;
        const maxAttempts = Number(payload.max_attempts) || 0;
        resetProgress(
            attempt > 1 && maxAttempts
                ? `连接中断，正在重试（${attempt}/${maxAttempts}）…`
                : '正在连接下载服务器…',
            true
        );
        m.percent.textContent = '';
        m.secondary.disabled = false;
        m.secondary.textContent = '取消下载';
        return;
    }
    if (phase === 'verifying') {
        m.track.classList.remove('indeterminate');
        m.fill.style.width = '100%';
        m.track.setAttribute('aria-valuenow', '100');
        m.percent.textContent = '100%';
        m.size.textContent = payload.downloaded ? formatBytes(payload.downloaded) : '';
        m.status.textContent = '正在校验安装包完整性…';
        m.secondary.disabled = true;
        m.secondary.textContent = '校验中…';
        return;
    }
    if (phase !== 'downloading') return;

    const downloaded = Math.max(0, Number(payload.downloaded) || 0);
    const total = Math.max(0, Number(payload.total) || 0);
    let percent = payload.percent;
    if (percent === null || percent === undefined) {
        percent = total > 0 ? Math.floor(downloaded * 100 / total) : null;
    } else {
        percent = Number(percent);
    }
    if (percent === null || !Number.isFinite(percent)) {
        m.track.classList.add('indeterminate');
        m.fill.style.width = '';
        m.percent.textContent = formatBytes(downloaded);
        m.size.textContent = total > 0 ? `共 ${formatBytes(total)}` : '';
    } else {
        percent = Math.max(0, Math.min(100, Math.round(percent)));
        m.track.classList.remove('indeterminate');
        m.fill.style.width = `${percent}%`;
        m.track.setAttribute('aria-valuenow', String(percent));
        m.percent.textContent = `${percent}%`;
        const sizeText = total > 0
            ? `${formatBytes(downloaded)} / ${formatBytes(total)}`
            : formatBytes(downloaded);
        const speedText = formatSpeed(payload.speed);
        m.size.textContent = speedText ? `${sizeText} · ${speedText}` : sizeText;
    }
    m.status.textContent = '正在下载更新安装包…';
    if (m.secondary.disabled && m.secondary.textContent === '校验中…') {
        m.secondary.disabled = false;
        m.secondary.textContent = '取消下载';
    }
};

window.__onUpdateDownloaded = function (installerPath) {
    if (!modal || modalMode === 'idle') return;
    if (modalMode !== 'downloading') return;
    renderReady();
};

window.__onUpdateDownloadFailed = function (errorMsg) {
    if (!modal || modalMode !== 'downloading') return;
    renderError({
        title: '更新下载失败',
        message: `${errorMsg || '未知错误'}\n\n请检查网络后重试，或手动下载安装包。`,
        secondary: downloadErrorSecondaryAction(),
        primary: { label: '重试下载', handler: () => startDownloadFlow() },
    });
};

window.__onUpdateDownloadCancelled = function () {
    if (!modal || modalMode !== 'cancelling') return;
    closeModal();
    showToast('已取消下载', 'info', 2200);
};

export async function loadAppInfo() {
    try {
        const info = await callApi('get_app_info');
        if (info && info.version) {
            if (elements.appVersion) elements.appVersion.textContent = '当前版本：v' + info.version;
            state.appInfo = info;
            if (info.is_dev === false && elements.logCard) {
                elements.logCard.style.display = 'none';
            }
        }
        return info;
    } catch (e) {
        return null;
    }
}

export async function checkForUpdate(manual = false) {
    if (state._checkingUpdate) return;
    state._checkingUpdate = true;
    if (elements.checkUpdateBtn) {
        elements.checkUpdateBtn.disabled = true;
        elements.checkUpdateBtn.textContent = '检查中...';
    }
    try {
        const result = await callApi('check_update', !!manual);
        if (result && result.has_update) {
            state.updateInfo = result;
            const text = document.getElementById('update-bar-text');
            if (text) text.textContent = `发现新版本 v${result.version}`;
            setUpdateBarVisible(true);
            if (manual) {
                if (result.can_auto_update === false || !result.download_url) {
                    renderFallback(result);
                } else {
                    renderAvailable(result);
                }
            }
        } else if (result && (result.message || result.error)) {
            const msg = result.message || result.error;
            if (manual) {
                showToast(msg, 'error', 4500);
            }
        } else if (manual) {
            const ver = (result && result.current_version) || (result && result.latest_version) || '';
            const msg = ver ? `当前已是最新版本 v${ver}` : '当前已是最新版本';
            showToast(msg, 'success', 2500);
        }
    } catch (e) {
        if (manual) {
            showToast('检查更新失败，请检查网络后重试', 'error');
        }
    } finally {
        state._checkingUpdate = false;
        if (elements.checkUpdateBtn) {
            elements.checkUpdateBtn.disabled = false;
            elements.checkUpdateBtn.textContent = '检查更新';
        }
    }
}

function dismissUpdateBar() {
    setUpdateBarVisible(false);
    state.updateInfo = null;
}

async function startUpdateInstall() {
    const info = state.updateInfo;
    if (!info) return;
    if (info.can_auto_update === false || !info.download_url) {
        renderFallback(info);
        return;
    }
    await startDownloadFlow();
}

function onPrimaryClick() {
    const handler = actionHandlers.primary;
    if (handler) handler();
}

function onSecondaryClick() {
    const handler = actionHandlers.secondary;
    if (handler) handler();
}

function isClosableModal() {
    return modalMode === 'available' || modalMode === 'fallback' || modalMode === 'error';
}

export function initUpdate() {
    const m = getModalEls();
    if (m) {
        m.primary.addEventListener('click', onPrimaryClick);
        m.secondary.addEventListener('click', onSecondaryClick);
        m.overlay.addEventListener('click', (e) => {
            if (e.target === m.overlay && isClosableModal()) closeModal();
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && m.overlay.classList.contains('show') && isClosableModal()) {
                e.preventDefault();
                closeModal();
            }
        });
    }
    const barBtn = document.getElementById('update-bar-btn');
    const barClose = document.getElementById('update-bar-close');
    if (barBtn) barBtn.addEventListener('click', startUpdateInstall);
    if (barClose) barClose.addEventListener('click', dismissUpdateBar);
    if (elements.checkUpdateBtn) {
        elements.checkUpdateBtn.addEventListener('click', () => checkForUpdate(true));
    }
    loadAppInfo();
}
