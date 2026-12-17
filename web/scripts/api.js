/**
 * Qingxin Translator - pywebview API bridge
 */

import { showToast } from './ui.js';

export function waitForApi(timeout = 5000) {
    return new Promise((resolve, reject) => {
        let settled = false;
        let pollId = null;
        let timerId = null;
        const ready = () => !!(window.pywebview && window.pywebview.api);
        const cleanup = () => {
            window.removeEventListener('pywebviewready', onReady);
            if (pollId !== null) clearInterval(pollId);
            if (timerId !== null) clearTimeout(timerId);
        };
        const finish = (error) => {
            if (settled) return;
            settled = true;
            cleanup();
            if (error) reject(error);
            else resolve();
        };
        const check = () => {
            if (ready()) {
                finish();
                return true;
            }
            return false;
        };
        const onReady = () => {
            if (!check()) setTimeout(check, 0);
        };
        if (check()) return;
        window.addEventListener('pywebviewready', onReady);
        // 兜底轮询（频率低于旧实现，避免事件丢失时永久等待）
        pollId = setInterval(check, 250);
        timerId = setTimeout(() => {
            if (!check()) finish(new Error('pywebview API timeout'));
        }, timeout);
    });
}

export async function callApi(method, ...args) {
    try {
        if (window.pywebview && window.pywebview.api) {
            const apiMethod = window.pywebview.api[method];
            if (typeof apiMethod === 'function') {
                return await apiMethod(...args);
            }
        }
        throw new Error('pywebview API not available');
    } catch (error) {
        console.error('API Error:', error);
        showToast('操作失败: ' + error.message, 'error');
        return { success: false, error: error.message };
    }
}

export function callApiSilent(method, ...args) {
    try {
        if (window.pywebview && window.pywebview.api) {
            const apiMethod = window.pywebview.api[method];
            if (typeof apiMethod === 'function') {
                return apiMethod(...args);
            }
        }
    } catch (e) {}
    return Promise.resolve({ success: false, error: '' });
}

export function copyText(text) {
    try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.copy_text) {
            return window.pywebview.api.copy_text(text || '');
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
            return navigator.clipboard.writeText(text || '').then(() => ({ success: true }));
        }
    } catch (e) {}
    return Promise.resolve({ success: false, error: '复制失败' });
}
