"""Dashboard regressions for metric scopes, saved instruments and worker lifetime."""
from copy import deepcopy
from threading import current_thread, main_thread

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor

from pa_agent.config.settings import Settings
from pa_agent.gui.dashboard import DashboardWidget, HistoryMetricsWorker
from pa_agent.gui.theme import apply_theme, palette
from pa_agent.gui.watchlist import WatchlistPanel
from pa_agent.records.outcome_metrics import outcome_report


def _row(identifier, *, source="tradingview", timeframe="5m", status="expired"):
    return {
        "identity": {"symbol": "QQQ", "source": source, "exchange": "NASDAQ",
                     "timeframe": timeframe, "adjustment": "provider"},
        "submitted_at_ms": identifier, "elapsed_seconds": 215,
        "record_path": f"/saved/{identifier}.json",
        "next_bar": {"status": status, "expected_direction": -1},
        "order": {"status": "no_order"},
    }


def _dashboard(qtbot, monkeypatch, rows):
    monkeypatch.setattr(DashboardWidget, "refresh", lambda self: None)
    widget = DashboardWidget(Settings())
    qtbot.addWidget(widget)
    widget._apply_report(outcome_report(rows))
    return widget


def test_expired_next_bar_predictions_do_not_borrow_other_stream_accuracy(qtbot, monkeypatch):
    legacy = _row(10, timeframe="15m", status="scored")
    legacy["next_bar"]["correct"] = True
    rows = [legacy] + [_row(100 + index) for index in range(12)]
    rows.append(_row(200, status="pending"))
    widget = _dashboard(qtbot, monkeypatch, rows)
    assert widget.stream_filter.currentData()["timeframe"] == "5m"
    assert widget.metrics["next"][0].text() == "—"
    assert "命中 0 / 可评分 0" in widget.metrics["next"][1].text()
    assert "过期 12 · 待判定 1 · 弃权 0" in widget.metrics["next"][1].text()
    assert "不下单 13" in widget.metrics["order"][1].text()
    assert widget.metrics["potential"][0].text() == "—"
    assert widget.table.rowCount() == 2


def test_pending_outcome_discloses_estimated_time_to_close(qtbot, monkeypatch):
    row = _row(200, status="pending")
    row["next_bar"]["timing"] = {"status": "awaiting_target", "scheduled_remaining_ms": 82_810}
    widget = _dashboard(qtbot, monkeypatch, [row])
    assert "发布时距预计收盘 1 分 23 秒" in widget.detail_text.text()
    assert "待后续行情核验目标 K 线，暂不计评分" in widget.detail_text.text()
    assert "已过期" not in widget.detail_text.text()
    assert "可评分 0" in widget.metrics["next"][1].text()


def test_actual_target_remaining_time_does_not_hide_missing_historical_definition(qtbot, monkeypatch):
    row = _row(200, status="definition_unknown")
    row["next_bar"]["timing"] = {"status": "on_time", "remaining_ms": 82_810}
    widget = _dashboard(qtbot, monkeypatch, [row])
    assert "发布时距目标 K 线收盘 1 分 23 秒" in widget.detail_text.text()
    assert "缺少发布时的预测定义" in widget.detail_text.text()
    assert "不计入准确率" in widget.detail_text.text()
    assert "可评分 0" in widget.metrics["next"][1].text()
    assert "口径缺失 1" in widget.metrics["next"][1].text()


def test_history_type_filter_and_double_click_keep_original_record_path(qtbot, monkeypatch):
    widget = _dashboard(qtbot, monkeypatch, [_row(100), _row(200, status="pending")])
    widget.view_filter.setCurrentIndex(widget.view_filter.findData("history"))
    widget.type_filter.setCurrentIndex(widget.type_filter.findData("expired"))
    assert widget.table.rowCount() == 1
    with qtbot.waitSignal(widget.record_requested) as emitted:
        widget.table.cellDoubleClicked.emit(0, 0)
    assert emitted.args == ["/saved/100.json"]


def test_watchlist_preserves_saved_instrument_fields_and_emits_one_change(qtbot, monkeypatch):
    widget = _dashboard(qtbot, monkeypatch, [_row(100)])
    entry = {"id": "q-5", "label": "纳指 ETF", "symbol": "QQQ", "source": "tradingview",
             "exchange": "NASDAQ", "timeframe": "5m", "news_query": "QQQ Nasdaq"}
    original = deepcopy(entry)
    widget.set_watchlist([entry])
    widget._apply_report(outcome_report([_row(100)]))
    widget.watchlist.list.setCurrentItem(widget.watchlist.list.topLevelItem(0))
    with qtbot.waitSignal(widget.instrument_requested) as opened:
        qtbot.mouseClick(widget.open_workspace_button, Qt.MouseButton.LeftButton)
    assert all(opened.args[0][key] == value for key, value in original.items())
    with qtbot.waitSignal(widget.watchlist_changed) as changed:
        qtbot.mouseClick(widget.watchlist.remove_button, Qt.MouseButton.LeftButton)
    assert changed.args == [[]]
    assert entry == original
    assert widget.watchlist.list.topLevelItemCount() == 0


def test_watchlist_replacement_does_not_emit_selection_or_persist(qtbot):
    widget = WatchlistPanel()
    qtbot.addWidget(widget)
    calls = []
    widget.changed.connect(calls.append)
    widget.selected.connect(calls.append)
    widget.set_entries([{"id": "btc", "symbol": "BTCUSDT", "source": "binance", "timeframe": "5m"}])
    assert calls == []


def test_history_metrics_runs_off_main_thread(qtbot, monkeypatch, tmp_path):
    observed = {}

    def build(directory, *, limit, cancel_token):
        observed.update(directory=directory, limit=limit, main=current_thread() is main_thread())
        return {"samples": 0}

    monkeypatch.setattr("pa_agent.gui.dashboard.build_history_metrics", build)
    worker = HistoryMetricsWorker(tmp_path)
    with qtbot.waitSignal(worker.ready) as result:
        worker.start()
    assert worker.wait(2000)
    assert observed == {"directory": tmp_path, "limit": 200, "main": False}
    assert result.args == [{"samples": 0}]
    worker.deleteLater()


def test_theme_change_keeps_rows_and_semantic_foreground(qtbot, qapp, monkeypatch):
    widget = _dashboard(qtbot, monkeypatch, [_row(100)])
    widget.show()
    apply_theme(qapp, "light")
    qapp.processEvents()
    assert widget.table.rowCount() == 1
    assert widget.table.item(0, 3).foreground().color() == QColor(palette()["accent"])
    assert "background: #ffffff" in widget.styleSheet()
    apply_theme(qapp, "dark")
    qapp.processEvents()
    assert widget.table.item(0, 3).foreground().color() == QColor(palette()["accent"])
    assert "background: #101318" in widget.styleSheet()
