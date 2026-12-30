# Alarms module variables

variable "name_prefix" {
  description = "Prefix for resource names"
  type        = string
}

variable "environment" {
  description = "Deployment environment (dev, prod)"
  type        = string
}

variable "create" {
  description = "Whether to create any alarm resources (false = opt out; ephemeral environments do not instantiate this module at all)"
  type        = bool
  default     = true
}

variable "api_gateway_name" {
  description = "Name of the API Gateway REST API whose 4XXError metric the API alarm watches"
  type        = string
}

variable "api_gateway_stage" {
  description = "Stage name of the API Gateway deployment watched by the 4XXError alarm"
  type        = string
}

variable "public_orders_log_group_name" {
  description = "CloudWatch log group name of the public-orders Lambda for public order metric filters"
  type        = string
}

variable "unit_operations_log_group_name" {
  description = "CloudWatch log group name of the unit-operations Lambda for the invite redemption throttle metric filter"
  type        = string
}

variable "alert_email" {
  description = "Ops address that receives alarm notifications (the same address the bootstrap cost budgets notify). The SNS email subscription must be confirmed once, out of band, before any notification is delivered."
  type        = string
}

variable "apigw_4xx_threshold" {
  description = "Alarm when the sum of API Gateway 4XXError over apigw_4xx_period_seconds reaches this count."
  type        = number
  default     = 100
}

variable "apigw_4xx_period_seconds" {
  description = "Aggregation window for the API Gateway 4XXError alarm"
  type        = number
  default     = 300
}

variable "apigw_5xx_threshold" {
  description = "Alarm when the sum of API Gateway 5XXError over apigw_5xx_period_seconds reaches this count."
  type        = number
  default     = 5
}

variable "apigw_5xx_period_seconds" {
  description = "Aggregation window for the API Gateway 5XXError alarm"
  type        = number
  default     = 300
}

variable "public_abuse_period_seconds" {
  description = "Aggregation window shared by the public-abuse metric-filter alarms (token mismatch and cap rejection)"
  type        = number
  default     = 300
}

variable "public_token_mismatch_threshold" {
  description = "Alarm when public order share-token mismatches reach this count in public_abuse_period_seconds."
  type        = number
  default     = 20
}

variable "public_cap_rejection_threshold" {
  description = "Alarm when public order cap rejections reach this count in public_abuse_period_seconds."
  type        = number
  default     = 10
}

variable "invite_redemption_throttle_threshold" {
  description = "Alarm when invite redemption throttles reach this count in invite_redemption_period_seconds."
  type        = number
  default     = 10
}

variable "invite_redemption_period_seconds" {
  description = "Aggregation window for the invite redemption throttle alarm"
  type        = number
  default     = 300
}

variable "ses_reputation_enabled" {
  description = "Whether to create the SES reputation alarms. Prod only: SES reputation and suppression are account-level, and the account whose sending reputation matters for real buyers is the prod account."
  type        = bool
  default     = false
}

variable "ses_bounce_rate_threshold" {
  description = "Alarm when the average SES hard-bounce rate (percent) over one hour reaches this. 5% is the account-level threshold above which SES begins to restrict sending."
  type        = number
  default     = 5.0
}

variable "ses_complaint_rate_threshold" {
  description = "Alarm when the average SES complaint rate (percent) over one hour reaches this. 0.1% is the account-level threshold above which SES begins to restrict sending."
  type        = number
  default     = 0.1
}
