from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace

from pa_agent.config.settings import Settings
from pa_agent.gui.multi_timeframe_worker import MultiTimeframeWorker
from pa_agent.orchestrator.two_stage import _build_empty_record
from pa_agent.records.analysis_history import find_latest_successful_record
from pa_agent.util.threading import OrchestratorEvent
from tests.unit.test_pipeline_context import market

IDENTITY = {"symbol": "XAUUSD", "source": "tradingview", "exchange": "OANDA"}


def test_worker_freezes_all_frames_then_analyzes_in_parallel(qtbot, monkeypatch):
    prepared = []
    barrier = Barrier(2, timeout=3)
    worker = MultiTimeframeWorker(settings=Settings(), identity=IDENTITY,
                                 timeframes=["5m", "1h"], target_bars=30,
                                 initial_bars={tf: market(0, size)[0].bars for tf, size in [("5m", 25), ("1h", 30)]})
    original = worker._prepare_frames
    def prepare():
        frames, errors = original()
        prepared.extend(frames)
        return frames, errors
    monkeypatch.setattr(worker, "_prepare_frames", prepare)
    def engine(timeframe):
        def submit(frame, token, on_event, **callbacks):
            assert set(prepared) == {"5m", "1h"}
            barrier.wait()
            on_event(OrchestratorEvent.Stage1Started)
            callbacks["on_stage_prompt"]("stage1", "system", "user")
            callbacks["on_stage1_content"]("test result")
            return _build_empty_record(frame, None)
        return SimpleNamespace(_client=object(), submit=submit)
    monkeypatch.setattr(worker, "_build_engine", engine)
    received, frames, output, events = [], [], [], []
    worker.frame_ready.connect(lambda tf, frame: frames.append((tf, frame)))
    worker.text.connect(lambda *args: output.append(args))
    worker.progress_event.connect(lambda *args: events.append(args))
    worker.completed.connect(received.append)
    with qtbot.waitSignal(worker.finished, timeout=5000):
        worker.start()
    assert received and len(received[0].records) == 2
    assert {frame.snapshot_ts_local_ms for _, frame in frames} == {next(iter(worker.history_windows.values()))["as_of_ms"]}
    assert received[0].history_windows["5m"]["limited"] is True
    assert received[0].history_windows["5m"]["actual_bars"] == 25
    assert len(output) == 2 and {value[0] for value in output} == {"5m", "1h"}
    assert len(events) == 2 and callable(worker.event)


def test_worker_strict_history_and_forming_bars_never_call_model(qtbot, monkeypatch):
    settings = Settings()
    settings.general.auto_history_limit = False
    bars = list(market(0, 30)[0].bars)
    bars[0] = replace(bars[0], closed=False)
    worker = MultiTimeframeWorker(settings=settings, identity=IDENTITY,
                                 timeframes=["5m"], target_bars=30, initial_bars={"5m": bars})
    def forbidden(_timeframe):
        raise AssertionError("No model may start with an insufficient strict snapshot")
    monkeypatch.setattr(worker, "_build_engine", forbidden)
    received = []
    worker.completed.connect(received.append)
    with qtbot.waitSignal(worker.finished, timeout=5000):
        worker.start()
    assert not received[0].records and "5m" in received[0].errors


def test_worker_cancellation_before_fetch_is_forwarded_without_client_creation(qtbot, monkeypatch):
    worker = MultiTimeframeWorker(settings=Settings(), identity=IDENTITY,
                                 timeframes=["5m", "1h"])
    def forbidden(*args, **kwargs):
        raise AssertionError("Cancelled fetch must not create a source or model client")
    monkeypatch.setattr("pa_agent.data.factory.create_data_source", forbidden)
    monkeypatch.setattr(worker, "_build_engine", forbidden)
    worker.cancel()
    received = []
    worker.completed.connect(received.append)
    with qtbot.waitSignal(worker.finished, timeout=5000):
        worker.start()
    assert not received[0].records
    assert received[0].errors == {"5m": "已取消", "1h": "已取消"}


def historical_record(index=0):
    frame = replace(market(index, 30)[0], timeframe="5m")
    record = _build_empty_record(frame, None)
    record.stage1_diagnosis = {"direction": "bullish"}
    record.stage2_decision = {"decision": {"order_type": "不下单"}}
    record.learning = {"identity": {**IDENTITY, "timeframe": "5m", "adjustment": "provider"}}
    return record


def test_worker_background_history_lookup_is_scoped_and_respects_threshold(monkeypatch):
    prior = historical_record()
    calls = []
    def find(**kwargs):
        calls.append(kwargs)
        return prior
    monkeypatch.setattr("pa_agent.records.analysis_history.find_latest_successful_record", find)
    settings = Settings()
    settings.general.incremental_max_new_bars = 2
    worker = MultiTimeframeWorker(settings=settings, identity=IDENTITY, timeframes=["5m"], target_bars=30)
    frame = replace(market(3, 30)[0], timeframe="5m")
    assert worker._incremental_inputs({"5m": frame}) == ({}, {})
    assert calls[0]["identity"]["source"] == "tradingview"
    assert calls[0]["identity"]["exchange"] == "OANDA"
    worker.force_incremental = True
    assert worker._incremental_inputs({"5m": frame})[1] == {"5m": 3}


def test_scoped_history_lookup_skips_newer_different_source(tmp_path):
    wanted, other = historical_record(), historical_record()
    other.learning["identity"] = {**other.learning["identity"], "source": "different"}
    (tmp_path / "wanted.json").write_text(wanted.model_dump_json(), encoding="utf-8")
    (tmp_path / "other.json").write_text(other.model_dump_json(), encoding="utf-8")
    found = find_latest_successful_record(symbol="XAUUSD", timeframe="5m", directory=tmp_path,
                                         identity={**IDENTITY, "adjustment": "provider"})
    assert found is not None and found.learning["identity"]["source"] == "tradingview"
