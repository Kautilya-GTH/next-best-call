"""Command-line entry point.

v1 (account digest):
    python -m src.cli generate --seed 42 --out data/
    python -m src.cli digest   --data data/ --config config/weights.example.yaml \
                               --db nbc.sqlite --out out/ [--top-n 3]
    python -m src.cli feedback --db nbc.sqlite --account A0001 --owner O01 \
                               --action taken [--note "..."]

v2 (per-product worklists with a suggestion lifecycle):
    python -m src.cli settings seed --db nbc.sqlite --config config/weights.example.yaml
    python -m src.cli settings set-rule --db nbc.sqlite expansion seat_utilization --weight 2
    python -m src.cli recommend --data data/ --db nbc.sqlite --out out/ --as-of 2026-02-01
    python -m src.cli act --db nbc.sqlite --suggestion A0001:core:expansion --owner O01 \
                          --action snooze --days 30 --on 2026-02-01
    python -m src.cli dashboard --db nbc.sqlite --as-of 2026-03-01
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from data.generate_dummy import DEFAULT_SEED, write_dataset
from src import dashboard, feedback, ingest, lifecycle, products, ranking, scoring, settings
from src.digest import write_digests
from src.recommend import build_worklists, shown_rows
from src.worklist import write_worklists


def run_digest(
    data_dir: Path, config_path: Path, db_path: Path, out_dir: Path, top_n: int | None = None
) -> list[Path]:
    """Full pipeline: ingest -> score -> exclude feedback -> rank -> write digests."""
    config = ingest.load_config(config_path)
    accounts = ingest.load_accounts(data_dir / "accounts.csv")
    signals = ingest.load_signals(data_dir / "signals.csv")
    conn = feedback.connect(db_path)
    try:
        ingest.load_into_db(conn, accounts, signals)
        excluded = feedback.excluded_accounts(conn)
    finally:
        conn.close()
    scores = scoring.score_all(accounts, signals, config)
    ranked = ranking.rank_accounts(
        accounts, scores,
        top_n=top_n if top_n is not None else config.top_n,
        min_value=config.min_value,
        excluded=excluded,
    )
    return write_digests(ranked, accounts, out_dir)


def run_recommend(
    data_dir: Path,
    db_path: Path,
    out_dir: Path,
    as_of: date,
    config_path: Path | None = None,
) -> list[Path]:
    """v2 pipeline: settings -> ingest -> ownership sync -> hide handled -> rank -> worklists."""
    conn = feedback.connect(db_path)
    try:
        if config_path is not None:
            settings.seed_from_yaml(conn, config_path)  # no-op once seeded
        config = settings.load_config_from_db(conn)
        policy = settings.load_policy(conn)
        accounts = ingest.load_accounts(data_dir / "accounts.csv")
        signals = ingest.load_signals(data_dir / "signals.csv")
        prods = products.load_products(data_dir / "products.csv")
        ingest.load_into_db(conn, accounts, signals)
        products.load_into_db(conn, prods)
        lifecycle.sync_owners(conn)
        worklists = build_worklists(
            accounts, prods, signals, config,
            top_n=config.top_n,
            offers_per_account=policy.offers_per_account,
            hidden=lifecycle.hidden_suggestions(conn, as_of),
        )
        rows = shown_rows(worklists)
        lifecycle.record_shown(conn, rows, as_of)
        histories = {sid: lifecycle.history(conn, sid) for sid, *_ in rows}
    finally:
        conn.close()
    return write_worklists(worklists, accounts, prods, histories, as_of, out_dir)


def _date(text: str) -> date:
    return date.fromisoformat(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nbc", description="Next Best Call")
    sub = parser.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write seeded synthetic CSVs")
    g.add_argument("--seed", type=int, default=DEFAULT_SEED)
    g.add_argument("--out", type=Path, default=Path("data"))

    d = sub.add_parser("digest", help="score, rank and write digest.md per owner")
    d.add_argument("--data", type=Path, default=Path("data"))
    d.add_argument("--config", type=Path, default=Path("config/weights.example.yaml"))
    d.add_argument("--db", type=Path, default=Path("nbc.sqlite"))
    d.add_argument("--out", type=Path, default=Path("out"))
    d.add_argument("--top-n", type=int, default=None)

    f = sub.add_parser("feedback", help="record owner feedback for an account")
    f.add_argument("--db", type=Path, default=Path("nbc.sqlite"))
    f.add_argument("--account", required=True)
    f.add_argument("--owner", required=True)
    f.add_argument("--action", required=True, choices=feedback.ACTIONS)
    f.add_argument("--note", default="")

    st = sub.add_parser("settings", help="v2: view or change scoring settings in the database")
    st_sub = st.add_subparsers(dest="settings_cmd", required=True)
    seed = st_sub.add_parser("seed", help="copy a YAML config into the settings tables")
    seed.add_argument("--db", type=Path, default=Path("nbc.sqlite"))
    seed.add_argument("--config", type=Path, default=Path("config/weights.example.yaml"))
    seed.add_argument("--force", action="store_true", help="overwrite existing settings")
    show = st_sub.add_parser("show", help="print current settings")
    show.add_argument("--db", type=Path, default=Path("nbc.sqlite"))
    sv = st_sub.add_parser("set", help="set a scalar setting (value parsed as JSON)")
    sv.add_argument("--db", type=Path, default=Path("nbc.sqlite"))
    sv.add_argument("key")
    sv.add_argument("value")
    sr = st_sub.add_parser("set-rule", help="change a rule's weight or switch it on/off")
    sr.add_argument("--db", type=Path, default=Path("nbc.sqlite"))
    sr.add_argument("opportunity_type")
    sr.add_argument("signal_name")
    sr.add_argument("--weight", type=float, default=None)
    on_off = sr.add_mutually_exclusive_group()
    on_off.add_argument("--enable", dest="enabled", action="store_true", default=None)
    on_off.add_argument("--disable", dest="enabled", action="store_false")

    r = sub.add_parser("recommend", help="v2: write a ranked worklist per rep")
    r.add_argument("--data", type=Path, default=Path("data"))
    r.add_argument("--db", type=Path, default=Path("nbc.sqlite"))
    r.add_argument("--out", type=Path, default=Path("out"))
    r.add_argument("--config", type=Path, default=Path("config/weights.example.yaml"),
                   help="seeds the settings tables on first run only")
    r.add_argument("--as-of", type=_date, default=date.today())

    a = sub.add_parser("act", help="v2: accept, snooze, decline or comment on a suggestion")
    a.add_argument("--db", type=Path, default=Path("nbc.sqlite"))
    a.add_argument("--suggestion", required=True, help="account:product:opportunity_type")
    a.add_argument("--owner", required=True)
    a.add_argument("--action", required=True, choices=lifecycle.ACTIONS)
    a.add_argument("--deal", default=None, help="open deal id (required for accept)")
    a.add_argument("--days", type=int, default=None, choices=lifecycle.SNOOZE_DAYS)
    a.add_argument("--reason", default=None, choices=lifecycle.DECLINE_REASONS)
    a.add_argument("--note", default="")
    a.add_argument("--on", type=_date, default=date.today())

    db_ = sub.add_parser("dashboard", help="v2: manager adoption dashboard")
    db_.add_argument("--db", type=Path, default=Path("nbc.sqlite"))
    db_.add_argument("--as-of", type=_date, default=date.today())
    db_.add_argument("--out", type=Path, default=None, help="write markdown here instead")

    args = parser.parse_args(argv)
    if args.cmd == "generate":
        for p in write_dataset(args.out, args.seed):
            print(f"wrote {p}")
    elif args.cmd == "digest":
        for p in run_digest(args.data, args.config, args.db, args.out, args.top_n):
            print(f"wrote {p}")
    elif args.cmd == "feedback":
        conn = feedback.connect(args.db)
        try:
            feedback.record_feedback(conn, args.account, args.owner, args.action, args.note)
        finally:
            conn.close()
        print(f"recorded {args.action} for {args.account}")
    elif args.cmd == "settings":
        conn = feedback.connect(args.db)
        try:
            if args.settings_cmd == "seed":
                done = settings.seed_from_yaml(conn, args.config, force=args.force)
                print("seeded settings" if done else "settings already present (use --force)")
            elif args.settings_cmd == "show":
                print(settings.describe(conn))
            elif args.settings_cmd == "set":
                print(f"{args.key} = {settings.set_value(conn, args.key, args.value)}")
            else:
                settings.set_rule(conn, args.opportunity_type, args.signal_name,
                                  args.weight, args.enabled)
                print(f"updated rule {args.opportunity_type}/{args.signal_name}")
        finally:
            conn.close()
    elif args.cmd == "recommend":
        for p in run_recommend(args.data, args.db, args.out, args.as_of, args.config):
            print(f"wrote {p}")
    elif args.cmd == "act":
        conn = feedback.connect(args.db)
        try:
            row = lifecycle.record_action(
                conn, args.suggestion, args.owner, args.action, on=args.on,
                deal_id=args.deal, snooze_days=args.days, reason=args.reason, note=args.note)
        except ValueError as exc:
            parser.error(str(exc))
        finally:
            conn.close()
        print(f"recorded {row.action} on {row.suggestion_id}")
    elif args.cmd == "dashboard":
        conn = feedback.connect(args.db)
        try:
            text = dashboard.render(conn, args.as_of, settings.load_policy(conn).stale_days)
        finally:
            conn.close()
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding="utf-8")
            print(f"wrote {args.out}")
        else:
            print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
