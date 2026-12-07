"""Inspect one saved result without starting a session or recording usage again."""
# ruff: noqa: RUF001 -- Chinese interface punctuation is intentional.
from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
)


def frame_from_record(record):
    from pa_agent.data.base import KlineBar, KlineFrame
    from pa_agent.data.snapshot import compute_indicators

    fields = KlineBar.__dataclass_fields__
    bars = tuple(KlineBar(**{key: value for key, value in row.items() if key in fields})
                 for row in record.kline_data)
    if not bars:
        return None
    # Saved analysis bars retain the exact snapshot, including its closed-bar anchor.
    indicators = compute_indicators(bars)
    return KlineFrame(record.meta.symbol, record.meta.timeframe, bars, indicators,
                      record.meta.snapshot_ts_local_ms or record.meta.timestamp_local_ms)


def record_model_caption(record):
    provider = dict(record.meta.ai_provider or {})
    for response in (record.stage2_response, record.stage1_response):
        metadata = (response or {}).get("runtime_metadata") or {}
        if metadata.get("resolved"):
            provider.update({key: metadata[key] for key in ("backend", "model", "reasoning_effort")
                             if metadata.get(key)})
            break
    backend = str(provider.get("backend") or "API")
    model = str(provider.get("model") or "模型未记录")
    effort = provider.get("reasoning_effort")
    return f"{backend} · {model}" + (f" · effort={effort}" if effort else "")


class RecordResultDialog(QDialog):
    def __init__(self, record, frame=None, settings=None, parent=None):
        super().__init__(parent)
        self.record = record
        self.setWindowTitle(f"{record.meta.symbol} · {record.meta.timeframe} 分析记录")
        self.resize(1180, 780)
        root = QVBoxLayout(self)
        from pa_agent.records.analysis_history import record_market_identity
        identity = record_market_identity(record) or {}
        header = QLabel(f"{record.meta.symbol} · {record.meta.timeframe}   "
                        f"{identity.get('source', '')} {identity.get('exchange', '')}   "
                        f"{record.meta.timestamp_local_iso} · {record.meta.bar_count} 根已收盘 K 线")
        header.setObjectName("toolbarTitle")
        header.setWordWrap(True)
        root.addWidget(header)
        model_label = QLabel("该记录使用：" + record_model_caption(record))
        model_label.setObjectName("mutedLabel")
        model_label.setWordWrap(True)
        root.addWidget(model_label)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        from pa_agent.gui.chart_decision_overlay import enrich_decision_for_chart_overlay
        from pa_agent.gui.chart_widget import ChartWidget
        from pa_agent.gui.decision_panel import DecisionPanel
        from pa_agent.gui.stage2_payload import prepare_stage2_for_ui

        self.chart = ChartWidget()
        frame = frame or frame_from_record(record)
        if frame is not None:
            self.chart.set_frame(frame, fit_view=True)
        splitter.addWidget(self.chart)
        tabs = QTabWidget()
        self.decision = DecisionPanel()
        tabs.addTab(self.decision, "结论")
        diagnosis = record.stage1_diagnosis or {}
        payload = record.stage2_decision or {}
        if payload:
            inner = prepare_stage2_for_ui(payload, stage1_json=diagnosis,
                skip_next_bar=not isinstance(payload.get("next_bar_prediction"), dict))
            self.decision.set_decision(inner, diagnosis_summary=payload.get("diagnosis_summary"),
                                       stage1_diagnosis=diagnosis,
                                       decision_stance=record.meta.decision_stance)
            overlay = enrich_decision_for_chart_overlay(inner, stage2_full=payload,
                                                         frame=frame, stage1_json=diagnosis)
            if frame and frame.bars:
                overlay["chart_anchor_ts"] = frame.bars[0].ts_open
            overlay["chart_issued_at_ms"] = record.meta.completed_at_ms or 0
            overlay["chart_market_identity"] = identity
            self.chart.set_decision(overlay)
        for title, value in (("诊断", diagnosis), ("决策原文", payload),
                             ("资讯依据", record.information_context),
                             ("经验引用", {"learning": record.learning,
                                           "experience_loaded": record.experience_loaded}),
                             ("完整记录", record.model_dump(mode="json"))):
            text = QPlainTextEdit()
            text.setReadOnly(True)
            text.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
            tabs.addTab(text, title)
        splitter.addWidget(tabs)
        splitter.setSizes([750, 430])
        root.addWidget(splitter, 1)
        row = QHBoxLayout()
        export = QPushButton("导出这份分析")
        export.clicked.connect(lambda: self._export(settings))
        row.addWidget(export)
        row.addStretch()
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        root.addLayout(row)

    def _export(self, settings):
        from pa_agent.gui.export_dialog import AnalysisExportDialog
        AnalysisExportDialog(self.record, settings=settings, running=False, parent=self).exec()

    @classmethod
    def from_path(cls, path, **kwargs):
        from pa_agent.records.schema import AnalysisRecord
        record = AnalysisRecord.model_validate_json(Path(path).read_text(encoding="utf-8"))
        return cls(record, **kwargs)
