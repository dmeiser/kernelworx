
variable "zone_domain" {
  description = "DNS zone domain to look up (e.g., kernelworx.app for prod, dev.kernelworx.app for dev)"
  type        = string
}

variable "cloudfront_domain_name" {
  description = "CloudFront distribution domain name for static site"
  type        = string
}

variable "cognito_cloudfront_domain" {
  description = "CloudFront domain backing the Cognito custom domain"
  type        = string
}

variable "api_validation_records" {
  description = "Validation records for API certificate"
  type = list(object({
    name   = string
    record = string
    type   = string
  }))
}

variable "login_validation_records" {
  description = "Validation records for login certificate"
  type = list(object({
    name   = string
    record = string
    type   = string
  }))
}

variable "site_validation_records" {
  description = "Validation records for site certificate"
  type = list(object({
    name   = string
    record = string
    type   = string
  }))
}

locals {
  zone_name = "${var.zone_domain}."

  site_record_name  = ""
  login_record_name = "login"
}

data "aws_route53_zone" "main" {
  name         = local.zone_name
  private_zone = false
}

resource "aws_route53_record" "site" {
  zone_id = data.aws_route53_zone.main.zone_id
  name    = local.site_record_name
  type    = "A"

  allow_overwrite = true

  alias {
    name                   = var.cloudfront_domain_name
    zone_id                = "Z2FDTNDATAQYW2"
    evaluate_target_health = false
  }
}

# Required for CloudFront Cognito origin SNI/Host; do not remove (ADR-0004).
resource "aws_route53_record" "login" {
  zone_id         = data.aws_route53_zone.main.zone_id
  name            = local.login_record_name
  type            = "A"
  allow_overwrite = true

  alias {
    name                   = var.cognito_cloudfront_domain
    zone_id                = "Z2FDTNDATAQYW2"
    evaluate_target_health = false
  }
}

locals {
  validation_records = merge(
    { for rec in var.api_validation_records : "${rec.name}_${rec.type}" => rec },
    { for rec in var.login_validation_records : "${rec.name}_${rec.type}" => rec },
    { for rec in var.site_validation_records : "${rec.name}_${rec.type}" => rec },
  )
}

resource "aws_route53_record" "cert_validation" {
  for_each = local.validation_records

  allow_overwrite = true

  zone_id = data.aws_route53_zone.main.zone_id
  name    = each.value.name
  type    = each.value.type
  ttl     = 300
  records = [each.value.record]
}

output "zone_id" {
  description = "Route53 hosted zone ID"
  value       = data.aws_route53_zone.main.zone_id
}

output "zone_name_servers" {
  description = "Nameservers for the zone"
  value       = data.aws_route53_zone.main.name_servers
}

output "login_fqdn" {
  description = "Fully qualified domain name for login"
  value       = aws_route53_record.login.fqdn
}

output "site_fqdn" {
  description = "Fully qualified domain name for site apex"
  value       = aws_route53_record.site.fqdn
}
output "cert_validation_records" {
  description = "Certificate validation Route53 records"
  value       = [for rec in aws_route53_record.cert_validation : rec]
}
