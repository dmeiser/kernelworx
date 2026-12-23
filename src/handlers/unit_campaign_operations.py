from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Dict, List, Mapping, Optional, Tuple, cast

if TYPE_CHECKING:  # pragma: no cover
    from .unit_common import (
        AppError,
        ErrorCode,
        IdempotentMutationRunner,
        WritePlan,
        _campaign_admin_guard,
        _catalog_products,
        _expected_version,
        _fingerprint,
        _idempotency_key,
        _loaded_or_internal,
        _number,
        _once,
        _optional_argument,
        _optional_boolean,
        _page_argument,
        _positive_int,
        _query_argument,
        _replay,
        _require_input,
        _require_unit_admin_or_not_found,
        _resource_id,
        batch_check_profile_access,
        ensure_catalog_id,
        get_logger,
        inventory_models,
        marker_keys,
        paginate_page,
        require_profile_access,
        route_unit_event,
        tables,
        unit_auth,
        unit_campaign_models,
        unit_models,
        utc_now_iso,
        wire_key,
        wire_value,
    )
else:  # pragma: no cover
    try:  # pragma: no cover
        from handlers.unit_common import (
            AppError,
            ErrorCode,
            IdempotentMutationRunner,
            WritePlan,
            _campaign_admin_guard,
            _catalog_products,
            _expected_version,
            _fingerprint,
            _idempotency_key,
            _loaded_or_internal,
            _number,
            _once,
            _optional_argument,
            _optional_boolean,
            _page_argument,
            _positive_int,
            _query_argument,
            _replay,
            _require_input,
            _require_unit_admin_or_not_found,
            _resource_id,
            batch_check_profile_access,
            ensure_catalog_id,
            get_logger,
            inventory_models,
            marker_keys,
            paginate_page,
            require_profile_access,
            route_unit_event,
            tables,
            unit_auth,
            unit_campaign_models,
            unit_models,
            utc_now_iso,
            wire_key,
            wire_value,
        )
    except ModuleNotFoundError:  # pragma: no cover
        from .unit_common import (
            AppError,
            ErrorCode,
            IdempotentMutationRunner,
            WritePlan,
            _campaign_admin_guard,
            _catalog_products,
            _expected_version,
            _fingerprint,
            _idempotency_key,
            _loaded_or_internal,
            _number,
            _once,
            _optional_argument,
            _optional_boolean,
            _page_argument,
            _positive_int,
            _query_argument,
            _replay,
            _require_input,
            _require_unit_admin_or_not_found,
            _resource_id,
            batch_check_profile_access,
            ensure_catalog_id,
            get_logger,
            inventory_models,
            marker_keys,
            paginate_page,
            require_profile_access,
            route_unit_event,
            tables,
            unit_auth,
            unit_campaign_models,
            unit_models,
            utc_now_iso,
            wire_key,
            wire_value,
        )


if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling

CREATE_UNIT_CAMPAIGN_FIELD = "createUnitCampaign"


UPDATE_UNIT_CAMPAIGN_FIELD = "updateUnitCampaign"


JOIN_PREVIEW_FIELD = "unitCampaignJoinInfo"


JOIN_CONTEXT_FIELD = "unitCampaignJoinContext"


JOIN_UNIT_CAMPAIGN_FIELD = "joinUnitCampaign"


REMOVE_MEMBERSHIP_FIELD = "removeUnitCampaignMembership"


UNIT_CAMPAIGN_FIELD = "unitCampaign"


UNIT_CAMPAIGNS_FIELD = "unitCampaigns"


UNIT_CAMPAIGN_CATALOG_FIELD = "unitCampaignCatalog"


UNIT_CAMPAIGN_ROSTER_FIELD = "unitCampaignRoster"


def campaign_payload(campaign: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "unitCampaignId": campaign["unitCampaignId"],
        "unitId": campaign["unitId"],
        "campaignName": campaign["campaignName"],
        "campaignYear": _number(campaign["campaignYear"]),
        "catalogId": campaign["catalogId"],
        "joinCode": campaign["joinCode"],
        "isActive": bool(campaign["isActive"]),
        "version": _number(campaign["version"]),
        "createdAt": campaign["createdAt"],
        "updatedAt": campaign["updatedAt"],
        "createdByAccountId": campaign["createdByAccountId"],
        "updatedByAccountId": campaign["updatedByAccountId"],
    }


def membership_payload(
    membership: Mapping[str, Any], *, display: Mapping[str, Any], guard_version: Optional[int] = None
) -> Dict[str, Any]:
    return {
        "unitCampaignId": membership["unitCampaignId"],
        "unitId": membership["unitId"],
        "campaignId": membership["campaignId"],
        "profileId": membership["profileId"],
        "scoutName": str(display.get("scoutName", "")),
        "campaignName": str(display.get("campaignName", "")),
        "scoutCampaignCatalogId": display.get("scoutCampaignCatalogId"),
        "status": membership["status"],
        "joinedByAccountId": membership["joinedByAccountId"],
        "joinedAt": membership["joinedAt"],
        "removedByAccountId": membership.get("removedByAccountId"),
        "removedAt": membership.get("removedAt"),
        "version": _number(membership["version"]),
        "guardVersion": None if guard_version is None else _number(guard_version),
    }


def _campaign_marker(*, caller_id: str, operation: str, scope: str, idempotency_key: str) -> Any:
    return marker_keys(
        table_key="unit_campaigns",
        table_name=tables.unit_campaigns.table_name,
        actor_id=caller_id,
        operation=operation,
        scope=scope,
        idempotency_key=idempotency_key,
    )


_JOIN_CODE_ATTEMPTS = 3


def _fresh_join_code() -> str:
    for _ in range(_JOIN_CODE_ATTEMPTS):
        code = str(unit_campaign_models.new_join_code())
        if not unit_campaign_models.join_code_taken(code):
            return code
    raise AppError(ErrorCode.CONFLICT, "Could not allocate a unique join code. Retry the create.")


def _require_usable_catalog(catalog_id: str, caller_id: str) -> None:
    catalog = unit_campaign_models.read_catalog(catalog_id)
    if catalog is None or not unit_campaign_models.catalog_visible_to(catalog, caller_id):
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    if not unit_campaign_models.catalog_is_usable(catalog):
        raise AppError(ErrorCode.INVALID_INPUT, "That catalog is deleted and cannot be used by a new Unit Campaign.")


def _created_campaign_payload(unit_campaign_id: str) -> Dict[str, Any]:
    campaign = _loaded_or_internal(
        unit_campaign_models.read_unit_campaign(unit_campaign_id), "created Unit Campaign could not be loaded"
    )
    return campaign_payload(campaign)


def _create_campaign(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_id = _resource_id(payload, "unitId")
    catalog_id = _resource_id(payload, "catalogId")
    runner = IdempotentMutationRunner()

    keys = _campaign_marker(
        caller_id=caller_id, operation=CREATE_UNIT_CAMPAIGN_FIELD, scope=unit_id, idempotency_key=key
    )
    unit_auth.require_unit_admin(caller_id, unit_id)
    _require_usable_catalog(catalog_id, caller_id)

    replayed = _replay(
        runner,
        keys,
        fingerprint,
        CREATE_UNIT_CAMPAIGN_FIELD,
        lambda stored: _created_campaign_payload(str(stored)),
    )
    if replayed is not None:
        return replayed

    unit_campaign_id = str(unit_campaign_models.new_unit_campaign_id())
    now_iso = utc_now_iso()
    campaign = unit_campaign_models.build_unit_campaign_item(
        unit_campaign_id=unit_campaign_id,
        unit_id=unit_id,
        campaign_name=payload.get("campaignName"),
        campaign_year=payload.get("campaignYear"),
        catalog_id=catalog_id,
        join_code=_fresh_join_code(),
        created_by_account_id=caller_id,
        now_iso=now_iso,
    )
    pointer = unit_campaign_models.build_join_code_pointer_item(
        join_code=campaign["joinCode"], unit_campaign_id=unit_campaign_id, now_iso=now_iso
    )

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=unit_campaign_id)
    for action, body in unit_campaign_models.create_campaign_actions(campaign, pointer):
        plan.add(action, body)
    build_result = _once(lambda: _created_campaign_payload(unit_campaign_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=CREATE_UNIT_CAMPAIGN_FIELD,
        fingerprint=fingerprint,
        result_id=unit_campaign_id,
        load_result=lambda stored: _created_campaign_payload(str(stored)),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    log.info(
        "Unit Campaign created",
        unit_campaign_id=unit_campaign_id,
        unit_id=unit_id,
        caller_id=caller_id,
        catalog_id=catalog_id,
    )
    return build_result()


_CAMPAIGN_UPDATE_PASSTHROUGH: frozenset[str] = frozenset({"unitCampaignId", "version", "idempotency"})


def _campaign_changes(payload: Mapping[str, Any]) -> Dict[str, Any]:
    smuggled = {
        field: payload[field]
        for field in payload
        if field in unit_campaign_models.IMMUTABLE_CAMPAIGN_FIELDS and field not in _CAMPAIGN_UPDATE_PASSTHROUGH
    }
    unit_campaign_models.reject_immutable_campaign_changes(smuggled)

    changes: Dict[str, Any] = {}
    if "campaignName" in payload:
        changes["campaignName"] = unit_models.normalize_required_text(payload["campaignName"], "campaignName")
    if "campaignYear" in payload:
        changes["campaignYear"] = unit_campaign_models.normalize_campaign_year(payload["campaignYear"])
    if "isActive" in payload:
        if not isinstance(payload["isActive"], bool):
            raise AppError(ErrorCode.INVALID_INPUT, "isActive must be a boolean")
        changes["isActive"] = payload["isActive"]
    if not changes:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one Unit Campaign field must change")
    return changes


def _versioned_campaign_update(
    unit_campaign_id: str, changes: Mapping[str, Any], *, expected_version: int, caller_id: str
) -> Dict[str, Any]:
    names: Dict[str, str] = {"#version": "version", "#updatedAt": "updatedAt", "#updatedBy": "updatedByAccountId"}
    values: Dict[str, Any] = {
        ":expectedVersion": wire_value(expected_version),
        ":one": wire_value(1),
        ":updatedAt": wire_value(utc_now_iso()),
        ":updatedBy": wire_value(caller_id),
    }
    sets: List[str] = ["#version = #version + :one", "#updatedAt = :updatedAt", "#updatedBy = :updatedBy"]
    for field, value in changes.items():
        names[f"#{field}"] = field
        values[f":{field}"] = wire_value(value)
        sets.append(f"#{field} = :{field}")
    return {
        "TableName": tables.unit_campaigns.table_name,
        "Key": wire_key(unit_campaign_models.unit_campaign_metadata_key(unit_campaign_id)),
        "UpdateExpression": "SET " + ", ".join(sets),
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
        "ConditionExpression": "#version = :expectedVersion",
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _update_campaign(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_campaign_id = _resource_id(payload, "unitCampaignId")
    expected_version = _expected_version(payload)
    runner = IdempotentMutationRunner()

    keys = _campaign_marker(
        caller_id=caller_id, operation=UPDATE_UNIT_CAMPAIGN_FIELD, scope=unit_campaign_id, idempotency_key=key
    )
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id)
    _require_unit_admin_or_not_found(caller_id, str(campaign["unitId"]), "Unit Campaign not found")
    replayed = _replay(
        runner,
        keys,
        fingerprint,
        UPDATE_UNIT_CAMPAIGN_FIELD,
        lambda stored: _created_campaign_payload(str(stored)),
    )
    if replayed is not None:
        return replayed

    changes = _campaign_changes(payload)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=unit_campaign_id)
    plan.add(
        "Update",
        _versioned_campaign_update(unit_campaign_id, changes, expected_version=expected_version, caller_id=caller_id),
    )
    build_result = _once(lambda: _created_campaign_payload(unit_campaign_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=UPDATE_UNIT_CAMPAIGN_FIELD,
        fingerprint=fingerprint,
        result_id=unit_campaign_id,
        load_result=lambda stored: _created_campaign_payload(str(stored)),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    refreshed = build_result()
    log.info(
        "Unit Campaign updated",
        unit_campaign_id=unit_campaign_id,
        caller_id=caller_id,
        version=refreshed["version"],
        changed=sorted(changes),
    )
    return refreshed


_JOIN_CODE_UNUSABLE = "Join code not found or no longer active"


def _display_name(unit: Mapping[str, Any]) -> str:
    stored = unit.get("displayName")
    if stored:
        return str(stored)
    return str(
        unit_models.generated_display_name(
            str(unit["unitType"]),
            _number(unit["unitNumber"]),
            str(unit["city"]),
            str(unit["state"]),
        )
    )


def _join_preview_payload(unit_campaign: Mapping[str, Any]) -> Dict[str, Any]:
    unit = unit_models.read_unit(str(unit_campaign["unitId"]))
    catalog = unit_campaign_models.read_catalog(str(unit_campaign["catalogId"]))
    if unit is None or catalog is None:
        raise AppError(ErrorCode.NOT_FOUND, _JOIN_CODE_UNUSABLE)
    return {
        "unitDisplayName": _display_name(unit),
        "campaignName": unit_campaign["campaignName"],
        "campaignYear": _number(unit_campaign["campaignYear"]),
        "catalogName": str(catalog["catalogName"]),
        "isActive": bool(unit_campaign["isActive"]),
    }


def _join_info(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    unit_campaign = unit_campaign_models.resolve_join_code(
        unit_campaign_models.normalize_join_code(_query_argument(event, "joinCode"))
    )
    if unit_campaign is None:
        raise AppError(ErrorCode.NOT_FOUND, _JOIN_CODE_UNUSABLE)
    preview = _join_preview_payload(unit_campaign)
    get_logger(__name__).info(
        "Unit Campaign join preview served",
        caller_id=caller_id,
        unit_campaign_id=unit_campaign["unitCampaignId"],
    )
    return preview


def _join_context(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Return the exact catalog and authoritative Unit defaults for a join create.

    A bare join code buys only ``UnitCampaignJoinPreview``. A caller that also
    proves Owner or WRITE on the Scout profile it intends to join with may read
    the exact catalog ID the Unit Campaign requires (§8.2) and the Unit's
    structured unit fields, so the creation form never guesses either from a
    display label.
    """
    join_code = unit_campaign_models.normalize_join_code(_query_argument(event, "joinCode"))
    profile_id = _query_argument(event, "profileId")
    require_profile_access(caller_id, profile_id, "WRITE")
    unit_campaign = _join_target_campaign(join_code)
    unit = unit_models.read_unit(str(unit_campaign["unitId"]))
    catalog = unit_campaign_models.read_catalog(str(unit_campaign["catalogId"]))
    if unit is None or catalog is None:
        raise AppError(ErrorCode.NOT_FOUND, _JOIN_CODE_UNUSABLE)
    return {
        "catalogId": str(unit_campaign["catalogId"]),
        "unitType": str(unit["unitType"]),
        "unitNumber": _number(unit["unitNumber"]),
        "city": str(unit["city"]),
        "state": str(unit["state"]),
    }


def _joined_membership_payload(unit_campaign_id: str, campaign_id: str) -> Dict[str, Any]:
    scout = unit_campaign_models.read_scout_campaign(campaign_id)
    membership = unit_campaign_models.read_membership(unit_campaign_id, str(scout["profileId"])) if scout else None
    member = _loaded_or_internal(membership, "joined membership could not be loaded")
    return membership_payload(
        member, display=unit_campaign_models.membership_display(str(member["profileId"]), campaign_id)
    )


def _join_scout_profile(caller_id: str, campaign_id: str) -> Dict[str, Any]:
    scout = unit_campaign_models.read_scout_campaign(campaign_id)
    if scout is None:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    require_profile_access(caller_id, str(scout["profileId"]), "WRITE")
    return cast(Dict[str, Any], scout)


def _require_join_catalog_match(scout: Mapping[str, Any], unit_campaign: Mapping[str, Any]) -> None:
    if ensure_catalog_id(scout.get("catalogId")) != ensure_catalog_id(unit_campaign.get("catalogId")):
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "The Scout Campaign's catalog must match the Unit Campaign's catalog before joining.",
        )


def _join_target_campaign(join_code: str) -> Dict[str, Any]:
    unit_campaign: Dict[str, Any] | None = unit_campaign_models.resolve_join_code(join_code)
    if unit_campaign is None:
        raise AppError(ErrorCode.NOT_FOUND, _JOIN_CODE_UNUSABLE)
    return unit_campaign


def _join_guard(campaign_id: str, unit_campaign_id: str) -> Dict[str, Any] | None:
    guard: Dict[str, Any] | None = unit_campaign_models.read_membership_guard(campaign_id)
    target = unit_campaign_models.guard_active_unit_campaign_id(guard)
    if target is not None and target != unit_campaign_id:
        raise AppError(
            ErrorCode.CONFLICT,
            "This Scout Campaign is already joined to another Unit Campaign; leave that roster before joining this one.",
        )
    return guard


def _joinable_membership(unit_campaign_id: str, profile_id: str, campaign_id: str) -> Dict[str, Any] | None:
    membership: Dict[str, Any] | None = unit_campaign_models.read_membership(unit_campaign_id, profile_id)
    if membership is not None and str(membership["campaignId"]) != campaign_id:
        raise AppError(ErrorCode.CONFLICT, "This Scout's roster entry belongs to a different Scout Campaign.")
    if membership is not None and str(membership["status"]) == unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE:
        raise AppError(ErrorCode.CONFLICT, "This Scout Campaign already has an active membership here.")
    return membership


def _stage_join_plan(
    runner: Any,
    keys: Any,
    fingerprint: str,
    membership: Dict[str, Any] | None,
    member: Dict[str, Any],
    campaign_id: str,
    profile_id: str,
    expected_catalog_id: str,
    unit_campaign: Dict[str, Any],
    unit_campaign_id: str,
    guard: Dict[str, Any] | None,
    now_iso: str,
) -> Any:
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=unit_campaign_id)
    plan.add(
        *unit_campaign_models.active_unit_campaign_check_action(
            unit_campaign_id=unit_campaign_id,
            expected_version=_number(unit_campaign["version"]),
        )
    )
    if membership is None:
        plan.add(*unit_campaign_models.put_membership_action(member))
    else:
        plan.add(
            *unit_campaign_models.reactivate_membership_action(member, expected_version=_number(membership["version"]))
        )
    plan.add(
        *unit_campaign_models.guard_claim_action(
            campaign_id=campaign_id,
            profile_id=profile_id,
            active_unit_campaign_id=unit_campaign_id,
            unit_id=str(unit_campaign["unitId"]),
            expected_membership_version=_number(guard["membershipVersion"]) if guard is not None else None,
            now_iso=now_iso,
        )
    )
    plan.add(
        *unit_campaign_models.campaign_latest_link_action(
            profile_id=profile_id,
            campaign_id=campaign_id,
            unit_id=str(unit_campaign["unitId"]),
            unit_campaign_id=unit_campaign_id,
            expected_catalog_id=expected_catalog_id,
        )
    )
    return plan


def _join_campaign(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    join_code = unit_campaign_models.normalize_join_code(_resource_id(payload, "joinCode"))
    campaign_id = _resource_id(payload, "campaignId")
    runner = IdempotentMutationRunner()

    keys = _campaign_marker(
        caller_id=caller_id, operation=JOIN_UNIT_CAMPAIGN_FIELD, scope=join_code, idempotency_key=key
    )
    scout = _join_scout_profile(caller_id, campaign_id)
    profile_id = str(scout["profileId"])
    replayed = _replay(
        runner,
        keys,
        fingerprint,
        JOIN_UNIT_CAMPAIGN_FIELD,
        lambda stored: _joined_membership_payload(str(stored), campaign_id),
    )
    if replayed is not None:
        return replayed

    unit_campaign = _join_target_campaign(join_code)
    unit_campaign_id = str(unit_campaign["unitCampaignId"])
    guard = _join_guard(campaign_id, unit_campaign_id)
    _require_join_catalog_match(scout, unit_campaign)
    membership = _joinable_membership(unit_campaign_id, profile_id, campaign_id)

    now_iso = utc_now_iso()
    member = unit_campaign_models.build_membership_item(
        unit_campaign_id=unit_campaign_id,
        unit_id=str(unit_campaign["unitId"]),
        campaign_id=campaign_id,
        profile_id=profile_id,
        joined_by_account_id=caller_id,
        now_iso=now_iso,
    )
    plan = _stage_join_plan(
        runner,
        keys,
        fingerprint,
        membership,
        member,
        campaign_id,
        profile_id,
        str(scout["catalogId"]),
        unit_campaign,
        unit_campaign_id,
        guard,
        now_iso,
    )
    build_result = _once(lambda: _joined_membership_payload(unit_campaign_id, campaign_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=JOIN_UNIT_CAMPAIGN_FIELD,
        fingerprint=fingerprint,
        result_id=unit_campaign_id,
        load_result=lambda stored: _joined_membership_payload(str(stored), campaign_id),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    log.info(
        "Scout Campaign joined",
        unit_campaign_id=unit_campaign_id,
        campaign_id=campaign_id,
        caller_id=caller_id,
        rejoined=membership is not None,
    )
    return build_result()


def _remove_membership(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = _require_input(event)
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    unit_campaign_id = _resource_id(payload, "unitCampaignId")
    campaign_id = _resource_id(payload, "campaignId")
    membership_version = _positive_int(payload, "expectedMembershipVersion")
    guard_version = _positive_int(payload, "expectedGuardVersion")
    runner = IdempotentMutationRunner()

    keys = _campaign_marker(
        caller_id=caller_id, operation=REMOVE_MEMBERSHIP_FIELD, scope=unit_campaign_id, idempotency_key=key
    )
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id)
    _require_unit_admin_or_not_found(caller_id, str(campaign["unitId"]), "Unit Campaign not found")
    replayed = _replay(
        runner,
        keys,
        fingerprint,
        REMOVE_MEMBERSHIP_FIELD,
        lambda stored: _joined_membership_payload(str(stored), campaign_id),
    )
    if replayed is not None:
        return replayed

    scout = unit_campaign_models.read_scout_campaign(campaign_id)
    if scout is None:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    membership = unit_campaign_models.read_membership(unit_campaign_id, str(scout["profileId"]))
    if membership is None or str(membership["campaignId"]) != campaign_id:
        raise AppError(ErrorCode.NOT_FOUND, "Roster entry not found")

    now_iso = utc_now_iso()
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=unit_campaign_id)
    plan.add(
        *unit_campaign_models.remove_membership_action(
            unit_campaign_id=unit_campaign_id,
            profile_id=str(scout["profileId"]),
            expected_version=membership_version,
            removed_by_account_id=caller_id,
            now_iso=now_iso,
        )
    )
    plan.add(
        *unit_campaign_models.guard_release_action(
            campaign_id=campaign_id,
            expected_membership_version=guard_version,
            expected_unit_campaign_id=unit_campaign_id,
            now_iso=now_iso,
        )
    )
    build_result = _once(lambda: _joined_membership_payload(unit_campaign_id, campaign_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=REMOVE_MEMBERSHIP_FIELD,
        fingerprint=fingerprint,
        result_id=unit_campaign_id,
        load_result=lambda stored: _joined_membership_payload(str(stored), campaign_id),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    log.info(
        "Unit Campaign membership removed",
        unit_campaign_id=unit_campaign_id,
        campaign_id=campaign_id,
        caller_id=caller_id,
    )
    return build_result()


def _get_campaign(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    return campaign_payload(_campaign_admin_guard(event, caller_id, "unitCampaignId"))


def _list_campaigns(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    unit_id = _query_argument(event, "unitId")
    unit_auth.require_unit_admin(caller_id, unit_id)
    is_active = _optional_boolean(event, "isActive")
    items = [
        campaign_payload(campaign)
        for campaign in unit_campaign_models.list_unit_campaigns(unit_id)
        if is_active is None or bool(campaign["isActive"]) == is_active
    ]
    filter_token = "all" if is_active is None else str(is_active).lower()
    return dict(paginate_page(items, f"{UNIT_CAMPAIGNS_FIELD}#{unit_id}#{filter_token}", _page_argument(event)))


def _campaign_catalog(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    catalog = unit_campaign_models.read_catalog(str(campaign["catalogId"]))
    if catalog is None or not unit_campaign_models.catalog_visible_to(
        catalog, str(campaign.get("createdByAccountId") or "")
    ):
        raise AppError(ErrorCode.NOT_FOUND, "catalog could not be loaded")
    return {
        "catalogId": str(catalog["catalogId"]),
        "catalogName": str(catalog["catalogName"]),
        "products": _catalog_products(catalog),
    }


def _list_roster(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    arguments = event.get("arguments")
    raw_status = arguments.get("status") if isinstance(arguments, Mapping) else None
    status = None if raw_status is None else unit_campaign_models.normalize_membership_status(raw_status)
    unit_campaign_id = str(campaign["unitCampaignId"])
    members = unit_campaign_models.list_memberships(unit_campaign_id, status=status)
    page = paginate_page(
        members, f"{UNIT_CAMPAIGN_ROSTER_FIELD}#{unit_campaign_id}#{status or 'ALL'}", _page_argument(event)
    )
    visible_members = page["items"]
    displays = unit_campaign_models.roster_display(visible_members)
    active_campaign_ids = [
        str(membership["campaignId"])
        for membership in visible_members
        if str(membership["status"]) == unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE
    ]
    guards = unit_campaign_models.read_membership_guards(active_campaign_ids)
    items = []
    for membership in visible_members:
        guard_version = None
        if str(membership["status"]) == unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE:
            guard = guards.get(str(membership["campaignId"]))
            if guard is not None:
                guard_version = _number(guard["membershipVersion"])
        items.append(
            membership_payload(
                membership,
                display=displays[str(membership["profileId"])],
                guard_version=guard_version,
            )
        )
    return {"items": items, "pageInfo": page["pageInfo"]}


def _inventory_marker(*, caller_id: str, operation: str, scope: str, idempotency_key: str) -> Any:
    return marker_keys(
        table_key="inventory",
        table_name=tables.inventory.table_name,
        actor_id=caller_id,
        operation=operation,
        scope=scope,
        idempotency_key=idempotency_key,
    )


def _scout_campaign_read_scope(
    event: Dict[str, Any],
    caller_id: str,
    *,
    subject: str = "credit",
    allow_campaign_owner: bool = False,
) -> Tuple[str, Optional[str], Optional[set[str]]]:
    campaign_id = inventory_models.normalize_inventory_id(
        _query_argument(event, "campaignId"), "campaignId", unit_models.MAX_CAMPAIGN_ID_LENGTH
    )
    raw_unit_campaign = _optional_argument(event, "unitCampaignId")
    unit_campaign_id = (
        None
        if raw_unit_campaign is None
        else inventory_models.normalize_inventory_id(raw_unit_campaign, "unitCampaignId")
    )
    if unit_campaign_id is None:
        accessible = _campaign_roster_access(campaign_id, caller_id, allow_campaign_owner=allow_campaign_owner)
        if not accessible:
            raise AppError(
                ErrorCode.FORBIDDEN,
                f"Unit Admins must specify a unitCampaignId when reading {subject}.",
                details={"subcode": "SCOPE_REQUIRED", "campaignId": campaign_id},
            )
        return campaign_id, None, accessible
    campaign = dict(unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id))
    if unit_auth.is_unit_admin(caller_id, str(campaign["unitId"])):
        return campaign_id, unit_campaign_id, None
    accessible = _campaign_roster_access(campaign_id, caller_id, within_unit_campaign=unit_campaign_id)
    if not accessible:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "Unit Campaign not found",
            details={"subcode": "SCOPE_NOT_AUTHORIZED", "unitCampaignId": unit_campaign_id},
        )
    return campaign_id, unit_campaign_id, accessible


def _campaign_roster_access(
    campaign_id: str,
    caller_id: str,
    *,
    within_unit_campaign: Optional[str] = None,
    allow_campaign_owner: bool = False,
) -> set[str]:
    roster = unit_campaign_models.list_memberships_for_campaign(campaign_id)
    profile_ids = sorted(
        {
            str(row["profileId"])
            for row in roster
            if within_unit_campaign is None or str(row.get("unitCampaignId") or "") == within_unit_campaign
        }
    )
    if not profile_ids and within_unit_campaign is None and allow_campaign_owner:
        profile_ids = _scout_campaign_owner_profile_ids(campaign_id)
    return batch_check_profile_access(caller_id, profile_ids, "READ") if profile_ids else set()


def _scout_campaign_owner_profile_ids(campaign_id: str) -> List[str]:
    response = tables.campaigns.query(
        IndexName="campaignId-index",
        KeyConditionExpression="campaignId = :campaignId",
        ExpressionAttributeValues={":campaignId": campaign_id},
        Limit=1,
    )
    items = response.get("Items", [])
    owner = items[0].get("profileId") if items else None
    return [str(owner)] if owner else []


_UNIT_CAMPAIGN_RESOLVERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    CREATE_UNIT_CAMPAIGN_FIELD: _create_campaign,
    UPDATE_UNIT_CAMPAIGN_FIELD: _update_campaign,
    JOIN_PREVIEW_FIELD: _join_info,
    JOIN_CONTEXT_FIELD: _join_context,
    JOIN_UNIT_CAMPAIGN_FIELD: _join_campaign,
    REMOVE_MEMBERSHIP_FIELD: _remove_membership,
    UNIT_CAMPAIGN_FIELD: _get_campaign,
    UNIT_CAMPAIGNS_FIELD: _list_campaigns,
    UNIT_CAMPAIGN_CATALOG_FIELD: _campaign_catalog,
    UNIT_CAMPAIGN_ROSTER_FIELD: _list_roster,
}


@with_error_handling(error_message="Failed to process the Unit request")
def handle_unit_campaign_operation(event: Dict[str, Any], context: Any) -> Any:
    return route_unit_event(event, _UNIT_CAMPAIGN_RESOLVERS)
