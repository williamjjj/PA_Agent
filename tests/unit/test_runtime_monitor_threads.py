"""Runtime diagnostics include parentless and globally retired analysis workers."""
from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QWidget

from pa_agent.gui import worker_lifetime
from pa_agent.util.runtime_monitor import _qt_thread_state


def test_monitor_counts_parentless_workers_and_global_retirement(qtbot, monkeypatch):
    monkeypatch.setattr(worker_lifetime, "_retired_workers", set())
    window = QWidget()
    qtbot.addWidget(window)
    analysis = QThread()
    preparation = QThread()
    refresh = QThread(window)
    retired = QThread()
    window._worker = analysis
    window._prep_worker = preparation
    window._refresh_loop = refresh
    window._zombie_workers = []  # This obsolete per-window list is not authoritative.
    try:
        analysis.start()
        refresh.start()
        retired.start()
        qtbot.waitUntil(lambda: all(worker.isRunning() for worker in (analysis, refresh, retired)))
        worker_lifetime.retire_worker(retired)

        state = _qt_thread_state(window)

        assert state["qt_child_threads"] == 1
        assert state["qt_threads"] == 4  # Refresh is deduplicated against its role reference.
        assert state["running_qt_threads"] == 3
        assert state["retired_workers"] == state["running_retired_workers"] == 1
        assert state["qt_worker_running"] == {
            "analysis": True, "preparation": False, "snapshot": False,
            "refresh": True, "followup": False,
        }

        retired.quit()
        assert retired.wait(2000)
        qtbot.waitUntil(lambda: not worker_lifetime._retired_workers)
        state = _qt_thread_state(window)
        assert state["retired_workers"] == 0
        assert state["qt_threads"] == 3
        assert state["running_qt_threads"] == 2
    finally:
        for worker in (analysis, refresh):
            worker.quit()
            worker.wait(2000)
        if retired in worker_lifetime._retired_workers:
            retired.quit()
            retired.wait(2000)
            qtbot.waitUntil(lambda: not worker_lifetime._retired_workers)
