/**
 * Qingxin Translator - Frontend constants
 */

export const DEFAULT_FONT_STACK = '"HarmonyOS Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif';

// Must match app/constants.py LANGUAGES
export const LANGUAGES = [
    { code: 'auto', label: '自动识别' },
    { code: 'zh', label: '中文' },
    { code: 'en', label: 'English' },
    { code: 'ja', label: '日本語' },
    { code: 'ko', label: '한국어' },
    { code: 'fr', label: 'Français' },
    { code: 'de', label: 'Deutsch' },
    { code: 'es', label: 'Español' },
    { code: 'ru', label: 'Русский' },
    { code: 'it', label: 'Italiano' },
    { code: 'pt', label: 'Português' },
    { code: 'ar', label: 'العربية' },
];

export const TRANSLATE_MODES = {
    literal: '直译',
    paraphrase: '意译',
    polish: '润色',
};

export const PAGE_SIZES = {
    translate: { width: 520, height: 240 },
    history: { width: 520, height: 500 },
    billing: { width: 640, height: 600 },
    settings: { width: 520, height: 540 },
};

export const SPEECH_LANG = {
    zh: 'zh-CN', en: 'en-US', ja: 'ja-JP', ko: 'ko-KR', fr: 'fr-FR',
    de: 'de-DE', es: 'es-ES', ru: 'ru-RU', it: 'it-IT', pt: 'pt-PT', ar: 'ar-SA',
};
