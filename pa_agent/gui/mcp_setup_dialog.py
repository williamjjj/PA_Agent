"""Paste-first MCP onboarding using the application's configured AI connection."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from pa_agent.config.settings import provider_api_key_configured
from pa_agent.data.mcp_client import origin
from pa_agent.data.mcp_setup import compile_mcp_profile, prepare_mcp_profiles


class MCPSetupDialog(QDialog):
    def __init__(self, settings, profile=None, initial_text="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("连接 MCP 服务")
        self.resize(760, 690)
        self.profile = None
        self._existing = profile
        self._settings = settings
        self._worker = None
        self._proposals = []
        root = QVBoxLayout(self)
        note = QLabel(
            "粘贴服务商提供的 MCP 配置、安装说明或文档链接。AI 识别连接方式后，读取服务的全部工具与资源。"
        )
        note.setWordWrap(True)
        root.addWidget(note)
        self._input = QPlainTextEdit()
        self._input.setPlaceholderText(
            "例如：https://mxapi.eastmoney.com/mxds/doc/mcp-install.md\n或粘贴包含 mcpServers 的 JSON 配置"
        )
        if profile and not initial_text:
            initial_text = json.dumps(
                {
                    "mcpServers": {
                        profile.name: {
                            "url": profile.url,
                            "type": "sse" if profile.transport == "mcp_sse" else "http",
                            "headers": {key: "__SAVED_SECRET__" for key in profile.headers},
                            "env_http_headers": profile.env_headers,
                        }
                    }
                },
                ensure_ascii=False,
                indent=2,
            )
        self._input.setPlainText(initial_text)
        root.addWidget(self._input, 1)
        self._prepare_button = QPushButton("识别接入说明")
        self._prepare_button.clicked.connect(self._prepare)
        root.addWidget(self._prepare_button)
        self._server = QComboBox()
        self._server.currentIndexChanged.connect(self._show_proposal)
        root.addWidget(self._server)
        self._credential = QLineEdit()
        self._credential.setEchoMode(QLineEdit.EchoMode.Password)
        self._credential.setPlaceholderText("服务授权 Key / Token（已有配置可留空，仅在本机使用）")
        root.addWidget(self._credential)
        self._connect_button = QPushButton("连接服务并配置全部能力")
        self._connect_button.clicked.connect(self._connect)
        self._connect_button.setEnabled(False)
        root.addWidget(self._connect_button)
        self._preview = QPlainTextEdit()
        self._preview.setReadOnly(True)
        root.addWidget(self._preview, 1)
        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self._buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存连接")
        self._buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self._buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        root.addWidget(self._buttons)
        self._input.textChanged.connect(self._input_changed)
        self._credential.textChanged.connect(self._credentials_changed)
        if not provider_api_key_configured(settings):
            self._prepare_button.setEnabled(False)
            self._preview.setPlainText("请先在 AI 设置中配置并测试可用连接，再添加 MCP 服务。")

    def _credentials_changed(self):
        self.profile = None
        self._buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)

    def _input_changed(self):
        self._credentials_changed()
        self._proposals = []
        self._server.clear()
        self._connect_button.setEnabled(False)

    def _start(self, action, completed):
        from pa_agent.gui.data_sources_dialog import ConnectionWorker

        if self._worker:
            return
        self._buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
        for widget in (
            self._input,
            self._credential,
            self._server,
            self._prepare_button,
            self._connect_button,
        ):
            widget.setEnabled(False)
        self._preview.setPlainText("正在识别或连接服务，请稍候…")
        worker = self._worker = ConnectionWorker(action, self)
        worker.completed.connect(completed)
        worker.failed.connect(self._preview.setPlainText)
        worker.finished.connect(self._finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _finished(self):
        self._worker = None
        for widget in (self._input, self._credential, self._server, self._prepare_button):
            widget.setEnabled(True)
        self._connect_button.setEnabled(bool(self._proposals))

    def _prepare(self):
        self.profile = None
        self._proposals = []
        text = self._input.toPlainText()
        self._start(lambda: prepare_mcp_profiles(text, self._settings.provider), self._prepared)

    def _prepared(self, proposals):
        self._proposals = proposals
        self._server.blockSignals(True)
        self._server.clear()
        self._server.addItems([p.name for p in proposals])
        self._server.blockSignals(False)
        self._show_proposal()

    def _show_proposal(self):
        index = self._server.currentIndex()
        if index < 0 or index >= len(self._proposals):
            return
        profile = self._proposals[index]
        self.profile = None
        self._buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
        self._preview.setPlainText(
            f"服务：{profile.name}\n域名：{urlsplit(profile.url).hostname or '本地程序'}\n"
            "点击连接后验证授权、读取工具与资源，并由当前 AI 配置查询用途。"
        )

    def _connect(self):
        index = self._server.currentIndex()
        if index < 0:
            return
        profile = self._proposals[index].model_copy(deep=True)
        if self._existing and profile.url and origin(profile.url) == origin(self._existing.url):
            profile.id = self._existing.id
            profile.enabled = self._existing.enabled
            for key, value in profile.headers.items():
                if value == "__SAVED_SECRET__":
                    profile.headers[key] = self._existing.headers.get(key, "")
        credential = self._credential.text().strip()
        if credential:
            placeholders = [
                key
                for key, value in profile.headers.items()
                if "<" in value or "${" in value or value == "__SAVED_SECRET__"
            ]
            header = (
                placeholders[0]
                if len(placeholders) == 1
                else (
                    "em_api_key"
                    if urlsplit(profile.url).hostname == "mxapi.eastmoney.com"
                    else "Authorization"
                )
            )
            profile.headers[header] = (
                credential
                if header.lower() != "authorization" or credential.lower().startswith("bearer ")
                else "Bearer " + credential
            )
            profile.env_headers.pop(header, None)
        self._start(lambda: compile_mcp_profile(profile, self._settings.provider), self._connected)

    def _connected(self, profile):
        self.profile = profile
        catalog = profile.mcp_catalog
        tools = catalog.get("tools", [])
        resources = catalog.get("resources", [])
        templates = catalog.get("resourceTemplates", [])
        labels = {
            "information": "相关新闻",
            "market": "K线行情",
            "quote": "即时报价",
            "calendar": "财经日历",
        }
        lines = [
            f"已连接：{profile.name}",
            f"已读取全部目录：{len(tools)} 个工具、{len(resources)} 个资源、{len(templates)} 个资源模板。",
            "已配置用途：" + "、".join(labels.get(key, key) for key in profile.mcp_recipes),
            "",
            "可用工具：",
        ]
        lines.extend("• " + tool["name"] for tool in tools)
        market = profile.mcp_recipes.get("market", {})
        if market:
            limits = "、".join(market.get("timeframe_map", {}))
            if market.get("max_bars"):
                limits += f"；每次最多请求 {market['max_bars']} 根，按实际返回展示"
            if market.get("history_window_hours"):
                limits += f"；历史截止时间限最近 {market['history_window_hours']} 小时，实时读取最新数据"
            lines.insert(3, "K 线范围：" + limits)
        if resources:
            lines.append("\n可用资源：")
            lines.extend("• " + item.get("name", item.get("uri", "")) for item in resources)
        self._preview.setPlainText("\n".join(lines))
        self._buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(True)

    def reject(self):
        if not self._worker:
            super().reject()

    def closeEvent(self, event):
        if self._worker:
            event.ignore()
        else:
            super().closeEvent(event)
