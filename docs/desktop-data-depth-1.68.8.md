# Desktop 1.68.8: full history and visible adaptive analysis windows

This desktop update fixes the CLI/harness path dropping the last completed candle after an exchange closes. The CLI now passes the raw response to the same session-aware snapshot builder as the desktop. TradingView's head candle no longer uses a repeating countdown to determine closure. Yahoo daily candles use the reported exchange trading session.

The default target remains 3000 closed candles. Sources first fetch sufficient history, including indicator warmup. Binance and OKX now paginate, retaining their existing 1000/300 **per-page** limits; subsequent refreshes reuse overlapping history. A-share daily lookback and minute density estimates are corrected. Yahoo daily/hourly lookbacks grow with the requested window, with a supported system-HTTP retry for the observed curl DNS failure.

When a source has fewer real candles, `general.auto_history_limit` defaults to true and the desktop, CLI, and AlphaGPT use the available closed candles. The UI and saved CLI/research data show both the requested and actual counts. Switching source, instrument, or timeframe restores the original target. The settings dialog's temporary source cap does not overwrite that target. Disabling automatic adjustment retains strict requested-count behavior. AlphaGPT research continues to require at least 300 closed candles.

Short history is different from a failed request: network errors, unfinished exchange pagination, inconsistent adjustment boundaries, duplicate pages, and missing intervals remain errors. No synthetic candles are added, and data from different continuous-contract definitions are not spliced together. Historical page downloads and cached forming candles are rechecked at the close boundary.

Real-data verification on 2026-12-02 (Asia/Shanghai) covered TradingView QQQ 5m and 600519 daily; Binance BTCUSDT 5m; OKX BTC-USDT and BTC-USDT-SWAP 5m; A-share 600519 daily and 5m; RB0 daily and 5m; Yahoo QQQ 5m/daily/30m and GC=F hourly/4h. Full-history cases reached 3000 closed candles. The public Sina RB0 5m response contained 1023 closed candles; Yahoo QQQ 30m contained 774. These two limitations are reported and adopted as actual windows under the enabled automatic policy.

Private settings, raw market snapshots, and authentication material remain outside the repository in local verification directories. This change belongs to the desktop branch; `main` remains the Vercel web application.
