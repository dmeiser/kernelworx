from pathlib import Path

from tests.unit.test_public_settings_pipeline_wiring import MUTATION_RESOLVERS, _pipeline

APPSYNC_MODULE_DIR = Path(__file__).resolve().parents[2] / "tofu" / "application" / "modules" / "appsync"
FUNCTIONS_ORDERS = APPSYNC_MODULE_DIR / "functions_orders.tf"
CREATE_PUBLIC_ORDER_JS = APPSYNC_MODULE_DIR.parent.parent / "appsync" / "js-resolvers" / "create_public_order_fn.js"

TOKEN = "aws_appsync_function.validate_public_token"
TOKEN_STEP2 = "aws_appsync_function.validate_public_token_step2"
THROTTLE = "aws_appsync_function.throttle_public_order_create"
PROFILE = "aws_appsync_function.get_profile_for_public_order"
PROFILE_STEP2 = "aws_appsync_function.get_profile_for_public_order_step2"
CATALOG = "aws_appsync_function.get_catalog"
PAYMENT = "aws_appsync_function.validate_payment_method_public"
GUARD = "aws_appsync_function.get_membership_guard_for_order"
WRITE = "aws_appsync_function.create_public_order"
EMAIL = "aws_appsync_function.send_public_order_emails"


def test_public_create_order_pipeline_order() -> None:
    pipeline = _pipeline(MUTATION_RESOLVERS, "public_create_order")
    assert pipeline == [
        TOKEN,
        TOKEN_STEP2,
        THROTTLE,
        PROFILE,
        PROFILE_STEP2,
        CATALOG,
        PAYMENT,
        GUARD,
        WRITE,
        EMAIL,
    ], "publicCreateOrder's step order is the cap-burn contract; do not reorder"


def test_write_step_uses_real_table_names_via_templatefile() -> None:
    tf = FUNCTIONS_ORDERS.read_text()
    block = tf.split('resource "aws_appsync_function" "create_public_order"', 1)[1]
    block = block.split("\n}", 1)[0]
    assert "templatefile(" in block, "create_public_order must be templatefile()'d, not file()"
    assert "orders_table_name" in block and "var.dynamodb_table_names.orders" in block
    assert "campaigns_table_name" in block and "var.dynamodb_table_names.campaigns" in block

    js = CREATE_PUBLIC_ORDER_JS.read_text()
    assert "table: ordersTableName" in js
    assert "table: campaignsTableName" in js
    assert "table: 'Orders'" not in js
    assert "table: 'Campaigns'" not in js


def test_throttle_runs_immediately_after_authorization() -> None:
    pipeline = _pipeline(MUTATION_RESOLVERS, "public_create_order")
    assert pipeline.index(THROTTLE) == pipeline.index(TOKEN_STEP2) + 1, (
        "the abuse throttle must gate the pipeline right after authorization, "
        "before any further reads do work for a flooding token"
    )


def test_ownership_confirmation_precedes_payment_and_email() -> None:
    pipeline = _pipeline(MUTATION_RESOLVERS, "public_create_order")
    assert pipeline.index(PROFILE) + 1 == pipeline.index(PROFILE_STEP2), (
        "the strong ownership read must directly follow the GSI locator (#438 pair)"
    )
    assert pipeline.index(PROFILE_STEP2) < pipeline.index(PAYMENT), (
        "buyer PII must not reach a stale owner id: the base-table confirmation must precede the payment-method read"
    )
    assert pipeline.index(PROFILE_STEP2) < pipeline.index(EMAIL), "the mailer must only ever see a confirmed owner id"


def test_payment_validation_precedes_the_cap_bound_write() -> None:
    pipeline = _pipeline(MUTATION_RESOLVERS, "public_create_order")
    assert pipeline.index(PAYMENT) < pipeline.index(WRITE), (
        "a caller-input rejection (unknown product id, soft-deleted catalog) must be "
        "decided BEFORE the cap's atomic ADD or rejected orders burn the lifetime cap"
    )
    write_src = CREATE_PUBLIC_ORDER_JS.read_text()
    assert "ADD #publicOrderCount :one" in write_src, (
        "the cap ADD must live in the write's TransactWriteItems now that the increment step is folded (ARCH-1)"
    )


def test_cap_bound_guards_the_order_write() -> None:
    write_src = CREATE_PUBLIC_ORDER_JS.read_text()
    assert "#publicOrderCount < :cap" in write_src, (
        "the write's UpdateItem condition must carry the cap bound now that the increment step is folded (ARCH-1)"
    )
