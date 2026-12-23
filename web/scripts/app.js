/**
 * Qingxin Translator - Frontend bootstrap (E2 modular entry)
 */

import { state, elements, initElements } from './state.js';
import { waitForApi, callApi } from './api.js';
import { setupLayoutObservers, syncActivePage } from './layout.js';
import { initTranslate } from './translate.js';
import { initHistory, loadHistory } from './history.js';
import { initBilling, loadBilling } from './billing.js';
import { initSettings, loadSettings, setSettingsTab } from './settings.js';
import { initUpdate, checkForUpdate } from './update.js';
import { initSelects } from './components.js';
import { initMotion } from './motion.js';

const PAGE_ORDER = ['translate', 'history', 'billing', 'settings'];

function switchPage(pageName) {
    const previous = state.currentPage;
    const fromIndex = PAGE_ORDER.indexOf(previous);
    const toIndex = PAGE_ORDER.indexOf(pageName);
    if (fromIndex >= 0 && toIndex >= 0 && fromIndex !== toIndex) {
        const content = document.querySelector('.content');
        if (content) content.dataset.pageDir = toIndex > fromIndex ? 'forward' : 'back';
    }
    state.currentPage = pageName;
    elements.navBtns.forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.page === pageName);
    });
    document.querySelectorAll('.page').forEach((page) => {
        page.classList.toggle('active', page.id === pageName + '-page');
    });
    syncActivePage();
    if (pageName === 'history') loadHistory();
    if (pageName === 'billing') loadBilling();
    if (pageName === 'settings') {
        setSettingsTab('general');
        loadSettings();
    }
}

window.__switchPage = switchPage;

function minimizeWindow() {
    callApi('minimize_window');
}

function closeWindow() {
    callApi('close_window');
}

function togglePin() {
    const btn = elements.pinBtn;
    const isPinned = btn.classList.toggle('pinned');
    btn.title = isPinned ? '取消钉住' : '钉住窗口';
    btn.setAttribute('aria-label', isPinned ? '取消钉住' : '钉住窗口');
    callApi('set_on_top', isPinned);
}

window.__setPinnedState = function (pinned) {
    if (!elements.pinBtn) return;
    elements.pinBtn.classList.toggle('pinned', !!pinned);
    elements.pinBtn.title = pinned ? '取消钉住' : '钉住窗口';
    elements.pinBtn.setAttribute('aria-label', pinned ? '取消钉住' : '钉住窗口');
};

function initDrag() {
    const titleBar = document.querySelector('.title-bar');
    if (!titleBar) return;
    let isDragging = false;
    let lastMouseX = 0;
    let lastMouseY = 0;

    titleBar.addEventListener('mousedown', (e) => {
        if (e.target.closest('.nav-icons') || e.target.closest('.window-controls')) return;
        e.preventDefault();
        lastMouseX = e.screenX;
        lastMouseY = e.screenY;
        isDragging = true;
    });
    document.addEventListener('mousemove', (e) => {
        if (!isDragging) return;
        const deltaX = e.screenX - lastMouseX;
        const deltaY = e.screenY - lastMouseY;
        lastMouseX = e.screenX;
        lastMouseY = e.screenY;
        callApi('move_relative', deltaX, deltaY);
    });
    document.addEventListener('mouseup', () => { isDragging = false; });
}

function bindGlobalEvents() {
    elements.navBtns.forEach((btn) => {
        btn.addEventListener('click', () => switchPage(btn.dataset.page));
    });
    elements.minimizeBtn.addEventListener('click', minimizeWindow);
    elements.closeBtn.addEventListener('click', closeWindow);
    elements.pinBtn.addEventListener('click', togglePin);
}

async function init() {
    initElements();
    try {
        await waitForApi();
        state.apiReady = true;
        bindGlobalEvents();
        initTranslate();
        initHistory();
        initBilling();
        initSettings();
        initUpdate();
        initSelects();
        initDrag();
        initMotion();
        setupLayoutObservers();
        syncActivePage();
        loadSettings();
        setTimeout(() => checkForUpdate(false), 2000);
    } catch (error) {
        console.error('API初始化失败:', error);
    }
}

document.addEventListener('DOMContentLoaded', init);
