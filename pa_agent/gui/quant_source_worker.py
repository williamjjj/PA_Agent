"""Obtain a separate frozen research snapshot from the configured PA data source."""
import threading

from PyQt6.QtCore import QThread, pyqtSignal


def chart_from_frame(frame, source, exchange="", market_kind="continuous_spot", *,
                     requested_count=None, allow_reduce=True):
    from pa_agent.data.history_window import history_window
    from pa_agent.data.snapshot import take_snapshot_from_bars
    from pa_agent.quant.data import chart_data
    from pa_agent.quant.snapshots import dataset_hash

    window = history_window(list(frame.bars), requested_count or len(frame.bars), frame.symbol, frame.timeframe,
                            allow_reduce=allow_reduce, now_ms=frame.snapshot_ts_local_ms)
    count = window["actual_bars"]
    if count < 300:
        raise ValueError(f"AlphaGPT 研究至少需要 300 根已收盘 K 线，当前可用 {count} 根。")
    closed = take_snapshot_from_bars(list(frame.bars), count, frame.symbol, frame.timeframe,
                                     now_ms=frame.snapshot_ts_local_ms)
    chart = chart_data(closed)
    chart.update(source=source, market_kind=market_kind, captured_at=frame.snapshot_ts_local_ms,
                 request={"exchange": exchange}, adjustment="provider", history_window=window)
    chart["dataset_hash"] = dataset_hash(chart)
    return chart


class QuantSourceWorker(QThread):
    result_ready = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, source_kind, settings, symbol, timeframe, count, exchange, market_kind, parent=None):
        super().__init__(parent)
        self.kind, self.settings = source_kind, settings
        self.symbol, self.timeframe, self.count = symbol, timeframe, count
        self.exchange, self.market_kind = exchange, market_kind
        self.cancel = threading.Event()
        self.source = None

    def stop(self):
        self.cancel.set()
        cancel_pending = getattr(self.source, "cancel_pending", None)
        if callable(cancel_pending):
            cancel_pending()

    def run(self):
        from pa_agent.data.factory import create_data_source
        from pa_agent.data.history_window import history_window
        from pa_agent.data.snapshot import take_snapshot_from_bars, INDICATOR_WARMUP_BARS
        try:
            source = self.source = create_data_source(self.kind, self.settings)
            source.connect()
            if callable(getattr(source, "set_exchange", None)):
                source.set_exchange(self.exchange)
            source.subscribe(self.symbol, self.timeframe)
            count = self.count + INDICATOR_WARMUP_BARS + 5
            fetch = getattr(source, "latest_snapshot_cancellable", None)
            bars = fetch(count, self.cancel) if callable(fetch) else source.latest_snapshot(count)
            if self.cancel.is_set():
                return
            window = history_window(bars, self.count, self.symbol, self.timeframe,
                                    allow_reduce=getattr(self.settings.general, "auto_history_limit", True))
            if window["actual_bars"] < 300:
                raise ValueError(
                    f"AlphaGPT 研究至少需要 300 根已收盘 K 线，当前可用 {window['actual_bars']} 根。"
                )
            frame = take_snapshot_from_bars(bars, window["actual_bars"], self.symbol, self.timeframe)
            chart = chart_from_frame(frame, self.kind, self.exchange, self.market_kind)
            chart["history_window"] = window
            self.result_ready.emit(chart)
        except Exception as exc:
            if not self.cancel.is_set():
                self.failed.emit(str(exc))
        finally:
            # MT5's Python module shares one terminal connection with the main
            # window; closing a temporary reader would close that connection.
            if self.source is not None and self.kind != "mt5":
                self.source.disconnect()
