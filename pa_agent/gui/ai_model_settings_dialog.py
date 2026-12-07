"""Native settings for documented API and local CLI integrations."""
from __future__ import annotations

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)
from pa_agent.ai.provider_catalog import PRESETS, PRESET_BY_ID, capabilities, infer_provider
from pa_agent.config.paths import SETTINGS_JSON_PATH
from pa_agent.config.settings import Settings, save_settings


class AIModelSettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("AI 模型与连接")
        self.setMinimumSize(620, 580)
        self.resize(720, 720)
        self._settings = settings
        self._harness_profiles = {k: dict(v) for k, v in settings.provider.harness_profiles.items()}
        self._api_profiles = {k: dict(v) for k, v in settings.provider.api_profiles.items()}
        self._previous_backend = None
        self._previous_provider = None
        self._loading = True
        self._setup_ui()
        self._load_values()
        self._loading = False
        self._refresh_backend()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 8, 0)
        self._backend_combo = QComboBox()
        for title, value in (("API 接口", "api"), ("本地 Codex", "codex"),
                             ("本地 WorkBuddy / CodeBuddy CLI", "workbuddy"),
                             ("本地 Hermes", "hermes"), ("本地 DeepSeek Harness（DSH）", "dsh"),
                             ("本地 TRAE CLI 2.0", "trae")):
            self._backend_combo.addItem(title, value)
        top = QFormLayout()
        top.addRow("分析方式", self._backend_combo)
        layout.addLayout(top)
        self._api_group = QGroupBox("API 连接")
        form = QFormLayout(self._api_group)
        form.setVerticalSpacing(12)
        self._provider_combo = QComboBox()
        for preset in PRESETS:
            self._provider_combo.addItem(preset.label, preset.id)
        form.addRow("服务商", self._provider_combo)
        self._model_edit = QLineEdit()
        form.addRow("模型 ID", self._model_edit)
        self._base_url_edit = QLineEdit()
        form.addRow("API 地址", self._base_url_edit)
        key_row = QHBoxLayout()
        self._api_key_edit = QLineEdit()
        self._api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._api_key_edit.setPlaceholderText("填写当前服务商的 API Key")
        key_row.addWidget(self._api_key_edit)
        self._show_key_btn = QPushButton("显示")
        self._show_key_btn.setCheckable(True)
        self._show_key_btn.toggled.connect(self._toggle_api_key_visibility)
        key_row.addWidget(self._show_key_btn)
        form.addRow("API Key", key_row)
        self._glm_key_label = QLabel("GLM 备用 Key")
        self._glm_key_edit = QLineEdit()
        self._glm_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(self._glm_key_label, self._glm_key_edit)
        self._thinking_check = QCheckBox("启用思考")
        form.addRow("思考模式", self._thinking_check)
        self._reasoning_effort_combo = QComboBox()
        form.addRow("推理深度", self._reasoning_effort_combo)
        self._api_speed = QComboBox()
        for label, value in (("服务默认", "follow"), ("标准", "standard"),
                             ("Fast / Priority（优先处理）", "priority"), ("Flex（较慢、较低成本）", "flex")):
            self._api_speed.addItem(label, value)
        form.addRow("速度档位", self._api_speed)
        self._capability_note = QLabel()
        self._capability_note.setWordWrap(True)
        form.addRow(self._capability_note)
        self._docs_button = QPushButton("查看官方接口文档")
        self._docs_button.clicked.connect(self._open_documentation)
        form.addRow(self._docs_button)
        layout.addWidget(self._api_group)
        self._harness_group = QGroupBox("本地 Agent")
        harness = QFormLayout(self._harness_group)
        harness.setVerticalSpacing(12)
        self._harness_path = QLineEdit()
        self._harness_path.setPlaceholderText("自动查找；也可指定实际 exe / js 入口")
        row = QHBoxLayout()
        row.addWidget(self._harness_path)
        browse = QPushButton("选择文件")
        browse.clicked.connect(self._browse_harness)
        row.addWidget(browse)
        harness.addRow("程序", row)
        self._harness_model = QLineEdit()
        self._harness_model.setPlaceholderText("留空跟随 Agent 自己的模型设置")
        harness.addRow("模型", self._harness_model)
        self._harness_effort = QComboBox()
        for value in ("follow", "minimal", "low", "medium", "high", "xhigh", "max"):
            self._harness_effort.addItem("跟随 Agent 设置" if value == "follow" else value, value)
        harness.addRow("推理深度", self._harness_effort)
        self._codex_speed = QComboBox()
        for label, value in (("跟随 Agent 设置", "follow"), ("标准", "standard"), ("Fast（消耗更多额度）", "fast")):
            self._codex_speed.addItem(label, value)
        harness.addRow("速度档位", self._codex_speed)
        self._harness_config_dir = QLineEdit()
        self._harness_config_dir.setPlaceholderText("WorkBuddy / CodeBuddy 配置目录；通常留空")
        harness.addRow("配置目录", self._harness_config_dir)
        self._harness_status = QLabel()
        self._harness_status.setWordWrap(True)
        harness.addRow(self._harness_status)
        layout.addWidget(self._harness_group)
        budget_group = QGroupBox("上下文预算")
        budget = QFormLayout(budget_group)
        self._context_spin = QSpinBox()
        self._context_spin.setRange(1_024, 10_000_000)
        self._context_spin.setSingleStep(16_000)
        self._context_spin.setGroupSeparatorShown(True)
        self._context_spin.setSuffix(" token")
        budget.addRow("请求输入预算", self._context_spin)
        self._context_note = QLabel()
        self._context_note.setWordWrap(True)
        budget.addRow(self._context_note)
        layout.addWidget(budget_group)
        layout.addStretch()
        scroll.setWidget(container)
        root.addWidget(scroll)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self._save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self._save_button.setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._backend_combo.currentIndexChanged.connect(self._backend_selected)
        self._provider_combo.currentIndexChanged.connect(self._provider_selected)
        self._model_edit.textChanged.connect(self._refresh_capabilities)
        self._base_url_edit.textChanged.connect(self._refresh_glm_key_row)
        self._harness_path.textChanged.connect(self._refresh_backend)
        self._thinking_check.toggled.connect(self._refresh_capabilities)

    def _load_values(self) -> None:
        p = self._settings.provider
        selected = infer_provider(p.base_url) if p.provider_id == "auto" else p.provider_id
        if selected not in PRESET_BY_ID:
            selected = "custom"
        self._provider_combo.setCurrentIndex(self._provider_combo.findData(selected))
        self._previous_provider = selected
        self._backend_combo.setCurrentIndex(self._backend_combo.findData(p.backend))
        self._previous_backend = p.backend
        self._model_edit.setText(p.model)
        self._base_url_edit.setText(p.base_url)
        self._api_key_edit.setText(p.api_key)
        self._glm_key_edit.setText(p.backup_glm_api_key)
        self._thinking_check.setChecked(p.thinking)
        self._api_speed.setCurrentIndex(self._api_speed.findData(p.api_speed))
        self._context_spin.setValue(p.context_window)
        self._harness_path.setText(p.harness_executable)
        self._harness_model.setText(p.harness_model)
        self._harness_config_dir.setText(p.harness_config_dir)
        self._codex_speed.setCurrentIndex(self._codex_speed.findData(p.codex_speed))
        self._harness_effort.setCurrentIndex(max(0, self._harness_effort.findData(p.harness_reasoning_effort)))
        self._refresh_capabilities()
        index = self._reasoning_effort_combo.findText(p.reasoning_effort)
        if index >= 0:
            self._reasoning_effort_combo.setCurrentIndex(index)

    def _remember_api(self) -> None:
        if self._previous_provider:
            self._api_profiles[self._previous_provider] = {
                "model": self._model_edit.text().strip(), "base_url": self._base_url_edit.text().strip(),
                "api_key": self._api_key_edit.text().strip(), "thinking": str(self._thinking_check.isChecked()),
                "reasoning_effort": self._reasoning_effort_combo.currentText(),
                "api_speed": self._api_speed.currentData(), "context_window": str(self._context_spin.value()),
            }

    def _provider_selected(self) -> None:
        if self._loading:
            return
        self._remember_api()
        selected = self._provider_combo.currentData()
        self._previous_provider = selected
        preset = PRESET_BY_ID[selected]
        profile = self._api_profiles.get(selected, {})
        self._model_edit.setText(profile.get("model", preset.model))
        self._base_url_edit.setText(profile.get("base_url", preset.base_url))
        self._api_key_edit.setText(profile.get("api_key", ""))
        self._thinking_check.setChecked(profile.get("thinking", "True") == "True")
        self._api_speed.setCurrentIndex(max(0, self._api_speed.findData(profile.get("api_speed", "follow"))))
        self._context_spin.setValue(int(profile.get("context_window", preset.input_budget)))
        self._refresh_capabilities()
        index = self._reasoning_effort_combo.findText(profile.get("reasoning_effort", "low"))
        if index >= 0:
            self._reasoning_effort_combo.setCurrentIndex(index)

    def _remember_harness(self) -> None:
        if self._previous_backend and self._previous_backend not in {"api", "trae_unavailable"}:
            self._harness_profiles[self._previous_backend] = {
                "executable": self._harness_path.text().strip(), "model": self._harness_model.text().strip(),
                "config_dir": self._harness_config_dir.text().strip(),
                "reasoning_effort": self._harness_effort.currentData(), "speed": self._codex_speed.currentData(),
                "context_window": str(self._context_spin.value()),
            }

    def _backend_selected(self) -> None:
        if self._loading:
            return
        if self._previous_backend == "api":
            self._remember_api()
        self._remember_harness()
        backend = self._backend_combo.currentData()
        self._previous_backend = backend
        if backend != "api":
            profile = self._harness_profiles.get(backend, {})
            self._harness_path.setText(profile.get("executable", ""))
            self._harness_model.setText(profile.get("model", ""))
            self._harness_config_dir.setText(profile.get("config_dir", ""))
            self._harness_effort.setCurrentIndex(max(0, self._harness_effort.findData(profile.get("reasoning_effort", "follow"))))
            self._codex_speed.setCurrentIndex(max(0, self._codex_speed.findData(profile.get("speed", "follow"))))
            self._context_spin.setValue(int(profile.get("context_window", 2_000_000)))
        else:
            profile = self._api_profiles.get(self._previous_provider, {})
            self._context_spin.setValue(int(profile.get("context_window", self._settings.provider.context_window)))
        self._refresh_backend()

    def _refresh_capabilities(self) -> None:
        provider = self._provider_combo.currentData()
        cap = capabilities(provider, self._model_edit.text().strip())
        previous = self._reasoning_effort_combo.currentText()
        self._reasoning_effort_combo.clear()
        self._reasoning_effort_combo.addItems(list(cap.efforts) or ["服务默认"])
        index = self._reasoning_effort_combo.findText(previous)
        if index >= 0:
            self._reasoning_effort_combo.setCurrentIndex(index)
        self._thinking_check.setEnabled(cap.toggle)
        if cap.always_thinking:
            self._thinking_check.blockSignals(True)
            self._thinking_check.setChecked(True)
            self._thinking_check.blockSignals(False)
        self._reasoning_effort_combo.setEnabled(bool(cap.efforts) and (cap.always_thinking or self._thinking_check.isChecked()))
        self._api_speed.setEnabled(cap.speed)
        for index in range(self._api_speed.count()):
            self._api_speed.model().item(index).setEnabled(self._api_speed.itemData(index) in cap.api_speeds)
        if self._api_speed.currentData() not in cap.api_speeds:
            self._api_speed.setCurrentIndex(self._api_speed.findData("follow"))
        self._api_speed.setToolTip("当前接入使用服务默认速度。" if not cap.speed else "发送 service_tier；Priority 与 Flex 的计费不同。")
        self._capability_note.setText(cap.note)
        self._docs_button.setEnabled(bool(PRESET_BY_ID[provider].documentation))
        self._refresh_context_note()

    def _refresh_context_note(self) -> None:
        from pa_agent.ai.provider_catalog import model_context_limit, model_input_limit
        limit = model_context_limit(self._provider_combo.currentData(), self._model_edit.text()) if self._backend_combo.currentData() == "api" else None
        capacity = f"官方模型总上下文上限：{limit:,} token（输入与输出共用）。" if limit else "模型上限：按所选模型或本地 Agent 的实际配置。"
        input_limit = model_input_limit(self._provider_combo.currentData(), self._model_edit.text()) if self._backend_combo.currentData() == "api" else None
        if input_limit:
            capacity += f"\n官方输入上限：{input_limit:,} token；最大输出：128,000 token。"
        self._context_note.setText(capacity + "\n此处限制每次请求的输入估算量，超限会提示；请为输出和思考留出余量。不会自动删减行情，也不会扩大服务端容量。")

    def _refresh_backend(self) -> None:
        if self._loading:
            return
        from pa_agent.ai.local_harness import discover_harness
        backend = self._backend_combo.currentData()
        local = backend != "api"
        self._api_group.setVisible(not local)
        self._harness_group.setVisible(local)
        unavailable = backend == "trae_unavailable"
        self._save_button.setEnabled(not unavailable)
        self._harness_path.setEnabled(not unavailable)
        self._harness_model.setEnabled(backend not in {"dsh", "trae_unavailable"})
        self._harness_effort.setEnabled(backend in {"codex", "workbuddy", "hermes"})
        self._codex_speed.setEnabled(backend == "codex")
        self._harness_config_dir.setEnabled(backend == "workbuddy")
        if local:
            path = discover_harness(backend, self._harness_path.text().strip())
            self._harness_status.setToolTip(str(path) if path else "")
            if unavailable:
                text = "尚未核验到 TRAE 可用于自动分析的官方 headless 接口。已安装桌面版可继续独立使用；此入口暂不可保存。"
            else:
                text = "已找到 CLI；本轮未调用模型验证登录。" if path else "尚未找到 CLI。可保存配置，安装后再用于分析。"
                if backend == "dsh":
                    text += "\nDSH headless 使用自己的环境变量 / .env 凭据与配置；GUI 登录默认不供 headless 使用。模型、推理深度与速度在 DSH 中配置。"
                elif backend == "codex":
                    text += "\n模型留空沿用 Codex 配置。推理档位与 Fast 的可用性由实际模型和账户决定。"
                elif backend == "trae":
                    text += "\n使用 TRAE CLI 2.0 自己的登录；桌面版安装不含此接口。推理与速度沿用 CLI 设置，Max 上下文模式请在 CLI 的 /model 中选择。"
                else:
                    text += "\n使用该 Agent 的已有登录。推理深度通过已核验 CLI 参数传入；速度沿用 Agent 设置。"
            self._harness_status.setText(text)
        self._refresh_glm_key_row()
        self._refresh_context_note()

    def _refresh_glm_key_row(self) -> None:
        from pa_agent.ai.glm_backup import is_sensenova_base
        visible = self._backend_combo.currentData() == "api" and is_sensenova_base(self._base_url_edit.text().strip())
        self._glm_key_label.setVisible(visible)
        self._glm_key_edit.setVisible(visible)

    def _on_save(self) -> None:
        backend = self._backend_combo.currentData()
        if backend == "trae_unavailable":
            return
        p = self._settings.provider
        if backend == "api":
            error = self._validate_provider_fields(self._model_edit.text().strip(), self._base_url_edit.text().strip())
            if error:
                QMessageBox.warning(self, "连接设置", error)
                return
            p.provider_id = self._provider_combo.currentData()
            p.model = self._model_edit.text().strip()
            p.base_url = self._base_url_edit.text().strip()
            p.api_key = self._api_key_edit.text().strip()
            p.thinking = self._thinking_check.isChecked()
            effort = self._reasoning_effort_combo.currentText()
            if effort in {"none", "minimal", "low", "medium", "high", "xhigh", "max"}:
                p.reasoning_effort = effort
            p.api_speed = self._api_speed.currentData() if self._api_speed.isEnabled() else "follow"
            self._remember_api()
            p.api_profiles = self._api_profiles
            p.backup_glm_api_key = self._glm_key_edit.text().strip()
            self._apply_glm_backup_key(p)
        else:
            self._remember_harness()
            p.harness_executable = self._harness_path.text().strip()
            p.harness_model = self._harness_model.text().strip() if backend != "dsh" else ""
            p.harness_config_dir = self._harness_config_dir.text().strip()
            p.harness_reasoning_effort = self._harness_effort.currentData() if backend in {"codex", "workbuddy", "hermes"} else "follow"
            p.codex_speed = self._codex_speed.currentData() if backend == "codex" else "follow"
        p.backend = backend
        p.context_window = self._context_spin.value()
        p.harness_profiles = self._harness_profiles
        save_settings(self._settings, SETTINGS_JSON_PATH)
        self.accept()

    def _apply_glm_backup_key(self, p) -> None:
        from pa_agent.ai.glm_backup import GLM_BASE_URL, GLM_MODEL, ensure_glm_fallback
        if p.backup_glm_api_key:
            ensure_glm_fallback(p)
        else:
            p.fallbacks = [fb for fb in p.fallbacks if not (fb.model == GLM_MODEL and fb.base_url == GLM_BASE_URL)]

    @staticmethod
    def _validate_provider_fields(model: str, base_url: str) -> str | None:
        from urllib.parse import urlparse
        if not model or model.startswith(("http://", "https://")):
            return "请填写模型 ID，例如 deepseek-flash；API 地址填写在下一行。"
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return "请填写有效的 HTTP(S) API 地址。"
        return None

    def focus_api_key_field(self) -> None:
        self._api_key_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        self._api_key_edit.selectAll()

    def _toggle_api_key_visibility(self, checked: bool) -> None:
        self._api_key_edit.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password)
        self._show_key_btn.setText("隐藏" if checked else "显示")

    def _browse_harness(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择本地 Agent 的实际 CLI 入口")
        if path:
            self._harness_path.setText(path)

    def _open_documentation(self) -> None:
        url = PRESET_BY_ID[self._provider_combo.currentData()].documentation
        if url:
            QDesktopServices.openUrl(QUrl(url))
