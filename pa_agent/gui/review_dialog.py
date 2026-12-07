"""Inspectable incremental feedback, scoped by source, symbol and timeframe."""
# ruff: noqa: RUF001 -- Chinese interface punctuation is intentional.
import json

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)


class ReviewReportWorker(QThread):
    ready = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def run(self):
        from pa_agent.config.paths import DATA_ROOT, RECORDS_PENDING_DIR
        from pa_agent.records.rolling_review import ReviewStore
        try:
            report = ReviewStore(DATA_ROOT / "learning" / "reviews.sqlite3").report()
            references = []
            paths = sorted(RECORDS_PENDING_DIR.glob("*.json"), key=lambda path: path.stat().st_mtime,
                           reverse=True)[:500]
            for path in paths:
                if self.isInterruptionRequested():
                    return
                try:
                    record = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                learning = record.get("learning") or {}
                summary = learning.get("summary_used") or {}
                if not summary.get("text"):
                    continue
                references.append({"path": str(path), "summary_id": summary.get("id"),
                    "meta": record.get("meta", {}), "identity": summary.get("identity", {}),
                    "application": learning.get("summary_application", {}),
                    "stage1_present": any(summary["text"] in str(item.get("content", ""))
                                          for item in record.get("stage1_messages", [])),
                    "stage2_present": any(summary["text"] in str(item.get("content", ""))
                                          for item in record.get("stage2_messages", []))})
            report["references"] = references
            report["reference_scope"] = f"最近 {len(paths)} 份本地分析记录"
            self.ready.emit(report)
        except Exception as exc:  # noqa: BLE001 -- surface background report errors in the dialog.
            self.failed.emit(str(exc))


class ReviewDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("增量复盘与经验")
        self.resize(1050, 730)
        self._worker = None
        self.report = {}
        root = QVBoxLayout(self)
        explanation = QLabel("按品种、行情来源、交易所和时间周期分别复盘。每连续 10 次有效对比形成一版经验；"
                            "不足 10 次时只积累记录。比较上一轮分析完成时的报价与下一轮新增已收盘 K 线末价。")
        explanation.setWordWrap(True)
        root.addWidget(explanation)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["品种", "周期", "来源 / 交易所", "连续有效对比", "已形成经验版本"])
        from PyQt6.QtWidgets import QAbstractItemView
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        root.addWidget(self.table)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        root.addWidget(self.notes)
        row = QHBoxLayout()
        refresh = self.refresh_button = QPushButton("刷新记录")
        refresh.clicked.connect(self.refresh)
        export = QPushButton("导出复盘与经验")
        export.clicked.connect(self.export)
        row.addWidget(refresh)
        row.addWidget(export)
        root.addLayout(row)
        self.refresh()

    def refresh(self):
        if self._worker is not None:
            return
        from pa_agent.gui.worker_lifetime import retire_worker
        worker = self._worker = ReviewReportWorker()
        self.refresh_button.setEnabled(False)
        self.notes.setPlainText("正在读取复盘与后续分析中的引用证据…")
        worker.ready.connect(self._receive)
        worker.failed.connect(self.notes.setPlainText)
        worker.finished.connect(self._finished)
        worker.start()
        retire_worker(worker)

    def _finished(self):
        self._worker = None
        self.refresh_button.setEnabled(True)

    def _receive(self, report):
        self.report = report
        states = report["streams"]
        summaries = report.get("derived_summaries", report["summaries"])
        self.table.setRowCount(len(states))
        for row, state in enumerate(states):
            identity = state.get("identity", {})
            versions = sum(s["identity"] == identity for s in summaries)
            values = [identity.get("symbol", ""), identity.get("timeframe", ""),
                      f"{identity.get('source', '')} / {identity.get('exchange', '')}",
                      f"{state['consecutive']} 次（每 10 次总结）", versions]
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self.table.resizeColumnsToContents()
        sections = []
        for summary in summaries:
            derived = "（按同批已完成样本只读重算）" if summary.get("derivation_status") == "read_only_same_completed_samples" else ""
            sections.append(f"{summary.get('rule_version', '历史口径')}{derived}\n"
                            f"经验版本：{summary['id']}\n{summary['text']}\n"
                            f"样本 ID：{' / '.join(summary.get('evaluation_ids', []))}")
            for reference in report.get("references", []):
                if reference["summary_id"] != summary["id"]:
                    continue
                s1 = "含该经验" if reference["stage1_present"] else "未检出该经验"
                s2 = "含该经验" if reference["stage2_present"] else "未检出该经验"
                sections.append(f"后续引用：{reference['meta'].get('timestamp_local_iso', '')}\n"
                                f"阶段一提示词：{s1}；阶段二提示词：{s2}\n"
                                f"记录：{reference['path']}\n"
                                f"请求定位：{json.dumps(reference['application'], ensure_ascii=False)}")
        if sections:
            sections.insert(0, report.get("reference_scope", "") + "中的引用证据。")
        self.notes.setPlainText("\n\n────────\n\n".join(sections)
            if summaries else "尚未形成经验。开启“持续跟踪分析”，保留增量分析设置；累计 10 次有效对比后会自动生成，并供同品种同周期的后续分析引用。\n\n无新增已收盘 K 线、重复快照、完成时缺少新鲜报价的轮次不计入样本。")

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出增量复盘", "incremental-reviews.json", "JSON (*.json)")
        if path:
            from pathlib import Path

            from pa_agent.util.files import atomic_json
            atomic_json(Path(path), self.report)

    def closeEvent(self, event):
        if self._worker is not None:
            self._worker.requestInterruption()
        super().closeEvent(event)
