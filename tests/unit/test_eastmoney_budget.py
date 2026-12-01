"""Timed-out data requests must not accumulate threads on later refreshes."""
from __future__ import annotations

import threading

import pytest

from pa_agent.data import eastmoney_source


@pytest.mark.parametrize(
    "request_group",
    ("eastmoney_quote", "eastmoney_history", "tencent_history", "baostock_history"),
)
def test_repeated_timeouts_keep_one_worker_and_recover(request_group):
    release = threading.Event()
    workers = []

    def blocked_request():
        workers.append(threading.current_thread())
        release.wait(5)
        return "late result"

    try:
        assert eastmoney_source._call_within_budget(
            blocked_request, .02, request_group=request_group
        ) == (False, None)
        assert len(workers) == 1
        first_worker = workers[0]
        assert first_worker.is_alive()

        # Every refresh creates a new callable, as the real per-symbol paths do.
        for _ in range(100):
            assert eastmoney_source._call_within_budget(
                lambda: blocked_request(), .02, request_group=request_group
            ) == (False, None)
        assert workers == [first_worker]
    finally:
        release.set()
        for worker in workers:
            worker.join(2)

    assert not first_worker.is_alive()
    assert eastmoney_source._call_within_budget(
        lambda: "fresh result", 1, request_group=request_group
    ) == (True, "fresh result")


def test_a_blocked_provider_does_not_block_its_fallback():
    release = threading.Event()
    workers = []

    def blocked_request():
        workers.append(threading.current_thread())
        release.wait(5)

    try:
        assert eastmoney_source._call_within_budget(
            blocked_request, .02, request_group="eastmoney_history"
        ) == (False, None)
        assert eastmoney_source._call_within_budget(
            lambda: ["tencent bars"], 1, request_group="tencent_history"
        ) == (True, ["tencent bars"])
        assert eastmoney_source._call_within_budget(
            lambda: ["baostock bars"], 1, request_group="baostock_history"
        ) == (True, ["baostock bars"])
    finally:
        release.set()
        for worker in workers:
            worker.join(2)


def test_failed_request_releases_its_slot():
    def fail():
        raise OSError("network failure")

    assert eastmoney_source._call_within_budget(fail, 1) == (True, None)
    assert eastmoney_source._call_within_budget(lambda: 123, 1) == (True, 123)


def test_stock_daily_and_minute_refreshes_share_the_provider_slot(monkeypatch):
    release = threading.Event()
    workers = []
    minute_calls = []

    def blocked_daily(*args, **kwargs):
        workers.append(threading.current_thread())
        release.wait(5)
        return []

    def minute(*args, **kwargs):
        minute_calls.append(args)
        return []

    monkeypatch.setattr(eastmoney_source, "_KLINE_BUDGET_S", .02)
    monkeypatch.setattr(eastmoney_source, "fetch_stock_daily", blocked_daily)
    monkeypatch.setattr(eastmoney_source, "fetch_stock_minute", minute)
    source = eastmoney_source.EastMoneySource()
    try:
        assert source._try_eastmoney_daily("600519", "1d", 100, "qfq") == []
        assert len(workers) == 1
        for _ in range(20):
            assert source._try_eastmoney_minute("000001", "5", 100) == []
        assert minute_calls == []
    finally:
        release.set()
        for worker in workers:
            worker.join(2)

    assert source._try_eastmoney_minute("000001", "5", 100) == []
    assert len(minute_calls) == 1
