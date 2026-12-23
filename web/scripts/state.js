/**
 * Qingxin Translator - Shared frontend state and DOM references
 */

export const state = {
    currentPage: 'translate',
    isTranslating: false,
    apiReady: false,
    isRecordingHotkey: false,
    streamingText: '',
    historyRecords: [],
    activeRequestId: null,
    requestSeq: 0,
    favoritesOnly: false,
    favoriteGroupId: '',
    settings: {},
    hasApiKey: false,
    providers: [],
    providerConfigs: {},
    liveBilling: null,
    billingData: null,
    billingRange: '30',
    billingChart: 'bar',
    billingLoading: false,
    customTerms: [],
    favoriteGroups: [],
    updateInfo: null,
    logKeyword: '',
};

export const elements = {};

export function initElements() {
    const byId = (id) => document.getElementById(id);
    elements.navBtns = document.querySelectorAll('.nav-btn');
    elements.sourceText = byId('source-text');
    elements.translatedText = byId('translated-text');
    elements.outputArea = byId('output-area');
    elements.searchInput = byId('search-input');
    elements.clearBtn = byId('clear-btn');
    elements.historyList = byId('history-list');
    elements.autoCopy = byId('auto-copy');
    elements.launchAtStartup = byId('launch-at-startup');
    elements.fontSizeSelect = byId('font-size-select');
    elements.fontFamilySelect = byId('font-family-select');
    elements.hotkey = byId('hotkey');
    elements.selectionHotkey = byId('selection-hotkey');
    elements.screenshotHotkey = byId('screenshot-hotkey');
    elements.apiUrl = byId('api-url');
    elements.apiKey = byId('api-key');
    elements.modelSelect = byId('model-select');
    elements.providerList = byId('provider-config-list');
    elements.providerEditor = byId('provider-editor');
    elements.addProviderBtn = byId('add-provider-btn');
    elements.addProviderOptions = byId('provider-add-options');
    elements.modelPricingCard = byId('model-pricing-card');
    elements.modelPricingTitle = byId('model-pricing-title');
    elements.modelPricingBody = byId('model-pricing-body');
    elements.modelPricingNote = byId('model-pricing-note');
    elements.providerBalanceBadge = byId('provider-balance-badge');
    elements.providerPlanTierSelect = byId('provider-plan-tier-select');
    elements.billingRefresh = byId('billing-refresh');
    elements.billingRangeLabel = byId('billing-range-label');
    elements.billingTotalCost = byId('billing-total-cost');
    elements.billingAvgCost = byId('billing-avg-cost');
    elements.billingTotalTokens = byId('billing-total-tokens');
    elements.billingTokenSplit = byId('billing-token-split');
    elements.billingTotalCalls = byId('billing-total-calls');
    elements.billingActiveDays = byId('billing-active-days');
    elements.billingLegend = byId('billing-legend');
    elements.billingChartWrap = byId('billing-chart-wrap');
    elements.billingChart = byId('billing-chart');
    elements.billingTooltip = byId('billing-tooltip');
    elements.billingTableWrap = byId('billing-table-wrap');
    elements.billingTableBody = byId('billing-table-body');
    elements.billingEmpty = byId('billing-empty');
    elements.billingFootnoteMeta = byId('billing-footnote-meta');
    elements.billingImport = byId('billing-import');
    elements.billingClear = byId('billing-clear');
    elements.refreshModelsBtn = byId('refresh-models');
    elements.testConnectionBtn = byId('test-connection');
    elements.toggleKeyVisibility = byId('toggle-key-visibility');
    elements.bingFallbackToggle = byId('bing-fallback-toggle');
    elements.builtinTerminologyToggle = byId('builtin-terminology-toggle');
    elements.historyDedupeToggle = byId('history-dedupe-toggle');
    elements.historyRetentionSelect = byId('history-retention-select');
    elements.hoverToggle = byId('hover-btn-toggle');
    elements.clipboardToggle = byId('clipboard-auto-toggle');
    elements.minimizeBtn = byId('minimize-btn');
    elements.closeBtn = byId('close-btn');
    elements.pinBtn = byId('pin-btn');
    elements.toast = byId('toast');
    elements.translationModeWrap = byId('translation-mode-wrap');
    elements.sourceLang = byId('source-lang');
    elements.targetLang = byId('target-lang');
    elements.swapLangsBtn = byId('swap-langs');
    elements.translateModelPicker = byId('translate-model-picker');
    elements.translateModelSelect = byId('translate-model-select');
    elements.stopTranslation = byId('stop-translation');
    elements.retryTranslation = byId('retry-translation');
    elements.onboardingCard = byId('onboarding-card');
    elements.favoritesFilterBtn = byId('favorites-filter-btn');
    elements.favoriteGroupFilter = byId('favorite-group-filter');
    elements.termSourceInput = byId('term-source-input');
    elements.termTargetInput = byId('term-target-input');
    elements.termList = byId('term-list');
    elements.groupNameInput = byId('group-name-input');
    elements.groupList = byId('group-list');
    elements.backupPassword = byId('backup-password');
    elements.logCard = byId('log-card');
    elements.logViewer = byId('log-viewer');
    elements.checkUpdateBtn = byId('check-update-btn');
    elements.appVersion = byId('app-version');
    elements.imageFileInput = byId('image-file-input');
    elements.screenshotBtn = byId('screenshot-btn');
    elements.modalOverlay = byId('confirm-modal');
    elements.promptOverlay = byId('prompt-modal');
}
