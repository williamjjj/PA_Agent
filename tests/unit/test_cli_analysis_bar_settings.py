"""Harness CLI analysis must use the same saved bar range as the desktop."""
import pytest

from pa_agent import cli
from pa_agent.config import settings as settings_module


@pytest.mark.parametrize("saved,explicit,expected", [(3000, None, 3000), (1200, None, 1200), (3000, 200, 200)])
def test_cli_analysis_preserves_saved_range_and_explicit_override(monkeypatch, saved, explicit, expected):
    settings = settings_module.Settings(general={"analysis_bar_count": saved})
    monkeypatch.setattr(settings_module, "load_settings", lambda: settings)
    observed = []

    def analyze(args, cancel):
        observed.append(args.bars)
        return {"ok": True}

    monkeypatch.setattr(cli, "analyze", analyze)
    arguments = ["analyze", "--demo"]
    if explicit is not None:
        arguments += ["--bars", str(explicit)]
    assert cli.main(arguments) == 0
    assert observed == [expected]
