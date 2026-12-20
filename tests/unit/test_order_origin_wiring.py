from __future__ import annotations

from tests.unit.test_edge_security import TF_APP, load_hcl
from tests.unit.test_public_settings_pipeline_wiring import _pipeline

APPSYNC_DIR = TF_APP / "modules" / "appsync"
JS_DIR = TF_APP / "appsync" / "js-resolvers"

LOCATOR = "aws_appsync_function.get_campaign_for_order"
STRONG_CAMPAIGN = "aws_appsync_function.get_campaign_strong_for_order"
GUARD = "aws_appsync_function.get_membership_guard_for_order"
ACTIVE_UNIT_CAMPAIGN = "aws_appsync_function.get_active_unit_campaign_for_order"
ORDER_WRITE = "aws_appsync_function.create_order"
PUBLIC_ORDER_WRITE = "aws_appsync_function.create_public_order"

GUARD_STEPS = (STRONG_CAMPAIGN, GUARD)


def _function_attrs(file: str) -> dict[str, dict]:
    doc = load_hcl(APPSYNC_DIR / file)
    return {
        name: attrs
        for resource in doc.get("resource", [])
        for res_type, instances in resource.items()
        if res_type == "aws_appsync_function"
        for name, attrs in instances.items()
    }


def _before(pipeline: list[str], first: str, second: str) -> bool:
    return pipeline.index(first) < pipeline.index(second)


def test_create_order_reads_join_scope_from_the_guard_before_it_writes() -> None:
    pipeline = _pipeline("resolvers_mutations.tf", "create_order")

    for step in GUARD_STEPS:
        assert step in pipeline, f"{step} is not in the createOrder pipeline"
        assert _before(pipeline, step, ORDER_WRITE), f"{step} must run before the order write"

    assert _before(pipeline, LOCATOR, STRONG_CAMPAIGN), (
        "the campaign's base-table key is only learnable from the campaignId-index locator, so the "
        "strong re-read has to follow it -- and everything downstream then trusts the strong read"
    )
    assert GUARD in pipeline and ACTIVE_UNIT_CAMPAIGN not in pipeline, (
        "the guard read names both halves of the scope (ARCH-1 denormalization); "
        "the second lookup step is deleted, not left unreferenced"
    )


def test_public_create_order_reads_join_scope_from_the_guard_before_it_writes() -> None:
    pipeline = _pipeline("resolvers_mutations.tf", "public_create_order")

    assert GUARD in pipeline, "the guard read is not in the publicCreateOrder pipeline"
    assert ACTIVE_UNIT_CAMPAIGN not in pipeline, (
        "the second lookup step is deleted under ARCH-1; the guard names the Unit"
    )
    assert _before(pipeline, GUARD, PUBLIC_ORDER_WRITE), "the guard must run before the order write"


def test_guard_reads_use_the_unit_campaigns_table_and_its_datasource() -> None:
    functions = _function_attrs("functions_orders.tf")
    attrs = functions[GUARD.split(".")[-1]]
    data_source = attrs["data_source"]
    assert "aws_appsync_datasource.unit_campaigns" in str(data_source), f"{GUARD} reads the wrong table"
    assert "get_active_unit_campaign_for_order" not in functions, (
        "the ARCH-1 deleted step must not linger as an unreferenced function resource"
    )

    datasources = load_hcl(APPSYNC_DIR / "datasources_dynamodb.tf")
    names = {
        name
        for resource in datasources.get("resource", [])
        for res_type, instances in resource.items()
        if res_type == "aws_appsync_datasource"
        for name in instances
    }
    assert "unit_campaigns" in names, "no AppSync datasource reaches the unit_campaigns table"


def test_minters_take_the_origin_from_the_guard_and_not_the_campaign_link() -> None:
    create = (JS_DIR / "create_order_fn.js").read_text()
    public = (JS_DIR / "create_public_order_fn.js").read_text()
    origin_lib = (JS_DIR / "lib" / "order_origin.js").read_text()

    assert "orderOrigin(ctx.stash.membershipGuard)" in create
    assert "orderOrigin(stash.membershipGuard)" in public
    assert "orderOrigin(campaign)" not in create and "orderOrigin(campaign)" not in public

    assert "campaign.unitCampaignId" not in origin_lib and "campaign.unitId" not in origin_lib


def test_guard_resolvers_are_wired_to_their_own_source_files() -> None:
    tf = (APPSYNC_DIR / "functions_orders.tf").read_text()
    for step in GUARD_STEPS:
        name = step.split(".")[-1]
        block = tf.split(f'resource "aws_appsync_function" "{name}"', 1)[1].split("\n}", 1)[0]
        same_bundle_forms = [
            f'code = file("${{local.js_resolvers_dir}}/{name}_fn.js")',
            f'code = templatefile("${{local.js_resolvers_dir}}/{name}_fn.js"',
        ]
        assert any(form in block for form in same_bundle_forms), f"{step} loads the wrong bundle"
        assert (JS_DIR / f"{name}_fn.js").is_file(), f"{step} has no source file to bundle"
