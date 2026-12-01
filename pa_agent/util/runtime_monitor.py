"""Opt-in diagnostics for a real, visible, sustained desktop analysis session.

Enabled only by PA_AGENT_MONITOR_DIR. It observes the existing GUI/worker/provider
paths and uses the normal keep-analysis checkbox to start subsequent rounds.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import faulthandler
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

from PyQt6.QtCore import QObject, QThread, QTimer
from PyQt6.QtWidgets import QApplication

logger = logging.getLogger(__name__)


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _qt_thread_state(window) -> dict:
    """Count both owned Qt threads and workers deliberately created without a parent."""
    from PyQt6 import sip
    from pa_agent.gui.worker_lifetime import _retired_workers

    children = window.findChildren(QThread)
    roles = {
        "analysis": getattr(window, "_worker", None),
        "preparation": getattr(window, "_prep_worker", None),
        "snapshot": getattr(window, "_snapshot_fetch_worker", None),
        "refresh": getattr(window, "_refresh_loop", None),
        "followup": getattr(getattr(window, "_stream_panel", None), "_worker", None),
    }
    retired = {worker for worker in _retired_workers if not sip.isdeleted(worker)}
    threads = set(children) | retired | {
        worker for worker in roles.values() if isinstance(worker, QThread)
    }
    threads = {worker for worker in threads if not sip.isdeleted(worker)}
    return {
        "qt_child_threads": len(children),
        "qt_threads": len(threads),
        "running_qt_threads": sum(worker.isRunning() for worker in threads),
        "retired_workers": len(retired),
        "running_retired_workers": sum(worker.isRunning() for worker in retired),
        "qt_worker_running": {
            role: worker in threads and worker.isRunning() for role, worker in roles.items()
        },
    }


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("usage", wintypes.DWORD),
        ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
        ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
        ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260),
    ]


class _Memory(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (key, ctypes.c_size_t) for key in (
            "peak_rss", "rss", "peak_paged", "paged", "peak_nonpaged",
            "nonpaged", "pagefile", "peak_pagefile", "private",
        )
    ]


class _SystemMemory(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (key, ctypes.c_ulonglong) for key in (
            "total", "available", "pagefile_total", "pagefile_available",
            "virtual_total", "virtual_available", "extended_available",
        )
    ]


class _CounterNumber(ctypes.Union):
    _fields_ = [("double", ctypes.c_double), ("large", ctypes.c_longlong)]


class _CounterValue(ctypes.Structure):
    _fields_ = [("status", wintypes.DWORD), ("number", _CounterNumber)]


class _CounterItem(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("value", _CounterValue)]


class WindowsResources:
    """Low-overhead native process-tree and GPU counters; no credential reads."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.psapi = ctypes.WinDLL("psapi", use_last_error=True)
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.pdh = ctypes.WinDLL("pdh")
        self.kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        self.kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        self.kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
        self.kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
        self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        self.kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        self.psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        self.user.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.user.GetGuiResources.restype = wintypes.DWORD
        self.previous_process: dict[int, tuple[float, float]] = {}
        self.previous_system: tuple[int, int] | None = None
        self.query = wintypes.HANDLE()
        self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query))
        self.counters: dict[str, wintypes.HANDLE] = {}
        paths = {
            "gpu_engines": r"\GPU Engine(*)\Utilization Percentage",
            "gpu_dedicated": r"\GPU Process Memory(*)\Dedicated Usage",
            "gpu_shared": r"\GPU Process Memory(*)\Shared Usage",
            "dpc_pct": r"\Processor(_Total)\% DPC Time",
            "interrupt_pct": r"\Processor(_Total)\% Interrupt Time",
            "processor_queue": r"\System\Processor Queue Length",
            "commit_pct": r"\Memory\% Committed Bytes In Use",
            "page_reads_s": r"\Memory\Page Reads/sec",
            "disk_queue": r"\PhysicalDisk(_Total)\Avg. Disk Queue Length",
            "disk_latency_s": r"\PhysicalDisk(_Total)\Avg. Disk sec/Transfer",
        }
        for key, path in paths.items():
            counter = wintypes.HANDLE()
            status = self.pdh.PdhAddEnglishCounterW(self.query, ctypes.c_wchar_p(path), 0, ctypes.byref(counter))
            if status == 0:
                self.counters[key] = counter
        self.pdh.PdhCollectQueryData(self.query)

    @staticmethod
    def _ticks(value: wintypes.FILETIME) -> int:
        return (value.dwHighDateTime << 32) | value.dwLowDateTime

    def _processes(self) -> list[dict]:
        snapshot = self.kernel.CreateToolhelp32Snapshot(2, 0)
        if snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError()
        result = []
        try:
            entry = _ProcessEntry()
            entry.size = ctypes.sizeof(entry)
            ok = self.kernel.Process32FirstW(snapshot, ctypes.byref(entry))
            while ok:
                result.append({"pid": entry.pid, "parent": entry.parent,
                               "name": entry.name, "threads": entry.threads})
                ok = self.kernel.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            self.kernel.CloseHandle(snapshot)
        return result

    def _process_sample(self, entry: dict, now: float) -> dict:
        result = dict(entry)
        handle = self.kernel.OpenProcess(0x400 | 0x10, False, entry["pid"])
        if not handle:
            handle = self.kernel.OpenProcess(0x1000, False, entry["pid"])
        if not handle:
            result["unavailable"] = ctypes.get_last_error()
            return result
        try:
            memory = _Memory()
            memory.size = ctypes.sizeof(memory)
            if self.psapi.GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.size):
                result.update(rss_mib=memory.rss / 2**20, private_mib=memory.private / 2**20,
                              page_faults=memory.faults)
            handles = wintypes.DWORD()
            if self.kernel.GetProcessHandleCount(handle, ctypes.byref(handles)):
                result["handles"] = handles.value
            times = [wintypes.FILETIME() for _ in range(4)]
            if self.kernel.GetProcessTimes(handle, *[ctypes.byref(value) for value in times]):
                cpu = (self._ticks(times[2]) + self._ticks(times[3])) / 1e7
                previous = self.previous_process.get(entry["pid"])
                result["cpu_machine_pct"] = (100 * max(0, cpu - previous[1]) /
                    max(.001, now - previous[0]) / (os.cpu_count() or 1)) if previous else None
                self.previous_process[entry["pid"]] = (now, cpu)
            result["gdi_objects"] = self.user.GetGuiResources(handle, 0)
            result["user_objects"] = self.user.GetGuiResources(handle, 1)
        finally:
            self.kernel.CloseHandle(handle)
        return result

    def _counter_array(self, counter: wintypes.HANDLE) -> list[dict]:
        size, count = wintypes.DWORD(), wintypes.DWORD()
        self.pdh.PdhGetFormattedCounterArrayW(counter, 0x200, ctypes.byref(size), ctypes.byref(count), None)
        if not size.value:
            return []
        buffer = ctypes.create_string_buffer(size.value)
        status = self.pdh.PdhGetFormattedCounterArrayW(counter, 0x200, ctypes.byref(size), ctypes.byref(count), buffer)
        if status != 0:
            return []
        items = ctypes.cast(buffer, ctypes.POINTER(_CounterItem))
        return [{"instance": items[i].name, "value": items[i].value.number.double}
                for i in range(count.value) if items[i].value.status in (0, 1)
                and items[i].value.number.double > 0]

    def sample(self, *, include_all: bool = False) -> dict:
        started = time.monotonic()
        entries = self._processes()
        tree = {self.pid}
        while True:
            descendants = {row["pid"] for row in entries if row["parent"] in tree}
            if descendants <= tree:
                break
            tree |= descendants
        # The observer is reported separately, not charged to the application.
        tree.discard(os.getpid())
        if self.pid == os.getpid():
            tree.add(self.pid)
        selected = [row for row in entries if include_all or row["pid"] in tree or row["name"].lower() in
                    {"dwm.exe", "nvidia overlay.exe", "corsaircpuidservice.exe"}]
        processes = []
        for row in selected:
            result = self._process_sample(row, started)
            result["pa_tree"] = row["pid"] in tree
            processes.append(result)
        live_pids = {row["pid"] for row in entries}
        self.previous_process = {pid: value for pid, value in self.previous_process.items() if pid in live_pids}
        memory = _SystemMemory()
        memory.size = ctypes.sizeof(memory)
        self.kernel.GlobalMemoryStatusEx(ctypes.byref(memory))
        idle, kernel, user = [wintypes.FILETIME() for _ in range(3)]
        self.kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        system_ticks = self._ticks(kernel) + self._ticks(user)
        idle_ticks = self._ticks(idle)
        system_cpu = None
        if self.previous_system:
            elapsed = system_ticks - self.previous_system[0]
            if elapsed > 0:
                system_cpu = 100 * (1 - (idle_ticks - self.previous_system[1]) / elapsed)
        self.previous_system = (system_ticks, idle_ticks)
        self.pdh.PdhCollectQueryData(self.query)
        counters = {}
        for key, counter in self.counters.items():
            if key.startswith("gpu_"):
                rows = self._counter_array(counter)
                counters[key] = sorted(rows, key=lambda row: row["value"], reverse=True)[:12]
                counters[key + "_pa"] = [row for row in rows
                    if (match := re.search(r"pid_(\d+)_", row["instance"])) and int(match.group(1)) in tree]
            else:
                value = _CounterValue()
                status = self.pdh.PdhGetFormattedCounterValue(counter, 0x200, None, ctypes.byref(value))
                if status == 0 and value.status in (0, 1):
                    counters[key] = value.number.double
        return {"utc": _utc(), "cpu_machine_pct": system_cpu, "all_process_snapshot": include_all,
                "ram_load_pct": memory.load, "ram_available_gib": memory.available / 2**30,
                "ram_total_gib": memory.total / 2**30, "system_processes": len(entries),
                "system_threads": sum(row["threads"] for row in entries),
                "processes": processes, "counters": counters,
                "sample_duration_s": time.monotonic() - started}

    def close(self) -> None:
        self.pdh.PdhCloseQuery(self.query)


def resource_sampler_main(parent_pid: int, directory: Path) -> int:
    """Independent exe process: keep collecting even if the GUI/GIL is stuck."""
    resources = WindowsResources(parent_pid)
    previous_stalled = False
    next_full_snapshot = 0.0
    status: dict = {}
    stop_file = directory / "resource-sampler.stop"
    with (directory / "resources.jsonl").open("a", encoding="utf-8", buffering=1) as output, \
            (directory / "resource-alerts.jsonl").open("a", encoding="utf-8", buffering=1) as alerts:
        try:
            while not stop_file.exists():
                started = time.monotonic()
                try:
                    status = json.loads((directory / "status.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
                try:
                    age = (datetime.now(timezone.utc) - datetime.fromisoformat(status["utc"])).total_seconds() if status.get("utc") else None
                    stalled = age is not None and age > 2
                    include_all = started >= next_full_snapshot or (stalled and not previous_stalled)
                    if include_all:
                        next_full_snapshot = started + 30
                    sample = resources.sample(include_all=include_all)
                    sample["ui"] = status
                    sample["sampler_pid"] = os.getpid()
                    sample["status_age_s"] = age
                    output.write(json.dumps(sample, ensure_ascii=False) + "\n")
                    if stalled and not previous_stalled:
                        alerts.write(json.dumps({"utc": _utc(), "event": "gui_status_stale",
                                                "seconds": age, "sample": sample}, ensure_ascii=False) + "\n")
                    elif previous_stalled and not stalled:
                        alerts.write(json.dumps({"utc": _utc(), "event": "gui_status_recovered"}) + "\n")
                    previous_stalled = stalled
                    if not any(row["pid"] == parent_pid for row in sample["processes"]):
                        break
                except Exception as exc:
                    alerts.write(json.dumps({"utc": _utc(), "event": "sample_error", "error": str(exc)}) + "\n")
                time.sleep(max(.1, 1 - (time.monotonic() - started)))
        finally:
            resources.close()
    return 0


class RuntimeMonitor(QObject):
    def __init__(self, window, directory: Path) -> None:
        super().__init__(window)
        self.window = window
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.started = time.monotonic()
        self.first_analysis_at: float | None = None
        self.duration_s = float(os.environ.get("PA_AGENT_MONITOR_HOURS", "2")) * 3600
        self.max_duration_s = float(os.environ.get("PA_AGENT_MONITOR_MAX_HOURS", "4")) * 3600
        self.min_incremental = int(os.environ.get("PA_AGENT_MONITOR_MIN_INCREMENTAL", "10"))
        if self.duration_s <= 0 or self.max_duration_s < self.duration_s or self.min_incremental < 1:
            raise ValueError("Monitoring duration and incremental target must be positive; maximum must cover minimum duration")
        self.last_heartbeat = self.started
        self.max_heartbeat_gap = 0.0
        self.sample_max_gap = 0.0
        self.last_snapshot_at = 0.0
        self.ui_state: dict = {}
        self.finished = False
        self.closed = False
        self.stop_reason: str | None = None
        self.last_worker_identity = None
        self.last_finished_worker_identity = None
        self.records_at_round_start = 0
        self.tracking_started = False
        self.last_record_identity = None
        self.completed = 0
        self.successful = 0
        self.incremental = 0
        self.consecutive_errors = 0
        self.last_stage = "starting"
        self.event_lock = threading.Lock()
        self.stacks = (directory / "stall-stacks.txt").open("a", encoding="utf-8", buffering=1)
        self.events = (directory / "events.jsonl").open("a", encoding="utf-8", buffering=1)
        self.record_event("monitor_started", pid=os.getpid(), executable=os.path.abspath(os.sys.executable),
                          data_dir=os.environ.get("PA_AGENT_DATA_DIR"), duration_s=self.duration_s,
                          minimum_incremental=self.min_incremental, max_duration_s=self.max_duration_s,
                          actual_symbol=self.window._symbol_combo.currentText(),
                          actual_timeframe=self.window._tf_combo.currentText(),
                          actual_exchange=self.window._tv_exchange_text() if hasattr(self.window, "_tv_exchange_text") else None)
        stop_file = directory / "resource-sampler.stop"
        stop_file.unlink(missing_ok=True)
        sampler_env = os.environ.copy()
        sampler_env["PA_AGENT_MONITOR_CHILD_PID"] = str(os.getpid())
        command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "pa_agent.main"]
        self.sampler_log = (directory / "resource-sampler.log").open("ab", buffering=0)
        self.sampler = subprocess.Popen(command, env=sampler_env, stdin=subprocess.DEVNULL,
            stdout=self.sampler_log, stderr=self.sampler_log,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._heartbeat)
        self.timer.start()
        QApplication.instance().aboutToQuit.connect(self.close)
        QTimer.singleShot(1000, self._start_tracking)

    def record_event(self, kind: str, **data) -> None:
        with self.event_lock:
            self.events.write(json.dumps({"utc": _utc(), "elapsed_s": time.monotonic() - self.started,
                                          "event": kind, **data}, ensure_ascii=False, default=str) + "\n")

    def _start_tracking(self) -> None:
        if not self.finished:
            self.window._keep_analysis_checkbox.setChecked(True)
            self.tracking_started = True
            self.record_event("tracking_enabled", symbol=self.window._symbol_combo.currentText(),
                              timeframe=self.window._tf_combo.currentText(), bars=self.window._analysis_bar_count(),
                              exchange=self.window._tv_exchange_text() if hasattr(self.window, "_tv_exchange_text") else None)

    def _heartbeat(self) -> None:
        now = time.monotonic()
        gap = now - self.last_heartbeat
        self.last_heartbeat = now
        self.max_heartbeat_gap = max(self.max_heartbeat_gap, gap)
        self.sample_max_gap = max(self.sample_max_gap, gap)
        if gap > 1:
            self.record_event("gui_delay", seconds=gap)
        worker_id = getattr(self.window, "_analysis_worker_id", None)
        if worker_id is not None and worker_id is not self.last_worker_identity:
            self.last_worker_identity = worker_id
            self.records_at_round_start = self.completed
            if self.first_analysis_at is None:
                self.first_analysis_at = now
            frame = self.window._last_analysis_frame
            bar_count = len(frame.bars) if frame is not None else 0
            self.record_event("analysis_started", bars=bar_count,
                              newest_bar_ts=max(bar.ts_open for bar in frame.bars) if bar_count else None,
                              oldest_bar_ts=min(bar.ts_open for bar in frame.bars) if bar_count else None,
                              closed_bar_count=sum(bool(getattr(bar, "closed", True)) for bar in frame.bars) if bar_count else 0,
                              previous_record=bool(getattr(self.window, "_analysis_previous_record", None)))
            if bar_count != 3000:
                self.stop_reason = "analysis_bar_count_mismatch"
                self.window._cancel_analysis_worker()
        record = getattr(self.window, "_last_analysis_record", None)
        if record is not None and id(record) != self.last_record_identity:
            self.last_record_identity = id(record)
            self.completed += 1
            ok = not record.exception and bool(record.stage2_decision)
            self.successful += int(ok)
            self.incremental += int(ok and record.meta.incremental)
            self.consecutive_errors = 0 if ok else self.consecutive_errors + 1
            self.record_event("analysis_record", meta=record.meta.model_dump(), ok=ok,
                              exception=record.exception, usage=record.usage_total,
                              stage1_runtime=(record.stage1_response or {}).get("runtime_metadata"),
                              stage2_runtime=(record.stage2_response or {}).get("runtime_metadata"),
                              complete_records=self.completed, successful_records=self.successful,
                              incremental_records=self.incremental)
            if self.consecutive_errors >= 2:
                self.stop_reason = "two_consecutive_analysis_errors"
        if (self.last_worker_identity is not None
                and self.last_worker_identity is not self.last_finished_worker_identity
                and not self.window._analysis_in_progress and self.window._worker is None):
            self.last_finished_worker_identity = self.last_worker_identity
            if self.completed == self.records_at_round_start:
                self.consecutive_errors += 1
                self.record_event("analysis_ended_without_record", consecutive_errors=self.consecutive_errors,
                                  last_status=self.window._status_bar.currentMessage())
                if self.consecutive_errors >= 2:
                    self.stop_reason = "two_consecutive_analysis_errors"
        if self.tracking_started and not self.window._keep_analysis_checkbox.isChecked():
            self.stop_reason = self.stop_reason or "tracking_disabled_by_user_or_product"
        if (self.directory / "STOP").exists():
            self.stop_reason = "requested_stop"
        run_elapsed = now - (self.first_analysis_at or self.started)
        if self.first_analysis_at and run_elapsed >= self.duration_s and self.incremental >= self.min_incremental:
            self.stop_reason = self.stop_reason or "duration_and_incremental_target_reached"
        if now - self.started >= self.max_duration_s:
            self.stop_reason = self.stop_reason or "maximum_monitor_duration_reached"
        if self.first_analysis_at is None and now - self.started > 1800:
            self.stop_reason = self.stop_reason or "no_analysis_started_in_30_minutes"
        if self.stop_reason and self.window._keep_analysis_checkbox.isChecked():
            self.window._keep_analysis_checkbox.setChecked(False)
            self.record_event("tracking_stopping", reason=self.stop_reason)
        if now - self.last_snapshot_at >= 1:
            self.last_snapshot_at = now
            # Native faulthandler watchdog can dump even if Python's GIL is held.
            # The external sampler independently timestamps resource pressure.
            faulthandler.dump_traceback_later(2, file=self.stacks, repeat=False)
            timers = self.window.findChildren(QTimer)
            self.ui_state = {"utc": _utc(), "elapsed_s": now - self.started,
                "analysis_elapsed_s": run_elapsed if self.first_analysis_at else None,
                "analysis_in_progress": bool(self.window._analysis_in_progress),
                "waiting_for_close": bool(self.window._pending_submit_after_close),
                "keep_analysis": self.window._keep_analysis_checkbox.isChecked(),
                "last_status": self.window._status_bar.currentMessage(),
                "client_progress": getattr(self.window._ctx.client, "progress_text", ""),
                "bar_count": self.window._analysis_bar_count(),
                "completed_records": self.completed, "successful_records": self.successful,
                "incremental_records": self.incremental, "stop_reason": self.stop_reason,
                "max_heartbeat_gap_s": self.max_heartbeat_gap,
                "recent_heartbeat_gap_s": self.sample_max_gap,
                "qobjects": len(self.window.findChildren(QObject)), "qt_timers": len(timers),
                "active_qt_timers": sum(timer.isActive() for timer in timers),
                **_qt_thread_state(self.window)}
            self.sample_max_gap = 0
            temp = self.directory / "status.tmp"
            temp.write_text(json.dumps(self.ui_state, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(self.directory / "status.json")
        if self.stop_reason and not self.window._analysis_in_progress and self.window._worker is None:
            self.record_event("monitor_finished", reason=self.stop_reason, **{
                key: self.ui_state.get(key) for key in ("completed_records", "successful_records", "incremental_records", "analysis_elapsed_s")})
            self.finished = True
            self.timer.stop()
            self.ui_state.update(finished=True, stop_reason=self.stop_reason, utc=_utc(),
                completed_records=self.completed, successful_records=self.successful,
                incremental_records=self.incremental, analysis_elapsed_s=run_elapsed)
            (self.directory / "status.json").write_text(json.dumps(self.ui_state, ensure_ascii=False, indent=2), encoding="utf-8")
            self.window.close()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        faulthandler.cancel_dump_traceback_later()
        if not self.finished:
            self.record_event("monitor_interrupted", reason="window_closed", ui=self.ui_state)
            self.ui_state.update(finished=False, interrupted=True, stop_reason="window_closed", utc=_utc())
            (self.directory / "status.json").write_text(json.dumps(self.ui_state, ensure_ascii=False, indent=2), encoding="utf-8")
        (self.directory / "resource-sampler.stop").write_text(_utc(), encoding="utf-8")
        try:
            self.sampler.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.record_event("sampler_shutdown_delayed")
        self.sampler_log.close()
        self.stacks.close()
        self.events.close()


def attach(window) -> RuntimeMonitor:
    """Attach only after the caller explicitly opted in through the environment."""
    directory = Path(os.environ["PA_AGENT_MONITOR_DIR"]).expanduser().resolve()
    from pa_agent.config.paths import DATA_ROOT
    settings = window._ctx.settings
    saved = json.loads((DATA_ROOT / "config" / "settings.json").read_text(encoding="utf-8-sig"))["general"]
    market = {"symbol": window._symbol_combo.currentText().strip(),
              "timeframe": window._tf_combo.currentText(), "exchange": window._tv_exchange_text()}
    expected = {key: os.environ.get("PA_AGENT_MONITOR_EXPECT_" + key.upper(), saved.get(field, ""))
                for key, field in (("symbol", "last_symbol"), ("timeframe", "last_timeframe"),
                                   ("exchange", "last_tradingview_exchange"))}
    if market != expected:
        raise ValueError(f"Runtime market differs from monitoring profile: expected={expected}, actual={market}")
    if settings.general.analysis_bar_count != 3000 or settings.provider.backend != "codex":
        raise ValueError("Long-run diagnostics require exactly 3000 bars and the real Codex backend")
    if settings.feishu.enabled or settings.pushplus.enabled:
        raise ValueError("Disable outbound notifications in the isolated monitoring configuration")
    if not DATA_ROOT.is_relative_to(directory):
        raise ValueError("Long-run diagnostic data must be isolated inside PA_AGENT_MONITOR_DIR")
    if settings.general.incremental_max_new_bars <= 0:
        raise ValueError("Enable incremental analysis in the monitoring configuration")
    monitor = RuntimeMonitor(window, directory)
    window._runtime_monitor = monitor
    return monitor
