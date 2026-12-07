"""Market identity and UTC bar-end times shared by analysis and review."""
from datetime import UTC, datetime

from pa_agent.data.base import KlineBar

TIMEFRAME_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "10m": 600, "15m": 900,
                     "30m": 1800, "45m": 2700, "1h": 3600, "2h": 7200, "4h": 14400,
                     "6h": 21600, "8h": 28800, "12h": 43200, "1d": 86400,
                     "3d": 259200, "1w": 604800}


def infer_market(source, symbol="", exchange=""):
    exchange = str(exchange).upper()
    if "future" in source or exchange in {"CME", "CME_MINI", "CBOT", "COMEX", "NYMEX", "SHFE", "DCE", "CZCE", "CFFEX", "INE"} or str(symbol).endswith(("!", ".P")):
        return "futures"
    if source in {"ashare", "akshare", "tushare", "yfinance"} or exchange in {"NASDAQ", "NYSE", "AMEX", "ARCA", "SSE", "SZSE", "HKEX"}:
        return "stock"
    if source == "mt5" or exchange in {"OANDA", "FOREXCOM", "FX", "PEPPERSTONE", "CAPITALCOM"}:
        return "forex"
    return "continuous_spot"


def bar_end_ms(bar: KlineBar, timeframe: str) -> int:
    if timeframe in TIMEFRAME_SECONDS:
        return int(bar.ts_open + TIMEFRAME_SECONDS[timeframe] * 1000)
    if timeframe == "1M":
        dt = datetime.fromtimestamp(bar.ts_open / 1000, UTC)
        end = dt.replace(year=dt.year + (dt.month == 12), month=dt.month % 12 + 1,
                         day=1, hour=0, minute=0, second=0, microsecond=0)
        return int(end.timestamp() * 1000)
    raise ValueError("不支持该 K 线周期。")
