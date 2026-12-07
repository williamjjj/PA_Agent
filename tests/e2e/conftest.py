"""A validation failure must fail the test rather than wait for a human dialog."""
import pytest


@pytest.fixture(autouse=True)
def no_blocking_error_report(monkeypatch):
    from pa_agent.gui import validation_debug_dialog
    def unexpected_dialog(*args, **kwargs):
        raise AssertionError(f"Unexpected validation dialog: {args[1:3]}")
    monkeypatch.setattr(validation_debug_dialog, "show_validation_debug_dialog", unexpected_dialog)


@pytest.fixture(autouse=True)
def inject_independent_worker_engine(monkeypatch):
    """Route desktop workers through the test's explicit model and storage doubles."""
    from pa_agent.gui.main_window import MainWindow
    from pa_agent.gui.multi_timeframe_worker import MultiTimeframeWorker
    from pa_agent.orchestrator.two_stage import TwoStageOrchestrator

    original = MainWindow.__init__
    active = {}

    def init(window, ctx, *args, **kwargs):
        active["ctx"] = ctx
        ctx.settings.general.news_auto_refresh = False
        original(window, ctx, *args, **kwargs)

    def engine(worker, timeframe):
        ctx = active["ctx"]
        return TwoStageOrchestrator(ctx.client, ctx.assembler, ctx.router, ctx.validator,
                                    ctx.pending_writer, ctx.exp_reader, worker.settings)

    monkeypatch.setattr(MainWindow, "__init__", init)
    monkeypatch.setattr(MultiTimeframeWorker, "_build_engine", engine)
    monkeypatch.setattr("pa_agent.ai.client_factory.create_ai_client",
                        lambda *_: active["ctx"].client)
