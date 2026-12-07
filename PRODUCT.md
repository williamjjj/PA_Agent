# PA Agent Desktop

<!-- impeccable:product-schema 1 -->

## Platform

Native Windows desktop, PyQt6. The skill's web/iOS/Android platform catalog does not cover this existing desktop stack; retain native Windows controls and conventions.

## Users

William uses a Windows desktop to examine stocks, futures and cryptocurrency markets, obtain local-harness AI analysis, and compare its forecasts and suggestions with subsequent market data.

## Product Purpose

Unify real OHLCV data, simultaneous multi-timeframe price-action analysis, local agent access, external information, watchlists and auditable outcome tracking in one desktop workbench.

## Operating Context

Long market-analysis sessions, desktop mouse and keyboard, dense charts alongside readable AI results. The current application uses PyQt6 and pyqtgraph, and ships as an installer and a portable application. The main repository branch is a separate Vercel web application.

## Capabilities and Constraints

- Preserve configured sources, model settings, saved analysis, incremental review, export and information/MCP. AlphaGPT and Feishu notification components are retired by the user's explicit request; historical user files remain intact.
- Retain the default 3000-closed-candle target and the user-authorized automatic adjustment to actual history availability, explicitly showing actual counts.
- Charts support single and multiple layouts with independent real timeframe acquisition. Sidebars remain fixed, per the user's latest clarification.
- The approved layout has a home dashboard and separate analysis workspace. One fixed sidebar provides home, analysis, instrument news, review, settings and help; there is no duplicate top menu.
- One to six chosen timeframes run independently and concurrently, then receive a rules-based consistency/conflict summary. Each has its own real history window, result and audit trail.
- Official API presets and local Codex, WorkBuddy, Hermes, DeepSeek Harness and TRAE CLI are capability-aware. Unsupported model controls explain their limits. Keep actual model/effort/speed visible.
- MCP setup accepts pasted official instructions or configuration, discovers complete tools/resources, and compiles reusable read-only queries through the selected model. Automatic news uses those recipes without an extra model call on every refresh.
- Light, dark and system themes cover all application surfaces, including charts, dialogs, model output and grid controls.
- New visual indicators are causal calculations over the selected snapshot and do not change the existing analysis engine's EMA20/ATR14 definitions or AI quality settings.
- Preserve the previous responsiveness improvements: worker-thread acquisition, bounded chart objects, incremental painting, and no decorative perpetual animation.
- No order execution is part of this redesign. Do not invent trades, positions, prices, account balances or news.

## Brand Commitments

The user requests the modern trading-workbench visual language of Webull / 富途牛牛, with the attached Futu reference. Retain PA Agent's identity and Chinese interface. TradingView-style chart interaction is a functional reference, not a requirement to embed proprietary TradingView software.

## Evidence on Hand

Existing implementation, real-data validation snapshots, saved user analysis and the Futu reference. The December 8 overhaul starts from desktop 1.69.2, commit 4df4028. The user selected the dual-workspace structural proposal in `.impeccable/questions/terminal-v2.json`. All dashboard outcomes distinguish actual observations, estimates, pending and expired results.

## Product Principles

1. The chart and its data state are the primary working surface.
2. Requested and actual market data must remain distinguishable.
3. Indicators, timeframe and source remain explicit in every panel.
4. Visual improvements preserve analysis and data semantics.
5. Repeated use should remain responsive over long sessions.
