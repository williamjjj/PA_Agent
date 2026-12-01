"""Gold default symbol / exchange normalization."""
from __future__ import annotations

import json

import pytest

from pa_agent.data.market_defaults import (
    GOLD_MT5_SYMBOL,
    GOLD_TV_EXCHANGE,
    GOLD_TV_SYMBOL,
    ashare_tv_probe_order,
    infer_ashare_tv_exchange,
    is_partial_tv_symbol_input,
    is_tv_exchange_auto,
    migrate_general_gold_defaults,
    normalize_gold_symbol_for_kind,
    normalize_gold_tv_exchange,
    resolve_tv_gold_pair,
    resolve_tv_pair,
    tv_auto_probe_plan,
    tv_forex_auto_probe_plan,
)
from pa_agent.data.tradingview import TV_EXCHANGE_PRESETS


def test_mt5_legacy_crypto_migration_does_not_apply_to_tradingview():
    assert normalize_gold_symbol_for_kind("mt5", "BTCUSD") == GOLD_MT5_SYMBOL
    assert normalize_gold_symbol_for_kind("tradingview", "BTCUSDT") == "BTCUSDT"


def test_mt5_suffix_on_tv_becomes_xauusd():
    assert normalize_gold_symbol_for_kind("tradingview", "XAUUSDm") == GOLD_TV_SYMBOL


def test_tv_exchange_auto_preserved():
    assert normalize_gold_tv_exchange("") == ""
    assert normalize_gold_tv_exchange("AUTO") == ""
    assert normalize_gold_tv_exchange("BINANCE") == ""
    assert normalize_gold_tv_exchange("OANDA") == "OANDA"


def test_tv_forex_auto_probe_tries_all_forex_presets():
    """For gold, only venues listed in TV_GOLD_SYMBOL_BY_EXCHANGE are probed.

    TV_EXCHANGE_PRESETS also carries equity/index venues (SP, NYSE, NASDAQ,
    CBOT, CME_MINI, …) which never quote XAUUSD, so the plan must be exactly
    the gold-capable subset — not "every preset minus A-share venues".
    """
    from pa_agent.data.market_defaults import (
        TV_CRYPTO_EXCHANGES,
        TV_EQUITY_EXCHANGES,
        TV_GOLD_SYMBOL_BY_EXCHANGE,
    )

    plan = tv_forex_auto_probe_plan("XAUUSD")
    exchanges = [ex for ex, _ in plan]

    expected = [
        ex
        for ex in TV_EXCHANGE_PRESETS
        if ex
        and ex not in TV_EQUITY_EXCHANGES
        and ex not in TV_CRYPTO_EXCHANGES
        and ex in TV_GOLD_SYMBOL_BY_EXCHANGE
    ]
    assert exchanges == expected
    assert ("OANDA", "XAUUSD") in plan
    assert ("TVC", "GOLD") in plan


def test_tv_auto_probe_ashare_still_two_venues():
    assert tv_auto_probe_plan("600519") == [("SSE", "600519"), ("SZSE", "600519")]


def test_tvc_xauusd_is_invalid_pair_fixed_to_gold():
    ex, sym, adjusted = resolve_tv_gold_pair("TVC", "XAUUSD")
    assert ex == "TVC"
    assert sym == "GOLD"
    assert adjusted is True


def test_oanda_xauusd_unchanged():
    ex, sym, adjusted = resolve_tv_gold_pair("OANDA", "XAUUSD")
    assert (ex, sym, adjusted) == ("OANDA", "XAUUSD", False)


def test_tv_ashare_code_not_rewritten_to_gold():
    ex, sym, adjusted = resolve_tv_pair("OANDA", "600519")
    assert ex == "SSE"
    assert sym == "600519"
    assert adjusted is True


def test_tv_ashare_szse_infer():
    assert infer_ashare_tv_exchange("000001") == "SZSE"
    ex, sym, adjusted = resolve_tv_pair("", "000001")
    assert ex == "" and sym == "000001" and adjusted is False


def test_tv_ashare_sse_explicit():
    ex, sym, adjusted = resolve_tv_pair("SSE", "600519")
    assert (ex, sym, adjusted) == ("SSE", "600519", False)


def test_auto_exchange_defers_ashare_resolution():
    ex, sym, adjusted = resolve_tv_pair("", "688981")
    assert ex == "" and sym == "688981" and adjusted is False
    assert is_tv_exchange_auto("")


def test_ashare_probe_order_puts_inferred_first():
    assert ashare_tv_probe_order("688981") == ("SSE", "SZSE")
    assert ashare_tv_probe_order("000001") == ("SZSE", "SSE")


def test_star_board_688981_must_be_sse_not_szse():
    assert infer_ashare_tv_exchange("688981") == "SSE"
    ex, sym, adjusted = resolve_tv_pair("SZSE", "688981")
    assert ex == "SSE" and sym == "688981" and adjusted is True


def test_tradingview_kind_keeps_ashare_symbol():
    assert normalize_gold_symbol_for_kind("tradingview", "600519") == "600519"


def test_numeric_hk_style_code_not_rewritten_to_xauusd():
    ex, sym, adjusted = resolve_tv_pair("", "00988")
    assert (ex, sym, adjusted) == ("", "00988", False)
    ex2, sym2, adjusted2 = resolve_tv_gold_pair("OANDA", "00988")
    assert sym2 == "00988" and adjusted2 is False


def test_partial_digit_input_not_forced_to_gold():
    assert is_partial_tv_symbol_input("00")
    ex, sym, adjusted = resolve_tv_pair("", "009")
    assert sym == "009" and adjusted is False


def test_migrate_general_fixes_tvc_xauusd():
    general = {
        "last_data_source": "tradingview",
        "last_symbol": "XAUUSD",
        "last_tradingview_exchange": "TVC",
    }
    migrate_general_gold_defaults(general)
    assert general["last_tradingview_exchange"] == "TVC"
    assert general["last_symbol"] == "GOLD"


@pytest.mark.parametrize(
    ("exchange", "symbol"),
    [
        ("NASDAQ", "QQQ"),
        ("NYSE", "IBM"),
        ("CME_MINI", "ES1!"),
        ("COMEX", "GC1!"),
        ("CME", "6E1!"),
        ("OANDA", "EURUSD"),
        ("OANDA", "XAGUSD"),
        ("BINANCE", "BTCUSDT"),
        ("BINANCE", "1000SHIBUSDT"),
        ("TSE", "7203"),
    ],
)
def test_tradingview_settings_round_trip_preserves_selected_market(tmp_path, exchange, symbol):
    from pa_agent.config.settings import load_settings, save_settings

    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"general": {
        "last_data_source": "tradingview",
        "last_tradingview_exchange": exchange,
        "last_symbol": symbol,
        "last_timeframe": "5m",
        "analysis_bar_count": 3000,
    }}), encoding="utf-8")

    settings = load_settings(path)
    assert settings.general.last_tradingview_exchange == exchange
    assert settings.general.last_symbol == symbol
    assert settings.general.last_timeframe == "5m"
    assert settings.general.analysis_bar_count == 3000
    save_settings(settings, path)
    reread = load_settings(path)
    assert reread.general == settings.general


@pytest.mark.parametrize(
    ("exchange", "symbol", "expected"),
    [
        ("TVC", "XAUUSD", ("TVC", "GOLD")),
        ("OANDA", "XAUUSDm", ("OANDA", "XAUUSD")),
        ("TVC", "", ("TVC", "GOLD")),
        ("", "", ("", "XAUUSD")),
        ("SSE", "sh600519", ("SSE", "600519")),
        ("SZSE", "000001.SZ", ("SZSE", "000001")),
        ("HKEX", "00700.HK", ("HKEX", "00700")),
        ("", "SPX", ("SP", "SPX")),
        ("", "ES1!", ("CME_MINI", "ES1!")),
    ],
)
def test_tradingview_migration_retains_gold_equity_and_index_routing(exchange, symbol, expected):
    general = {"last_data_source": "tradingview", "last_symbol": symbol,
               "last_tradingview_exchange": exchange}
    migrate_general_gold_defaults(general)
    assert (general["last_tradingview_exchange"], general["last_symbol"]) == expected
