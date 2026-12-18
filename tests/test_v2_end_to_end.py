"""v2 through the CLI: deterministic worklists, lifecycle effects and the manager dashboard."""

import re
from datetime import date

from data.generate_dummy import write_dataset
from src import dashboard, feedback
from src.cli import main, run_recommend
from tests.conftest import EXAMPLE_CONFIG

OFFER_RE = re.compile(r"id `([^`]+)`")
ACCOUNT_RE = re.compile(r"^\| (\d+) \| (A\d{4}) \|", re.M)


def _run(tmp_path, name, as_of="2026-02-01", db=None, data=None):
    data = data or tmp_path / "data"
    if not (data / "products.csv").exists():
        write_dataset(data, seed=42)
    db = db or tmp_path / f"{name}.sqlite"
    out = tmp_path / name
    paths = run_recommend(data, db, out, date.fromisoformat(as_of), EXAMPLE_CONFIG)
    return data, db, out, paths


def _texts(out):
    return {p.relative_to(out).as_posix(): p.read_text() for p in sorted(out.rglob("*.md"))}


def test_v2_is_deterministic_and_bounded(tmp_path):
    _, _, o1, paths = _run(tmp_path, "r1")
    _, _, o2, _ = _run(tmp_path, "r2")
    assert _texts(o1) == _texts(o2)
    assert len(paths) == 5
    for p in paths:
        text = p.read_text()
        accounts = [m.group(2) for m in ACCOUNT_RE.finditer(text)]
        assert len(accounts) == len(set(accounts)) <= 3
        for section in text.split("\n## ")[1:]:
            assert len(OFFER_RE.findall(section)) <= 3


def test_actions_change_the_next_worklist(tmp_path):
    data, db, out, paths = _run(tmp_path, "day1")
    text = paths[0].read_text()
    owner = paths[0].parent.name
    first, second = OFFER_RE.findall(text)[:2]

    assert main(["act", "--db", str(db), "--suggestion", first, "--owner", owner,
                 "--action", "snooze", "--days", "30", "--on", "2026-02-01"]) == 0
    assert main(["act", "--db", str(db), "--suggestion", second, "--owner", owner,
                 "--action", "accept", "--deal", "D-1", "--on", "2026-02-02"]) == 0

    _, _, _, later = _run(tmp_path, "day9", as_of="2026-02-09", db=db, data=data)
    shown = set(OFFER_RE.findall("".join(p.read_text() for p in later)))
    assert first not in shown and second not in shown

    _, _, _, back = _run(tmp_path, "day40", as_of="2026-03-12", db=db, data=data)
    all_text = "".join(p.read_text() for p in back)
    assert second not in set(OFFER_RE.findall(all_text))     # accepted stays hidden
    assert first in set(OFFER_RE.findall(all_text))           # snooze over: it's back
    assert "History: snoozed 2026-02-01 until 2026-03-03" in all_text


def test_dashboard_reports_usage(tmp_path):
    _, db, _, paths = _run(tmp_path, "d")
    owner = paths[0].parent.name
    sid = OFFER_RE.findall(paths[0].read_text())[0]
    main(["act", "--db", str(db), "--suggestion", sid, "--owner", owner,
          "--action", "decline", "--reason", "bad_timing", "--on", "2026-02-04"])
    conn = feedback.connect(db)
    stats = {s.owner_id: s for s in dashboard.rep_stats(conn, date(2026, 2, 20), 14)}
    assert stats[owner].declined == 1
    assert stats[owner].median_days_to_action == 3
    assert stats[owner].stale == stats[owner].shown - 1
    text = dashboard.render(conn, date(2026, 2, 20), 14)
    conn.close()
    assert "- bad_timing: 1" in text


def test_settings_change_without_code_change_reorders(tmp_path):
    data, db, _, before = _run(tmp_path, "s1")
    assert main(["settings", "set-rule", "--db", str(db), "adoption", "usage_score",
                 "--disable"]) == 0
    assert main(["settings", "set-rule", "--db", str(db), "adoption",
                 "feature_adoption_pct", "--disable"]) == 0
    _, _, _, after = _run(tmp_path, "s2", db=db, data=data)
    assert ":adoption" not in "".join(p.read_text() for p in after)
    assert ":adoption" in "".join(p.read_text() for p in before)
