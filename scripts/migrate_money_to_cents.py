"""One-off migration: convert money attributes from dollars to integer cents.

Why this exists
---------------
The money attributes were introduced in two generations: first as float/dollar
values (``products[].price``, ``lineItems[].pricePerUnit``, ``lineItems[].subtotal``,
order ``totalAmount``, campaign ``totalRevenue``), then as integer cents
(``priceCents``, ``pricePerUnitCents``, ``subtotalCents``, ``totalAmountCents``,
``totalRevenueCents``). Rows written before the cents attributes existed still
carry the dollar generation, so this script converts them in place.

Per-row rules (all money is converted with ``dollars_to_cents``):

* catalogs: each product with ``priceCents`` unset gets ``priceCents`` from
  ``price``; ``price`` is dropped once the cents attribute exists.
* orders: each line's ``pricePerUnit`` becomes ``pricePerUnitCents`` and
  ``subtotal`` becomes ``subtotalCents`` (computed from
  ``pricePerUnitCents * quantity`` when the dollar subtotal is absent); the
  order's ``totalAmount`` becomes ``totalAmountCents`` (from the dollar
  ``totalAmount`` when present, else the sum of the line subtotals).
* campaigns: ``totalRevenue`` becomes ``totalRevenueCents``.

The writes are plain updates, so the script is idempotent: a re-run finds
nothing left to migrate and updates zero rows.

Usage (dev first, then prod):
    uv run python scripts/migrate_money_to_cents.py
    uv run python scripts/migrate_money_to_cents.py --verify

``--verify`` writes nothing and exits non-zero while any row still carries a
legacy money attribute, so it can gate the cutover of the readers.
"""

from __future__ import annotations

import argparse
import os
import sys
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, Iterator, List, Tuple

import boto3

ScanResult = Tuple[int, int]


def dollars_to_cents(raw: Any) -> int:
    """Convert a dollar amount to integer cents, rounding half up.

    Rejects booleans (``True`` is not a price), non-finite values, and
    negative amounts.
    """
    if isinstance(raw, bool):
        raise ValueError("bool is not a money value")
    dec = Decimal(str(raw))
    if not dec.is_finite():
        raise ValueError(f"non-finite money value: {raw!r}")
    cents = int((dec * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if cents < 0:
        raise ValueError(f"negative money value: {raw!r}")
    return cents


def scan_all(table: Any) -> Iterator[Dict[str, Any]]:
    """Yield every item in the table, following pagination."""
    last_key: Dict[str, Any] | None = None
    while True:
        params: Dict[str, Any] = {}
        if last_key:
            params["ExclusiveStartKey"] = last_key
        response = table.scan(**params)
        yield from response.get("Items", [])
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return


def _migrate_product(product: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """Set ``priceCents`` from ``price`` and drop ``price``; report whether it changed."""
    if "price" not in product:
        return product, False
    migrated = dict(product)
    if migrated.get("priceCents") is None and migrated["price"] is not None:
        migrated["priceCents"] = dollars_to_cents(migrated["price"])
    del migrated["price"]
    return migrated, True


def migrate_catalog_products(products: List[Any]) -> Tuple[List[Any], bool]:
    """Migrate every product dict in a catalog's ``products`` list."""
    migrated: List[Any] = []
    changed = False
    for product in products:
        if not isinstance(product, dict):
            migrated.append(product)
            continue
        new_product, product_changed = _migrate_product(product)
        migrated.append(new_product)
        if product_changed:
            changed = True
    return migrated, changed


def migrate_catalog_item(item: Dict[str, Any], table: Any, apply: bool) -> bool:
    """Rewrite one catalog row's products; return whether it needed migration."""
    products = item.get("products")
    if not isinstance(products, list):
        return False
    migrated_products, changed = migrate_catalog_products(products)
    if not changed:
        return False
    if apply:
        table.update_item(
            Key={"catalogId": item["catalogId"]},
            UpdateExpression="SET products = :products",
            ExpressionAttributeValues={":products": migrated_products},
        )
    return True


def catalog_is_legacy(item: Dict[str, Any]) -> bool:
    """A catalog row is legacy while any product still carries ``price``."""
    products = item.get("products")
    if not isinstance(products, list):
        return False
    _, changed = migrate_catalog_products(products)
    return changed


def _migrate_line_item(line: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """Migrate one order line's ``pricePerUnit`` and ``subtotal`` to cents."""
    migrated, price_changed = _migrate_price_per_unit(line)
    migrated, subtotal_changed = _migrate_subtotal(migrated)
    return migrated, price_changed or subtotal_changed


def _migrate_price_per_unit(line: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """Set ``pricePerUnitCents`` from ``pricePerUnit`` and drop ``pricePerUnit``."""
    if "pricePerUnit" not in line:
        return line, False
    migrated = dict(line)
    if migrated.get("pricePerUnitCents") is None and migrated["pricePerUnit"] is not None:
        migrated["pricePerUnitCents"] = dollars_to_cents(migrated["pricePerUnit"])
    del migrated["pricePerUnit"]
    return migrated, True


def _subtotal_cents_for(line: Dict[str, Any]) -> int | None:
    """Resolve a line's money to cents, or None when the line has no money."""
    if line.get("subtotal") is not None:
        return dollars_to_cents(line["subtotal"])
    if line.get("pricePerUnitCents") is not None:
        return int(line["pricePerUnitCents"]) * int(line.get("quantity", 0))
    return None


def _line_needs_subtotal_migration(line: Dict[str, Any]) -> bool:
    return "subtotal" in line or (line.get("subtotalCents") is None and line.get("pricePerUnitCents") is not None)


def _migrate_subtotal(line: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """Set ``subtotalCents`` and drop ``subtotal`` when the line is not yet in cents."""
    if not _line_needs_subtotal_migration(line):
        return line, False
    migrated = dict(line)
    if migrated.get("subtotalCents") is None:
        cents = _subtotal_cents_for(migrated)
        if cents is not None:
            migrated["subtotalCents"] = cents
    if "subtotal" in migrated:
        del migrated["subtotal"]
    return migrated, True


def _migrate_line_items(line_items: Any) -> Tuple[Any, bool]:
    """Migrate every dict line in an order's ``lineItems`` value."""
    if not isinstance(line_items, list):
        return line_items, False
    migrated: List[Any] = []
    changed = False
    for line in line_items:
        if not isinstance(line, dict):
            migrated.append(line)
            continue
        new_line, line_changed = _migrate_line_item(line)
        migrated.append(new_line)
        if line_changed:
            changed = True
    return migrated, changed


def _subtotal_cents_sum(migrated_lines: Any) -> int:
    """Sum the cents already resolved on a migrated line-items value."""
    if not isinstance(migrated_lines, list):
        return 0
    return sum(
        int(line["subtotalCents"])
        for line in migrated_lines
        if isinstance(line, dict) and line.get("subtotalCents") is not None
    )


def _compute_total_cents(item: Dict[str, Any], migrated_lines: Any) -> int:
    """Resolve an order's total to cents from ``totalAmount`` or the line subtotals."""
    if item.get("totalAmount") is not None:
        return dollars_to_cents(item["totalAmount"])
    return _subtotal_cents_sum(migrated_lines)


def _order_total_cents(item: Dict[str, Any], migrated_lines: Any) -> int:
    """Keep an existing ``totalAmountCents``; otherwise compute one."""
    if item.get("totalAmountCents") is not None:
        return int(item["totalAmountCents"])
    return _compute_total_cents(item, migrated_lines)


def _order_update(item: Dict[str, Any], migrated_lines: Any, total_cents: int) -> Tuple[str, Dict[str, Any]]:
    """Build the update expression and values for one order row."""
    if isinstance(migrated_lines, list):
        expression = "SET lineItems = :li, totalAmountCents = :tot"
        values: Dict[str, Any] = {":li": migrated_lines, ":tot": total_cents}
    else:
        expression = "SET totalAmountCents = :tot"
        values = {":tot": total_cents}
    if "totalAmount" in item:
        expression = f"{expression} REMOVE totalAmount"
    return expression, values


def migrate_order_item(item: Dict[str, Any], table: Any, apply: bool) -> bool:
    """Rewrite one order row's lines and total; return whether it needed migration."""
    line_items = item.get("lineItems")
    migrated_lines, lines_changed = _migrate_line_items(line_items)
    if not lines_changed and "totalAmount" not in item:
        return False
    total_cents = _order_total_cents(item, migrated_lines)
    if apply:
        expression, values = _order_update(item, migrated_lines, total_cents)
        table.update_item(
            Key={"campaignId": item["campaignId"], "orderId": item["orderId"]},
            UpdateExpression=expression,
            ExpressionAttributeValues=values,
        )
    return True


def order_is_legacy(item: Dict[str, Any]) -> bool:
    """An order row is legacy while any line carries dollars or ``totalAmount`` remains."""
    _, lines_changed = _migrate_line_items(item.get("lineItems"))
    return lines_changed or "totalAmount" in item


def _campaign_key(item: Dict[str, Any]) -> Dict[str, Any]:
    return {"profileId": item["profileId"], "campaignId": item["campaignId"]}


def _migrate_campaign_revenue(item: Dict[str, Any], table: Any, apply: bool) -> bool:
    """Convert ``totalRevenue`` to ``totalRevenueCents`` on one campaign row."""
    if apply:
        table.update_item(
            Key=_campaign_key(item),
            UpdateExpression="SET totalRevenueCents = :rev REMOVE totalRevenue",
            ExpressionAttributeValues={":rev": dollars_to_cents(item["totalRevenue"])},
        )
    return True


def migrate_campaign_item(item: Dict[str, Any], table: Any, apply: bool) -> bool:
    """Drop ``totalRevenue`` from one campaign row, converting it when possible."""
    if "totalRevenue" not in item:
        return False
    if item.get("totalRevenueCents") is None and item["totalRevenue"] is not None:
        return _migrate_campaign_revenue(item, table, apply)
    if apply:
        table.update_item(Key=_campaign_key(item), UpdateExpression="REMOVE totalRevenue")
    return True


def campaign_is_legacy(item: Dict[str, Any]) -> bool:
    """A campaign row is legacy while ``totalRevenue`` is still present."""
    return "totalRevenue" in item


def _migrate_table(table: Any, item_migrator: Any, apply: bool) -> ScanResult:
    """Scan a table and migrate every row it reports as needing it."""
    scanned = 0
    updated = 0
    for item in scan_all(table):
        scanned += 1
        if item_migrator(item, table, apply):
            updated += 1
    return scanned, updated


def _verify_table(table: Any, legacy_checker: Any) -> int:
    """Count the rows a checker still reports as legacy."""
    remaining = sum(1 for item in scan_all(table) if legacy_checker(item))
    return remaining


TableTarget = Tuple[str, Any, Any, Any]


def _table_targets(
    dynamodb: Any, catalogs_name: str | None, orders_name: str | None, campaigns_name: str | None
) -> List[TableTarget]:
    """Build the (label, table, migrator, legacy-checker) tuples for configured tables."""
    targets: List[TableTarget] = []
    if catalogs_name:
        targets.append(("catalogs", dynamodb.Table(catalogs_name), migrate_catalog_item, catalog_is_legacy))
    if orders_name:
        targets.append(("orders", dynamodb.Table(orders_name), migrate_order_item, order_is_legacy))
    if campaigns_name:
        targets.append(("campaigns", dynamodb.Table(campaigns_name), migrate_campaign_item, campaign_is_legacy))
    return targets


def _verify_all(targets: List[TableTarget]) -> int:
    """Report and total the legacy rows across every target table."""
    remaining = 0
    for label, table, _, legacy_checker in targets:
        count = _verify_table(table, legacy_checker)
        print(f"{label}: {count} rows still carry legacy money attributes")
        remaining += count
    return remaining


def _migrate_all(targets: List[TableTarget]) -> None:
    """Migrate every target table, reporting per-table counts."""
    for label, table, item_migrator, _ in targets:
        scanned, updated = _migrate_table(table, item_migrator, True)
        print(f"Scanned {scanned} {label}; migrated {updated}")


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--verify",
        action="store_true",
        help="report rows still carrying legacy money attributes without writing anything",
    )
    args = parser.parse_args(argv)

    catalogs_name = os.getenv("CATALOGS_TABLE_NAME")
    orders_name = os.getenv("ORDERS_TABLE_NAME")
    campaigns_name = os.getenv("CAMPAIGNS_TABLE_NAME")
    if not catalogs_name and not orders_name:
        raise RuntimeError("neither CATALOGS_TABLE_NAME nor ORDERS_TABLE_NAME is set; aborting migration")

    targets = _table_targets(boto3.resource("dynamodb"), catalogs_name, orders_name, campaigns_name)
    if args.verify:
        return 1 if _verify_all(targets) else 0
    _migrate_all(targets)
    return 0


if __name__ == "__main__":
    sys.exit(main())
