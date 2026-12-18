"""Per-product usage (v2). One account can own several products; each gets its own suggestions."""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from src.ingest import _opt_float, _opt_int


@dataclass(frozen=True)
class Product:
    account_id: str
    product: str
    seats_purchased: int | None
    active_users: int | None
    usage_score: float | None
    observed_on: str  # ISO date of the usage snapshot ('' when unknown)

    @property
    def seat_utilization(self) -> float:
        """Percent of this product's seats in use, capped at 100; 0 when seats are 0/missing."""
        if not self.seats_purchased or self.seats_purchased <= 0 or self.active_users is None:
            return 0.0
        return min(100.0, 100.0 * self.active_users / self.seats_purchased)


def load_products(path: Path) -> dict[str, list[Product]]:
    """Read products.csv into {account_id: [Product, ...]} sorted by product name.

    Raises ValueError on a duplicate (account_id, product) pair.
    """
    out: dict[str, list[Product]] = {}
    seen: set[tuple[str, str]] = set()
    with Path(path).open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            key = (row["account_id"].strip(), row["product"].strip())
            if key in seen:
                raise ValueError(f"duplicate product row: {key}")
            seen.add(key)
            out.setdefault(key[0], []).append(Product(
                account_id=key[0],
                product=key[1],
                seats_purchased=_opt_int(row.get("seats_purchased")),
                active_users=_opt_int(row.get("active_users")),
                usage_score=_opt_float(row.get("usage_score")),
                observed_on=(row.get("observed_on") or "").strip(),
            ))
    return {aid: sorted(rows, key=lambda p: p.product) for aid, rows in out.items()}


def load_into_db(conn: sqlite3.Connection, products: dict[str, list[Product]]) -> None:
    """Replace the products table (for SQL inspection)."""
    conn.execute("DELETE FROM products")
    conn.executemany(
        "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?)",
        [(p.account_id, p.product, p.seats_purchased, p.active_users, p.usage_score,
          p.observed_on) for rows in products.values() for p in rows],
    )
    conn.commit()
