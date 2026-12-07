import json
from dataclasses import asdict, replace
from types import SimpleNamespace

from pa_agent.data.base import IndicatorBundle, KlineBar, KlineFrame
from pa_agent.records.outcome_metrics import evaluate_prediction, freeze_prediction, outcome_report
from pa_agent.records.rolling_review import ReviewStore

START = 1_700_000_000_000
STEP = 300_000
IDENTITY = {"symbol": "QQQ", "timeframe": "5m", "source": "tradingview",
            "exchange": "NASDAQ", "adjustment": "provider"}


def bar(index, *, open=100, high=102, low=98, close=101):
    return KlineBar(1, START + index * STEP, open, high, low, close, 100, closed=True)


def frame(*bars, cutoff=None):
    return KlineFrame("QQQ", "5m", tuple(reversed(bars)), IndicatorBundle((100.,) * len(bars), (2.,) * len(bars)),
                      cutoff if cutoff is not None else int(max(b.ts_open for b in bars) + STEP))


def issued(*, completed=START + STEP, decision=None, unpredictable=False):
    record = SimpleNamespace(meta=SimpleNamespace(timestamp_local_ms=START + STEP - 1000),
                             stage1_diagnosis={"direction": "bullish"},
                             stage2_decision={"next_bar_prediction": {"direction": "bullish", "unpredictable": unpredictable},
                                              "decision": decision or {"order_type": "不下单"}})
    return freeze_prediction(record, frame(bar(0)), IDENTITY, completed_at_ms=completed)


def order(order_type="市价单"):
    return {"order_type": order_type, "order_direction": "做多", "entry_price": 100,
            "stop_loss_price": 95, "take_profit_price": 105}


def test_next_candle_maturity_and_late_report_exclusion():
    later = frame(bar(0), bar(1))
    valid = evaluate_prediction(issued(), later, as_of_ms=later.snapshot_ts_local_ms)
    assert valid["next_bar"]["status"] == "scored" and valid["next_bar"]["correct"]
    late = evaluate_prediction(issued(completed=START + STEP + 1), later,
                               as_of_ms=later.snapshot_ts_local_ms)
    assert late["next_bar"]["status"] == "expired"
    report = outcome_report([valid, late, issued(unpredictable=True)])
    assert report["next_bar"]["denominator"] == 1
    assert report["next_bar"]["accuracy"] == 1
    assert report["next_bar"]["counts"] == {"scored": 1, "expired": 1, "abstained": 1}


def test_missing_target_bar_keeps_clock_delay_separate_from_expiry():
    pending = issued(completed=START + STEP + 1000)
    assert pending["next_bar"]["status"] == "pending"
    assert pending["next_bar"]["timing"] == {
        "status": "awaiting_target", "scheduled_open_ms": START + STEP,
        "scheduled_lag_ms": 1000,
    }
    # The next trading candle can follow a session break; nominal lateness alone
    # must not exclude an otherwise timely report from the accuracy denominator.
    later = frame(bar(0), bar(10))
    scored = evaluate_prediction(pending, later, as_of_ms=later.snapshot_ts_local_ms)
    assert scored["next_bar"]["status"] == "scored"
    assert scored["next_bar"]["timing"]["status"] == "on_time"


def test_unclosed_or_future_bar_never_scores():
    snapshot = frame(bar(0), replace(bar(1), closed=False), cutoff=START + STEP * 3)
    result = evaluate_prediction(issued(), snapshot, as_of_ms=snapshot.snapshot_ts_local_ms)
    assert result["next_bar"]["status"] == "pending"
    snapshot = frame(bar(0), bar(1), cutoff=START + STEP + 2000)
    assert evaluate_prediction(issued(), snapshot, as_of_ms=snapshot.snapshot_ts_local_ms)["next_bar"]["status"] == "pending"


def test_simulated_tp_and_ambiguous_bar_have_separate_denominators():
    snapshot = frame(bar(0), bar(1, high=106, low=99, close=105))
    win = evaluate_prediction(issued(decision=order()), snapshot, as_of_ms=snapshot.snapshot_ts_local_ms)
    assert win["order"]["status"] == "take_profit"
    assert win["order"]["gross_pnl_per_unit"] == 5
    assert win["order"]["risk_multiple"] == 1
    snapshot = frame(bar(0), bar(1, high=106, low=94))
    ambiguous = evaluate_prediction(issued(decision=order()), snapshot, as_of_ms=snapshot.snapshot_ts_local_ms)
    assert ambiguous["order"]["status"] == "ambiguous_intrabar"
    report = outcome_report([win, ambiguous])
    assert report["orders"]["denominator"] == 1 and report["orders"]["win_rate"] == 1
    assert report["orders"]["execution"] == "simulated_ohlcv"


def test_partial_issue_bar_does_not_backdate_a_fill():
    snapshot = frame(bar(0), bar(1, high=106, low=94), bar(2))
    result = evaluate_prediction(issued(completed=START + STEP + 1, decision=order()), snapshot,
                                 as_of_ms=snapshot.snapshot_ts_local_ms)
    assert result["order"]["status"] == "partial_issue_bar"
    assert "gross_pnl_per_unit" not in result["order"]


def test_unfilled_and_open_positions_are_not_closed_losses():
    limit = {**order("限价单"), "entry_price": 99}
    snapshot = frame(bar(0), bar(1, open=101, low=100))
    unfilled = evaluate_prediction(issued(decision=limit), snapshot, as_of_ms=snapshot.snapshot_ts_local_ms)
    opened = evaluate_prediction(issued(decision=order()), snapshot, as_of_ms=snapshot.snapshot_ts_local_ms)
    assert unfilled["order"]["status"] == "unfilled"
    assert opened["order"]["status"] == "open_at_cutoff"
    assert outcome_report([unfilled, opened])["orders"]["denominator"] == 0


def test_entry_bar_target_touch_is_ambiguous_for_intrabar_limit_fill():
    snapshot = frame(bar(0), bar(1, open=102, low=99, high=106))
    result = evaluate_prediction(issued(decision=order("限价单")), snapshot,
                                 as_of_ms=snapshot.snapshot_ts_local_ms)
    assert result["order"]["status"] == "ambiguous_intrabar"


def test_sqlite_outcomes_are_identity_scoped_and_idempotent(tmp_path):
    store = ReviewStore(tmp_path / "reviews.sqlite3")
    initial = frame(bar(0))
    record = SimpleNamespace(meta=SimpleNamespace(timestamp_local_ms=START),
                             stage1_diagnosis={}, stage2_decision={"next_bar_prediction": {"direction": "bullish"}})
    for _ in range(2):
        store.register_outcome(record, initial, IDENTITY, completed_at_ms=START + STEP)
    later = frame(bar(0), bar(1))
    store.evaluate_outcomes(later, {**IDENTITY, "source": "other"}, as_of_ms=later.snapshot_ts_local_ms)
    assert store.report()["metrics"]["next_bar"]["counts"] == {"pending": 1}
    store.evaluate_outcomes(later, IDENTITY, as_of_ms=later.snapshot_ts_local_ms)
    store.evaluate_outcomes(later, IDENTITY, as_of_ms=later.snapshot_ts_local_ms)
    assert store.report()["metrics"]["next_bar"]["denominator"] == 1


def test_saved_history_readback_scores_without_modifying_source_files(tmp_path):
    from pa_agent.records.outcome_metrics import build_history_metrics

    source_bytes = {}
    for index in range(2):
        submitted = START + (index + 1) * STEP - 1000
        data = {"meta": {"timestamp_local_ms": submitted, "completed_at_ms": submitted + 1000,
                         "symbol": "QQQ", "timeframe": "5m"},
                "learning": {"identity": IDENTITY}, "stage1_diagnosis": {"direction": "bullish"},
                "prediction_context": {"definition_version": "next-candle-body-atr15-v1", "frozen_atr14": 2.,
                                       "neutral_band_atr": .15, "neutral_band_price": .3},
                "stage2_decision": {"next_bar_prediction": {"direction": "bullish"},
                                    "decision": {"order_type": "不下单"}},
                "kline_data": [asdict(bar(i)) for i in range(index, -1, -1)]}
        # The second snapshot is taken after its latest candle has closed.
        if index:
            data["meta"]["timestamp_local_ms"] += 2000
            data["meta"]["completed_at_ms"] += 2000
        path = tmp_path / f"record-{index}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        source_bytes[path] = path.read_bytes()
    report = build_history_metrics(tmp_path)
    assert report["files_read"] == 2 and not report["read_errors"]
    assert report["next_bar"]["denominator"] == 1
    assert report["next_bar"]["counts"] == {"scored": 1, "pending": 1}
    assert report["latest"][0]["elapsed_seconds"] == 1
    assert all(path.read_bytes() == contents for path, contents in source_bytes.items())
    assert build_history_metrics(tmp_path)["next_bar"] == report["next_bar"]


def test_history_missing_completion_never_invents_completion_time(tmp_path):
    from pa_agent.records.outcome_metrics import build_history_metrics

    data = {"meta": {"timestamp_local_ms": START + STEP, "symbol": "QQQ", "timeframe": "5m"},
            "learning": {"identity": IDENTITY}, "stage2_decision": {"next_bar_prediction": {"direction": "bullish"}},
            "kline_data": [asdict(bar(0))]}
    (tmp_path / "old.json").write_text(json.dumps(data), encoding="utf-8")
    report = build_history_metrics(tmp_path)
    row = report["latest"][0]
    assert row["completed_at_ms"] is None and row["elapsed_seconds"] is None
    assert row["next_bar"]["status"] == "completion_unknown"
    assert report["next_bar"]["denominator"] == 0


def test_next_bar_neutral_band_is_frozen_at_issue_and_missing_atr_is_unscored():
    prediction = issued()
    prediction["next_bar"]["expected_direction"] = 0
    snapshot = frame(bar(0), bar(1, close=100.2))
    snapshot = replace(snapshot, indicators=IndicatorBundle((100., 100.), (1000., 1000.)))
    result = evaluate_prediction(prediction, snapshot, as_of_ms=snapshot.snapshot_ts_local_ms)
    assert result["next_bar"]["neutral_band_price"] == .3
    assert result["next_bar"]["actual_direction"] == 0 and result["next_bar"]["correct"]
    prediction["next_bar"]["neutral_band_price"] = None
    assert evaluate_prediction(prediction, snapshot, as_of_ms=snapshot.snapshot_ts_local_ms)["next_bar"]["status"] == "insufficient_atr"
    prediction["next_bar"]["definition_version"] = None
    assert evaluate_prediction(prediction, snapshot, as_of_ms=snapshot.snapshot_ts_local_ms)["next_bar"]["status"] == "definition_unknown"
