"""Evidence is scoped by market, freshness and explicit selection."""
from datetime import UTC, datetime
import json

from pa_agent.data.information import selected_context
from pa_agent.gui.information_dialog import render_information


def item(number, **kwargs):
    return {"id": str(number), "source_id": "news", "symbol": "000001", "content": "fact", **kwargs}


def test_multiple_manual_articles_from_one_service_remain_selected():
    snapshots = [item(1), item(2), item(3, symbol="QQQ")]
    assert [row["id"] for row in selected_context(snapshots, "000001")] == ["1", "2"]


def test_market_scope_filters_before_last_four_and_auto_replaces_by_source():
    identity = {"symbol": "000001", "source": "ashare", "exchange": "SZSE"}
    snapshots = [item(1, automatic=True, market_identity=identity),
                 item(2, automatic=True, market_identity=identity)]
    snapshots += [item(i, market_identity={**identity, "exchange": "SSE"}) for i in range(3, 9)]
    assert [row["id"] for row in selected_context(snapshots, "000001", identity=identity)] == ["2"]


def test_expired_and_future_evidence_are_excluded():
    snapshots = [item(1, automatic=True, captured_at="2026-12-08T00:00:00Z"),
                 item(2, automatic=True, captured_at="2026-12-08T00:04:00Z"),
                 item(3, automatic=True, captured_at="2026-12-09T00:00:00Z")]
    assert [row["id"] for row in selected_context(
        snapshots, "000001", max_age_seconds=120, now=datetime(2026, 12, 8, 0, 5, tzinfo=UTC))] == ["2"]


def test_structured_news_and_column_rows_render_readably():
    snapshot = {"source": "MCP", "query": "新闻", "captured_at": "now", "content": json.dumps({
        "results": [{"data": {"data": {"items": [{"title": "金十新闻", "content": "正文"}]}}},
                    {"data": {"columns": ["标题", "时间"], "items": [["妙想公告", "2026-12-08"]]}}]
    }, ensure_ascii=False)}
    html = render_information(snapshot)
    assert all(text in html for text in ("金十新闻", "正文", "妙想公告", "2026-12-08"))
