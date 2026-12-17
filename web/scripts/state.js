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
    elements.minimizeToTray = byId('minimize-to-tray');
    elements.launchAtStartup = byId('launch-at-startup');
    elements.fontSizeSelect = byId('font-size-select');
    elements.fontFamilySelect = byId('font-family-select');
    elements.hotkey = byId('hotkey');
    elements.selectionHotkey = byId('selection-hotkey');
    elements.screenshotHotkey = byId('screenshot-hotkey');
    elements.apiUrl = byId('api-url');
    elements.apiKey = byId('api-key');
    elements.apiKeyStatus = byId('api-key-status');
    elements.modelSelect = byId('model-select');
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
