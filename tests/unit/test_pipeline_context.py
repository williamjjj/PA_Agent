from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from pa_agent.ai.cached_market_prefix import build_market_context
from pa_agent.ai.prompt_assembler import PromptAssembler
from pa_agent.config.settings import PromptSettings
from pa_agent.orchestrator.multi_timeframe import MultiTimeframeRunner
from pa_agent.orchestrator.two_stage import TwoStageOrchestrator, _build_empty_record
from pa_agent.util.threading import CancelToken
from tests.unit.test_prompt_assembler import _make_frame


def test_standalone_stage2_receives_learning_without_external_information():
    engine = TwoStageOrchestrator.__new__(TwoStageOrchestrator)
    engine._review_summary = {"id": "summary-10", "text": "同周期十次已完成复盘"}
    engine._active_record = SimpleNamespace(learning={})
    original = [{"role": "system", "content": "rules"}, {"role": "user", "content": "stage2"}]
    messages = engine._stage_context(original, [], "stage2")
    assert len(messages) == 3 and "十次已完成" in messages[-1]["content"]
    audit = engine._active_record.learning["summary_application"]["stage2"]
    assert audit["summary_id"] == "summary-10" and len(audit["text_sha256"]) == 64
    assert engine._stage_context(messages, [], "stage2") == messages
    assert engine._active_record.learning["summary_application"]["stage2"]["source"] == "retained_in_prefix"


def test_stage1_and_standalone_stage2_share_complete_market_prefix(tmp_path):
    assembler = PromptAssembler(tmp_path, prompt_settings=PromptSettings())
    snapshot = _make_frame(3000)
    stage1 = assembler.build_stage1(snapshot)
    stage2 = assembler.build_stage2(snapshot, {"direction": "bullish"}, [], [])
    prefix1 = stage1[1]["content"].split("\n\n## 当前阶段任务", 1)[0]
    prefix2 = stage2[1]["content"].split("\n\n## 当前阶段任务", 1)[0]
    assert prefix1 == prefix2
    assert prefix1.count("3000\t") == 2
    for table in (assembler._render_kline_table(snapshot), assembler._render_kline_feature_table(snapshot)):
        assert stage1[1]["content"].count(table) == stage2[1]["content"].count(table) == 1


def market(index, size=30):
    base = _make_frame(size)
    bars = tuple(replace(bar, ts_open=1_700_000_000_000 + (index - i) * 300_000, closed=True)
                 for i, bar in enumerate(base.bars))
    frame = replace(base, bars=bars)
    table = "seq\tvalue\n" + "\n".join(f"{i+1}\t{int(bar.ts_open)}" for i, bar in enumerate(bars))
    return frame, (table, table)


def test_lossless_incremental_overlay_retains_base_and_every_current_cell():
    snapshot, tables = market(0)
    context = build_market_context(snapshot, tables)
    for index in range(1, 4):
        current, current_tables = market(index)
        updated = build_market_context(current, current_tables, previous=context, shift=1)
        assert updated["mode"] == "cached_delta"
        assert updated["prefix"].startswith(context["prefix"])
        assert updated["changed_rows"] == [1, 1]
        assert updated["tables"] == list(current_tables)
        assert updated["overlay_count"] == index
        # Independently apply the documented shift and overlay to both matrices.
        for old_table, new_table in zip(context["tables"], updated["tables"], strict=True):
            old = [line.split("\t") for line in old_table.splitlines()[1:]]
            newest = new_table.splitlines()[1].split("\t")
            rebuilt = [newest] + [[str(i + 2), *row[1:]] for i, row in enumerate(old[:-1])]
            assert rebuilt == [line.split("\t") for line in new_table.splitlines()[1:]]
        context = updated


@pytest.mark.parametrize("corruption", ["prefix", "tables", "history", "scope", "depth"])
def test_incremental_corruption_or_rebase_falls_back_to_full(corruption):
    snapshot, tables = market(0)
    context = build_market_context(snapshot, tables)
    if corruption == "prefix":
        context["prefix"] += "damaged"
    if corruption == "tables":
        context["tables"][0] += "\n1\tbroken"
    if corruption == "history":
        context["bar_timestamps"][0] += 1
    if corruption == "scope":
        context["symbol"] = "OTHER"
    if corruption == "depth":
        context["overlay_count"] = 6
    current, current_tables = market(1)
    updated = build_market_context(current, current_tables, previous=context, shift=1)
    assert updated["mode"] == "full"
    assert updated["tables"] == list(current_tables)
    assert "fallback_reason" in updated


def test_multi_timeframe_starts_together_with_independent_clients():
    barrier = Barrier(2, timeout=2)
    clients = []
    def factory(timeframe):
        client = object()
        clients.append(client)
        def submit(snapshot, token, on_event, **kwargs):
            barrier.wait()
            record = _build_empty_record(snapshot, None)
            record.stage1_diagnosis = {"direction": "bullish" if timeframe == "5m" else "bearish"}
            return record
        return SimpleNamespace(_client=client, submit=submit)
    snapshots = {timeframe: replace(_make_frame(), timeframe=timeframe) for timeframe in ("5m", "1h")}
    result = MultiTimeframeRunner(factory).run(snapshots, CancelToken(), lambda *_: None)
    assert len(result.records) == 2 and not result.errors
    assert len(set(map(id, clients))) == 2
    assert result.summary["conflicts"][0]["kind"] == "direction"
    assert result.summary["model_call_count"] == 0


def test_multi_timeframe_rejects_shared_client_and_propagates_cancel():
    shared = object()
    frames = {timeframe: replace(_make_frame(), timeframe=timeframe) for timeframe in ("5m", "1h")}
    with pytest.raises(ValueError, match="客户端"):
        MultiTimeframeRunner(lambda _: SimpleNamespace(_client=shared)).run(frames, CancelToken(), lambda *_: None)
    token = CancelToken()
    token.set()
    result = MultiTimeframeRunner(lambda _: SimpleNamespace(_client=object())).run(frames, token, lambda *_: None)
    assert not result.records and len(result.errors) == 2


def test_one_timeframe_factory_failure_keeps_other_result():
    def factory(timeframe):
        if timeframe == "1h":
            raise RuntimeError("provider unavailable")
        return SimpleNamespace(_client=object(), submit=lambda snapshot, *_args, **_kwargs:
                               _build_empty_record(snapshot, None))
    frames = {timeframe: replace(_make_frame(), timeframe=timeframe) for timeframe in ("5m", "1h")}
    result = MultiTimeframeRunner(factory).run(frames, CancelToken(), lambda *_: None)
    assert set(result.records) == {"5m"} and result.errors == {"1h": "provider unavailable"}


def test_unexpected_stage_failure_preserves_collected_partial_record():
    frame = replace(_make_frame(), timeframe="5m")
    active = _build_empty_record(frame, None)
    active.stage1_diagnosis = {"direction": "bullish"}
    writer = MagicMock()
    def submit(*_args, **_kwargs):
        raise RuntimeError("stage2 processing failed")
    engine = SimpleNamespace(_client=object(), _active_record=active, _pending_writer=writer,
                             _current_stage="stage2", submit=submit)
    result = MultiTimeframeRunner(lambda _: engine).run({"5m": frame}, CancelToken(), lambda *_: None)
    saved = result.records["5m"]
    assert saved.stage1_diagnosis == {"direction": "bullish"}
    assert saved.exception["stage"] == "stage2"
    writer.save_partial.assert_called_once_with(saved, "program_error")
