"""v2 engine: per-product offers, ranked within each account, accounts ranked per rep.

For every (account, product, opportunity type) it scores an offer, drops offers
that don't apply or that a rep has already handled, ranks the rest inside each
account, then ranks accounts for each rep by the strength of their offers.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.ingest import Account, Config, RawValue, account_signal_values
from src.lifecycle import suggestion_id
from src.products import Product
from src.ranking import priority
from src.scoring import TypeScore, score_type

DEFAULT_PRODUCT = "account"  # used when an account has no products.csv rows


@dataclass(frozen=True)
class Offer:
    suggestion_id: str
    account_id: str
    product: str
    opportunity_type: str
    score: float
    type_score: TypeScore
    observed_on: str  # date of the product usage snapshot behind this offer ('' if none)


@dataclass(frozen=True)
class AccountPlan:
    owner_id: str
    rank: int
    account_id: str
    priority: float
    offers: tuple[Offer, ...]


def product_values(
    account: Account, product: Product | None, signals: dict[str, RawValue]
) -> dict[str, RawValue]:
    """Account-level signals with the product's own usage and seat utilization on top."""
    values = account_signal_values(account, signals)
    if product is not None:
        values["seat_utilization"] = repr(product.seat_utilization)
        values["usage_score"] = None if product.usage_score is None else repr(product.usage_score)
    return values


def score_offers(
    account: Account,
    products: list[Product],
    signals: dict[str, RawValue],
    config: Config,
) -> list[Offer]:
    """Every applicable offer for one account: not gated off and scoring above 0."""
    offers = []
    for product in products or [None]:
        name = product.product if product else DEFAULT_PRODUCT
        values = product_values(account, product, signals)
        for otype in config.opportunity_types:
            ts = score_type(values, otype, config)
            if ts.gated_off or ts.score <= 0:
                continue
            offers.append(Offer(suggestion_id(account.account_id, name, otype),
                                account.account_id, name, otype, ts.score, ts,
                                product.observed_on if product else ""))
    return offers


def rank_offers(offers: list[Offer]) -> list[Offer]:
    """Within one account: score desc, then product and type name for determinism."""
    return sorted(offers, key=lambda o: (-o.score, o.product, o.opportunity_type))


def build_worklists(
    accounts: list[Account],
    products: dict[str, list[Product]],
    signals: dict[str, dict[str, RawValue]],
    config: Config,
    *,
    top_n: int,
    offers_per_account: int,
    hidden: set[str] | frozenset[str] = frozenset(),
) -> dict[str, list[AccountPlan]]:
    """{owner_id: [AccountPlan, ...]} with at most top_n accounts per rep.

    Hidden suggestions are removed before ranking, so the next-best offer moves up
    and an account whose offers are all handled drops out of the list.
    """
    candidates: dict[str, list[tuple[float, str, tuple[Offer, ...]]]] = {}
    owners: set[str] = set()
    for acc in accounts:
        owners.add(acc.owner_id)
        if (acc.arr or 0.0) < config.min_value:
            continue
        offers = [o for o in score_offers(acc, products.get(acc.account_id, []),
                                          signals.get(acc.account_id, {}), config)
                  if o.suggestion_id not in hidden]
        if not offers:
            continue
        ranked = tuple(rank_offers(offers)[:offers_per_account])
        prio = priority(o.score for o in ranked)
        candidates.setdefault(acc.owner_id, []).append((prio, acc.account_id, ranked))

    result: dict[str, list[AccountPlan]] = {}
    for owner_id in sorted(owners):
        rows = sorted(candidates.get(owner_id, []), key=lambda r: (-r[0], r[1]))[:top_n]
        result[owner_id] = [AccountPlan(owner_id, i, aid, prio, offers)
                            for i, (prio, aid, offers) in enumerate(rows, start=1)]
    return result


def shown_rows(worklists: dict[str, list[AccountPlan]]) -> list[tuple[str, str, str, str, float]]:
    """Flatten worklists into rows for lifecycle.record_shown."""
    return [(o.suggestion_id, o.account_id, o.product, o.opportunity_type, o.score)
            for plans in worklists.values() for plan in plans for o in plan.offers]
