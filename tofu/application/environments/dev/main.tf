
terraform {
  required_version = ">= 1.8.0"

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

locals {
  name_prefix  = "kernelworx"
  site_domain  = "${var.environment}.${var.domain}"
  api_domain   = "api.${var.environment}.${var.domain}"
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

  dynamodb_table_arns  = module.dynamodb.table_arns
  exports_bucket_arn   = module.s3.exports_bucket_arn
  lambda_function_arns = module.lambda.function_arns

  cloudfront_distribution_arn = module.cloudfront.distribution_arn

  ses_order_emails_enabled = true
  ses_order_identity_arn   = module.ses.identity_arn
  ses_order_template_arns  = module.ses.template_arns
}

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
  api_domain   = local.api_domain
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

  lambda_admin_execution_role_arn = module.iam.lambda_admin_execution_role_arn
  enable_lambda_triggers          = true
  pre_signup_lambda_arn           = module.lambda.trigger_function_arns["pre-signup"]
  post_auth_lambda_arn            = module.lambda.trigger_function_arns["post-auth"]
  post_confirmation_lambda_arn    = module.lambda.trigger_function_arns["post-auth"]
  pre_token_generation_lambda_arn = module.lambda.trigger_function_arns["pre-token-generation"]

  enable_webauthn            = true
  web_authn_relying_party_id = var.domain
}

module "lambda" {
  source = "../../modules/lambda"

  environment   = var.environment
  region_abbrev = var.region_abbrev
  name_prefix   = local.name_prefix
  lambda_admin_role_arn = module.iam.lambda_admin_execution_role_arn
  lambda_domain_role_arns = {
    "delete-campaign-orders" = module.iam.lambda_campaign_execution_role_arn
    "transfer-ownership"     = module.iam.lambda_profile_sharing_execution_role_arn
    "delete-profile-cascade" = module.iam.lambda_profile_sharing_execution_role_arn
    "request-qr-upload"              = module.iam.lambda_payment_execution_role_arn
    "confirm-qr-upload"              = module.iam.lambda_payment_execution_role_arn
    "generate-qr-code-presigned-url" = module.iam.lambda_payment_execution_role_arn
    "delete-qr-code"                 = module.iam.lambda_payment_execution_role_arn
    "list-catalogs-in-use" = module.iam.lambda_account_reporting_execution_role_arn
    "post-auth" = module.iam.lambda_post_auth_execution_role_arn
    "public-orders" = module.iam.lambda_public_orders_execution_role_arn
    "unit-operations"          = module.iam.lambda_unit_tenant_execution_role_arn
    "unit-campaign-operations" = module.iam.lambda_unit_campaign_execution_role_arn
    "inventory-operations"     = module.iam.lambda_inventory_execution_role_arn
    "show-and-sell-operations" = module.iam.lambda_show_and_sell_execution_role_arn
    "participant-data"         = module.iam.lambda_participant_data_execution_role_arn
  }
  exports_bucket_name = module.s3.exports_bucket_name

  table_names = {
    accounts               = module.dynamodb.accounts_table_name
    catalogs               = module.dynamodb.catalogs_table_name
    profiles               = module.dynamodb.profiles_table_name
    campaigns              = module.dynamodb.campaigns_table_name
    orders                 = module.dynamodb.orders_table_name
    shares                 = module.dynamodb.shares_table_name
    invites                = module.dynamodb.invites_table_name
    shared_campaigns       = module.dynamodb.shared_campaigns_table_name
    public_order_throttles = module.dynamodb.public_order_throttles_table_name
    units                  = module.dynamodb.units_table_name
    unit_campaigns         = module.dynamodb.unit_campaigns_table_name
    inventory              = module.dynamodb.inventory_table_name
    order_fulfillments     = module.dynamodb.order_fulfillments_table_name
    show_and_sells         = module.dynamodb.show_and_sells_table_name
  }

  user_pool_id = module.cognito.user_pool_id

  ses_order_from_address         = module.ses.from_address
  ses_order_template_name        = module.ses.order_template_name
  ses_order_seller_template_name = module.ses.order_seller_template_name
  public_site_url                = "https://${local.site_domain}"
}

module "appsync" {
  source = "../../modules/appsync"

  environment              = var.environment
  region_abbrev            = var.region_abbrev
  name_prefix              = local.name_prefix
  api_domain               = local.api_domain
  api_certificate_arn      = module.certificates.api_certificate_arn
  certificate_validation   = aws_acm_certificate_validation.api
  appsync_service_role_arn = module.iam.appsync_service_role_arn
  user_pool_id             = module.cognito.user_pool_id
  aws_region               = var.aws_region

  dynamodb_table_names = module.dynamodb.table_names
  lambda_function_arns = module.lambda.function_arns
}

module "alarms" {
  source = "../../modules/alarms"

  name_prefix                     = local.name_prefix
  environment                     = var.environment
  appsync_api_id                  = module.appsync.api_id
  unit_operations_log_group_name  = module.lambda.function_log_group_names["unit-operations"]
  alert_email                     = var.alert_email
  api_key_expiry                  = module.appsync.api_key_expires
  ses_reputation_enabled          = false
  api_key_expiry_reminder_enabled = false
}

module "cloudfront" {
  source = "../../modules/cloudfront"

  site_domain                   = local.site_domain
  site_certificate_arn          = module.certificates.site_certificate_arn
  certificate_validation        = aws_acm_certificate_validation.site
  static_bucket_id              = module.s3.static_bucket_id
  static_bucket_arn             = module.s3.static_bucket_arn
  static_bucket_regional_domain = module.s3.static_bucket_regional_domain

  web_acl_id = module.waf.web_acl_arn

  api_origin_domain  = replace(replace(module.appsync.api_url, "https://", ""), "/graphql", "")
  auth_origin_domain = local.login_domain
}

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
  api_validation_records    = module.certificates.api_validation_records
  login_validation_records  = module.certificates.login_validation_records
  site_validation_records   = module.certificates.site_validation_records
}

resource "aws_acm_certificate_validation" "api" {
  certificate_arn         = module.certificates.api_certificate_arn
  validation_record_fqdns = [for rec in module.route53.cert_validation_records : rec.fqdn if can(regex("api\\.", rec.name))]
}

resource "aws_acm_certificate_validation" "login" {
  certificate_arn         = module.certificates.login_certificate_arn
  validation_record_fqdns = [for rec in module.route53.cert_validation_records : rec.fqdn if can(regex("login\\.", rec.name))]
}

resource "aws_acm_certificate_validation" "site" {
  certificate_arn         = module.certificates.site_certificate_arn
  validation_record_fqdns = [for rec in module.route53.cert_validation_records : rec.fqdn if !can(regex("(api|login)\\.", rec.name))]
}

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

output "appsync_api_url" {
  description = "GraphQL API URL for the AppSync API"
  value       = module.appsync.api_url
}

output "appsync_api_key" {
  description = "AppSync API key for the public-orders (@aws_api_key) fields"
  value       = module.appsync.api_key
}

output "appsync_api_key_expires" {
  description = "RFC3339 expiry of the public-orders AppSync API key (renewal runbook: docs/PUBLIC_API_KEY_RUNBOOK.md)"
  value       = module.appsync.api_key_expires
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

output "site_url" {
  description = "Public URL of the application site"
  value       = "https://${local.site_domain}"
}

output "ses_from_address" {
  description = "Sending address of the public-orders confirmation mailer (dev SES identity)"
  value       = module.ses.from_address
}
