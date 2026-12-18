"""Manager dashboard (v2): are reps using the suggestions, how fast, and why do they decline?"""

from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import date
from statistics import median


@dataclass(frozen=True)
class RepStats:
    owner_id: str
    shown: int
    acted: int
    accepted: int
    snoozed: int
    declined: int
    median_days_to_action: float | None
    stale: int
    feedback_notes: int

    @property
    def action_rate(self) -> float:
        return self.acted / self.shown if self.shown else 0.0


def rep_stats(conn: sqlite3.Connection, as_of: date, stale_days: int) -> list[RepStats]:
    """Per-rep usage metrics over every suggestion shown so far."""
    rows = conn.execute("""
        SELECT s.suggestion_id, s.owner_id, s.first_shown, s.last_shown,
               (SELECT MIN(a.acted_on) FROM suggestion_actions a
                 WHERE a.suggestion_id = s.suggestion_id AND a.action != 'feedback'),
               (SELECT a.action FROM suggestion_actions a
                 WHERE a.suggestion_id = s.suggestion_id AND a.action != 'feedback'
                 ORDER BY a.id DESC LIMIT 1),
               (SELECT COUNT(*) FROM suggestion_actions a
                 WHERE a.suggestion_id = s.suggestion_id AND a.action = 'feedback')
        FROM suggestions s
    """).fetchall()
    latest_run = max((r[3] for r in rows), default=None)
    per_owner: dict[str, list[tuple]] = {}
    for row in rows:
        per_owner.setdefault(row[1], []).append(row)

    out = []
    for owner_id in sorted(per_owner):
        items = per_owner[owner_id]
        acted = [r for r in items if r[4] is not None]
        days = [(date.fromisoformat(r[4]) - date.fromisoformat(r[2])).days for r in acted]
        last = Counter(r[5] for r in acted)
        # Stale: still on the rep's latest list, untouched, and first shown long enough ago.
        stale = sum(1 for r in items if r[4] is None and r[3] == latest_run
                    and (as_of - date.fromisoformat(r[2])).days >= stale_days)
        out.append(RepStats(
            owner_id=owner_id,
            shown=len(items),
            acted=len(acted),
            accepted=last["accept"],
            snoozed=last["snooze"],
            declined=last["decline"],
            median_days_to_action=median(days) if days else None,
            stale=stale,
            feedback_notes=sum(r[6] for r in items),
        ))
    return out


def decline_reasons(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    return conn.execute(
        "SELECT reason, COUNT(*) FROM suggestion_actions WHERE action = 'decline' "
        "GROUP BY reason ORDER BY COUNT(*) DESC, reason").fetchall()


def recent_feedback(conn: sqlite3.Connection, limit: int = 10) -> list[tuple[str, str, str, str]]:
    return conn.execute(
        "SELECT acted_on, owner_id, suggestion_id, note FROM suggestion_actions "
        "WHERE action = 'feedback' ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


def render(conn: sqlite3.Connection, as_of: date, stale_days: int) -> str:
    stats = rep_stats(conn, as_of, stale_days)
    lines = [f"# NBC manager dashboard ({as_of.isoformat()})", "",
             f"Stale = still on the latest list, first shown {stale_days}+ days ago, no action.",
             "",
             "| Rep | Shown | Acted | Action rate | Accepted | Snoozed | Declined | "
             "Median days to act | Stale | Feedback |",
             "|-----|------:|------:|------------:|---------:|--------:|---------:|"
             "-------------------:|------:|---------:|"]
    for s in stats:
        med = "–" if s.median_days_to_action is None else f"{s.median_days_to_action:g}"
        lines.append(f"| {s.owner_id} | {s.shown} | {s.acted} | {s.action_rate:.0%} | "
                     f"{s.accepted} | {s.snoozed} | {s.declined} | {med} | {s.stale} | "
                     f"{s.feedback_notes} |")
    if not stats:
        lines.append("| _no suggestions shown yet_ | | | | | | | | | |")
    lines += ["", "## Decline reasons", ""]
    reasons = decline_reasons(conn)
    lines += [f"- {r}: {n}" for r, n in reasons] or ["_None yet._"]
    lines += ["", "## Latest feedback", ""]
    notes = recent_feedback(conn)
    lines += [f"- {d} · {o} · `{sid}`: {n}" for d, o, sid, n in notes] or ["_None yet._"]
    lines.append("")
    return "\n".join(lines)
