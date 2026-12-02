"""Help stays searchable and available without starting analysis or blocking the app."""
from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtWidgets import QMenu, QPushButton

from pa_agent.app_context import AppContext
from pa_agent.config.settings import Settings
from pa_agent.gui.help_dialog import HelpDialog
from pa_agent.gui.help_topics import TOPICS


def test_help_search_and_empty_result_recover(qtbot):
    dialog = HelpDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog._current_topic == "quickstart"
    assert len(dialog._items) == len(TOPICS)
    dialog._search.setText("3000")
    assert dialog._items
    assert all("3000" in dialog._search_text[key] for key in dialog._items)
    dialog._search.setText("a-nonexistent-help-topic-92847")
    assert not dialog._items
    assert "没有找到" in dialog._reader.toPlainText()
    assert not dialog._copy.isEnabled()
    dialog._search.clear()
    assert len(dialog._items) == len(TOPICS)
    assert dialog._copy.isEnabled()


def test_help_links_navigate_out_of_filtered_results(qtbot):
    dialog = HelpDialog()
    qtbot.addWidget(dialog)
    dialog._search.setText("a-nonexistent-help-topic-92847")
    dialog._open_link(QUrl("help:faq-data"))
    assert dialog._current_topic == "faq-data"
    assert not dialog._search.text()
    assert "数据" in dialog._reader.toPlainText()


def test_main_f1_reuses_nonmodal_help_without_demo_entries(qtbot):
    from pa_agent.gui.main_window import MainWindow

    settings = Settings()
    settings.general.keep_analysis = False
    window = MainWindow(AppContext(settings=settings))
    qtbot.addWidget(window)
    window._startup_api_key_check_done = True
    window._startup_tv_connectivity_check_done = True
    window.show()
    window.activateWindow()
    window.setFocus()
    qtbot.wait(50)
    qtbot.keyClick(window, Qt.Key.Key_F1)
    qtbot.waitUntil(lambda: window._help_dialog is not None and window._help_dialog.isVisible())
    help_window = window._help_dialog
    assert not help_window.isModal()
    assert window.isEnabled()
    assert not window._analysis_in_progress
    menus = window.menuBar().findChildren(QMenu)
    assert "帮助" in [menu.title() for menu in menus]
    assert all("演示" not in action.text() for menu in menus for action in menu.actions())
    assert all("演示" not in button.text() for button in window.findChildren(QPushButton))
    window._open_help("faq-data")
    assert window._help_dialog is help_window
    assert help_window._current_topic == "faq-data"
    help_window.close()
    window._open_help("quickstart")
    assert window._help_dialog is help_window and help_window.isVisible()
    window.close()
    assert not help_window.isVisible()
