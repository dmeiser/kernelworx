# OpenTofu Dev Environment Configuration

terraform {
  required_version = ">= 1.8.0"

  # State encryption configuration
  encryption {
    key_provider "pbkdf2" "main" {
      passphrase = var.encryption_passphrase
    }

    method "aes_gcm" "main" {
      keys = key_provider.pbkdf2.main
    }

    state {
      method   = method.aes_gcm.main
      enforced = true
    }

    plan {
      method   = method.aes_gcm.main
      enforced = true
    }
  }

  backend "s3" {
    bucket       = "kernelworx-tofu-state-us-east-1-dev"
    key          = "application/dev/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.56"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.0"
    }
    http = {
      source  = "hashicorp/http"
      version = "~> 3.0"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Application = "kernelworx"
      Project     = "kernelworx"
      Environment = var.environment
      ManagedBy   = "opentofu"
    }
  }
}

# Variables
variable "encryption_passphrase" {
  type        = string
  sensitive   = true
  description = "Passphrase for state encryption (from TF_VAR_encryption_passphrase env var)"
}

variable "aws_region" {
  type        = string
  default     = "us-east-1"
  description = "AWS region"
}

variable "environment" {
  type        = string
  default     = "dev"
  description = "Environment name"
}

variable "region_abbrev" {
  type        = string
  default     = "ue1"
  description = "Abbreviated region for resource naming"
}

variable "domain" {
  type        = string
  default     = "kernelworx.app"
  description = "Base domain name"
}

variable "google_client_id" {
  type        = string
  sensitive   = true
  description = "Google OAuth client ID"
}

variable "google_client_secret" {
  type        = string
  sensitive   = true
  description = "Google OAuth client secret"
}

variable "github_token" {
  type        = string
  sensitive   = true
  default     = ""
  description = "Optional GitHub token for authenticating calls to api.github.com/meta"
}

variable "alert_email" {
  type        = string
  default     = "dave@repeatersolutions.com"
  description = "Ops address the CloudWatch alarms notify (same address the bootstrap cost budgets notify). The SNS email subscription needs a one-time confirmation."
}

variable "origin_verify_secret" {
  type        = string
  sensitive   = true
  description = "Shared secret CloudFront sends to the API Gateway origin in X-Origin-Verify"

  validation {
    condition     = var.origin_verify_secret == trimspace(var.origin_verify_secret) && can(regex("^[!-~]{32,}$", var.origin_verify_secret))
    error_message = "origin_verify_secret must be at least 32 printable non-whitespace ASCII characters with no leading or trailing whitespace."
  }
}

# Local computed values
locals {
  name_prefix  = "kernelworx"
  site_domain  = "${var.environment}.${var.domain}"
  login_domain = "login.${var.environment}.${var.domain}"
  zone_domain  = "${var.environment}.${var.domain}"

  cognito_callback_urls = [
    "https://${local.site_domain}",
    "https://${local.site_domain}/",
    "https://${local.site_domain}/callback",
    "http://localhost:5173",
    "http://localhost:5173/",
    "http://localhost:5173/callback",
    "https://local.dev.appworx.app:5173",
    "https://local.dev.appworx.app:5173/",
    "https://local.dev.appworx.app:5173/callback",
  ]

  cognito_logout_urls = [
    "https://${local.site_domain}",
    "https://${local.site_domain}/",
    "http://localhost:5173",
    "http://localhost:5173/",
    "https://local.dev.appworx.app:5173",
    "https://local.dev.appworx.app:5173/",
  ]
}

# Module instantiations
module "dynamodb" {
  source = "../../modules/dynamodb"

  environment   = var.environment
  region_abbrev = var.region_abbrev
  name_prefix   = local.name_prefix
}

module "s3" {
  source = "../../modules/s3"

  environment   = var.environment
  region_abbrev = var.region_abbrev
  name_prefix   = local.name_prefix
  site_domain   = local.site_domain
}

module "iam" {
  source = "../../modules/iam"

  environment   = var.environment
  region_abbrev = var.region_abbrev
  name_prefix   = local.name_prefix

  dynamodb_table_arns = module.dynamodb.table_arns
  exports_bucket_arn  = module.s3.exports_bucket_arn

  cloudfront_distribution_arn = module.cloudfront.distribution_arn

  # KW-PUBLIC-ORDERS-SES-1: the public-orders confirmation mailer sends from
  # the dev-owned subdomain identity. Prod and ephemeral pass nothing (the
  # static enabled flag defaults false = no SES grant; the arn itself is
  # apply-time-unknown on the creating apply, so counts key off the flag).
  ses_order_emails_enabled = true
  ses_order_identity_arn   = module.ses.identity_arn
  ses_order_template_arns  = module.ses.template_arns
}

# SES sending identity for application transactional mail (public-order
# confirmations, KW-PUBLIC-ORDERS-SES-1). The identity IS the dev zone itself
# (dev.kernelworx.app) and the sender is orders@dev.kernelworx.app; the apex
# kernelworx.app zone (prod account, live MX/SPF) is never touched. The three
# DKIM CNAME records are created in the dev zone only (additive — existing
# records are never read, modified, or deleted). The account stays in the SES
# sandbox (sending to verified recipients only) until the production access
# request lands as its named pre-launch gate.
module "ses" {
  source = "../../modules/ses"

  name_prefix    = local.name_prefix
  environment    = var.environment
  zone_domain    = local.zone_domain
  subject_prefix = "[DEV] "
}

module "certificates" {
  source = "../../modules/certificates"

  environment  = var.environment
  site_domain  = local.site_domain
  login_domain = local.login_domain
}

module "cognito" {
  source = "../../modules/cognito"

  environment                  = var.environment
  region_abbrev                = var.region_abbrev
  name_prefix                  = local.name_prefix
  aws_region                   = var.aws_region
  login_domain                 = local.login_domain
  google_client_id             = var.google_client_id
  google_client_secret         = var.google_client_secret
  login_certificate_arn        = module.certificates.login_certificate_arn
  login_certificate_validation = aws_acm_certificate_validation.login
  sms_role_arn                 = module.iam.cognito_sms_role_arn
  enable_google_idp            = true
  callback_urls                = local.cognito_callback_urls
  logout_urls                  = local.cognito_logout_urls

  # #121: attach the Cognito admin policy to the isolated admin role. The
  # monolithic shared execution role was retired in #355, so there is no
  # fallback role to attach it to.
  lambda_admin_execution_role_arn = module.iam.lambda_admin_execution_role_arn
  # Cognito trigger Lambdas (restored from CDK configuration)
  enable_lambda_triggers          = true
  pre_signup_lambda_arn           = module.lambda.trigger_function_arns["pre-signup"]
  post_auth_lambda_arn            = module.lambda.trigger_function_arns["post-auth"]
  post_confirmation_lambda_arn    = module.lambda.trigger_function_arns["post-auth"]
  pre_token_generation_lambda_arn = module.lambda.trigger_function_arns["pre-token-generation"]

  # WebAuthn / passkey sign-in
  enable_webauthn            = true
  web_authn_relying_party_id = var.domain
}

module "lambda" {
  source = "../../modules/lambda"

  environment   = var.environment
  region_abbrev = var.region_abbrev
  name_prefix   = local.name_prefix
  # #121: admin-operations, delete-account, and pre-signup use the isolated
  # admin role that carries the Cognito admin policy.
  lambda_admin_role_arn = module.iam.lambda_admin_execution_role_arn
  # #326 per-domain role split (completed by #355): every non-admin function
  # maps to a scoped domain role below. The monolithic shared role is retired,
  # so a function missing from this map fails the plan.
  lambda_domain_role_arns = {
    "post-auth"                  = module.iam.lambda_post_auth_execution_role_arn
    "public-orders"              = module.iam.lambda_public_orders_execution_role_arn
    "account-operations"         = module.iam.lambda_account_reporting_execution_role_arn
    "catalog-operations"         = module.iam.lambda_account_reporting_execution_role_arn
    "payment-operations"         = module.iam.lambda_payment_execution_role_arn
    "profile-sharing-operations" = module.iam.lambda_profile_sharing_execution_role_arn
    "campaign-order-operations"  = module.iam.lambda_campaign_execution_role_arn
    "unit-operations"            = module.iam.lambda_unit_ops_execution_role_arn
    "inventory-operations"       = module.iam.lambda_inventory_ops_execution_role_arn
    "show-and-sell-operations"   = module.iam.lambda_show_sell_ops_execution_role_arn
    "dataset-operations"         = module.iam.lambda_dataset_execution_role_arn
  }
  origin_verify_secret = var.origin_verify_secret
  exports_bucket_name  = module.s3.exports_bucket_name

  table_names = module.dynamodb.table_names

  user_pool_id = module.cognito.user_pool_id

  # KW-PUBLIC-ORDERS-SES-1: order-confirmation mailer env from the dev SES
  # module. Ephemeral and prod pass nothing, so the public-orders Lambda
  # carries no SES env vars and the mailer honestly reports
  # "not configured".
  ses_order_from_address         = module.ses.from_address
  ses_order_template_name        = module.ses.order_template_name
  ses_order_seller_template_name = module.ses.order_seller_template_name
  public_site_url                = "https://${local.site_domain}"
}

module "apigateway" {
  source = "../../modules/apigateway"

  name_prefix           = local.name_prefix
  environment           = var.environment
  region_abbrev         = var.region_abbrev
  stage_name            = "v1"
  cognito_user_pool_arn = module.cognito.user_pool_arn

  domain_routes = {
    public_offers = {
      tier                 = "public"
      prefix               = "offers"
      lambda_key           = "public-orders"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["public-orders"]
      lambda_function_name = module.lambda.function_names["public-orders"]
    }
    public_receipts = {
      tier                 = "public"
      prefix               = "receipts"
      lambda_key           = "public-orders"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["public-orders"]
      lambda_function_name = module.lambda.function_names["public-orders"]
    }
    v1_account = {
      tier                 = "v1"
      prefix               = "account"
      lambda_key           = "account-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["account-operations"]
      lambda_function_name = module.lambda.function_names["account-operations"]
    }
    v1_account_delete = {
      tier                 = "v1"
      prefix               = "account"
      sub_path             = "delete"
      lambda_key           = "delete-account"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["delete-account"]
      lambda_function_name = module.lambda.function_names["delete-account"]
    }
    v1_payments = {
      tier                 = "v1"
      prefix               = "payments"
      lambda_key           = "payment-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["payment-operations"]
      lambda_function_name = module.lambda.function_names["payment-operations"]
    }
    v1_profiles = {
      tier                 = "v1"
      prefix               = "profiles"
      lambda_key           = "profile-sharing-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["profile-sharing-operations"]
      lambda_function_name = module.lambda.function_names["profile-sharing-operations"]
    }
    v1_catalogs = {
      tier                 = "v1"
      prefix               = "catalogs"
      lambda_key           = "catalog-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["catalog-operations"]
      lambda_function_name = module.lambda.function_names["catalog-operations"]
    }
    v1_campaigns = {
      tier                 = "v1"
      prefix               = "campaigns"
      lambda_key           = "campaign-order-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["campaign-order-operations"]
      lambda_function_name = module.lambda.function_names["campaign-order-operations"]
    }
    v1_units = {
      tier                 = "v1"
      prefix               = "units"
      lambda_key           = "unit-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["unit-operations"]
      lambda_function_name = module.lambda.function_names["unit-operations"]
    }
    v1_inventory = {
      tier                 = "v1"
      prefix               = "inventory"
      lambda_key           = "inventory-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["inventory-operations"]
      lambda_function_name = module.lambda.function_names["inventory-operations"]
    }
    v1_show_and_sells = {
      tier                 = "v1"
      prefix               = "show-and-sells"
      lambda_key           = "show-and-sell-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["show-and-sell-operations"]
      lambda_function_name = module.lambda.function_names["show-and-sell-operations"]
    }
    v1_datasets = {
      tier                 = "v1"
      prefix               = "datasets"
      lambda_key           = "dataset-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["dataset-operations"]
      lambda_function_name = module.lambda.function_names["dataset-operations"]
    }
    ui_datasets = {
      tier                 = "ui"
      prefix               = "datasets"
      lambda_key           = "dataset-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["dataset-operations"]
      lambda_function_name = module.lambda.function_names["dataset-operations"]
    }
    v1_admin = {
      tier                 = "v1"
      prefix               = "admin"
      lambda_key           = "admin-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["admin-operations"]
      lambda_function_name = module.lambda.function_names["admin-operations"]
    }
    ui_account = {
      tier                 = "ui"
      prefix               = "account"
      lambda_key           = "account-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["account-operations"]
      lambda_function_name = module.lambda.function_names["account-operations"]
    }
    ui_account_delete = {
      tier                 = "ui"
      prefix               = "account"
      sub_path             = "delete"
      lambda_key           = "delete-account"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["delete-account"]
      lambda_function_name = module.lambda.function_names["delete-account"]
    }
    ui_payments = {
      tier                 = "ui"
      prefix               = "payments"
      lambda_key           = "payment-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["payment-operations"]
      lambda_function_name = module.lambda.function_names["payment-operations"]
    }
    ui_profiles = {
      tier                 = "ui"
      prefix               = "profiles"
      lambda_key           = "profile-sharing-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["profile-sharing-operations"]
      lambda_function_name = module.lambda.function_names["profile-sharing-operations"]
    }
    ui_catalogs = {
      tier                 = "ui"
      prefix               = "catalogs"
      lambda_key           = "catalog-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["catalog-operations"]
      lambda_function_name = module.lambda.function_names["catalog-operations"]
    }
    ui_campaigns = {
      tier                 = "ui"
      prefix               = "campaigns"
      lambda_key           = "campaign-order-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["campaign-order-operations"]
      lambda_function_name = module.lambda.function_names["campaign-order-operations"]
    }
    ui_units = {
      tier                 = "ui"
      prefix               = "units"
      lambda_key           = "unit-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["unit-operations"]
      lambda_function_name = module.lambda.function_names["unit-operations"]
    }
    ui_inventory = {
      tier                 = "ui"
      prefix               = "inventory"
      lambda_key           = "inventory-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["inventory-operations"]
      lambda_function_name = module.lambda.function_names["inventory-operations"]
    }
    ui_show_and_sells = {
      tier                 = "ui"
      prefix               = "show-and-sells"
      lambda_key           = "show-and-sell-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["show-and-sell-operations"]
      lambda_function_name = module.lambda.function_names["show-and-sell-operations"]
    }
    ui_admin = {
      tier                 = "ui"
      prefix               = "admin"
      lambda_key           = "admin-operations"
      lambda_invoke_arn    = module.lambda.function_invoke_arns["admin-operations"]
      lambda_function_name = module.lambda.function_names["admin-operations"]
    }
  }
}

module "alarms" {
  source = "../../modules/alarms"

  name_prefix                    = local.name_prefix
  environment                    = var.environment
  alert_email                    = var.alert_email
  api_gateway_name               = module.apigateway.rest_api_name
  api_gateway_stage              = module.apigateway.stage_name
  public_orders_log_group_name   = module.lambda.log_group_names["public-orders"]
  unit_operations_log_group_name = module.lambda.log_group_names["unit-operations"]
  ses_reputation_enabled         = false
}

module "cloudfront" {
  source = "../../modules/cloudfront"

  site_domain                   = local.site_domain
  site_certificate_arn          = module.certificates.site_certificate_arn
  certificate_validation        = aws_acm_certificate_validation.site
  static_bucket_id              = module.s3.static_bucket_id
  static_bucket_arn             = module.s3.static_bucket_arn
  static_bucket_regional_domain = module.s3.static_bucket_regional_domain

  # #165: one CLOUDFRONT-scope WAF on the distribution (the only WAF).
  web_acl_id = module.waf.web_acl_arn

  # Same-origin REST API and auth proxy through the distribution.
  api_origin_domain    = module.apigateway.origin_domain_name
  api_origin_path      = module.apigateway.origin_path
  origin_verify_secret = var.origin_verify_secret
  auth_origin_domain   = local.login_domain
}

# The only WAF in the design: CLOUDFRONT scope, attached to the site
# distribution. Rate rule blocks at 2000 req/300s per IP (GitHub Actions CI
# ranges skip only the rate rule via a deploy-time IP set); the AWS managed
# core rule set runs in Count until tuned.
module "waf" {
  source = "../../modules/waf"

  name_prefix  = local.name_prefix
  environment  = var.environment
  github_token = var.github_token
}

module "route53" {
  source = "../../modules/route53"

  zone_domain               = local.zone_domain
  cognito_cloudfront_domain = module.cognito.cloudfront_domain
  cloudfront_domain_name    = module.cloudfront.distribution_domain
  login_validation_records  = module.certificates.login_validation_records
  site_validation_records   = module.certificates.site_validation_records
}

resource "aws_acm_certificate_validation" "login" {
  certificate_arn         = module.certificates.login_certificate_arn
  validation_record_fqdns = [for rec in module.route53.cert_validation_records : rec.fqdn if can(regex("login\\.", rec.name))]
}

resource "aws_acm_certificate_validation" "site" {
  certificate_arn         = module.certificates.site_certificate_arn
  validation_record_fqdns = [for rec in module.route53.cert_validation_records : rec.fqdn if !can(regex("login\\.", rec.name))]
}

# Outputs
output "cognito_user_pool_id" {
  description = "ID of the Cognito User Pool for authentication"
  value       = module.cognito.user_pool_id
}

output "cognito_client_id" {
  description = "Client ID for the Cognito User Pool web application"
  value       = module.cognito.client_id
}

output "cognito_domain" {
  description = "Cognito custom domain for OAuth"
  value       = module.cognito.domain
}

output "api_url" {
  description = "Invoke URL of the API Gateway REST API stage"
  value       = module.apigateway.invoke_url
}

output "api_gateway_id" {
  description = "ID of the API Gateway REST API"
  value       = module.apigateway.rest_api_id
}

output "cloudfront_distribution_id" {
  description = "ID of the CloudFront distribution serving the site"
  value       = module.cloudfront.distribution_id
}

output "static_assets_bucket" {
  description = "Name of the S3 bucket for static assets"
  value       = module.s3.static_bucket_id
}

output "exports_bucket" {
  description = "Name of the S3 bucket for generated reports"
  value       = module.s3.exports_bucket_name
}

output "exports_bucket_name" {
  description = "Name of the S3 bucket for generated reports and payment QR assets"
  value       = module.s3.exports_bucket_name
}

output "table_names" {
  description = "Map of logical DynamoDB table names to deployed table names"
  value       = module.dynamodb.table_names
}

output "site_url" {
  description = "Public URL of the application site"
  value       = "https://${local.site_domain}"
}

output "ses_from_address" {
  description = "Sending address of the public-orders confirmation mailer (dev SES identity)"
  value       = module.ses.from_address
}
