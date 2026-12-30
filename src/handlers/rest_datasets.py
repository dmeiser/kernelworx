from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, cast

from boto3.dynamodb.conditions import Key

from . import show_sell_common as common
from .inventory_fulfillment_ops import _decode_order_cursor, _parse_limit
from .show_sell_signups_ops import _load_campaign_by_id

if TYPE_CHECKING:  # pragma: no cover
    from src.storage import unit_ledger as ledger
    from src.utils import ids, unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from storage import unit_ledger as ledger
        from utils import ids, unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..storage import unit_ledger as ledger
        from ..utils import ids, unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.pagination import query_all_items

router = Router()

_NO_STORE = "no-store"
_SNAPSHOT_CACHE_CONTROL = "private, max-age=86400, immutable"
_UNIT_ORDERS_GSI = "unitCampaignId-orderSortKey-index"
_PROFILE_UC_INDEX = "profileId-unitCampaignId-index"
_PROFILE_SK_INDEX = "profileId-sk-index"
_PROFILE_ID_GSI = "profileId-index"
_POSITIVE_INT_RE = re.compile(r"[0-9]+")


def _first_str(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value:
            return value
    return ""


def _opt_id(raw: Any, ensure_fn: Callable[[str | None], str | None]) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    norm = ensure_fn(raw.strip())
    if not norm or not ids.is_safe_id_part(ids.strip_prefix(norm)):
        return None
    return norm


def _require_id_param(raw: Any, ensure_fn: Callable[[str | None], str | None], label: str) -> str:
    norm = _opt_id(raw, ensure_fn)
    if norm is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is invalid")
    return norm


def _int_cents(mapping: Mapping[str, Any]) -> dict[str, Any]:
    return {str(k): ledger.as_int(v) if str(k).endswith("Cents") else v for k, v in mapping.items()}


def _map_mappings(items: Sequence[Any], fn: Callable[[Mapping[str, Any]], dict[str, Any]]) -> list[dict[str, Any]]:
    return [fn(item) for item in items if isinstance(item, Mapping)]


def _sk_prefix(rows: Sequence[Mapping[str, Any]], prefix: str) -> list[Mapping[str, Any]]:
    return [r for r in rows if str(r.get("sk", "")).startswith(prefix)]


def _event_prefix_rows(rows: Sequence[Mapping[str, Any]], prefix: str, eid: str) -> list[Mapping[str, Any]]:
    return [r for r in rows if str(r.get("sk", "")).startswith(prefix) and r.get("showAndSellId") == eid]


def _query_uc_partition(uc_pk: str) -> list[dict[str, Any]]:
    return query_all_items(
        tables.unit_campaign_ledger,
        {"KeyConditionExpression": Key("pk").eq(uc_pk), "ConsistentRead": True},
    )


def _query_uc_signups(uc_pk: str) -> list[dict[str, Any]]:
    return query_all_items(
        tables.unit_campaign_ledger,
        {
            "KeyConditionExpression": Key("pk").eq(uc_pk) & Key("sk").begins_with("SIGNUP#"),
            "ConsistentRead": True,
        },
    )


def _load_uc_admin_context(caller_id: str, raw_uc_id: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    uc_pk = _require_id_param(raw_uc_id, ids.ensure_unit_campaign_id, "unitCampaignId")
    meta, uc = unit_auth.verify_unit_campaign_admin(caller_id, uc_pk)
    return meta, uc, uc_pk


def _load_event_admin_context(
    caller_id: str, raw_eid: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    eid = _require_id_param(raw_eid, ids.ensure_show_and_sell_id, "showAndSellId")
    meta, uc, event = common.load_event_for_admin(caller_id, eid)
    return meta, uc, event, eid


def _load_scout_campaign_context(raw_cid: str) -> tuple[str, dict[str, Any], str]:
    cid = _require_id_param(raw_cid, ids.ensure_campaign_id, "campaignId")
    loaded_cid, camp = _load_campaign_by_id(cid)
    return loaded_cid, camp, str(camp["profileId"])


def _catalog_for_id(raw_id: Any) -> dict[str, Any]:
    if not isinstance(raw_id, str) or not raw_id:
        return {}
    return ledger.load_catalog(raw_id)


def _unit_dict(meta: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "unitId": _first_str(meta.get("unitId")),
        "displayName": _first_str(meta.get("displayName")),
        "unitType": _first_str(meta.get("unitType")),
        "unitNumber": ledger.as_int(meta.get("unitNumber")),
        "city": _first_str(meta.get("city")),
        "state": _first_str(meta.get("state")),
        "timezone": _first_str(meta.get("timezone"), "UTC"),
        "splitDefault": _first_str(meta.get("splitDefault"), "EQUAL"),
        "councilNeedBasis": _first_str(meta.get("councilNeedBasis"), "PHYSICAL_STOCK"),
    }


def _uc_dict(uc: Mapping[str, Any], catalog_name: str) -> dict[str, Any]:
    return {
        "unitCampaignId": _first_str(uc.get("unitCampaignId")),
        "unitId": _first_str(uc.get("unitId")),
        "campaignName": _first_str(uc.get("campaignName")),
        "campaignYear": ledger.as_int(uc.get("campaignYear")),
        "catalogId": _first_str(uc.get("catalogId")),
        "catalogName": catalog_name,
        "isActive": uc.get("isActive", True) is not False,
        "version": ledger.as_int(uc.get("version"), 1),
    }


def _catalog_product(item: Mapping[str, Any]) -> dict[str, Any]:
    pid = _first_str(item.get("productId"))
    return {
        "productId": pid,
        "productName": _first_str(item.get("productName"), pid),
        "priceCents": ledger.as_int(item.get("priceCents")),
    }


def _catalog_products(catalog: Mapping[str, Any]) -> list[dict[str, Any]]:
    return _map_mappings(common.as_list(catalog, "products"), _catalog_product)


def _format_balance_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "productId": _first_str(row.get("productId")),
        "kernelPhysicalQty": ledger.as_int(row.get("kernelPhysicalQty")),
        "soldInPossessionQty": ledger.as_int(row.get("soldInPossessionQty")),
        "councilOnOrderQty": ledger.as_int(row.get("councilOnOrderQty")),
        "version": ledger.as_int(row.get("version")),
        "updatedAt": _first_str(row.get("updatedAt")),
    }


def _format_custody_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "profileId": _first_str(row.get("profileId")),
        "campaignId": _first_str(row.get("campaignId")),
        "productId": _first_str(row.get("productId")),
        "withScoutQty": ledger.as_int(row.get("withScoutQty")),
        "version": ledger.as_int(row.get("version")),
        "updatedAt": _first_str(row.get("updatedAt")),
    }


def _format_alloc_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return common.format_allocation(row, product_name=_first_str(row.get("productName")))


def _format_member_row(row: Mapping[str, Any], live_names: Mapping[str, str]) -> dict[str, Any]:
    pid = _first_str(row.get("profileId"))
    return {
        "profileId": pid,
        "campaignId": _first_str(row.get("campaignId")),
        "sellerName": _first_str(live_names.get(pid), row.get("sellerName"), pid),
        "status": _first_str(row.get("status"), "ACTIVE"),
        "version": ledger.as_int(row.get("version"), 1),
    }


def _member_sort_key(member: Mapping[str, Any]) -> tuple[str, str]:
    return (str(member.get("sellerName", "")).casefold(), str(member.get("profileId", "")))


def _format_members(members: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    names = unit_auth.hydrate_live_seller_names(members)
    out = [_format_member_row(m, names) for m in members if m.get("profileId")]
    out.sort(key=_member_sort_key)
    return out


def _member_names_map(members: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    return {_first_str(m.get("profileId")): _first_str(m.get("sellerName")) for m in members if m.get("profileId")}


def _credit_event_val(value: Mapping[str, Any]) -> dict[str, int]:
    return {
        "amountCents": ledger.as_int(value.get("amountCents")),
        "actualMinutes": ledger.as_int(value.get("actualMinutes")),
    }


def _credit_events_map(raw: Any) -> dict[str, dict[str, int]]:
    if not isinstance(raw, Mapping):
        return {}
    return {str(k): _credit_event_val(v) for k, v in raw.items() if isinstance(v, Mapping)}


def _credit_summary_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "campaignId": _first_str(row.get("campaignId")),
        "profileId": _first_str(row.get("profileId")),
        "approvedAmountCents": ledger.as_int(row.get("approvedAmountCents")),
        "byShowAndSellId": _credit_events_map(row.get("byShowAndSellId")),
        "version": ledger.as_int(row.get("version")),
        "updatedAt": _first_str(row.get("updatedAt")),
    }


def _credit_summary_or_none(row: dict[str, Any] | None) -> dict[str, Any] | None:
    return _credit_summary_row(row) if row is not None else None


def _redact_buyer_contact(mapping: Mapping[str, Any]) -> dict[str, Any]:
    out = _int_cents(mapping)
    out.pop("buyerPhone", None)
    out.pop("buyerEmail", None)
    return out


def _format_admin_sale(item: Mapping[str, Any]) -> dict[str, Any]:
    sale = _redact_buyer_contact(common.format_sale(item))
    sale["paymentMethodSnapshot"] = _int_cents(common.as_dict(sale, "paymentMethodSnapshot"))
    sale["lineItems"] = _map_mappings(common.as_list(sale, "lineItems"), _int_cents)
    sale["priorRevisions"] = _map_mappings(common.as_list(sale, "priorRevisions"), _redact_buyer_contact)
    return sale


def _format_finals(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    finals = [common.format_finalization(r) for r in rows]
    finals.sort(key=lambda f: (_first_str(f.get("showAndSellId")), -ledger.as_int(f.get("versionNumber"))))
    return finals


def _format_event_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [common.format_event(r) for r in rows if r.get("showAndSellId")]


def _format_signup_rows(rows: Sequence[Mapping[str, Any]], names: Mapping[str, str]) -> list[dict[str, Any]]:
    return [
        common.format_signup(r, seller_name=names.get(common.signup_profile_id(r), ""))
        for r in rows
        if r.get("showAndSellId")
    ]


def _format_order_ds_line(line: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "lineItemId": _first_str(line.get("lineItemId")),
        "productId": _first_str(line.get("productId")),
        "productName": _first_str(line.get("productName")),
        "quantity": ledger.as_int(line.get("quantity")),
        "pricePerUnitCents": ledger.as_int(line.get("pricePerUnitCents")),
        "subtotalCents": ledger.as_int(line.get("subtotalCents")),
        "fulfilledQuantity": ledger.as_int(line.get("fulfilledQuantity")),
    }


def _format_order_ds_fulfillment(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "fulfillmentId": _first_str(entry.get("fulfillmentId")),
        "lineItemId": _first_str(entry.get("lineItemId")),
        "productId": _first_str(entry.get("productId")),
        "quantity": ledger.as_int(entry.get("quantity")),
        "source": _first_str(entry.get("source")),
        "createdAt": _first_str(entry.get("createdAt")),
    }


def _order_seller_name(row: Mapping[str, Any], live_names: Mapping[str, str], member_names: Mapping[str, str]) -> str:
    pid = _first_str(row.get("profileId"))
    return _first_str(live_names.get(pid), member_names.get(pid), pid)


def _format_order_lines_item(
    row: Mapping[str, Any], live_names: Mapping[str, str], member_names: Mapping[str, str]
) -> dict[str, Any]:
    return {
        "orderId": _first_str(row.get("orderId")),
        "campaignId": _first_str(row.get("campaignId")),
        "profileId": _first_str(row.get("profileId")),
        "sellerName": _order_seller_name(row, live_names, member_names),
        "orderDate": _first_str(row.get("orderDate")),
        "orderSortKey": _first_str(row.get("orderSortKey")),
        "status": _first_str(row.get("status")),
        "paymentMethod": _first_str(row.get("paymentMethod")),
        "totalAmountCents": ledger.as_int(row.get("totalAmountCents")),
        "lineItems": _map_mappings(common.as_list(row, "lineItems"), _format_order_ds_line),
        "fulfillments": _map_mappings(common.as_list(row, "fulfillments"), _format_order_ds_fulfillment),
    }


def _row_profile_ids(rows: Sequence[Mapping[str, Any]]) -> set[str]:
    return {_first_str(r.get("profileId")) for r in rows if r.get("profileId")}


def _parse_finalization_version(raw: str | None) -> int | None:
    if raw is None:
        return None
    if _POSITIVE_INT_RE.fullmatch(raw) is None or int(raw) < 1:
        raise AppError(ErrorCode.INVALID_INPUT, "finalizationVersion must be a positive integer")
    return int(raw)


def _version_info(fin: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "versionNumber": ledger.as_int(fin.get("versionNumber")),
        "finalizationId": _first_str(fin.get("finalizationId"), fin.get("sk")),
        "status": _first_str(fin.get("status")),
        "approvedAt": _first_str(fin.get("approvedAt")),
    }


def _available_versions(finals: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = [_version_info(f) for f in finals]
    out.sort(key=lambda v: int(v["versionNumber"]), reverse=True)
    return out


def _find_finalization(finals: Sequence[Mapping[str, Any]], version: int) -> dict[str, Any] | None:
    for fin in finals:
        if ledger.as_int(fin.get("versionNumber")) == version:
            return dict(fin)
    return None


def _event_dataset_base(
    meta: Mapping[str, Any],
    uc: Mapping[str, Any],
    event: Mapping[str, Any],
    catalog: Mapping[str, Any],
    members: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    return {
        "unit": _unit_dict(meta),
        "unitCampaign": _uc_dict(uc, _first_str(catalog.get("catalogName"))),
        "event": common.format_event(event),
        "products": _catalog_products(catalog),
        "members": list(members),
    }


def _show_sell_snapshot_response(
    base: dict[str, Any], finals: Sequence[Mapping[str, Any]], versions: list[dict[str, Any]], version: int
) -> HttpResponse:
    selected = _find_finalization(finals, version)
    if selected is None:
        raise AppError(ErrorCode.NOT_FOUND, "Finalization version not found")
    payload = {
        **base,
        "mode": "snapshot",
        "finalizationVersion": version,
        "selectedFinalization": selected,
        "availableFinalizationVersions": versions,
    }
    return json_response(payload, cache_control=_SNAPSHOT_CACHE_CONTROL, vary="Authorization")


def _show_sell_live_response(
    uc_pk: str,
    eid: str,
    base: dict[str, Any],
    finals: Sequence[Mapping[str, Any]],
    versions: list[dict[str, Any]],
    names: Mapping[str, str],
) -> HttpResponse:
    rows = _query_uc_partition(uc_pk)
    payload = {
        **base,
        "mode": "live",
        "allocations": _map_mappings(_event_prefix_rows(rows, "ALLOC#", eid), _format_alloc_row),
        "signups": _format_signup_rows(_event_prefix_rows(rows, "SIGNUP#", eid), names),
        "sales": _map_mappings(_event_prefix_rows(rows, "SALE#", eid), _format_admin_sale),
        "weOwe": _map_mappings(_event_prefix_rows(rows, "WE_OWE#", eid), common.format_we_owe),
        "finalizations": list(finals),
        "availableFinalizationVersions": versions,
    }
    return json_response(payload, cache_control=_NO_STORE)


def get_unit_campaign_dataset(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc, uc_pk = _load_uc_admin_context(caller_id, req.path_params["unitCampaignId"])
    catalog = ledger.load_catalog(str(uc["catalogId"]))
    rows = _query_uc_partition(uc_pk)
    members = _format_members(ledger.load_uc_members(uc_pk))
    names = {str(m["profileId"]): str(m["sellerName"]) for m in members}
    products = _catalog_products(catalog)
    return json_response(
        {
            "unit": _unit_dict(meta),
            "unitCampaign": _uc_dict(uc, _first_str(catalog.get("catalogName"))),
            "products": products,
            "members": members,
            "balances": _map_mappings(_sk_prefix(rows, "BAL#"), _format_balance_row),
            "custody": _map_mappings(_sk_prefix(rows, "CUSTODY#"), _format_custody_row),
            "events": _format_event_rows(_sk_prefix(rows, "EVENT#")),
            "allocations": _map_mappings(_sk_prefix(rows, "ALLOC#"), _format_alloc_row),
            "signups": _format_signup_rows(_sk_prefix(rows, "SIGNUP#"), names),
            "sales": _map_mappings(_sk_prefix(rows, "SALE#"), _format_admin_sale),
            "weOwe": _map_mappings(_sk_prefix(rows, "WE_OWE#"), common.format_we_owe),
            "finalizations": _format_finals(_sk_prefix(rows, "FINAL#")),
            "creditSummaries": _map_mappings(_sk_prefix(rows, "CREDIT_SUMMARY#"), _credit_summary_row),
            "movements": _map_mappings(_sk_prefix(rows, "MOV#"), ledger.format_movement),
        },
        cache_control=_NO_STORE,
    )


def get_unit_campaign_order_lines(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    _, _, uc_pk = _load_uc_admin_context(caller_id, req.path_params["unitCampaignId"])
    limit = _parse_limit(req)
    start_key = _decode_order_cursor(req.query_params.get("nextToken"), uc_pk)
    query_kwargs: dict[str, Any] = {
        "IndexName": _UNIT_ORDERS_GSI,
        "KeyConditionExpression": Key("unitCampaignId").eq(uc_pk),
        "Limit": limit,
    }
    if start_key is not None:
        query_kwargs["ExclusiveStartKey"] = start_key
    response = tables.orders.query(**query_kwargs)
    rows = cast(list[Mapping[str, Any]], response.get("Items") or [])
    raw_members = ledger.load_uc_members(uc_pk)
    live_names = unit_auth.hydrate_live_seller_names(raw_members, profile_ids=_row_profile_ids(rows))
    member_names = _member_names_map(raw_members)
    order_lines = [_format_order_lines_item(r, live_names, member_names) for r in rows]
    return json_response(
        {
            "orderLines": order_lines,
            "nextToken": unit_auth.encode_cursor(response.get("LastEvaluatedKey")),
        },
        cache_control=_NO_STORE,
    )


def get_show_and_sell_dataset(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc, event, eid = _load_event_admin_context(caller_id, req.path_params["showAndSellId"])
    version = _parse_finalization_version(req.query_params.get("finalizationVersion"))
    uc_pk = str(uc["unitCampaignId"])
    catalog = ledger.load_catalog(str(uc["catalogId"]))
    finals = _format_finals(ledger.query_ledger_prefix(uc_pk, f"FINAL#{eid}#"))
    versions = _available_versions(finals)
    members = _format_members(common.load_uc_members(uc_pk))
    names = {str(m["profileId"]): str(m["sellerName"]) for m in members}
    base = _event_dataset_base(meta, uc, event, catalog, members)
    if version is not None:
        return _show_sell_snapshot_response(base, finals, versions, version)
    return _show_sell_live_response(uc_pk, eid, base, finals, versions, names)


def _is_campaign_member_row(row: Mapping[str, Any], cid: str) -> bool:
    return (
        str(row.get("sk", "")).startswith("MEMBER#")
        and row.get("campaignId") == cid
        and bool(row.get("unitCampaignId"))
    )


def _first_member_uc(matches: Sequence[Mapping[str, Any]]) -> str:
    for m in matches:
        if m.get("status") == "ACTIVE":
            return str(m["unitCampaignId"])
    return str(matches[0]["unitCampaignId"])


def _member_uc_from_rows(rows: Sequence[Mapping[str, Any]], cid: str) -> str | None:
    matches = [r for r in rows if _is_campaign_member_row(r, cid)]
    if not matches:
        return None
    return _first_member_uc(matches)


def _resolve_campaign_uc_pk(cid: str, campaign: Mapping[str, Any], pid: str) -> str | None:
    direct = _opt_id(campaign.get("unitCampaignId"), ids.ensure_unit_campaign_id)
    if direct is not None:
        return direct
    guard = common.get_unit_item(f"CAMPAIGN_JOIN#{cid}", "GUARD")
    guarded = _opt_id(guard.get("activeUnitCampaignId") if guard else None, ids.ensure_unit_campaign_id)
    if guarded is not None:
        return guarded
    rows = query_all_items(
        tables.units,
        {
            "IndexName": _PROFILE_UC_INDEX,
            "KeyConditionExpression": Key("profileId").eq(pid),
        },
    )
    return _member_uc_from_rows(rows, cid)


def _scout_campaign_dict(
    cid: str, pid: str, camp: Mapping[str, Any], uc_pk: str | None, catalog_name: str
) -> dict[str, Any]:
    return {
        "campaignId": cid,
        "profileId": pid,
        "campaignName": _first_str(camp.get("campaignName")),
        "campaignYear": ledger.as_int(camp.get("campaignYear")),
        "catalogId": _first_str(camp.get("catalogId")),
        "catalogName": catalog_name,
        "startDate": _first_str(camp.get("startDate")),
        "endDate": _first_str(camp.get("endDate")),
        "isActive": camp.get("isActive", True) is not False,
        "totalOrders": ledger.as_int(camp.get("totalOrders")),
        "totalRevenueCents": ledger.as_int(camp.get("totalRevenueCents")),
        "unitId": _first_str(camp.get("unitId")),
        "unitCampaignId": _first_str(uc_pk),
    }


def _scout_order(row: Mapping[str, Any], pid: str) -> dict[str, Any]:
    return {
        "orderId": _first_str(row.get("orderId")),
        "campaignId": _first_str(row.get("campaignId")),
        "profileId": pid,
        "orderDate": _first_str(row.get("orderDate")),
        "status": _first_str(row.get("status")),
        "paymentMethod": _first_str(row.get("paymentMethod")),
        "totalAmountCents": ledger.as_int(row.get("totalAmountCents")),
        "lineItems": _map_mappings(common.as_list(row, "lineItems"), _format_order_ds_line),
    }


def _own_campaign_orders(cid: str, pid: str) -> list[dict[str, Any]]:
    rows = query_all_items(tables.orders, {"KeyConditionExpression": Key("campaignId").eq(cid)})
    return [_scout_order(r, pid) for r in rows if _first_str(r.get("profileId"), pid) == pid]


def _in_uc_for_profile(row: Mapping[str, Any], uc_pk: str, pid: str) -> bool:
    return row.get("pk") == uc_pk and _first_str(row.get("profileId")) == pid


def _scout_custody_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "campaignId": _first_str(row.get("campaignId")),
        "productId": _first_str(row.get("productId")),
        "withScoutQty": ledger.as_int(row.get("withScoutQty")),
        "version": ledger.as_int(row.get("version")),
    }


def _is_own_signup(row: Mapping[str, Any], pid: str, cid: str) -> bool:
    return common.signup_profile_id(row) == pid and _first_str(row.get("campaignId"), cid) == cid


def _event_map_for_signups(uc_pk: str, rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    eids = sorted({_first_str(r.get("showAndSellId")) for r in rows if r.get("showAndSellId")})
    items = ledger.batch_get_ledger_items(uc_pk, eids)
    return {_first_str(e.get("showAndSellId")): e for e in items if e.get("showAndSellId")}


def _unit_timezone_for_uc(uc_pk: str) -> str:
    uc_meta = common.get_unit_item(uc_pk, "METADATA")
    unit_id = _first_str(uc_meta.get("unitId") if uc_meta else None)
    unit_meta = common.get_unit_item(unit_id, "METADATA") if unit_id else None
    return _first_str(unit_meta.get("timezone") if unit_meta else None, "UTC")


def _slot_window(ev: Mapping[str, Any], slot_id: str) -> tuple[str, str]:
    for slot in common.as_list(ev, "slots"):
        if isinstance(slot, Mapping) and slot.get("slotId") == slot_id:
            return _first_str(slot.get("startAt"), ev.get("startAt")), _first_str(slot.get("endAt"), ev.get("endAt"))
    return _first_str(ev.get("startAt")), _first_str(ev.get("endAt"))


def _my_signup_item(row: Mapping[str, Any], ev: Mapping[str, Any], tz: str) -> dict[str, Any]:
    start_at, end_at = _slot_window(ev, _first_str(row.get("slotId")))
    return {
        "showAndSellId": _first_str(row.get("showAndSellId")),
        "slotId": _first_str(row.get("slotId")),
        "profileId": common.signup_profile_id(row),
        "status": _first_str(row.get("status")),
        "actualMinutes": ledger.as_int(row.get("actualMinutes")),
        "startAt": start_at,
        "endAt": end_at,
        "locationName": _first_str(ev.get("locationName")),
        "address": _first_str(ev.get("address")),
        "timezone": _first_str(ev.get("timezone"), tz),
    }


def _collect_my_signups(
    rows: Sequence[Mapping[str, Any]], ev_map: Mapping[str, Mapping[str, Any]], tz: str
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        ev = ev_map.get(_first_str(row.get("showAndSellId")))
        if ev is not None:
            out.append(_my_signup_item(row, ev, tz))
    return out


def _my_signups(uc_pk: str, cid: str, pid: str) -> list[dict[str, Any]]:
    mine = [r for r in _query_uc_signups(uc_pk) if _is_own_signup(r, pid, cid)]
    ev_map = _event_map_for_signups(uc_pk, mine)
    return _collect_my_signups(mine, ev_map, _unit_timezone_for_uc(uc_pk))


def _scout_unit_data(uc_pk: str | None, cid: str, pid: str) -> dict[str, Any]:
    if uc_pk is None:
        return {"custody": [], "creditSummary": None, "mySignups": []}
    custody_rows = query_all_items(
        tables.unit_campaign_ledger,
        {
            "IndexName": _PROFILE_SK_INDEX,
            "KeyConditionExpression": Key("profileId").eq(pid) & Key("sk").begins_with("CUSTODY#"),
        },
    )
    custody = [_scout_custody_row(r) for r in custody_rows if _in_uc_for_profile(r, uc_pk, pid)]
    summary = ledger.get_ledger_item(uc_pk, ledger.credit_summary_sk(cid))
    return {
        "custody": custody,
        "creditSummary": _credit_summary_or_none(summary),
        "mySignups": _my_signups(uc_pk, cid, pid),
    }


def get_scout_campaign_dataset(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    cid, camp, pid = _load_scout_campaign_context(req.path_params["campaignId"])
    if common.check_profile_access_level(caller_id, pid) == "NONE":
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    catalog = _catalog_for_id(camp.get("catalogId"))
    uc_pk = _resolve_campaign_uc_pk(cid, camp, pid)
    return json_response(
        {
            "campaign": _scout_campaign_dict(cid, pid, camp, uc_pk, _first_str(catalog.get("catalogName"))),
            "products": _catalog_products(catalog),
            "orders": _own_campaign_orders(cid, pid),
            **_scout_unit_data(uc_pk, cid, pid),
        },
        cache_control=_NO_STORE,
    )


def _member_for_uc(uc_pk: str | None, pid: str) -> dict[str, Any] | None:
    return common.get_unit_item(uc_pk, f"MEMBER#{pid}") if uc_pk else None


def _member_campaign_matches(member: Mapping[str, Any] | None, cid: str) -> bool:
    return member is not None and member.get("campaignId") == cid


def _is_unit_admin_for_member(caller_id: str, unit_id: str, member: Mapping[str, Any] | None, cid: str) -> bool:
    if not unit_id:
        return False
    if not _member_campaign_matches(member, cid):
        return False
    try:
        unit_auth.verify_unit_admin(caller_id, unit_id)
    except AppError as exc:
        if exc.error_code == ErrorCode.NOT_FOUND:
            return False
        raise
    return True


def _require_calendar_access(
    caller_id: str, level: str, unit_id: str, member: Mapping[str, Any] | None, cid: str
) -> None:
    if level in ("OWNER", "WRITE"):
        return
    if _is_unit_admin_for_member(caller_id, unit_id, member, cid):
        return
    if level == "READ":
        raise AppError(ErrorCode.FORBIDDEN, "Calendar access requires Owner, WRITE share, or Unit Admin")
    raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")


def can_view_campaign_calendar(caller_id: str, campaign: Mapping[str, Any]) -> bool:
    cid, pid = _first_str(campaign.get("campaignId")), _first_str(campaign.get("profileId"))
    if not cid or not pid:
        return False
    level = common.check_profile_access_level(caller_id, pid)
    if level in ("OWNER", "WRITE"):
        return True
    uc_pk = _resolve_campaign_uc_pk(cid, campaign, pid)
    member = _member_for_uc(uc_pk, pid)
    unit_id = _first_str(member.get("unitId") if member else None, campaign.get("unitId"))
    return _is_unit_admin_for_member(caller_id, unit_id, member, cid)


def _is_active_own_signup(row: Mapping[str, Any], pid: str, cid: str) -> bool:
    return row.get("status") == "ACTIVE" and _is_own_signup(row, pid, cid)


def _clean_uid_part(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", raw)


def _calendar_entry(row: Mapping[str, Any], ev: Mapping[str, Any], tz: str) -> dict[str, Any]:
    eid, slot_id = _first_str(row.get("showAndSellId")), _first_str(row.get("slotId"))
    pid = common.signup_profile_id(row)
    start_at, end_at = _slot_window(ev, slot_id)
    location_name = _first_str(ev.get("locationName"))
    summary = f"Show & Sell - {location_name}" if location_name else "Show & Sell"
    return {
        "uid": f"{_clean_uid_part(eid)}.{_clean_uid_part(slot_id)}.{_clean_uid_part(pid)}@kernelworx.app",
        "showAndSellId": eid,
        "slotId": slot_id,
        "profileId": pid,
        "summary": summary,
        "locationName": location_name,
        "address": _first_str(ev.get("address")),
        "startAt": start_at,
        "endAt": end_at,
        "timezone": _first_str(ev.get("timezone"), tz),
    }


def _collect_calendar_entries(
    rows: Sequence[Mapping[str, Any]], ev_map: Mapping[str, Mapping[str, Any]], tz: str
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        ev = ev_map.get(_first_str(row.get("showAndSellId")))
        if ev is not None:
            out.append(_calendar_entry(row, ev, tz))
    return out


def _calendar_entries_for(uc_pk: str | None, cid: str, pid: str, tz: str) -> list[dict[str, Any]]:
    if uc_pk is None:
        return []
    mine = [r for r in _query_uc_signups(uc_pk) if _is_active_own_signup(r, pid, cid)]
    return _collect_calendar_entries(mine, _event_map_for_signups(uc_pk, mine), tz)


def _seller_name_for_profile(pid: str, fallback: str) -> str:
    items = (
        tables.profiles.query(
            IndexName=_PROFILE_ID_GSI,
            KeyConditionExpression=Key("profileId").eq(pid),
            Limit=1,
        ).get("Items")
        or []
    )
    live = _first_str(items[0].get("sellerName") if items else None)
    return _first_str(live, fallback, pid)


def get_scout_campaign_calendar_data(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    cid, camp, pid = _load_scout_campaign_context(req.path_params["campaignId"])
    level = common.check_profile_access_level(caller_id, pid)
    uc_pk = _resolve_campaign_uc_pk(cid, camp, pid)
    member = _member_for_uc(uc_pk, pid)
    unit_id = _first_str(member.get("unitId") if member else None, camp.get("unitId"))
    _require_calendar_access(caller_id, level, unit_id, member, cid)
    unit_meta = common.get_unit_item(unit_id, "METADATA") if unit_id else None
    tz = _first_str(unit_meta.get("timezone") if unit_meta else None, "UTC")
    seller_name = _seller_name_for_profile(pid, _first_str(member.get("sellerName") if member else None))
    return json_response(
        {
            "campaignId": cid,
            "profileId": pid,
            "sellerName": seller_name,
            "unitId": unit_id,
            "unitCampaignId": _first_str(uc_pk),
            "timezone": tz,
            "entries": _calendar_entries_for(uc_pk, cid, pid, tz),
        },
        cache_control=_NO_STORE,
    )


_ROUTE_TABLE = (
    ("GET", "/api/v1/datasets/unit-campaigns/{unitCampaignId}/dataset", get_unit_campaign_dataset),
    ("GET", "/api/v1/datasets/unit-campaigns/{unitCampaignId}/order-lines", get_unit_campaign_order_lines),
    ("GET", "/api/v1/datasets/show-and-sells/{showAndSellId}/dataset", get_show_and_sell_dataset),
    ("GET", "/api/v1/datasets/scout-campaigns/{campaignId}/dataset", get_scout_campaign_dataset),
    ("GET", "/api/v1/datasets/scout-campaigns/{campaignId}/calendar-data", get_scout_campaign_calendar_data),
)
for _method, _pattern, _handler in _ROUTE_TABLE:
    router.route(_method, _pattern, auth="cognito", require_mfa=False, cache_control=_NO_STORE)(_handler)

from .ui_datasets import register_ui_routes  # noqa: E402

register_ui_routes(router)

lambda_handler = router.as_lambda_handler()
