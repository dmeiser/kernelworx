from __future__ import annotations

from tests.unit.test_edge_security import TF_APP, block, load_hcl
from tests.unit.test_order_origin_wiring import _function_attrs

APPSYNC_DIR = TF_APP / "modules" / "appsync"

_RESOLVER_FILES = (
    "resolvers_mutations.tf",
    "resolvers_queries.tf",
)


def _pipeline_resolvers() -> list[tuple[str, str, list[str]]]:
    out = []
    for filename in _RESOLVER_FILES:
        path = APPSYNC_DIR / filename
        if not path.exists():
            continue
        doc = load_hcl(path)
        for resource in doc.get("resource", []):
            for res_type, instances in resource.items():
                if res_type != "aws_appsync_resolver":
                    continue
                for name, attrs in instances.items():
                    if attrs.get("kind") != "PIPELINE":
                        continue
                    functions = []
                    for cfg in attrs.get("pipeline_config", []):
                        functions.extend(cfg.get("functions", []))
                    out.append((filename, name, functions))
    return out


def test_pipeline_function_ids_are_unique() -> None:
    failures = []
    for filename, name, functions in _pipeline_resolvers():
        seen: set[str] = set()
        for fn in functions:
            ref = fn if isinstance(fn, str) else str(fn)
            if ref in seen:
                failures.append(f"{filename}:{name} repeats {ref}")
            seen.add(ref)
    assert not failures, "duplicate pipeline function references:\n" + "\n".join(failures)


def _resolver_pipelines(resolver_file: str) -> dict[str, list[str]]:
    doc = load_hcl(APPSYNC_DIR / resolver_file)
    return {
        name: [fn for cfg in attrs.get("pipeline_config", []) for fn in cfg.get("functions", [])]
        for resource in doc.get("resource", [])
        for res_type, instances in resource.items()
        if res_type == "aws_appsync_resolver"
        for name, attrs in instances.items()
    }


def test_two_phase_write_check_uses_distinct_functions() -> None:
    functions: set[str] = set()
    for path in sorted(APPSYNC_DIR.glob("functions_*.tf")):
        doc = load_hcl(path)
        for resource in doc.get("resource", []):
            for res_type, instances in resource.items():
                if res_type == "aws_appsync_function":
                    functions.update(instances)
    assert "verify_profile_write_access" in functions
    assert "verify_profile_write_access_step2" in functions
    assert "verify_profile_write_or_owner" not in functions
    step1 = "${aws_appsync_function.verify_profile_write_access.function_id}"
    step2 = "${aws_appsync_function.verify_profile_write_access_step2.function_id}"
    write_mutations = (
        "create_campaign",
        "update_campaign",
        "delete_campaign",
        "create_order",
        "update_order",
        "delete_order",
    )
    resolvers = _resolver_pipelines("resolvers_mutations.tf")
    for mutation in write_mutations:
        pipeline = resolvers[mutation]
        assert pipeline.index(step1) < pipeline.index(step2), (
            f"{mutation} must run the ownership read before the share-path lookup"
        )
    query_resolvers = _resolver_pipelines("resolvers_queries.tf")
    for query in ("list_shares_by_profile", "list_invites_by_profile"):
        pipeline = query_resolvers[query]
        assert pipeline.index(step1) < pipeline.index(step2), (
            f"{query} must decide ownership by the strongly consistent base-table "
            "GetItem (step 1) before the GSI locator (step 2)"
        )
        assert "${aws_appsync_function.verify_profile_write_or_owner.function_id}" not in pipeline


def test_two_phase_read_owner_check_uses_distinct_functions() -> None:
    functions: set[str] = set()
    for path in sorted(APPSYNC_DIR.glob("functions_*.tf")):
        doc = load_hcl(path)
        for resource in doc.get("resource", []):
            for res_type, instances in resource.items():
                if res_type == "aws_appsync_function":
                    functions.update(instances)
    assert "verify_profile_read_access" in functions
    assert "verify_profile_read_access_step2" in functions
    step1 = "${aws_appsync_function.verify_profile_read_access.function_id}"
    step2 = "${aws_appsync_function.verify_profile_read_access_step2.function_id}"
    read_queries = (
        "get_campaign",
        "list_campaigns_by_profile",
        "get_order",
        "list_orders_by_campaign",
    )
    resolvers = _resolver_pipelines("resolvers_queries.tf")
    for query in read_queries:
        pipeline = resolvers[query]
        assert step1 in pipeline, f"{query} must keep the consistent ownership read"
        assert step2 in pipeline, (
            f"{query} must run the GSI locator as a second function so the owner "
            "decision comes from the strongly consistent base-table GetItem"
        )
        assert pipeline.index(step1) < pipeline.index(step2), f"{query} must decide ownership before the GSI locator"
        share_check = "${aws_appsync_function.check_share_read_permissions.function_id}"
        assert pipeline.index(step2) < pipeline.index(share_check), (
            f"{query} must run the share check after the GSI locator"
        )


def test_order_write_pipelines_sync_campaign_totals() -> None:
    sync = "${aws_appsync_function.sync_campaign_totals.function_id}"
    write_step_by_pipeline = {
        "create_order": "${aws_appsync_function.create_order.function_id}",
        "update_order": "${aws_appsync_function.update_order.function_id}",
        "delete_order": "${aws_appsync_function.delete_order.function_id}",
    }
    resolvers = _resolver_pipelines("resolvers_mutations.tf")
    for pipeline_name, write_step in write_step_by_pipeline.items():
        pipeline = resolvers[pipeline_name]
        assert pipeline.count(sync) == 1, f"{pipeline_name} must list sync_campaign_totals exactly once"
        assert pipeline.index(write_step) < pipeline.index(sync), (
            f"{pipeline_name} must run sync_campaign_totals AFTER the order write "
            "(the delta is stashed by the write step)"
        )
    # publicCreateOrder is at AppSync's 10-function cap; totals stay inside its transaction (ADR-0008).
    public_pipeline = resolvers["public_create_order"]
    assert sync not in public_pipeline, (
        "public_create_order is at AppSync's 10-function cap; the totals update must "
        "ride create_public_order's TransactWriteItems (see create_public_order_fn.js)"
    )
    delete_pipeline = resolvers["delete_order"]
    verify = "${aws_appsync_function.verify_order_delete_propagation.function_id}"
    assert delete_pipeline.index(sync) < delete_pipeline.index(verify)


def test_update_campaign_guards_joined_catalog_change() -> None:
    resolvers = _resolver_pipelines("resolvers_mutations.tf")
    pipeline = resolvers["update_campaign"]
    catalog_access = "${aws_appsync_function.verify_update_catalog_access.function_id}"
    joined_guard = "${aws_appsync_function.check_joined_campaign_catalog.function_id}"
    write = "${aws_appsync_function.update_campaign.function_id}"

    assert pipeline.count(joined_guard) == 1
    assert pipeline.index(catalog_access) < pipeline.index(joined_guard) < pipeline.index(write)
    assert len(pipeline) <= 10, f"updateCampaign carries {len(pipeline)} functions"

    doc = load_hcl(APPSYNC_DIR / "functions_campaigns.tf")
    guard_attrs = next(
        attrs
        for resource in doc.get("resource", [])
        for res_type, instances in resource.items()
        if res_type == "aws_appsync_function"
        for name, attrs in instances.items()
        if name == "check_joined_campaign_catalog"
    )
    assert guard_attrs.get("data_source") == "${aws_appsync_datasource.unit_campaigns.name}"
    assert "check_joined_campaign_catalog_fn.js" in guard_attrs.get("code", "")

    write_attrs = next(
        attrs
        for resource in doc.get("resource", [])
        for res_type, instances in resource.items()
        if res_type == "aws_appsync_function"
        for name, attrs in instances.items()
        if name == "update_campaign"
    )
    write_code = write_attrs.get("code", "")
    assert "templatefile(" in write_code and "update_campaign_fn.js" in write_code
    assert "campaigns_table_name = var.dynamodb_table_names.campaigns" in write_code
    assert "unit_campaigns_table_name = var.dynamodb_table_names.unit_campaigns" in write_code


def test_update_order_resolves_joined_catalog_from_originating_unit_campaign() -> None:
    """FUNC-6: editing a joined Order's line items prices against the Order's
    immutable originating Unit Campaign catalog, not the Scout Campaign's current one.

    The Scout Campaign catalog lookup runs first (independent Orders keep its
    catalogId); the originating Unit Campaign step must sit between it and the
    catalog fetch on the UnitCampaignsDS datasource, without pushing the
    pipeline past AppSync's 10-function cap.
    """
    resolvers = _resolver_pipelines("resolvers_mutations.tf")
    pipeline = resolvers["update_order"]
    scout_catalog = "${aws_appsync_function.get_catalog_for_update_order.function_id}"
    originating = "${aws_appsync_function.get_unit_campaign_catalog_for_update_order.function_id}"
    fetch_catalog = "${aws_appsync_function.fetch_catalog_for_update.function_id}"
    write = "${aws_appsync_function.update_order.function_id}"

    assert pipeline.count(originating) == 1
    assert (
        pipeline.index(scout_catalog)
        < pipeline.index(originating)
        < pipeline.index(fetch_catalog)
        < pipeline.index(write)
    )
    assert len(pipeline) <= 10, f"updateOrder carries {len(pipeline)} functions"

    functions = _function_attrs("functions_orders.tf")
    attrs = functions["get_unit_campaign_catalog_for_update_order"]
    assert "aws_appsync_datasource.unit_campaigns" in str(attrs["data_source"])
    assert "get_unit_campaign_catalog_for_update_order_fn.js" in attrs["code"]


def test_custody_sale_authorization_precedes_payment_validation() -> None:
    resolvers = _resolver_pipelines("resolvers_mutations.tf")
    pipeline = resolvers["create_order"]
    share = "${aws_appsync_function.check_share_permissions.function_id}"
    strong_campaign = "${aws_appsync_function.get_campaign_strong_for_order.function_id}"
    guard = "${aws_appsync_function.get_membership_guard_for_order.function_id}"
    payment = "${aws_appsync_function.validate_payment_method_appsync.function_id}"
    write = "${aws_appsync_function.create_order.function_id}"

    assert pipeline.count(strong_campaign) == 1
    assert pipeline.count(guard) == 1 and pipeline.count(payment) == 1
    assert pipeline.index(strong_campaign) < pipeline.index(guard), (
        "SEC-2: campaign ownership must be verified before the custody read step"
    )
    assert pipeline.index(strong_campaign) < pipeline.index(payment), (
        "SEC-2: campaign ownership must be verified before payment-method validation"
    )
    assert pipeline.index(share) < pipeline.index(guard), (
        "the deferred share verdict must be closed by the guard step, not left open"
    )
    assert pipeline.index(guard) < pipeline.index(payment), (
        "createOrder must settle the custody sale's authorization before validating the "
        "profile owner's payment methods (SEC-1 payment-method enumeration oracle)"
    )
    assert pipeline.index(guard) < pipeline.index(write)
    assert len(pipeline) <= 10, f"createOrder carries {len(pipeline)} functions"


def test_delete_order_pipeline_sweeps_fulfillment_children_first() -> None:
    resolvers = _resolver_pipelines("resolvers_mutations.tf")
    pipeline = resolvers["delete_order"]
    lookup = "${aws_appsync_function.lookup_order_for_delete.function_id}"
    children = "${aws_appsync_function.get_order_fulfillments_for_delete.function_id}"
    write = "${aws_appsync_function.delete_order.function_id}"
    verify = "${aws_appsync_function.verify_order_delete_propagation.function_id}"

    assert pipeline.count(children) == 1
    assert pipeline.index(lookup) < pipeline.index(children), (
        "the children read is keyed off the Order row the lookup stashes"
    )
    assert pipeline.index(children) < pipeline.index(write), (
        "deleteOrder must read the fulfillment children before deleting the Order"
    )
    assert pipeline.index(write) < pipeline.index(verify)
    assert len(pipeline) <= 10, f"deleteOrder carries {len(pipeline)} functions"


def test_delete_campaign_preflights_unit_dependencies_before_delete() -> None:
    """FUNC-2 / §7.2: deleteCampaign checks Unit Campaign dependencies before deleting.

    The `delete-campaign-orders` step owns the §7.2 preflight (refusing ACTIVE
    memberships/guards, commitments/signups/work, custody, and credit with
    CONFLICT, and transactionally removing an inert membership + guard). It
    must run after profile-write authorization and before the Campaign delete
    so a refusal leaves Orders, the Campaign, and Unit records untouched.
    """
    resolvers = _resolver_pipelines("resolvers_mutations.tf")
    pipeline = resolvers["delete_campaign"]
    share = "${aws_appsync_function.check_share_permissions.function_id}"
    preflight = "${aws_appsync_function.delete_campaign_orders_lambda.function_id}"
    write = "${aws_appsync_function.delete_campaign.function_id}"
    verify = "${aws_appsync_function.verify_campaign_delete_propagation.function_id}"

    assert pipeline.count(preflight) == 1
    assert pipeline.index(share) < pipeline.index(preflight) < pipeline.index(write) < pipeline.index(verify)
    assert len(pipeline) <= 10, f"deleteCampaign carries {len(pipeline)} functions"


def test_delete_catalog_checks_unit_campaign_usage_before_soft_delete() -> None:
    resolvers = _resolver_pipelines("resolvers_mutations.tf")
    pipeline = resolvers["delete_catalog"]
    unit_check = "${aws_appsync_function.check_unit_campaign_usage.function_id}"
    write = "${aws_appsync_function.delete_catalog_fn.function_id}"

    assert pipeline.count(unit_check) == 1
    assert pipeline.index(unit_check) < pipeline.index(write), (
        "deleteCatalog must check Unit Campaign usage before soft-deleting the catalog"
    )
    assert len(pipeline) <= 10, f"deleteCatalog carries {len(pipeline)} functions"

    functions = {
        name: block(attrs)
        for path in APPSYNC_DIR.glob("functions_*.tf")
        for resource in load_hcl(path).get("resource", [])
        for rtype, instances in resource.items()
        if rtype == "aws_appsync_function"
        for name, attrs in instances.items()
    }
    check_fn = functions["check_unit_campaign_usage"]
    assert check_fn["data_source"] == "${aws_appsync_datasource.unit_campaigns.name}"
    assert "check_unit_campaign_usage_fn.js" in check_fn["code"]

    tables = {
        name: block(attrs)
        for resource in load_hcl(APPSYNC_DIR.parent / "dynamodb" / "main.tf").get("resource", [])
        for rtype, instances in resource.items()
        if rtype == "aws_dynamodb_table"
        for name, attrs in instances.items()
    }
    indexes = {block(gsi)["name"] for gsi in tables["unit_campaigns"].get("global_secondary_index", [])}
    assert "catalogId-index" in indexes


def test_two_phase_fetch_profile_check_uses_distinct_functions() -> None:
    functions: set[str] = set()
    for path in sorted(APPSYNC_DIR.glob("functions_*.tf")):
        doc = load_hcl(path)
        for resource in doc.get("resource", []):
            for res_type, instances in resource.items():
                if res_type == "aws_appsync_function":
                    functions.update(instances)
    assert "fetch_profile" in functions
    assert "fetch_profile_step2" in functions
    step1 = "${aws_appsync_function.fetch_profile.function_id}"
    step2 = "${aws_appsync_function.fetch_profile_step2.function_id}"
    two_phase_queries = (
        "payment_methods_for_profile",
        "get_profile",
    )
    doc = load_hcl(APPSYNC_DIR / "resolvers_queries.tf")
    resolvers = {
        name: attrs
        for resource in doc.get("resource", [])
        for res_type, instances in resource.items()
        if res_type == "aws_appsync_resolver"
        for name, attrs in instances.items()
    }
    for query in two_phase_queries:
        attrs = resolvers[query]
        pipeline = [fn for cfg in attrs.get("pipeline_config", []) for fn in cfg.get("functions", [])]
        assert pipeline.index(step1) < pipeline.index(step2), (
            f"{query} must run the ownership read before the share-path lookup"
        )


def test_list_my_shares_batches_latest_campaigns() -> None:
    resolvers = _resolver_pipelines("resolvers_queries.tf")
    pipeline = resolvers["list_my_shares"]
    assert pipeline == [
        "${aws_appsync_function.query_my_shares.function_id}",
        "${aws_appsync_function.batch_get_shared_profiles.function_id}",
        "${aws_appsync_function.batch_latest_campaigns.function_id}",
    ], f"list_my_shares must batch-hydrate latestCampaign after loading shared profiles; got {pipeline}"


def test_create_campaign_join_delegation_pipeline_wiring() -> None:
    resolvers = _resolver_pipelines("resolvers_mutations.tf")
    pipeline = resolvers["create_campaign"]
    shared = "${aws_appsync_function.lookup_shared_campaign.function_id}"
    join_lookup = "${aws_appsync_function.lookup_unit_campaign_for_join.function_id}"
    catalog_verify = "${aws_appsync_function.verify_shared_campaign_catalog.function_id}"
    write = "${aws_appsync_function.create_campaign.function_id}"

    assert pipeline.count(join_lookup) == 1
    assert pipeline.index(shared) < pipeline.index(join_lookup) < pipeline.index(catalog_verify) < pipeline.index(write)
    assert len(pipeline) <= 10, f"createCampaign carries {len(pipeline)} functions"

    functions = _function_attrs("functions_campaigns.tf")
    attrs = functions["lookup_unit_campaign_for_join"]
    assert attrs["data_source"] == "${aws_appsync_datasource.unit_campaigns.name}"
    assert "lookup_unit_campaign_for_join_fn.js" in str(attrs["code"])

    schema = (TF_APP / "schema" / "schema.graphql").read_text()
    join_context = schema.split("type UnitCampaignJoinContext {", 1)[1].split("\n}", 1)[0]
    assert "unitCampaignId: ID!" in join_context
    create_input = schema.split("input CreateCampaignInput {", 1)[1].split("\n}", 1)[0]
    assert "unitCampaignJoinCode: String" in create_input
    assert "unitCampaignJoinId: ID" in create_input
