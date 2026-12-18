"""v2 ranking: per-product offers, ranking inside accounts and across accounts, hidden offers."""

from pathlib import Path

import pytest

from src.products import Product, load_products
from src.recommend import build_worklists, score_offers
from tests.conftest import make_account


def prod(account_id, product, usage, seats=10, active=5, observed_on="2026-01-05"):
    return Product(account_id, product, seats, active, usage, observed_on)


def test_load_products_sorts_and_rejects_duplicates(tmp_path: Path):
    path = tmp_path / "products.csv"
    path.write_text("account_id,product,seats_purchased,active_users,usage_score,observed_on\n"
                    "A1,zeta,10,5,50,2026-01-01\nA1,alpha,0,3,,\n")
    loaded = load_products(path)
    assert [p.product for p in loaded["A1"]] == ["alpha", "zeta"]
    assert loaded["A1"][0].seat_utilization == 0.0      # 0 seats
    assert loaded["A1"][0].usage_score is None           # blank -> missing
    assert loaded["A1"][1].seat_utilization == 50.0
    path.write_text(path.read_text() + "A1,zeta,1,1,1,2026-01-01\n")
    with pytest.raises(ValueError):
        load_products(path)


def test_each_product_gets_its_own_offers(small_config):
    acc = make_account("A1")
    offers = score_offers(acc, [prod("A1", "core", 80), prod("A1", "forms", 20)], {},
                          small_config)
    gamma = {o.product: o.score for o in offers if o.opportunity_type == "gamma"}
    assert gamma == pytest.approx({"core": 0.8, "forms": 0.2})   # product usage, not account's
    assert {o.suggestion_id for o in offers} >= {"A1:core:gamma", "A1:forms:gamma"}


def test_gated_off_and_zero_offers_are_dropped(small_config):
    acc = make_account("A1")
    offers = score_offers(acc, [prod("A1", "core", 0)], {"gate_a": "false"}, small_config)
    types = {o.opportunity_type for o in offers}
    assert "alpha" not in types   # gate false
    assert "beta" not in types    # gate missing
    assert "gamma" not in types   # usage 0 -> score 0, doesn't fit


def test_account_without_products_scores_at_account_level(small_config):
    offers = score_offers(make_account("A1", usage_score=40.0), [], {}, small_config)
    assert [(o.product, o.opportunity_type) for o in offers] == [("account", "gamma")]
    assert offers[0].score == pytest.approx(0.4)


def _setup():
    accounts = [make_account("A1"), make_account("A2"), make_account("A3", owner_id="O02")]
    products = {
        "A1": [prod("A1", "core", 90), prod("A1", "forms", 60), prod("A1", "ops", 30)],
        "A2": [prod("A2", "core", 95)],
        "A3": [prod("A3", "core", 10)],
    }
    return accounts, products


def test_offers_ranked_in_account_and_accounts_ranked_per_rep(small_config):
    accounts, products = _setup()
    lists = build_worklists(accounts, products, {}, small_config, top_n=5, offers_per_account=2)
    o1 = lists["O01"]
    # A1 priority = 0.9 + 0.3*0.6 = 1.08 beats A2 = 0.95; only 2 offers per account
    assert [p.account_id for p in o1] == ["A1", "A2"]
    assert [o.product for o in o1[0].offers] == ["core", "forms"]
    assert o1[0].priority == pytest.approx(1.08)
    assert [p.account_id for p in lists["O02"]] == ["A3"]


def test_hidden_offer_is_removed_before_ranking_so_next_best_moves_up(small_config):
    accounts, products = _setup()
    lists = build_worklists(accounts, products, {}, small_config, top_n=5, offers_per_account=2,
                            hidden={"A1:core:gamma"})
    a1 = next(p for p in lists["O01"] if p.account_id == "A1")
    assert [o.product for o in a1.offers] == ["forms", "ops"]       # ops filled the gap
    assert [p.account_id for p in lists["O01"]] == ["A2", "A1"]      # A1 fell below A2


def test_account_with_every_offer_hidden_drops_out(small_config):
    accounts, products = _setup()
    lists = build_worklists(accounts, products, {}, small_config, top_n=5, offers_per_account=3,
                            hidden={"A3:core:gamma"})
    assert lists["O02"] == []


def test_top_n_and_min_value(small_config):
    accounts, products = _setup()
    accounts.append(make_account("A4", arr=10.0))
    products["A4"] = [prod("A4", "core", 100)]
    config = small_config.__class__(**{**small_config.__dict__, "min_value": 1000.0})
    lists = build_worklists(accounts, products, {}, config, top_n=1, offers_per_account=3)
    assert [p.account_id for p in lists["O01"]] == ["A1"]   # A4 under min_value, top_n=1
