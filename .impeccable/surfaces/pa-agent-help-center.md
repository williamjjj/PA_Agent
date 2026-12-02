---
version: 1
slug: pa-agent-help-center
primary_target: pa_agent/gui/help_dialog.py
related_targets: [pa_agent/gui/help_topics.py, pa_agent/gui/main_window.py]
---

# Desktop help center

Mode: Read within the established native Windows workbench. User request: 整体删除演示模式，改成帮助，提供详细使用指南和常见问题解答。

Purpose: help a user finish setup, acquire real data, perform analysis and research, and resolve common problems while keeping the working window usable.

Direction: inherit DESIGN.md graphite surfaces, amber selection and native Chinese UI typography. A nonmodal help window contains a search field, grouped topic navigation, readable scrollable text, text-size controls and concrete data/log folder actions. Documentation is bundled locally and available offline. No replacement visual world or image assets are needed.

Coverage: remove the desktop replay menus, hidden controls, timers and state branches; remove the AlphaGPT synthetic example entry. Preserve actual saved records, live/incremental analysis, current-market research and export. Explain actual capabilities and limitations from source; synthetic unit-test fixtures are not a desktop mode.

Acceptance: F1 and help-menu entries open the same nonmodal window; topic and body search, empty search, internal links and text-size controls work; normal analysis does not start when reading help. Inspect 1040×730 and 780×560 views and keep body text/controls usable. Bundled EXE must contain the help modules and omit the removed replay module. Preserve existing design tokens and visual rules; remove obsolete documentation of the retired replay feature.
