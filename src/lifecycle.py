"""Suggestion lifecycle (v2): accept, snooze, decline and feedback.

Visibility rules, applied BEFORE ranking so the next-best suggestion moves up:
    accept   -> hidden for good (must be linked to a deal)
    decline  -> hidden for good (must give a reason)
    snooze   -> hidden until the snooze date, then returns with its history
    feedback -> never hides anything; it is input for tuning
The latest accept/snooze/decline on a suggestion decides its state.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

ACTIONS = ("accept", "snooze", "decline", "feedback")
STATE_ACTIONS = ("accept", "snooze", "decline")
SNOOZE_DAYS = (30, 60, 90)
DECLINE_REASONS = (  # PLACEHOLDER reason list
    "not_relevant", "bad_timing", "already_in_progress", "customer_not_interested", "other",
)


def suggestion_id(account_id: str, product: str, opportunity_type: str) -> str:
    return f"{account_id}:{product}:{opportunity_type}"


@dataclass(frozen=True)
class ActionRow:
    suggestion_id: str
    owner_id: str
    action: str
    acted_on: str
    deal_id: str | None
    snooze_until: str | None
    reason: str | None
    note: str


def record_action(
    conn: sqlite3.Connection,
    suggestion: str,
    owner_id: str,
    action: str,
    *,
    on: date,
    deal_id: str | None = None,
    snooze_days: int | None = None,
    reason: str | None = None,
    note: str = "",
) -> ActionRow:
    """Validate and store one action. Raises ValueError when a required field is missing."""
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {ACTIONS}, got {action!r}")
    if conn.execute("SELECT 1 FROM suggestions WHERE suggestion_id = ?",
                    (suggestion,)).fetchone() is None:
        raise ValueError(f"unknown suggestion {suggestion!r}; it must be shown before acting on it")
    snooze_until = None
    if action == "accept" and not deal_id:
        raise ValueError("accept must be linked to an open deal (deal_id)")
    if action == "snooze":
        if snooze_days not in SNOOZE_DAYS:
            raise ValueError(f"snooze_days must be one of {SNOOZE_DAYS}")
        snooze_until = (on + timedelta(days=snooze_days)).isoformat()
    if action == "decline" and reason not in DECLINE_REASONS:
        raise ValueError(f"decline needs a reason from {DECLINE_REASONS}")
    if action == "feedback" and not note.strip():
        raise ValueError("feedback needs a note")
    row = ActionRow(suggestion, owner_id, action, on.isoformat(),
                    deal_id if action == "accept" else None, snooze_until,
                    reason if action == "decline" else None, note)
    conn.execute(
        "INSERT INTO suggestion_actions (suggestion_id, owner_id, action, acted_on, deal_id, "
        "snooze_until, reason, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (row.suggestion_id, row.owner_id, row.action, row.acted_on, row.deal_id,
         row.snooze_until, row.reason, row.note))
    conn.commit()
    return row


def hidden_suggestions(conn: sqlite3.Connection, as_of: date) -> set[str]:
    """Suggestions that must not be shown on `as_of` (accepted, declined, or still snoozed)."""
    hidden = set()
    latest = conn.execute(f"""
        SELECT a.suggestion_id, a.action, a.snooze_until
        FROM suggestion_actions a
        WHERE a.action IN {STATE_ACTIONS}
          AND a.id = (SELECT MAX(b.id) FROM suggestion_actions b
                      WHERE b.suggestion_id = a.suggestion_id
                        AND b.action IN {STATE_ACTIONS})
    """)
    for sid, action, until in latest:
        if action in ("accept", "decline") or (action == "snooze" and until > as_of.isoformat()):
            hidden.add(sid)
    return hidden


def history(conn: sqlite3.Connection, suggestion: str) -> list[ActionRow]:
    """All actions on a suggestion, oldest first."""
    return [ActionRow(*r) for r in conn.execute(
        "SELECT suggestion_id, owner_id, action, acted_on, deal_id, snooze_until, reason, note "
        "FROM suggestion_actions WHERE suggestion_id = ? ORDER BY id", (suggestion,))]


def record_shown(
    conn: sqlite3.Connection,
    rows: list[tuple[str, str, str, str, float]],
    as_of: date,
) -> None:
    """Upsert shown suggestions: (suggestion_id, account_id, product, opportunity_type, score).

    The owner is not stored here; `sync_owners` keeps it equal to the account owner.
    """
    day = as_of.isoformat()
    conn.executemany(
        "INSERT INTO suggestions (suggestion_id, account_id, product, opportunity_type, owner_id, "
        "first_shown, last_shown, last_score) "
        "VALUES (?, ?, ?, ?, (SELECT owner_id FROM accounts WHERE account_id = ?), ?, ?, ?) "
        "ON CONFLICT(suggestion_id) DO UPDATE SET last_shown = excluded.last_shown, "
        "last_score = excluded.last_score",
        [(sid, aid, prod, otype, aid, day, day, score) for sid, aid, prod, otype, score in rows])
    conn.commit()


def sync_owners(conn: sqlite3.Connection) -> int:
    """Automatic ownership: every suggestion belongs to its account's current owner.

    Returns the number of suggestions whose owner changed.
    """
    cur = conn.execute("""
        UPDATE suggestions
        SET owner_id = (SELECT owner_id FROM accounts
                        WHERE accounts.account_id = suggestions.account_id)
        WHERE owner_id IS NOT (SELECT owner_id FROM accounts
                               WHERE accounts.account_id = suggestions.account_id)
          AND EXISTS (SELECT 1 FROM accounts WHERE accounts.account_id = suggestions.account_id)
    """)
    conn.commit()
    return cur.rowcount
