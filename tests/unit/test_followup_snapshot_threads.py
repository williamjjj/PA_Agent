"""Follow-up snapshots freeze widgets on the GUI thread and format off-thread."""
from types import SimpleNamespace
from unittest.mock import MagicMock

from PyQt6.QtCore import QThread

from pa_agent.ai.deepseek_client import AIReply, AIUsage
from pa_agent.ai.prompt_assembler import PromptAssembler
from pa_agent.ai.session_ledger import SessionTokenLedger
from pa_agent.data.snapshot import build_display_frame, build_live_frame
from pa_agent.gui.main_window import MainWindow
from pa_agent.orchestrator.free_chat import FreeChatSession
from pa_agent.records.schema import AnalysisRecord, RecordMeta
from pa_agent.util.threading import CancelToken
from tests.e2e.test_smoke_happy_path import _make_ctx
from tests.fixtures.kline_bars import make_newest_first_bars


def _record():
    return AnalysisRecord(
        meta=RecordMeta(
            timestamp_local_iso="2026-12-02T00:00:00", timestamp_local_ms=1796140800000,
            symbol="QQQ", timeframe="5m", bar_count=3000,
            ai_provider={"model": "test"},
        ),
        kline_data=[], htf_text="", stage1_messages=[], stage2_messages=[],
        stage1_response=None, stage2_response=None, stage1_diagnosis=None,
        stage2_decision={"decision": {"order_type": "不下单"}},
        strategy_files_used=[], experience_loaded=[], exception=None, usage_total={},
    )


def test_followup_freezes_3000_closed_bars_before_background_format_and_send(qtbot, tmp_path, monkeypatch):
    ctx, writer = _make_ctx(tmp_path)
    ctx.settings.general.analysis_bar_count = 3000
    ctx.settings.general.decision_flow_auto_play = False
    ctx.ledger = SessionTokenLedger()
    window = MainWindow(ctx)
    qtbot.addWidget(window)
    ctx.data_source = SimpleNamespace(_connected=True)
    window._last_frame_ready_bars = make_newest_first_bars(3055, with_forming=True)
    window._on_record_ready_impl(_record())
    panel = window._stream_panel
    assert panel._session is not None
    assert panel._session._kline_snapshot_fn is None

    gui_thread = window.thread()
    observations = {}
    original_set_frame = window._chart_widget.set_frame_now
    original_format = PromptAssembler._render_kline_table

    def set_frame(frame, *args, **kwargs):
        observations["widget_thread"] = QThread.currentThread()
        observations["frozen_frame"] = frame
        return original_set_frame(frame, *args, **kwargs)

    def format_snapshot(frame):
        observations["format_thread"] = QThread.currentThread()
        observations["formatted_frame"] = frame
        return original_format(frame)

    def reply(messages, **kwargs):
        observations["model_thread"] = QThread.currentThread()
        observations["messages"] = messages
        return AIReply("follow-up", "", {}, AIUsage(), "test", 1)

    monkeypatch.setattr(window._chart_widget, "set_frame_now", set_frame)
    monkeypatch.setattr(PromptAssembler, "_render_kline_table", staticmethod(format_snapshot))
    ctx.client.stream_chat.side_effect = reply
    panel._input_edit.setText("分析最新走势")
    panel._on_send()
    qtbot.waitUntil(lambda: not panel._sending and panel._worker is None, timeout=10000)

    assert observations["widget_thread"] == gui_thread
    assert observations["format_thread"] != gui_thread
    assert observations["model_thread"] != gui_thread
    assert observations["formatted_frame"] is observations["frozen_frame"]
    assert len(observations["frozen_frame"].bars) == 3000
    assert all(bar.closed for bar in observations["frozen_frame"].bars)
    assert window._chart_refresh_paused
    assert "分析最新走势" in observations["messages"][-1]["content"]
    assert "当前图表K线数据" in observations["messages"][-1]["content"]
    assert writer.append_followup.call_count == 1


def test_explicit_snapshot_bypasses_callback_and_keeps_legacy_default():
    client = MagicMock()
    client.stream_chat.return_value = AIReply("answer", "", {}, AIUsage(), "test", 1)
    callback = MagicMock(return_value="legacy snapshot")
    session = FreeChatSession(
        base_record=_record(), client=client, assembler=MagicMock(),
        pending_writer=MagicMock(), ledger=SessionTokenLedger(), kline_snapshot_fn=callback,
    )
    session.send("question", CancelToken(), kline_snapshot="frozen snapshot")
    callback.assert_not_called()
    assert "frozen snapshot" in client.stream_chat.call_args.args[0][-1]["content"]
    session.send("without snapshot", CancelToken(), kline_snapshot="")
    callback.assert_not_called()
    assert client.stream_chat.call_args.args[0][-1]["content"] == "without snapshot"
    session.send("legacy question", CancelToken())
    callback.assert_called_once_with()
    assert "legacy snapshot" in client.stream_chat.call_args.args[0][-1]["content"]


def test_followup_live_chart_fallback_keeps_exactly_3000_closed_bars(qtbot, tmp_path, monkeypatch):
    ctx, _ = _make_ctx(tmp_path)
    ctx.settings.general.analysis_bar_count = 3000
    window = MainWindow(ctx)
    qtbot.addWidget(window)
    ctx.data_source = SimpleNamespace(_connected=False)
    window._last_frame_ready_bars = None
    now_ms = 1796140860000
    bars = make_newest_first_bars(3000, base_ts=1796140800, step_sec=900, with_forming=True)
    live_frame = build_live_frame(
        bars, 3000, window._symbol_combo.currentText(), window._tf_combo.currentText(),
        now_ms=now_ms,
    )
    assert live_frame is not None and len(live_frame.bars) == 3001
    window._chart_widget.set_frame_now(live_frame)
    monkeypatch.setattr(window, "_reference_now_ms", lambda: now_ms)

    snapshot = window._snapshot_frame_for_followup()

    assert len(snapshot.bars) == 3000
    assert all(bar.closed for bar in snapshot.bars)
    assert snapshot.bars[0].ts_open == live_frame.bars[1].ts_open
    assert snapshot.indicators.ema20 == live_frame.indicators.ema20[1:]
    assert snapshot.indicators.atr14 == live_frame.indicators.atr14[1:]
    assert window._chart_widget.displayed_frame() is snapshot
    assert window._chart_refresh_paused


def test_followup_rejects_old_100_bar_chart_without_locking_input(qtbot, tmp_path):
    ctx, _ = _make_ctx(tmp_path)
    ctx.settings.general.analysis_bar_count = 3000
    window = MainWindow(ctx)
    qtbot.addWidget(window)
    ctx.data_source = SimpleNamespace(_connected=False)
    window._last_frame_ready_bars = None
    old_frame = build_display_frame(
        make_newest_first_bars(100, with_forming=False), 100,
        window._symbol_combo.currentText(), window._tf_combo.currentText(),
    )
    window._chart_widget.set_frame_now(old_frame)
    window._set_chart_refresh_paused(False)
    session = SimpleNamespace(send=MagicMock())
    panel = window._stream_panel
    panel.set_session(session, CancelToken(), snapshot_provider=window._snapshot_frame_for_followup)
    panel.set_input_enabled(True)
    panel._input_edit.setText("分析最新走势")

    panel._on_send()

    assert "3000" in panel._phase_label.text() and "数据不足" in panel._phase_label.text()
    assert panel._input_edit.isEnabled() and panel._send_btn.isEnabled()
    assert panel._input_edit.text() == "分析最新走势"
    assert not panel._sending and panel._worker is None
    assert not window._chart_refresh_paused
    session.send.assert_not_called()
