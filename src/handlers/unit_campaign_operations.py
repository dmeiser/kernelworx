"""Unit Campaign handler: Unit Campaigns, join previews, roster, and catalog.

Owns the 9 Unit Campaign operations behind the ``unit-campaign-operations``
Lambda, including the §8.2 joined-scope Campaign link written on join.
"""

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


JOIN_UNIT_CAMPAIGN_FIELD = "joinUnitCampaign"


REMOVE_MEMBERSHIP_FIELD = "removeUnitCampaignMembership"


UNIT_CAMPAIGN_FIELD = "unitCampaign"


UNIT_CAMPAIGNS_FIELD = "unitCampaigns"


UNIT_CAMPAIGN_CATALOG_FIELD = "unitCampaignCatalog"


UNIT_CAMPAIGN_ROSTER_FIELD = "unitCampaignRoster"


def campaign_payload(campaign: Mapping[str, Any]) -> Dict[str, Any]:
    """Project a Unit Campaign item onto ``UnitCampaignAdmin``.

    The join code is included because this is the admin projection: the
    member-safe path is ``unitCampaignJoinInfo``, which carries no code, no IDs,
    and no settings (API contract §3.2 participant allowlist).
    """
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
    """Project a membership item onto ``UnitCampaignMembership``.

    Removal audit is returned as null rather than omitted: a REMOVED roster entry
    is history the admin is entitled to see, and who removed it and when is why
    the record was never deleted (§5.6).

    ``guardVersion`` rides along only where a guard row was read — the roster, for
    the sake of a removal the admin can actually perform from it. Removal requires
    both row versions, so a roster that answered only the membership version would
    leave the second half of the pair unknowable.

    ``display`` comes from :func:`unit_campaign_models.roster_display`: the Scout's
    name, their Campaign's name, and the catalog that Campaign sells from. It is read
    text rather than a stored copy, so a Scout who changes their name is shown by the
    name they have now, and a profile or Campaign row that cannot be read answers
    empty/null instead of making the roster row disappear.
    """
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
    """Resolve this request's marker address on the unit_campaigns table.

    Campaign-domain markers live on the campaign aggregate table rather than the
    Units table so a Unit-scoped audit or cleanup sweep sees them (§8.9).
    """
    return marker_keys(
        table_key="unit_campaigns",
        table_name=tables.unit_campaigns.table_name,
        actor_id=caller_id,
        operation=operation,
        scope=scope,
        idempotency_key=idempotency_key,
    )


# --- createUnitCampaign (§1.5.1) -------------------------------------------------

# A generated code that collides is re-generated rather than rejected: the
# collision is a 1-in-36^16 event, and a create the user must re-type is a worse
# outcome than one more read. The ceiling keeps a storage fault from turning the
# loop into a stall.
_JOIN_CODE_ATTEMPTS = 3


def _fresh_join_code() -> str:
    """A join code no pointer claims (§5.5 uniqueness as a read)."""
    for _ in range(_JOIN_CODE_ATTEMPTS):
        code = str(unit_campaign_models.new_join_code())
        if not unit_campaign_models.join_code_taken(code):
            return code
    raise AppError(ErrorCode.CONFLICT, "Could not allocate a unique join code. Retry the create.")


def _require_usable_catalog(catalog_id: str, caller_id: str) -> None:
    """Require the referenced catalog to exist, be selectable, and be this caller's to use.

    The catalog arrives as an id the caller typed, so the read path's authorization
    rule has to be applied here too: without it, a Unit admin could point a campaign
    at another account's private catalog and read its products through the campaign.
    A catalog the caller cannot see answers as not found.
    """
    catalog = unit_campaign_models.read_catalog(catalog_id)
    if catalog is None or not unit_campaign_models.catalog_visible_to(catalog, caller_id):
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    if not unit_campaign_models.catalog_is_usable(catalog):
        raise AppError(ErrorCode.INVALID_INPUT, "That catalog is deleted and cannot be used by a new Unit Campaign.")


def _created_campaign_payload(unit_campaign_id: str) -> Dict[str, Any]:
    """Reload a campaign this handler just wrote, for the result and for replay."""
    campaign = _loaded_or_internal(
        unit_campaign_models.read_unit_campaign(unit_campaign_id), "created Unit Campaign could not be loaded"
    )
    return campaign_payload(campaign)


def _create_campaign(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Create a Unit Campaign and its join-code pointer in one transaction.

    The join code is generated server-side and never derived from the campaign's
    name or year, so renaming a campaign cannot orphan the code its Scouts hold.
    The parent Unit's id is the marker's resource scope — unlike ``createUnit``,
    whose Unit does not exist yet and therefore bootstraps (§8.9).
    """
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
    # Authorization runs before the replay: a caller whose admin grant was
    # revoked since the original attempt gets the same denial as any other
    # request, not a replayed answer.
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
    runner.execute(
        keys,
        plan,
        operation=CREATE_UNIT_CAMPAIGN_FIELD,
        fingerprint=fingerprint,
        result_id=unit_campaign_id,
        load_result=lambda stored: _created_campaign_payload(str(stored)),
        result_payload=build_result,
    )
    log.info(
        "Unit Campaign created",
        unit_campaign_id=unit_campaign_id,
        unit_id=unit_id,
        caller_id=caller_id,
        catalog_id=catalog_id,
    )
    # The created row rides on the marker, because a deactivation or a catalog
    # change after this write would otherwise move the answer a retry replays.
    return build_result()


# --- updateUnitCampaign (§1.5.2) -------------------------------------------------

# The keys a campaign update legitimately carries that are also immutable storage
# fields: the locator and the concurrency token. Everything else named in
# ``IMMUTABLE_CAMPAIGN_FIELDS`` arriving in the input is a refused write.
_CAMPAIGN_UPDATE_PASSTHROUGH: frozenset[str] = frozenset({"unitCampaignId", "version", "idempotency"})


def _campaign_changes(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Only name, year, and isActive are writable; immutability is refused, not ignored.

    ``catalogId`` is what inventory, Order origin, and event product identity key
    on, so a metadata update that relocated it would move a campaign's whole
    product identity implicitly. A caller who wants a different catalog gets a
    new Unit Campaign (CAMP-M-02-02).
    """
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
    """The conditional campaign update: one version guard over every written field.

    Deactivation writes this row and nothing else — no inventory adjustment, no
    obligation change, no balance rewrite (CAMP-M-02-01). Active state is a
    predicate the join and listing paths read, not a counter to unwind.
    """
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
    """Rename, re-year, or deactivate a Unit Campaign under ``expectedVersion``.

    Tenancy is read off the stored campaign rather than the request, so an admin
    of one Unit cannot write another Unit's campaign by guessing its id. Current
    authorization runs first: a caller whose grant lapsed answers FORBIDDEN, not a
    replayed campaign. Behind it, the replay check precedes the version guard for
    the usual reason: a completed retry must not collide with the version its own
    first attempt wrote.
    """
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
    unit_auth.require_unit_admin(caller_id, str(campaign["unitId"]))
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
    runner.execute(
        keys,
        plan,
        operation=UPDATE_UNIT_CAMPAIGN_FIELD,
        fingerprint=fingerprint,
        result_id=unit_campaign_id,
        load_result=lambda stored: _created_campaign_payload(str(stored)),
        result_payload=build_result,
    )
    refreshed = build_result()
    log.info(
        "Unit Campaign updated",
        unit_campaign_id=unit_campaign_id,
        caller_id=caller_id,
        version=refreshed["version"],
        changed=sorted(changes),
    )
    return refreshed


# --- unitCampaignJoinInfo (§1.5.3) -----------------------------------------------

_JOIN_CODE_UNUSABLE = "Join code not found or no longer active"


def _display_name(unit: Mapping[str, Any]) -> str:
    """The Unit name a Scout sees before joining.

    ``displayName`` is optional storage, so the metadata a Unit is always
    required to carry forms the fallback: the preview field is non-null, and a
    Unit with no chosen name still has a truthful one.
    """
    stored = unit.get("displayName")
    if stored:
        return str(stored)
    return f"{unit['unitType']} {unit['unitNumber']} ({unit['city']}, {unit['state']})"


def _join_preview_payload(unit_campaign: Mapping[str, Any]) -> Dict[str, Any]:
    """Build the member-safe preview, and nothing else, from a resolved campaign.

    The five fields below are the whole allowlist §3.2 gives a bare join code: no
    join code, no campaign or unit ids, no catalog id, no settings, no roster, no
    counts. A later field added here is a disclosure, which is why the projection
    is written out rather than filtered from the item.
    """
    unit = unit_models.read_unit(str(unit_campaign["unitId"]))
    catalog = unit_campaign_models.read_catalog(str(unit_campaign["catalogId"]))
    if unit is None or catalog is None:
        # A pointer to a campaign whose Unit or catalog is gone is unusable, and
        # the only honest answer is the one an unknown code already gets.
        raise AppError(ErrorCode.NOT_FOUND, _JOIN_CODE_UNUSABLE)
    return {
        "unitDisplayName": _display_name(unit),
        "campaignName": unit_campaign["campaignName"],
        "campaignYear": _number(unit_campaign["campaignYear"]),
        "catalogName": str(catalog["catalogName"]),
        "isActive": bool(unit_campaign["isActive"]),
    }


def _join_info(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Resolve a join code for any authenticated Account (§1.5.3).

    Two consistent reads — pointer, then the campaign it names — so a code that
    was just revoked or a campaign that was just deactivated stops answering
    immediately rather than from a cache. Unknown, malformed, dangling, and
    inactive codes answer identically: a probe learns nothing about which case it
    hit, and an anonymous caller never reaches here (AUTH-C-01).
    """
    unit_campaign = unit_campaign_models.resolve_join_code(
        unit_campaign_models.normalize_join_code(_query_argument(event, "joinCode"))
    )
    if unit_campaign is None:
        raise AppError(ErrorCode.NOT_FOUND, _JOIN_CODE_UNUSABLE)
    preview = _join_preview_payload(unit_campaign)
    # The caller is recorded, never the code: a join code is a credential, and a
    # code being walked through an account is the enumeration this read invites.
    get_logger(__name__).info(
        "Unit Campaign join preview served",
        caller_id=caller_id,
        unit_campaign_id=unit_campaign["unitCampaignId"],
    )
    return preview


def _joined_membership_payload(unit_campaign_id: str, campaign_id: str) -> Dict[str, Any]:
    """Reload the membership a join wrote, for the result and for a replay.

    The Scout identity comes from the Campaign row rather than from the caller:
    the fingerprint already binds ``campaignId``, so a replay resolves the same
    Profile the original attempt did.
    """
    scout = unit_campaign_models.read_scout_campaign(campaign_id)
    membership = unit_campaign_models.read_membership(unit_campaign_id, str(scout["profileId"])) if scout else None
    member = _loaded_or_internal(membership, "joined membership could not be loaded")
    return membership_payload(
        member, display=unit_campaign_models.membership_display(str(member["profileId"]), campaign_id)
    )


def _join_scout_profile(caller_id: str, campaign_id: str) -> Dict[str, Any]:
    """The joining Campaign row, after the Profile Owner/WRITE check.

    Authorization is the existing Profile Owner/WRITE rule: the join is an act of
    the Scout, not an appointment by a Unit Admin, which is why a READ-only share
    and a substituted ``campaignId`` both fail here (CAMP-M-03-02). A Campaign the
    caller cannot see is absent rather than forbidden.
    """
    scout = unit_campaign_models.read_scout_campaign(campaign_id)
    if scout is None:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    require_profile_access(caller_id, str(scout["profileId"]), "WRITE")
    return cast(Dict[str, Any], scout)


def _require_join_catalog_match(scout: Mapping[str, Any], unit_campaign: Mapping[str, Any]) -> None:
    """Refuse a join whose Scout and Unit Campaigns price from different catalogs.

    Unit inventory and custody balances belong to the Unit Campaign's catalog,
    while the Scout's Orders price from the Scout Campaign's catalog (UNIT-06,
    CYCLE-01). Normalizing both sides keeps a legacy unprefixed id from slipping
    a mismatch past the check.
    """
    if ensure_catalog_id(scout.get("catalogId")) != ensure_catalog_id(unit_campaign.get("catalogId")):
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "The Scout Campaign's catalog must match the Unit Campaign's catalog before joining.",
        )


def _join_target_campaign(join_code: str) -> Dict[str, Any]:
    """The Unit Campaign a code names.

    An unknown code, a redeemed code, and a code on a campaign the Unit closed
    answer identically — the same refusal a code that never existed earns, so the
    endpoint cannot be walked to enumerate Units.
    """
    unit_campaign: Dict[str, Any] | None = unit_campaign_models.resolve_join_code(join_code)
    if unit_campaign is None:
        raise AppError(ErrorCode.NOT_FOUND, _JOIN_CODE_UNUSABLE)
    return unit_campaign


def _join_guard(campaign_id: str, unit_campaign_id: str) -> Dict[str, Any] | None:
    """The Campaign's join guard, unless it is already held by another campaign.

    One Scout Campaign belongs to one Unit Campaign at a time; the guard row is
    where that is written, so leaving a roster is a precondition to joining this
    one rather than a silent hand-off between Units.
    """
    guard: Dict[str, Any] | None = unit_campaign_models.read_membership_guard(campaign_id)
    target = unit_campaign_models.guard_active_unit_campaign_id(guard)
    if target is not None and target != unit_campaign_id:
        raise AppError(
            ErrorCode.CONFLICT,
            "This Scout Campaign is already joined to another Unit Campaign; leave that roster before joining this one.",
        )
    return guard


def _joinable_membership(unit_campaign_id: str, profile_id: str, campaign_id: str) -> Dict[str, Any] | None:
    """The roster row this join would write, if a joinable one exists.

    A row that belongs to a different Scout Campaign, or one already ACTIVE, is a
    conflict rather than a re-write: the roster identifies one Campaign per Scout,
    and a second active membership in the same campaign would double-count the
    Scout's participation.
    """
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
    # `WritePlan` arrives through `import_from_utils`, which is untyped, so the
    # plan is returned as Any rather than a name mypy cannot see through.
    """The four rows a join moves, in one plan: marker, roster, guard, Campaign link.

    A row that already exists is reactivated against its own version rather than
    overwritten, so a second join after a removal is a transition the roster
    history can show — not a rewrite of the row that records the removal.
    """
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=unit_campaign_id)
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
    """Join a Scout Campaign to a Unit Campaign with its code (§1.5.4).

    Four rows commit together — membership, guard, the Campaign's joined-scope
    link, and the marker — so a Scout is never a member in one row and unjoined
    in another. Every refusal (unknown code, catalog mismatch, guard held
    elsewhere, a roster row that is not this Campaign's, an already-active
    membership) is decided before any row is written, so a join that is refused
    leaves nothing behind.

    The replay check runs first here, unlike the admin-gated mutations: the join
    is an act of the Scout, not an admin, so there is no revoked-admin exposure
    for SEC-1 to close, and a code holder or Scout must be able to replay the
    answer its committed attempt produced. The business refusals stay behind the
    replay for the same reason — a completed retry answers the original
    membership instead of re-running guards that may since have changed.

    The idempotency marker is scoped to the join code: the same code plus the
    same key is one join, however many campaigns the caller names in between.
    """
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
    replayed = _replay(
        runner,
        keys,
        fingerprint,
        JOIN_UNIT_CAMPAIGN_FIELD,
        lambda stored: _joined_membership_payload(str(stored), campaign_id),
    )
    if replayed is not None:
        return replayed

    scout = _join_scout_profile(caller_id, campaign_id)
    profile_id = str(scout["profileId"])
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
    runner.execute(
        keys,
        plan,
        operation=JOIN_UNIT_CAMPAIGN_FIELD,
        fingerprint=fingerprint,
        result_id=unit_campaign_id,
        load_result=lambda stored: _joined_membership_payload(str(stored), campaign_id),
        result_payload=build_result,
    )
    log.info(
        "Scout Campaign joined",
        unit_campaign_id=unit_campaign_id,
        campaign_id=campaign_id,
        caller_id=caller_id,
        rejoined=membership is not None,
    )
    # The membership rides on the marker: a removal after this write blanks the
    # guard and flips the row, so re-reading them would answer the removal, not
    # this join.
    return build_result()


def _remove_membership(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Set a roster entry REMOVED and free the Scout Campaign's guard (§1.5.5).

    Removal is a status transition, never a delete: signups, work, credit,
    custody, and Orders keep pointing at this record, and the Campaign keeps its
    joined-scope link, so joined history survives a removal (API-FIX-05). What
    removal does change is eligibility, and it changes it in one transaction: the
    guard version this write bumps is exactly the version a signup conditions on,
    so a signup racing the removal is cancelled rather than committed after it
    (CAMP-M-04-02).

    Two versions are required because two rows move. A caller holding either one
    stale loses the whole transaction — the roster is never REMOVED while the
    slot is still claimed (§1.5.5, VER-01).

    Current authorization runs first: a caller whose admin grant was revoked
    since the original attempt gets the same denial as any other request, not a
    replayed membership.
    """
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
    unit_auth.require_unit_admin(caller_id, str(campaign["unitId"]))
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
    runner.execute(
        keys,
        plan,
        operation=REMOVE_MEMBERSHIP_FIELD,
        fingerprint=fingerprint,
        result_id=unit_campaign_id,
        load_result=lambda stored: _joined_membership_payload(str(stored), campaign_id),
        result_payload=build_result,
    )
    log.info(
        "Unit Campaign membership removed",
        unit_campaign_id=unit_campaign_id,
        campaign_id=campaign_id,
        caller_id=caller_id,
    )
    # The removed row rides on the marker, so a retry answers the removal it
    # produced rather than the row's current (possibly rejoined) state.
    return build_result()


def _get_campaign(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """One campaign's administrative view, join code and version included.

    A Scout who holds the join code uses ``unitCampaignJoinInfo`` instead: this
    query answers nothing to an account without a grant on the parent Unit
    (UNIT-Q-07-02, AUTH-U).
    """
    return campaign_payload(_campaign_admin_guard(event, caller_id, "unitCampaignId"))


def _list_campaigns(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """A Unit's campaigns, newest first, optionally filtered by active state.

    The active filter is part of the cursor's scope: a cursor issued for the
    active list is refused against the deactivated list rather than silently
    skipping rows (PAGE-01, UNIT-Q-08-01).
    """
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
    """The campaign's catalog and products, for browser sales sheets (§1.5.6).

    Admin-only: products and prices are not participant data at Stage 1, and the
    join preview gives the catalog's name alone.
    """
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    catalog = unit_campaign_models.read_catalog(str(campaign["catalogId"]))
    # The id comes from the campaign row rather than from the caller, so this is not
    # a lookup-by-id hole. It is still a disclosure path: the catalog had to be
    # answerable to the admin who attached it, so that is the identity the rule is
    # checked against — a campaign written around someone else's private catalog by
    # any path that skipped the create check answers as missing, while a co-admin of
    # a campaign legitimately built on another admin's catalog still reads it.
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
    """A campaign's roster, removed history included unless filtered out (§1.5.6).

    Removed entries stay because the credit, Orders, and custody that belong to a
    Scout who left are still this campaign's history; filtering to ACTIVE is a
    presentation choice, not a deletion (UNIT-Q-09-01).
    """
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    arguments = event.get("arguments")
    raw_status = arguments.get("status") if isinstance(arguments, Mapping) else None
    status = None if raw_status is None else unit_campaign_models.normalize_membership_status(raw_status)
    unit_campaign_id = str(campaign["unitCampaignId"])
    members = unit_campaign_models.list_memberships(unit_campaign_id, status=status)
    displays = unit_campaign_models.roster_display(members)
    items = []
    for membership in members:
        # Only an ACTIVE row can be removed, so only an ACTIVE row needs its guard
        # version read back. A REMOVED row's slot is already free, and answering
        # null says so without inventing a version for a row no mutation accepts.
        guard_version = None
        if str(membership["status"]) == unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE:
            guard = unit_campaign_models.read_membership_guard(str(membership["campaignId"]))
            if guard is not None:
                guard_version = _number(guard["membershipVersion"])
        items.append(
            membership_payload(
                membership,
                display=displays[str(membership["profileId"])],
                guard_version=guard_version,
            )
        )
    return dict(
        paginate_page(
            items, f"{UNIT_CAMPAIGN_ROSTER_FIELD}#{unit_campaign_id}#{status or 'ALL'}", _page_argument(event)
        )
    )


def _inventory_marker(*, caller_id: str, operation: str, scope: str, idempotency_key: str) -> Any:
    """Resolve this request's marker address on the inventory table.

    A stock marker lives on the table whose rows the mutation writes, so one
    campaign's audit or cleanup sweep sees the requests that touched its stock and a
    receipt does not put a row on the Units aggregate (§8.9). The resource scope is
    the Unit Campaign, which every inventory mutation addresses.
    """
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
    """Resolve who may read this Scout Campaign's credit, and over what scope (§5.4.3, §5.4.4).

    Two doors, the same two the other participant-scoped reads use, and only one has to
    open:

    - the participant door: the caller holds READ on the profile the credit belongs to —
      ownership or a share — so the answer is filtered to the profiles they may read,
      which is what keeps another Scout's allocation out of the answer;
    - the admin door: a Unit Admin of the campaign addressed, and only when the request
      names that Unit Campaign. Naming a scope is the admin's authorization at a
      participant-shaped surface, so an admin call with no ``unitCampaignId`` is refused
      rather than answered across every Unit the admin happens to hold — the endpoint is
      never a window onto another Unit's money (AUTH-U).

    The candidate profiles come from this Scout Campaign's own membership rows, never
    from a ``profileId`` the caller typed, and the profile check is evaluated per request
    — a share that was revoked stops answering the day its share row is gone, because
    nothing about this read is cached across requests.
    """
    campaign_id = inventory_models.normalize_inventory_id(_query_argument(event, "campaignId"), "campaignId")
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
                f"a Unit Admin must name the unitCampaignId it is reading {subject} for.",
                details={"subcode": "SCOPE_REQUIRED", "campaignId": campaign_id},
            )
        return campaign_id, None, accessible
    campaign = dict(unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id))
    if unit_auth.is_unit_admin(caller_id, str(campaign["unitId"])):
        return campaign_id, unit_campaign_id, None
    accessible = _campaign_roster_access(campaign_id, caller_id, within_unit_campaign=unit_campaign_id)
    if not accessible:
        # The named scope is not the caller's to read, and the answer is exactly the one a
        # scope that does not exist gets — same code, same sentence, no detail that only
        # one of the two paths could produce. A caller with membership somewhere else in
        # this Scout Campaign is not authorized here: access to one Unit Campaign's credit
        # is not a window onto another Unit's money, and an empty page would say "no credit
        # in this scope" — a different fact than "you may not read this one" (AUTH-U-02/05).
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
    """Which of this Scout Campaign's profiles the caller may read, in one scope if named.

    The profiles come from the roster, never from a ``profileId`` the caller typed, and a
    REMOVED membership counts: the credit a Scout earned while they were in the campaign
    stays theirs after they leave, and the profile's own access grant — not the
    membership — is what expires (§5.4.3). Naming a Unit Campaign narrows the roster to
    that scope before any operational row is read, so an unrelated scope is refused rather
    than answered with an empty page or somebody else's previews.

    ``allow_campaign_owner`` is the one exception, and only the Order-line reporting read
    takes it: a Scout Campaign that has never joined a Unit has no roster row at all, and
    its owner would lose their own sales report to a read authorized entirely by Units
    they were never in. Credit authorization does not take the fallback -- adding a
    membership-less campaign to the roster answer would quietly open the credit endpoints
    to campaign owners the credit surfaces never answered before.
    """
    roster = unit_campaign_models.list_memberships_for_campaign(campaign_id)
    profile_ids = sorted(
        {
            str(row["profileId"])
            for row in roster
            if within_unit_campaign is None or str(row.get("unitCampaignId") or "") == within_unit_campaign
        }
    )
    if not profile_ids and within_unit_campaign is None and allow_campaign_owner:
        # A Scout Campaign that has never joined a Unit has no roster row to consult, and
        # its owner is not thereby locked out of their own sales: the Profile the campaign
        # record names is the authorization this surface is built on (5.4.3), so the last
        # resort for an empty roster is the owner, never an empty answer. Naming a Unit
        # Campaign does not take this path, and a campaign with no membership in the
        # named scope stays the absence it always was.
        profile_ids = _scout_campaign_owner_profile_ids(campaign_id)
    return batch_check_profile_access(caller_id, profile_ids, "READ") if profile_ids else set()


def _scout_campaign_owner_profile_ids(campaign_id: str) -> List[str]:
    """The Profile that owns a Scout Campaign, as its own record names it.

    The only authorization a campaign with no Unit membership can have: there is no
    roster to read, and the campaign's own row carries its owner. Read through
    ``campaignId-index`` the way the campaign lookups elsewhere in this service are, so
    a campaign id that names nothing answers with no owner and the caller stays refused.
    """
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
    JOIN_UNIT_CAMPAIGN_FIELD: _join_campaign,
    REMOVE_MEMBERSHIP_FIELD: _remove_membership,
    UNIT_CAMPAIGN_FIELD: _get_campaign,
    UNIT_CAMPAIGNS_FIELD: _list_campaigns,
    UNIT_CAMPAIGN_CATALOG_FIELD: _campaign_catalog,
    UNIT_CAMPAIGN_ROSTER_FIELD: _list_roster,
}


@with_error_handling(error_message="Failed to process the Unit request")
def handle_unit_campaign_operation(event: Dict[str, Any], context: Any) -> Any:
    """Route one AppSync request to the resolver that owns ``info.fieldName``."""
    return route_unit_event(event, _UNIT_CAMPAIGN_RESOLVERS)
