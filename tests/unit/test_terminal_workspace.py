"""Regressions for concurrent desktop routing, result isolation and thread cleanup."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtWidgets import QMenuBar

from pa_agent.app_context import AppContext
from pa_agent.config.settings import Settings
from pa_agent.data.base import KlineBar
from pa_agent.gui.main_window import MainWindow
from pa_agent.gui.multi_timeframe_worker import MultiTimeframeWorker
from pa_agent.gui.worker_lifetime import _retired_workers


def bars(timeframe):
    step = {"5m": 300_000, "15m": 900_000, "1h": 3_600_000}[timeframe]
    latest = int(time.time() * 1000) // step * step - step
    return [KlineBar(i + 1, latest - i * step, 100, 103, 99, 102, 10)
            for i in range(80)]


@pytest.fixture
def terminal(qtbot, monkeypatch):
    settings = Settings(provider={"api_key": "test-only"})
    settings.general.news_auto_refresh = False
    settings.general.last_data_source = "tradingview"
    settings.general.last_symbol = "QQQ"
    settings.general.last_timeframe = "5m"
    settings.general.analysis_bar_count = 20
    settings.general.analysis_timeframes = ["5m", "1h"]
    source = SimpleNamespace(supported_timeframes=lambda: ["5m", "1h"])
    window = MainWindow(AppContext(settings=settings, data_source=source))
    qtbot.addWidget(window)
    window._on_record_ready = Mock()
    window._on_analysis_finished = Mock()
    monkeypatch.setattr(MultiTimeframeWorker, "_fetch_bars", lambda self, tf: bars(tf))
    yield window
    window._cancel_analysis_worker()
    qtbot.waitUntil(lambda: not _retired_workers, timeout=5000)


def test_two_workspaces_have_no_menu_and_keep_help_shortcut(terminal):
    assert not terminal.findChildren(QMenuBar)
    assert set(terminal._navigation.buttons) == {"home", "chart", "news", "review", "settings", "help"}
    assert terminal._pages.currentWidget() is terminal._dashboard
    assert any(action.shortcut().toString() == "F1" for action in terminal.actions())
    terminal._show_terminal_page("chart")
    assert terminal._navigation.buttons["chart"].property("current")


def test_concurrent_results_keep_frames_and_deliver_primary_once(terminal, monkeypatch, qtbot):
    from pa_agent.orchestrator.two_stage import _build_empty_record

    barrier = threading.Barrier(2)
    calls = []
    class Engine:
        def submit(self, frame, cancel, event, **kwargs):
            calls.append((frame.timeframe, threading.get_ident()))
            barrier.wait(timeout=3)
            kwargs["on_stage1_content"]("result " + frame.timeframe)
            record = _build_empty_record(frame, terminal._ctx.settings)
            return record.model_copy(update={"stage1_diagnosis": {"direction": "bullish"},
                "stage2_decision": {"decision": {"order_type": "不下单"}}})
    monkeypatch.setattr(MultiTimeframeWorker, "_build_engine", lambda self, tf: Engine())
    terminal._start_analysis_with_bars("QQQ", "5m", 20, bars("5m"))
    qtbot.waitUntil(lambda: not terminal._analysis_in_progress, timeout=5000)
    assert len({thread for tf, thread in calls}) == 2
    assert set(terminal._batch_records) == {"5m", "1h"}
    assert all(frame.timeframe == tf for tf, frame in terminal._batch_frames.items())
    terminal._on_record_ready.assert_called_once()
    assert terminal._on_record_ready.call_args.args[0].meta.timeframe == "5m"
    terminal._batch_selector.setCurrentIndex(1)
    terminal._batch_selector.setCurrentIndex(0)
    terminal._on_record_ready.assert_called_once()
    assert "跨周期规则汇总" in terminal._batch_summary.text()


def test_cancelled_batch_releases_registered_threads(terminal, monkeypatch, qtbot):
    entered = threading.Event()
    class Engine:
        def submit(self, frame, cancel, event, **kwargs):
            entered.set()
            while not cancel.is_set():
                time.sleep(.01)
    monkeypatch.setattr(MultiTimeframeWorker, "_build_engine", lambda self, tf: Engine())
    terminal._start_analysis_with_bars("QQQ", "5m", 20, bars("5m"))
    qtbot.waitUntil(entered.is_set, timeout=5000)
    terminal._on_cancel_task()
    qtbot.waitUntil(lambda: not _retired_workers, timeout=5000)
    assert not terminal._analysis_in_progress
    assert terminal._worker is None
    terminal._on_record_ready.assert_not_called()


def test_saved_result_keeps_original_bar_anchor(terminal, qtbot):
    from pa_agent.data.snapshot import take_snapshot_from_bars
    from pa_agent.gui.record_result_dialog import RecordResultDialog
    from pa_agent.orchestrator.two_stage import _build_empty_record
    from tests.fixtures.ai_payloads import VALID_STAGE1, VALID_STAGE2_ORDER

    frame = take_snapshot_from_bars(bars("1h"), 20, "QQQ", "1h")
    record = _build_empty_record(frame, terminal._ctx.settings)
    record = record.model_copy(update={"stage1_diagnosis": VALID_STAGE1,
                                       "stage2_decision": {**VALID_STAGE2_ORDER,
                                           "next_bar_prediction": {"direction": "bullish",
                                                                   "unpredictable": False}}})
    record.meta.completed_at_ms = 123456789
    record.meta.ai_provider = {"backend": "codex", "model": "record-model", "reasoning_effort": "xhigh"}
    dialog = RecordResultDialog(record, settings=terminal._ctx.settings)
    qtbot.addWidget(dialog)
    assert dialog.chart._pending_decision["chart_anchor_ts"] == frame.bars[0].ts_open
    assert dialog.chart._pending_decision["chart_issued_at_ms"] == 123456789
    assert dialog.chart._pending_decision.get("next_bar_prediction")
    from pa_agent.gui.record_result_dialog import record_model_caption
    assert record_model_caption(record) == "codex · record-model · effort=xhigh"
    terminal._on_record_ready.assert_not_called()


def test_slower_selected_periods_keep_trigger_bar_and_original_quote(terminal, monkeypatch, qtbot):
    from pa_agent.orchestrator.two_stage import _build_empty_record

    terminal._ctx.settings.general.analysis_timeframes = ["15m", "1h"]
    identity = terminal._current_instrument()
    observed_at = int(time.time() * 1000)
    trigger_bars = bars("5m")
    terminal._ctx.market_observation = {**identity, "price": 102.5,
        "observed_at_ms": observed_at, "latest_closed_ts": trigger_bars[0].ts_open}
    quotes = {}
    def build(worker, timeframe):
        class Engine:
            def submit(self, frame, cancel, event, **kwargs):
                quotes[timeframe] = worker.quote_snapshot_fn(timeframe)
                record = _build_empty_record(frame, worker.settings)
                return record.model_copy(update={"stage1_diagnosis": {"direction": "bullish"},
                    "stage2_decision": {"decision": {"order_type": "不下单"}}})
        return Engine()
    monkeypatch.setattr(MultiTimeframeWorker, "_build_engine", build)
    terminal._start_analysis_with_bars("QQQ", "5m", 20, trigger_bars)
    qtbot.waitUntil(lambda: not terminal._analysis_in_progress, timeout=5000)
    assert terminal._keep_analysis_last_closed_ts == trigger_bars[0].ts_open
    for timeframe, quote in quotes.items():
        assert quote["timeframe"] == timeframe
        assert quote["observation_timeframe"] == "5m"
        assert quote["observed_at_ms"] == observed_at
        assert quote["price"] == 102.5
        assert "latest_closed_ts" not in quote
        assert quote["observation_latest_closed_ts"] == trigger_bars[0].ts_open
    assert terminal._ctx.market_observation["timeframe"] == "5m"
    terminal._keep_analysis_checkbox.blockSignals(True)
    terminal._keep_analysis_checkbox.setChecked(True)
    terminal._keep_analysis_checkbox.blockSignals(False)
    terminal._start_analysis_with_bars = Mock()
    terminal._check_keep_analysis(trigger_bars)
    terminal._check_keep_analysis(trigger_bars)
    terminal._start_analysis_with_bars.assert_not_called()
    terminal._on_record_ready.assert_not_called()


def test_partial_failure_preserves_successful_period(terminal, monkeypatch, qtbot):
    from pa_agent.orchestrator.two_stage import _build_empty_record

    def build(worker, timeframe):
        class Engine:
            def submit(self, frame, cancel, event, **kwargs):
                if timeframe == "5m":
                    raise RuntimeError("5m fixture error")
                record = _build_empty_record(frame, worker.settings)
                return record.model_copy(update={"stage1_diagnosis": {"direction": "bullish"},
                    "stage2_decision": {"decision": {"order_type": "不下单"}}})
        return Engine()
    monkeypatch.setattr(MultiTimeframeWorker, "_build_engine", build)
    terminal._start_analysis("QQQ", "5m", 20)
    qtbot.waitUntil(lambda: not terminal._analysis_in_progress, timeout=5000)
    assert set(terminal._batch_records) == {"1h"}
    assert "5m fixture error" in terminal._batch_summary.text()
    terminal._batch_selector.setCurrentIndex(1)
    assert terminal._inspect_result_button.isEnabled()
    terminal._on_record_ready.assert_not_called()
