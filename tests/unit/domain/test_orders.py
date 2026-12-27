"""Exhaustive unit tests for the pure Orders domain rules (``src.domain.orders``).

No boto3 and no moto here on purpose: the module under test is pure Python,
so every rule is exercised directly -- happy paths, refusals, boundary
values, and the exact error codes the handlers surface. The contracts mirror
``lib/validation.js``, ``lib/line_items.js``, and ``update_order_fn.js``;
money stays integer cents end to end, and every branch has a test here so
line AND branch coverage pins at 100%.
"""

import json
import uuid
from datetime import datetime
from typing import Any, Callable

import pytest

from src.domain import orders
from src.utils.errors import AppError, ErrorCode

ACTOR = "ACCOUNT#actor-1"
NOW_ISO = "2026-01-15T10:30:00Z"
OID = "66666666-7777-8888-9999-aaaaaaaaaaaa"

CATALOG: list[dict[str, Any]] = [
    {"productId": "P1", "productName": "Kernels", "priceCents": 1000},
    {"productId": "P2", "productName": "Batteries", "priceCents": 250},
]


def _expect_app_error(error_code: str, call: Callable[[], Any]) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``error_code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == error_code
    return raised.value


def _incoming_line(product_id: str, quantity: int, **extra: Any) -> dict[str, Any]:
    """One incoming LineItemInput, with optional extra fields."""
    line: dict[str, Any] = {"productId": product_id, "quantity": quantity}
    line.update(extra)
    return line


def _stored_line(
    line_item_id: str,
    product_id: str,
    quantity: int,
    *,
    fulfilled: int = 0,
    price: int = 1000,
) -> dict[str, Any]:
    """One stored line item in the shape the orders table carries."""
    return {
        "lineItemId": line_item_id,
        "productId": product_id,
        "productName": f"Product {product_id}",
        "quantity": quantity,
        "pricePerUnitCents": price,
        "subtotalCents": price * quantity,
        "fulfilledQuantity": fulfilled,
    }


def _assert_uuid(value: Any) -> None:
    """The value must parse as a UUID -- every minted id is a bare UUID string."""
    uuid.UUID(str(value))


class TestConstants:
    def test_vocabulary(self) -> None:
        assert orders.CONFIRMED_STATUS == "CONFIRMED"
        assert orders.PUBLIC_ORDER_SOURCE == "PUBLIC"
        assert orders.VALID_FULFILLMENT_MODES == frozenset({"NONE", "CONSUME_SCOUT_CUSTODY"})
        assert orders.SCOUT_CUSTODY_SOURCE == "SCOUT_CUSTODY"
        assert orders.FULFILLMENT_RECORD_TYPE == "FULFILLMENT"


class TestValidateCustomerName:
    def test_trims_and_keeps_text(self) -> None:
        assert orders.validate_customer_name("  Jane Buyer  ") == "Jane Buyer"

    def test_rejects_blank(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_customer_name(""))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_customer_name("   "))

    def test_rejects_non_string(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_customer_name(None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_customer_name(42))


class TestValidatePhone:
    def test_none_and_blank_mean_not_provided(self) -> None:
        assert orders.validate_phone(None) is None
        assert orders.validate_phone("") is None
        assert orders.validate_phone("   ") is None

    def test_ten_digits_get_the_country_code(self) -> None:
        assert orders.validate_phone("5551234567") == "+15551234567"

    def test_separators_are_dropped(self) -> None:
        assert orders.validate_phone("(555) 123-4567") == "+15551234567"
        assert orders.validate_phone("555.123.4567") == "+15551234567"

    def test_eleven_digits_starting_with_one_lose_the_country_code(self) -> None:
        assert orders.validate_phone("15551234567") == "+15551234567"
        assert orders.validate_phone("+1 (555) 123-4567") == "+15551234567"

    def test_rejects_wrong_digit_counts(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_phone("555123456"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_phone("55512345678"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_phone("23456789012"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_phone("abc"))

    def test_rejects_non_string(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_phone(5551234567))


class TestValidateAddress:
    def _address(self, **overrides: Any) -> dict[str, Any]:
        base: dict[str, Any] = {"street": "12 Main St", "city": "Austin", "state": "TX", "zipCode": "78701"}
        base.update(overrides)
        return base

    def test_none_means_not_provided(self) -> None:
        assert orders.validate_address(None) is None

    def test_accepts_and_cleans_a_full_address(self) -> None:
        assert orders.validate_address(self._address(street=" 12 Main St ", zipCode=" 78701 ")) == {
            "street": "12 Main St",
            "city": "Austin",
            "state": "TX",
            "zipCode": "78701",
        }

    def test_accepts_zip_plus_four(self) -> None:
        assert orders.validate_address(self._address(zipCode="78701-2345"))["zipCode"] == "78701-2345"

    def test_rejects_non_object(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_address("12 Main St"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_address(42))

    def test_rejects_missing_fields(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_address({}))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: orders.validate_address({"city": "Austin", "state": "TX", "zipCode": "78701"}),
        )

    def test_rejects_blank_and_non_string_fields(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_address(self._address(street="   ")))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_address(self._address(city=None)))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_address(self._address(state=5)))

    def test_rejects_bad_zip_codes(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_address(self._address(zipCode="7870")))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_address(self._address(zipCode="787012")))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_address(self._address(zipCode="abcdef")))


class TestValidateOrderDate:
    def test_returns_the_trimmed_original(self) -> None:
        assert orders.validate_order_date("  2026-01-15T10:30:00Z  ") == "2026-01-15T10:30:00Z"

    def test_accepts_offsets_and_naive_instants(self) -> None:
        assert orders.validate_order_date("2026-01-15T10:30:00+05:00") == "2026-01-15T10:30:00+05:00"
        assert orders.validate_order_date("2026-01-15T10:30:00") == "2026-01-15T10:30:00"

    def test_rejects_blank_and_non_string(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_order_date(""))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_order_date("   "))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_order_date(None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_order_date(datetime(2026, 1, 15)))

    def test_rejects_unparseable_strings(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_order_date("tomorrow"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_order_date("2026-13-45T99:99:99"))


class TestBuildOrderSortKey:
    def test_canonicalizes_the_instant_and_appends_the_id(self) -> None:
        assert orders.build_order_sort_key("2026-01-15T10:30:00+05:00", OID) == f"2026-01-15T05:30:00.000000Z#{OID}"

    def test_sorts_by_true_instant_regardless_of_input_offset(self) -> None:
        # 09:00+05:00 is 04:00Z -- an EARLIER instant than 05:00Z, even
        # though its literal string would sort later. The canonical UTC
        # sort key makes lexical order match chronological order.
        earlier = orders.build_order_sort_key("2026-01-15T09:00:00+05:00", "aaa")
        later = orders.build_order_sort_key("2026-01-15T05:00:00+00:00", "bbb")
        assert earlier < later

    def test_ties_break_on_the_order_id(self) -> None:
        first = orders.build_order_sort_key("2026-01-15T00:00:00Z", "aaa")
        second = orders.build_order_sort_key("2026-01-15T00:00:00+00:00", "bbb")
        assert first < second

    def test_rejects_invalid_dates(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.build_order_sort_key("yesterday", OID))


class TestValidateStatusTransition:
    def _public_order(self, status: str | None = None) -> dict[str, Any]:
        order: dict[str, Any] = {"orderSource": "PUBLIC"}
        if status is not None:
            order["status"] = status
        return order

    def test_omitted_status_leaves_it_untouched(self) -> None:
        assert orders.validate_status_transition({"customerName": "Jane"}, self._public_order()) is None

    def test_rejects_an_explicit_null(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: orders.validate_status_transition({"status": None}, self._public_order())
        )

    def test_rejects_any_status_other_than_confirmed(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: orders.validate_status_transition({"status": "NEW"}, self._public_order())
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: orders.validate_status_transition({"status": "VOIDED"}, self._public_order()),
        )

    def test_rejects_when_the_existing_order_is_absent(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: orders.validate_status_transition({"status": "CONFIRMED"}, None)
        )

    def test_rejects_non_public_orders(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: orders.validate_status_transition({"status": "CONFIRMED"}, {"orderSource": "SELLER"}),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: orders.validate_status_transition({"status": "CONFIRMED"}, {})
        )

    def test_rejects_an_already_confirmed_order(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: orders.validate_status_transition({"status": "CONFIRMED"}, self._public_order("CONFIRMED")),
        )

    def test_returns_confirmed_for_the_valid_transition(self) -> None:
        assert orders.validate_status_transition({"status": "CONFIRMED"}, self._public_order("NEW")) == "CONFIRMED"
        assert orders.validate_status_transition({"status": "CONFIRMED"}, self._public_order()) == "CONFIRMED"


class TestValidateFulfillmentMode:
    def test_none_means_no_custody_draw(self) -> None:
        assert orders.validate_fulfillment_mode(None) == "NONE"

    def test_accepts_both_modes(self) -> None:
        assert orders.validate_fulfillment_mode("NONE") == "NONE"
        assert orders.validate_fulfillment_mode("CONSUME_SCOUT_CUSTODY") == "CONSUME_SCOUT_CUSTODY"

    def test_rejects_unknown_and_non_string_modes(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_fulfillment_mode("SCOUT_CUSTODY"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_fulfillment_mode("consume_scout_custody"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: orders.validate_fulfillment_mode(5))


def _enrich(
    line_items: Any,
    *,
    custody: dict[str, int] | None = None,
    consume: bool = False,
    catalog: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]], dict[str, int]]:
    """Run enrich_new_line_items with the shared fixtures baked in."""
    return orders.enrich_new_line_items(
        line_items,
        catalog if catalog is not None else CATALOG,
        custody_by_product=custody if custody is not None else {},
        consume_custody=consume,
        actor_account_id=ACTOR,
        now_iso=NOW_ISO,
    )


class TestEnrichNewLineItemsShape:
    def test_rejects_empty_and_non_list_inputs(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich([]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich(None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich("P1"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich({"productId": "P1", "quantity": 1}))

    def test_rejects_non_object_items(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich(["P1"]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich([None]))

    def test_rejects_bad_quantities(self) -> None:
        for bad in (0, -1, True, False, 1.5, "2", None):
            _expect_app_error(ErrorCode.INVALID_INPUT, lambda bad=bad: _enrich([_incoming_line("P1", bad)]))  # type: ignore[list-item]

    def test_rejects_bad_product_ids(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich([{"quantity": 1}]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich([_incoming_line("", 1)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich([_incoming_line(None, 1)]))  # type: ignore[arg-type]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich([_incoming_line(5, 1)]))  # type: ignore[arg-type]

    def test_rejects_products_missing_from_the_catalog(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _enrich([_incoming_line("P9", 1)]))

    def test_rejects_products_without_a_valid_price(self) -> None:
        for bad_price in (None, -1, 10.5, True, "1000"):
            catalog = [{"productId": "P1", "productName": "Kernels", "priceCents": bad_price}]
            _expect_app_error(
                ErrorCode.INVALID_INPUT, lambda catalog=catalog: _enrich([_incoming_line("P1", 1)], catalog=catalog)
            )

    def test_accepts_a_zero_price_product(self) -> None:
        catalog = [{"productId": "P1", "productName": "Freebie", "priceCents": 0}]
        lines, total, _, _ = _enrich([_incoming_line("P1", 3)], catalog=catalog)
        assert lines[0]["subtotalCents"] == 0
        assert total == 0

    def test_catalog_entries_without_usable_ids_are_skipped(self) -> None:
        catalog = [{"productName": "Ghost", "priceCents": 100}, {"productId": "", "priceCents": 100}, *CATALOG]
        lines, total, _, _ = _enrich([_incoming_line("P1", 1)], catalog=catalog)
        assert lines[0]["pricePerUnitCents"] == 1000
        assert total == 1000


class TestEnrichMoneyMath:
    def test_computes_subtotals_and_the_exact_integer_total(self) -> None:
        lines, total, fulfillments, consumed = _enrich([_incoming_line("P1", 2), _incoming_line("P2", 3)])
        assert [line["subtotalCents"] for line in lines] == [2000, 750]
        assert total == 2750
        assert fulfillments == []
        assert consumed == {}
        assert [line["fulfilledQuantity"] for line in lines] == [0, 0]

    def test_captures_name_and_price_from_the_catalog(self) -> None:
        lines, _, _, _ = _enrich([_incoming_line("P2", 1)])
        assert lines[0]["productName"] == "Batteries"
        assert lines[0]["pricePerUnitCents"] == 250
        assert lines[0]["quantity"] == 1

    def test_mints_a_unique_uuid_line_item_id_per_line(self) -> None:
        lines, _, _, _ = _enrich([_incoming_line("P1", 1), _incoming_line("P1", 2), _incoming_line("P2", 1)])
        for line in lines:
            _assert_uuid(line["lineItemId"])
        ids = {line["lineItemId"] for line in lines}
        assert len(ids) == 3

    def test_never_mutates_the_caller_s_catalog_or_custody(self) -> None:
        custody = {"P1": 5}
        catalog = list(CATALOG)
        _enrich([_incoming_line("P1", 2)], custody=custody, consume=True, catalog=catalog)
        assert custody == {"P1": 5}
        assert catalog == CATALOG


class TestEnrichCustodyConsumption:
    def test_draws_custody_across_lines_of_the_same_product(self) -> None:
        lines, _, fulfillments, consumed = _enrich(
            [_incoming_line("P1", 2), _incoming_line("P1", 2)], custody={"P1": 5}, consume=True
        )
        assert [line["fulfilledQuantity"] for line in lines] == [2, 2]
        assert len(fulfillments) == 2
        assert consumed == {"P1": 4}

    def test_a_short_custody_draws_what_is_left_and_never_blocks(self) -> None:
        lines, total, fulfillments, consumed = _enrich([_incoming_line("P1", 5)], custody={"P1": 3}, consume=True)
        assert lines[0]["fulfilledQuantity"] == 3
        assert lines[0]["quantity"] == 5  # the order itself is never blocked
        assert len(fulfillments) == 1
        assert fulfillments[0]["quantity"] == 3
        assert consumed == {"P1": 3}
        assert total == 5000

    def test_zero_and_negative_custody_draw_nothing(self) -> None:
        lines, _, fulfillments, consumed = _enrich([_incoming_line("P1", 2)], custody={}, consume=True)
        assert lines[0]["fulfilledQuantity"] == 0
        assert fulfillments == []
        assert consumed == {}
        lines, _, fulfillments, consumed = _enrich([_incoming_line("P1", 2)], custody={"P1": -4}, consume=True)
        assert lines[0]["fulfilledQuantity"] == 0
        assert fulfillments == []
        assert consumed == {}

    def test_tracks_remaining_per_product_across_mixed_lines(self) -> None:
        lines, _, fulfillments, consumed = _enrich(
            [_incoming_line("P1", 3), _incoming_line("P2", 5), _incoming_line("P1", 2)],
            custody={"P1": 4, "P2": 2},
            consume=True,
        )
        assert [line["fulfilledQuantity"] for line in lines] == [3, 2, 1]
        assert len(fulfillments) == 3
        assert consumed == {"P1": 4, "P2": 2}

    def test_fulfillment_entries_carry_the_full_audit_shape(self) -> None:
        lines, _, fulfillments, _ = _enrich([_incoming_line("P1", 2)], custody={"P1": 5}, consume=True)
        entry = fulfillments[0]
        _assert_uuid(entry["fulfillmentId"])
        _assert_uuid(entry["movementId"])
        assert entry["lineItemId"] == lines[0]["lineItemId"]
        assert entry["productId"] == "P1"
        assert entry["quantity"] == 2
        assert entry["source"] == "SCOUT_CUSTODY"
        assert entry["recordType"] == "FULFILLMENT"
        assert entry["reversalOfFulfillmentId"] is None
        assert entry["occurredAt"] == NOW_ISO
        assert entry["actorAccountId"] == ACTOR

    def test_consume_false_never_draws_even_with_custody_available(self) -> None:
        lines, _, fulfillments, consumed = _enrich([_incoming_line("P1", 2)], custody={"P1": 5}, consume=False)
        assert lines[0]["fulfilledQuantity"] == 0
        assert fulfillments == []
        assert consumed == {}


def _reconcile(
    existing: list[dict[str, Any]],
    incoming: Any,
    catalog: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Run reconcile_updated_line_items with the shared fixtures baked in."""
    return orders.reconcile_updated_line_items(existing, incoming, catalog if catalog is not None else CATALOG)


class TestReconcileInputShape:
    def test_rejects_empty_and_non_list_inputs(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _reconcile([], []))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _reconcile([], None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _reconcile([], "P1"))

    def test_rejects_non_object_items(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _reconcile([], ["P1"]))

    def test_rejects_bad_quantities_and_products(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _reconcile([], [_incoming_line("P1", 0)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _reconcile([], [_incoming_line("P1", True)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _reconcile([], [_incoming_line("P9", 1)]))
        catalog = [{"productId": "P1", "priceCents": -5}]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _reconcile([], [_incoming_line("P1", 1)], catalog=catalog))


class TestReconcileIdentity:
    def test_replaces_a_line_by_its_line_item_id(self) -> None:
        existing = [_stored_line("L1", "P1", 2)]
        merged, total = _reconcile(existing, [_incoming_line("P1", 3, lineItemId="L1")])
        assert merged == [
            {
                "lineItemId": "L1",
                "productId": "P1",
                "productName": "Kernels",
                "quantity": 3,
                "pricePerUnitCents": 1000,
                "subtotalCents": 3000,
                "fulfilledQuantity": 0,
            }
        ]
        assert total == 3000

    def test_reprices_from_the_current_catalog(self) -> None:
        existing = [_stored_line("L1", "P1", 2, price=1000)]
        catalog = [{"productId": "P1", "productName": "Kernels", "priceCents": 1500}]
        merged, total = _reconcile(existing, [_incoming_line("P1", 2, lineItemId="L1")], catalog=catalog)
        assert merged[0]["pricePerUnitCents"] == 1500
        assert merged[0]["subtotalCents"] == 3000
        assert total == 3000

    def test_an_unknown_line_item_id_is_rejected(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: _reconcile([_stored_line("L1", "P1", 2)], [_incoming_line("P1", 1, lineItemId="L9")]),
        )

    def test_a_line_item_id_without_a_stored_match_is_rejected(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: _reconcile([_stored_line_no_id("P1", 2)], [_incoming_line("P1", 1, lineItemId="L1")]),
        )

    def test_referencing_the_same_existing_line_twice_conflicts(self) -> None:
        existing = [_stored_line("L1", "P1", 2), _stored_line("L2", "P2", 1)]
        incoming = [_incoming_line("P1", 1), _incoming_line("P1", 2, lineItemId="L1")]
        _expect_app_error(ErrorCode.CONFLICT, lambda: _reconcile(existing, incoming))

    def test_falls_back_to_product_id_when_no_line_item_id_is_supplied(self) -> None:
        existing = [_stored_line("L1", "P1", 2, fulfilled=1)]
        merged, total = _reconcile(existing, [_incoming_line("P1", 3)])
        assert merged[0]["lineItemId"] == "L1"  # identity preserved
        assert merged[0]["fulfilledQuantity"] == 1
        assert merged[0]["quantity"] == 3
        assert total == 3000

    def test_falls_back_to_the_first_unconsumed_line_of_a_product(self) -> None:
        existing = [_stored_line("L1", "P1", 2), _stored_line("L2", "P1", 4, fulfilled=2)]
        merged, _ = _reconcile(existing, [_incoming_line("P1", 1), _incoming_line("P1", 2)])
        assert [line["lineItemId"] for line in merged] == ["L1", "L2"]
        assert [line["fulfilledQuantity"] for line in merged] == [0, 2]

    def test_a_stored_line_with_no_identity_at_all_is_dropped_when_unfulfilled(self) -> None:
        existing = [{"quantity": 2, "fulfilledQuantity": 0}]
        merged, total = _reconcile(existing, [_incoming_line("P1", 1)])
        assert len(merged) == 1
        assert total == 1000

    def test_an_incoming_line_without_a_product_id_is_rejected(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: _reconcile([], [{"quantity": 1}]))

    def test_a_stored_line_without_an_id_gets_a_fresh_one_when_replaced(self) -> None:
        existing = [_stored_line_no_id("P1", 2, fulfilled=1)]
        merged, _ = _reconcile(existing, [_incoming_line("P1", 3)])
        _assert_uuid(merged[0]["lineItemId"])
        assert merged[0]["fulfilledQuantity"] == 1


def _stored_line_no_id(product_id: str, quantity: int, *, fulfilled: int = 0) -> dict[str, Any]:
    """A stored line whose lineItemId is absent (legacy row shape)."""
    line = _stored_line("", product_id, quantity, fulfilled=fulfilled)
    del line["lineItemId"]
    return line


class TestReconcileFulfillmentGuards:
    def test_swapping_the_product_of_an_unfulfilled_line_is_allowed(self) -> None:
        existing = [_stored_line("L1", "P1", 2)]
        merged, total = _reconcile(existing, [_incoming_line("P2", 2, lineItemId="L1")])
        assert merged[0]["productId"] == "P2"
        assert merged[0]["pricePerUnitCents"] == 250
        assert total == 500

    def test_swapping_the_product_of_a_fulfilled_line_conflicts(self) -> None:
        existing = [_stored_line("L1", "P1", 2, fulfilled=2)]
        _expect_app_error(ErrorCode.CONFLICT, lambda: _reconcile(existing, [_incoming_line("P2", 2, lineItemId="L1")]))

    def test_reducing_below_the_fulfilled_quantity_conflicts(self) -> None:
        existing = [_stored_line("L1", "P1", 3, fulfilled=2)]
        _expect_app_error(ErrorCode.CONFLICT, lambda: _reconcile(existing, [_incoming_line("P1", 1, lineItemId="L1")]))

    def test_reducing_to_exactly_the_fulfilled_quantity_is_allowed(self) -> None:
        existing = [_stored_line("L1", "P1", 3, fulfilled=2)]
        merged, total = _reconcile(existing, [_incoming_line("P1", 2, lineItemId="L1")])
        assert merged[0]["quantity"] == 2
        assert merged[0]["fulfilledQuantity"] == 2
        assert total == 2000

    def test_dropping_an_unfulfilled_line_is_allowed(self) -> None:
        existing = [_stored_line("L1", "P1", 2), _stored_line("L2", "P2", 1)]
        merged, total = _reconcile(existing, [_incoming_line("P1", 2, lineItemId="L1")])
        assert [line["lineItemId"] for line in merged] == ["L1"]
        assert total == 2000

    def test_dropping_a_fulfilled_line_conflicts(self) -> None:
        existing = [_stored_line("L1", "P1", 2, fulfilled=1), _stored_line("L2", "P2", 3, fulfilled=3)]
        _expect_app_error(ErrorCode.CONFLICT, lambda: _reconcile(existing, [_incoming_line("P1", 2, lineItemId="L1")]))

    def test_new_lines_mint_fresh_ids_and_zero_fulfillment(self) -> None:
        existing = [_stored_line("L1", "P1", 2)]
        merged, total = _reconcile(existing, [_incoming_line("P1", 2, lineItemId="L1"), _incoming_line("P2", 4)])
        assert merged[1]["lineItemId"] != merged[0]["lineItemId"]
        _assert_uuid(merged[1]["lineItemId"])
        assert merged[1]["fulfilledQuantity"] == 0
        assert total == 2000 + 1000

    def test_existing_lines_are_never_mutated(self) -> None:
        existing = [_stored_line("L1", "P1", 2)]
        snapshot = dict(existing[0])
        _reconcile(existing, [_incoming_line("P1", 5, lineItemId="L1")])
        assert existing[0] == snapshot


class TestReconcileTotals:
    def test_sums_across_a_mixed_merge(self) -> None:
        existing = [_stored_line("L1", "P1", 2), _stored_line("L2", "P2", 3, price=250)]
        merged, total = _reconcile(existing, [_incoming_line("P1", 4, lineItemId="L1"), _incoming_line("P2", 2)])
        assert len(merged) == 2
        assert total == 4000 + 500


class TestCanDeleteOrder:
    def test_a_clean_order_is_deletable(self) -> None:
        assert orders.can_delete_order({}) is True

    def test_a_clean_order_with_lines_is_deletable(self) -> None:
        order = {"lineItems": [_stored_line("L1", "P1", 2)]}
        assert orders.can_delete_order(order) is True

    def test_unit_linked_orders_are_not_deletable(self) -> None:
        assert orders.can_delete_order({"unitCampaignId": "UC#x"}) is False

    def test_a_null_unit_link_still_allows_deletion(self) -> None:
        assert orders.can_delete_order({"unitCampaignId": None, "lineItems": [_stored_line("L1", "P1", 2)]}) is True

    def test_orders_carrying_fulfillments_are_not_deletable(self) -> None:
        order = {"fulfillments": [{"fulfillmentId": "F1"}]}
        assert orders.can_delete_order(order) is False

    def test_an_empty_fulfillments_list_still_allows_deletion(self) -> None:
        assert orders.can_delete_order({"fulfillments": [], "lineItems": []}) is True

    def test_fulfilled_line_items_block_deletion(self) -> None:
        order = {"lineItems": [_stored_line("L1", "P1", 2), _stored_line("L2", "P2", 1, fulfilled=1)]}
        assert orders.can_delete_order(order) is False

    def test_a_line_without_a_fulfilled_quantity_counts_as_unfulfilled(self) -> None:
        order = {"lineItems": [{"productId": "P1", "quantity": 2}]}
        assert orders.can_delete_order(order) is True

    def test_the_guard_short_circuits_before_reading_lines(self) -> None:
        # A unit-linked order with a fulfilled line is still refused -- the
        # first guard wins, and no line data is ever consulted.
        order = {"unitCampaignId": "UC#x", "lineItems": [_stored_line("L1", "P1", 2, fulfilled=2)]}
        assert orders.can_delete_order(order) is False


class TestProjectUnitOrder:
    PII = {
        "customerName": "Jane Buyer",
        "customerPhone": "+15551234567",
        "notes": "leave at door",
        "paymentMethod": "cash",
    }

    def _order(self) -> dict[str, Any]:
        return {
            "orderId": OID,
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#c1",
            "orderDate": "2026-01-15T10:30:00Z",
            "fulfillmentVersion": 2,
            "unitId": "UNIT#u1",
            "unitCampaignId": "UC#uc1",
            "lineItems": [
                {
                    "lineItemId": "L1",
                    "productId": "P1",
                    "productName": "Kernels",
                    "quantity": 2,
                    "fulfilledQuantity": 1,
                    "pricePerUnitCents": 1000,
                    "subtotalCents": 2000,
                }
            ],
            "fulfillments": [{"fulfillmentId": "F1", "recordType": "FULFILLMENT"}],
            **self.PII,
            "customerAddress": {"street": "12 Main St", "city": "Austin", "state": "TX", "zipCode": "78701"},
            "totalAmountCents": 2000,
            "status": "CONFIRMED",
            "occurredAt": NOW_ISO,
        }

    def test_projects_exactly_the_ten_unit_view_fields(self) -> None:
        projected = orders.project_unit_order(self._order(), "Jane Seller")
        assert set(projected) == {
            "orderId",
            "profileId",
            "campaignId",
            "sellerName",
            "unitId",
            "unitCampaignId",
            "orderDate",
            "fulfillmentVersion",
            "lineItems",
            "fulfillments",
        }

    def test_projects_line_items_to_the_five_unit_view_fields(self) -> None:
        projected = orders.project_unit_order(self._order(), "Jane Seller")
        assert set(projected["lineItems"][0]) == {
            "lineItemId",
            "productId",
            "productName",
            "quantity",
            "fulfilledQuantity",
        }
        assert projected["lineItems"][0]["fulfilledQuantity"] == 1

    def test_carries_no_buyer_pii_payment_notes_or_totals(self) -> None:
        projected = orders.project_unit_order(self._order(), "Jane Seller")
        dumped = json.dumps(projected)
        for value in (*self.PII.values(), "12 Main St", "78701", "2000", "CONFIRMED"):
            assert value not in dumped

    def test_passes_fulfillments_through_untouched(self) -> None:
        projected = orders.project_unit_order(self._order(), "Jane Seller")
        assert projected["fulfillments"] == [{"fulfillmentId": "F1", "recordType": "FULFILLMENT"}]

    def test_missing_lists_project_as_empty(self) -> None:
        projected = orders.project_unit_order({}, None)
        assert projected["lineItems"] == []
        assert projected["fulfillments"] == []
        assert projected["sellerName"] is None

    def test_a_null_line_item_list_projects_as_empty(self) -> None:
        projected = orders.project_unit_order({"lineItems": None, "fulfillments": None}, "S")
        assert projected["lineItems"] == []
        assert projected["fulfillments"] == []

    def test_a_line_without_a_fulfilled_quantity_defaults_to_zero(self) -> None:
        projected = orders.project_unit_order({"lineItems": [{"productId": "P1", "quantity": 1}]}, "S")
        assert projected["lineItems"][0]["fulfilledQuantity"] == 0

    def test_never_mutates_the_source_order(self) -> None:
        order = self._order()
        snapshot = json.dumps(order, sort_keys=True)
        orders.project_unit_order(order, "Jane Seller")
        assert json.dumps(order, sort_keys=True) == snapshot
