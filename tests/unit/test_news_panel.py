"""Automatic news must remain scoped, fresh and off the GUI thread."""
import json
from datetime import UTC, datetime, timedelta
from threading import Event, current_thread, main_thread
from time import monotonic

import pytest
from PyQt6.QtCore import Qt, QThread

from pa_agent.app_context import AppContext
from pa_agent.config.settings import Settings
from pa_agent.data.source_config import SourceProfile
from pa_agent.gui.news_panel import NewsPanel, automatic_information_source, market_identity

IDENTITY = {"symbol": "QQQ", "source": "tradingview", "exchange": "NASDAQ", "timeframe": "5m"}


def _profile(**changes):
    return SourceProfile(**{"id": "custom:news", "name": "测试资讯", "category": "information",
                            "url": "https://example.test/news", "timeout_seconds": 90, **changes})


def _snapshot(source_id="custom:news", *, identity=None, age=0, identifier="new"):
    identity = identity or IDENTITY
    return {
        "id": identifier, "source_id": source_id, "source": "测试资讯", "symbol": identity["symbol"],
        "timeframe": identity["timeframe"], "query": identity["symbol"],
        "captured_at": (datetime.now(UTC) - timedelta(seconds=age)).isoformat(),
        "content": json.dumps({"results": [{"tool": "search_news", "data": {"items": [
            {"title": "测试标题", "content": "测试正文", "url": "https://example.test/news/1"}
        ]}}]}, ensure_ascii=False),
        "truncated": False, "automatic": True, "market_identity": dict(identity),
    }


@pytest.fixture
def panel(qtbot):
    settings = Settings()
    settings.general.news_auto_refresh = False
    settings.data_sources.profiles = [_profile()]
    ctx = AppContext(settings=settings)
    widget = NewsPanel(ctx)
    qtbot.addWidget(widget)
    widget.set_instrument(IDENTITY)
    yield widget
    widget.shutdown()


def test_auto_refresh_only_uses_configured_information_routes():
    assert automatic_information_source(_profile())
    assert automatic_information_source(_profile(transport="mcp_http", mcp_tool="news"))
    assert automatic_information_source(_profile(transport="mcp_http", mcp_catalog={"tools": []},
                                                mcp_recipes={"information": {"tool": "news"}}))
    assert not automatic_information_source(_profile(enabled=False))
    assert not automatic_information_source(_profile(category="market"))
    assert not automatic_information_source(_profile(transport="mcp_http"))
    assert not automatic_information_source(_profile(transport="mcp_http", mcp_tool="legacy",
                                                    mcp_catalog={"tools": [{"name": "legacy"}]}))


def test_worker_uses_short_copied_profile_without_model_and_merges_on_gui_thread(panel, qtbot, monkeypatch):
    observed = {}

    def query(profile, query, symbol, timeframe):
        observed.update(main=current_thread() is main_thread(), timeout=profile.timeout_seconds,
                        query=query, symbol=symbol, timeframe=timeframe)
        return _snapshot()

    monkeypatch.setattr("pa_agent.gui.news_panel.query_information", query)
    delivered_on = []
    panel.snapshots_ready.connect(lambda _: delivered_on.append(QThread.currentThread()))
    with qtbot.waitSignal(panel.snapshots_ready):
        panel.refresh()
    qtbot.waitUntil(lambda: panel._worker is None)
    assert observed == {"main": False, "timeout": 6, "query": "QQQ", "symbol": "QQQ", "timeframe": "5m"}
    assert panel._ctx.settings.data_sources.profiles[0].timeout_seconds == 90
    assert delivered_on == [panel.thread()]
    assert panel._ctx.information_context[0]["market_identity"] == IDENTITY
    assert panel._ctx.information_context[0]["automatic"] is True
    assert "测试标题" in panel.article_view.toPlainText()
    assert '"results"' not in panel.article_view.toPlainText()


def test_generation_discards_old_instrument_and_cancels_remaining_sources(panel, qtbot, monkeypatch):
    started, release = Event(), Event()
    queried = []
    panel._ctx.settings.data_sources.profiles.append(_profile(id="custom:second", name="第二来源"))

    def query(profile, query, symbol, timeframe):
        queried.append((profile.id, symbol))
        started.set()
        assert release.wait(5)
        return _snapshot(source_id=profile.id)

    monkeypatch.setattr("pa_agent.gui.news_panel.query_information", query)
    panel.refresh()
    qtbot.waitUntil(started.is_set)
    panel.set_instrument({**IDENTITY, "symbol": "MSFT"})
    release.set()
    qtbot.waitUntil(lambda: panel._worker is None)
    assert queried == [("custom:news", "QQQ")]
    assert panel._ctx.information_context == []
    assert panel.context_for_analysis() == []


def test_snapshot_merge_keeps_manual_and_other_market_identity(panel):
    other = _snapshot(identity={**IDENTITY, "exchange": "NYSE"}, identifier="other")
    manual = {**_snapshot(identifier="manual"), "automatic": False}
    old = _snapshot(identifier="old")
    panel._ctx.information_context = [manual, old, other]
    panel._receive(panel._generation, [_snapshot()], [])
    assert [item["id"] for item in panel._ctx.information_context] == ["manual", "other", "new"]
    assert panel.context_for_analysis()[0]["id"] == "new"
    panel.auto_attach_checkbox.setChecked(False)
    assert panel.context_for_analysis() == []
    assert [item["id"] for item in panel._ctx.information_context] == ["manual", "other"]
    panel.auto_attach_checkbox.setChecked(True)
    assert [item["id"] for item in panel._ctx.information_context] == ["manual", "other", "new"]


def test_only_fresh_current_enabled_service_snapshots_are_attached(panel):
    panel._snapshots = {"custom:news": _snapshot(age=301)}
    assert panel.context_for_analysis() == []
    panel._snapshots = {"custom:news": _snapshot(identity={**IDENTITY, "source": "yfinance"})}
    assert panel.context_for_analysis() == []
    panel._snapshots = {"custom:news": _snapshot(age=-10)}
    assert panel.context_for_analysis() == []
    panel._snapshots = {"custom:news": _snapshot()}
    assert len(panel.context_for_analysis()) == 1
    panel._ctx.settings.data_sources.profiles[0].enabled = False
    assert panel.context_for_analysis() == []


def test_shutdown_does_not_wait_for_inflight_service(panel, qtbot, monkeypatch):
    started, release = Event(), Event()

    def query(*args):
        started.set()
        assert release.wait(5)
        return _snapshot()

    monkeypatch.setattr("pa_agent.gui.news_panel.query_information", query)
    panel.refresh()
    qtbot.waitUntil(started.is_set)
    worker = panel._worker
    then = monotonic()
    panel.shutdown()
    assert monotonic() - then < 0.2
    assert panel._worker is None and worker.cancel_token.is_set()
    assert not panel._timer.isActive()
    release.set()
    assert worker.wait(2000)
    assert panel._ctx.information_context == []


def test_hidden_panel_keeps_refresh_timer_and_user_query(panel, qtbot, monkeypatch):
    observed = []

    def query(profile, query, symbol, timeframe):
        observed.append(query)
        return _snapshot()

    monkeypatch.setattr("pa_agent.gui.news_panel.query_information", query)
    panel.set_instrument({**IDENTITY, "news_query": "QQQ Nasdaq 公告"})
    panel.hide()
    with qtbot.waitSignal(panel.snapshots_ready):
        panel.auto_refresh_checkbox.setChecked(True)
    qtbot.waitUntil(lambda: panel._worker is None)
    assert observed == ["QQQ Nasdaq 公告"]
    assert panel._timer.isActive()
    assert panel._timer.interval() == 120000
    assert market_identity({**IDENTITY, "news_query": "ignored"}) == IDENTITY


def test_source_failure_keeps_recent_snapshot_and_explains_error(panel):
    panel._receive(panel._generation, [_snapshot()], [])
    panel._receive(panel._generation, [], [{"source_id": "custom:news", "source": "测试资讯",
                                          "message": "接口请求超时。请重试。"}])
    assert len(panel.context_for_analysis()) == 1
    assert "刷新失败" in panel.sources_table.item(0, 3).text()
    assert "接口请求超时" in panel.article_view.toPlainText()


def test_quota_pauses_only_affected_source_until_explicit_retry(panel, qtbot, monkeypatch):
    from pa_agent.data.mcp_client import MCPQuotaError
    panel._ctx.settings.data_sources.profiles.append(_profile(id="custom:second", name="金十"))
    calls = []
    exhausted = True

    def query(profile, query, symbol, timeframe):
        calls.append(profile.id)
        if profile.id == "custom:news" and exhausted:
            raise MCPQuotaError("东方财富妙想服务积分已用完。")
        return _snapshot(source_id=profile.id, identity={**IDENTITY, "symbol": symbol, "timeframe": timeframe})

    monkeypatch.setattr("pa_agent.gui.news_panel.query_information", query)
    with qtbot.waitSignal(panel.snapshots_ready):
        panel.refresh()
    qtbot.waitUntil(lambda: panel._worker is None)
    assert set(panel._paused_sources) == {"custom:news"}
    assert [item["source_id"] for item in panel._ctx.information_context] == ["custom:second"]
    assert "已暂停" in panel.sources_table.item(0, 3).text()

    # The timer and an instrument switch keep the quota pause by service id.
    with qtbot.waitSignal(panel.snapshots_ready):
        panel._timer.timeout.emit()
    qtbot.waitUntil(lambda: panel._worker is None)
    panel.set_instrument({**IDENTITY, "symbol": "MSFT"})
    with qtbot.waitSignal(panel.snapshots_ready):
        panel.refresh()
    qtbot.waitUntil(lambda: panel._worker is None)
    assert calls.count("custom:news") == 1 and calls.count("custom:second") == 3

    # One explicit attempt is allowed, then a repeated quota error pauses again.
    with qtbot.waitSignal(panel.snapshots_ready):
        qtbot.mouseClick(panel.refresh_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel._worker is None)
    assert calls.count("custom:news") == 2 and "custom:news" in panel._paused_sources
    with qtbot.waitSignal(panel.snapshots_ready):
        panel.refresh()
    qtbot.waitUntil(lambda: panel._worker is None)
    assert calls.count("custom:news") == 2

    exhausted = False
    with qtbot.waitSignal(panel.snapshots_ready):
        qtbot.mouseClick(panel.refresh_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel._worker is None)
    assert not panel._paused_sources
    with qtbot.waitSignal(panel.snapshots_ready):
        panel.refresh()
    qtbot.waitUntil(lambda: panel._worker is None)
    assert calls.count("custom:news") == 4


def test_quota_during_instrument_switch_still_pauses_service(panel, qtbot, monkeypatch):
    from pa_agent.data.mcp_client import MCPQuotaError
    started, release = Event(), Event()
    calls = []

    def query(*args):
        calls.append(True)
        started.set()
        assert release.wait(5)
        raise MCPQuotaError("东方财富妙想服务积分已用完。")

    monkeypatch.setattr("pa_agent.gui.news_panel.query_information", query)
    panel.refresh()
    qtbot.waitUntil(started.is_set)
    panel.set_instrument({**IDENTITY, "symbol": "MSFT"})
    release.set()
    qtbot.waitUntil(lambda: panel._worker is None)
    assert "custom:news" in panel._paused_sources
    panel._timer.timeout.emit()
    panel.set_instrument({**IDENTITY, "symbol": "AAPL"})
    panel.refresh()
    assert len(calls) == 1 and panel._worker is None
    assert panel._ctx.information_context == []
    assert "已暂停" in panel.status_label.text()


def test_quota_pause_survives_settings_reload_and_manual_retry_is_persisted(panel, qtbot, monkeypatch, tmp_path):
    from pa_agent.config.settings import load_settings, save_settings
    from pa_agent.data.mcp_client import MCPQuotaError
    path = tmp_path / "settings.json"
    calls = []
    restored = None

    def query(*args):
        calls.append(True)
        raise MCPQuotaError("东方财富妙想服务积分已用完。")

    monkeypatch.setattr("pa_agent.gui.news_panel.query_information", query)
    panel.settings_changed.connect(lambda: save_settings(panel._ctx.settings, path))
    with qtbot.waitSignal(panel.snapshots_ready):
        panel.refresh()
    qtbot.waitUntil(lambda: panel._worker is None)
    saved = load_settings(path)
    assert saved.data_sources.profiles[0].quota_paused is True
    try:
        restored = NewsPanel(AppContext(settings=saved))
        qtbot.addWidget(restored)
        restored.set_instrument(IDENTITY)
        restored.refresh()
        assert restored._worker is None and len(calls) == 1
        changes = []

        def persist():
            changes.append(restored._ctx.settings.data_sources.profiles[0].quota_paused)
            save_settings(restored._ctx.settings, path)

        restored.settings_changed.connect(persist)
        with qtbot.waitSignal(restored.snapshots_ready):
            qtbot.mouseClick(restored.refresh_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: restored._worker is None)
        assert changes == [False, True]
        assert len(calls) == 2 and load_settings(path).data_sources.profiles[0].quota_paused
    finally:
        if restored is not None:
            restored.shutdown()
