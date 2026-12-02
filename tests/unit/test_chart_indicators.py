"""Numerical conventions, causal prefixes and analysis-snapshot compatibility."""

from dataclasses import replace

import numpy as np
import pytest

from pa_agent.data.base import IndicatorBundle, KlineBar, KlineFrame
from pa_agent.data.snapshot import compute_indicators
from pa_agent.indicators.chart import compute_chart_indicators


def make_frame(closes, volumes=None, *, flat=False):
    volumes = volumes if volumes is not None else [10] * len(closes)
    ascending = [
        KlineBar(
            seq=len(closes) - index,
            ts_open=(1_700_000_000 + index * 300) * 1000,
            open=value,
            high=value if flat else value + 1,
            low=value if flat else value - 1,
            close=value,
            volume=volume,
        )
        for index, (value, volume) in enumerate(zip(closes, volumes, strict=True))
    ]
    bars = ascending[::-1]
    return KlineFrame("TEST", "5m", tuple(bars), compute_indicators(bars), 1_800_000_000_000)


def test_moving_averages_and_bollinger_use_trailing_complete_windows():
    output = compute_chart_indicators(
        make_frame([1, 2, 3, 2, 4]), {"ma_periods": [3], "ema_periods": [3], "boll_period": 3}
    )
    np.testing.assert_allclose(output["ma3"], [np.nan, np.nan, 2, 7 / 3, 3], equal_nan=True)
    np.testing.assert_allclose(output["ema3"], [np.nan, np.nan, 2, 2, 3], equal_nan=True)
    assert output["boll_mid"][2] == 2
    assert output["boll_upper"][2] == pytest.approx(2 + 2 * (2 / 3) ** 0.5)
    assert output["boll_lower"][2] == pytest.approx(2 - 2 * (2 / 3) ** 0.5)


def test_bollinger_preserves_small_tick_volatility_at_high_price():
    output = compute_chart_indicators(make_frame([1e8, 1e8 + 0.01, 1e8 + 0.02]), {"boll_period": 3})
    half_width = (output["boll_upper"][-1] - output["boll_lower"][-1]) / 2
    assert half_width == pytest.approx(2 * (2 / 3) ** 0.5 * 0.01, rel=1e-5)


def test_macd_signal_warms_after_slow_ema_and_histogram_uses_two_times_gap():
    output = compute_chart_indicators(
        make_frame([1, 2, 3, 2, 4]), {"macd_fast": 2, "macd_slow": 3, "macd_signal": 2}
    )
    np.testing.assert_allclose(
        output["macd_dif"], [np.nan, np.nan, 0.5, 1 / 6, 7 / 18], equal_nan=True
    )
    np.testing.assert_allclose(
        output["macd_dea"], [np.nan, np.nan, np.nan, 1 / 3, 10 / 27], equal_nan=True
    )
    assert output["macd_hist"][-1] == pytest.approx(1 / 27)


def test_rsi_wilder_warmup_and_hand_calculated_update():
    output = compute_chart_indicators(make_frame([1, 2, 3, 2, 4]), {"rsi_period": 3})
    np.testing.assert_allclose(
        output["rsi"], [np.nan, np.nan, np.nan, 200 / 3, 250 / 3], equal_nan=True
    )
    assert compute_chart_indicators(make_frame([10] * 20))["rsi"][-1] == 50
    assert compute_chart_indicators(make_frame(list(range(1, 21))))["rsi"][-1] == 100
    assert compute_chart_indicators(make_frame(list(range(20, 0, -1))))["rsi"][-1] == 0


def test_rsi_small_quote_unit_does_not_become_zero():
    prices = np.array([3.0, 4.0, 5.0, 4.0, 6.0])
    normal = compute_chart_indicators(make_frame(prices), {"rsi_period": 3})["rsi"]
    tiny = compute_chart_indicators(make_frame(prices * 1e-10), {"rsi_period": 3})["rsi"]
    np.testing.assert_allclose(normal, tiny, equal_nan=True)


def test_kdj_rsv_window_recursive_smoothing_and_unclipped_j():
    output = compute_chart_indicators(make_frame([1, 2, 3, 4]), {"kdj_period": 3})
    assert np.isnan(output["k"][:2]).all()
    assert output["k"][2] == pytest.approx(175 / 3)
    assert output["d"][2] == pytest.approx(475 / 9)
    assert output["j"][2] == pytest.approx(625 / 9)
    flat = compute_chart_indicators(make_frame([10] * 12, flat=True))
    assert flat["k"][-1] == flat["d"][-1] == flat["j"][-1] == 50


def test_vwap_is_cumulative_loaded_window_and_has_no_value_before_volume():
    output = compute_chart_indicators(make_frame([10, 20, 30, 40], [0, 2, 0, 1]))
    np.testing.assert_allclose(output["vwap"], [np.nan, 20, 20, 80 / 3], equal_nan=True)
    empty_volume = compute_chart_indicators(make_frame([10, 20], [0, 0]))["vwap"]
    assert np.isnan(empty_volume).all()


def test_default_atr_and_selected_ema20_keep_prewarmed_analysis_snapshot():
    frame = make_frame(list(range(1, 81)))
    indicators = IndicatorBundle(ema20=tuple(range(100, 180)), atr14=tuple(range(200, 280)))
    frame = replace(frame, indicators=indicators)
    output = compute_chart_indicators(frame, {"ema_periods": [20, 60], "macd_fast": 20})
    np.testing.assert_array_equal(output["ema20"], indicators.ema20[::-1])
    np.testing.assert_array_equal(output["atr"], indicators.atr14[::-1])
    # A changed MACD period still uses a consistent pair of freshly seeded
    # EMAs; the display's prewarmed EMA20 must not leak into only one operand.
    assert output["macd_dif"][-1] == pytest.approx(3)
    assert frame.indicators is indicators


def test_every_indicator_is_causal_and_keeps_all_candles():
    prices = 100 + np.sin(np.arange(120) / 3) * 8 + np.arange(120) / 10
    full = compute_chart_indicators(make_frame(prices))
    for length in (10, 27, 34, 70, 119):
        prefix = compute_chart_indicators(make_frame(prices[:length]))
        assert prefix.keys() == full.keys()
        for key, values in prefix.items():
            assert values.shape == (length,)
            np.testing.assert_allclose(values, full[key][:length], equal_nan=True, err_msg=key)


def test_empty_frame_preserves_output_contract():
    output = compute_chart_indicators(make_frame([]))
    assert {
        "ma5",
        "ma10",
        "ma20",
        "ma60",
        "ema12",
        "ema26",
        "ema60",
        "boll_mid",
        "boll_upper",
        "boll_lower",
        "volume",
        "volume_ma5",
        "volume_ma10",
        "macd_dif",
        "macd_dea",
        "macd_hist",
        "rsi",
        "k",
        "d",
        "j",
        "atr",
        "vwap",
    } == output.keys()
    assert all(values.shape == (0,) for values in output.values())


@pytest.mark.parametrize(
    "parameters",
    [
        {"rsi_period": 0},
        {"ma_periods": [True]},
        {"ema_periods": []},
        {"boll_std": float("nan")},
        {"macd_fast": 26, "macd_slow": 12},
    ],
)
def test_invalid_editable_parameters_are_rejected(parameters):
    with pytest.raises(ValueError):
        compute_chart_indicators(make_frame([10] * 60), parameters)
