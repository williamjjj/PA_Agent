"""Lossless market-table prefixes with explicit, auditable incremental overlays."""
# ruff: noqa: RUF001 -- Chinese prompt punctuation is intentional.
from __future__ import annotations

import hashlib
import json


def _rows(table):
    return [line.split("\t") for line in table.splitlines()
            if "\t" in line and line.split("\t", 1)[0].isdigit()]


def _digest(tables):
    return hashlib.sha256(json.dumps(tables, ensure_ascii=False,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def build_market_context(frame, tables, *, previous=None, shift=0):
    """Return full data or verified row patches, always with all history in prompt."""
    matrices = [_rows(table) for table in tables]
    timestamps = [int(bar.ts_open) for bar in frame.bars]
    prefix = (f"## 共享行情完整数据\n品种:{frame.symbol} 周期:{frame.timeframe} "
              f"K线数量:{len(frame.bars)}；K1=最新已收盘，序号越大越早。\n\n"
              f"## OHLCV、EMA20 与 ATR14\n{tables[0]}\n\n"
              f"## 全部 K 线几何特征\n{tables[1]}")
    context = {"version": 1, "symbol": frame.symbol, "timeframe": frame.timeframe,
               "bar_timestamps": timestamps, "tables": list(tables), "prefix": prefix,
               "table_sha256": _digest(matrices), "mode": "full", "overlay_count": 0,
               "prefix_sha256": hashlib.sha256(prefix.encode("utf-8")).hexdigest(),
               "changed_rows": [len(rows) for rows in matrices]}
    if not previous:
        context["fallback_reason"] = "no_prior_verified_context"
        return context
    if (previous.get("version") != 1 or previous.get("symbol") != frame.symbol
            or previous.get("timeframe") != frame.timeframe or not 0 < shift < len(timestamps)
            or previous.get("bar_timestamps", [])[:-shift] != timestamps[shift:]):
        context["fallback_reason"] = "history_or_scope_mismatch"
        return context
    if previous.get("overlay_count", 0) >= 6:
        context["fallback_reason"] = "periodic_full_rebase"
        return context
    prior_tables = previous.get("tables", [])
    if len(prior_tables) != 2:
        context["fallback_reason"] = "missing_prior_tables"
        return context
    prior_rows = [_rows(table) for table in prior_tables]
    if (previous.get("table_sha256") != _digest(prior_rows)
            or previous.get("prefix_sha256") != hashlib.sha256(
                str(previous.get("prefix", "")).encode("utf-8")).hexdigest()
            or any(len(rows) != len(timestamps) for rows in [*matrices, *prior_rows])):
        context["fallback_reason"] = "prior_table_integrity_failed"
        return context
    updates, reconstructed = [], []
    for current_rows, old_rows in zip(matrices, prior_rows, strict=True):
        changed, rebuilt = [], []
        for index, row in enumerate(current_rows):
            baseline = [str(index + 1), *old_rows[index - shift][1:]] if index >= shift else None
            if baseline != row:
                changed.append(row)
            rebuilt.append(row if baseline != row else baseline)
        updates.append(changed)
        reconstructed.append(rebuilt)
    if _digest(reconstructed) != context["table_sha256"]:
        context["fallback_reason"] = "reconstruction_failed"
        return context
    if sum(len(rows) for rows in updates) > len(timestamps) // 2:
        context["fallback_reason"] = "large_history_revision"
        return context
    iteration = previous.get("overlay_count", 0) + 1
    overlay = (
        f"\n\n## 行情增量覆盖 {iteration}\n"
        "按出现顺序应用所有覆盖段，本段应用在上一段所得的当前表上。\n"
        f"本轮新增 {shift} 根：上一轮 K1→当前 K{shift + 1}，"
        f"上一轮每个 K 序号加 {shift}；移除新序号大于 {len(timestamps)} 的行。\n"
        "下列行用当前 K 序号完整替换对应行，未列出的行保留移位后的每个单元格。"
        "表头、数值精度和特征定义沿用完整基表；后续任务和输出只使用本轮当前 K 序号。\n"
        "### OHLCV、EMA20 与 ATR14 覆盖行\n"
        + "\n".join("\t".join(row) for row in updates[0])
        + "\n### 几何特征覆盖行\n"
        + "\n".join("\t".join(row) for row in updates[1])
        + f"\n本轮两表完整单元格 SHA256：{context['table_sha256']}"
    )
    context.update(prefix=previous["prefix"] + overlay, mode="cached_delta",
                   overlay_count=iteration, changed_rows=[len(rows) for rows in updates],
                   previous_table_sha256=previous["table_sha256"], shift=shift)
    context["prefix_sha256"] = hashlib.sha256(context["prefix"].encode("utf-8")).hexdigest()
    return context
