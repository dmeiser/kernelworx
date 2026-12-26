
variable "name_prefix" {
  description = "Prefix for resource names"
  type        = string
}

variable "environment" {
  description = "Deployment environment (dev, prod)"
  type        = string
}

variable "create" {
  description = "Whether to create the SES resources (false = opt out; environments without SES do not instantiate this module at all)"
  type        = bool
  default     = true
}

variable "manage_dns" {
  description = "Whether to create the DKIM CNAME records in the environment's Route53 zone. Set false only when DNS is managed outside this stack; the identity and templates are still created."
  type        = bool
  default     = true
}

variable "zone_domain" {
  description = "The environment-owned Route53 zone that receives the DKIM records (dev: dev.kernelworx.app). Must NEVER be the apex kernelworx.app zone — that zone is prod-account and out of bounds for this module."
  type        = string
}

variable "subject_prefix" {
  description = "Prefix prepended to every template subject so a dev send can never be mistaken for a prod notice (spec §6). Dev passes \"[DEV] \"."
  type        = string
  default     = ""
}

locals {
  from_address = "orders@${var.zone_domain}"

  order_template_name        = "order-confirm-${var.environment}"
  order_seller_template_name = "order-confirm-seller-${var.environment}"
}

resource "aws_sesv2_email_identity" "orders" {
  count = var.create ? 1 : 0

  email_identity = var.zone_domain

  dkim_signing_attributes {
    next_signing_key_length = "RSA_2048_BIT"
  }

  tags = {
    Name = "orders-${var.environment}"
  }
}

data "aws_route53_zone" "mail" {
  count = var.create && var.manage_dns ? 1 : 0

  name         = "${var.zone_domain}."
  private_zone = false
}

resource "aws_route53_record" "dkim" {
  count = var.create && var.manage_dns ? 3 : 0

  zone_id = data.aws_route53_zone.mail[0].zone_id
  name    = "${aws_sesv2_email_identity.orders[0].dkim_signing_attributes[0].tokens[count.index]}._domainkey.${var.zone_domain}"
  type    = "CNAME"
  ttl     = 300
  records = ["${aws_sesv2_email_identity.orders[0].dkim_signing_attributes[0].tokens[count.index]}.dkim.amazonses.com"]
}

resource "aws_ses_template" "order_confirm" {
  count = var.create ? 1 : 0

  name    = local.order_template_name
  subject = "${var.subject_prefix}Your KernelWorx order confirmation"
  text    = file("${path.module}/templates/order_confirm.txt.tpl")
  html    = file("${path.module}/templates/order_confirm.html.tpl")
}

resource "aws_ses_template" "order_confirm_seller" {
  count = var.create ? 1 : 0

  name    = local.order_seller_template_name
  subject = "${var.subject_prefix}New public order for {{campaignName}}"
  text    = file("${path.module}/templates/order_confirm_seller.txt.tpl")
  html    = file("${path.module}/templates/order_confirm_seller.html.tpl")
}

output "identity_arn" {
  description = "ARN of the SES domain identity (for the IAM send grant)"
  value       = var.create ? aws_sesv2_email_identity.orders[0].arn : ""
}

output "template_arns" {
  description = "ARNs of the order-confirmation templates (for the IAM send grant)"
  value = var.create ? [
    "arn:${data.aws_partition.current.partition}:ses:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:template/${local.order_template_name}",
    "arn:${data.aws_partition.current.partition}:ses:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:template/${local.order_seller_template_name}",
  ] : []
}

output "from_address" {
  description = "Sending address the public-orders mailer uses"
  value       = local.from_address
}

output "order_template_name" {
  description = "Namespaced buyer confirmation template name"
  value       = local.order_template_name
}

output "order_seller_template_name" {
  description = "Namespaced seller notification template name"
  value       = local.order_seller_template_name
}

data "aws_caller_identity" "current" {}

data "aws_region" "current" {}

data "aws_partition" "current" {}
