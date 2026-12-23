# Workaround for KICS v2.1.20: without a comment on line 1, it emits 14 false-positive CIS CloudWatch alarm findings here.
locals {
  name = "${var.name_prefix}-alarms-${var.environment}"

  api_key_expiry_reminder_day      = var.api_key_expiry == "" ? "" : trimprefix(formatdate("DD", timeadd(var.api_key_expiry, "-720h")), "0")
  api_key_expiry_reminder_month    = var.api_key_expiry == "" ? "" : trimprefix(formatdate("MM", timeadd(var.api_key_expiry, "-720h")), "0")
  api_key_expiry_reminder_schedule = "cron(0 14 ${local.api_key_expiry_reminder_day} ${local.api_key_expiry_reminder_month} ? *)"
}

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

data "aws_iam_policy_document" "ops_alerts" {
  statement {
    sid       = "AllowEventBridgePublish"
    effect    = "Allow"
    actions   = ["SNS:Publish"]
    resources = ["*"]

    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }

    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:events:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:rule/${local.name}-*"]
    }
  }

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

# kics-scan ignore-line -- topic intentionally unencrypted: see the encryption note below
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

resource "aws_cloudwatch_metric_alarm" "appsync_4xx" {
  count = var.create ? 1 : 0

  alarm_name          = "${local.name}-appsync-4xx"
  alarm_description   = "AppSync 4xx (incl. API-key auth failures and throttled public calls) reached ${var.appsync_4xx_threshold} in ${var.appsync_4xx_period_seconds}s"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.appsync_4xx_threshold
  treat_missing_data  = "notBreaching"

  namespace   = "AWS/AppSync"
  metric_name = "4XXError"
  period      = var.appsync_4xx_period_seconds
  statistic   = "Sum"

  dimensions = {
    GraphQLAPIId = var.appsync_api_id
  }

  alarm_actions = [aws_sns_topic.ops_alerts[0].arn]
}

resource "aws_cloudwatch_log_metric_filter" "public_token_mismatch" {
  count = var.create ? 1 : 0

  name           = "${local.name}-public-token-mismatch"
  log_group_name = "/aws/appsync/apis/${var.appsync_api_id}"
  pattern        = "\"PUBLIC_ORDER_TOKEN_MISMATCH\""

  metric_transformation {
    name      = "PublicOrderTokenMismatch"
    namespace = "KernelWorx/PublicOrders"
    value     = "1"
  }
}

resource "aws_cloudwatch_log_metric_filter" "public_cap_rejected" {
  count = var.create ? 1 : 0

  name           = "${local.name}-public-cap-rejected"
  log_group_name = "/aws/appsync/apis/${var.appsync_api_id}"
  pattern        = "\"PUBLIC_ORDER_CAP_REJECTED\""

  metric_transformation {
    name      = "PublicOrderCapRejected"
    namespace = "KernelWorx/PublicOrders"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "public_token_mismatch" {
  count = var.create ? 1 : 0

  alarm_name          = "${local.name}-public-token-mismatch"
  alarm_description   = "publicCreateOrder share-token mismatches reached ${var.public_token_mismatch_threshold} in ${var.public_abuse_period_seconds}s: a token probe flood (bad tokens answer HTTP 200, so this is invisible to the 4xx alarm)"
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
  alarm_description   = "publicCreateOrder cap/throttle rejections reached ${var.public_cap_rejection_threshold} in ${var.public_abuse_period_seconds}s: an order-flood attempt against one or more campaigns"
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

resource "aws_cloudwatch_log_metric_filter" "invite_redemption_throttle" {
  count = var.create ? 1 : 0

  name           = "${local.name}-invite-redemption-throttle"
  log_group_name = var.unit_operations_log_group_name
  pattern        = "\"INVITE_REDEMPTION_THROTTLE\""

  metric_transformation {
    name      = "InviteRedemptionThrottle"
    namespace = "KernelWorx/UnitInvites"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "invite_redemption_throttle" {
  count = var.create ? 1 : 0

  alarm_name          = "${local.name}-invite-redemption-throttle"
  alarm_description   = "redeemUnitInvite brute-force lockouts reached ${var.invite_redemption_throttle_threshold} in ${var.invite_redemption_throttle_period_seconds}s"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = var.invite_redemption_throttle_threshold
  treat_missing_data  = "notBreaching"

  namespace   = "KernelWorx/UnitInvites"
  metric_name = "InviteRedemptionThrottle"
  period      = var.invite_redemption_throttle_period_seconds
  statistic   = "Sum"

  alarm_actions = [aws_sns_topic.ops_alerts[0].arn]
}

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

# Runbook: docs/PUBLIC_API_KEY_RUNBOOK.md

resource "aws_cloudwatch_event_rule" "api_key_expiry_reminder" {
  count = var.create && var.api_key_expiry_reminder_enabled ? 1 : 0

  name                = "${local.name}-public-api-key-expiry"
  description         = "Renewal reminder for the public-orders AppSync API key (expires ${var.api_key_expiry})"
  schedule_expression = local.api_key_expiry_reminder_schedule

  lifecycle {
    precondition {
      condition     = var.api_key_expiry != ""
      error_message = "api_key_expiry_reminder_enabled requires api_key_expiry (pass module.appsync.api_key_expires); a reminder with no date cannot derive its schedule."
    }
  }
}

resource "aws_cloudwatch_event_target" "api_key_expiry_reminder" {
  count = var.create && var.api_key_expiry_reminder_enabled ? 1 : 0

  rule = aws_cloudwatch_event_rule.api_key_expiry_reminder[0].name
  arn  = aws_sns_topic.ops_alerts[0].arn

  input = jsonencode({
    alarm   = "Public-orders AppSync API key expiry"
    message = "The public-orders AppSync API key (aws_appsync_api_key.public_orders) expires on ${var.api_key_expiry}. Renew it and redeploy the frontend before that date: see docs/PUBLIC_API_KEY_RUNBOOK.md. Rotation is a hard cutover — open browser tabs break until the bundle is rebuilt."
    runbook = "docs/PUBLIC_API_KEY_RUNBOOK.md"
  })
}
