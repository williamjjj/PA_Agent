"""Concurrent, isolated analyses with a deterministic cross-timeframe summary."""
# ruff: noqa: RUF001 -- Chinese UI punctuation is intentional.
from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from time import perf_counter

from pa_agent.data.base import KlineFrame
from pa_agent.records.schema import AnalysisRecord
from pa_agent.util.threading import CancelToken, OrchestratorEvent


@dataclass
class MultiTimeframeResult:
    records: dict[str, AnalysisRecord] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    summary: dict = field(default_factory=dict)
    elapsed_seconds: dict[str, float] = field(default_factory=dict)
    history_windows: dict[str, dict] = field(default_factory=dict)


def summarize_timeframes(records: Mapping[str, AnalysisRecord], errors=None):
    """Summarize issued records without a further model call or majority vote."""
    rows = []
    for timeframe, record in records.items():
        diagnosis = record.stage1_diagnosis or {}
        stage2 = record.stage2_decision or {}
        decision = stage2.get("decision") or stage2
        rows.append({
            "timeframe": timeframe, "symbol": record.meta.symbol,
            "record_id": str(record.meta.timestamp_local_ms),
            "submitted_at_ms": record.meta.timestamp_local_ms,
            "snapshot_as_of_ms": record.meta.snapshot_ts_local_ms or record.meta.timestamp_local_ms,
            "completed_at_ms": record.meta.completed_at_ms,
            "direction": diagnosis.get("direction"),
            "cycle_position": diagnosis.get("cycle_position"),
            "order_type": decision.get("order_type"),
            "order_direction": decision.get("order_direction"),
            "status": "failed" if record.exception else "completed",
            "latest_closed_bar_ts": max((int(bar.get("ts_open", 0))
                                         for bar in record.kline_data), default=0),
        })
    valid = [row for row in rows if row["status"] == "completed"]
    bullish = [row["timeframe"] for row in valid if row["direction"] in {"bullish", "up", "看涨"}]
    bearish = [row["timeframe"] for row in valid if row["direction"] in {"bearish", "down", "看跌"}]
    conflicts = []
    if bullish and bearish:
        conflicts.append({"kind": "direction", "bullish": bullish, "bearish": bearish,
                          "message": f"偏多周期：{'、'.join(bullish)}；偏空周期：{'、'.join(bearish)}。"})
    long_orders = [row["timeframe"] for row in valid if row["order_direction"] == "做多"]
    short_orders = [row["timeframe"] for row in valid if row["order_direction"] == "做空"]
    if long_orders and short_orders:
        conflicts.append({"kind": "orders", "long": long_orders, "short": short_orders,
                          "message": f"做多建议：{'、'.join(long_orders)}；做空建议：{'、'.join(short_orders)}。"})
    submitted = [row["snapshot_as_of_ms"] for row in valid]
    return {"method": "deterministic_cross_timeframe_comparison", "model_call_count": 0,
            "timeframes": rows, "conflicts": conflicts, "errors": dict(errors or {}),
            "snapshot_spread_ms": max(submitted) - min(submitted) if submitted else None,
            "label": "跨周期规则汇总",
            "explanation": "各周期独立分析；按各自结构列出方向与下单冲突，不以多数票覆盖任何周期结论。"}


class MultiTimeframeRunner:
    """Each selected timeframe owns a separate client, orchestrator and record.

    Callbacks execute on the respective worker thread. GUI callers should pass
    signal emitters. A shared thread-safe CancelToken reaches every stage.
    """

    def __init__(self, engine_factory: Callable, max_workers=6):
        if not 1 <= max_workers <= 6:
            raise ValueError("同时分析周期数量须在 1 至 6 之间。")
        self.engine_factory = engine_factory
        self.max_workers = max_workers

    def run(self, frames: Mapping[str, KlineFrame], cancel_token: CancelToken,
            on_event: Callable[[str, OrchestratorEvent], None], *,
            on_result: Callable[[str, AnalysisRecord], None] | None = None,
            previous_records: Mapping[str, AnalysisRecord] | None = None,
            new_bar_counts: Mapping[str, int] | None = None,
            stage_callbacks: Mapping[str, dict] | None = None) -> MultiTimeframeResult:
        if not frames or len(frames) > self.max_workers:
            raise ValueError(f"请选择 1 至 {self.max_workers} 个周期；所选周期会同时执行。")
        if any(frame.timeframe != timeframe for timeframe, frame in frames.items()):
            raise ValueError("行情快照与所选周期不一致。")
        if len({frame.symbol for frame in frames.values()}) != 1:
            raise ValueError("跨周期分析须使用同一品种。")
        result = MultiTimeframeResult()
        engines = {}
        for timeframe in frames:
            try:
                engines[timeframe] = self.engine_factory(timeframe)
            except Exception as exc:  # noqa: BLE001 -- one unavailable client must not hide others.
                result.errors[timeframe] = str(exc)
        if len({id(engine) for engine in engines.values()}) != len(engines):
            raise ValueError("每个周期需要独立的分析器。")
        clients = [engine._client for engine in engines.values() if hasattr(engine, "_client")]
        if len({id(client) for client in clients}) != len(clients):
            raise ValueError("每个周期需要独立的模型客户端会话。")
        if not engines:
            result.summary = summarize_timeframes({}, result.errors)
            return result

        def analyze(timeframe, frame):
            started = perf_counter()
            if cancel_token.is_set():
                return None, 0.0
            previous = (previous_records or {}).get(timeframe)
            if previous is not None and (previous.meta.symbol != frame.symbol
                                         or previous.meta.timeframe != timeframe):
                raise ValueError("增量分析的上一轮记录与当前品种或周期不一致。")
            engine = engines[timeframe]
            try:
                record = engine.submit(
                    frame, cancel_token, lambda event: on_event(timeframe, event),
                    previous_record=previous,
                    incremental_new_bar_count=(new_bar_counts or {}).get(timeframe),
                    **(stage_callbacks or {}).get(timeframe, {}),
                )
            except Exception as exc:
                active = getattr(engine, "_active_record", None)
                writer = getattr(engine, "_pending_writer", None)
                if not isinstance(active, AnalysisRecord) or writer is None:
                    raise
                kind = "user_cancelled" if cancel_token.is_set() else "program_error"
                record = active.model_copy(update={"exception": {
                    "type": kind, "stage": getattr(engine, "_current_stage", "unknown"),
                    "message": str(exc)}})
                writer.save_partial(record, kind)
            return record, perf_counter() - started

        with ThreadPoolExecutor(max_workers=len(engines), thread_name_prefix="pa-timeframe") as executor:
            futures = {executor.submit(analyze, timeframe, frame): timeframe
                       for timeframe, frame in frames.items() if timeframe in engines}
            for future in as_completed(futures):
                timeframe = futures[future]
                try:
                    record, duration = future.result()
                    result.elapsed_seconds[timeframe] = duration
                    if record is None:
                        result.errors[timeframe] = "已取消"
                        continue
                    result.records[timeframe] = record
                    if record.exception:
                        result.errors[timeframe] = str(record.exception.get("message") or
                                                      record.exception.get("type") or "分析未完成")
                    if on_result:
                        on_result(timeframe, record)
                except Exception as exc:  # noqa: BLE001 -- retain other timeframe results.
                    result.errors[timeframe] = str(exc)
        result.summary = summarize_timeframes(result.records, result.errors)
        return result
