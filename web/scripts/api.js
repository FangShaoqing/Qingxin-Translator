/**
 * Qingxin Translator - pywebview API bridge
 */

import { showToast } from './ui.js';

export function waitForApi() {
    return new Promise((resolve, reject) => {
        const start = Date.now();
        const check = () => {
            if (window.pywebview && window.pywebview.api) {
                resolve();
                return true;
            }
            if (Date.now() - start > 5000) {
                reject(new Error('pywebview API timeout'));
                return true;
            }
            return false;
        };
        if (check()) return;
        const interval = setInterval(() => {
            if (check()) clearInterval(interval);
        }, 100);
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
