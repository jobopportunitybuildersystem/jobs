# SPDX-License-Identifier: AGPL-3.0-or-later
"""How much the AI was used this month, per service and model, with the cost where the
service reports it (OpenRouter does). There are no limits: paid models show a warning instead."""

from __future__ import annotations

from datetime import datetime


def _month_start(now: datetime | None = None) -> str:
    now = now or datetime.now()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")


def record(db, provider: str, model: str, task: str, tokens_in: int, tokens_out: int,
           cost: float | None, online: bool, ok: bool = True) -> None:
    db.write("INSERT INTO ai_usage (at, provider, model, task, tokens_in, tokens_out, cost, online, ok) "
             "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
             (datetime.now().isoformat(timespec="seconds"), provider, model, task, tokens_in, tokens_out,
              cost, int(online), int(ok)))


def month(db, now: datetime | None = None) -> dict:
    start = _month_start(now)
    total = db.row("SELECT count(*) AS requests, coalesce(sum(tokens_in), 0) AS tokens_in, "
                   "coalesce(sum(tokens_out), 0) AS tokens_out, sum(cost) AS cost, "
                   "coalesce(sum(online), 0) AS online, count(cost) AS with_cost "
                   "FROM ai_usage WHERE at >= ?", (start,))
    by = db.rows("SELECT provider, model, count(*) AS requests, coalesce(sum(tokens_in), 0) AS tokens_in, "
                 "coalesce(sum(tokens_out), 0) AS tokens_out, sum(cost) AS cost FROM ai_usage "
                 "WHERE at >= ? GROUP BY provider, model ORDER BY requests DESC", (start,))
    return {"since": start[:10], **total, "cost": round(total["cost"] or 0, 4), "by_model": by}
