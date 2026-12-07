"""CSV import and immutable OHLCV snapshots shared by analysis entry points."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import time
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pa_agent.data.base import IndicatorBundle, KlineBar, KlineFrame
from pa_agent.data.snapshot import compute_indicators

DATASET_VERSION = "pa-ohlcv-v1"


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv: str = Field(min_length=1, max_length=500_000)
    symbol: str = Field(default="XAUUSD", pattern=r"^[A-Za-z0-9._:=^/-]{1,24}$")
    timeframe: Literal["1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w", "1M"] = "15m"
    source: Literal["csv"] = "csv"


def parse_csv(data: ImportRequest) -> KlineFrame:
    reader = csv.DictReader(io.StringIO(data.csv.lstrip("\ufeff")))
    required = {"time", "open", "high", "low", "close", "volume"}
    if not reader.fieldnames or len(reader.fieldnames) != 6 or set(reader.fieldnames) != required:
        raise ValueError("CSV 必须包含且仅包含 time,open,high,low,close,volume 六列。")
    bars = []
    previous = 0.0
    seconds = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800, "1M": 0}[data.timeframe]
    for index, row in enumerate(reader, 2):
        if len(bars) >= 500:
            raise ValueError("最多导入 500 根 K 线。")
        try:
            if None in row or any(v is None for v in row.values()):
                raise ValueError
            raw_time = row["time"]
            try:
                ts = float(raw_time)
                if ts > 100_000_000_000:
                    ts /= 1000
            except ValueError:
                dt = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                ts = dt.replace(tzinfo=timezone.utc).timestamp() if dt.tzinfo is None else dt.timestamp()
            o, h, l, c, v = (float(row[k]) for k in ("open", "high", "low", "close", "volume"))
            if not all(math.isfinite(x) for x in (ts, o, h, l, c, v)):
                raise ValueError
            if not 0 < l <= min(o, c) <= max(o, c) <= h <= 1e12 or not 0 <= v <= 1e18:
                raise ValueError
            end = ts + seconds
            if data.timeframe == "1M":
                dt = datetime.fromtimestamp(ts, timezone.utc)
                end = dt.replace(year=dt.year + (dt.month == 12), month=dt.month % 12 + 1, day=1).timestamp()
            if ts <= previous or end > time.time():
                raise ValueError
        except (ValueError, TypeError, KeyError, OverflowError):
            raise ValueError(f"第 {index} 行无效：请检查价格范围、成交量和时间；时间须升序且不重复，只接受已收盘 K 线。") from None
        previous = ts
        bars.append(KlineBar(seq=0, ts_open=ts * 1000, open=o, high=h, low=l, close=c, volume=v))
    if len(bars) < 50:
        raise ValueError("至少需要 50 根已收盘 K 线，以计算 EMA20 和 ATR14。")
    newest = [KlineBar(**{**asdict(b), "seq": i + 1}) for i, b in enumerate(reversed(bars))]
    return KlineFrame(data.symbol, data.timeframe, tuple(newest), compute_indicators(newest), int(time.time() * 1000))


def chart_data(frame: KlineFrame) -> dict:
    return {
        "symbol": frame.symbol,
        "timeframe": frame.timeframe,
        "bars": [
            {**asdict(b), "time": int(b.ts_open / 1000),
             "ema": float(e) if math.isfinite(e) else None,
             "atr": float(a) if math.isfinite(a) else None}
            for b, e, a in reversed(list(zip(frame.bars, frame.indicators.ema20, frame.indicators.atr14)))
        ],
    }


def restore_frame(chart):
    fields = KlineBar.__dataclass_fields__
    bars = tuple(KlineBar(**{k: v for k, v in b.items() if k in fields})
                 for b in reversed(chart["bars"]))
    if all("ema" in b and "atr" in b for b in chart["bars"]):
        # Preserve the original warm-up history instead of recomputing from
        # only the visible bars when the snapshot is later analyzed.
        indicators = IndicatorBundle(
            tuple(float(b["ema"]) if b["ema"] is not None else math.nan
                  for b in reversed(chart["bars"])),
            tuple(float(b["atr"]) if b["atr"] is not None else math.nan
                  for b in reversed(chart["bars"])),
        )
    else:
        indicators = compute_indicators(list(bars))
    return KlineFrame(chart["symbol"], chart["timeframe"], bars,
                      indicators, int(chart.get("captured_at", time.time() * 1000)))


def instrument_for_chart(chart):
    """Older/CSV snapshots have no independently verified instrument metadata."""
    if chart.get("instrument"):
        return dict(chart["instrument"])
    request = chart.get("request", {})
    source = chart["source"]
    venue = request.get("exchange", "") if source == "tradingview" else source
    return {"id": f"{source}:{venue}:{chart['symbol']}", "symbol": chart["symbol"],
            "asset_class": "unspecified", "venue": venue, "chain": None,
            "address": None, "quote_asset": "unspecified", "volume_unit": "provider_reported"}


def dataset_hash(chart):
    # Include the actual chart indicators too: PA must not silently recalculate
    # them with a shorter warm-up window when restoring the snapshot.
    values = {"schema": DATASET_VERSION, "source": chart["source"],
              "instrument": instrument_for_chart(chart), "symbol": chart["symbol"],
              "timeframe": chart["timeframe"], "bars": chart["bars"],
              "adjustment": chart.get("adjustment", "unspecified")}
    if chart.get("market_kind") not in (None, "continuous_spot"):
        values["market_kind"] = chart["market_kind"]
    encoded = json.dumps(values, sort_keys=True, ensure_ascii=True, allow_nan=False,
                         separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()
