"""Settings tables: seeding, round-trip with YAML, and changing ranking without code changes."""

import sqlite3

import pytest

from src import feedback, ingest, settings
from tests.conftest import EXAMPLE_CONFIG


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    feedback.init_db(c)
    yield c
    c.close()


def test_load_before_seed_fails(conn):
    with pytest.raises(RuntimeError, match="seed"):
        settings.load_config_from_db(conn)


def test_seed_round_trips_the_yaml_config(conn):
    assert settings.seed_from_yaml(conn, EXAMPLE_CONFIG) is True
    from_db = settings.load_config_from_db(conn)
    from_yaml = ingest.load_config(EXAMPLE_CONFIG)
    assert from_db.gates == from_yaml.gates
    assert from_db.signal_kinds == from_yaml.signal_kinds
    assert (from_db.min_value, from_db.renewal_k, from_db.top_n, from_db.money_cap) == (
        from_yaml.min_value, from_yaml.renewal_k, from_yaml.top_n, from_yaml.money_cap)
    key = lambda r: (r.opportunity_type, r.signal_name)  # noqa: E731
    assert sorted(from_db.rules, key=key) == pytest.approx(sorted(from_yaml.rules, key=key))


def test_seed_does_not_overwrite_without_force(conn):
    settings.seed_from_yaml(conn, EXAMPLE_CONFIG)
    settings.set_value(conn, "top_n", "7")
    assert settings.seed_from_yaml(conn, EXAMPLE_CONFIG) is False
    assert settings.load_config_from_db(conn).top_n == 7
    assert settings.seed_from_yaml(conn, EXAMPLE_CONFIG, force=True) is True
    assert settings.load_config_from_db(conn).top_n == 3


def test_policy_defaults_and_overrides(conn):
    settings.seed_from_yaml(conn, EXAMPLE_CONFIG)
    assert settings.load_policy(conn) == settings.Policy(offers_per_account=3, stale_days=14)
    settings.set_value(conn, "stale_days", "21")
    assert settings.load_policy(conn).stale_days == 21
    with pytest.raises(ValueError, match="unknown setting"):
        settings.set_value(conn, "colour", '"blue"')


def test_rule_changes_take_effect_on_next_load(conn):
    settings.seed_from_yaml(conn, EXAMPLE_CONFIG)

    def weight(cfg, otype, signal):
        return next(r.weight for r in cfg.rules
                    if r.opportunity_type == otype and r.signal_name == signal)

    before = weight(settings.load_config_from_db(conn), "expansion", "seat_utilization")
    settings.set_rule(conn, "expansion", "seat_utilization", weight=10.0)
    after = weight(settings.load_config_from_db(conn), "expansion", "seat_utilization")
    assert after > before    # normalized share of the type grew

    settings.set_rule(conn, "adoption", "seat_utilization", enabled=True)
    rule = next(r for r in settings.load_config_from_db(conn).rules
                if (r.opportunity_type, r.signal_name) == ("adoption", "seat_utilization"))
    assert rule.enabled


def test_set_rule_validates(conn):
    settings.seed_from_yaml(conn, EXAMPLE_CONFIG)
    with pytest.raises(ValueError, match="opportunity type"):
        settings.set_rule(conn, "nope", "arr", weight=1)
    with pytest.raises(ValueError, match="signal"):
        settings.set_rule(conn, "expansion", "nope", weight=1)
    with pytest.raises(ValueError, match="weight"):
        settings.set_rule(conn, "adoption", "arr")   # new rule without a weight
