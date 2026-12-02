---
version: 1
slug: "pa-agent-gui-main-window-py"
primary_target: "pa_agent/gui/main_window.py"
related_targets: ["pa_agent/gui/chart_widget.py","pa_agent/gui/theme/dark.qss"]
---

# Desktop workbench surface

Mode: Operate. Targets: pa_agent/gui/main_window.py, chart_widget.py, native chart workspace, theme.

## Direction contract

THESIS: A chart-first research terminal where real market data and AI reasoning share one workspace, with source settings and research destinations in a fixed left rail, chart controls close to their canvas, and analysis in a right inspector.

OWN-WORLD: User-pinned Webull/Futu trading UI: charcoal canvas, slightly lighter graphite toolbars, crisp dividers, restrained amber for selected controls/actions, green/red reserved for price direction. Windows Chinese sans, aligned numeric data, compact rectangular controls; no glow or decorative motion.

STORY: Choose source/instrument, fetch actual history, switch single/multi layout, inspect synchronized cursor and indicators, submit or follow AI analysis, open factor research/export/information without losing the chart.

FIRST VIEWPORT: Fixed compact navigation rail, source/market context header, main chart occupying the central majority with price and indicator strips, dedicated linked indicator panes, fixed right AI tabs; a second compact row holds analysis actions. Single and 2x2 views share the same selected primary chart.

FORM: seed: none (pinned). User: “参考Webull或者富途牛牛的界面风格”; “单主图＋指标副图，右侧查看 AI 分析”; latest binding correction: “可以选择单图或者多图，提供多周期数据获取，侧栏不需要可折叠”. The supplied screenshot pins the visual reference; direct native implementation is the Operate code-led path.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

## Acceptance

Preserve existing action entrypoints and actual-count behavior; add real causal MA/EMA/BOLL/VOL/MACD/RSI/KDJ/ATR/VWAP views, readable OHLC/time crosshair, zoom/pan/reset controls, per-panel timeframe acquisition and error/cancel states. Verify native renders at 1366x768, 1920x1080 and the user's large-screen/DPI context; evaluate 3000-bar rendering and repeated refresh resource stability. The screenshot is a reference, not a claim of four same-instrument live feeds before they are fetched.
