"""Pipeline function-list contract for AppSync PIPELINE resolvers.

AppSync does not document duplicate function IDs in a resolver's
``pipeline_config.functions`` list as supported: the console refuses to add a
function that is already in a pipeline, so the service likely rejects such
configs at UpdateResolver time. #438's two-phase profile-write authorization
originally listed ``verify_profile_write_access`` twice in six write-mutation
pipelines; the second slot now uses a dedicated
``verify_profile_write_access_step2`` aws_appsync_function resource.

These tests parse the OpenTofu configuration into a semantic model (via
python-hcl2, the pattern established by test_edge_security.py and
test_monolithic_role_retirement.py) and assert the meaning of the contract:
every PIPELINE resolver's functions list references each
aws_appsync_function at most once.
"""

from __future__ import annotations

from tests.unit.test_edge_security import TF_APP, load_hcl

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
    # #547: the pre-#438 single-step owner verifier is retired; the two
    # profile-share/invite queries now run the shared two-phase pair like the
    # write mutations do.
    assert "verify_profile_write_or_owner" not in functions
    step1 = "${aws_appsync_function.verify_profile_write_access.function_id}"
    step2 = "${aws_appsync_function.verify_profile_write_access_step2.function_id}"
    # Show & Sell slice 3A: createOrder/updateOrder/deleteOrder are no longer
    # pipelines (UNIT resolvers on the order-operations Lambda), so only the
    # campaign writes remain on this two-phase contract.
    write_mutations = (
        "create_campaign",
        "update_campaign",
        "delete_campaign",
    )
    resolvers = _resolver_pipelines("resolvers_mutations.tf")
    for mutation in write_mutations:
        pipeline = resolvers[mutation]
        assert pipeline.index(step1) < pipeline.index(step2), (
            f"{mutation} must run the ownership read before the share-path lookup"
        )
    # #547: the profile-scoped read queries must decide ownership the same way -
    # the strongly consistent base-table GetItem (step 1) before the GSI locator
    # (step 2). Never the retired single-step GSI verifier.
    query_resolvers = _resolver_pipelines("resolvers_queries.tf")
    for query in ("list_shares_by_profile", "list_invites_by_profile"):
        pipeline = query_resolvers[query]
        assert pipeline.index(step1) < pipeline.index(step2), (
            f"{query} must decide ownership by the strongly consistent base-table "
            "GetItem (step 1) before the GSI locator (step 2)"
        )
        assert "${aws_appsync_function.verify_profile_write_or_owner.function_id}" not in pipeline


def test_two_phase_read_owner_check_uses_distinct_functions() -> None:
    # #508: the profile-scoped READ pipelines decided ownership off the
    # eventually-consistent profileId-index GSI alone, so after an ownership
    # transfer the former owner kept passing the gate (reading the new owner's
    # campaigns/orders) and the new owner was refused with profileNotFound until
    # the index caught up. They now mirror the write path: the strongly
    # consistent base-table GetItem (step 1) before the GSI locator (step 2).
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
    # Every pipeline that used to authorize ownership from the GSI read.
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
        # The share check reads the profile the locator produced, so it must run
        # after both phases.
        share_check = "${aws_appsync_function.check_share_read_permissions.function_id}"
        assert pipeline.index(step2) < pipeline.index(share_check), (
            f"{query} must run the share check after the GSI locator"
        )


def test_order_write_mutations_are_unit_resolvers_on_order_operations() -> None:
    """#746 + Show & Sell slice 3A: every order-write path keeps the
    denormalized Campaign.totalOrders / Campaign.totalRevenue counters in
    sync, but the mechanism changed.

    The authenticated mutations (createOrder, updateOrder, deleteOrder) are
    no longer AppSync pipelines: they are UNIT resolvers on the
    order-operations Lambda datasource, and the handler owns the write, the
    fulfillment bookkeeping, and the counter maintenance. The
    sync_campaign_totals pipeline step (and its function resource) is retired
    with them. publicCreateOrder still cannot use a pipeline step: its
    resolver is at AppSync's 10-function cap ("A resolver can only be
    composed of 10 functions"), so its totals update continues to ride INSIDE
    create_public_order's TransactWriteItems - pinned by
    create_public_order_fn.test.js."""
    doc = load_hcl(APPSYNC_DIR / "resolvers_mutations.tf")
    resolvers = {
        name: attrs
        for resource in doc.get("resource", [])
        for res_type, instances in resource.items()
        if res_type == "aws_appsync_resolver"
        for name, attrs in instances.items()
    }
    for mutation in ("create_order", "update_order", "delete_order"):
        attrs = resolvers[mutation]
        assert attrs.get("kind") is None, f"{mutation} must be a UNIT resolver, not a PIPELINE"
        assert "pipeline_config" not in attrs, f"{mutation} must not carry a pipeline_config"
        assert attrs.get("data_source") == "${aws_appsync_datasource.order_operations.name}", (
            f"{mutation} must sit on the order-operations datasource"
        )
        assert "lambda_unit_resolver.js" in str(attrs.get("code", "")), (
            f"{mutation} must run the __isError-aware unit resolver code (#329/#337)"
        )
    # The sync step's function resource is retired with the pipelines.
    functions: set[str] = set()
    for path in sorted(APPSYNC_DIR.glob("functions_*.tf")):
        doc = load_hcl(path)
        for resource in doc.get("resource", []):
            for res_type, instances in resource.items():
                if res_type == "aws_appsync_function":
                    functions.update(instances)
    assert "sync_campaign_totals" not in functions, (
        "sync_campaign_totals is retired: the order-operations Lambda maintains "
        "the #746 counters, and publicCreateOrder carries them inside its "
        "write transaction"
    )
    # publicCreateOrder is at AppSync's 10-function cap; its totals
    # update must stay inside the write transaction, not a pipeline step.
    public_pipeline = _resolver_pipelines("resolvers_mutations.tf")["public_create_order"]
    sync = "${aws_appsync_function.sync_campaign_totals.function_id}"
    assert sync not in public_pipeline, (
        "public_create_order is at AppSync's 10-function cap; the totals update must "
        "ride create_public_order's TransactWriteItems (see create_public_order_fn.js)"
    )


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
