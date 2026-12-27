"""Show & Sell dataset reads: the admin bundle, credit summaries, and the rounding draft.

Read-only views over one event's allocations, signups, sales, We Owe
obligations, and finalization history, plus the rounding-draft write.
"""

from typing import Any, Dict, List, Mapping, Optional, Tuple

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import money
    from domain import show_and_sell as ss_rules
    from domain import show_and_sell_sales as sales_rules
    from domain.units import BUILT_IN_UNIT_PAYMENT_METHODS, is_valid_unit_qr_attachment_key
    from handlers import inventory_ledger_ops as ledger
    from handlers import show_and_sell_store as store
    from handlers import show_and_sell_we_owe_ops as we_owe
    from handlers import unit_campaign_ops as campaign
    from handlers import unit_payment_ops as payment
    from storage.uow import TransactUnitOfWork
    from utils import errors
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import money
    from ..domain import show_and_sell as ss_rules
    from ..domain import show_and_sell_sales as sales_rules
    from ..domain.units import BUILT_IN_UNIT_PAYMENT_METHODS, is_valid_unit_qr_attachment_key
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import show_and_sell_store as store
    from ..handlers import show_and_sell_we_owe_ops as we_owe
    from ..handlers import unit_campaign_ops as campaign
    from ..handlers import unit_payment_ops as payment
    from ..storage.uow import TransactUnitOfWork
    from ..utils import errors

AppError, ErrorCode = errors.AppError, errors.ErrorCode
Row = Dict[str, Any]
Rows = List[Dict[str, Any]]
OptRow = Optional[Row]

_FINAL_PREFIX = "FINAL#"
_CREDIT_PREFIX = "CREDIT_SUMMARY#"
# Numeric fields coerced to plain ints for a GraphQL view.
_FINAL_INT_FIELDS = ("versionNumber", "sourceEventVersion", "wholePoolCents", "saleCount", "totalConfirmedMinutes")
_FINAL_CASH_FIELDS = (
    "calculatedExpectedCashCents",
    "manualAdjustmentCents",
    "adjustedExpectedCashCents",
    "actualCashCents",
    "discrepancyCents",
)
_RETURN_QTY_FIELDS = ("expectedReturnQty", "actualReturnQty", "varianceQty")
_CREDIT_ROW_FIELDS = ("actualMinutes", "baseShareCents", "roundingCents", "totalCreditCents")
_WARNING_QTY_FIELDS = ("sellableKernelQty", "totalAssignedQty", "overageQty")


def _final_key(pk: str, event_id: str, version_number: int) -> Row:
    return {"pk": pk, "sk": f"{_FINAL_PREFIX}{event_id}#{version_number:04d}"}


def _credit_key(pk: str, db_campaign_id: str) -> Row:
    return {"pk": pk, "sk": f"{_CREDIT_PREFIX}{db_campaign_id}"}


def _coerce_ints(target: Row, source: Row, fields: Tuple[str, ...]) -> None:
    for field in fields:
        target[field] = store._int_of(source.get(field))


def _int_entry_list(entries: Rows, fields: Tuple[str, ...]) -> Rows:
    return [{**entry, **{field: store._int_of(entry.get(field)) for field in fields}} for entry in entries]


def _rounding_draft_map(row: Row) -> Dict[str, int]:
    """The stored rounding draft as ``{profileId: cents}``, positive entries only."""
    raw: Row = row.get("roundingDraftByProfileId") or {}
    return {pid: store._int_of(value) for pid, value in raw.items() if store._int_of(value) > 0}


def _rounding_draft_list(row: Row) -> Rows:
    return [{"profileId": pid, "cents": cents} for pid, cents in sorted(_rounding_draft_map(row).items())]


def _event_view_with_draft(row: Row, now_iso: str) -> Row:
    view: Row = store._event_view(row, now_iso)
    view["roundingDraft"] = _rounding_draft_list(row)
    return view


def _unit_display_name(meta: Row) -> str:
    """The unit's display name, falling back to its type and number."""
    named: str = str(meta.get("displayName") or "").strip()
    return named or f"{meta.get('unitType', '')} {meta.get('unitNumber', '')}".strip()


def _cash_view(raw_cash: Any) -> Row:
    cash: Row = dict(raw_cash or {})
    _coerce_ints(cash, cash, _FINAL_CASH_FIELDS)
    return cash


def _finalization_view(row: Row) -> Row:
    """The ShowAndSellFinalization projection of one stored finalization row."""
    view: Row = {**row}
    for key in ("pk", "sk", "salesSnapshot"):
        view.pop(key, None)
    _coerce_ints(view, row, _FINAL_INT_FIELDS)
    view["cash"] = _cash_view(row.get("cash"))
    view["returnLines"] = _int_entry_list(row.get("returnLines") or [], _RETURN_QTY_FIELDS)
    view["credits"] = _int_entry_list(row.get("credits") or [], _CREDIT_ROW_FIELDS)
    view["warnings"] = _int_entry_list(row.get("warnings") or [], _WARNING_QTY_FIELDS)
    return view


def _event_finalization_rows(pk: str, event_id: str) -> Rows:
    rows = store._prefix_rows(pk, f"{_FINAL_PREFIX}{event_id}#")
    return sorted(rows, key=lambda row: store._int_of(row.get("versionNumber")))


def _event_finalizations(pk: str, event_id: str) -> Rows:
    return [_finalization_view(row) for row in _event_finalization_rows(pk, event_id)]


def _prior_for_preview(row: OptRow) -> OptRow:
    """The latest finalization as the preview's prior snapshot, or None."""
    if row is None:
        return None
    sales = [we_owe._sale_view(sale) for sale in row.get("salesSnapshot") or []]
    return {**_finalization_view(row), "sales": sales}


def _credit_summary_view(row: Row) -> Row:
    view: Row = {**row}
    view.pop("pk", None)
    view.pop("sk", None)
    _coerce_ints(view, row, ("approvedAmountCents", "version"))
    view["entries"] = _int_entry_list(row.get("entries") or [], ("amountCents", "actualMinutes"))
    return view


def _payment_method_summary_row(method: Mapping[str, Any], unit_id: str) -> Row:
    method_id = method.get("paymentMethodId")
    qr_key = method.get("qrCodeS3Key")
    return {
        "paymentMethodId": method_id,
        "displayName": method.get("displayName"),
        "isBuiltIn": bool(method.get("isBuiltIn", False)),
        "isActive": bool(method.get("isActive", False)),
        "hasQrCode": bool(qr_key) and is_valid_unit_qr_attachment_key(str(qr_key), unit_id, str(method_id or "")),
    }


def _builtin_payment_methods(unit_id: str) -> Rows:
    return [_payment_method_summary_row(method, unit_id) for method in BUILT_IN_UNIT_PAYMENT_METHODS]


def _append_unique_method(rows: Rows, seen: set[Any], method: Mapping[str, Any], unit_id: str) -> None:
    mid = method.get("paymentMethodId")
    if mid is None or mid not in seen:
        seen.add(mid)
        rows.append(_payment_method_summary_row(method, unit_id))


def _unit_payment_methods_summary(metadata: Row, unit_id: str) -> Rows:
    rows = _builtin_payment_methods(unit_id)
    seen: set[Any] = {row["paymentMethodId"] for row in rows}
    for method in metadata.get("paymentMethods") or []:
        _append_unique_method(rows, seen, method, unit_id)
    return rows


def _event_allocations(pk: str, event_id: str) -> Rows:
    return [row for row in store._prefix_rows(pk, store._ALLOC_PREFIX) if row.get("showAndSellId") == event_id]


def _product_views(catalog_id: str) -> Rows:
    products = we_owe._catalog_products_full(catalog_id)
    ordered = sorted(products.values(), key=lambda row: (row["sortOrder"], row["productName"], row["productId"]))
    return [
        {
            "productId": str(product.get("productId", "")),
            "productName": str(product.get("productName", "")),
            "description": product.get("description"),
            "priceCents": store._int_of(product.get("priceCents")),
            "sortOrder": store._int_of(product.get("sortOrder")),
        }
        for product in ordered
    ]


def _active_sales(sales: Rows) -> Rows:
    return [sale for sale in sales if sale.get("status") != sales_rules.SALE_STATUS_VOIDED]


def _pool_cents(sales: Rows) -> int:
    return sum(store._int_of(sale.get("totalCents")) for sale in _active_sales(sales))


def _build_preview_view(
    event: Row,
    alloc_views: Rows,
    signup_views: Rows,
    sale_views: Rows,
    we_owe_views: Rows,
    catalog_names: Dict[str, str],
    effective_status: str,
    prior_row: OptRow = None,
) -> Row:
    """The ShowAndSellFinalizationPreview for one event, the draft applied to scout credits."""
    pool = _pool_cents(sale_views)
    split_method = str(event.get("splitMethod", ""))
    eligible = money.aggregate_eligible_scouts(signup_views)
    total_minutes = sum(int(scout["actualMinutes"]) for scout in eligible)
    _, raw_unassigned = money.compute_base_shares(pool, split_method, eligible)
    draft = sales_rules.sanitize_rounding_draft(
        _rounding_draft_map(event), {scout["profileId"] for scout in eligible}, raw_unassigned
    )
    override: Row = {**event, "wholePoolCents": pool, "splitMethod": split_method}
    prior = _prior_for_preview(prior_row)
    raw = sales_rules.build_finalization_preview(
        override, alloc_views, signup_views, sale_views, we_owe_views, catalog_names, effective_status, prior, draft
    )
    scout_previews, _ = money.build_scout_credits(pool, split_method, eligible, draft)
    open_we_owe_count = sum(1 for row in we_owe_views if row.get("status") == sales_rules.WE_OWE_STATUS_OPEN)
    return {
        "wholePoolCents": pool,
        "calculatedExpectedCashCents": raw["expectedCashCents"],
        "splitMethod": split_method,
        "totalConfirmedMinutes": total_minutes,
        "unassignedCents": raw["unassignedCents"],
        "expectedReturns": raw["expectedReturns"],
        "scoutPreviews": scout_previews,
        "openWeOweCount": open_we_owe_count,
        "canFinalize": raw["canFinalize"],
        "blockingReasons": raw["blockingReasons"],
    }


def _selected_finalization(views: Rows, arguments: Dict[str, Any]) -> OptRow:
    """The finalization view at the requested version, or None."""
    if (raw := arguments.get("finalizationVersion")) is None:
        return None
    version = store._require_non_neg_int(raw, "finalizationVersion")
    return next((view for view in views if view["versionNumber"] == version), None)


def show_and_sell_dataset(arguments: Dict[str, Any], caller_id: str) -> Row:
    """The full admin dataset bundle for one Show & Sell event."""
    bundle = store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id)
    campaign_row = campaign._load_unit_campaign(bundle["unitId"], bundle["ucSk"])
    event: Row = bundle["event"]
    pk, event_id = bundle["pk"], str(event.get("showAndSellId", ""))
    now = store._now_canonical()
    effective = store._effective_status(event, now)
    names = ledger._catalog_products(bundle["catalogId"])
    alloc_views = [store._allocation_view(row, names) for row in _event_allocations(pk, event_id)]
    signup_views = [store._signup_view(row) for row in store._prefix_rows(pk, f"{store._SIGNUP_PREFIX}{event_id}#")]
    sale_views = we_owe._event_sales(pk, event_id)
    we_owe_views = we_owe._event_we_owes(pk, event_id)
    final_rows = _event_finalization_rows(pk, event_id)
    final_views = [_finalization_view(row) for row in final_rows]
    selected = _selected_finalization(final_views, arguments)
    prior = final_rows[-1] if final_rows else None
    preview = _build_preview_view(event, alloc_views, signup_views, sale_views, we_owe_views, names, effective, prior)
    return {
        "unitId": bundle["unitId"],
        "unitDisplayName": _unit_display_name(bundle["metadata"]),
        "unitTimezone": bundle["metadata"].get("timezone"),
        "unitCampaignId": bundle["ucId"],
        "campaignName": str(campaign_row.get("campaignName", "")),
        "campaignYear": store._int_of(campaign_row.get("campaignYear")),
        "catalogId": bundle["catalogId"],
        "catalogProducts": _product_views(bundle["catalogId"]),
        "unitPaymentMethods": _unit_payment_methods_summary(bundle["metadata"], bundle["unitId"]),
        "event": _event_view_with_draft(event, now),
        "allocations": alloc_views,
        "signups": signup_views,
        "sales": sale_views,
        "weOweObligations": we_owe_views,
        "finalizationPreview": preview,
        "finalizations": final_views,
        "selectedFinalization": selected,
    }


def unit_campaign_credit_summaries(arguments: Dict[str, Any], caller_id: str) -> Rows:
    """Every credit summary stored on one unit campaign, by seller then profile."""
    bundle = store._unit_campaign_context(payment._clean_text(arguments, "unitCampaignId"), caller_id)
    views = [_credit_summary_view(row) for row in store._prefix_rows(bundle["pk"], _CREDIT_PREFIX)]
    views.sort(key=lambda view: (str(view.get("sellerName") or ""), view["profileId"]))
    return views


def update_show_and_sell_rounding_draft(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Move one event's rounding draft under the event's version guard."""
    bundle = store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id)
    if (replay := store._check_replay(arguments, caller_id, "updateShowAndSellRoundingDraft")) is not None:
        return dict(replay)
    event: Row = bundle["event"]
    pk, event_id = bundle["pk"], str(event.get("showAndSellId", ""))
    now = store._now_canonical()
    expected_version = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    if expected_version != store._int_of(event.get("version")):
        raise AppError(ErrorCode.CONFLICT, "Show & Sell event version changed; re-read and retry")
    ss_rules.require_not_locked(store._effective_status(event, now), "update the rounding draft")
    signup_views = [store._signup_view(row) for row in store._prefix_rows(pk, f"{store._SIGNUP_PREFIX}{event_id}#")]
    eligible = money.aggregate_eligible_scouts(signup_views)
    pool = _pool_cents(we_owe._event_sales(pk, event_id))
    _, unassigned = money.compute_base_shares(pool, str(event.get("splitMethod", "")), eligible)
    raw = arguments.get("roundingAssignments")
    draft_map = money.validate_rounding_assignments(
        raw, [scout["profileId"] for scout in eligible], unassigned, require_complete=False
    )
    updated_event: Row = dict(event)
    updated_event["roundingDraftByProfileId"] = draft_map
    updated_event["version"] = expected_version + 1
    updated_event["updatedAt"] = now
    view = _event_view_with_draft(updated_event, now)

    def queue(unit: TransactUnitOfWork) -> Tuple[Optional[Dict[str, Any]], None]:
        store._queue_event_fields_update(
            unit, pk, event_id, {"roundingDraftByProfileId": draft_map}, expected_version, now
        )
        return view, None

    return store._commit_write(arguments, caller_id, "updateShowAndSellRoundingDraft", event_id, queue)
