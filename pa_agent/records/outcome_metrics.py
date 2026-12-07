"""Causal forecast scoring and explicitly simulated order outcomes.

The existing rolling-review observation window remains unchanged. These metrics
keep next-candle forecasts separate from that longer, quote-based comparison.
"""
from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from statistics import mean
from types import SimpleNamespace

from pa_agent.data.markets import bar_end_ms as _bar_end_ms

NEXT_BAR_DEFINITION = "next-candle-body-atr15-v1"
TIMING_POLICY_VERSION = "before-target-close-v2"
_CALENDAR_TIMEFRAMES = {"1d", "3d", "1w", "1M"}
_CONTINUOUS_EXCHANGES = {"BINANCE", "COINBASE", "KRAKEN", "OKX", "BYBIT", "BITGET",
                         "BITSTAMP", "KUCOIN", "GATEIO", "MEXC"}


def _requires_session_close(timeframe, identity=None):
    if timeframe not in _CALENDAR_TIMEFRAMES:
        return False
    market = identity or {}
    if market.get("market_kind") == "continuous_spot":
        return False
    venue = str(market.get("exchange") or "").upper()
    symbol = str(market.get("symbol") or "")
    if not venue and ":" in symbol:
        venue = symbol.split(":", 1)[0].upper()
    source = str(market.get("source") or "").upper()
    # An unknown/custom source is not evidence of a 24-hour trading session.
    return venue not in _CONTINUOUS_EXCHANGES and source not in _CONTINUOUS_EXCHANGES


def forecast_timing(anchor_ts, timeframe, completed_at_ms, *, target_bar_ts=None,
                    target_close_ms=None, identity=None):
    """Measure publication time against the actual target candle's close.

    A supplied close must come from authoritative provider/session metadata.
    Fixed intraday intervals use the observed target open plus the timeframe.
    Missing targets retain an explicitly estimated clock, never an expiry verdict.
    """
    policy = {"timing_policy_version": TIMING_POLICY_VERSION}
    if not completed_at_ms:
        return {"status": "completion_unknown", **policy}
    session_close_required = _requires_session_close(timeframe, identity)
    if target_bar_ts is not None:
        target = int(target_bar_ts)
        if target_close_ms is not None:
            close = _price(target_close_ms)
            close_source = "provider"
            if close is None or close <= target:
                return {"status": "session_detail_required", "target_bar_ts": target, **policy}
            close = int(close)
        elif session_close_required:
            return {"status": "session_detail_required", "target_bar_ts": target,
                    "close_status": "session_detail_required", **policy}
        else:
            close = _bar_end_ms(SimpleNamespace(ts_open=target), timeframe)
            close_source = "observed_open_plus_timeframe"
        remaining = close - int(completed_at_ms)
        return {"status": "on_time" if remaining > 0 else "late",
                "target_bar_ts": target, "target_close_ms": close,
                "remaining_ms": max(0, remaining), "late_by_ms": max(0, -remaining),
                "close_source": close_source, **policy}
    if session_close_required:
        return {"status": "awaiting_target", "close_status": "session_detail_required",
                "scheduled_close_ms": None, "scheduled_remaining_ms": None, **policy}
    scheduled = _bar_end_ms(SimpleNamespace(ts_open=int(anchor_ts)), timeframe)
    scheduled_close = _bar_end_ms(SimpleNamespace(ts_open=scheduled), timeframe)
    remaining = scheduled_close - int(completed_at_ms)
    return {"status": "awaiting_target", "scheduled_open_ms": scheduled,
            "scheduled_close_ms": scheduled_close, "scheduled_remaining_ms": remaining,
            "scheduled_lag_ms": max(0, -remaining), **policy}


def prediction_definition(frame):
    atr = _price(frame.indicators.atr14[0]) if frame.indicators.atr14 else None
    return {"definition_version": NEXT_BAR_DEFINITION, "frozen_atr14": atr,
            "neutral_band_atr": 0.15, "neutral_band_price": atr * 0.15 if atr else None,
            "basis": "target_candle_close_minus_open", "timing_policy_version": TIMING_POLICY_VERSION}

def _direction(value):
    return {"bullish": 1, "up": 1, "看涨": 1, "上涨": 1, "做多": 1,
            "bearish": -1, "down": -1, "看跌": -1, "下跌": -1, "做空": -1,
            "neutral": 0, "sideways": 0, "震荡": 0, "盘整": 0}.get(str(value))


def _price(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def freeze_prediction(record, frame, identity, *, completed_at_ms, definition_known=True):
    """Freeze only fields that were available when the report was issued."""
    stage2 = record.stage2_decision or {}
    prediction = stage2.get("next_bar_prediction") or {}
    decision = stage2.get("decision") or stage2
    expected = _direction(prediction.get("direction"))
    definition = getattr(record, "prediction_context", None) or (
        prediction_definition(frame) if definition_known else {
            "definition_version": None, "frozen_atr14": None,
            "neutral_band_atr": None, "neutral_band_price": None,
            "basis": "legacy_unspecified"})
    next_status = "pending"
    if not prediction:
        next_status = "not_requested"
    elif prediction.get("unpredictable") or expected is None:
        next_status = "abstained"
    elif definition_known and definition.get("neutral_band_price") is None:
        next_status = "insufficient_atr"
    order_type = str(decision.get("order_type") or "")
    direction = _direction(decision.get("order_direction"))
    order_status = "pending"
    if not order_type:
        order_status = "not_available"
    elif order_type in {"不下单", "none", "no_order", "wait"}:
        order_status = "no_order"
    elif (order_type not in {"市价单", "限价单", "突破单"}
          or direction not in {-1, 1}
          or any(_price(decision.get(k)) is None for k in
                 ("entry_price", "stop_loss_price", "take_profit_price"))):
        order_status = "invalid_order"
    return {
        "record_id": str(record.meta.timestamp_local_ms), "identity": identity,
        "submitted_at_ms": int(record.meta.timestamp_local_ms),
        "snapshot_as_of_ms": int(getattr(record.meta, "snapshot_ts_local_ms", None)
                                  or frame.snapshot_ts_local_ms),
        "completed_at_ms": int(completed_at_ms),
        "elapsed_seconds": max(0, completed_at_ms - record.meta.timestamp_local_ms) / 1000,
        "anchor_ts": int(max(b.ts_open for b in frame.bars if b.closed)),
        "next_bar": {"status": next_status, "expected_direction": expected, **definition,
                     "timing_policy_version": TIMING_POLICY_VERSION,
                     "timing": forecast_timing(max(b.ts_open for b in frame.bars if b.closed),
                                               frame.timeframe, completed_at_ms, identity=identity)},
        "order": {"status": order_status, "order_type": order_type,
                  "direction": direction, "entry_price": _price(decision.get("entry_price")),
                  "stop_loss_price": _price(decision.get("stop_loss_price")),
                  "take_profit_price": _price(decision.get("take_profit_price")),
                  "execution": "simulated_ohlcv", "costs_included": False,
                  "window": "issue_to_next_analysis_submission",
                  "exit_target": "TP1_full_unit"},
    }


def _order_outcome(order, bars, *, completed_at_ms, cutoff_ms, timeframe):
    result = dict(order)
    result["cutoff_at_ms"] = cutoff_ms
    # A candle containing the report's completion has pre-decision extremes.
    # Its complete OHLC cannot establish a later fill/stop/target sequence.
    if any(b.ts_open < completed_at_ms < _bar_end_ms(b, timeframe) for b in bars):
        result["status"] = "partial_issue_bar"
        return result
    eligible = [bar for bar in bars if bar.ts_open >= completed_at_ms]
    if not eligible:
        result["status"] = "no_post_issue_bars"
        return result
    side = order["direction"]
    requested_entry = order["entry_price"]
    stop, target = order["stop_loss_price"], order["take_profit_price"]
    if side * (requested_entry - stop) <= 0 or side * (target - requested_entry) <= 0:
        result["status"] = "invalid_order"
        return result
    filled_at = fill_price = None
    for bar in eligible:
        intrabar_entry = False
        if fill_price is None:
            if order["order_type"] == "市价单":
                fill_price = bar.open
            elif order["order_type"] == "限价单":
                if side * (bar.open - requested_entry) <= 0:
                    fill_price = bar.open
                elif bar.low <= requested_entry <= bar.high:
                    fill_price, intrabar_entry = requested_entry, True
            elif order["order_type"] == "突破单":
                if side * (bar.open - requested_entry) >= 0:
                    fill_price = bar.open
                elif bar.low <= requested_entry <= bar.high:
                    fill_price, intrabar_entry = requested_entry, True
            if fill_price is None:
                continue
            filled_at = int(bar.ts_open)
            result.update(fill_price=fill_price, entry_bar_ts=filled_at)
            if side * (fill_price - stop) <= 0 or side * (target - fill_price) <= 0:
                result["status"] = "gap_invalidates_order"
                return result
        stop_hit = bar.low <= stop if side == 1 else bar.high >= stop
        target_hit = bar.high >= target if side == 1 else bar.low <= target
        if (stop_hit and target_hit) or (intrabar_entry and (stop_hit or target_hit)):
            result.update(status="ambiguous_intrabar", ambiguity_bar_ts=int(bar.ts_open))
            return result
        if stop_hit or target_hit:
            exit_price = stop if stop_hit else target
            # Stop gaps receive the less favorable open; favorable target gaps
            # stay at the requested target, a conservative limit-fill assumption.
            if stop_hit and side * (bar.open - stop) < 0:
                exit_price = bar.open
            exit_end = _bar_end_ms(bar, timeframe)
            pnl = side * (exit_price - fill_price)
            result.update(
                status="stop_loss" if stop_hit else "take_profit",
                exit_price=exit_price, exit_bar_ts=int(bar.ts_open),
                gross_pnl_per_unit=pnl, gross_return=pnl / fill_price,
                risk_multiple=pnl / abs(fill_price - stop),
                duration_min_ms=max(0, int(bar.ts_open) - _bar_end_ms(
                    next(b for b in eligible if int(b.ts_open) == filled_at), timeframe)),
                duration_max_ms=exit_end - filled_at,
            )
            return result
    if fill_price is None:
        result["status"] = "unfilled"
    else:
        pnl = side * (eligible[-1].close - fill_price)
        result.update(status="open_at_cutoff", mark_price=eligible[-1].close,
                      unrealized_gross_pnl_per_unit=pnl,
                      unrealized_gross_return=pnl / fill_price)
    return result


def evaluate_prediction(prediction, frame, *, as_of_ms, target_close_ms=None):
    """Evaluate against closed bars already observable at the supplied cutoff."""
    result = {**prediction, "next_bar": dict(prediction["next_bar"]),
              "order": dict(prediction["order"])}
    cutoff = min(int(as_of_ms), int(frame.snapshot_ts_local_ms))
    completed = prediction["completed_at_ms"]
    if cutoff < completed:
        return result
    identity = prediction["identity"]
    session_daily = _requires_session_close(frame.timeframe, identity)
    bars = sorted((bar for bar in frame.bars if bar.closed and bar.ts_open < cutoff
                   and (session_daily or _bar_end_ms(bar, frame.timeframe) <= cutoff)),
                  key=lambda bar: bar.ts_open)
    following = [bar for bar in bars if bar.ts_open > prediction["anchor_ts"]]
    if result["next_bar"]["status"] == "pending" and following:
        next_bar = result["next_bar"]
        target = following[0]
        timing = forecast_timing(prediction["anchor_ts"], frame.timeframe, completed,
                                 target_bar_ts=target.ts_open, target_close_ms=target_close_ms,
                                 identity=identity)
        next_bar["timing"] = timing
        next_bar["timing_policy_version"] = TIMING_POLICY_VERSION
        known_close = timing.get("target_close_ms")
        if known_close is not None and known_close > cutoff:
            return result
        movement = target.close - target.open
        band = _price(next_bar.get("neutral_band_price"))
        actual = None
        if band:
            in_neutral_band = abs(movement) <= band or math.isclose(abs(movement), band, rel_tol=1e-10, abs_tol=1e-12)
            actual = 0 if in_neutral_band else (1 if movement > 0 else -1)
        next_bar.update(target_bar_ts=int(target.ts_open), actual_direction=actual,
                        target_close_ms=known_close,
                        observed_open=target.open, observed_close=target.close)
        if not any(bar.ts_open == prediction["anchor_ts"] for bar in bars):
            next_bar["status"] = "history_gap"
        elif timing["status"] == "session_detail_required":
            next_bar["status"] = "session_detail_required"
        elif timing["status"] == "late":
            next_bar.update(status="expired", target_bar_ts=int(target.ts_open),
                            late_by_ms=timing["late_by_ms"])
        elif next_bar.get("definition_version") != NEXT_BAR_DEFINITION:
            next_bar["status"] = "definition_unknown"
        elif band is None:
            next_bar["status"] = "insufficient_atr"
        else:
            next_bar.update(status="scored", target_bar_ts=int(target.ts_open),
                            actual_direction=actual,
                            correct=actual == next_bar["expected_direction"],
                            evaluated_at_ms=cutoff)
    if result["order"]["status"] == "pending" and cutoff > completed:
        # Session daily OHLC lacks an authoritative session close timestamp.
        # Exact holding durations and partial-session fills need finer data.
        if session_daily:
            result["order"]["status"] = "session_detail_required"
        else:
            result["order"] = _order_outcome(result["order"], following,
                                             completed_at_ms=completed,
                                             cutoff_ms=cutoff, timeframe=frame.timeframe)
    result["evaluated_at_ms"] = cutoff
    return result


def _aggregate(rows):
    forecasts = [row["next_bar"] for row in rows]
    orders = [row["order"] for row in rows]
    forecast_counts = dict(Counter(item["status"] for item in forecasts))
    order_counts = dict(Counter(item["status"] for item in orders))
    scored = [item for item in forecasts if item["status"] == "scored"]
    closed = [item for item in orders if item["status"] in {"take_profit", "stop_loss"}]
    correct = sum(item["correct"] for item in scored)
    winning = sum(item["gross_pnl_per_unit"] > 0 for item in closed)
    return {
        "samples": len(rows),
        "next_bar": {"counts": forecast_counts, "correct": correct,
                     "denominator": len(scored),
                     "accuracy": correct / len(scored) if scored else None},
        "orders": {"counts": order_counts, "wins": winning, "denominator": len(closed),
                   "win_rate": winning / len(closed) if closed else None,
                   "mean_gross_return": mean(item["gross_return"] for item in closed) if closed else None,
                   "mean_risk_multiple": mean(item["risk_multiple"] for item in closed) if closed else None,
                   "mean_duration_min_ms": mean(item["duration_min_ms"] for item in closed) if closed else None,
                   "mean_duration_max_ms": mean(item["duration_max_ms"] for item in closed) if closed else None,
                   "execution": "simulated_ohlcv", "costs_included": False},
    }


def outcome_report(rows):
    """Report all denominators; never mix unknown outcomes into wins or losses."""
    groups = {}
    for row in rows:
        identity = row["identity"]
        key = tuple(sorted(identity.items()))
        groups.setdefault(key, []).append(row)
    latest = [max(group, key=lambda row: row["submitted_at_ms"]) for group in groups.values()]
    return {**_aggregate(rows),
            "by_identity": [{"identity": dict(key), **_aggregate(group)}
                            for key, group in groups.items()],
            "methodology": "Next candle: close minus open, neutral within frozen ATR14 * 0.15; "
                           "issued strictly before actual target close; remaining time frozen at publication. "
                           "Orders: post-issue OHLC until next submission; TP1; "
                           "one unit; no fees/slippage; ambiguous paths excluded.",
            "latest": latest, "records": rows[-100:]}


_HISTORY_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}


def build_history_metrics(records_dir: Path, *, limit=200, cancel_token=None):
    """Read-only derivation from saved reports and their following snapshots.

    Run on a worker thread. Full prompts are discarded immediately; unchanged
    files reuse a thin in-memory cache. No user record or review DB is rewritten.
    ``limit`` defines the displayed recent-record sample, not a lifetime metric.
    """
    from pa_agent.data.base import IndicatorBundle, KlineBar, KlineFrame

    files = sorted(Path(records_dir).glob("*.json"), key=lambda path: path.stat().st_mtime_ns,
                   reverse=True)[:limit]
    thin_records, read_errors = [], []
    for path in files:
        if cancel_token is not None and cancel_token.is_set():
            break
        stat = path.stat()
        cache_key, fingerprint = str(path.resolve()), (stat.st_mtime_ns, stat.st_size)
        cached = _HISTORY_CACHE.get(cache_key)
        if cached and cached[0] == fingerprint:
            thin_records.append(cached[1])
            continue
        try:
            saved = json.loads(path.read_text(encoding="utf-8-sig"))
            meta = saved["meta"]
            learning = saved.get("learning") or {}
            evaluation = (learning.get("evaluation") or {}).get("evaluation") or {}
            identity = (learning.get("identity") or (learning.get("summary_used") or {}).get("identity")
                        or (learning.get("evaluation") or {}).get("identity"))
            thin = {"path": cache_key, "meta": meta, "identity": identity,
                    "evaluation": evaluation, "learning_summary_id": (learning.get("summary_used") or {}).get("id"),
                    "stage1": saved.get("stage1_diagnosis") or {},
                    "stage2": saved.get("stage2_decision") or {},
                    "prediction_context": saved.get("prediction_context") or {},
                    "exception": saved.get("exception"), "bars": saved.get("kline_data") or []}
            _HISTORY_CACHE[cache_key] = (fingerprint, thin)
            thin_records.append(thin)
        except (ValueError, OSError, KeyError) as exc:
            read_errors.append({"path": cache_key, "error": str(exc)})
    active_paths = {str(path.resolve()) for path in files}
    for key in list(_HISTORY_CACHE):
        if key not in active_paths:
            _HISTORY_CACHE.pop(key, None)
    # A saved review explicitly links a previous report to its market identity.
    # This proves identity for the first report, which older versions omitted.
    linked_identity = {}
    for saved in thin_records:
        evaluation = saved["evaluation"]
        if evaluation.get("previous_record_id") and evaluation.get("identity"):
            linked_identity[str(evaluation["previous_record_id"])] = evaluation["identity"]
    groups = {}
    for saved in thin_records:
        meta = saved["meta"]
        identity = saved["identity"] or linked_identity.get(str(meta["timestamp_local_ms"]))
        saved["identity"] = identity or {"symbol": meta["symbol"], "timeframe": meta["timeframe"],
                                        "source": "unknown", "exchange": "", "adjustment": "unknown"}
        groups.setdefault(tuple(sorted(saved["identity"].items())), []).append(saved)
    rows = []
    for group in groups.values():
        group.sort(key=lambda saved: saved["meta"]["timestamp_local_ms"])
        for index, saved in enumerate(group):
            meta = saved["meta"]
            completed = meta.get("completed_at_ms")
            def as_frame(item):
                values = []
                for raw in item["bars"]:
                    if raw.get("closed", True):
                        values.append(KlineBar(**{key: value for key, value in raw.items()
                                                  if key in KlineBar.__dataclass_fields__}))
                return KlineFrame(item["meta"]["symbol"], item["meta"]["timeframe"], tuple(values),
                                  IndicatorBundle((), ()), item["meta"].get("snapshot_ts_local_ms")
                                  or item["meta"]["timestamp_local_ms"])
            frame = as_frame(saved)
            if not frame.bars:
                continue
            record = SimpleNamespace(meta=SimpleNamespace(**meta), stage1_diagnosis=saved["stage1"],
                                     stage2_decision=saved["stage2"], prediction_context=saved["prediction_context"])
            payload = freeze_prediction(record, frame, saved["identity"],
                                        completed_at_ms=completed or meta["timestamp_local_ms"],
                                        definition_known=bool(saved["prediction_context"]))
            payload.update(record_path=saved["path"], learning_summary_id=saved["learning_summary_id"],
                           direction=saved["stage1"].get("direction"),
                           cycle_position=saved["stage1"].get("cycle_position"),
                           evidence="read_only_saved_record_and_following_snapshot")
            missing = ("analysis_failed" if saved["exception"] else
                       "completion_unknown" if not completed else
                       "identity_unknown" if saved["identity"]["source"] == "unknown" else None)
            if missing:
                if not completed:
                    payload["completed_at_ms"] = None
                    payload["next_bar"]["timing"] = forecast_timing(
                        payload["anchor_ts"], meta["timeframe"], None, identity=saved["identity"])
                payload["elapsed_seconds"] = None if not completed else payload["elapsed_seconds"]
                for name in ("next_bar", "order"):
                    if payload[name]["status"] == "pending":
                        payload[name]["status"] = missing
            else:
                for following in group[index + 1:]:
                    payload = evaluate_prediction(payload, as_frame(following),
                                                  as_of_ms=following["meta"]["timestamp_local_ms"])
                    if all(payload[name]["status"] != "pending" for name in ("next_bar", "order")):
                        break
            rows.append(payload)
    rows.sort(key=lambda row: row["submitted_at_ms"])
    return {**outcome_report(rows), "history_limit": limit, "files_read": len(thin_records),
            "read_errors": read_errors, "source": "saved_records_read_only"}
