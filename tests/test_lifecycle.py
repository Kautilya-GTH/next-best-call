"""Suggestion lifecycle: validation, hiding rules, snooze return with history, ownership."""

import sqlite3
from datetime import date

import pytest

from src import feedback, ingest, lifecycle
from tests.conftest import make_account

D0 = date(2026, 2, 1)
SID = "A0001:core:expansion"


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    feedback.init_db(c)
    ingest.load_into_db(c, [make_account("A0001", owner_id="O01")], {})
    lifecycle.record_shown(c, [(SID, "A0001", "core", "expansion", 0.9)], D0)
    yield c
    c.close()


def act(conn, action, on=D0, **kw):
    return lifecycle.record_action(conn, SID, "O01", action, on=on, **kw)


def test_accept_requires_a_deal(conn):
    with pytest.raises(ValueError, match="deal"):
        act(conn, "accept")
    act(conn, "accept", deal_id="D-1")
    assert SID in lifecycle.hidden_suggestions(conn, date(2030, 1, 1))  # hidden for good


def test_decline_requires_known_reason(conn):
    with pytest.raises(ValueError, match="reason"):
        act(conn, "decline")
    with pytest.raises(ValueError):
        act(conn, "decline", reason="meh")
    act(conn, "decline", reason="bad_timing")
    assert SID in lifecycle.hidden_suggestions(conn, date(2030, 1, 1))


@pytest.mark.parametrize("days", [None, 7, 45])
def test_snooze_only_30_60_90(conn, days):
    with pytest.raises(ValueError, match="snooze_days"):
        act(conn, "snooze", snooze_days=days)


def test_snooze_hides_until_date_then_returns_with_history(conn):
    row = act(conn, "snooze", snooze_days=30)
    assert row.snooze_until == "2026-03-03"
    assert SID in lifecycle.hidden_suggestions(conn, date(2026, 3, 2))
    assert SID not in lifecycle.hidden_suggestions(conn, date(2026, 3, 3))   # back on the date
    assert [h.action for h in lifecycle.history(conn, SID)] == ["snooze"]


def test_feedback_never_hides_and_needs_a_note(conn):
    with pytest.raises(ValueError, match="note"):
        act(conn, "feedback")
    act(conn, "feedback", note="wrong product")
    assert lifecycle.hidden_suggestions(conn, D0) == set()


def test_latest_state_action_wins(conn):
    act(conn, "snooze", snooze_days=30)
    act(conn, "decline", on=date(2026, 3, 10), reason="not_relevant")
    act(conn, "feedback", on=date(2026, 3, 11), note="fine")   # feedback doesn't override
    assert SID in lifecycle.hidden_suggestions(conn, date(2026, 12, 31))


def test_unknown_suggestion_and_action_rejected(conn):
    with pytest.raises(ValueError, match="unknown suggestion"):
        lifecycle.record_action(conn, "A9:x:y", "O01", "feedback", on=D0, note="x")
    with pytest.raises(ValueError):
        act(conn, "taken")


def test_record_shown_keeps_first_shown_and_updates_last(conn):
    lifecycle.record_shown(conn, [(SID, "A0001", "core", "expansion", 0.5)], date(2026, 2, 9))
    row = conn.execute("SELECT first_shown, last_shown, last_score, owner_id FROM suggestions"
                       ).fetchone()
    assert row == ("2026-02-01", "2026-02-09", 0.5, "O01")


def test_ownership_follows_account_owner(conn):
    ingest.load_into_db(conn, [make_account("A0001", owner_id="O07")], {})
    assert lifecycle.sync_owners(conn) == 1
    assert conn.execute("SELECT owner_id FROM suggestions").fetchone() == ("O07",)
    assert lifecycle.sync_owners(conn) == 0   # idempotent
