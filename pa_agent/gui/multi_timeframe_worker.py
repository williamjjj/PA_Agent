"""Qt bridge for closed-bar preparation and concurrent timeframe analyses."""
# ruff: noqa: RUF001 -- Chinese status messages use Chinese punctuation.
from __future__ import annotations

import copy
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from threading import Lock

from PyQt6.QtCore import QThread, pyqtSignal

from pa_agent.data.snapshot import INDICATOR_WARMUP_BARS, take_snapshot_from_bars
from pa_agent.orchestrator.multi_timeframe import (
    MultiTimeframeResult,
    MultiTimeframeRunner,
    summarize_timeframes,
)
from pa_agent.util.stream_batcher import StreamBatcher
from pa_agent.util.threading import CancelToken
from pa_agent.util.timefmt import now_local_ms

logger = logging.getLogger(__name__)


class MultiTimeframeWorker(QThread):
    """Own every mutable analysis component; emit only data, never touch widgets.

    ``quote_snapshot_fn(timeframe)`` must return a thread-safe observation copy.
    The orchestrator checks its source, exchange, timeframe and freshness.
    ``initial_bars`` optionally reuses already fetched raw bars for a timeframe.
    """

    frame_ready = pyqtSignal(str, object)
    progress_event = pyqtSignal(str, object)
    prompt = pyqtSignal(str, str, str, str)
    text = pyqtSignal(str, str, str, str)
    record = pyqtSignal(str, object)
    completed = pyqtSignal(object)
    failed = pyqtSignal(str, str)

    def __init__(self, *, settings, identity, timeframes, target_bars=3000,
                 previous_records=None, information_context=None, quote_snapshot_fn=None,
                 initial_bars=None, force_incremental=False, parent=None):
        super().__init__(parent)
        if not 1 <= len(timeframes) <= 6 or len(set(timeframes)) != len(timeframes):
            raise ValueError("请选择 1 至 6 个互不重复的时间周期。")
        if target_bars < 20:
            raise ValueError("分析至少需要 20 根已收盘 K 线。")
        self.settings = settings.model_copy(deep=True)
        self.identity = dict(identity)
        self.symbol = str(self.identity.get("symbol") or self.identity.get("ticker") or "")
        if not self.symbol or not self.identity.get("source"):
            raise ValueError("请选择明确的品种与行情来源。")
        self.timeframes = tuple(timeframes)
        self.target_bars = int(target_bars)
        self.previous_records = dict(previous_records or {})
        self.force_incremental = bool(force_incremental)
        self.information_context = copy.deepcopy(information_context or [])
        self.quote_snapshot_fn = quote_snapshot_fn
        self.initial_bars = {timeframe: list(bars) for timeframe, bars in (initial_bars or {}).items()}
        self.cancel_token = CancelToken()
        self._sources = {}
        self._sources_lock = Lock()
        self._batchers = {}
        self.history_windows = {}

    def cancel(self):
        self.requestInterruption()
        self.cancel_token.set()
        with self._sources_lock:
            sources = list(self._sources.values())
        for source in sources:
            abort = getattr(source, "cancel_pending", None)
            if callable(abort):
                abort()

    def _fetch_bars(self, timeframe):
        from pa_agent.data.factory import create_data_source

        if self.cancel_token.is_set():
            raise RuntimeError("已取消")
        if timeframe in self.initial_bars:
            return self.initial_bars[timeframe]
        source = create_data_source(self.identity["source"], self.settings)
        with self._sources_lock:
            self._sources[timeframe] = source
        try:
            if callable(getattr(source, "set_exchange", None)):
                source.set_exchange(self.identity.get("exchange", ""))
            source.connect()
            source.subscribe(self.symbol, timeframe)
            if self.cancel_token.is_set():
                raise RuntimeError("已取消")
            count = self.target_bars + INDICATOR_WARMUP_BARS + 1
            fetch = getattr(source, "latest_snapshot_cancellable", None)
            return (fetch(count, self.cancel_token) if callable(fetch)
                    else source.latest_snapshot(count))
        finally:
            # MetaTrader5's native connection belongs to the entire process.
            # Closing a temporary view would also disconnect the main chart.
            try:
                if self.identity["source"] == "mt5":
                    source.unsubscribe()
                else:
                    source.disconnect()
            finally:
                with self._sources_lock:
                    self._sources.pop(timeframe, None)

    def _prepare_frames(self):
        from pa_agent.data.history_window import history_window

        raw, errors = {}, {}
        # MT5 exposes process-global native state; fetch its independent views
        # serially, then start all model analyses together after the barrier.
        workers = 1 if self.identity["source"] == "mt5" else len(self.timeframes)
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="pa-timeframe-data") as executor:
            jobs = {executor.submit(self._fetch_bars, timeframe): timeframe for timeframe in self.timeframes}
            for future in as_completed(jobs):
                timeframe = jobs[future]
                try:
                    raw[timeframe] = future.result()
                except Exception as exc:  # noqa: BLE001 -- retain available timeframe snapshots.
                    errors[timeframe] = str(exc)
        frames = {}
        cutoff = now_local_ms()
        for timeframe in self.timeframes:
            if timeframe not in raw:
                continue
            try:
                closed = [bar for bar in raw[timeframe] if bar.closed and bar.ts_open < cutoff]
                window = history_window(closed, self.target_bars, self.symbol, timeframe,
                                        allow_reduce=self.settings.general.auto_history_limit,
                                        now_ms=cutoff)
                self.history_windows[timeframe] = {**window, "as_of_ms": cutoff}
                if window["actual_bars"] < 20:
                    raise ValueError("Insufficient closed bars")
                frame = take_snapshot_from_bars(closed, window["actual_bars"], self.symbol,
                                                timeframe, now_ms=cutoff)
                frames[timeframe] = replace(frame, snapshot_ts_local_ms=cutoff)
                self.frame_ready.emit(timeframe, frames[timeframe])
            except ValueError:
                count = sum(bool(bar.closed) for bar in raw[timeframe])
                required = 20 if self.settings.general.auto_history_limit else self.target_bars
                errors[timeframe] = (f"目标 {self.target_bars} 根，当前取得 {count} 根已收盘 K 线；"
                                     f"低于本次要求的 {required} 根，该周期未启动模型分析。")
        return frames, errors

    def _build_engine(self, timeframe):
        from pa_agent.ai.client_factory import create_ai_client
        from pa_agent.ai.json_validator import JsonValidator
        from pa_agent.ai.prompt_assembler import PromptAssembler
        from pa_agent.ai.router import route_strategy_files
        from pa_agent.config.paths import EXPERIENCE_DIR, PROMPT_DIR, RECORDS_PENDING_DIR
        from pa_agent.orchestrator.two_stage import TwoStageOrchestrator
        from pa_agent.records.experience_reader import ExperienceReader
        from pa_agent.records.pending_writer import PendingWriter

        settings = self.settings.model_copy(deep=True)
        reader = ExperienceReader(EXPERIENCE_DIR)
        writer = PendingWriter(RECORDS_PENDING_DIR, api_key=settings.provider.api_key)
        context = {"source": self.identity["source"], "exchange": self.identity.get("exchange", ""),
                   "adjustment": self.identity.get("adjustment", "provider")}
        return TwoStageOrchestrator(
            create_ai_client(settings.provider),
            PromptAssembler(PROMPT_DIR, experience_reader=reader, prompt_settings=settings.prompt),
            route_strategy_files, JsonValidator(settings), writer, reader, settings,
            information_context=copy.deepcopy(self.information_context), learning_context=context,
            quote_snapshot_fn=(lambda: self.quote_snapshot_fn(timeframe)) if self.quote_snapshot_fn else None,
        )

    def _callbacks(self, timeframe):
        batch = StreamBatcher(lambda stage, kind, chunk: self.text.emit(timeframe, stage, kind, chunk))
        self._batchers[timeframe] = batch

        def prompt(stage, system, user):
            batch.flush()
            self.prompt.emit(timeframe, stage, system, user)

        return {"on_stage1_reasoning": lambda chunk: batch.add("stage1", "reasoning", chunk),
                "on_stage1_content": lambda chunk: batch.add("stage1", "content", chunk),
                "on_stage2_reasoning": lambda chunk: batch.add("stage2", "reasoning", chunk),
                "on_stage2_content": lambda chunk: batch.add("stage2", "content", chunk),
                "on_stage_prompt": prompt}

    def _on_event(self, timeframe, event):
        self._batchers[timeframe].flush()
        self.progress_event.emit(timeframe, event)

    def _on_record(self, timeframe, record):
        self._batchers[timeframe].flush()
        self.record.emit(timeframe, record)

    def _incremental_inputs(self, frames):
        from pa_agent.records.analysis_history import (
            compute_incremental_bar_delta,
            find_latest_successful_record,
            record_market_identity,
        )
        from pa_agent.records.rolling_review import market_key

        threshold = self.settings.general.incremental_max_new_bars
        previous, counts = {}, {}
        if not self.force_incremental and threshold <= 0:
            return previous, counts
        for timeframe, frame in frames.items():
            if self.cancel_token.is_set():
                break
            identity = market_key(self.symbol, timeframe, self.identity)[1]
            prior = self.previous_records.get(timeframe)
            if prior is None or record_market_identity(prior) != identity:
                prior = find_latest_successful_record(symbol=self.symbol, timeframe=timeframe,
                                                      identity=identity)
            if (prior is None or prior.meta.symbol != self.symbol or prior.meta.timeframe != timeframe
                    or prior.meta.bar_count != len(frame.bars) or prior.exception
                    or not prior.stage1_diagnosis or not prior.stage2_decision):
                continue
            delta = compute_incremental_bar_delta(frame, prior)
            if delta is not None and delta.new_count >= 0 and (
                    self.force_incremental or delta.new_count <= threshold):
                previous[timeframe], counts[timeframe] = prior, delta.new_count
        return previous, counts

    def run(self):
        result = MultiTimeframeResult()
        try:
            frames, errors = self._prepare_frames()
            for timeframe, message in errors.items():
                self.failed.emit(timeframe, message)
            if self.cancel_token.is_set():
                result.errors = {timeframe: "已取消" for timeframe in self.timeframes}
            elif frames:
                previous, counts = self._incremental_inputs(frames)
                result = MultiTimeframeRunner(self._build_engine).run(
                    frames, self.cancel_token, self._on_event, on_result=self._on_record,
                    previous_records=previous, new_bar_counts=counts,
                    stage_callbacks={timeframe: self._callbacks(timeframe) for timeframe in frames},
                )
                for timeframe, message in result.errors.items():
                    self.failed.emit(timeframe, message)
                result.errors.update(errors)
            else:
                result.errors = errors
        except Exception as exc:
            logger.exception("Multi-timeframe worker failed")
            result.errors["batch"] = str(exc)
            self.failed.emit("batch", str(exc))
        finally:
            for batch in self._batchers.values():
                batch.flush()
            result.history_windows = dict(self.history_windows)
            result.summary = summarize_timeframes(result.records, result.errors)
            result.summary["history_windows"] = result.history_windows
            self.completed.emit(result)
