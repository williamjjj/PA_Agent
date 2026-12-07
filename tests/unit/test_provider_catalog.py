"""Request boundaries and profile isolation for the desktop provider editor."""
from pathlib import Path
from unittest.mock import MagicMock
import json

import pytest

from pa_agent.ai import local_harness
from pa_agent.ai.deepseek_client import DeepSeekClient, _resolve_thinking_params
from pa_agent.ai.provider_catalog import (
    OPENAI_CURRENT_MODELS, PRESET_BY_ID, apply_request_options, capabilities,
    check_input_budget, infer_provider, model_context_limit, model_input_limit,
)
from pa_agent.config.settings import AIProviderSettings, Settings


@pytest.mark.parametrize("provider, model, enabled, effort, extras, expected_effort", [
    ("deepseek", "deepseek-flash", True, "max", {"thinking": {"type": "enabled"}}, "max"),
    ("deepseek", "deepseek-flash", False, "max", {"thinking": {"type": "disabled"}}, None),
    ("openai", "gpt-5.4", False, "high", {}, "none"),
    ("openai", "gpt-6.2-sol", False, "max", {}, "max"),
    ("openai", "gpt-6.2-astra", False, "xhigh", {}, "xhigh"),
    ("google", "gemini-4-hydrogen", False, "xhigh", {}, "xhigh"),
    ("glm", "glm-4.7", True, "high", {"thinking": {"type": "enabled"}}, None),
    ("glm", "glm-5.2", True, "max", {"thinking": {"type": "enabled"}}, "max"),
    ("minimax", "MiniMax-M4", False, "max", {"reasoning_split": True}, "max"),
    ("qwen", "qwen-plus", True, "high", {"enable_thinking": True}, None),
    ("openrouter", "openai/gpt-5.4", True, "high", {"reasoning": {"effort": "high"}}, None),
    ("custom", "unknown-model", True, "max", {}, None),
])
def test_supported_request_parameters(provider, model, enabled, effort, extras, expected_effort):
    settings = AIProviderSettings(provider_id=provider, model=model, thinking=enabled, reasoning_effort=effort)
    assert _resolve_thinking_params(settings, thinking=None, reasoning_effort=None) == (extras, expected_effort)


def test_request_speed_and_output_fields_follow_provider():
    settings = AIProviderSettings(provider_id="openai", model="gpt-5.4", api_speed="priority")
    kwargs = {"max_tokens": 384_000, "temperature": 0}
    apply_request_options(settings, kwargs)
    assert kwargs == {"service_tier": "priority"}
    settings.provider_id = "google"
    settings.model = "gemini-4-hydrogen"
    kwargs = {"max_tokens": 384_000}
    apply_request_options(settings, kwargs)
    assert kwargs == {"service_tier": "priority"}


def test_host_inference_does_not_match_substrings():
    assert infer_provider("https://api.deepseek.com/v1") == "deepseek"
    assert infer_provider("https://api.deepseek.com.evil.test/v1") == "custom"


@pytest.mark.parametrize("model", OPENAI_CURRENT_MODELS)
def test_openai_current_model_limits_and_tiers(model):
    assert PRESET_BY_ID["openai"].model == "gpt-6.2-sol"
    cap = capabilities("openai", model)
    assert cap.efforts == ("low", "medium", "high", "xhigh", "max")
    assert cap.always_thinking and not cap.toggle
    assert model_context_limit("openai", model) == 1_050_000
    assert model_input_limit("openai", model) == 922_000
    settings = AIProviderSettings(provider_id="openai", model=model, api_speed="priority")
    kwargs = {"temperature": 0, "top_p": 1, "logprobs": False, "top_logprobs": 0, "max_tokens": 384000}
    apply_request_options(settings, kwargs)
    assert kwargs == {"service_tier": "fast"}
    settings.api_speed = "flex"
    with pytest.raises(ValueError, match="速度档位"):
        apply_request_options(settings, {})


def test_current_model_input_ceiling_and_local_budget_are_independent(monkeypatch):
    monkeypatch.setattr("pa_agent.ai.token_counter.estimate_tokens", lambda _: 922_001)
    settings = AIProviderSettings(provider_id="openai", model="gpt-6.2-sol", context_window=1_050_000)
    with pytest.raises(ValueError, match="922,000"):
        check_input_budget(settings, [])
    settings.backend = "codex"
    settings.context_window = 550_000
    monkeypatch.setattr("pa_agent.ai.token_counter.estimate_tokens", lambda _: 550_000)
    check_input_budget(settings, [])
    assert settings.context_window == 550_000


def test_latest_model_ui_disables_flex_and_keeps_model_editable(qtbot):
    from pa_agent.gui.ai_model_settings_dialog import AIModelSettingsDialog
    dialog = AIModelSettingsDialog(Settings())
    qtbot.addWidget(dialog)
    dialog._provider_combo.setCurrentIndex(dialog._provider_combo.findData("openai"))
    assert dialog._model_edit.text() == "gpt-6.2-sol"
    assert not dialog._model_edit.isReadOnly()
    flex = dialog._api_speed.findData("flex")
    assert not dialog._api_speed.model().item(flex).isEnabled()
    assert not dialog._thinking_check.isEnabled()
    assert "922,000" in dialog._context_note.text()
    dialog._model_edit.setText("gpt-5.4")
    assert dialog._api_speed.model().item(flex).isEnabled()


def test_input_budget_rejects_before_network(monkeypatch):
    import pa_agent.ai.deepseek_client as module
    monkeypatch.setattr("pa_agent.ai.token_counter.estimate_tokens", lambda _: 2000)
    network = MagicMock()
    monkeypatch.setattr(module, "_OpenAI", network)
    client = DeepSeekClient(AIProviderSettings(context_window=1024))
    with pytest.raises(ValueError, match="2,000"):
        client.chat([{"role": "user", "content": "market data"}])
    assert not network.called


def test_provider_switch_restores_separate_keys_and_models(qtbot, monkeypatch):
    from pa_agent.gui import ai_model_settings_dialog as ui
    monkeypatch.setattr(ui, "save_settings", lambda *args: None)
    settings = Settings(provider={"api_key": "deepseek-test-key"})
    dialog = ui.AIModelSettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog._provider_combo.setCurrentIndex(dialog._provider_combo.findData("openai"))
    assert dialog._api_key_edit.text() == ""
    assert dialog._model_edit.text() == PRESET_BY_ID["openai"].model
    dialog._api_key_edit.setText("openai-test-key")
    dialog._provider_combo.setCurrentIndex(dialog._provider_combo.findData("deepseek"))
    assert dialog._api_key_edit.text() == "deepseek-test-key"
    dialog._on_save()
    assert settings.provider.api_profiles["openai"]["api_key"] == "openai-test-key"
    assert settings.provider.api_key == "deepseek-test-key"


def test_unsupported_controls_disabled_and_no_advertisements(qtbot):
    from PyQt6.QtWidgets import QPushButton
    from pa_agent.gui.ai_model_settings_dialog import AIModelSettingsDialog
    dialog = AIModelSettingsDialog(Settings())
    qtbot.addWidget(dialog)
    dialog._provider_combo.setCurrentIndex(dialog._provider_combo.findData("minimax"))
    assert not dialog._thinking_check.isEnabled()
    assert dialog._thinking_check.isChecked()
    assert not dialog._api_speed.isEnabled()
    assert dialog._reasoning_effort_combo.isEnabled()
    dialog._backend_combo.setCurrentIndex(dialog._backend_combo.findData("dsh"))
    assert not dialog._harness_effort.isEnabled()
    assert not dialog._codex_speed.isEnabled()
    assert "headless" in dialog._harness_status.text()
    assert all("无限" not in button.text() for button in dialog.findChildren(QPushButton))


def test_new_harness_commands_use_stdin_and_documented_interfaces():
    dsh = local_harness._command(AIProviderSettings(backend="dsh"), Path("dsh.exe"))
    assert dsh[-1] == "-"
    assert dsh[1:3] == ["--profile", "headless"]
    assert dsh[dsh.index("--approval-policy") + 1] == "never"
    trae = local_harness._command(AIProviderSettings(backend="trae", harness_model="model-id"), Path("traecli.exe"))
    assert trae[1] == "exec" and trae[-1] == "-"
    assert trae[trae.index("--sandbox") + 1] == "read-only"


def test_dsh_only_accepts_completed_final_and_sums_usage():
    events = [
        {"type": "status", "phase": "step_end", "usage": {"inputTokens": 100, "outputTokens": 20, "cacheReadTokens": 50}},
        {"type": "status", "phase": "step_end", "usage": {"inputTokens": 200, "outputTokens": 30, "cacheReadTokens": 80}},
        {"type": "final", "reason": {"kind": "completed"}, "text": "answer"},
    ]
    answer, usage = local_harness._extract_result("dsh", "\n".join(map(json.dumps, events)), usage_audit={})
    assert answer == "answer"
    assert usage.total_tokens == 350 and usage.cached_prompt_tokens == 130
    events[-1]["reason"] = {"kind": "error"}
    with pytest.raises(RuntimeError):
        local_harness._extract_result("dsh", "\n".join(map(json.dumps, events)))
