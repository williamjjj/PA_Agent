"""The visible source limit must not silently replace the global target."""
from pa_agent.config.settings import Settings


def test_general_source_cap_preserves_target_on_save(qtbot, monkeypatch):
    import pa_agent.gui.general_settings_dialog as module

    monkeypatch.setattr(module, "save_settings", lambda *_: None)
    settings = Settings()
    window = {"requested_bars": 3000, "available_closed_bars": 1023, "actual_bars": 1023, "limited": True}
    dialog = module.GeneralSettingsDialog(settings, history_window=window)
    qtbot.addWidget(dialog)
    assert dialog._analysis_bar_count_spin.maximum() == 1023
    assert dialog._analysis_bar_count_spin.value() == 1023
    assert "3000" in dialog._history_window_label.text()
    dialog._on_save()
    assert settings.general.analysis_bar_count == 3000
    assert settings.general.auto_history_limit is True


def test_general_manual_target_and_auto_checkbox_save(qtbot, monkeypatch):
    import pa_agent.gui.general_settings_dialog as module

    monkeypatch.setattr(module, "save_settings", lambda *_: None)
    settings = Settings()
    window = {"requested_bars": 3000, "available_closed_bars": 1023, "actual_bars": 1023, "limited": True}
    dialog = module.GeneralSettingsDialog(settings, history_window=window)
    qtbot.addWidget(dialog)
    dialog._analysis_bar_count_spin.setValue(800)
    dialog._auto_history_limit_check.setChecked(False)
    assert dialog._analysis_bar_count_spin.maximum() == 5000
    assert dialog._analysis_bar_count_spin.value() == 800
    dialog._on_save()
    assert settings.general.analysis_bar_count == 800
    assert settings.general.auto_history_limit is False


def test_general_strict_to_auto_applies_observed_source_limit(qtbot):
    from pa_agent.gui.general_settings_dialog import GeneralSettingsDialog

    settings = Settings()
    settings.general.auto_history_limit = False
    window = {"requested_bars": 3000, "available_closed_bars": 1023, "actual_bars": 3000, "limited": False}
    dialog = GeneralSettingsDialog(settings, history_window=window)
    qtbot.addWidget(dialog)
    assert dialog._analysis_bar_count_spin.maximum() == 5000
    dialog._auto_history_limit_check.setChecked(True)
    assert dialog._analysis_bar_count_spin.maximum() == 1023
    assert dialog._analysis_bar_count_spin.value() == 1023
    assert dialog._target_bar_count == 3000
