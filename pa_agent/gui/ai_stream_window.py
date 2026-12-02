"""Live AI stream panel: reasoning stream, or content stream when API has no reasoning."""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Callable, Optional

from PyQt6.QtCore import QThread, Qt, pyqtSignal, QObject
from PyQt6.QtGui import QColor, QFont, QPainter, QPalette, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOption,
    QVBoxLayout,
    QWidget,
)

from pa_agent.gui.theme import tokens

if TYPE_CHECKING:
    from pa_agent.config.settings import Settings
    from pa_agent.data.base import KlineFrame
    from pa_agent.orchestrator.free_chat import FreeChatSession
    from pa_agent.util.threading import CancelToken

logger = logging.getLogger(__name__)

_YELLOW_PCT = 80.0
_RED_PCT = 95.0
_STYLE_NORMAL = ""
_STYLE_YELLOW = f"QProgressBar#tokenProgress::chunk {{ background-color: {tokens.WARNING}; }}"
_STYLE_RED = f"QProgressBar#tokenProgress::chunk {{ background-color: {tokens.DANGER}; }}"


class _SingleLineLabel(QLabel):
    """Elide the painted line while preserving full text and accessible details."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setToolTip(text)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, event) -> None:
        option = QStyleOption()
        option.initFrom(self)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, painter, self)
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, rect.width())
        self.style().drawItemText(
            painter, rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self.palette(), self.isEnabled(), text, QPalette.ColorRole.WindowText,
        )


class _ChatWorker(QThread):
    finished = pyqtSignal(str, str, float)  # content, reasoning, cache_hit_pct
    error = pyqtSignal(str)
    reasoning_token = pyqtSignal(str)
    content_token = pyqtSignal(str)
    progress = pyqtSignal(str)

    def __init__(
        self,
        session: "FreeChatSession",
        user_text: str,
        cancel_token: "CancelToken",
        parent: QObject | None = None,
        *,
        snapshot_frame: "KlineFrame | None" = None,
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._user_text = user_text
        self._cancel_token = cancel_token
        self._snapshot_frame = snapshot_frame

    def run(self) -> None:
        from pa_agent.util.stream_batcher import StreamBatcher
        batch = StreamBatcher(lambda stage, kind, text:
                             (self.reasoning_token if kind == "reasoning" else self.content_token).emit(text))
        try:
            snapshot_text = None
            if self._snapshot_frame is not None and not self._cancel_token.is_set():
                from pa_agent.ai.prompt_assembler import PromptAssembler

                snapshot_text = PromptAssembler._render_kline_table(self._snapshot_frame)
            reply = self._session.send(
                self._user_text,
                self._cancel_token,
                on_reasoning_token=lambda c: batch.add("chat", "reasoning", c),
                on_content_token=lambda c: batch.add("chat", "content", c),
                on_progress=lambda t: self.progress.emit(t),
                kline_snapshot=snapshot_text,
            )
            batch.flush()
            hit_pct = round(reply.usage.cache_hit_rate * 100, 1) if reply.usage else 0.0
            self.finished.emit(reply.content, reply.reasoning_content or "", hit_pct)
        except Exception as exc:  # noqa: BLE001
            batch.flush()
            logger.error("ChatWorker error: %s", exc, exc_info=True)
            self.error.emit(str(exc))


class AIStreamPanel(QWidget):
    """Live stream viewer: reasoning when present, else streamed answer text."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session: Optional["FreeChatSession"] = None
        self._cancel_token: Optional["CancelToken"] = None
        self._worker: Optional[_ChatWorker] = None
        self._snapshot_provider: Callable[[], KlineFrame | None] | None = None
        self._sending = False
        self._settings: Optional["Settings"] = None
        self._runtime_metadata: dict = {}
        self._history_replay = False

        self._stage: str = ""
        self._reasoning_chars = 0
        self._content_chars = 0
        self._stage_t0 = 0.0
        self._finalized_stages: set[str] = set()
        # Per-stage streamed char counts; text in the pane is never cleared between stages.
        self._stage_chars: dict[str, dict[str, int]] = {}
        # Completed attempts per stage (pre-retry counts preserved).
        self._stage_attempts: dict[str, list[dict[str, int]]] = {}
        self._stage_headers_written: set[str] = set()
        self._content_headers_written: set[str] = set()

        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(5)

        self._phase_label = _SingleLineLabel("等待分析…")
        self._phase_label.setObjectName("stageHeader")
        layout.addWidget(self._phase_label)

        self._mode_label = _SingleLineLabel("")
        self._mode_label.setObjectName("mutedLabel")
        layout.addWidget(self._mode_label)

        rl = QLabel("思考过程 / 撰写回答")
        rl.setStyleSheet(f"color: {tokens.MUTED}; font-weight: 600;")
        output_header = QHBoxLayout()
        output_header.addWidget(rl, stretch=1)
        self._clear_output_btn = QPushButton("清空")
        self._clear_output_btn.setFixedWidth(48)
        self._clear_output_btn.setToolTip("清空上方\u201c思考过程\u201d窗口内容，不影响当前会话")
        self._clear_output_btn.clicked.connect(self.clear_stream_output)
        output_header.addWidget(self._clear_output_btn)
        layout.addLayout(output_header)

        self._reasoning_edit = QPlainTextEdit()
        from pa_agent.gui.stream_text import configure_stream_edit
        configure_stream_edit(self._reasoning_edit)
        self._reasoning_edit.setObjectName("reasoningPane")
        self._reasoning_edit.setReadOnly(True)
        self._reasoning_edit.setMinimumHeight(158)
        self._reasoning_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        layout.addWidget(self._reasoning_edit, stretch=1)

        self._stats_label = _SingleLineLabel("思考 0 字")
        self._stats_label.setObjectName("mutedLabel")
        layout.addWidget(self._stats_label)

        self._disclaimer_label = QLabel("分析仅供参考，不构成投资建议")
        self._disclaimer_label.setObjectName("mutedLabel")
        self._disclaimer_label.setWordWrap(True)
        layout.addWidget(self._disclaimer_label)

        layout.addLayout(self._build_token_bar())
        self._input_area = self._build_input_area()
        layout.addWidget(self._input_area)

        self._apply_stream_font()
        self.set_input_enabled(False)

    @staticmethod
    def _mono_font(point_size: int) -> QFont:
        font = QFont("Cascadia Mono", point_size)
        if not font.exactMatch():
            font = QFont("Consolas", point_size)
        return font

    def _apply_stream_font(self) -> None:
        point_size = 11
        if self._settings is not None:
            point_size = int(getattr(self._settings.general, "stream_pane_font_pt", 11) or 11)
        font = QFont("Segoe UI", point_size)
        # setFont + document().setDefaultFont() ensures the font is applied
        # immediately to both the widget and its text document layout,
        # not just on the next content update.
        self._reasoning_edit.setFont(font)
        self._reasoning_edit.document().setDefaultFont(font)
        self._input_edit.setFont(font)
        text_style = f"font-family: {tokens.UI_FONT}; font-size: {point_size}pt;"
        self._reasoning_edit.setStyleSheet(text_style)
        self._input_edit.setStyleSheet(text_style)

    def _build_token_bar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self._token_heading = QLabel("上下文")
        row.addWidget(self._token_heading)
        self._progress_bar = QProgressBar()
        self._progress_bar.setObjectName("tokenProgress")
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setFixedHeight(14)
        self._progress_bar.setFixedWidth(64)
        row.addWidget(self._progress_bar)
        self._token_label = _SingleLineLabel("—")
        self._token_label.setObjectName("mutedLabel")
        row.addWidget(self._token_label, stretch=1)
        return row

    def _build_input_area(self) -> QWidget:
        box = QWidget()
        box.setObjectName("chatInputArea")
        box.setStyleSheet(
            "QWidget#chatInputArea {"
            f" background: {tokens.PANEL};"
            f" border-top: 1px solid {tokens.BORDER};"
            "}"
        )
        row = QHBoxLayout(box)
        row.setContentsMargins(8, 8, 8, 8)
        row.setSpacing(8)

        self._input_edit = QLineEdit()
        self._input_edit.setObjectName("chatInput")
        self._input_edit.setPlaceholderText("分析完成后可继续追问\u2026")
        self._input_edit.setFixedHeight(36)
        self._input_edit.returnPressed.connect(self._on_send_or_stop)
        row.addWidget(self._input_edit, stretch=1)

        self._send_btn = QPushButton("发送")
        self._send_btn.setObjectName("primaryButton")
        self._send_btn.setMinimumWidth(72)
        self._send_btn.clicked.connect(self._on_send_or_stop)
        self._send_btn.setFixedHeight(36)
        row.addWidget(self._send_btn)
        return box

    def bind_settings(self, settings: Optional["Settings"]) -> None:
        self._settings = settings
        self._runtime_metadata = {}
        self._apply_stream_font()
        self._refresh_mode_label()

    def set_runtime_metadata(self, metadata: dict) -> None:
        if metadata != self._runtime_metadata:
            self._runtime_metadata = dict(metadata)
            self._refresh_mode_label()

    def set_history_replay(self, enabled: bool) -> None:
        """Distinguish display replay timing from the saved analysis duration."""
        self._history_replay = enabled

    def _refresh_mode_label(self) -> None:
        if self._settings is None:
            self._mode_label.setText("")
            return
        p = self._settings.provider
        backend = self._runtime_metadata.get("backend") or getattr(p, "backend", "api")
        if backend != "api":
            names = {"codex": "Codex", "workbuddy": "WorkBuddy", "hermes": "Hermes"}
            model = self._runtime_metadata.get("model") or p.harness_model
            if not model or model == "harness-default":
                model = "正在识别默认模型" if backend == "codex" else "harness 默认模型"
            effort = self._runtime_metadata.get("reasoning_effort")
            suffix = f" · 推理强度 {effort}" if effort else ""
            tier = self._runtime_metadata.get("service_tier")
            if tier:
                suffix += " · " + ("Fast" if tier == "priority" else "标准" if tier == "default" else tier)
            self._mode_label.setText(f"本地 {names.get(backend, backend)} · {model}{suffix}")
            return
        base = (p.base_url or "").lower()
        if "deepseek.com" in base:
            thinking = "enabled" if p.thinking else "disabled"
            self._mode_label.setText(
                f"API: thinking={thinking} · reasoning_effort={p.reasoning_effort} · {p.model}"
            )
        elif "minimax.io" in base or "minimax.com" in base:
            thinking = "adaptive" if p.thinking else "disabled"
            self._mode_label.setText(
                f"MiniMax: thinking={thinking} · {p.model}"
            )
        elif "kkone.vip" in base:
            thinking = "开" if p.thinking else "关"
            self._mode_label.setText(
                f"KKAI: 思考={thinking} · budget≈"
                f"{p.reasoning_effort if p.thinking else '—'} · {p.model} "
                f"(部分线路不回传 reasoning_content)"
            )
        elif "yunwu.ai" in base:
            thinking = "开" if p.thinking else "关"
            self._mode_label.setText(
                f"云雾: 思考={thinking} · effort="
                f"{p.reasoning_effort if p.thinking else '—'} · {p.model}"
            )
        elif "packyapi.com" in base:
            thinking = "开" if p.thinking else "关"
            self._mode_label.setText(
                f"PackyAPI: 思考={thinking} · effort="
                f"{p.reasoning_effort if p.thinking else '—'} · {p.model}"
            )
        else:
            self._mode_label.setText(
                f"API: {p.model} · 思考={('开' if p.thinking else '关')}"
            )

    def _update_stats(self) -> None:
        labels = {"stage1": "阶段一", "stage2": "阶段二", "chat": "追问"}
        parts: list[str] = []
        for sid, label in labels.items():
            # ── completed attempts ──
            prev_attempts = self._stage_attempts.get(sid, [])
            for i, prev in enumerate(prev_attempts):
                attempt_label = label if i == 0 else f"{label}重试"
                parts.append(self._format_attempt_text(attempt_label, prev))
            # ── current attempt ──
            counts = self._stage_chars.get(sid)
            if counts:
                attempt_label = label if not prev_attempts else f"{label}重试"
                parts.append(self._format_attempt_text(attempt_label, counts))
        if parts:
            self._stats_label.setText(" · ".join(parts))
        else:
            self._stats_label.setText("思考 0 字")

    @staticmethod
    def _format_attempt_text(label: str, counts: dict[str, int]) -> str:
        reasoning_n = counts.get("reasoning", 0)
        content_n = counts.get("content", 0)
        cache_hit_pct = counts.get("cache_hit_pct")
        if reasoning_n and content_n:
            text = f"{label} 思考{reasoning_n:,}+回答{content_n:,}字"
        elif reasoning_n:
            text = f"{label} 思考{reasoning_n:,}字"
        elif content_n:
            text = f"{label} 回答{content_n:,}字"
        else:
            text = f"{label}"
        if cache_hit_pct is not None:
            text += f"，缓存命中率{cache_hit_pct:.0f}%"
        return text

    def mark_retry(self, stage: str) -> None:
        """Called when a retry begins: preserve current char counts as a completed
        attempt and reset for the new attempt."""
        current = self._stage_chars.get(stage)
        if current is not None and (current.get("reasoning", 0) or current.get("content", 0)):
            attempts = self._stage_attempts.setdefault(stage, [])
            attempts.append(dict(current))
        self._stage_chars[stage] = {"reasoning": 0, "content": 0}
        self._update_stats()

    def set_stage_cache_hit(self, stage: str, cache_hit_pct: float) -> None:
        """Set the cache hit rate (0–100) for a given stage; refreshes stats label."""
        counts = self._stage_chars.setdefault(stage, {"reasoning": 0, "content": 0})
        counts["cache_hit_pct"] = cache_hit_pct
        self._update_stats()

    def _stream_phase_suffix(self) -> str:
        counts = self._stage_chars.get(self._stage, {})
        reasoning_n = counts.get("reasoning", 0)
        content_n = counts.get("content", 0)
        if reasoning_n > 0 and content_n > 0:
            return "思考中 · 撰写回答中…"
        if reasoning_n > 0:
            return "思考中…"
        if content_n > 0:
            return "撰写回答中…"
        return "等待响应…"

    def _ensure_stage_header(self, stage: str) -> None:
        if stage in self._stage_headers_written:
            return
        self._stage_headers_written.add(stage)
        if stage in ("stage1", "stage2"):
            title = self._stage_title(stage)
        else:
            title = "追问"
        prefix = ""
        if self._reasoning_edit.toPlainText():
            prefix = "\n" + "─" * 48 + "\n"
        self._reasoning_edit.appendPlainText(f"{prefix}【{title}】\n")

    def _ensure_content_header(self, stage: str) -> None:
        if stage in self._content_headers_written:
            return
        self._content_headers_written.add(stage)
        prefix = "\n" + "─" * 48 + "\n" if self._reasoning_edit.toPlainText() else ""
        label = "撰写回答" if stage in ("stage1", "stage2") else "回答"
        self._reasoning_edit.appendPlainText(f"{prefix}【{label}】\n")

    def _append_stream_text_for_stage(self, stage: str, chunk: str, *, kind: str) -> None:
        if not chunk:
            return
        self._ensure_stage_header(stage)
        if kind == "content":
            self._ensure_content_header(stage)
        counts = self._stage_chars.setdefault(stage, {"reasoning": 0, "content": 0})
        key = "reasoning" if kind == "reasoning" else "content"
        counts[key] += len(chunk)
        if stage == self._stage:
            if kind == "reasoning":
                self._reasoning_chars += len(chunk)
            else:
                self._content_chars += len(chunk)
        from pa_agent.gui.stream_text import append_preview
        append_preview(self._reasoning_edit, chunk)
        self._update_stats()
        if stage == self._stage:
            title = self._stage_title(self._stage) if self._stage in ("stage1", "stage2") else "追问"
            self._phase_label.setText(f"{title} — {self._stream_phase_suffix()}")

    def _append_reasoning(self, chunk: str) -> None:
        stage = self._stage or "chat"
        self._append_stream_text_for_stage(stage, chunk, kind="reasoning")

    def _append_user_message(self, text: str) -> None:
        """Append follow-up user text in red in the reasoning pane."""
        from pa_agent.gui.theme.tokens import ACCENT_DANGER

        cursor = self._reasoning_edit.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)

        normal = QTextCharFormat()
        user_fmt = QTextCharFormat()
        user_fmt.setForeground(QColor(ACCENT_DANGER))

        cursor.insertText("\n【用户】\n", normal)
        cursor.insertText(text, user_fmt)
        cursor.insertText("\n", normal)
        self._reasoning_edit.setTextCursor(cursor)
        self._reasoning_edit.ensureCursorVisible()

    @staticmethod
    def _stage_title(stage: str) -> str:
        return "阶段一 · 市场诊断" if stage == "stage1" else "阶段二 · 交易决策"

    def _begin_stage(self, stage: str, title: str) -> None:
        if self._stage and self._stage != stage and self._stage not in self._finalized_stages:
            self.finalize_stage(self._stage)
        self._stage = stage
        self._stage_t0 = time.monotonic()
        self._reasoning_chars = 0
        self._content_chars = 0
        self._stage_attempts.pop(stage, None)  # fresh start, no retries yet
        # Do not pre-write the stage header here: the header is written together
        # with that stage's own text (_ensure_stage_header on first chunk), so a
        # stage that never streams anything cannot leave an empty section, and
        # headers always stay in the order their content arrives.
        self._phase_label.setText(f"{title} — {self._stream_phase_suffix()}")
        self._update_stats()

    def _end_stage(self, title: str, *, stage: str | None = None) -> None:
        elapsed = time.monotonic() - self._stage_t0
        stage_key = stage or self._stage
        counts = self._stage_chars.get(stage_key, {})
        reasoning_n = counts.get("reasoning", 0)
        content_n = counts.get("content", 0)
        if reasoning_n > 0 and content_n > 0:
            detail = f"思考 {reasoning_n:,} 字 · 回答 {content_n:,} 字"
        elif reasoning_n > 0:
            detail = f"思考 {reasoning_n:,} 字"
        elif content_n > 0:
            detail = f"回答 {content_n:,} 字"
        else:
            detail = "无流式文本"
        completion = "回放完成" if self._history_replay else "完成"
        self._phase_label.setText(f"{title} — {completion} ({elapsed:.1f}s) · {detail}")

    def clear(self) -> None:
        self._reasoning_edit.clear()
        self._reasoning_chars = 0
        self._content_chars = 0
        self._stage = ""
        self._finalized_stages.clear()
        self._stage_chars.clear()
        self._stage_attempts.clear()
        self._stage_headers_written.clear()
        self._content_headers_written.clear()
        self._phase_label.setText("等待分析…")
        self._update_stats()
        self._progress_bar.setValue(0)
        self._progress_bar.setFormat("0%")
        self._progress_bar.setStyleSheet(_STYLE_NORMAL)
        self._token_label.setText("—")

    def clear_stream_output(self) -> None:
        """Clear only the visible live output pane and local text counters."""
        self._reasoning_edit.clear()
        self._reasoning_chars = 0
        self._content_chars = 0
        self._stage_chars.clear()
        self._stage_attempts.clear()
        self._stage_headers_written.clear()
        self._content_headers_written.clear()
        self._finalized_stages.clear()
        if self._stage:
            title = self._stage_title(self._stage) if self._stage in ("stage1", "stage2") else "追问"
            self._phase_label.setText(f"{title} — {self._stream_phase_suffix()}")
        else:
            self._phase_label.setText("等待分析…")
        self._update_stats()

    def on_analysis_started(self) -> None:
        self.set_input_enabled(False)
        self._session = None
        self._snapshot_provider = None
        self._cancel_token = None
        self.clear()

    def on_record_saved(self) -> None:
        self.set_input_enabled(True)

    def set_input_enabled(self, enabled: bool) -> None:
        self._input_edit.setEnabled(enabled)
        self._send_btn.setEnabled(enabled)
        self._input_area.setVisible(enabled)

    def set_session(
        self,
        session: "FreeChatSession",
        cancel_token: "CancelToken",
        *,
        snapshot_provider: "Callable[[], KlineFrame | None] | None" = None,
    ) -> None:
        self._session = session
        self._cancel_token = cancel_token
        self._snapshot_provider = snapshot_provider

    def update_token_display(self, data: dict) -> None:
        backend = self._runtime_metadata.get("backend") or getattr(
            getattr(self._settings, "provider", None), "backend", "api")
        if backend != "api":
            self._token_heading.setText("用量")
            capacity = self._runtime_metadata.get("context_window")
            capacity_text = f"单次上下文上限 {capacity:,}" if capacity else "上下文由 agent 管理"
            self._progress_bar.setValue(0)
            self._progress_bar.setFormat("累计用量")
            self._progress_bar.setStyleSheet(_STYLE_NORMAL)
            cached = data.get('total_cached_input', 0)
            reported = data.get('cache_usage_reported')
            cache_text = (f"{cached:,}" if reported is True else
                          f"至少 {cached:,}（部分未报告）" if cached else "未报告")
            self._token_label.setText(
                f"累计输入 {data.get('total_input', 0):,} / "
                f"输出 {data.get('total_output', 0):,} · 缓存 {cache_text} · {capacity_text}")
            self._token_label.setToolTip(
                self._token_label.text() + "\n"
                "用量由本地 agent 返回；缓存字段缺失时显示未报告，明确返回 0 时显示 0。"
                "逐阶段原始计数保存在分析导出中。"
            )
            return
        self._token_heading.setText("上下文")
        context_used = data.get("context_used", 0)
        context_window = data.get("context_window", 1_000_000)
        total_input = data.get("total_input", 0)
        total_output = data.get("total_output", 0)
        total_cached = data.get("total_cached_input", 0)
        pct = (context_used / context_window * 100.0) if context_window > 0 else 0.0
        pct_int = min(100, int(pct))
        self._progress_bar.setValue(pct_int)
        self._progress_bar.setFormat(f"{pct:.1f}%")
        if pct >= _RED_PCT:
            self._progress_bar.setStyleSheet(_STYLE_RED)
        elif pct >= _YELLOW_PCT:
            self._progress_bar.setStyleSheet(_STYLE_YELLOW)
        else:
            self._progress_bar.setStyleSheet(_STYLE_NORMAL)

        cache_hit_pct = (total_cached / total_input * 100.0) if total_input > 0 else 0.0
        if total_cached > 0:
            cache_str = f" · 缓存 {total_cached:,} ({cache_hit_pct:.0f}%)"
        else:
            cache_str = ""

        self._token_label.setText(
            f"{context_used:,} / {context_window:,} · "
            f"in {total_input:,} / out {total_output:,}{cache_str}"
        )
        self._token_label.setToolTip(
            f"上下文：{context_used:,} / {context_window:,}\n"
            f"输入 token：{total_input:,}\n"
            f"  缓存命中：{total_cached:,}（{cache_hit_pct:.1f}%）\n"
            f"  未命中：{total_input - total_cached:,}\n"
            f"输出 token：{total_output:,}\n"
            "DeepSeek KV Cache 命中的 token 按 10% 价格计费。"
        )

    def on_stage_prompt_ready(self, stage: str, system: str, user: str) -> None:
        del system, user
        self._begin_stage(stage, self._stage_title(stage))

    def on_analysis_progress(self, text: str) -> None:
        """Sync phase header with orchestrator progress events."""
        if text == "阶段二分析中…":
            self._begin_stage("stage2", self._stage_title("stage2"))
        elif text in ("阶段一完成", "阶段一失败"):
            self.finalize_stage("stage1")
        elif text in ("阶段二完成", "阶段二失败"):
            self.finalize_stage("stage2")
        elif text == "已取消" and self._stage:
            self.finalize_stage(self._stage)

    def on_reasoning_token(self, stage: str, chunk: str) -> None:
        self._append_stream_text_for_stage(stage, chunk, kind="reasoning")

    def on_content_token(self, stage: str, chunk: str) -> None:
        """Stream assistant content (JSON / 撰写回答) into the same pane as reasoning."""
        if not chunk:
            return
        self._append_stream_text_for_stage(stage, chunk, kind="content")

    def finalize_stage(self, stage: str) -> None:
        if stage in self._finalized_stages:
            return
        self._finalized_stages.add(stage)
        self._end_stage(self._stage_title(stage), stage=stage)

    def show_stage_result(self, stage: str, content: str, reasoning: str) -> None:
        stage_id = "stage1" if "一" in stage else "stage2"
        counts = self._stage_chars.get(stage_id, {})
        if reasoning and counts.get("reasoning", 0) == 0:
            self._append_stream_text_for_stage(stage_id, reasoning, kind="reasoning")
        if content and counts.get("content", 0) == 0:
            self._append_stream_text_for_stage(stage_id, content, kind="content")
        if stage_id not in self._finalized_stages:
            self.finalize_stage(stage_id)

    def _on_send_or_stop(self) -> None:
        if self._sending:
            if self._cancel_token is not None:
                self._cancel_token.set()
        else:
            self._on_send()

    def _on_send(self) -> None:
        if self._session is None:
            return
        text = self._input_edit.text().strip()
        if not text:
            return
        # Read the refresh-loop cache and freeze the chart on its owning thread.
        # The immutable frame is formatted in _ChatWorker, away from the GUI.
        try:
            snapshot_frame = self._snapshot_provider() if self._snapshot_provider else None
        except Exception as exc:  # noqa: BLE001
            logger.exception("Followup snapshot preparation failed")
            self._phase_label.setText(f"追问快照准备失败：{exc}")
            return
        from pa_agent.util.threading import CancelToken

        self._cancel_token = CancelToken()
        self._input_edit.clear()

        self._begin_stage("chat", "追问")
        self._append_user_message(text)
        self._phase_label.setText("追问 — 生成中…")

        self._sending = True
        self._send_btn.setText("停止")
        self._send_btn.setObjectName("dangerButton")
        self._send_btn.style().unpolish(self._send_btn)
        self._send_btn.style().polish(self._send_btn)
        self._input_edit.setEnabled(False)

        self._worker = _ChatWorker(
            self._session, text, self._cancel_token, parent=self,
            snapshot_frame=snapshot_frame,
        )
        self._worker.reasoning_token.connect(self._append_reasoning)
        self._worker.content_token.connect(
            lambda chunk: self._append_stream_text_for_stage("chat", chunk, kind="content")
        )
        self._worker.progress.connect(self._on_chat_progress)
        self._worker.finished.connect(self._on_reply_done)
        self._worker.error.connect(self._on_reply_error)
        QThread.finished.__get__(self._worker).connect(self._on_worker_done)
        QThread.finished.__get__(self._worker).connect(self._worker.deleteLater)
        self._worker.start()

    def _on_reply_done(self, content: str, reasoning: str, cache_hit_pct: float) -> None:
        if reasoning and self._reasoning_chars == 0:
            self._append_reasoning(reasoning)
        chat_counts = self._stage_chars.get("chat", {})
        if content and chat_counts.get("content", 0) == 0:
            self._append_stream_text_for_stage("chat", content, kind="content")
        self._end_stage("追问", stage="chat")
        # Show per-call cache hit rate on the stats label
        if cache_hit_pct > 0:
            self.set_stage_cache_hit("chat", cache_hit_pct)
        if self._session is not None:
            ledger = getattr(self._session, "_ledger", None)
            if ledger is not None and hasattr(ledger, "breakdown"):
                bd = ledger.breakdown()
                if bd:
                    self.update_token_display(bd)

    def _on_reply_error(self, msg: str) -> None:
        self._append_reasoning(f"\n[错误] {msg}\n")
        self._end_stage("追问（失败）")

    def _on_chat_progress(self, text: str) -> None:
        """Show the latest progress line on the phase label while a spare channel works.

        Wording stays neutral (see the "备用通道" convention); the raw upstream
        reason is only ever logged.
        """
        lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
        if not lines:
            return
        latest = lines[-1].replace("[提示]", "").strip()
        if latest:
            self._phase_label.setText(f"追问 — {latest}")

    def _on_worker_done(self) -> None:
        self._sending = False
        self._send_btn.setText("发送")
        self._send_btn.setObjectName("primaryButton")
        self._send_btn.style().unpolish(self._send_btn)
        self._send_btn.style().polish(self._send_btn)
        self._input_edit.setEnabled(True)
        self._worker = None
