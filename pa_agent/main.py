"""Application entry point for PA Agent."""
from __future__ import annotations

import logging
from pathlib import Path
import sys

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    import os
    if os.environ.get("PA_AGENT_MONITOR_CHILD_PID"):
        from pa_agent.util.runtime_monitor import resource_sampler_main
        return resource_sampler_main(int(os.environ["PA_AGENT_MONITOR_CHILD_PID"]),
                                     Path(os.environ["PA_AGENT_MONITOR_DIR"]))

    # Early diagnostics before Qt / heavy imports: crash dumps + file logging.
    from pa_agent.util.crash_diagnostics import enable_crash_diagnostics, log_startup_diagnostics
    from pa_agent.util.logging import configure_logging

    enable_crash_diagnostics()
    configure_logging()
    log_startup_diagnostics()

    argv = list(sys.argv if argv is None else argv)
    if sys.platform == "win32":
        import ctypes

        # Match installed shortcuts so the taskbar identifies PA Agent itself.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PAAgent.Desktop")
    app = QApplication(argv)
    app.setApplicationName("PA Agent")
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "gui" / "assets" / "pa-agent.ico")))

    from pa_agent.gui.theme import apply_theme

    logger.info("PA Agent starting up")

    # Bootstrap all components (settings, data source, AI client, etc.)
    from pa_agent.app_context import AppContext
    ctx = AppContext.bootstrap()
    apply_theme(app, ctx.settings.general.theme_mode)

    # Update logging with the real API key now that settings are loaded
    if ctx.settings is not None:
        from pa_agent.util.logging import configure_logging
        configure_logging(api_key=ctx.settings.provider.api_key)
        from pa_agent.util.crash_diagnostics import log_startup_diagnostics
        log_startup_diagnostics()

    # Build and show the main window
    from pa_agent.gui.main_window import MainWindow
    window = MainWindow(ctx)
    window.show()

    # Explicit diagnostic runs use the same visible GUI and real analysis path.
    if os.environ.get("PA_AGENT_MONITOR_DIR"):
        from pa_agent.util.runtime_monitor import attach
        attach(window)

    logger.info("Main window shown")
    return app.exec()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
