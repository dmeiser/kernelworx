"""Reporting dataset reads: the unit-campaign admin bundle, its order lines, and the scout dataset.

Slice 6A's read-only replacement for the retired reporting Lambda: GetItem/Query only, zero
writes, zero S3, zero Cognito; tables resolve per call, never at module level.
"""

from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple, cast

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import inventory as inventory_rules
    from domain import show_and_sell as ss_rules
    from handlers import inventory_ledger_ops as ledger
    from handlers import show_and_sell_dataset_ops as dataset
    from handlers import show_and_sell_store as store
    from handlers import show_and_sell_we_owe_ops as we_owe
    from handlers import unit_campaign_ops as campaign
    from handlers import unit_payment_ops as payment
    from utils import dynamodb, errors, ids, pagination
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import inventory as inventory_rules
    from ..domain import show_and_sell as ss_rules
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import show_and_sell_dataset_ops as dataset
    from ..handlers import show_and_sell_store as store
    from ..handlers import show_and_sell_we_owe_ops as we_owe
    from ..handlers import unit_campaign_ops as campaign
    from ..handlers import unit_payment_ops as payment
    from ..utils import dynamodb, errors, ids, pagination

AppError, ErrorCode = errors.AppError, errors.ErrorCode
Row = Dict[str, Any]
Rows = List[Dict[str, Any]]

_CAMPAIGN_ID_GSI, _PROFILE_GSI = "campaignId-index", "profileId-sk-index"
_JOIN_PK_PREFIX, _ACTIVE_UC_ATTR = "CAMPAIGN_JOIN#", "activeUnitCampaignId"
_CANCELLED_STATUS, _FINALIZED_STATUS, _ACTIVE_STATUS = "CANCELLED", "FINALIZED", "ACTIVE"
# The order-line fields the view coerces to plain ints, in view order.
_LINE_INT_FIELDS = ("quantity", "fulfilledQuantity", "pricePerUnitCents", "subtotalCents")


def _cached_seller(pid: str, cache: Dict[str, Optional[str]], real: Callable[[str], Optional[str]]) -> Optional[str]:
    """One seller name per profile: the cache, falling back to the captured real lookup."""
    if pid not in cache:
        cache[pid] = real(pid)
    return cache[pid]


@contextmanager
def _seller_name_memo(cache: Dict[str, Optional[str]]) -> Iterator[None]:
    """Route ledger._seller_name through the cache for the block: one GSI read per profile."""
    real = ledger._seller_name
    ledger._seller_name = lambda pid: _cached_seller(pid, cache, real)
    try:
        yield
    finally:
        ledger._seller_name = real


def _roster_rows(pk: str, prefix: str) -> Rows:
    """Every membership row under one unit partition (strongly consistent, paginated)."""
    spec: Row = {"KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)"}
    spec["ExpressionAttributeValues"] = {":pk": pk, ":prefix": prefix}
    spec["ConsistentRead"] = True
    return cast(Rows, pagination.query_all_items(store._units(), spec))


def _roster_member(row: Row, cache: Dict[str, Optional[str]]) -> Row:
    """One membership row as its UnitCampaignRosterMember view."""
    profile_id, campaign_id = str(row.get("profileId", "")), str(row.get("campaignId", ""))
    camp = ledger._gsi_first(dynamodb.tables.campaigns, _CAMPAIGN_ID_GSI, "campaignId", campaign_id)
    camp_view = camp or {}
    view: Row = {"profileId": profile_id, "campaignId": campaign_id}
    view.update({"sellerName": _cached_seller(profile_id, cache, ledger._seller_name) or row.get("sellerName")})
    view.update({"campaignName": camp_view.get("campaignName"), "scoutCampaignCatalogId": camp_view.get("catalogId")})
    view.update(
        {"status": str(row.get("status", "")), "joinedAt": row.get("joinedAt"), "removedAt": row.get("removedAt")}
    )
    return {**view, "version": store._int_of(row.get("version"))}


def _roster_views(pk: str, prefix: str, cache: Dict[str, Optional[str]]) -> Rows:
    """The unit campaign's roster, sorted by seller name then profile id."""
    views = [_roster_member(row, cache) for row in _roster_rows(pk, prefix)]
    views.sort(key=lambda view: (str(view.get("sellerName") or ""), str(view["profileId"])))
    return views


def _inventory_positions(bundle: Row, names: Dict[str, str]) -> Rows:
    """Every catalog product's InventoryPosition from the BAL# rows and demand sums."""
    balances = ledger._fold_rows(ledger._prefix_rows(bundle["pk"], ledger._BAL_PREFIX), ledger._BAL_PREFIX)
    a, o, s, u = ledger._demand_sums(bundle)
    positions: Rows = []
    for pid, name in names.items():
        sums = {"assigned": a.get(pid, 0), "owed": o.get(pid, 0), "scout": s.get(pid, 0), "unfulfilled": u.get(pid, 0)}
        positions.append(ledger._position_from(pid, name, balances.get(pid, {}), sums))
    return positions


def _custody_balances(bundle: Row, names: Dict[str, str], cache: Dict[str, Optional[str]]) -> Rows:
    """Every custody balance of the unit campaign as its ScoutCustodyBalance view."""
    with _seller_name_memo(cache):
        rows = ledger._prefix_rows(bundle["pk"], ledger._CUSTODY_PREFIX)
        return [ledger._custody_view(bundle, row, names) for row in rows]


def _event_core_views(pk: str, names: Dict[str, str], now: str, cache: Dict[str, Optional[str]]) -> Dict[str, Rows]:
    """Events, allocations, signups, and sales of one unit campaign, in contract order."""
    with _seller_name_memo(cache):
        events = [store._event_view(row, now) for row in store._prefix_rows(pk, store._EVENT_PREFIX)]
        events.sort(key=lambda view: view["startAt"])
        allocations = [store._allocation_view(row, names) for row in store._prefix_rows(pk, store._ALLOC_PREFIX)]
        signups = [store._signup_view(row) for row in store._prefix_rows(pk, store._SIGNUP_PREFIX)]
        sales = [we_owe._sale_view(row) for row in store._prefix_rows(pk, we_owe._SALE_PREFIX)]
        sales.sort(key=lambda view: (view["saleAt"], view["saleId"]))
        return {"events": events, "allocations": allocations, "signups": signups, "sales": sales}


def _event_late_views(pk: str) -> Dict[str, Rows]:
    """Finalizations, we-owe obligations, and credit summaries of one unit campaign."""
    finalizations = [dataset._finalization_view(row) for row in store._prefix_rows(pk, dataset._FINAL_PREFIX)]
    finalizations.sort(key=lambda view: (str(view["showAndSellId"]), view["versionNumber"]))
    owed = [we_owe._we_owe_view(row) for row in store._prefix_rows(pk, we_owe._WE_OWE_PREFIX)]
    owed.sort(key=lambda view: (view["createdAt"], view["weOweId"]))
    credits = [dataset._credit_summary_view(row) for row in store._prefix_rows(pk, dataset._CREDIT_PREFIX)]
    credits.sort(key=lambda view: (str(view.get("sellerName") or ""), str(view["profileId"])))
    return {"finalizations": finalizations, "weOweObligations": owed, "creditSummaries": credits}


def unit_campaign_dataset(arguments: Dict[str, Any], caller_id: str) -> Row:
    """The full admin dataset bundle for one unit campaign: roster, inventory, and the event ledger."""
    bundle = store._unit_campaign_context(payment._clean_text(arguments, "unitCampaignId"), caller_id)
    meta, uc_row = bundle["metadata"], campaign._load_unit_campaign(bundle["unitId"], bundle["ucSk"])
    catalog_row, names = campaign._catalog_row(bundle["catalogId"]), ledger._catalog_products(bundle["catalogId"])
    assert catalog_row is not None  # pragma: no cover
    texts = {key: str(meta.get(key, "")) for key in ("unitType", "city", "state", "splitDefault", "councilNeedBasis")}
    cache: Dict[str, Optional[str]] = {}
    pk, now = bundle["pk"], store._now_canonical()
    core, late = _event_core_views(pk, names, now, cache), _event_late_views(pk)
    view: Row = {"unitId": bundle["unitId"], "unitDisplayName": dataset._unit_display_name(meta), **texts}
    view.update({"unitNumber": store._int_of(meta.get("unitNumber")), "unitTimezone": str(meta.get("timezone", ""))})
    view.update({"unitCampaignId": bundle["ucId"], "campaignName": str(uc_row.get("campaignName", ""))})
    view.update(
        {"campaignYear": store._int_of(uc_row.get("campaignYear")), "isActive": bool(uc_row.get("isActive", True))}
    )
    view.update({"catalogId": bundle["catalogId"], "catalogName": catalog_row.get("catalogName")})
    view.update({"catalogProducts": dataset._product_views(bundle["catalogId"])})
    roster = _roster_views(f"UNIT#{bundle['unitId']}", f"{bundle['ucSk']}{campaign._MEMBER_SK_SEPARATOR}", cache)
    view.update({"roster": roster, "inventoryPositions": _inventory_positions(bundle, names)})
    view.update({"custodyBalances": _custody_balances(bundle, names, cache), **core, **late, "snapshotAt": now})
    return view


def _order_page(uc_id: str, key: Optional[Dict[str, Any]], limit: int) -> Tuple[Rows, Optional[Dict[str, Any]]]:
    """One orders page, stepping past empty pages while a cursor remains."""
    rows, last = ledger._query_page(dynamodb.tables.orders, ledger._orders_query(uc_id, key, None, limit))
    while not rows and last is not None:
        rows, last = ledger._query_page(dynamodb.tables.orders, ledger._orders_query(uc_id, last, None, limit))
    return rows, last


def _order_line_view(order: Row, line: Row, idx: int, seller: Optional[str]) -> Row:
    """One strictly PII-redacted order line: identity, product, and quantities only."""
    order_id = str(order.get("orderId", ""))
    line_ints = {field: store._int_of(line.get(field)) for field in _LINE_INT_FIELDS}
    view: Row = {"orderId": order_id, "lineItemId": str(line.get("lineItemId") or f"{order_id}#{idx}")}
    view.update({"profileId": str(order.get("profileId", "")), "campaignId": str(order.get("campaignId", ""))})
    view.update({"sellerName": seller, "orderDate": order.get("orderDate")})
    view.update({"productId": str(line.get("productId", "")), "productName": str(line.get("productName") or "")})
    view.update(line_ints)
    return view


def _order_line_views(row: Row, cache: Dict[str, Optional[str]]) -> Rows:
    """Every line of one order row, resolving the seller name once per profile."""
    seller = _cached_seller(str(row.get("profileId", "")), cache, ledger._seller_name)
    return [_order_line_view(row, line, idx, seller) for idx, line in enumerate(row.get("lineItems") or [])]


def unit_campaign_order_lines(arguments: Dict[str, Any], caller_id: str) -> Row:
    """The PII-redacted order-line page of one unit campaign, cursor-paginated."""
    bundle = store._unit_campaign_context(payment._clean_text(arguments, "unitCampaignId"), caller_id)
    limit = inventory_rules.validate_page_limit(arguments.get("limit"))
    key = inventory_rules.decode_cursor(bundle["ucId"], arguments.get("nextToken"))
    rows, last = _order_page(bundle["ucId"], key, limit)
    cache: Dict[str, Optional[str]] = {}
    items: Rows = [line for row in rows for line in _order_line_views(row, cache)]
    token = inventory_rules.encode_cursor(bundle["ucId"], last) if last else None
    return {"items": items, "nextToken": token}


def _seller_campaign_row(db_campaign_id: str) -> Row:
    """The seller campaign row behind one campaign id; missing is NOT_FOUND."""
    row = ledger._gsi_first(dynamodb.tables.campaigns, _CAMPAIGN_ID_GSI, "campaignId", db_campaign_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    return cast(Row, row)


def _unit_metadata(unit_id: str) -> Row:
    """The unit's METADATA row; missing is NOT_FOUND."""
    row = store._get_item(store._units(), {"pk": f"{store._UNIT_PK_PREFIX}{unit_id}", "sk": store._METADATA_SK})
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")
    return cast(Row, row)


def _participant_events(pk: str) -> Rows:
    """The non-cancelled event rows of one ledger partition, ordered by start time."""
    rows = [row for row in store._prefix_rows(pk, store._EVENT_PREFIX) if row.get("status") != _CANCELLED_STATUS]
    return sorted(rows, key=lambda row: str(row.get("startAt", "")))


def _own_active_signups_by_event(pk: str, profile_id: str, db_campaign_id: str) -> Dict[str, Rows]:
    """The caller's ACTIVE signup rows of one ledger partition, for this seller campaign."""
    out: Dict[str, Rows] = {}
    for row in store._prefix_rows(pk, store._SIGNUP_PREFIX):
        if str(row.get("profileId", "")) == profile_id and row.get("status") == _ACTIVE_STATUS:
            if str(row.get("campaignId", "")) == db_campaign_id:
                out.setdefault(str(row.get("showAndSellId", "")), []).append(row)
    return out


def _signup_projections(rows: Rows) -> Rows:
    """The participant-safe signup projections with their ints coerced."""
    coerced: Rows = []
    for row in rows:
        entry = {**row}
        entry["actualMinutes"] = store._int_of(row.get("actualMinutes"))
        entry["version"] = store._int_of(row.get("version"))
        coerced.append(entry)
    return [ss_rules.project_participant_signup(row) for row in coerced]


def _opportunity_views(
    events: Rows,
    by_event: Dict[str, Rows],
    display: str,
    tz: str,
    uc_name: str,
    now: str,
    catalog_id: str,
    unit_id: str,
    meta: Row,
) -> Rows:
    """The caller's opportunities, one per event, in the events' start-time order."""
    if not events:
        return []
    # The booth-sheet extras load ONCE per call, never once per event: the unit
    # campaign's catalog products, and the hosting unit's STRICTLY ACTIVE payment
    # methods -- a participant must never see an inactive or archived method on
    # the sales sheet or the QR sign.
    catalog_products = dataset._product_views(catalog_id)
    active_methods = [m for m in dataset._unit_payment_methods_summary(meta, unit_id) if m["isActive"]]
    views: Rows = []
    for row in events:
        slots = [store._slot_view(slot) for slot in row.get("slots") or []]
        signups = _signup_projections(by_event.get(str(row.get("showAndSellId", "")), []))
        kw: Row = {"unit_display_name": display, "unit_timezone": tz, "campaign_name": uc_name}
        kw.update({"effective_status": store._effective_status(row, now), "my_signups": signups})
        kw.update({"catalog_products": catalog_products, "unit_payment_methods": active_methods})
        views.append(ss_rules.project_show_and_sell_opportunity({**row, "slots": slots}, **kw))
    return views


def _own_custody_rows(pk: str, profile_id: str, db_campaign_id: str) -> Rows:
    """The caller's custody rows for this seller campaign in one ledger partition."""
    prefix = f"{ledger._CUSTODY_PREFIX}{profile_id}#"
    return [row for row in store._prefix_rows(pk, prefix) if row.get("campaignId") == db_campaign_id]


def _custody_scope_views(rows: Rows, names: Dict[str, str]) -> Rows:
    """The caller's custody balances for this seller campaign, ordered by product name then id."""
    views: Rows = []
    for row in rows:
        pid = str(row.get("productId", ""))
        view: Row = {"productId": pid, "productName": names.get(pid, pid)}
        view.update({"withScoutQty": store._int_of(row.get("withScoutQty"))})
        view.update({"version": store._int_of(row.get("version")), "updatedAt": str(row.get("updatedAt", ""))})
        views.append(view)
    views.sort(key=lambda view: (str(view["productName"]), str(view["productId"])))
    return views


def _approved_credit_views(events: Rows, credit_row: Optional[Row]) -> Rows:
    """One ParticipantApprovedCredit per credit entry, paired with its event's window."""
    by_event_id = {str(row.get("showAndSellId", "")): row for row in events}
    views: Rows = []
    for entry in dataset._credit_summary_view(credit_row or {})["entries"]:
        eid = str(entry.get("showAndSellId", ""))
        event = by_event_id.get(eid)
        if event is not None:
            view: Row = {"showAndSellId": eid, "amountCents": store._int_of(entry.get("amountCents"))}
            view.update({"actualMinutes": store._int_of(entry.get("actualMinutes"))})
            view.update({"locationName": str(event.get("locationName", "")), "startAt": str(event.get("startAt", ""))})
            view.update({"endAt": str(event.get("endAt", ""))})
            views.append(view)
    return views


def _pending_allocation_views(events: Rows, by_event: Dict[str, Rows], now: str) -> Rows:
    """One ParticipantPendingAllocation per open event the participant worked minutes at."""
    views: Rows = []
    for row in events:
        eid = str(row.get("showAndSellId", ""))
        minutes = sum(store._int_of(s.get("actualMinutes")) for s in by_event.get(eid, []))
        if minutes > 0 and str(row.get("status", "")) != _FINALIZED_STATUS:
            view: Row = {"showAndSellId": eid, "locationName": str(row.get("locationName", ""))}
            view.update({"startAt": str(row.get("startAt", "")), "endAt": str(row.get("endAt", ""))})
            view.update({"effectiveStatus": store._effective_status(row, now), "actualMinutes": minutes})
            views.append(view)
    return views


def _commitment_views(events: Rows, by_event: Dict[str, Rows], display: str, tz: str) -> Rows:
    """One ParticipantCommitment per own ACTIVE signup, keyed to its event's slot window."""
    views: Rows = []
    for row in events:
        eid = str(row.get("showAndSellId", ""))
        slots = {str(slot.get("slotId", "")): slot for slot in row.get("slots") or []}
        for signup in by_event.get(eid, []):
            slot = slots.get(str(signup.get("slotId", "")), {})
            minutes = store._int_of(signup.get("actualMinutes"))
            view: Row = {"showAndSellId": eid, "slotId": str(signup.get("slotId", ""))}
            view.update({"slotLabel": slot.get("label"), "locationName": str(row.get("locationName", ""))})
            view.update({"address": row.get("address"), "unitDisplayName": display, "unitTimezone": tz})
            view.update({"startAt": str(slot.get("startAt", "")), "endAt": str(slot.get("endAt", ""))})
            view.update({"actualMinutes": minutes, "status": str(signup.get("status", ""))})
            views.append(view)
    views.sort(key=lambda view: (str(view["startAt"]), str(view["showAndSellId"]), str(view["slotId"])))
    return views


def _profile_ledger_rows(profile_id: str, exclude_pk: Optional[str] = None) -> Rows:
    """Every ledger row projecting the profile id, minus ``exclude_pk``'s partition (the GSI walk)."""
    spec: Row = {"IndexName": _PROFILE_GSI, "KeyConditionExpression": "profileId = :pid"}
    spec["ExpressionAttributeValues"] = {":pid": profile_id}
    rows = cast(Rows, pagination.query_all_items(store._ledger(), spec))
    return [row for row in rows if row.get("pk") != exclude_pk]


def _credit_recovery(rows: Rows, db_campaign_id: str) -> Rows:
    """The approved-credit views this campaign's credit summary rows yield, ordered by event window."""
    credits: Rows = []
    for row in rows:
        if str(row.get("sk", "")) == f"{dataset._CREDIT_PREFIX}{db_campaign_id}":
            credits.extend(_approved_credit_views(_participant_events(str(row["pk"])), row))
    credits.sort(key=lambda credit: (str(credit["startAt"]), str(credit["showAndSellId"])))
    return credits


def _orphan_custody_scopes(rows: Rows, db_campaign_id: str) -> Rows:
    """The caller's custody scope views for this campaign, resolved through each partition's catalog."""
    groups: Dict[str, Rows] = {}
    for row in rows:
        if str(row.get("sk", "")).startswith(ledger._CUSTODY_PREFIX) and row.get("campaignId") == db_campaign_id:
            groups.setdefault(str(row["pk"]), []).append(row)
    scopes: Rows = []
    for pk, group in groups.items():
        unit_id, uc_sk = campaign._split_unit_campaign_id(pk)
        names = ledger._catalog_products(str(campaign._load_unit_campaign(unit_id, uc_sk).get("catalogId", "")))
        scopes.extend(_custody_scope_views(group, names))
    scopes.sort(key=lambda scope: (str(scope["productName"]), str(scope["productId"])))
    return scopes


def _recovery_merge(view: Row, rows: Rows, db_campaign_id: str, active_credits: Rows, active_scopes: Rows) -> None:
    """The campaign's credits and custody scopes: the profile-ledger recovery merged with the active reads."""
    credits = _credit_recovery(rows, db_campaign_id) + active_credits
    credits.sort(key=lambda credit: (str(credit["startAt"]), str(credit["showAndSellId"])))
    view["approvedCredits"] = credits
    view["approvedCreditTotalCents"] = sum(int(credit["amountCents"]) for credit in credits)
    scopes = _orphan_custody_scopes(rows, db_campaign_id) + active_scopes
    scopes.sort(key=lambda scope: (str(scope["productName"]), str(scope["productId"])))
    view["custodyScopes"] = scopes


def scout_campaign_dataset(arguments: Dict[str, Any], caller_id: str) -> Row:
    """The participant-safe reporting dataset for one seller campaign, joined or unjoined."""
    db_campaign_id = ids.ensure_campaign_id(payment._clean_text(arguments, "campaignId"))
    assert db_campaign_id is not None  # pragma: no cover
    camp = _seller_campaign_row(db_campaign_id)
    profile_id = str(camp.get("profileId", ""))
    store.require_profile_access(caller_id, profile_id, "READ")
    now = store._now_canonical()
    view: Row = {"profileId": profile_id, "sellerName": ledger._seller_name(profile_id)}
    view.update({"campaignId": str(camp.get("campaignId", "")), "campaignName": str(camp.get("campaignName", ""))})
    view.update({"campaignYear": store._int_of(camp.get("campaignYear")), "isJoinedToUnitCampaign": False})
    view.update({"unitId": None, "unitDisplayName": None, "unitTimezone": None, "unitCampaignId": None})
    view.update({"unitCampaignName": None, "custodyScopes": [], "opportunities": [], "commitments": []})
    view.update({"approvedCredits": [], "approvedCreditTotalCents": 0, "pendingAllocations": [], "snapshotAt": now})
    guard = store._get_item(store._units(), {"pk": f"{_JOIN_PK_PREFIX}{db_campaign_id}", "sk": store._GUARD_SK})
    uc_id = str((guard or {}).get(_ACTIVE_UC_ATTR, ""))
    if not uc_id:
        _recovery_merge(view, _profile_ledger_rows(profile_id), db_campaign_id, [], [])
        return view
    unit_id, uc_sk = campaign._split_unit_campaign_id(uc_id)
    uc_row = campaign._load_unit_campaign(unit_id, uc_sk)
    meta, pk = _unit_metadata(unit_id), inventory_rules.ledger_pk(uc_id)
    catalog_id = str(uc_row.get("catalogId", ""))
    names = ledger._catalog_products(catalog_id)
    display, tz = dataset._unit_display_name(meta), str(meta.get("timezone", ""))
    events = _participant_events(pk)
    by_event = _own_active_signups_by_event(pk, profile_id, db_campaign_id)
    credit_row = store._get_item(store._ledger(), dataset._credit_key(pk, db_campaign_id))
    view["isJoinedToUnitCampaign"] = True
    view["unitId"] = unit_id
    view["unitDisplayName"] = display
    view["unitTimezone"] = tz
    view["unitCampaignId"] = uc_id
    view["unitCampaignName"] = str(uc_row.get("campaignName", ""))
    active_credits = _approved_credit_views(events, credit_row)
    active_scopes = _custody_scope_views(_own_custody_rows(pk, profile_id, db_campaign_id), names)
    view["opportunities"] = _opportunity_views(
        events, by_event, display, tz, str(uc_row.get("campaignName", "")), now, catalog_id, unit_id, meta
    )
    view["commitments"] = _commitment_views(events, by_event, display, tz)
    view["pendingAllocations"] = _pending_allocation_views(events, by_event, now)
    _recovery_merge(view, _profile_ledger_rows(profile_id, pk), db_campaign_id, active_credits, active_scopes)
    return view
