"""The visible source limit must not silently replace the global target."""
from pa_agent.config.settings import Settings
from pa_agent.data.base import KlineBar
from pa_agent.data.snapshot import take_snapshot_from_bars


def history_bars(count):
    return [KlineBar(seq=i + 1, ts_open=(1_700_000_000 - i * 300) * 1000,
                     open=10, high=12, low=9, close=11, volume=100, closed=True)
            for i in range(count)]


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


def test_quant_window_shows_actual_and_restores_target_on_market_change(qtbot):
    from pa_agent.gui.quant_dialog import QuantDialog
    from pa_agent.gui.quant_source_worker import chart_from_frame

    frame = take_snapshot_from_bars(history_bars(1023), 1023, "RB0", "5m")
    chart = chart_from_frame(frame, "eastmoney_futures", market_kind="futures", requested_count=3000)
    dialog = QuantDialog(settings=Settings())
    qtbot.addWidget(dialog)
    dialog._set_chart(chart)
    assert dialog._bar_count.maximum() == 1023
    assert dialog._bar_count.value() == 1023
    assert dialog._target_bar_count == 3000
    assert "目标 3000" in dialog._status.text() and "实际 1023" in dialog._status.text()
    dialog._symbol.setText("AU0")
    assert dialog._bar_count.maximum() == 5000
    assert dialog._bar_count.value() == 3000
    dialog._set_chart(chart)
    dialog._tf.setCurrentText("1h")
    assert dialog._bar_count.maximum() == 5000
    assert dialog._bar_count.value() == 3000


def test_quant_current_frame_failure_clears_previous_research_data(qtbot):
    from pa_agent.gui.quant_dialog import QuantDialog

    previous = take_snapshot_from_bars(history_bars(1023), 1023, "RB0", "5m")
    too_short = take_snapshot_from_bars(history_bars(299), 299, "AU0", "5m")
    dialog = QuantDialog(previous, "eastmoney_futures", settings=Settings())
    qtbot.addWidget(dialog)
    assert dialog._chart is not None
    dialog._use_frame(too_short, "eastmoney_futures", "")
    assert dialog._chart is None
    assert all(not button.isEnabled() for button in dialog._buttons)
    assert "299" in dialog._notes.toPlainText()


def test_quant_worker_uses_real_available_window_and_enforces_research_minimum(qtbot, monkeypatch):
    from pa_agent.data import factory
    from pa_agent.gui.quant_source_worker import QuantSourceWorker

    class Source:
        count = 1023
        def connect(self): pass
        def subscribe(self, *_): pass
        def disconnect(self): pass
        def latest_snapshot(self, requested):
            assert requested == 3055
            return history_bars(self.count)

    source = Source()
    monkeypatch.setattr(factory, "create_data_source", lambda *_: source)
    worker = QuantSourceWorker("eastmoney_futures", Settings(), "RB0", "5m", 3000, "", "futures")
    results, errors = [], []
    worker.result_ready.connect(results.append)
    worker.failed.connect(errors.append)
    worker.run()
    assert len(results[0]["bars"]) == 1023
    assert results[0]["history_window"] == {
        "requested_bars": 3000, "available_closed_bars": 1023, "actual_bars": 1023, "limited": True}
    assert not errors
    source.count = 299
    worker.run()
    assert len(results) == 1
    assert "至少需要 300" in errors[0] and "299" in errors[0]
