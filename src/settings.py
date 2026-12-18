"""Settings tables (v2): scoring weights and policy live in SQLite, not in code.

The YAML file seeds the tables once. After that the team changes weights or
policy with `nbc settings ...`, and the next run uses the new values without a
rebuild or a redeploy.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import yaml

from src.ingest import KINDS, Config, Rule, load_config, normalize_rule_weights

# Scalar settings and their defaults. Config scalars come from the YAML file;
# the v2-only policy values have the defaults below. All values are PLACEHOLDERS.
POLICY_DEFAULTS: dict[str, object] = {
    "offers_per_account": 3,   # offers shown under each account in a rep's list
    "stale_days": 14,          # an untouched suggestion older than this is "stale"
}
CONFIG_KEYS = ("min_value", "renewal_k", "money_cap", "top_n", "normalize_weights")


@dataclass(frozen=True)
class Policy:
    offers_per_account: int
    stale_days: int


def is_seeded(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT COUNT(*) FROM setting_rules").fetchone()[0] > 0


def seed_from_yaml(conn: sqlite3.Connection, config_path: Path, *, force: bool = False) -> bool:
    """Copy the YAML config into the settings tables.

    Does nothing if the tables already hold settings, unless force=True.
    Returns True when the tables were (re)written.
    """
    if is_seeded(conn) and not force:
        return False
    config = load_config(config_path)  # validates the file
    raw = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    raw_rules = raw.get("rules") or []  # un-normalized weights, as the team wrote them

    for table in ("settings", "setting_signals", "setting_offer_types", "setting_rules"):
        conn.execute(f"DELETE FROM {table}")
    scalars = {k: raw.get(k) for k in CONFIG_KEYS}
    scalars["top_n"] = config.top_n
    scalars["normalize_weights"] = config.normalize_weights
    for key, default in POLICY_DEFAULTS.items():
        scalars[key] = raw.get(key, default)
    conn.executemany("INSERT INTO settings VALUES (?, ?)",
                     [(k, json.dumps(v)) for k, v in sorted(scalars.items())])
    conn.executemany("INSERT INTO setting_signals VALUES (?, ?)",
                     sorted(config.signal_kinds.items()))
    conn.executemany("INSERT INTO setting_offer_types VALUES (?, ?)",
                     list(config.gates.items()))
    conn.executemany(
        "INSERT INTO setting_rules VALUES (?, ?, ?, ?)",
        [(str(r["opportunity_type"]), str(r["signal_name"]), float(r["weight"]),
          int(bool(r.get("enabled", True)))) for r in raw_rules],
    )
    conn.commit()
    return True


def _scalar(conn: sqlite3.Connection, key: str) -> object:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        if key in POLICY_DEFAULTS:
            return POLICY_DEFAULTS[key]
        raise KeyError(f"setting {key!r} is missing; run `nbc settings seed` first")
    return json.loads(row[0])


def load_config_from_db(conn: sqlite3.Connection) -> Config:
    """Build the scoring Config from the settings tables."""
    if not is_seeded(conn):
        raise RuntimeError("settings tables are empty; run `nbc settings seed` first")
    kinds = dict(conn.execute("SELECT signal_name, kind FROM setting_signals"))
    gates = dict(conn.execute(
        "SELECT opportunity_type, gate FROM setting_offer_types ORDER BY opportunity_type"))
    rules = [Rule(t, s, float(w), bool(e)) for t, s, w, e in conn.execute(
        "SELECT opportunity_type, signal_name, weight, enabled FROM setting_rules "
        "ORDER BY opportunity_type, signal_name")]
    normalize = bool(_scalar(conn, "normalize_weights"))
    money_cap = _scalar(conn, "money_cap")
    return Config(
        min_value=float(_scalar(conn, "min_value")),
        renewal_k=float(_scalar(conn, "renewal_k")),
        money_cap=None if money_cap is None else float(money_cap),
        top_n=int(_scalar(conn, "top_n")),
        normalize_weights=normalize,
        signal_kinds=kinds,
        gates=gates,
        rules=tuple(normalize_rule_weights(rules) if normalize else rules),
    )


def load_policy(conn: sqlite3.Connection) -> Policy:
    return Policy(
        offers_per_account=int(_scalar(conn, "offers_per_account")),
        stale_days=int(_scalar(conn, "stale_days")),
    )


def set_value(conn: sqlite3.Connection, key: str, value: str) -> object:
    """Set one scalar setting. `value` is parsed as JSON (e.g. 5, 2.5, true, null)."""
    if key not in CONFIG_KEYS and key not in POLICY_DEFAULTS:
        raise ValueError(f"unknown setting {key!r}")
    parsed = json.loads(value)
    conn.execute("INSERT INTO settings VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, json.dumps(parsed)))
    conn.commit()
    return parsed


def set_rule(
    conn: sqlite3.Connection,
    opportunity_type: str,
    signal_name: str,
    weight: float | None = None,
    enabled: bool | None = None,
) -> None:
    """Change (or add) one scoring rule. Validates the type and signal exist."""
    if conn.execute("SELECT 1 FROM setting_offer_types WHERE opportunity_type = ?",
                    (opportunity_type,)).fetchone() is None:
        raise ValueError(f"unknown opportunity type {opportunity_type!r}")
    kind = conn.execute("SELECT kind FROM setting_signals WHERE signal_name = ?",
                        (signal_name,)).fetchone()
    if kind is None or kind[0] not in KINDS:
        raise ValueError(f"unknown signal {signal_name!r}")
    current = conn.execute(
        "SELECT weight, enabled FROM setting_rules WHERE opportunity_type = ? AND signal_name = ?",
        (opportunity_type, signal_name)).fetchone()
    if current is None and weight is None:
        raise ValueError("a new rule needs a weight")
    new_weight = weight if weight is not None else current[0]
    new_enabled = enabled if enabled is not None else (bool(current[1]) if current else True)
    conn.execute(
        "INSERT INTO setting_rules VALUES (?, ?, ?, ?) "
        "ON CONFLICT(opportunity_type, signal_name) "
        "DO UPDATE SET weight = excluded.weight, enabled = excluded.enabled",
        (opportunity_type, signal_name, float(new_weight), int(new_enabled)))
    conn.commit()


def describe(conn: sqlite3.Connection) -> str:
    """Human-readable dump of every setting, for `nbc settings show`."""
    lines = ["settings:"]
    scalars = conn.execute("SELECT key, value FROM settings ORDER BY key")
    lines += [f"  {k} = {v}" for k, v in scalars]
    lines.append("rules (raw weights):")
    lines += [f"  {t:<12} {s:<22} weight={w:<6g} {'on' if e else 'off'}"
              for t, s, w, e in conn.execute(
                  "SELECT opportunity_type, signal_name, weight, enabled FROM setting_rules "
                  "ORDER BY opportunity_type, signal_name")]
    return "\n".join(lines)
