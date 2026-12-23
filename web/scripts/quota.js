/**
 * Qingxin Translator - Shared plan quota rendering
 */

export function formatQuotaPercent(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return '0';
    return String(Math.round(n * 10) / 10);
}

export function formatQuotaAmount(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return '0';
    const abs = Math.abs(n);
    const trim = (v) => String(Number(v.toFixed(2)));
    if (abs >= 1e9) return trim(n / 1e9) + 'B';
    if (abs >= 1e6) return trim(n / 1e6) + 'M';
    if (abs >= 1e3) return trim(n / 1e3) + 'K';
    return n.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
}

export function formatQuotaReset(ms) {
    const n = Number(ms);
    if (!Number.isFinite(n) || n <= 0) return '';
    const date = new Date(n < 1e12 ? n * 1000 : n);
    if (Number.isNaN(date.getTime())) return '';
    const now = new Date();
    const pad = (value) => String(value).padStart(2, '0');
    const datePart = date.getFullYear() === now.getFullYear()
        ? `${date.getMonth() + 1}/${date.getDate()}`
        : `${date.getFullYear()}/${date.getMonth() + 1}/${date.getDate()}`;
    return `${datePart} ${pad(date.getHours())}:${pad(date.getMinutes())} 重置`;
}

export function formatPlanTier(tier) {
    const text = String(tier || '').trim();
    if (!text) return '';
    return text.charAt(0).toUpperCase() + text.slice(1);
}

export function formatPlanLabel(quota) {
    const base = String((quota && quota.plan_name) || 'Token Plan').trim();
    const price = Number(quota && quota.plan_price_cny);
    if (Number.isFinite(price) && price > 0) {
        const text = String(Number(price.toFixed(2)));
        return `${base} ${text}元档`;
    }
    return base;
}

export function renderQuotaUsage(quota, options = {}) {
    const wrap = document.createElement('div');
    wrap.className = 'quota-usage' + (options.className ? ` ${options.className}` : '');
    const windows = Array.isArray(quota && quota.windows) ? quota.windows : [];
    windows.forEach((window) => {
        const used = Math.max(0, Math.min(100, Number(window.used_percent) || 0));
        const remaining = Math.max(0, Math.min(100, Number(window.remaining_percent ?? (100 - used)) || 0));
        const exhausted = !!window.exhausted || used >= 100;
        const row = document.createElement('div');
        row.className = 'quota-window' + (exhausted ? ' exhausted' : '');

        const head = document.createElement('div');
        head.className = 'quota-window-head';
        const label = document.createElement('span');
        label.className = 'quota-window-label';
        label.textContent = `${window.label || '额度'}额度`;
        const value = document.createElement('span');
        value.className = 'quota-window-value';
        value.textContent = exhausted
            ? '额度已用尽'
            : `已用 ${formatQuotaPercent(used)}% · 剩余 ${formatQuotaPercent(remaining)}%`;
        head.appendChild(label);
        head.appendChild(value);
        row.appendChild(head);

        const progress = document.createElement('div');
        progress.className = 'quota-progress';
        progress.setAttribute('role', 'progressbar');
        progress.setAttribute('aria-label', label.textContent);
        progress.setAttribute('aria-valuemin', '0');
        progress.setAttribute('aria-valuemax', '100');
        progress.setAttribute('aria-valuenow', formatQuotaPercent(used));
        const fill = document.createElement('div');
        fill.className = 'quota-progress-fill';
        fill.style.width = `${used}%`;
        progress.appendChild(fill);
        row.appendChild(progress);

        const metaParts = [];
        const hasAmount = window.used !== null && window.used !== undefined
            && window.total !== null && window.total !== undefined;
        if (hasAmount) {
            const unit = window.unit ? ` ${window.unit}` : '';
            metaParts.push(
                `已用 ${formatQuotaAmount(window.used)} / ${formatQuotaAmount(window.total)}${unit}`,
            );
        }
        const resetText = formatQuotaReset(window.end_time_ms);
        if (resetText) metaParts.push(resetText);
        if (metaParts.length) {
            const meta = document.createElement('div');
            meta.className = 'quota-window-meta';
            meta.textContent = metaParts.join(' · ');
            row.appendChild(meta);
        }
        wrap.appendChild(row);
    });
    return wrap;
}
