# Alarms module outputs

output "ops_alert_topic_arn" {
  description = "ARN of the ops alert SNS topic every alarm in this environment notifies"
  value       = var.create ? aws_sns_topic.ops_alerts[0].arn : ""
}

output "apigw_4xx_alarm_arn" {
  description = "ARN of the API Gateway 4xx alarm"
  value       = var.create ? aws_cloudwatch_metric_alarm.apigw_4xx[0].arn : ""
}

output "log_signal_alarm_arns" {
  description = "Map of log-signal metric alarm ARNs keyed by alarm label"
  value = var.create ? {
    public_token_mismatch      = aws_cloudwatch_metric_alarm.public_token_mismatch[0].arn
    public_cap_rejected        = aws_cloudwatch_metric_alarm.public_cap_rejected[0].arn
    invite_redemption_throttle = aws_cloudwatch_metric_alarm.invite_redemption_throttle[0].arn
  } : {}
}

output "ses_reputation_alarm_arns" {
  description = "ARNs of the SES reputation alarms (empty outside prod)"
  value = var.create && var.ses_reputation_enabled ? [
    aws_cloudwatch_metric_alarm.ses_bounce_rate[0].arn,
    aws_cloudwatch_metric_alarm.ses_complaint_rate[0].arn,
  ] : []
}
