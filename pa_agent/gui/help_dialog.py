"""Searchable offline documentation, independent of market and model workers."""
from __future__ import annotations

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import (
    QColor, QDesktopServices, QFont, QKeySequence, QShortcut,
    QTextBlockFormat, QTextCharFormat, QTextCursor,
)
from PyQt6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QSplitter, QTextBrowser, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from pa_agent import __version__
from pa_agent.config.paths import DATA_ROOT, LOGS_DIR
from pa_agent.gui.help_topics import TOPICS
from pa_agent.gui.theme import tokens


class HelpDialog(QDialog):
    """Keep the workbench available while the user reads or searches help."""

    def __init__(self, parent=None, initial_topic="quickstart"):
        super().__init__(parent)
        self.setWindowTitle("PA Agent 帮助")
        self.setModal(False)
        self.setMinimumSize(680, 460)
        self.resize(1040, 730)
        screen = self.screen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(min(1040, max(680, available.width() - 40)),
                        min(730, max(460, available.height() - 60)))
        self._topics = {topic["id"]: topic for topic in TOPICS}
        self._search_text = {
            topic["id"]: " ".join((topic["title"], topic["category"],
                                   topic["keywords"], topic["body"])).casefold()
            for topic in TOPICS
        }
        self._current_topic = None
        self._font_size = 15
        self._items = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 12)
        root.setSpacing(12)
        heading = QHBoxLayout()
        title = QLabel("帮助")
        title.setStyleSheet("font-size: 22px; font-weight: 600;")
        heading.addWidget(title)
        heading.addStretch()
        version = QLabel(f"PA Agent {__version__} · 离线使用指南")
        version.setObjectName("mutedLabel")
        heading.addWidget(version)
        root.addLayout(heading)

        search_row = QHBoxLayout()
        search_label = QLabel("搜索帮助")
        self._search = QLineEdit()
        self._search.setPlaceholderText("搜索操作或问题，例如 Codex、3000、多周期、导出")
        self._search.setClearButtonEnabled(True)
        self._search.setAccessibleName("搜索帮助全文")
        search_label.setBuddy(self._search)
        search_row.addWidget(search_label)
        search_row.addWidget(self._search, 1)
        self._count = QLabel()
        self._count.setObjectName("mutedLabel")
        search_row.addWidget(self._count)
        root.addLayout(search_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        self._tree = QTreeWidget()
        self._tree.setHeaderHidden(True)
        self._tree.setMinimumWidth(170)
        self._tree.setMaximumWidth(310)
        self._tree.setIndentation(12)
        self._tree.setAccessibleName("帮助主题目录")
        splitter.addWidget(self._tree)

        reading = QWidget()
        reading_layout = QVBoxLayout(reading)
        reading_layout.setContentsMargins(4, 0, 0, 0)
        reading_layout.setSpacing(8)
        tools = QHBoxLayout()
        self._category = QLabel()
        self._category.setObjectName("mutedLabel")
        self._category.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        tools.addWidget(self._category, 1)
        self._smaller = QPushButton("缩小文字")
        self._larger = QPushButton("放大文字")
        self._copy = QPushButton("复制本节")
        self._smaller.clicked.connect(lambda: self._change_font(-1))
        self._larger.clicked.connect(lambda: self._change_font(1))
        self._copy.clicked.connect(self._copy_topic)
        for button in (self._smaller, self._larger, self._copy):
            tools.addWidget(button)
        reading_layout.addLayout(tools)
        self._reader = QTextBrowser()
        self._reader.setAccessibleName("帮助正文")
        self._reader.setOpenLinks(False)
        self._reader.setOpenExternalLinks(False)
        self._reader.anchorClicked.connect(self._open_link)
        self._reader.document().setDocumentMargin(20)
        self._reader.setStyleSheet(
            f"QTextBrowser {{ background: {tokens.CANVAS}; color: {tokens.TEXT}; "
            f"border: 1px solid {tokens.BORDER}; border-radius: 4px; }}"
        )
        reading_layout.addWidget(self._reader, 1)
        splitter.addWidget(reading)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([235, 765])
        root.addWidget(splitter, 1)

        footer = QHBoxLayout()
        data_button = QPushButton("打开数据目录")
        data_button.setToolTip(str(DATA_ROOT))
        data_button.clicked.connect(lambda: self._open_directory(DATA_ROOT))
        logs_button = QPushButton("打开日志目录")
        logs_button.setToolTip(str(LOGS_DIR))
        logs_button.clicked.connect(lambda: self._open_directory(LOGS_DIR))
        footer.addWidget(data_button)
        footer.addWidget(logs_button)
        self._status = QLabel()
        self._status.setObjectName("mutedLabel")
        self._status.setWordWrap(True)
        self._status.setMinimumWidth(0)
        footer.addWidget(self._status, 1)
        close_button = QPushButton("关闭")
        close_button.clicked.connect(self.close)
        footer.addWidget(close_button)
        root.addLayout(footer)

        self._search.textChanged.connect(self._filter_topics)
        self._tree.currentItemChanged.connect(self._on_topic_changed)
        self._find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self._find_shortcut.activated.connect(self._focus_search)
        self._filter_topics("")
        self.select_topic(initial_topic)

    def select_topic(self, topic_id):
        if topic_id not in self._topics:
            return
        if topic_id not in self._items:
            self._search.clear()
        self._tree.setCurrentItem(self._items[topic_id])
        self._tree.scrollToItem(self._items[topic_id])

    def _focus_search(self):
        self._search.setFocus()
        self._search.selectAll()

    def _filter_topics(self, query):
        terms = query.casefold().split()
        matches = [topic for topic in TOPICS
                   if all(term in self._search_text[topic["id"]] for term in terms)]
        previous = self._current_topic
        self._tree.blockSignals(True)
        self._tree.clear()
        self._items = {}
        categories = {}
        for topic in matches:
            category = topic["category"]
            if category not in categories:
                group = QTreeWidgetItem(self._tree, [category])
                group.setFlags(group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
                categories[category] = group
            item = QTreeWidgetItem(categories[category], [topic["title"]])
            item.setData(0, Qt.ItemDataRole.UserRole, topic["id"])
            item.setToolTip(0, topic["title"])
            self._items[topic["id"]] = item
        self._tree.expandAll()
        self._tree.blockSignals(False)
        self._count.setText(f"{len(matches)} 个主题")
        self._copy.setEnabled(bool(matches))
        if matches:
            selected = previous if previous in self._items else matches[0]["id"]
            self._tree.setCurrentItem(self._items[selected])
        else:
            self._current_topic = None
            self._category.setText("搜索结果")
            self._reader.setPlainText(
                f"没有找到与“{query}”匹配的主题。\n\n"
                "试试 Codex、数据源、3000、多周期或导出，也可以清空搜索查看全部目录。"
            )
        self._status.clear()

    def _on_topic_changed(self, current, previous):
        if current is None:
            return
        topic_id = current.data(0, Qt.ItemDataRole.UserRole)
        if topic_id not in self._topics:
            return
        self._current_topic = topic_id
        self._category.setText(self._topics[topic_id]["category"])
        self._show_topic()
        self._status.clear()

    def _show_topic(self):
        if self._current_topic is None:
            return
        topic = self._topics[self._current_topic]
        self._reader.document().setDefaultStyleSheet(
            f"body {{ color: {tokens.TEXT}; font-family: 'Segoe UI', 'Microsoft YaHei UI'; "
            f"font-size: {self._font_size}px; }} "
            f"h1 {{ font-size: {self._font_size + 7}px; margin-bottom: 18px; }} "
            f"h2 {{ font-size: {self._font_size + 3}px; margin-top: 22px; margin-bottom: 10px; }} "
            f"a {{ color: {tokens.BLUE}; }} "
            f"code {{ font-family: Consolas; background-color: {tokens.RAISED}; }} "
            "p { margin-top: 8px; margin-bottom: 12px; } li { margin-bottom: 6px; }"
        )
        font = self._reader.font()
        font.setPixelSize(self._font_size)
        self._reader.document().setDefaultFont(font)
        self._reader.setMarkdown(topic["body"])
        # Qt's Markdown importer supplies its own heading sizes and blue links;
        # apply the native reading styles to the actual document formats.
        document = self._reader.document()
        block = document.begin()
        links = []
        while block.isValid():
            cursor = QTextCursor(block)
            block_format = block.blockFormat()
            level = block_format.headingLevel()
            block_format.setTopMargin(0 if block.position() == 0 else (20 if level else 6))
            block_format.setBottomMargin(10 if level else 6)
            block_format.setLineHeight(140, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            cursor.setBlockFormat(block_format)
            if level:
                cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
                heading_font = QFont(font)
                heading_font.setPixelSize(self._font_size + (7 if level == 1 else 3))
                heading_font.setBold(True)
                heading_format = QTextCharFormat()
                heading_format.setFont(heading_font)
                cursor.mergeCharFormat(heading_format)
            fragments = block.begin()
            while not fragments.atEnd():
                fragment = fragments.fragment()
                if fragment.isValid() and fragment.charFormat().isAnchor():
                    links.append((fragment.position(), fragment.length()))
                fragments += 1
            block = block.next()
        link_format = QTextCharFormat()
        link_format.setForeground(QColor(tokens.BLUE))
        link_format.setFontUnderline(True)
        for position, length in links:
            cursor = QTextCursor(document)
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(link_format)
        self._reader.verticalScrollBar().setValue(0)
        self._copy.setEnabled(True)

    def _change_font(self, delta):
        scroll = self._reader.verticalScrollBar()
        fraction = scroll.value() / max(1, scroll.maximum())
        self._font_size = max(13, min(22, self._font_size + delta))
        self._smaller.setEnabled(self._font_size > 13)
        self._larger.setEnabled(self._font_size < 22)
        self._show_topic()
        scroll.setValue(round(fraction * scroll.maximum()))

    def _copy_topic(self):
        if self._current_topic is not None:
            topic = self._topics[self._current_topic]
            QApplication.clipboard().setText(topic["body"])
            self._status.setText("本节内容已复制")

    def _open_link(self, url):
        if url.scheme() == "help":
            self.select_topic(url.path())
        elif url.scheme() in {"https", "http"}:
            QDesktopServices.openUrl(url)
        elif not url.scheme() and url.fragment():
            self._reader.scrollToAnchor(url.fragment())

    def _open_directory(self, directory):
        try:
            directory.mkdir(parents=True, exist_ok=True)
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))
            self._status.setText("目录已打开" if opened else f"请打开：{directory}")
        except OSError:
            self._status.setText(f"目录暂时无法打开：{directory}")
