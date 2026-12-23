"""Tests for multi-provider model configuration, translation model selection and UI contracts."""

import json
import zipfile
from pathlib import Path

from app.config import ConfigStore, validate_provider_config_updates
from services.backup import BackupService
from services.settings import SettingsService

ROOT = Path(__file__).resolve().parent.parent


def _fresh_store(path: Path) -> ConfigStore:
    path.write_text("{}", encoding="utf-8")
    return ConfigStore(path)


class TestProviderConfigStore:
    def test_legacy_config_migrates_active_provider(self, tmp_path):
        cfg_path = tmp_path / "config.json"
        cfg_path.write_text(json.dumps({
            "provider_id": "deepseek",
            "api_url": "https://api.deepseek.com/v1",
            "api_key": "sk-legacy-deepseek-1234",
            "api_model": "deepseek-v4-pro",
        }, ensure_ascii=False), encoding="utf-8")
        cfg = ConfigStore(cfg_path)
        info = cfg.get_provider_config("deepseek")
        assert info["api_key"] == "sk-legacy-deepseek-1234"
        assert info["api_url"] == "https://api.deepseek.com/v1"
        assert info["api_model"] == "deepseek-v4-pro"
        assert cfg.get("provider_id") == "deepseek"
        assert cfg.get("api_key") == "sk-legacy-deepseek-1234"
        assert cfg.get("api_model") == "deepseek-v4-pro"

    def test_provider_configs_are_isolated_and_public_projection_is_safe(self, tmp_path):
        cfg = _fresh_store(tmp_path / "config.json")
        cfg.update({"api_key": "sk-deepseek-secret-1111"})
        cfg.set_provider_config("minimax", {
            "api_url": "https://api.minimax.cn",
            "api_model": "MiniMax-M4",
            "models": ["MiniMax-M4", "MiniMax-M3.1-Flash"],
            "api_key": "sk-minimax-secret-2222",
        })
        # Active provider stays DeepSeek because it already has a key.
        assert cfg.get("provider_id") == "deepseek"
        assert cfg.get("api_key") == "sk-deepseek-secret-1111"
        assert cfg.get_provider_config("deepseek")["api_key"] == "sk-deepseek-secret-1111"
        mini = cfg.get_provider_config("minimax")
        assert mini["api_key"] == "sk-minimax-secret-2222"
        assert mini["api_model"] == "MiniMax-M4"
        assert mini["models"] == ["MiniMax-M4", "MiniMax-M3.1-Flash"]

        public = cfg.public_dict()
        dumped = json.dumps(public, ensure_ascii=False)
        assert "sk-deepseek-secret-1111" not in dumped
        assert "sk-minimax-secret-2222" not in dumped
        assert "api_key_enc" not in dumped
        assert public["provider_configs"]["deepseek"]["has_api_key"] is True
        assert public["provider_configs"]["minimax"]["has_api_key"] is True
        assert public["provider_configs"]["minimax"]["api_key_masked"].endswith("2222")
        assert public["provider_configs"]["minimax"]["models"] == [
            "MiniMax-M4", "MiniMax-M3.1-Flash"]

        # On-disk storage never contains plaintext keys.
        on_disk = cfg.config_path.read_text(encoding="utf-8")
        assert "sk-deepseek-secret-1111" not in on_disk
        assert "sk-minimax-secret-2222" not in on_disk

    def test_select_model_switches_active_mirror_only_for_selected_provider(self, tmp_path):
        cfg = _fresh_store(tmp_path / "config.json")
        cfg.update({"api_key": "sk-deepseek-1111"})
        cfg.set_provider_config("minimax", {
            "api_url": "https://api.minimax.cn",
            "api_model": "MiniMax-M4",
            "api_key": "sk-minimax-2222",
        })
        assert cfg.select_model("minimax", "MiniMax-M3.1-Flash") is True
        assert cfg.get("provider_id") == "minimax"
        assert cfg.get("api_model") == "MiniMax-M3.1-Flash"
        assert cfg.get("api_url") == "https://api.minimax.cn"
        assert cfg.get("api_key") == "sk-minimax-2222"
        assert cfg.get_provider_config("minimax")["api_model"] == "MiniMax-M3.1-Flash"
        assert cfg.get_provider_config("deepseek")["api_key"] == "sk-deepseek-1111"
        assert cfg.get_provider_config("deepseek")["api_model"] == "deepseek-flash"
        assert cfg.select_model("missing", "x") is False

    def test_legacy_provider_switch_uses_target_defaults(self, tmp_path):
        cfg = _fresh_store(tmp_path / "config.json")
        cfg.update({
            "api_key": "sk-deepseek-legacy",
            "api_url": "https://api.deepseek.com/v1",
            "api_model": "deepseek-flash",
        })
        cfg.update({"provider_id": "minimax"})
        assert cfg.get("provider_id") == "minimax"
        assert cfg.get("api_url") == "https://api.minimax.cn"
        assert cfg.get("api_model") == "MiniMax-M4"
        assert not cfg.get("api_key")
        assert cfg.get_provider_config("deepseek")["api_key"] == "sk-deepseek-legacy"
        assert cfg.get_provider_config("deepseek")["api_model"] == "deepseek-flash"

    def test_saving_key_for_unconfigured_provider_switches_active(self, tmp_path):
        cfg = _fresh_store(tmp_path / "config.json")
        assert not cfg.get("api_key")
        cfg.set_provider_config("kimi", {
            "api_url": "https://api.moonshot.cn/v1",
            "api_model": "kimi-k2",
            "api_key": "sk-kimi-3333",
        })
        assert cfg.get("provider_id") == "kimi"
        assert cfg.get("api_key") == "sk-kimi-3333"
        assert cfg.get("api_model") == "kimi-k2"


class TestProviderConfigValidation:
    def test_valid_fields(self):
        valid, errors = validate_provider_config_updates({
            "api_url": " https://api.minimax.cn ",
            "api_model": " MiniMax-M4 ",
            "api_key": "sk-test",
            "models": [" MiniMax-M4 ", "MiniMax-M4", "", "MiniMax-M3.1-Flash"],
            "clear_api_key": False,
        })
        assert errors == {}
        assert valid == {
            "api_url": "https://api.minimax.cn",
            "api_model": "MiniMax-M4",
            "api_key": "sk-test",
            "models": ["MiniMax-M4", "MiniMax-M3.1-Flash"],
            "clear_api_key": False,
        }

    def test_empty_url_and_key_are_skipped(self):
        valid, errors = validate_provider_config_updates({"api_url": "", "api_key": ""})
        assert valid == {} and errors == {}

    def test_invalid_values_are_rejected(self):
        valid, errors = validate_provider_config_updates({
            "api_url": "http://api.minimax.cn",
            "api_model": "   ",
            "models": ["ok", 123],
            "unknown": 1,
            "clear_api_key": "yes",
        })
        assert "api_url" in errors
        assert "api_model" in errors
        assert "models" in errors
        assert "unknown" in errors
        assert "clear_api_key" in errors
        assert valid == {}


class TestSettingsServiceMultiProvider:
    def test_save_provider_config_and_select_model(self, tmp_path):
        cfg = _fresh_store(tmp_path / "config.json")
        svc = SettingsService(config_store=cfg, startup_check=lambda: False)
        bad = svc.save_provider_config("invalid", {"api_key": "x"})
        assert bad["success"] is False and "provider_id" in bad["errors"]

        res = svc.save_provider_config("glm", {
            "api_url": "https://open.bigmodel.cn/api/paas/v4",
            "api_model": "glm-4.6",
            "models": ["glm-4.6"],
            "api_key": "sk-glm-secret-4444",
        })
        assert res["success"] is True
        dumped = json.dumps(res["settings"], ensure_ascii=False)
        assert "sk-glm-secret-4444" not in dumped
        assert res["settings"]["provider_configs"]["glm"]["has_api_key"] is True
        assert res["settings"]["provider_id"] == "glm"

        cfg.set_provider_config("deepseek", {
            "api_url": "https://api.deepseek.com/v1",
            "api_model": "deepseek-flash",
            "api_key": "sk-deepseek-5555",
        })
        selected = svc.select_model("deepseek", "deepseek-v4-pro")
        assert selected["success"] is True
        assert selected["provider_id"] == "deepseek"
        assert selected["api_model"] == "deepseek-v4-pro"
        assert selected["settings"]["provider_id"] == "deepseek"
        assert selected["settings"]["api_key"] == ""
        assert cfg.get("api_key") == "sk-deepseek-5555"

        missing_key = svc.select_model("mimo", "mimo-v2")
        assert missing_key["success"] is False
        assert "API Key" in missing_key["error"]


class TestApiMultiProviderBridge:
    def test_bridge_methods_and_saved_key_resolution(self, tmp_path):
        from api import Api
        cfg = _fresh_store(tmp_path / "config.json")
        api = Api.__new__(Api)
        api._config = cfg
        api._settings_service = SettingsService(config_store=cfg, startup_check=lambda: False)
        saved = api.save_provider_config("mimo", {
            "api_url": "https://api.xiaomimimo.com/v1",
            "api_model": "mimo-v2-flash",
            "models": ["mimo-v2-flash"],
            "api_key": "sk-mimo-secret-6666",
        })
        assert saved["success"] is True
        assert api._resolve_saved_api_key("", "mimo") == "sk-mimo-secret-6666"
        assert api._resolve_saved_api_key("https://api.xiaomimimo.com/v1", "") == "sk-mimo-secret-6666"
        selected = api.select_model("mimo", "mimo-v2-flash")
        assert selected["success"] is True
        assert selected["provider_id"] == "mimo"
        assert cfg.get("provider_id") == "mimo"
        assert cfg.get("api_key") == "sk-mimo-secret-6666"


class TestBackupMultiProvider:
    def test_password_backup_roundtrips_multiple_provider_keys(self, tmp_path):
        src_file = tmp_path / "src_config.json"
        cfg = _fresh_store(src_file)
        cfg.update({"api_key": "sk-deepseek-aaaa"})
        cfg.set_provider_config("minimax", {
            "api_url": "https://api.minimax.cn",
            "api_model": "MiniMax-M4",
            "models": ["MiniMax-M4", "MiniMax-M3.1-Flash"],
            "api_key": "sk-minimax-bbbb",
        })
        cfg.select_model("minimax", "MiniMax-M4")
        svc = BackupService(
            config_store=cfg, config_file=src_file, database_file=tmp_path / "missing.db")
        backup = tmp_path / "backup.zip"
        exported = svc.export_backup(str(backup), password="pw-multi")
        assert exported["success"] is True

        with zipfile.ZipFile(backup) as zf:
            raw = zf.read("config.json").decode("utf-8")
            saved = json.loads(raw)
        assert "sk-deepseek-aaaa" not in raw
        assert "sk-minimax-bbbb" not in raw
        saved_providers = saved["provider_configs"]
        assert saved_providers["deepseek"]["api_key_portable"].startswith("pbgcm1:")
        assert saved_providers["minimax"]["api_key_portable"].startswith("pbgcm1:")
        assert "api_key_enc" not in saved_providers["minimax"]
        assert "has_api_key" not in saved_providers["minimax"]

        dst_file = tmp_path / "dst_config.json"
        dst = _fresh_store(dst_file)
        dst_svc = BackupService(
            config_store=dst, config_file=dst_file, database_file=tmp_path / "missing.db")
        assert dst_svc.preview_backup(str(backup))["need_password"] is True
        assert dst_svc.import_backup(str(backup), password="wrong")["success"] is False
        imported = dst_svc.import_backup(str(backup), password="pw-multi")
        assert imported["success"] is True

        reloaded = ConfigStore(dst_file)
        assert reloaded.get_provider_config("deepseek")["api_key"] == "sk-deepseek-aaaa"
        assert reloaded.get_provider_config("minimax")["api_key"] == "sk-minimax-bbbb"
        assert reloaded.get_provider_config("minimax")["models"] == [
            "MiniMax-M4", "MiniMax-M3.1-Flash"]
        assert reloaded.get("provider_id") == "minimax"
        assert reloaded.get("api_key") == "sk-minimax-bbbb"
        assert reloaded.get("api_model") == "MiniMax-M4"


class TestMultiProviderFrontendContracts:
    def test_settings_tabs_and_default_general(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        assert 'id="settings-tabs"' in html
        for tab in ("general", "hotkeys", "engine", "terms", "backup"):
            assert f'data-settings-tab="{tab}"' in html
            assert f'data-settings-tab-panel="{tab}"' in html
        assert 'data-settings-tab="general" role="tab" aria-selected="true"' in html
        assert 'class="settings-tab-panel active" id="settings-panel-general"' in html
        assert 'id="translate-model-select"' in html
        assert 'id="translate-model-picker"' in html
        js = (ROOT / "web" / "scripts" / "settings.js").read_text(encoding="utf-8")
        assert "export function setSettingsTab" in js
        assert "setSettingsTab('general')" in js
        app = (ROOT / "web" / "scripts" / "app.js").read_text(encoding="utf-8")
        assert "setSettingsTab('general')" in app
        translate = (ROOT / "web" / "scripts" / "translate.js").read_text(encoding="utf-8")
        assert "refreshTranslateModelPicker" in translate
        assert "select_model" in translate
        assert "focusModelConfig" in translate
        assert "setSettingsTab('engine')" in js
        css = (ROOT / "web" / "styles" / "main.css").read_text(encoding="utf-8")
        assert ".settings-tabs" in css
        assert ".settings-tab-panel" in css
        assert ".model-picker" in css

    def test_multi_provider_settings_and_model_picker_script(self):
        settings_js = (ROOT / "web" / "scripts" / "settings.js").read_text(encoding="utf-8")
        for token in ("save_provider_config", "collectProviderFormFields", "providerHasKey",
                      "providerConfig", "applyProviderToForm", "state.providerConfigs"):
            assert token in settings_js
        assert "detectProviderFromUrl" not in settings_js
        translate_js = (ROOT / "web" / "scripts" / "translate.js").read_text(encoding="utf-8")
        for token in ("providerConfigs", "optgroup", "onTranslateModelChange"):
            assert token in translate_js
        assert "option.textContent = model;" in translate_js
        assert "option.textContent = activeModel;" in translate_js
        assert "option.textContent = `${name} · ${model}`;" not in translate_js
        components_js = (ROOT / "web" / "scripts" / "components.js").read_text(encoding="utf-8")
        assert "qx-select-group-label" in components_js
        assert "child.tagName === 'OPTGROUP'" in components_js
        assert "menu.classList.toggle('has-groups', hasGroups);" in components_js
        assert "menu.style.width = 'max-content';" in components_js
        components_css = (ROOT / "web" / "styles" / "components.css").read_text(encoding="utf-8")
        assert ".qx-select-group-label" in components_css
        assert (
            ".qx-select-menu.has-groups .qx-select-option {\n"
            "    font-size: 11px;\n"
            "    padding-left: 18px;\n"
            "}" in components_css
        )
        assert (
            ".qx-select-group-label {\n"
            "    padding: 8px 10px 4px;\n"
            "    color: var(--text-primary);\n"
            "    font-size: 13px;" in components_css
        )

    def test_model_config_accordion_and_general_refresh_contracts(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        assert ">模型配置</button>" in html
        assert 'id="settings-tab-engine"' in html
        engine_panel = html.split('id="settings-panel-engine"')[1].split('id="settings-panel-terms"')[0]
        assert '<h3 class="card-title">翻译引擎</h3>' not in engine_panel
        assert 'id="provider-select"' not in engine_panel
        assert 'id="provider-hint"' not in engine_panel
        assert 'id="api-key-status"' not in engine_panel
        assert 'for="api-url">Base URL</label>' in engine_panel
        fallback_idx = engine_panel.index('id="bing-fallback-toggle"')
        list_idx = engine_panel.index('id="provider-config-list"')
        editor_idx = engine_panel.index('id="provider-editor"')
        add_idx = engine_panel.index('id="add-provider-btn"')
        assert fallback_idx < list_idx < editor_idx < add_idx
        general_panel = html.split('id="settings-panel-general"')[1].split('id="settings-panel-hotkeys"')[0]
        assert '<h3 class="card-title">通用</h3>' not in general_panel
        assert '<h4 class="settings-section-title">' not in general_panel
        section_titles = ["系统设置", "外观设置", "翻译行为", "历史记录"]
        positions = [general_panel.index(f'<h3 class="card-title">{title}</h3>') for title in section_titles]
        assert positions == sorted(positions)
        assert general_panel.count('<div class="settings-card qx-card">') == 4
        system_part = general_panel[positions[0]:positions[1]]
        appearance_part = general_panel[positions[1]:positions[2]]
        behavior_part = general_panel[positions[2]:positions[3]]
        history_part = general_panel[positions[3]:]
        for marker in ("id=\"launch-at-startup\"", "id=\"close-behavior-wrap\"", 'data-minimize="false"', 'data-minimize="true"'):
            assert marker in system_part
        for marker in ('id="theme-mode-wrap"', 'id="font-size-select"', 'id="font-family-select"', 'id="selection-mode-wrap"'):
            assert marker in appearance_part
        for marker in ('id="hover-btn-toggle"', 'id="clipboard-auto-toggle"', 'id="auto-copy"'):
            assert marker in behavior_part
        for marker in ('id="history-dedupe-toggle"', 'id="history-retention-select"'):
            assert marker in history_part
        assert 'id="minimize-to-tray"' not in general_panel
        assert 'class="setting-inline-row"' in history_part
        assert '<option value="default">系统默认</option>' in appearance_part
        assert '>JetBrains Mono</option>' in appearance_part
        assert '系统默认（' not in appearance_part
        assert 'JetBrains Mono（' not in appearance_part
        assert 'id="font-size-select" class="qx-select setting-select setting-select-auto"' in appearance_part
        assert 'id="font-family-select" class="qx-select setting-select setting-select-auto"' in appearance_part
        assert 'id="history-retention-select" class="qx-select setting-select setting-select-auto"' in history_part

        js = (ROOT / "web" / "scripts" / "settings.js").read_text(encoding="utf-8")
        for token in ("renderProviderConfigList", "renderAddProviderOptions", "expandProvider",
                      "collapseProvider", "addProvider", "focusModelConfig", "selectCloseBehavior",
                      "updateCloseBehaviorHighlight"):
            assert token in js
        assert "providerSelect" not in js
        assert "renderProviderHint" not in js
        assert "apiKeyStatus" not in js
        css = (ROOT / "web" / "styles" / "main.css").read_text(encoding="utf-8")
        assert ".setting-select-auto" in css
        assert ".setting-select-size" not in css
        assert ".setting-select-family" not in css
        assert ".setting-select-retention" not in css
        assert ".settings-section-title" not in css
        assert ".setting-inline-row" in css
        assert "max-height: 190px;" in css and "overflow-y: auto;" in css
        assert ".provider-item-chevron" in css and ".provider-add-row" in css
        assert ".model-config-card {\n    padding-top: 0;\n    padding-bottom: 0;\n}" in css
        assert ".provider-fallback-row {\n    min-height: 52px;" in css
        assert ".provider-item-header {\n    display: flex;\n    align-items: center;\n    justify-content: space-between;\n    gap: 10px;\n    width: 100%;\n    height: 52px;" in css
        assert ".provider-add-row {\n    display: flex;\n    align-items: center;\n    gap: 8px;\n    width: 100%;\n    height: 52px;" in css

    def test_billing_tooltip_dedup_and_three_summary_cards(self):
        js = (ROOT / "web" / "scripts" / "billing.js").read_text(encoding="utf-8")
        assert "buildModelTooltipContent" in js
        assert "billing-tooltip-header" in js
        assert "billing-tooltip-models" in js
        assert "billing-tooltip-model" in js
        assert "billing-bar billing-fill-${segment.idx}" in js
        assert "billing-point-hit" in js
        assert "buildTooltipContent" not in js
        assert "billing-tooltip-total" not in js
        assert "billingModelCount" not in js
        assert "billingTopModel" not in js
        state_js = (ROOT / "web" / "scripts" / "state.js").read_text(encoding="utf-8")
        assert "billingModelCount" not in state_js
        assert "billingTopModel" not in state_js
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        assert 'id="billing-model-count"' not in html
        assert 'id="billing-top-model"' not in html
        assert html.count('class="billing-stat ') == 3
        assert 'id="billing-extra-cost-card"' not in html
        css = (ROOT / "web" / "styles" / "billing.css").read_text(encoding="utf-8")
        assert "grid-template-columns: repeat(3, minmax(0, 1fr));" in css
        assert (
            ".billing-tooltip-date {\n"
            "    flex: 0 0 auto;\n"
            "    color: var(--text-primary);\n"
            "    font-weight: 600;\n"
            "    white-space: nowrap;" in css
        )
        assert (
            ".billing-tooltip-name {\n"
            "    display: block;\n"
            "    min-width: 0;\n"
            "    max-width: 150px;\n"
            "    overflow: hidden;\n"
            "    text-overflow: ellipsis;\n"
            "    white-space: nowrap;\n"
            "}" in css
        )
        assert ".billing-tooltip-models {\n    display: flex;\n    flex-direction: column;\n    align-items: flex-end;" in css
        assert ".billing-bar {" in css and ".billing-point-hit {" in css
        assert ".billing-tooltip-total" not in css

    def test_minimax_token_plan_quota_ui_contracts(self):
        js = (ROOT / "web" / "scripts" / "settings.js").read_text(encoding="utf-8")
        for token in ("liveTokenPlanQuota", "renderQuotaUsage", "formatPlanLabel",
                      "plan_type !== 'token_plan'", "套餐额度", "按套餐额度消耗计费",
                      "gift: '赠金'", "credit: '信用额度'",
                      "providerPlanTierSelect", "save_provider_plan_price",
                      "save_provider_plan_total_credits", "save_provider_plan_price_options",
                      "reset_provider_plan_pricing", "model-plan-actions",
                      "closest('.qx-select')", "refreshSelect"):
            assert token in js
        quota_js = (ROOT / "web" / "scripts" / "quota.js").read_text(encoding="utf-8")
        for token in ("renderQuotaUsage", "quota-window", "quota-progress-fill",
                      "额度已用尽", "formatQuotaAmount", "formatPlanLabel",
                      "formatPlanTier", "window.unit"):
            assert token in quota_js
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        assert 'id="model-pricing-title"' in html
        assert 'id="billing-quota"' not in html
        assert 'id="billing-total-cost-label"' in html
        assert 'id="billing-extra-cost-card"' not in html
        assert '总费用' in html and '每日费用（元）' in html
        assert 'id="billing-footnote-text"' not in html
        assert 'id="billing-chart-title"' in html
        assert 'id="billing-table-cost-label"' in html
        assert 'id="provider-plan-tier-select"' in html
        state_js = (ROOT / "web" / "scripts" / "state.js").read_text(encoding="utf-8")
        assert "elements.modelPricingTitle = byId('model-pricing-title');" in state_js
        assert "elements.providerPlanTierSelect = byId('provider-plan-tier-select');" in state_js
        assert "elements.billingQuota" not in state_js
        assert "elements.billingExtraCostCard" not in state_js
        assert "elements.billingFootnoteText" not in state_js
        billing_js = (ROOT / "web" / "scripts" / "billing.js").read_text(encoding="utf-8")
        for token in ("formatMoney", "formatBillingAmount", "formatAxisAmount",
                      "billing-table-spacer", "updateTableSpacer",
                      "Math.max(CHART_HEIGHT, Math.floor(container.clientHeight || 0))"):
            assert token in billing_js
        for token in ("formatSummaryTotals", "isMixedUnits", "by_unit", "formatCredits",
                      "billing-extra", "总消耗额度"):
            assert token not in billing_js
        assert "get_token_plan_quota" not in billing_js
        assert "renderBillingQuota" not in billing_js
        assert "billing-quota" not in billing_js
        for token in ("元档", "plan_price_cny", "formatPlanLabel"):
            assert token in quota_js
        css = (ROOT / "web" / "styles" / "main.css").read_text(encoding="utf-8")
        for token in (".model-pricing-balance.is-quota", ".model-pricing-tier-select .qx-select-trigger",
                      ".quota-usage",
                      ".quota-window", ".quota-progress", ".quota-progress-fill",
                      ".quota-window.exhausted .quota-progress-fill"):
            assert token in css
        billing_css = (ROOT / "web" / "styles" / "billing.css").read_text(encoding="utf-8")
        assert ".billing-quota" not in billing_css
        assert ".billing-stat-primary {\n    background" not in billing_css
        assert ".billing-card:has(.billing-chart-wrap:not(.hidden))" in billing_css
        assert ".billing-card:has(.billing-table-wrap:not(.hidden))" in billing_css
        assert ".billing-table-total {\n    position: sticky;\n    bottom: 0;" in billing_css
        assert "border-collapse: separate;" in billing_css
        assert ".is-mixed" not in billing_css
