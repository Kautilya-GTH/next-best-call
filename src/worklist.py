"""Render each rep's v2 worklist: accounts in priority order, offers with reasons and evidence.

Reasons come from fixed templates (no LLM). Each one cites the data behind it and
the date that data is from, so a rep can see why a suggestion is there.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from src.ingest import Account
from src.lifecycle import ActionRow
from src.products import Product
from src.recommend import AccountPlan, Offer

# PLACEHOLDER wording, one template per opportunity type.
REASONS: dict[str, str] = {
    "expansion": "{seat_utilization:.0f}% of {seats} {product} seats are in use; "
                 "account ARR ${arr:,.0f}.",
    "renewal": "Renews in {days} days; account ARR ${arr:,.0f}.",
    "adoption": "{product} usage score is {usage:.0f}/100 with {active} active users.",
}
DEFAULT_REASON = "{otype} opportunity on {product}; account ARR ${arr:,.0f}."
TOP_DRIVERS = 2


def reason(offer: Offer, account: Account, product: Product | None) -> str:
    """Plain-language reason for one offer, with its strongest signals."""
    text = REASONS.get(offer.opportunity_type, DEFAULT_REASON).format(
        otype=offer.opportunity_type,
        product=offer.product,
        arr=account.arr or 0.0,
        seats=(product.seats_purchased if product else account.seats_purchased) or 0,
        seat_utilization=product.seat_utilization if product else account.seat_utilization,
        days="unknown" if account.days_to_renewal is None else int(account.days_to_renewal),
        usage=((product.usage_score if product else account.usage_score) or 0.0),
        active=((product.active_users if product else account.active_users) or 0),
    )
    drivers = sorted(offer.type_score.contributions, key=lambda c: (-c[1], c[0]))[:TOP_DRIVERS]
    drivers = [d for d in drivers if d[1] > 0]
    if drivers:
        text += " Top drivers: " + ", ".join(f"{n} (+{v:.2f})" for n, v in drivers) + "."
    return text


def evidence(offer: Offer, as_of: date) -> str:
    parts = [f"account data as of {as_of.isoformat()}"]
    if offer.observed_on:
        parts.insert(0, f"{offer.product} usage snapshot {offer.observed_on}")
    return "Evidence: " + "; ".join(parts) + "."


def history_line(rows: list[ActionRow]) -> str:
    """Summarize earlier actions, e.g. a snooze that has expired."""
    if not rows:
        return ""
    bits = []
    for r in rows:
        if r.action == "snooze":
            bits.append(f"snoozed {r.acted_on} until {r.snooze_until}")
        elif r.action == "feedback":
            bits.append(f"feedback {r.acted_on}: {r.note}")
        else:
            bits.append(f"{r.action} {r.acted_on}")
    return "History: " + "; ".join(bits) + "."


def render_worklist(
    owner_id: str,
    plans: list[AccountPlan],
    accounts: dict[str, Account],
    products: dict[str, list[Product]],
    histories: dict[str, list[ActionRow]],
    as_of: date,
) -> str:
    lines = [f"# Next best calls: {owner_id} ({as_of.isoformat()})", ""]
    if not plans:
        return "\n".join(lines + ["_Nothing to action today._", ""])
    lines += ["| Rank | Account | Priority | Top offer |",
              "|-----:|---------|---------:|-----------|"]
    for p in plans:
        top = p.offers[0]
        lines.append(f"| {p.rank} | {p.account_id} | {p.priority:.3f} | "
                     f"{top.opportunity_type} ({top.product}) |")
    lines.append("")
    for p in plans:
        acc = accounts[p.account_id]
        by_name = {prod.product: prod for prod in products.get(p.account_id, [])}
        lines += [f"## {p.rank}. {p.account_id}", ""]
        for i, o in enumerate(p.offers, start=1):
            lines.append(f"{i}. **{o.opportunity_type} – {o.product}** "
                         f"(score {o.score:.3f}, id `{o.suggestion_id}`)")
            lines.append(f"   {reason(o, acc, by_name.get(o.product))}")
            lines.append(f"   {evidence(o, as_of)}")
            hist = history_line(histories.get(o.suggestion_id, []))
            if hist:
                lines.append(f"   {hist}")
        lines.append("")
    return "\n".join(lines)


def write_worklists(
    worklists: dict[str, list[AccountPlan]],
    accounts: list[Account],
    products: dict[str, list[Product]],
    histories: dict[str, list[ActionRow]],
    as_of: date,
    out_dir: Path,
) -> list[Path]:
    """Write out_dir/<owner_id>/worklist.md for every rep. Returns paths written."""
    by_id = {a.account_id: a for a in accounts}
    paths = []
    for owner_id in sorted(worklists):
        path = Path(out_dir) / owner_id / "worklist.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_worklist(owner_id, worklists[owner_id], by_id, products,
                                        histories, as_of), encoding="utf-8")
        paths.append(path)
    return paths
