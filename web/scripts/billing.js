/**
 * Qingxin Translator - Model Billing page
 * 摘要卡片 + 每日费用图（柱形图 / 折线图 / 表格），多模型图例与悬浮明细。
 */

import { state, elements } from './state.js';
import { callApi } from './api.js';
import { showToast, showConfirm } from './ui.js';

const SVG_NS = 'http://www.w3.org/2000/svg';
const PALETTE_SIZE = 8;
const CHART_HEIGHT = 210;
const OTHER_KEY = '__other__';
let _loadSeq = 0;
let _resizeTimer = null;

function byId(id) {
    return document.getElementById(id);
}

function positionSegmentedSlider(wrapId, sliderId, activeSelector) {
    const wrap = byId(wrapId);
    const slider = byId(sliderId);
    const active = wrap ? wrap.querySelector(activeSelector) : null;
    if (!wrap || !slider || !active) return;
    const btnRect = active.getBoundingClientRect();
    const wrapRect = wrap.getBoundingClientRect();
    if (btnRect.width > 0 && wrapRect.width > 0) {
        slider.style.left = (btnRect.left - wrapRect.left - wrap.clientLeft + wrap.scrollLeft) + 'px';
        slider.style.width = btnRect.width + 'px';
    }
}

function updateChartSwitch() {
    document.querySelectorAll('#billing-chart-switch [data-chart]').forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.chart === state.billingChart);
    });
    positionSegmentedSlider('billing-chart-switch', 'billing-chart-slider', '.qx-segmented-btn.active');
}

function updateRangeSwitch() {
    document.querySelectorAll('#billing-range-wrap [data-range]').forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.range === String(state.billingRange));
    });
    positionSegmentedSlider('billing-range-wrap', 'billing-range-slider', '.qx-segmented-btn.active');
}

function formatMoney(value) {
    const n = Number(value || 0);
    if (!Number.isFinite(n)) return '¥0.00';
    const abs = Math.abs(n);
    let maxDigits = 2;
    if (abs > 0 && abs < 0.0001) maxDigits = 6;
    else if (abs < 0.01) maxDigits = 5;
    else if (abs < 1) maxDigits = 4;
    const fixed = n.toFixed(maxDigits);
    const frac = (fixed.split('.')[1] || '').replace(/0+$/, '');
    const digits = Math.max(2, frac.length);
    return '¥' + n.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function formatAxisMoney(value) {
    const v = Number(value || 0);
    if (!Number.isFinite(v) || Math.abs(v) < 1e-12) return '¥0';
    const abs = Math.abs(v);
    if (abs >= 1000000) return '¥' + Number((v / 1000000).toFixed(1)) + 'M';
    if (abs >= 1000) return '¥' + Number((v / 1000).toFixed(1)) + 'K';
    if (abs >= 1) return '¥' + Number(v.toFixed(2));
    if (abs >= 0.01) return '¥' + Number(v.toFixed(4));
    const digits = Math.min(8, Math.max(2, -Math.floor(Math.log10(abs)) + 1));
    return '¥' + Number(v.toFixed(digits));
}

function formatBillingAmount(value) {
    return formatMoney(value);
}

function formatAxisAmount(value) {
    return formatAxisMoney(value);
}

function formatTokens(value) {
    const n = Number(value || 0);
    if (!Number.isFinite(n)) return '0';
    const abs = Math.abs(n);
    if (abs >= 1e9) return Number((n / 1e9).toFixed(2)) + 'B';
    if (abs >= 1e6) return Number((n / 1e6).toFixed(2)) + 'M';
    if (abs >= 1e4) return Number((n / 1e3).toFixed(1)) + 'K';
    return n.toLocaleString('zh-CN');
}

function formatInt(value) {
    return Number(value || 0).toLocaleString('zh-CN');
}

function buildSeriesMeta(models) {
    const sorted = (models || []).slice().sort((a, b) => String(a.model_key).localeCompare(String(b.model_key)));
    const meta = [];
    const colorByKey = new Map();
    const labelByKey = new Map();
    if (sorted.length <= PALETTE_SIZE) {
        sorted.forEach((model, idx) => {
            const label = model.label || model.model || '未知模型';
            meta.push({ key: model.model_key, label, colorIndex: idx, isOther: false });
            colorByKey.set(model.model_key, idx);
            labelByKey.set(model.model_key, label);
        });
    } else {
        const own = sorted.slice(0, PALETTE_SIZE - 1);
        const rest = sorted.slice(PALETTE_SIZE - 1);
        own.forEach((model, idx) => {
            const label = model.label || model.model || '未知模型';
            meta.push({ key: model.model_key, label, colorIndex: idx, isOther: false });
            colorByKey.set(model.model_key, idx);
            labelByKey.set(model.model_key, label);
        });
        const otherIndex = PALETTE_SIZE - 1;
        rest.forEach((model) => {
            colorByKey.set(model.model_key, otherIndex);
            labelByKey.set(model.model_key, model.label || model.model || '未知模型');
        });
        meta.push({
            key: OTHER_KEY,
            label: `其他（${rest.length} 个模型）`,
            colorIndex: otherIndex,
            isOther: true,
        });
    }
    return { meta, colorByKey, labelByKey };
}

function valuesByDay(data, meta, colorByKey) {
    const series = data.series || [];
    return series.map((day) => {
        const values = new Array(meta.length).fill(0);
        (day.models || []).forEach((model) => {
            const idx = colorByKey.get(model.model_key);
            if (idx !== undefined && values[idx] !== undefined) {
                values[idx] += Number(model.cost || 0);
            }
        });
        return values;
    });
}

function niceStep(raw) {
    if (!Number.isFinite(raw) || raw <= 0) return 0.0001;
    const exp = Math.floor(Math.log10(raw));
    const base = Math.pow(10, exp);
    const f = raw / base;
    let nf = 10;
    if (f <= 1) nf = 1;
    else if (f <= 2) nf = 2;
    else if (f <= 2.5) nf = 2.5;
    else if (f <= 5) nf = 5;
    return nf * base;
}

function svgEl(tag, attrs = {}) {
    const el = document.createElementNS(SVG_NS, tag);
    Object.entries(attrs).forEach(([key, value]) => {
        el.setAttribute(key, String(value));
    });
    return el;
}

function barPath(x, y, width, height, radius) {
    if (width <= 0 || height <= 0) return '';
    const r = Math.max(0, Math.min(radius, width / 2, height));
    if (r <= 0) {
        return `M${x},${y} L${x + width},${y} L${x + width},${y + height} L${x},${y + height} Z`;
    }
    return `M${x},${y + height} L${x},${y + r} Q${x},${y} ${x + r},${y} `
        + `L${x + width - r},${y} Q${x + width},${y} ${x + width},${y + r} `
        + `L${x + width},${y + height} Z`;
}

function dateLabel(dateStr, multiYear) {
    if (!dateStr) return '';
    if (multiYear) return dateStr.slice(2);
    return dateStr.slice(5);
}

function hideTooltip() {
    const tooltip = elements.billingTooltip;
    if (!tooltip) return;
    tooltip.hidden = true;
    tooltip.textContent = '';
}

function showTooltip(event, content, anchorEl) {
    const tooltip = elements.billingTooltip;
    const wrap = elements.billingChartWrap;
    if (!tooltip || !wrap) return;
    tooltip.textContent = '';
    tooltip.appendChild(content);
    tooltip.hidden = false;
    const wrapRect = wrap.getBoundingClientRect();
    const tipW = tooltip.offsetWidth || 180;
    const tipH = tooltip.offsetHeight || 70;
    let left = event.clientX - wrapRect.left + 14;
    let top = event.clientY - wrapRect.top - tipH - 10;
    if (left + tipW > wrapRect.width - 6) {
        left = Math.max(6, wrapRect.width - tipW - 6);
    }
    if (top < 6) {
        top = Math.min(wrapRect.height - tipH - 6, (event.clientY - wrapRect.top) + 14);
    }
    if (anchorEl) {
        const rect = anchorEl.getBoundingClientRect();
        const anchorCenter = rect.left - wrapRect.left + rect.width / 2;
        if (left < anchorCenter - tipW && left + tipW < anchorCenter) {
            left = Math.min(wrapRect.width - tipW - 6, Math.max(6, anchorCenter - tipW / 2));
        }
    }
    tooltip.style.left = Math.max(4, left) + 'px';
    tooltip.style.top = Math.max(4, top) + 'px';
}

function buildModelTooltipContent(day, meta, colorByKey, targetIdx) {
    const item = meta.find((entry) => entry.colorIndex === targetIdx);
    if (!item) return null;
    let cost = 0;
    let tokens = 0;
    let calls = 0;
    (day.models || []).forEach((model) => {
        if (colorByKey.get(model.model_key) !== targetIdx) return;
        cost += Number(model.cost || 0);
        tokens += Number(model.total_tokens || 0);
        calls += Number(model.calls || 0);
    });

    const wrap = document.createElement('div');
    wrap.className = 'billing-tooltip-content';
    const header = document.createElement('div');
    header.className = 'billing-tooltip-header';
    const dateEl = document.createElement('span');
    dateEl.className = 'billing-tooltip-date';
    dateEl.textContent = day.date;
    header.appendChild(dateEl);
    const modelsEl = document.createElement('div');
    modelsEl.className = 'billing-tooltip-models';
    const modelEl = document.createElement('span');
    modelEl.className = 'billing-tooltip-model';
    const swatch = document.createElement('span');
    swatch.className = `billing-swatch billing-bg-${item.colorIndex}`;
    const name = document.createElement('span');
    name.className = 'billing-tooltip-name';
    name.textContent = item.label;
    name.title = item.label;
    modelEl.appendChild(swatch);
    modelEl.appendChild(name);
    modelsEl.appendChild(modelEl);
    header.appendChild(modelsEl);
    wrap.appendChild(header);

    const list = document.createElement('div');
    list.className = 'billing-tooltip-list';
    const line = document.createElement('div');
    line.className = 'billing-tooltip-row';
    const value = document.createElement('span');
    value.className = 'billing-tooltip-value';
    value.textContent = `${formatBillingAmount(cost)} · ${formatTokens(tokens)} Tok · ${formatInt(calls)} 次`;
    line.appendChild(value);
    list.appendChild(line);
    wrap.appendChild(list);
    return wrap;
}

function renderLineChart(svg, series, meta, colorByKey, values, left, top, plotW, plotH, band, mapY) {
    const crosshair = svgEl('line', {
        x1: 0, y1: top, x2: 0, y2: top + plotH,
        class: 'billing-crosshair',
    });
    crosshair.style.display = 'none';

    const gLines = svgEl('g');
    const pointHits = [];
    meta.forEach((item) => {
        const idx = item.colorIndex;
        const points = series.map((day, dayIdx) => ({
            x: left + band * (dayIdx + 0.5),
            y: mapY(values[dayIdx][idx]),
        }));
        const d = points.map((pt, i) => `${i === 0 ? 'M' : 'L'}${pt.x.toFixed(2)} ${pt.y.toFixed(2)}`).join(' ');
        gLines.appendChild(svgEl('path', {
            d, class: `billing-line billing-stroke-${idx}`, fill: 'none',
            'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round',
        }));
        points.forEach((pt, dayIdx) => {
            const dayValue = values[dayIdx][idx];
            const showPoint = dayValue > 0 && (series.length <= 31 || dayIdx === series.length - 1
                || dayIdx === 0);
            if (!showPoint) return;
            const dot = svgEl('circle', {
                cx: pt.x.toFixed(2), cy: pt.y.toFixed(2), r: 5,
                class: `billing-point billing-fill-${idx}`,
            });
            gLines.appendChild(dot);
            pointHits.push({ pt, dayIdx, idx });
        });
    });
    svg.appendChild(gLines);
    svg.appendChild(crosshair);

    const gHits = svgEl('g');
    pointHits.forEach(({ pt, dayIdx, idx }) => {
        const day = series[dayIdx];
        const content = buildModelTooltipContent(day, meta, colorByKey, idx);
        if (!content) return;
        const cx = pt.x.toFixed(2);
        const hit = svgEl('circle', {
            cx, cy: pt.y.toFixed(2), r: 10,
            class: 'billing-point-hit',
        });
        const onMove = (event) => {
            crosshair.setAttribute('x1', cx);
            crosshair.setAttribute('x2', cx);
            crosshair.style.display = '';
            showTooltip(event, content, hit);
        };
        hit.addEventListener('pointerenter', onMove);
        hit.addEventListener('pointermove', onMove);
        hit.addEventListener('pointerleave', () => {
            crosshair.style.display = 'none';
            hideTooltip();
        });
        gHits.appendChild(hit);
    });
    svg.appendChild(gHits);
}

function renderBarChart(svg, series, meta, colorByKey, values, left, top, plotW, plotH, band, mapY, yMax) {
    const gBars = svgEl('g');
    series.forEach((day, dayIdx) => {
        const cx = left + band * (dayIdx + 0.5);
        const barWidth = Math.min(24, Math.max(4, band * 0.62));
        const dayValues = values[dayIdx];
        const segments = [];
        dayValues.forEach((value, idx) => {
            if (value > 0) segments.push({ value, idx });
        });
        let yBottom = top + plotH;
        segments.forEach((segment, orderIdx) => {
            const rawHeight = (segment.value / yMax) * plotH;
            const hasAbove = orderIdx < segments.length - 1;
            const gap = hasAbove ? 2 : 0;
            const height = rawHeight - gap;
            if (height > 0) {
                const y = yBottom - rawHeight + gap;
                const path = svgEl('path', {
                    d: barPath(cx - barWidth / 2, y, barWidth, height, hasAbove ? 0 : 4),
                    class: `billing-bar billing-fill-${segment.idx}`,
                });
                const content = buildModelTooltipContent(day, meta, colorByKey, segment.idx);
                if (content) {
                    const onMove = (event) => {
                        showTooltip(event, content, path);
                    };
                    path.addEventListener('pointerenter', onMove);
                    path.addEventListener('pointermove', onMove);
                    path.addEventListener('pointerleave', hideTooltip);
                }
                gBars.appendChild(path);
            }
            yBottom -= rawHeight;
        });
    });
    svg.appendChild(gBars);
}

function renderChart(data) {
    const container = elements.billingChart;
    if (!container) return;
    hideTooltip();
    container.textContent = '';
    const series = data.series || [];
    if (!series.length) return;
    const { meta, colorByKey } = buildSeriesMeta(data.models || []);
    if (!meta.length) return;
    const values = valuesByDay(data, meta, colorByKey);
    const width = Math.max(280, Math.floor(container.clientWidth || 548));
    const height = Math.max(CHART_HEIGHT, Math.floor(container.clientHeight || 0));
    const left = width < 340 ? 48 : 58;
    const right = 14;
    const top = 16;
    const bottom = 30;
    const plotW = Math.max(40, width - left - right);
    const plotH = Math.max(60, height - top - bottom);
    const n = series.length;
    const band = plotW / n;

    let maxValue = 0;
    if (state.billingChart === 'bar') {
        values.forEach((dayVals) => {
            const total = dayVals.reduce((a, b) => a + b, 0);
            if (total > maxValue) maxValue = total;
        });
    } else {
        values.forEach((dayVals) => {
            dayVals.forEach((value) => {
                if (value > maxValue) maxValue = value;
            });
        });
    }
    const step = niceStep(maxValue > 0 ? maxValue / 4 : 0.0001);
    const yMax = step * 4;
    const mapY = (value) => top + plotH - (Math.max(0, value) / yMax) * plotH;

    const svg = svgEl('svg', {
        class: 'billing-svg',
        viewBox: `0 0 ${width} ${height}`,
        role: 'img',
        'aria-label': state.billingChart === 'bar'
            ? '每日模型费用柱形图' : '每日模型费用折线图',
    });
    svg.setAttribute('height', String(height));

    const gridGroup = svgEl('g');
    for (let tickIdx = 0; tickIdx <= 4; tickIdx += 1) {
        const value = step * tickIdx;
        const y = mapY(value);
        gridGroup.appendChild(svgEl('line', {
            x1: left, y1: y.toFixed(2), x2: left + plotW, y2: y.toFixed(2),
            class: 'billing-grid-line',
        }));
        const text = svgEl('text', {
            x: left - 8, y: (y + 3.5).toFixed(2),
            'text-anchor': 'end',
            class: 'billing-axis-text',
        });
        text.textContent = formatAxisAmount(value);
        gridGroup.appendChild(text);
    }
    svg.appendChild(gridGroup);

    if (state.billingChart === 'bar') {
        renderBarChart(svg, series, meta, colorByKey, values, left, top, plotW, plotH, band, mapY, yMax);
    } else {
        renderLineChart(svg, series, meta, colorByKey, values, left, top, plotW, plotH, band, mapY);
    }

    const multiYear = series[0].date.slice(0, 4) !== series[n - 1].date.slice(0, 4);
    pickAxisLabelIndices(n, band).forEach((dayIdx) => {
        const cx = left + band * (dayIdx + 0.5);
        const text = svgEl('text', {
            x: cx.toFixed(2), y: (top + plotH + 18).toFixed(2),
            'text-anchor': 'middle',
            class: 'billing-axis-text',
        });
        text.textContent = dateLabel(series[dayIdx].date, multiYear);
        svg.appendChild(text);
    });

    container.appendChild(svg);
}

function pickAxisLabelIndices(n, band) {
    if (n <= 0) return [];
    if (n === 1) return [0];
    const plotW = band * n;
    const maxLabels = Math.max(2, Math.floor(plotW / 58));
    const labelStep = Math.max(1, Math.ceil(n / maxLabels));
    const indices = [];
    for (let i = 0; i < n - 1; i += labelStep) indices.push(i);
    const last = n - 1;
    if (!indices.length) return [last];
    // Keep the final date label, dropping a too-close previous label to avoid overlap.
    const minGap = Math.max(1, Math.ceil(46 / Math.max(band, 1)));
    if (last - indices[indices.length - 1] < minGap) indices.pop();
    indices.push(last);
    return indices;
}

function renderLegend(data) {
    const legend = elements.billingLegend;
    if (!legend) return;
    legend.textContent = '';
    const models = data.models || [];
    if (models.length <= 1 || state.billingChart === 'table') {
        legend.classList.add('hidden');
        return;
    }
    const { meta } = buildSeriesMeta(models);
    meta.forEach((item) => {
        const el = document.createElement('span');
        el.className = 'billing-legend-item';
        const swatch = document.createElement('span');
        swatch.className = `billing-swatch billing-bg-${item.colorIndex}`;
        const label = document.createElement('span');
        label.className = 'billing-legend-label';
        label.textContent = item.label;
        el.appendChild(swatch);
        el.appendChild(label);
        legend.appendChild(el);
    });
    legend.classList.remove('hidden');
}

function renderTable(data) {
    const tbody = elements.billingTableBody;
    if (!tbody) return;
    tbody.textContent = '';
    const series = data.series || [];
    const models = data.models || [];
    const { colorByKey, labelByKey } = buildSeriesMeta(models);

    const addCell = (row, text, className = '') => {
        const td = document.createElement('td');
        if (className) td.className = className;
        if (text instanceof Node) td.appendChild(text);
        else td.textContent = text;
        row.appendChild(td);
    };

    for (let i = series.length - 1; i >= 0; i -= 1) {
        const day = series[i];
        (day.models || []).forEach((model) => {
            const row = document.createElement('tr');
            addCell(row, day.date, 'billing-table-date');
            const modelWrap = document.createElement('span');
            modelWrap.className = 'billing-table-model';
            const swatch = document.createElement('span');
            const idx = colorByKey.get(model.model_key);
            swatch.className = `billing-swatch billing-bg-${idx === undefined ? 0 : idx}`;
            const name = document.createElement('span');
            name.className = 'billing-table-model-name';
            name.textContent = labelByKey.get(model.model_key) || model.model || '未知模型';
            modelWrap.appendChild(swatch);
            modelWrap.appendChild(name);
            addCell(row, modelWrap);
            addCell(row, formatInt(model.calls), 'num');
            addCell(row, formatInt(model.input_tokens), 'num');
            addCell(row, formatInt(model.cached_tokens), 'num');
            addCell(row, formatInt(model.output_tokens), 'num');
            addCell(row, formatBillingAmount(model.cost), 'num billing-table-cost');
            tbody.appendChild(row);
        });
    }

    const summary = data.summary || {};
    if (series.some((day) => (day.models || []).length)) {
        const spacer = document.createElement('tr');
        spacer.className = 'billing-table-spacer';
        const spacerCell = document.createElement('td');
        spacerCell.colSpan = 7;
        spacer.appendChild(spacerCell);
        tbody.appendChild(spacer);

        const totalRow = document.createElement('tr');
        totalRow.className = 'billing-table-total';
        addCell(totalRow, '合计');
        addCell(totalRow, '全部模型');
        addCell(totalRow, formatInt(summary.total_calls), 'num');
        addCell(totalRow, formatInt(summary.input_tokens), 'num');
        addCell(totalRow, formatInt(summary.cached_tokens), 'num');
        addCell(totalRow, formatInt(summary.output_tokens), 'num');
        addCell(totalRow, formatBillingAmount(summary.total_cost), 'num billing-table-cost');
        tbody.appendChild(totalRow);
    }
    requestAnimationFrame(updateTableSpacer);
}

function updateTableSpacer() {
    const wrap = elements.billingTableWrap;
    if (!wrap || wrap.classList.contains('hidden')) return;
    const table = wrap.querySelector('.billing-table');
    const spacer = table ? table.querySelector('.billing-table-spacer') : null;
    if (!spacer) return;
    const cell = spacer.firstElementChild;
    spacer.style.height = '0px';
    if (cell) cell.style.height = '0px';
    const extra = Math.max(0, wrap.clientHeight - table.getBoundingClientRect().height);
    spacer.style.height = `${extra}px`;
    if (cell) cell.style.height = `${extra}px`;
}

function renderSummary(data) {
    const summary = data.summary || {};
    const totalCost = elements.billingTotalCost;
    if (totalCost) totalCost.textContent = formatBillingAmount(summary.total_cost);
    const avgCost = elements.billingAvgCost;
    if (avgCost) avgCost.textContent = `日均 ${formatBillingAmount(summary.avg_daily_cost)}`;
    const tokens = elements.billingTotalTokens;
    if (tokens) {
        tokens.textContent = formatTokens(summary.total_tokens);
        tokens.title = `${formatInt(summary.total_tokens)} tokens`;
    }
    const split = elements.billingTokenSplit;
    if (split) {
        split.textContent = `输入 ${formatTokens(summary.input_tokens)} · 输出 ${formatTokens(summary.output_tokens)}`;
        split.title = `输入 ${formatInt(summary.input_tokens)}（缓存命中 ${formatInt(summary.cached_tokens)}） · 输出 ${formatInt(summary.output_tokens)}`;
    }
    const calls = elements.billingTotalCalls;
    if (calls) calls.textContent = formatInt(summary.total_calls);
    const activeDays = elements.billingActiveDays;
    if (activeDays) activeDays.textContent = `${summary.active_days || 0} 天有记录`;
}

function renderRangeLabel() {
    const label = elements.billingRangeLabel;
    if (!label) return;
    if (state.billingRange === '7') label.textContent = '近 7 天 · 北京时间';
    else if (state.billingRange === 'all') label.textContent = '全部时间 · 北京时间';
    else label.textContent = '近 30 天 · 北京时间';
}

function renderFootnote(data) {
    const meta = elements.billingFootnoteMeta;
    if (!meta) return;
    const range = data.range || {};
    const summary = data.summary || {};
    const parts = [];
    if (range.start_date && range.end_date) {
        parts.push(`统计范围 ${range.start_date} 至 ${range.end_date}`);
    }
    if (summary.unknown_calls > 0) {
        parts.push(`${formatInt(summary.unknown_calls)} 次调用未匹配内置价格`);
    }
    if (summary.estimated_calls > 0) {
        parts.push(`${formatInt(summary.estimated_calls)} 次用量为估算`);
    }
    meta.textContent = parts.join(' · ');
}

function renderBilling() {
    const data = state.billingData;
    if (!data) return;
    renderSummary(data);
    renderRangeLabel();
    updateChartSwitch();
    updateRangeSwitch();
    renderFootnote(data);
    const hasData = !!data.series && data.series.some((day) => day.calls > 0 || (day.models || []).length > 0);
    const chartWrap = elements.billingChartWrap;
    const tableWrap = elements.billingTableWrap;
    const empty = elements.billingEmpty;
    if (!hasData) {
        if (chartWrap) chartWrap.classList.add('hidden');
        if (tableWrap) tableWrap.classList.add('hidden');
        if (elements.billingLegend) elements.billingLegend.classList.add('hidden');
        if (empty) empty.classList.remove('hidden');
        hideTooltip();
        return;
    }
    if (empty) empty.classList.add('hidden');
    if (state.billingChart === 'table') {
        if (chartWrap) chartWrap.classList.add('hidden');
        if (tableWrap) tableWrap.classList.remove('hidden');
        renderLegend(data);
        hideTooltip();
        renderTable(data);
        return;
    }
    if (chartWrap) chartWrap.classList.remove('hidden');
    if (tableWrap) tableWrap.classList.add('hidden');
    renderLegend(data);
    renderChart(data);
}

export async function loadBilling() {
    const seq = ++_loadSeq;
    state.billingLoading = true;
    const refreshBtn = elements.billingRefresh;
    if (refreshBtn) {
        refreshBtn.disabled = true;
        refreshBtn.classList.add('is-loading');
    }
    const days = state.billingRange === 'all' ? 0 : parseInt(state.billingRange, 10);
    try {
        const result = await callApi('get_billing_summary', Number.isFinite(days) ? days : 30);
        if (seq !== _loadSeq) return;
        if (result && result.success) {
            state.billingData = result;
            renderBilling();
        } else {
            renderFootnote({ range: {}, summary: {} });
            const message = (result && result.error) || '加载计费数据失败';
            if (elements.billingFootnoteMeta) elements.billingFootnoteMeta.textContent = message;
            showToast(message, 'error');
        }
    } catch (error) {
        if (seq !== _loadSeq) return;
        console.error('加载计费数据失败:', error);
        showToast('加载计费数据失败', 'error');
    } finally {
        if (seq === _loadSeq) {
            state.billingLoading = false;
            if (refreshBtn) {
                refreshBtn.disabled = false;
                refreshBtn.classList.remove('is-loading');
            }
        }
    }
}

async function clearBillingRecords() {
    const ok = await showConfirm('确定清空全部模型计费记录吗？此操作不可撤销。', '清空计费记录');
    if (!ok) return;
    const result = await callApi('clear_billing_records');
    if (result && result.success) {
        showToast('计费记录已清空', 'success');
        state.billingData = null;
        await loadBilling();
    } else {
        showToast((result && result.error) || '清空计费记录失败', 'error');
    }
}

function currentBillingTargetText() {
    const settings = state.settings || {};
    const providerId = settings.provider_id || '';
    const provider = (state.providers || []).find((p) => p.id === providerId);
    const providerName = provider ? provider.name : providerId;
    const model = settings.api_model || '';
    const parts = [providerName, model].filter(Boolean);
    return parts.length ? `当前配置（${parts.join(' · ')}）` : '当前配置的供应商与模型';
}

async function importHistoryEstimates() {
    const btn = elements.billingImport;
    if (!btn || btn.disabled) return;
    const ok = await showConfirm(
        `将按旧翻译记录的原文/译文长度估算 Token，并按${currentBillingTargetText()}价格及每条记录的发生时间（判定峰谷）回算费用。估算结果不代表历史真实花费，已导入的记录不会重复添加。`,
        '导入历史估算', '开始导入', '取消');
    if (!ok) return;
    const prevText = btn.textContent;
    btn.disabled = true;
    btn.textContent = '导入中…';
    try {
        const result = await callApi('import_history_estimates');
        if (!result || !result.success) {
            showToast((result && result.error) || '导入历史估算失败', 'error');
            return;
        }
        const imported = Number(result.imported || 0);
        const skippedExisting = Number(result.skipped_existing || 0);
        const unknownPricing = Number(result.unknown_pricing || 0);
        if (imported > 0) {
            let message = `已导入 ${imported} 条历史估算`;
            if (unknownPricing > 0) {
                message += `（${unknownPricing} 条未匹配当前模型价格，费用按 ¥0 计）`;
            }
            showToast(message, 'success', 4200);
            state.billingRange = 'all';
            updateRangeSwitch();
            await loadBilling();
        } else if (skippedExisting > 0) {
            showToast('历史记录均已导入过，无需重复导入', 'success', 3200);
        } else if (Number(result.skipped_covered || 0) > 0) {
            showToast('没有需要补录的旧记录，新翻译已实时计入收费', 'success', 3200);
        } else if (Number(result.skipped_non_llm || 0) > 0) {
            showToast('旧历史记录均来自非模型引擎，无需导入', 'success', 3200);
        } else {
            showToast('没有可导入的历史翻译记录', 'success', 3200);
        }
    } catch (error) {
        showToast('导入历史估算失败', 'error');
    } finally {
        btn.disabled = false;
        btn.textContent = prevText;
    }
}

export function initBilling() {
    document.querySelectorAll('#billing-chart-switch [data-chart]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const chart = btn.dataset.chart;
            if (!['bar', 'line', 'table'].includes(chart) || chart === state.billingChart) return;
            state.billingChart = chart;
            updateChartSwitch();
            if (state.billingData) renderBilling();
        });
    });
    document.querySelectorAll('#billing-range-wrap [data-range]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const range = btn.dataset.range;
            if (range === state.billingRange) return;
            state.billingRange = range;
            updateRangeSwitch();
            loadBilling();
        });
    });
    const refreshBtn = elements.billingRefresh;
    if (refreshBtn) refreshBtn.addEventListener('click', loadBilling);
    const clearBtn = elements.billingClear;
    if (clearBtn) clearBtn.addEventListener('click', clearBillingRecords);
    const importBtn = elements.billingImport;
    if (importBtn) importBtn.addEventListener('click', importHistoryEstimates);

    updateChartSwitch();
    updateRangeSwitch();

    window.addEventListener('resize', () => {
        if (state.currentPage !== 'billing' || !state.billingData) return;
        clearTimeout(_resizeTimer);
        _resizeTimer = setTimeout(() => {
            if (state.currentPage !== 'billing' || !state.billingData) return;
            if (state.billingChart === 'table') {
                updateTableSpacer();
            } else {
                renderChart(state.billingData);
            }
        }, 120);
    });
}
