"""Exhaustive unit tests for the pure sales-domain rules (``src.domain.show_and_sell_sales``).

No boto3 and no moto here on purpose: the module under test is pure Python,
so every rule is exercised directly -- happy paths, refusals, boundary
values, and the exact error codes and messages the handlers surface. The
scenario contracts are asserted explicitly: SS-SM-05 (afternoon 3-to-2
automatic reduction and the concurrent priority tie-break), SS-SM-07 (the
$25/$75/$20 cash reconciliation with +$10/+$34/-$1 cash and the We Owe
reserve/fulfill movements), and SS-SM-08/09 (the payout side, covered in
``test_money.py``). Branch coverage is pinned to 100% by construction.
"""

import uuid
from typing import Any, Callable

import pytest

from src.domain import show_and_sell_sales as sales
from src.utils.errors import AppError, ErrorCode

# cspell:ignore finalizable reopenable refinalization

EVENT_ID = "EVT#event-1"
OTHER_EVENT_ID = "EVT#event-2"
PRODUCT_ID = "PRODUCT#p1"
OTHER_PRODUCT_ID = "PRODUCT#p2"
PROFILE_ID = "PROFILE#p1"
MORNING_START = "2026-01-15T09:00:00Z"
AFTERNOON_START = "2026-01-15T13:00:00Z"
NAMES = {PRODUCT_ID: "Kernels", OTHER_PRODUCT_ID: "Batteries"}


def _expect_app_error(error_code: str, call: Callable[[], Any]) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``error_code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == error_code
    return raised.value


def _product(product_id: str, name: str = "Kernels", price: int = 250) -> dict[str, Any]:
    """One catalog product row as validate_sale_lines receives it."""
    return {"productId": product_id, "productName": name, "unitPriceCents": price}


def _catalog(*products: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The catalog-products map validate_sale_lines receives."""
    return {product["productId"]: product for product in products}


def _sale_row(
    total_cents: int, method_code: str, lines: list[dict[str, Any]], *, status: str = "ACTIVE"
) -> dict[str, Any]:
    """One sale row as the cash/return rules receive it."""
    return {
        "status": status,
        "totalCents": total_cents,
        "paymentMethodSnapshot": {"methodCode": method_code, "displayName": None, "otherDetails": None},
        "lines": lines,
    }


def _cash_sale(total_cents: int) -> dict[str, Any]:
    """One ACTIVE cash sale with no lines (cash rules ignore lines)."""
    return _sale_row(total_cents, "CASH", [])


def _allocation(
    event_id: str, start_at: str, end_at: str, remaining: int, *, status: str = "OPEN", released: int = 0
) -> dict[str, Any]:
    """One allocation row as the reduction planner receives it."""
    return {
        "showAndSellId": event_id,
        "productId": PRODUCT_ID,
        "startAt": start_at,
        "endAt": end_at,
        "status": status,
        "remainingQty": remaining,
        "releasedQty": released,
    }


def _signup(profile_id: str, *, status: str = "ACTIVE", minutes: int = 30) -> dict[str, Any]:
    """One signup row as the preview's payout machinery receives it."""
    return {
        "profileId": profile_id,
        "campaignId": "CAMP#campaign-1",
        "status": status,
        "actualMinutes": minutes,
        "sellerName": "Scout A",
    }


def _event(*, pool: int = 6000, split: str = "TIME_WORKED") -> dict[str, Any]:
    """One event row as the finalization preview receives it."""
    return {"showAndSellId": EVENT_ID, "wholePoolCents": pool, "splitMethod": split}


def _method(payment_method_id: str, display_name: str, *, active: bool = True) -> dict[str, Any]:
    """One stored custom payment method row."""
    return {"paymentMethodId": payment_method_id, "displayName": display_name, "isBuiltIn": False, "isActive": active}


METHODS = [_method("PM#venmo", "Venmo"), _method("PM#zelle", "Zelle", active=False)]


def test_contract_constants():
    """The status/source/vocabulary constants are part of the domain contract."""
    assert sales.SALE_STATUS_ACTIVE == "ACTIVE"
    assert sales.SALE_STATUS_VOIDED == "VOIDED"
    assert sales.FINAL_STATUS_APPROVED == "APPROVED"
    assert sales.FINAL_STATUS_SUSPENDED == "SUSPENDED"
    assert sales.FINAL_STATUS_SUPERSEDED == "SUPERSEDED"
    assert sales.SALE_ALLOWED_STATUSES == frozenset({"ACTIVE", "ENDED", "REOPENED"})
    assert sales.FINALIZE_ALLOWED_STATUSES == frozenset({"ENDED", "REOPENED"})
    assert sales.BUILTIN_PAYMENT_METHODS == {"CASH": "Cash", "CHECK": "Check", "OTHER": "Other"}
    assert sales.MAX_SALE_LINES == 50
    assert sales.MAX_SALE_PAYMENTS == 10
    assert sales.SPLIT_PAYMENT_SNAPSHOT == {"methodCode": "SPLIT", "displayName": "Split", "otherDetails": None}
    assert sales.MAX_SALE_QTY == 1_000_000
    assert sales.MAX_REASON_LEN == 500
    assert sales.MAX_BUYER_NAME_LEN == 100


class TestStatusGates:
    def test_sale_allowed_statuses(self):
        for status in ("ACTIVE", "ENDED", "REOPENED"):
            assert sales.require_sale_allowed(status) is None
        for status in ("SCHEDULED", "FINALIZED", "CANCELLED"):
            raised = _expect_app_error(ErrorCode.CONFLICT, lambda status=status: sales.require_sale_allowed(status))
            assert status in raised.message

    def test_finalizable_statuses(self):
        for status in ("ENDED", "REOPENED"):
            assert sales.require_finalizable(status) is None
        for status in ("ACTIVE", "SCHEDULED", "FINALIZED", "CANCELLED"):
            raised = _expect_app_error(ErrorCode.CONFLICT, lambda status=status: sales.require_finalizable(status))
            assert status in raised.message

    def test_only_finalized_events_reopen(self):
        assert sales.require_reopenable("FINALIZED") is None
        for status in ("ACTIVE", "ENDED", "REOPENED", "CANCELLED", "SCHEDULED"):
            raised = _expect_app_error(ErrorCode.CONFLICT, lambda status=status: sales.require_reopenable(status))
            assert status in raised.message


class TestPaymentMethodSnapshot:
    def test_builtin_cash_and_check_resolve_case_insensitively(self):
        assert sales.resolve_payment_method_snapshot("cash", None, []) == {
            "methodCode": "CASH",
            "displayName": "Cash",
            "otherDetails": None,
        }
        assert sales.resolve_payment_method_snapshot(" Check ", None, []) == {
            "methodCode": "CHECK",
            "displayName": "Check",
            "otherDetails": None,
        }

    def test_builtin_other_requires_bounded_details(self):
        snapshot = sales.resolve_payment_method_snapshot("other", "  Venmo @scout  ", [])
        assert snapshot == {"methodCode": "OTHER", "displayName": "Other", "otherDetails": "Venmo @scout"}
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot("OTHER", None, []))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot("OTHER", "   ", []))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot("OTHER", 5, []))
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot("OTHER", "d" * 501, [])
        )

    def test_non_builtin_methods_refuse_details(self):
        assert sales.resolve_payment_method_snapshot("CASH", "", [])["otherDetails"] is None
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot("CASH", "huh?", []))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot("CASH", 5, []))
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot("PM#venmo", "details", METHODS)
        )

    def test_custom_active_method_resolves(self):
        snapshot = sales.resolve_payment_method_snapshot("PM#venmo", None, METHODS)
        assert snapshot == {"methodCode": "PM#venmo", "displayName": "Venmo", "otherDetails": None}

    def test_inactive_custom_method_needs_the_correction_allowance(self):
        raised = _expect_app_error(
            ErrorCode.CONFLICT, lambda: sales.resolve_payment_method_snapshot("PM#zelle", None, METHODS)
        )
        assert "PM#zelle" in raised.message
        snapshot = sales.resolve_payment_method_snapshot("PM#zelle", None, METHODS, allow_inactive_code="PM#zelle")
        assert snapshot["displayName"] == "Zelle"
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: sales.resolve_payment_method_snapshot("PM#zelle", None, METHODS, allow_inactive_code="PM#venmo"),
        )

    def test_unknown_method_is_not_found(self):
        raised = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: sales.resolve_payment_method_snapshot("PM#ghost", None, METHODS)
        )
        assert "PM#ghost" in raised.message

    def test_blank_method_code_is_refused(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot("", None, []))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot("   ", None, []))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot(None, None, []))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_payment_method_snapshot(5, None, []))

    def test_allow_inactive_codes_set_names_a_correction_allowance(self):
        """The code-set allowance (every method a stored sale paid through) works like the single code."""
        snapshot = sales.resolve_payment_method_snapshot("PM#zelle", None, METHODS, allow_inactive_codes={"PM#zelle"})
        assert snapshot["displayName"] == "Zelle"
        snapshot = sales.resolve_payment_method_snapshot(
            "PM#zelle", None, METHODS, allow_inactive_codes=frozenset({"PM#zelle"})
        )
        assert snapshot["displayName"] == "Zelle"
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: sales.resolve_payment_method_snapshot("PM#zelle", None, METHODS, allow_inactive_codes={"PM#venmo"}),
        )
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: sales.resolve_payment_method_snapshot("PM#zelle", None, METHODS, allow_inactive_codes=frozenset()),
        )


class TestResolveSalePayments:
    """The split-payment resolver: legs, the summary snapshot, and every refusal (pure)."""

    def test_split_sale_resolves_legs_and_the_split_summary(self):
        summary, legs = sales.resolve_sale_payments(
            [
                {"paymentMethodCode": "cash", "amountCents": 2000},
                {"paymentMethodCode": "CHECK", "amountCents": 2500},
            ],
            None,
            None,
            4500,
            [],
        )
        assert summary == sales.SPLIT_PAYMENT_SNAPSHOT
        assert legs == [
            {"methodCode": "CASH", "displayName": "Cash", "otherDetails": None, "amountCents": 2000},
            {"methodCode": "CHECK", "displayName": "Check", "otherDetails": None, "amountCents": 2500},
        ]
        # The summary is a fresh copy: mutating it never leaks into the shared constant.
        summary["methodCode"] = "MUTATED"
        assert sales.SPLIT_PAYMENT_SNAPSHOT["methodCode"] == "SPLIT"

    def test_single_leg_resolves_to_its_own_summary(self):
        summary, legs = sales.resolve_sale_payments(
            [{"paymentMethodCode": "other", "amountCents": 1500, "otherDetails": "  Check 4102  "}],
            None,
            None,
            1500,
            [],
        )
        assert summary == {"methodCode": "OTHER", "displayName": "Other", "otherDetails": "Check 4102"}
        assert legs == [
            {"methodCode": "OTHER", "displayName": "Other", "otherDetails": "Check 4102", "amountCents": 1500}
        ]

    def test_shorthand_single_payment_becomes_one_leg_tendering_the_total(self):
        summary, legs = sales.resolve_sale_payments(None, "Cash", None, 3000, [])
        assert summary == {"methodCode": "CASH", "displayName": "Cash", "otherDetails": None}
        assert legs == [{"methodCode": "CASH", "displayName": "Cash", "otherDetails": None, "amountCents": 3000}]

    def test_shorthand_refuses_a_non_positive_total(self):
        """The shorthand's one leg tendering the whole total still needs a positive total."""
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.resolve_sale_payments(None, "CASH", None, 0, [])
        )
        assert "positive integer" in raised.message
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_sale_payments(None, "CASH", None, -5, []))

    def test_both_forms_together_are_refused(self):
        legs = [{"paymentMethodCode": "CASH", "amountCents": 100}]
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.resolve_sale_payments(legs, "CASH", None, 100, [])
        )
        assert raised.message == "Specify either payments or paymentMethodCode, not both"
        # The shorthand's details alone also collide with the split form.
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_sale_payments(legs, None, "details", 100, []))

    def test_shape_refusals(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_sale_payments("CASH", None, None, 100, []))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.resolve_sale_payments({"paymentMethodCode": "CASH", "amountCents": 100}, None, None, 100, []),
        )
        raised = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_sale_payments([], None, None, 0, []))
        assert raised.message == "Payments must be a non-empty list"

    def test_leg_count_cap_allows_ten_and_refuses_eleven(self):
        methods = [_method(f"PM#m{i}", f"Method {i}") for i in range(7)]
        codes = ["CASH", "CHECK", "OTHER", *[f"PM#m{i}" for i in range(7)]]
        legs = [
            {
                "paymentMethodCode": code,
                "amountCents": 100,
                **({"otherDetails": "gift card"} if code == "OTHER" else {}),
            }
            for code in codes
        ]
        summary, resolved = sales.resolve_sale_payments(legs, None, None, 1000, methods)
        assert summary == sales.SPLIT_PAYMENT_SNAPSHOT
        assert len(resolved) == 10
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.resolve_sale_payments(
                [*legs, {"paymentMethodCode": "CASH", "amountCents": 100}], None, None, 1100, methods
            ),
        )
        assert "10 payment legs" in raised.message

    def test_leg_must_be_an_object(self):
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.resolve_sale_payments(["CASH"], None, None, 100, [])
        )
        assert raised.message == "Each payment leg must be an object"
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_sale_payments([5], None, None, 100, []))

    def test_amount_must_be_a_positive_true_int(self):
        for bad in (0, -5, True, False, 1.5, "100", None):
            with pytest.raises(AppError) as raised:
                sales.resolve_sale_payments([{"paymentMethodCode": "CASH", "amountCents": bad}], None, None, 100, [])
            assert raised.value.error_code == ErrorCode.INVALID_INPUT
            assert "positive integer" in raised.value.message

    def test_duplicate_methods_are_refused_case_insensitively(self):
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.resolve_sale_payments(
                [
                    {"paymentMethodCode": "CASH", "amountCents": 100},
                    {"paymentMethodCode": "cash", "amountCents": 50},
                ],
                None,
                None,
                150,
                [],
            ),
        )
        assert raised.message == "Payment methods cannot be duplicated in one sale"

    def test_legs_must_sum_to_the_total_exactly(self):
        legs = [
            {"paymentMethodCode": "CASH", "amountCents": 100},
            {"paymentMethodCode": "CHECK", "amountCents": 50},
        ]
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.resolve_sale_payments(legs, None, None, 140, [])
        )
        assert raised.message == "Payment amounts must sum to the sale total"
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.resolve_sale_payments(legs, None, None, 100, []))

    def test_method_errors_ride_the_leg(self):
        _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: sales.resolve_sale_payments(
                [{"paymentMethodCode": "PM#ghost", "amountCents": 100}], None, None, 100, METHODS
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.resolve_sale_payments([{"paymentMethodCode": "  ", "amountCents": 100}], None, None, 100, []),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.resolve_sale_payments(
                [{"paymentMethodCode": "OTHER", "amountCents": 100}], None, None, 100, []
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.resolve_sale_payments(
                [{"paymentMethodCode": "CASH", "amountCents": 100, "otherDetails": "huh"}], None, None, 100, []
            ),
        )

    def test_inactive_custom_method_refused_on_create(self):
        raised = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: sales.resolve_sale_payments(
                [{"paymentMethodCode": "PM#zelle", "amountCents": 100}], None, None, 100, METHODS
            ),
        )
        assert "PM#zelle" in raised.message

    def test_correction_allowance_by_code_set_keeps_a_deactivated_method(self):
        legs = [{"paymentMethodCode": "PM#zelle", "amountCents": 100}]
        summary, resolved = sales.resolve_sale_payments(
            legs, None, None, 100, METHODS, allow_inactive_codes={"PM#zelle"}
        )
        assert summary == {"methodCode": "PM#zelle", "displayName": "Zelle", "otherDetails": None}
        assert resolved[0]["displayName"] == "Zelle"
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: sales.resolve_sale_payments(legs, None, None, 100, METHODS, allow_inactive_codes={"PM#venmo"}),
        )


class TestSalePaymentsHelper:
    """The read-side leg projection: stored splits pass through; legacy rows synthesize."""

    def test_stored_payments_pass_through_as_a_copy(self):
        legs = [{"methodCode": "CASH", "displayName": "Cash", "otherDetails": None, "amountCents": 2000}]
        sale = {"payments": legs, "totalCents": 2000}
        result = sales.sale_payments(sale)
        assert result == legs
        assert result is not sale["payments"]  # a copy: callers cannot mutate the row through it

    def test_legacy_row_synthesizes_one_leg_tendering_the_total(self):
        snapshot = {"methodCode": "CASH", "displayName": "Cash", "otherDetails": None}
        assert sales.sale_payments({"paymentMethodSnapshot": snapshot, "totalCents": 4500}) == [
            {**snapshot, "amountCents": 4500}
        ]

    def test_row_missing_both_still_degrades_to_an_amount_only_leg(self):
        assert sales.sale_payments({"totalCents": 700}) == [{"amountCents": 700}]
        assert sales.sale_payments({}) == [{"amountCents": 0}]

    def test_empty_payments_list_falls_back_to_the_legacy_shape(self):
        snapshot = {"methodCode": "CHECK", "displayName": "Check", "otherDetails": None}
        assert sales.sale_payments({"payments": [], "paymentMethodSnapshot": snapshot, "totalCents": 100}) == [
            {**snapshot, "amountCents": 100}
        ]


class TestSaleBuyer:
    def test_buyer_identity_trims(self):
        buyer = sales.validate_sale_buyer("  Buyer One  ", " 555-0100 ", " buyer@example.com ")
        assert buyer == {"buyerName": "Buyer One", "buyerPhone": "555-0100", "buyerEmail": "buyer@example.com"}

    def test_all_buyer_fields_are_optional(self):
        """Buyer identity is a convenience snapshot: every field trims to None when absent."""
        buyer = sales.validate_sale_buyer(None, None, None)
        assert buyer == {"buyerName": None, "buyerPhone": None, "buyerEmail": None}
        assert sales.validate_sale_buyer("  Buyer Two  ", None, None)["buyerName"] == "Buyer Two"
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_buyer(5, None, None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_buyer(None, 5, None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_buyer(None, None, 5))

    def test_buyer_contact_bounds(self):
        buyer = sales.validate_sale_buyer("Buyer", "p" * 100, "e" * 248 + "@x.com")
        assert buyer["buyerPhone"] == "p" * 100
        assert buyer["buyerEmail"] == "e" * 248 + "@x.com"
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_buyer("Buyer", "p" * 101, None))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_sale_buyer("Buyer", None, "e" * 250 + "@x.com"),
        )
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_buyer("Buyer", 5, None))
        assert sales.validate_sale_buyer("Buyer", "   ", "  ") == {
            "buyerName": "Buyer",
            "buyerPhone": None,
            "buyerEmail": None,
        }

    def test_name_length_boundary(self):
        assert sales.validate_sale_buyer("n" * 100, None, None)["buyerName"] == "n" * 100
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_buyer("n" * 101, None, None))


class TestReasonAndNote:
    def test_validate_reason(self):
        assert sales.validate_reason("  All stock accounted for  ") == "All stock accounted for"
        assert sales.validate_reason("r" * 500) == "r" * 500
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_reason(None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_reason("   "))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_reason(5))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_reason("r" * 501))
        raised = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_reason(None, "Cancellation reason"))
        assert "Cancellation reason" in raised.message

    def test_validate_optional_note(self):
        assert sales.validate_optional_note(None) is None
        assert sales.validate_optional_note("   ") is None
        assert sales.validate_optional_note("  Damaged in transit  ") == "Damaged in transit"
        assert sales.validate_optional_note("n" * 500) == "n" * 500
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_optional_note("n" * 501))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_optional_note(5))


class TestSaleLines:
    def test_valid_sale_lines_snapshot_products_and_totals(self):
        catalog = _catalog(_product(PRODUCT_ID, "Kernels", 250), _product(OTHER_PRODUCT_ID, "Batteries", 100))
        raw = [
            {"productId": PRODUCT_ID, "immediateQty": 2},
            {"productId": OTHER_PRODUCT_ID, "immediateQty": 1},
        ]
        lines, total = sales.validate_sale_lines(raw, catalog)
        assert total == 600  # 2*250 + 1*100
        assert lines[0]["productNameSnapshot"] == "Kernels"
        assert lines[0]["unitPriceCentsSnapshot"] == 250
        assert lines[0]["subtotalCents"] == 500
        assert lines[1]["subtotalCents"] == 100
        for line in lines:
            assert uuid.UUID(line["lineItemId"]).version == 4
            assert "weOweQty" not in line, "the retired We Owe field must never ride a line"

    def test_minted_line_item_ids_are_unique(self):
        catalog = _catalog(_product(PRODUCT_ID))
        raw = [{"productId": PRODUCT_ID, "immediateQty": 1}]
        first = sales.validate_sale_lines(raw, catalog)[0][0]["lineItemId"]
        second = sales.validate_sale_lines(raw, catalog)[0][0]["lineItemId"]
        assert first != second

    def test_corrections_keep_stored_line_item_ids(self):
        catalog = _catalog(_product(PRODUCT_ID), _product(OTHER_PRODUCT_ID))
        raw = [
            {"productId": PRODUCT_ID, "immediateQty": 1},
            {"productId": OTHER_PRODUCT_ID, "immediateQty": 1},
        ]
        lines, _ = sales.validate_sale_lines(raw, catalog, existing_line_ids_by_product={PRODUCT_ID: "LINE#stored"})
        assert lines[0]["lineItemId"] == "LINE#stored"
        assert uuid.UUID(lines[1]["lineItemId"]).version == 4

    def test_rejects_bad_batch_shapes(self):
        catalog = _catalog(_product(PRODUCT_ID))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_lines([], catalog))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_lines(None, catalog))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_sale_lines(({"productId": PRODUCT_ID},), catalog),
        )

    def test_line_count_cap(self):
        catalog = _catalog(*(_product(f"PRODUCT#p{i}") for i in range(50)))
        raw = [{"productId": f"PRODUCT#p{i}", "immediateQty": 1} for i in range(50)]
        lines, total = sales.validate_sale_lines(raw, catalog)
        assert len(lines) == 50
        assert total == 50 * 250
        over = raw + [{"productId": "PRODUCT#extra", "immediateQty": 1}]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_lines(over, catalog))

    def test_rejects_malformed_lines(self):
        catalog = _catalog(_product(PRODUCT_ID))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_lines(["nope"], catalog))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_lines([{}], catalog))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_sale_lines([{"productId": "  ", "immediateQty": 1}], catalog),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_sale_lines([{"productId": 5, "immediateQty": 1}], catalog),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_sale_lines([{"productId": "PRODUCT#ghost", "immediateQty": 1}], catalog),
        )

    def test_rejects_duplicate_products(self):
        catalog = _catalog(_product(PRODUCT_ID))
        raw = [
            {"productId": PRODUCT_ID, "immediateQty": 1},
            {"productId": PRODUCT_ID, "immediateQty": 2},
        ]
        raised = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_sale_lines(raw, catalog))
        assert "duplicate products" in raised.message

    def test_quantity_bounds_and_true_int(self):
        catalog = _catalog(_product(PRODUCT_ID))
        base = {"productId": PRODUCT_ID}
        lines, _ = sales.validate_sale_lines([{**base, "immediateQty": 1_000_000}], catalog)
        assert lines[0]["subtotalCents"] == 1_000_000 * 250
        for bad in (True, 1.5, 0, -1, 1_000_001, "1", None):
            _expect_app_error(
                ErrorCode.INVALID_INPUT,
                lambda bad=bad: sales.validate_sale_lines([{**base, "immediateQty": bad}], catalog),
            )

    def test_a_line_needs_at_least_one_unit(self):
        catalog = _catalog(_product(PRODUCT_ID))
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_sale_lines([{"productId": PRODUCT_ID, "immediateQty": 0}], catalog),
        )
        assert "between 1 and" in raised.message


class TestCashReconciliation:
    def test_ss_sm_07_cash_reconciliation_happy_path(self):
        active = [_cash_sale(2500), _cash_sale(7500), _sale_row(2000, "CHECK", [])]
        summary = sales.validate_cash_reconciliation(active, 0, None, 10000, None)
        assert summary == {
            "calculatedExpectedCashCents": 10000,
            "manualAdjustmentCents": 0,
            "manualAdjustmentReason": None,
            "actualCashCents": 10000,
            "discrepancyCents": 0,
            "discrepancyExplanation": None,
        }

    def test_manual_adjustment_with_its_reason(self):
        active = [_cash_sale(2500), _cash_sale(7500)]
        summary = sales.validate_cash_reconciliation(
            active, 1000, "  Counted a duplicate deposit earlier  ", 11000, None
        )
        assert summary["manualAdjustmentCents"] == 1000
        assert summary["manualAdjustmentReason"] == "Counted a duplicate deposit earlier"
        assert summary["discrepancyCents"] == 0

    def test_positive_discrepancy_demands_its_explanation(self):
        active = [_cash_sale(10000)]
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, 0, None, 10034, None)
        )
        assert "Cash discrepancy explanation" in raised.message
        summary = sales.validate_cash_reconciliation(active, 0, None, 10034, "Register drawer was short a bill")
        assert summary["discrepancyCents"] == 34
        assert summary["discrepancyExplanation"] == "Register drawer was short a bill"

    def test_negative_discrepancy_by_one_cent(self):
        active = [_cash_sale(10000)]
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, 0, None, 9999, None)
        )
        assert "Cash discrepancy explanation" in raised.message
        summary = sales.validate_cash_reconciliation(active, 0, None, 9999, "One coin slipped under the tray")
        assert summary["discrepancyCents"] == -1

    def test_adjustment_without_a_reason_is_refused(self):
        active = [_cash_sale(10000)]
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, 1000, None, 11000, None)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, -500, "   ", 9500, None)
        )

    def test_zero_adjustment_may_still_carry_a_note(self):
        active = [_cash_sale(10000)]
        summary = sales.validate_cash_reconciliation(active, 0, "No adjustment needed", 10000, None)
        assert summary["manualAdjustmentReason"] == "No adjustment needed"

    def test_rejects_bad_cash_numbers(self):
        active = [_cash_sale(10000)]
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, True, None, 10000, None)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, 1.5, None, 10000, None)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, "1000", None, 10000, None)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, 0, None, True, None)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, 0, None, -1, None)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, 0, None, 1.5, None)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sales.validate_cash_reconciliation(active, 0, None, None, None)
        )

    def test_no_sales_means_zero_everything(self):
        summary = sales.validate_cash_reconciliation([], 0, None, 0, None)
        assert summary["calculatedExpectedCashCents"] == 0
        assert summary["discrepancyCents"] == 0

    def test_split_sale_contributes_only_its_cash_leg(self):
        """A $45 sale paid $20 cash + $25 check adds exactly the $20 cash leg to the drawer."""
        split = {
            "status": "ACTIVE",
            "totalCents": 4500,
            "paymentMethodSnapshot": sales.SPLIT_PAYMENT_SNAPSHOT,
            "payments": [
                {"methodCode": "CASH", "displayName": "Cash", "otherDetails": None, "amountCents": 2000},
                {"methodCode": "CHECK", "displayName": "Check", "otherDetails": None, "amountCents": 2500},
            ],
            "lines": [],
        }
        active = [split, _sale_row(5000, "CHECK", [])]
        summary = sales.validate_cash_reconciliation(active, 0, None, 2000, None)
        assert summary["calculatedExpectedCashCents"] == 2000
        assert summary["discrepancyCents"] == 0

    def test_split_sale_without_a_cash_leg_adds_nothing(self):
        split = {
            "status": "ACTIVE",
            "totalCents": 1500,
            "paymentMethodSnapshot": sales.SPLIT_PAYMENT_SNAPSHOT,
            "payments": [
                {"methodCode": "CHECK", "displayName": "Check", "otherDetails": None, "amountCents": 1000},
                {
                    "methodCode": "OTHER",
                    "displayName": "Other",
                    "otherDetails": "gift card",
                    "amountCents": 500,
                },
            ],
            "lines": [],
        }
        summary = sales.validate_cash_reconciliation([split], 0, None, 0, None)
        assert summary["calculatedExpectedCashCents"] == 0


def _sale_line(product_id: str, immediate: int) -> dict[str, Any]:
    """One sale line row as the return rules read it."""
    return {"productId": product_id, "immediateQty": immediate}


class TestExpectedReturns:
    def test_first_finalization_expects_every_allocated_remainder(self):
        allocations = [_allocation(EVENT_ID, MORNING_START, "2026-01-15T13:00:00Z", 4)]
        rows = sales.compute_expected_returns(allocations, [], NAMES)
        assert rows == [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4}]

    def test_sold_product_without_an_allocation_expects_zero(self):
        allocations = [_allocation(EVENT_ID, MORNING_START, "2026-01-15T13:00:00Z", 4)]
        sold = _sale_row(500, "CASH", [_sale_line(OTHER_PRODUCT_ID, 2)])
        rows = sales.compute_expected_returns(allocations, [sold], NAMES)
        assert [row["productId"] for row in rows] == [PRODUCT_ID, OTHER_PRODUCT_ID]
        assert rows[0]["expectedReturnQty"] == 4
        assert rows[1]["expectedReturnQty"] == 0

    def test_rows_are_sorted_and_names_default_to_blank(self):
        allocations = [_allocation(EVENT_ID, MORNING_START, "2026-01-15T13:00:00Z", 1)]
        sold = _sale_row(250, "CASH", [_sale_line(PRODUCT_ID, 1)])
        other_event_row = {
            "showAndSellId": OTHER_EVENT_ID,
            "productId": OTHER_PRODUCT_ID,
            "startAt": AFTERNOON_START,
            "endAt": "2026-01-15T16:00:00Z",
            "status": "OPEN",
            "remainingQty": 2,
            "releasedQty": 0,
        }
        rows = sales.compute_expected_returns(allocations + [other_event_row], [sold], {})
        assert [row["productId"] for row in rows] == [PRODUCT_ID, OTHER_PRODUCT_ID]
        assert rows[0]["productName"] == ""

    def test_re_finalization_shrinks_by_what_sold_since(self):
        prior = {
            "returnLines": [{"productId": PRODUCT_ID, "actualReturnQty": 4}],
            "sales": [_sale_row(1000, "CASH", [_sale_line(PRODUCT_ID, 2)])],
        }
        current = [_sale_row(1250, "CASH", [_sale_line(PRODUCT_ID, 5)])]
        rows = sales.compute_expected_returns([], current, NAMES, prior)
        assert rows == [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 1}]

    def test_re_finalization_never_goes_negative(self):
        prior = {
            "returnLines": [{"productId": PRODUCT_ID, "actualReturnQty": 2}],
            "sales": [_sale_row(500, "CASH", [_sale_line(PRODUCT_ID, 1)])],
        }
        current = [_sale_row(1250, "CASH", [_sale_line(PRODUCT_ID, 6)])]
        rows = sales.compute_expected_returns([], current, NAMES, prior)
        assert rows[0]["expectedReturnQty"] == 0

    def test_empty_prior_finalization_defaults_both_maps(self):
        prior = {}
        current = [_sale_row(250, "CASH", [_sale_line(PRODUCT_ID, 3)])]
        rows = sales.compute_expected_returns([], current, NAMES, prior)
        assert rows[0]["expectedReturnQty"] == 0

    def test_no_products_yields_no_rows(self):
        assert sales.compute_expected_returns([], [], NAMES) == []

    def test_line_items_only_sale_shape_supported(self):
        def line_items_sale(total_cents: int, qty: int) -> dict:
            row = _sale_row(total_cents, "CASH", [_sale_line(PRODUCT_ID, qty)])
            row["lineItems"] = row.pop("lines")
            return row

        allocations = [_allocation(EVENT_ID, MORNING_START, "2026-01-15T13:00:00Z", 4)]
        initial_sale = line_items_sale(1000, 2)
        first_rows = sales.compute_expected_returns(allocations, [initial_sale], NAMES)
        assert first_rows == [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4}]

        prior = {"returnLines": [{"productId": PRODUCT_ID, "actualReturnQty": 4}], "sales": [initial_sale]}
        current_sale = line_items_sale(1500, 5)
        re_final_rows = sales.compute_expected_returns([], [current_sale], NAMES, prior)
        assert re_final_rows == [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 1}]

        preview = sales.build_finalization_preview(
            {"showAndSellId": EVENT_ID, "wholePoolCents": 1500, "splitMethod": "EQUAL"},
            [],
            [],
            [current_sale],
            NAMES,
            "REOPENED",
            prior,
        )
        assert preview["expectedReturns"] == re_final_rows


class TestReturnReconciliation:
    def test_one_to_one_match_with_zero_variance(self):
        expected = [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4}]
        rows = sales.validate_return_reconciliation([{"productId": PRODUCT_ID, "actualReturnQty": 4}], expected)
        assert rows == [
            {
                "productId": PRODUCT_ID,
                "expectedReturnQty": 4,
                "actualReturnQty": 4,
                "varianceQty": 0,
                "reason": None,
            }
        ]

    def test_zero_variance_line_keeps_its_optional_note(self):
        expected = [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4}]
        rows = sales.validate_return_reconciliation(
            [{"productId": PRODUCT_ID, "actualReturnQty": 4, "reason": "  Box was pristine  "}], expected
        )
        assert rows[0]["reason"] == "Box was pristine"
        assert rows[0]["varianceQty"] == 0

    def test_non_zero_variance_requires_its_reason(self):
        expected = [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4}]
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_return_reconciliation([{"productId": PRODUCT_ID, "actualReturnQty": 3}], expected),
        )
        assert "Return reason" in raised.message
        rows = sales.validate_return_reconciliation(
            [{"productId": PRODUCT_ID, "actualReturnQty": 3, "reason": "Two damaged in transport"}], expected
        )
        assert rows[0]["varianceQty"] == -1
        assert rows[0]["reason"] == "Two damaged in transport"

    def test_missing_product_is_refused(self):
        expected = [
            {"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4},
            {"productId": OTHER_PRODUCT_ID, "productName": "Batteries", "expectedReturnQty": 0},
        ]
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_return_reconciliation([{"productId": PRODUCT_ID, "actualReturnQty": 4}], expected),
        )
        assert raised.message == "Return reconciliation must cover exactly the expected products"

    def test_duplicate_products_are_refused(self):
        expected = [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4}]
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_return_reconciliation(
                [
                    {"productId": PRODUCT_ID, "actualReturnQty": 4},
                    {"productId": PRODUCT_ID, "actualReturnQty": 4},
                ],
                expected,
            ),
        )
        assert raised.message == "Return reconciliation contains duplicate products"

    def test_extra_product_is_refused_at_the_line(self):
        expected = [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4}]
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_return_reconciliation(
                [
                    {"productId": PRODUCT_ID, "actualReturnQty": 4},
                    {"productId": OTHER_PRODUCT_ID, "actualReturnQty": 0},
                ],
                expected,
            ),
        )
        assert f"Return line product {OTHER_PRODUCT_ID} is not expected at finalization" == raised.message

    def test_rejects_a_non_list_batch(self):
        expected = [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4}]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_return_reconciliation(None, expected))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_return_reconciliation({"productId": PRODUCT_ID}, expected),
        )

    def test_rejects_malformed_lines(self):
        expected = [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4}]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_return_reconciliation(["nope"], expected))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sales.validate_return_reconciliation([{}], expected))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_return_reconciliation([{"productId": "  ", "actualReturnQty": 4}], expected),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.validate_return_reconciliation([{"productId": 5, "actualReturnQty": 4}], expected),
        )

    def test_rejects_bad_actual_quantities(self):
        expected = [{"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4}]
        for bad in (True, 1.5, -1, "4", None):
            _expect_app_error(
                ErrorCode.INVALID_INPUT,
                lambda bad=bad: sales.validate_return_reconciliation(
                    [{"productId": PRODUCT_ID, "actualReturnQty": bad}], expected
                ),
            )


class TestAllocationReductions:
    def test_ss_sm_05_afternoon_allocation_reduces_three_to_two(self):
        afternoon = _allocation(OTHER_EVENT_ID, AFTERNOON_START, "2026-01-15T15:00:00Z", 3)
        reductions, warnings = sales.plan_later_allocation_reductions(
            PRODUCT_ID, "Kernels", 2, EVENT_ID, MORNING_START, [afternoon]
        )
        assert reductions == [
            {
                "showAndSellId": OTHER_EVENT_ID,
                "productId": PRODUCT_ID,
                "newRemainingQty": 2,
                "newReleasedQty": 1,
                "newStatus": "OPEN",
            }
        ]
        assert warnings == [
            {
                "code": "AUTOMATIC_ALLOCATION_REDUCTION",
                "productId": PRODUCT_ID,
                "productName": "Kernels",
                "showAndSellId": OTHER_EVENT_ID,
                "sellableKernelQty": 2,
                "totalAssignedQty": 3,
                "overageQty": 1,
                "message": f"Product Kernels allocation for event {OTHER_EVENT_ID} is automatically reduced from 3 to 2",
            }
        ]

    def test_reducing_to_zero_releases_the_whole_remainder(self):
        afternoon = _allocation(OTHER_EVENT_ID, AFTERNOON_START, "2026-01-15T15:00:00Z", 5, released=2)
        reductions, warnings = sales.plan_later_allocation_reductions(
            PRODUCT_ID, "Kernels", 0, EVENT_ID, MORNING_START, [afternoon]
        )
        assert reductions[0]["newRemainingQty"] == 0
        assert reductions[0]["newReleasedQty"] == 7  # 2 carried + 5 dropped
        assert reductions[0]["newStatus"] == "RELEASED"
        assert warnings[0]["overageQty"] == 5

    def test_concurrent_tie_break_keeps_the_earlier_event_id(self):
        first = _allocation("EVT#a", AFTERNOON_START, "2026-01-15T15:00:00Z", 2)
        second = _allocation("EVT#b", AFTERNOON_START, "2026-01-15T15:00:00Z", 2, released=1)
        reductions, warnings = sales.plan_later_allocation_reductions(
            PRODUCT_ID, "Kernels", 2, EVENT_ID, MORNING_START, [second, first]
        )
        assert len(reductions) == 1
        assert reductions[0]["showAndSellId"] == "EVT#b"
        assert reductions[0]["newRemainingQty"] == 0
        assert reductions[0]["newReleasedQty"] == 3  # 1 carried + 2 dropped
        assert reductions[0]["newStatus"] == "RELEASED"
        assert len(warnings) == 1

    def test_sequential_windows_never_compete(self):
        morning = _allocation("EVT#a", AFTERNOON_START, "2026-01-15T15:00:00Z", 2)
        evening = _allocation("EVT#c", "2026-01-15T15:00:00Z", "2026-01-15T17:00:00Z", 2)
        reductions, warnings = sales.plan_later_allocation_reductions(
            PRODUCT_ID, "Kernels", 2, EVENT_ID, MORNING_START, [evening, morning]
        )
        assert reductions == []
        assert warnings == []

    def test_only_later_open_allocations_of_other_events_are_candidates(self):
        own = _allocation(EVENT_ID, AFTERNOON_START, "2026-01-15T15:00:00Z", 99)
        released = _allocation("EVT#x", AFTERNOON_START, "2026-01-15T15:00:00Z", 99, status="RELEASED")
        earlier = _allocation("EVT#y", "2026-01-15T07:00:00Z", "2026-01-15T08:00:00Z", 99)
        candidate = _allocation("EVT#z", AFTERNOON_START, "2026-01-15T15:00:00Z", 3)
        reductions, warnings = sales.plan_later_allocation_reductions(
            PRODUCT_ID, "Kernels", 1, EVENT_ID, MORNING_START, [own, released, earlier, candidate]
        )
        assert len(reductions) == 1
        assert reductions[0]["showAndSellId"] == "EVT#z"
        assert len(warnings) == 1

    def test_boundary_instants_compare_canonically_across_formats(self):
        offset_start = "2026-01-15T13:00:00+00:00"
        offset_end = "2026-01-15T15:00:00+00:00"
        boundary = _allocation(OTHER_EVENT_ID, offset_start, offset_end, 3)
        reductions, _warnings = sales.plan_later_allocation_reductions(
            PRODUCT_ID, "Kernels", 2, EVENT_ID, "2026-01-15T13:00:00Z", [boundary]
        )
        assert len(reductions) == 1  # an offset-formatted start at the instant is still "later"

    def test_garbage_timestamps_are_refused(self):
        garbage = _allocation(OTHER_EVENT_ID, "not-a-timestamp", "2026-01-15T15:00:00Z", 3)
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sales.plan_later_allocation_reductions(
                PRODUCT_ID, "Kernels", 2, EVENT_ID, MORNING_START, [garbage]
            ),
        )

    def test_no_candidates_yields_no_plans(self):
        assert sales.plan_later_allocation_reductions(PRODUCT_ID, "Kernels", 5, EVENT_ID, MORNING_START, []) == ([], [])

    def test_earlier_open_allocation_reduces_later_candidate_without_being_reduced(self):
        earlier = _allocation("EVT#early", "2026-01-15T10:00:00Z", "2026-01-15T15:00:00Z", 2)
        later = _allocation("EVT#late", "2026-01-15T13:30:00Z", "2026-01-15T16:00:00Z", 3)
        reductions, warnings = sales.plan_later_allocation_reductions(
            PRODUCT_ID, "Kernels", 3, EVENT_ID, AFTERNOON_START, [earlier, later]
        )
        assert reductions == [
            {
                "showAndSellId": "EVT#late",
                "productId": PRODUCT_ID,
                "newRemainingQty": 1,
                "newReleasedQty": 2,
                "newStatus": "OPEN",
            }
        ]
        assert [warning["showAndSellId"] for warning in warnings] == ["EVT#late"]
        assert warnings[0]["overageQty"] == 2


class TestFinalizationPreview:
    def test_ended_event_with_confirmed_scouts_can_finalize(self):
        event = _event(pool=6000, split="TIME_WORKED")
        signups = [
            _signup("PROFILE#a", minutes=10),
            _signup("PROFILE#b", minutes=20),
            _signup("PROFILE#c", minutes=30),
        ]
        cash_sale = _sale_row(2500, "CASH", [_sale_line(PRODUCT_ID, 2)])
        check_sale = _sale_row(2000, "CHECK", [_sale_line(OTHER_PRODUCT_ID, 1)])
        allocations = [_allocation(EVENT_ID, MORNING_START, "2026-01-15T13:00:00Z", 4)]
        preview = sales.build_finalization_preview(event, allocations, signups, [cash_sale, check_sale], NAMES, "ENDED")
        assert preview["showAndSellId"] == EVENT_ID
        assert preview["effectiveStatus"] == "ENDED"
        assert preview["canFinalize"] is True
        assert preview["blockingReasons"] == []
        assert preview["wholePoolCents"] == 6000
        assert preview["splitMethod"] == "TIME_WORKED"
        assert preview["eligibleScoutCount"] == 3
        assert [row["baseShareCents"] for row in preview["baseShares"]] == [1000, 2000, 3000]
        assert preview["unassignedCents"] == 0
        assert preview["expectedCashCents"] == 2500
        assert preview["expectedReturns"] == [
            {"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 4},
            {"productId": OTHER_PRODUCT_ID, "productName": "Batteries", "expectedReturnQty": 0},
        ]
        assert preview["allocations"] == allocations
        assert preview["sales"] == [cash_sale, check_sale]
        assert preview["priorFinalization"] is None

    def test_active_event_is_blocked_by_its_status(self):
        preview = sales.build_finalization_preview(_event(), [], [], [], NAMES, "ACTIVE")
        assert preview["canFinalize"] is False
        assert preview["blockingReasons"] == [
            "Only an ENDED or REOPENED Show & Sell event can be finalized, not ACTIVE",
            "A non-zero whole pool requires at least one confirmed scout",
            "6000 unassigned cent(s) remain; assign all rounding cents before finalizing",
        ]

    def test_reopened_event_can_finalize(self):
        preview = sales.build_finalization_preview(_event(pool=0), [], [], [], NAMES, "REOPENED")
        assert preview["canFinalize"] is True

    def test_non_zero_pool_without_scouts_blocks_on_both_counts(self):
        preview = sales.build_finalization_preview(_event(pool=6000), [], [], [], NAMES, "ENDED")
        assert preview["canFinalize"] is False
        assert preview["eligibleScoutCount"] == 0
        assert preview["blockingReasons"] == [
            "A non-zero whole pool requires at least one confirmed scout",
            "6000 unassigned cent(s) remain; assign all rounding cents before finalizing",
        ]

    def test_zero_minute_signups_are_not_confirmed_scouts(self):
        preview = sales.build_finalization_preview(
            _event(pool=6000), [], [_signup("PROFILE#a", minutes=0)], [], NAMES, "ENDED"
        )
        assert "A non-zero whole pool requires at least one confirmed scout" in preview["blockingReasons"]

    def test_unassigned_rounding_cents_block_finalization(self):
        preview = sales.build_finalization_preview(
            _event(pool=10000, split="EQUAL"),
            [],
            [_signup("PROFILE#a"), _signup("PROFILE#b"), _signup("PROFILE#c")],
            [],
            NAMES,
            "ENDED",
        )
        assert preview["canFinalize"] is False
        assert preview["unassignedCents"] == 1
        assert preview["blockingReasons"] == [
            "1 unassigned cent(s) remain; assign all rounding cents before finalizing"
        ]

    def test_zero_pool_without_scouts_still_can_finalize(self):
        preview = sales.build_finalization_preview(_event(pool=0), [], [], [], NAMES, "ENDED")
        assert preview["canFinalize"] is True
        assert preview["blockingReasons"] == []
        assert preview["unassignedCents"] == 0

    def test_event_defaults_fill_missing_keys(self):
        preview = sales.build_finalization_preview({}, [], [], [], NAMES, "ENDED")
        assert preview["showAndSellId"] is None
        assert preview["wholePoolCents"] == 0
        assert preview["splitMethod"] == "EQUAL"
        assert preview["canFinalize"] is True

    def test_voided_sales_drop_out_of_every_count(self):
        live = _sale_row(2500, "CASH", [_sale_line(PRODUCT_ID, 2)])
        voided = _sale_row(9999, "CASH", [_sale_line(OTHER_PRODUCT_ID, 5)], status="VOIDED")
        preview = sales.build_finalization_preview(_event(pool=0), [], [], [live, voided], NAMES, "ENDED")
        assert preview["sales"] == [live]
        assert preview["expectedCashCents"] == 2500
        assert [row["productId"] for row in preview["expectedReturns"]] == [PRODUCT_ID]

    def test_prior_finalization_reshapes_expected_returns(self):
        prior = {
            "returnLines": [{"productId": PRODUCT_ID, "actualReturnQty": 4}],
            "sales": [_sale_row(500, "CASH", [_sale_line(PRODUCT_ID, 1)])],
        }
        current = [_sale_row(1250, "CASH", [_sale_line(PRODUCT_ID, 6)])]
        preview = sales.build_finalization_preview(_event(pool=0), [], [], current, NAMES, "ENDED", prior)
        assert preview["priorFinalization"] is prior
        assert preview["expectedReturns"] == [
            {"productId": PRODUCT_ID, "productName": "Kernels", "expectedReturnQty": 0}
        ]

    def test_sanitize_rounding_draft_drops_stale_invalid_and_over_allocated_entries(self):
        eligible = {"PROFILE#a", "PROFILE#b"}
        assert sales.sanitize_rounding_draft(None, eligible, 2) == {}
        assert sales.sanitize_rounding_draft({"PROFILE#a": 1}, eligible, 0) == {}
        draft: dict[str, Any] = {
            "PROFILE#ghost": 1,
            "PROFILE#a": True,
            "PROFILE#b": 1,
            "PROFILE#c": 1,
        }
        assert sales.sanitize_rounding_draft(draft, eligible, 2) == {"PROFILE#b": 1}
        assert sales.sanitize_rounding_draft({"PROFILE#a": 0, "PROFILE#b": 2}, eligible, 1) == {}
        assert sales.sanitize_rounding_draft({"PROFILE#a": 1, "PROFILE#b": 2}, eligible, 2) == {"PROFILE#a": 1}
        assert sales.sanitize_rounding_draft({"PROFILE#a": 1.5, "PROFILE#b": 1}, eligible, 2) == {"PROFILE#b": 1}  # type: ignore[dict-item]

    def test_complete_rounding_draft_unblocks_preview_while_keeping_raw_unassigned(self):
        signups = [_signup("PROFILE#a"), _signup("PROFILE#b"), _signup("PROFILE#c")]
        preview = sales.build_finalization_preview(
            _event(pool=10000, split="EQUAL"),
            [],
            signups,
            [],
            NAMES,
            "ENDED",
            rounding_draft={"PROFILE#b": 1},
        )
        assert preview["unassignedCents"] == 1
        assert preview["canFinalize"] is True
        assert preview["blockingReasons"] == []
