# Operational alarms for the API Gateway REST surface and Lambda log signals.
#
# Notification shape: a CloudWatch alarm can only act on an SNS topic, so this
# module owns one ops topic per environment and wires every alarm to it. The
# topic's email subscription is created unconfirmed and must be confirmed once
# by clicking the link in the first delivery (out of band, like the SES identity
# verification). Until confirmed, the alarms still fire — they just have no
# delivery target.
#
# Ephemeral environments do not instantiate this module at all (the #665 WAF /
# SES pattern): zero alarm objects, zero cost. `create = false` is kept as the
# explicit opt-out so a future environment can no-op without deleting the
# module call.
#
# Metric names and dimensions:
#   AWS/ApiGateway  4XXError / 5XXError  dimensions: ApiName, Stage
#   AWS/SES         Reputation.BounceRate / Reputation.ComplaintRate (no dimensions)
#
# There is deliberately NO CloudTrail and NO X-Ray here — both are excluded from
# this design (xray_enabled = false on the API, and the KICS exclusion for X-Ray
# in tofu/.kics.yml).

locals {
  name = "${var.name_prefix}-alarms-${var.environment}"
}

# ---------------------------------------------------------------------------
# Notification target
# ---------------------------------------------------------------------------

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

data "aws_iam_policy_document" "ops_alerts" {
  # CloudWatch alarms reach this topic through alarm_actions, publishing as the
  # cloudwatch.amazonaws.com service principal. Without this statement every
  # alarm delivery fails silently (AccessDenied), and with the AWS-managed SNS
  # KMS key it would fail silently anyway (CloudWatch alarms cannot publish to
  # alias/aws/sns topics) - that double failure is what made this module inert.
  # Scoped per AWS docs: SourceAccount pins the publisher to this account and
  # SourceArn pins it to this account's own alarm namespace.
  statement {
    sid       = "AllowCloudWatchAlarmsPublish"
    effect    = "Allow"
    actions   = ["SNS:Publish"]
    resources = ["*"]

    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }

    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:cloudwatch:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:alarm:*"]
    }
  }

  statement {
    sid       = "RequireTls"
    effect    = "Deny"
    actions   = ["SNS:Publish", "SNS:Subscribe", "SNS:Receive"]
    resources = ["*"]

    principals {
      type        = "AWS"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

# kics-scan ignore-line -- topic intentionally unencrypted: CloudWatch alarms cannot publish to alias/aws/sns
resource "aws_sns_topic" "ops_alerts" {
  count = var.create ? 1 : 0

  name = "${local.name}-ops"

  tags = {
    Name = "${local.name}-ops"
  }
}

resource "aws_sns_topic_policy" "ops_alerts" {
  count = var.create ? 1 : 0

  arn    = aws_sns_topic.ops_alerts[0].arn
  policy = data.aws_iam_policy_document.ops_alerts.json
}

resource "aws_sns_topic_subscription" "ops_email" {
  count = var.create ? 1 : 0

  topic_arn = aws_sns_topic.ops_alerts[0].arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# ---------------------------------------------------------------------------
# API Gateway 4xx alarm (dev + prod)
# ---------------------------------------------------------------------------

resource "aws_cloudwatch_metric_alarm" "apigw_4xx" {
  count = var.create ? 1 : 0

  alarm_name          = "${local.name}-apigw-4xx"
  alarm_description   = "API Gateway 4XXError reached ${var.apigw_4xx_threshold} in ${var.apigw_4xx_period_seconds}s"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.apigw_4xx_threshold
  treat_missing_data  = "notBreaching"

  namespace   = "AWS/ApiGateway"
  metric_name = "4XXError"
  period      = var.apigw_4xx_period_seconds
  statistic   = "Sum"

  dimensions = {
    ApiName = var.api_gateway_name
    Stage   = var.api_gateway_stage
  }

  alarm_actions = [aws_sns_topic.ops_alerts[0].arn]
}

resource "aws_cloudwatch_metric_alarm" "apigw_5xx" {
  count = var.create ? 1 : 0

  alarm_name          = "${local.name}-apigw-5xx"
  alarm_description   = "API Gateway 5XXError reached ${var.apigw_5xx_threshold} in ${var.apigw_5xx_period_seconds}s"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.apigw_5xx_threshold
  treat_missing_data  = "notBreaching"

  namespace   = "AWS/ApiGateway"
  metric_name = "5XXError"
  period      = var.apigw_5xx_period_seconds
  statistic   = "Sum"

  dimensions = {
    ApiName = var.api_gateway_name
    Stage   = var.api_gateway_stage
  }

  alarm_actions = [aws_sns_topic.ops_alerts[0].arn]
}

# ---------------------------------------------------------------------------
# Lambda log-signal metric filters and alarms (dev + prod)
# ---------------------------------------------------------------------------
#
# Handlers emit structured marker strings on abuse/rejection paths:
#   rest_public_orders.py emits PUBLIC_ORDER_TOKEN_MISMATCH and PUBLIC_ORDER_CAP_REJECTED
#   rest_units.py emits INVITE_REDEMPTION_THROTTLE
# The filters below count those exact markers on the Lambda log groups.

resource "aws_cloudwatch_log_metric_filter" "public_token_mismatch" {
  count = var.create ? 1 : 0

  name           = "${local.name}-public-token-mismatch"
  log_group_name = var.public_orders_log_group_name
  pattern        = "{ ($.message = \"PUBLIC_ORDER_TOKEN_MISMATCH\") && ($.level = \"ERROR\") }"

  metric_transformation {
    name      = "PublicOrderTokenMismatch"
    namespace = "KernelWorx/PublicOrders"
    value     = "1"
  }
}

resource "aws_cloudwatch_log_metric_filter" "public_cap_rejected" {
  count = var.create ? 1 : 0

  name           = "${local.name}-public-cap-rejected"
  log_group_name = var.public_orders_log_group_name
  pattern        = "{ ($.message = \"PUBLIC_ORDER_CAP_REJECTED\") && ($.level = \"WARNING\") }"

  metric_transformation {
    name      = "PublicOrderCapRejected"
    namespace = "KernelWorx/PublicOrders"
    value     = "1"
  }
}

resource "aws_cloudwatch_log_metric_filter" "invite_redemption_throttle" {
  count = var.create ? 1 : 0

  name           = "${local.name}-invite-redemption-throttle"
  log_group_name = var.unit_operations_log_group_name
  pattern        = "{ ($.message = \"INVITE_REDEMPTION_THROTTLE\") && ($.level = \"WARNING\") }"

  metric_transformation {
    name      = "InviteRedemptionThrottle"
    namespace = "KernelWorx/Units"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "public_token_mismatch" {
  count = var.create ? 1 : 0

  alarm_name          = "${local.name}-public-token-mismatch"
  alarm_description   = "Public order share-token mismatches reached ${var.public_token_mismatch_threshold} in ${var.public_abuse_period_seconds}s: a token probe signal"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.public_token_mismatch_threshold
  treat_missing_data  = "notBreaching"

  namespace   = "KernelWorx/PublicOrders"
  metric_name = "PublicOrderTokenMismatch"
  period      = var.public_abuse_period_seconds
  statistic   = "Sum"

  alarm_actions = [aws_sns_topic.ops_alerts[0].arn]
}

resource "aws_cloudwatch_metric_alarm" "public_cap_rejected" {
  count = var.create ? 1 : 0

  alarm_name          = "${local.name}-public-cap-rejected"
  alarm_description   = "Public order cap rejections reached ${var.public_cap_rejection_threshold} in ${var.public_abuse_period_seconds}s: an order-flood signal"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.public_cap_rejection_threshold
  treat_missing_data  = "notBreaching"

  namespace   = "KernelWorx/PublicOrders"
  metric_name = "PublicOrderCapRejected"
  period      = var.public_abuse_period_seconds
  statistic   = "Sum"

  alarm_actions = [aws_sns_topic.ops_alerts[0].arn]
}

resource "aws_cloudwatch_metric_alarm" "invite_redemption_throttle" {
  count = var.create ? 1 : 0

  alarm_name          = "${local.name}-invite-redemption-throttle"
  alarm_description   = "Invite redemption throttle hits reached ${var.invite_redemption_throttle_threshold} in ${var.invite_redemption_period_seconds}s"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.invite_redemption_throttle_threshold
  treat_missing_data  = "notBreaching"

  namespace   = "KernelWorx/Units"
  metric_name = "InviteRedemptionThrottle"
  period      = var.invite_redemption_period_seconds
  statistic   = "Sum"

  alarm_actions = [aws_sns_topic.ops_alerts[0].arn]
}

# ---------------------------------------------------------------------------
# SES reputation alarms (prod only)
# ---------------------------------------------------------------------------
#
# Both metrics are published with NO dimensions, so the alarms carry no
# dimensions block and aggregate the whole account/region.

resource "aws_cloudwatch_metric_alarm" "ses_bounce_rate" {
  count = var.create && var.ses_reputation_enabled ? 1 : 0

  alarm_name          = "${local.name}-ses-bounce-rate"
  alarm_description   = "SES account hard-bounce rate reached ${var.ses_bounce_rate_threshold}% (1h average); SES restricts sending above this band"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.ses_bounce_rate_threshold
  treat_missing_data  = "notBreaching"

  namespace   = "AWS/SES"
  metric_name = "Reputation.BounceRate"
  period      = 3600
  statistic   = "Average"

  alarm_actions = [aws_sns_topic.ops_alerts[0].arn]
}

resource "aws_cloudwatch_metric_alarm" "ses_complaint_rate" {
  count = var.create && var.ses_reputation_enabled ? 1 : 0

  alarm_name          = "${local.name}-ses-complaint-rate"
  alarm_description   = "SES account complaint rate reached ${var.ses_complaint_rate_threshold}% (1h average); SES restricts sending above this band"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.ses_complaint_rate_threshold
  treat_missing_data  = "notBreaching"

  namespace   = "AWS/SES"
  metric_name = "Reputation.ComplaintRate"
  period      = 3600
  statistic   = "Average"

  alarm_actions = [aws_sns_topic.ops_alerts[0].arn]
}
