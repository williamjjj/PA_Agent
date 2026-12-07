---
version: 1
slug: desktop-terminal-v2
primary_target: pa_agent/gui/main_window.py
related_targets: [pa_agent/gui/terminal.py, pa_agent/gui/dashboard.py, pa_agent/gui/news_panel.py, pa_agent/gui/theme/palette.py]
---

# Desktop terminal v2

Mode: Operate. Native Windows PyQt6 + pyqtgraph; use Windows keyboard, font and scroll conventions.

THESIS: A home dashboard compares saved analysis with actual outcomes; a separate chart workspace performs independent simultaneous timeframe analysis. One fixed navigation rail links the two without repeating the menu bar.

OWN-WORLD: User-pinned Webull/Futu-style trading terminal. Graphite dark surfaces and neutral light surfaces share restrained amber actions, semantic green/red price direction, Chinese Windows sans and aligned numeric tables. Fixed sidebars, crisp dividers, no decorative perpetual animation.

STORY: Configure an official API or local harness, add sources by pasting MCP instructions, save a watchlist, open a symbol, select one to six timeframes, run each concurrently, inspect independent results and cross-timeframe differences, then review source-scoped outcomes. News refreshes automatically and is attached with time and origin. Export and offline help remain available.

FIRST VIEWPORT: Home shows outcome metrics with explicit denominators, recent per-market results and watchlist. Analysis shows source/market identity, actual history depth, selected timeframe progress, chart with indicators, current news status and right-side AI results. The approved structural proposal is `.impeccable/mocks/decision/dual-workspace.html`; it is a code-led critique reference, not an image comp.

FORM: seed: none (pinned). User pinned “参考Webull或者富途牛牛的界面风格” and selected “主页总览 + 独立分析工作区” in `.impeccable/questions/terminal-v2.json`. Light/dark/system requested; sidebars remain fixed. AlphaGPT and Feishu are intentionally removed. Grid settings refer to chart coordinates. No app icon change in this iteration.

QUALITY BAR: Readable 1366×768 and1920×1080 empty and complete states; actual model and immutable historic anchors; chart/AI text stays reachable through native scroll areas; no fabricated metrics; concurrent/cancel/partial-error paths work; current identity and theme remain visible; controls usable by keyboard.

FINISH: Independent fresh-context finish review with native screenshot evidence; merge approved system changes into DESIGN.md and .impeccable/design.json, preserving unaffected identity. No image generation existed for this code-led iteration, and no web detector runs against Qt.
