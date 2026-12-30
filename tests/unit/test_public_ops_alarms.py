"""Static contract for the API Gateway and Lambda-log operational alarms."""

from pathlib import Path
from typing import Any, Dict, List

from tests.unit.test_edge_security import REPO_ROOT, TF_APP, block, load_hcl, resources

ALARMS_DIR = TF_APP / "modules" / "alarms"
ALARMS_MAIN = ALARMS_DIR / "main.tf"
ALARMS_VARIABLES = ALARMS_DIR / "variables.tf"
DEV_MAIN = TF_APP / "environments" / "dev" / "main.tf"
PROD_MAIN = TF_APP / "environments" / "prod" / "main.tf"
EPHEMERAL_MAIN = TF_APP / "environments" / "ephemeral" / "main.tf"
RUNBOOK = REPO_ROOT / "docs" / "PUBLIC_API_KEY_RUNBOOK.md"
TOFU_ROOT = TF_APP.parent


def _module_blocks(env_main: Path) -> Dict[str, Any]:
    doc = load_hcl(env_main)
    result: Dict[str, Any] = {}
    for entry in doc.get("module", []):
        for name, attributes in entry.items():
            result[str(name)] = attributes
    return result


def _alarms_doc() -> Dict[str, Any]:
    return load_hcl(ALARMS_MAIN)


def _alarms_of_type(resource_type: str) -> List[tuple[str, Dict[str, Any]]]:
    return resources(_alarms_doc(), resource_type)


def _variable_defaults() -> Dict[str, Any]:
    doc = load_hcl(ALARMS_VARIABLES)
    defaults: Dict[str, Any] = {}
    for entry in doc.get("variable", []):
        for name, body in entry.items():
            if "default" in body:
                defaults[str(name)] = body["default"]
    return defaults


def _flag(value: Any) -> bool:
    return str(value).strip().lower() == "true"


def test_alarms_module_exists_and_owns_every_alarm() -> None:
    for filename in ("main.tf", "variables.tf", "outputs.tf", "terraform.tf"):
        assert (ALARMS_DIR / filename).is_file(), f"the alarms module is missing {filename}"

    alarms = _alarms_of_type("aws_cloudwatch_metric_alarm")
    labels = {label for label, _ in alarms}
    assert labels == {
        "apigw_4xx",
        "apigw_5xx",
        "public_token_mismatch",
        "public_cap_rejected",
        "invite_redemption_throttle",
        "ses_bounce_rate",
        "ses_complaint_rate",
    }
    assert len(alarms) == 7

    for tf in TOFU_ROOT.rglob("*.tf"):
        if ALARMS_DIR in tf.parents:
            continue
        assert "aws_cloudwatch_metric_alarm" not in tf.read_text(), f"{tf} declares an alarm outside the alarms module"


def test_no_cloudtrail_no_xray_and_no_eventbridge_resources() -> None:
    for tf in ALARMS_DIR.glob("*.tf"):
        text = tf.read_text()
        assert 'resource "aws_cloudtrail' not in text, f"{tf} introduces CloudTrail, which is forbidden"
        assert "xray_enabled = true" not in text, f"{tf} enables X-Ray, which is forbidden"
    assert _alarms_of_type("aws_cloudwatch_event_rule") == []
    assert _alarms_of_type("aws_cloudwatch_event_target") == []
    assert "AllowEventBridgePublish" not in ALARMS_MAIN.read_text()
    assert "events.amazonaws.com" not in ALARMS_MAIN.read_text()


def test_apigw_4xx_alarm_uses_api_name_and_stage_dimensions() -> None:
    alarms = {label: body for label, body in _alarms_of_type("aws_cloudwatch_metric_alarm")}
    body = alarms["apigw_4xx"]

    assert body["namespace"] == "AWS/ApiGateway"
    assert body["metric_name"] == "4XXError"
    dimensions = body["dimensions"]
    assert set(dimensions) == {"ApiName", "Stage"}
    assert "var.api_gateway_name" in str(dimensions["ApiName"])
    assert "var.api_gateway_stage" in str(dimensions["Stage"])

    assert body["treat_missing_data"] == "notBreaching"
    assert body["statistic"] == "Sum"
    assert body["comparison_operator"] == "GreaterThanOrEqualToThreshold"
    assert "var.apigw_4xx_threshold" in str(body["threshold"])
    assert "var.apigw_4xx_period_seconds" in str(body["period"])

    body_5xx = alarms["apigw_5xx"]
    assert body_5xx["namespace"] == "AWS/ApiGateway"
    assert body_5xx["metric_name"] == "5XXError"
    assert set(body_5xx["dimensions"]) == {"ApiName", "Stage"}
    assert "var.api_gateway_name" in str(body_5xx["dimensions"]["ApiName"])
    assert "var.api_gateway_stage" in str(body_5xx["dimensions"]["Stage"])
    assert body_5xx["treat_missing_data"] == "notBreaching"
    assert body_5xx["statistic"] == "Sum"
    assert body_5xx["comparison_operator"] == "GreaterThanOrEqualToThreshold"
    assert "var.apigw_5xx_threshold" in str(body_5xx["threshold"])
    assert "var.apigw_5xx_period_seconds" in str(body_5xx["period"])


def test_ses_reputation_alarms_carry_no_dimensions_and_are_prod_only() -> None:
    alarms = {label: body for label, body in _alarms_of_type("aws_cloudwatch_metric_alarm")}
    bounce = alarms["ses_bounce_rate"]
    complaint = alarms["ses_complaint_rate"]

    assert bounce["namespace"] == "AWS/SES" and complaint["namespace"] == "AWS/SES"
    assert bounce["metric_name"] == "Reputation.BounceRate"
    assert complaint["metric_name"] == "Reputation.ComplaintRate"

    for label, body in (("ses_bounce_rate", bounce), ("ses_complaint_rate", complaint)):
        assert "dimensions" not in body, f"{label} must not name any dimension"
        assert body["treat_missing_data"] == "notBreaching"
        assert "var.ses_reputation_enabled" in str(body["count"])

    defaults = _variable_defaults()
    assert float(defaults["ses_bounce_rate_threshold"]) <= 5.0
    assert float(defaults["ses_complaint_rate_threshold"]) <= 0.1
    assert float(defaults["apigw_4xx_threshold"]) <= 100

    dev = _module_blocks(DEV_MAIN)["alarms"]
    prod = _module_blocks(PROD_MAIN)["alarms"]
    assert _flag(prod["ses_reputation_enabled"])
    assert not _flag(dev["ses_reputation_enabled"])
    assert "alarms" not in _module_blocks(EPHEMERAL_MAIN)


def test_environments_wire_api_gateway_and_lambda_log_groups() -> None:
    for env_main in (DEV_MAIN, PROD_MAIN):
        alarms = _module_blocks(env_main)["alarms"]
        assert alarms["source"].endswith("modules/alarms")
        assert "module.apigateway.rest_api_name" in str(alarms["api_gateway_name"])
        assert "module.apigateway.stage_name" in str(alarms["api_gateway_stage"])
        assert 'module.lambda.log_group_names["public-orders"]' in str(alarms["public_orders_log_group_name"])
        assert 'module.lambda.log_group_names["unit-operations"]' in str(alarms["unit_operations_log_group_name"])
        assert "alert_email" in alarms
        assert "api_key_expiry" not in alarms
        assert "appsync_api_id" not in alarms


def test_log_metric_filters_watch_lambda_log_groups_for_exact_markers() -> None:
    filters = {label: body for label, body in _alarms_of_type("aws_cloudwatch_log_metric_filter")}
    assert set(filters) == {"public_token_mismatch", "public_cap_rejected", "invite_redemption_throttle"}

    expected = {
        "public_token_mismatch": (
            "${var.public_orders_log_group_name}",
            '{ ($.message = "PUBLIC_ORDER_TOKEN_MISMATCH") && ($.level = "ERROR") }',
            "PublicOrderTokenMismatch",
            "KernelWorx/PublicOrders",
        ),
        "public_cap_rejected": (
            "${var.public_orders_log_group_name}",
            '{ ($.message = "PUBLIC_ORDER_CAP_REJECTED") && ($.level = "WARNING") }',
            "PublicOrderCapRejected",
            "KernelWorx/PublicOrders",
        ),
        "invite_redemption_throttle": (
            "${var.unit_operations_log_group_name}",
            '{ ($.message = "INVITE_REDEMPTION_THROTTLE") && ($.level = "WARNING") }',
            "InviteRedemptionThrottle",
            "KernelWorx/Units",
        ),
    }
    for label, (log_group, pattern, metric_name, namespace) in expected.items():
        body = filters[label]
        assert body["log_group_name"] == log_group
        assert body["pattern"] == pattern
        transform = block(body["metric_transformation"])
        assert transform["name"] == metric_name
        assert transform["namespace"] == namespace
        assert transform["value"] == "1"


def test_log_signal_alarms_use_the_filter_metrics() -> None:
    alarms = {label: body for label, body in _alarms_of_type("aws_cloudwatch_metric_alarm")}
    for label, metric, namespace in (
        ("public_token_mismatch", "PublicOrderTokenMismatch", "KernelWorx/PublicOrders"),
        ("public_cap_rejected", "PublicOrderCapRejected", "KernelWorx/PublicOrders"),
        ("invite_redemption_throttle", "InviteRedemptionThrottle", "KernelWorx/Units"),
    ):
        body = alarms[label]
        assert body["namespace"] == namespace
        assert body["metric_name"] == metric
        assert body["statistic"] == "Sum"
        assert body["treat_missing_data"] == "notBreaching"
        assert "aws_sns_topic.ops_alerts" in str(body["alarm_actions"])

    defaults = _variable_defaults()
    assert float(defaults["public_token_mismatch_threshold"]) <= 20
    assert float(defaults["public_cap_rejection_threshold"]) <= 10


def test_every_alarm_notifies_the_modules_own_ops_topic() -> None:
    for label, body in _alarms_of_type("aws_cloudwatch_metric_alarm"):
        actions = body.get("alarm_actions")
        assert actions, f"{label} has no alarm_actions"
        assert "aws_sns_topic.ops_alerts" in str(actions), f"{label} must notify the ops alert topic"


def test_ops_topic_notifies_alert_email_and_policy_allows_only_cloudwatch_and_tls() -> None:
    subscriptions = _alarms_of_type("aws_sns_topic_subscription")
    assert len(subscriptions) == 1
    assert subscriptions[0][1]["protocol"] == "email"
    assert "var.alert_email" in str(subscriptions[0][1]["endpoint"])

    topics = _alarms_of_type("aws_sns_topic")
    assert len(topics) == 1
    assert "kms_master_key_id" not in topics[0][1]

    doc = _alarms_doc()
    data_sources: Dict[str, Any] = {}
    for entry in doc.get("data", []):
        blocks = entry.get("aws_iam_policy_document", [])
        if isinstance(blocks, dict):
            blocks = [blocks]
        for item in blocks:
            data_sources.update(item)
    statements = data_sources["ops_alerts"]["statement"]
    if isinstance(statements, dict):
        statements = [statements]
    sids = {s.get("sid") for s in statements}
    assert sids == {"AllowCloudWatchAlarmsPublish", "RequireTls"}

    cw_stmt = next(s for s in statements if s.get("sid") == "AllowCloudWatchAlarmsPublish")
    identifiers = [
        ident
        for p in (cw_stmt["principals"] if isinstance(cw_stmt["principals"], list) else [cw_stmt["principals"]])
        for ident in p["identifiers"]
    ]
    assert identifiers == ["cloudwatch.amazonaws.com"]
    conditions = str(cw_stmt["condition"])
    assert "aws:SourceAccount" in conditions and "aws:SourceArn" in conditions


def test_no_expired_api_key_reminder_or_public_api_key_runbook() -> None:
    assert not RUNBOOK.is_file(), "the AppSync PUBLIC_API_KEY_RUNBOOK.md must be retired"
    for env_main in (DEV_MAIN, PROD_MAIN, EPHEMERAL_MAIN):
        assert "cron(" not in env_main.read_text()
    for tf in ALARMS_DIR.glob("*.tf"):
        text = tf.read_text()
        assert "PUBLIC_API_KEY_RUNBOOK" not in text
        assert "api_key_expiry" not in text
        assert "appsync" not in text.lower()
