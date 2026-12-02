# PA Agent Desktop

<!-- impeccable:product-schema 1 -->

## Platform

Native Windows desktop, PyQt6. The skill's web/iOS/Android platform catalog does not cover this existing desktop stack; retain native Windows controls and conventions.

## Users

William uses a Windows desktop to examine stocks, futures and cryptocurrency markets, obtain local-harness AI analysis, and research factors and historical strategies.

## Product Purpose

Unify real OHLCV data, price-action analysis, local Codex/WorkBuddy/Hermes access, external information and AlphaGPT research in one desktop workbench.

## Operating Context

Long market-analysis sessions, desktop mouse and keyboard, dense charts alongside readable AI results. The current application uses PyQt6 and pyqtgraph, and ships as an installer and a portable application. The main repository branch is a separate Vercel web application.

## Capabilities and Constraints

- Preserve configured sources, model settings, saved analysis, incremental review, export, information/MCP and AlphaGPT functionality.
- Retain the default 3000-closed-candle target and the user-authorized automatic adjustment to actual history availability, explicitly showing actual counts.
- Charts support single and multiple layouts with independent real timeframe acquisition. Sidebars remain fixed, per the user's latest clarification.
- New visual indicators are causal calculations over the selected snapshot and do not change the existing analysis engine's EMA20/ATR14 definitions or AI quality settings.
- Preserve the previous responsiveness improvements: worker-thread acquisition, bounded chart objects, incremental painting, and no decorative perpetual animation.
- No order execution is part of this redesign. Do not invent trades, positions, prices, account balances or news.

## Brand Commitments

The user requests the modern trading-workbench visual language of Webull / 富途牛牛, with the attached Futu reference. Retain PA Agent's identity and Chinese interface. TradingView-style chart interaction is a functional reference, not a requirement to embed proprietary TradingView software.

## Evidence on Hand

Existing implementation, saved real-data validation snapshots under `.local/data-depth-fix-20261202/`, and the user-supplied Futu screenshot. The pre-redesign installed baseline is 1.68.8. No fabricated testimonials or portfolio data are needed.

## Product Principles

1. The chart and its data state are the primary working surface.
2. Requested and actual market data must remain distinguishable.
3. Indicators, timeframe and source remain explicit in every panel.
4. Visual improvements preserve analysis and data semantics.
5. Repeated use should remain responsive over long sessions.
