# OpenTofu Ephemeral Environment Configuration
# Disposable per-PR / per-run stack for integration and E2E tests.
# Skips custom domains, ACM certificates, CloudFront, and Route53.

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
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
    # key is supplied via tofu init -backend-config="key=application/ephemeral/<run-id>/terraform.tfstate"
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
  description = "Run identifier used to namespace all resources (e.g. pr-123)"
}

variable "region_abbrev" {
  type        = string
  default     = "ue1"
  description = "Abbreviated region for resource naming"
}

# Local computed values
locals {
  name_prefix = "kernelworx"

  cognito_callback_urls = [
    "http://localhost:4173",
    "http://localhost:4173/",
    "http://localhost:4173/callback",
    "http://localhost:5173",
    "http://localhost:5173/",
    "http://localhost:5173/callback",
  ]

  cognito_logout_urls = [
    "http://localhost:4173",
    "http://localhost:4173/",
    "http://localhost:5173",
    "http://localhost:5173/",
  ]
}

# Module instantiations
module "dynamodb" {
  source = "../../modules/dynamodb"

  environment                = var.environment
  region_abbrev              = var.region_abbrev
  name_prefix                = local.name_prefix
  prevent_destroy            = false
  enable_deletion_protection = false
}

module "s3" {
  source = "../../modules/s3"

  environment        = var.environment
  region_abbrev      = var.region_abbrev
  name_prefix        = local.name_prefix
  site_domain        = "localhost"
  extra_cors_origins = ["http://localhost:4173", "http://localhost:5173"]
  prevent_destroy    = false
  force_destroy      = true
}

module "iam" {
  source = "../../modules/iam"

  environment   = var.environment
  region_abbrev = var.region_abbrev
  name_prefix   = local.name_prefix

  dynamodb_table_arns         = module.dynamodb.table_arns
  exports_bucket_arn          = module.s3.exports_bucket_arn
  cloudfront_distribution_arn = null
  prevent_destroy             = false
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
  exports_bucket_name = module.s3.exports_bucket_name

  table_names = module.dynamodb.table_names

  user_pool_id    = module.cognito.user_pool_id
  public_site_url = "http://localhost:4173"
}

module "cognito" {
  source = "../../modules/cognito"

  environment           = var.environment
  region_abbrev         = var.region_abbrev
  name_prefix           = local.name_prefix
  aws_region            = var.aws_region
  login_domain          = null
  login_certificate_arn = null
  sms_role_arn          = module.iam.cognito_sms_role_arn
  enable_google_idp     = false
  callback_urls         = local.cognito_callback_urls
  logout_urls           = local.cognito_logout_urls
  prevent_destroy       = false

  # #121: attach the Cognito admin policy to the isolated admin role. The
  # monolithic shared execution role was retired in #355, so there is no
  # fallback role to attach it to.
  lambda_admin_execution_role_arn = module.iam.lambda_admin_execution_role_arn

  # Cognito trigger Lambdas
  enable_lambda_triggers          = true
  pre_signup_lambda_arn           = module.lambda.trigger_function_arns["pre-signup"]
  post_auth_lambda_arn            = module.lambda.trigger_function_arns["post-auth"]
  post_confirmation_lambda_arn    = module.lambda.trigger_function_arns["post-auth"]
  pre_token_generation_lambda_arn = module.lambda.trigger_function_arns["pre-token-generation"]

  # WebAuthn / passkey sign-in against localhost
  enable_webauthn            = true
  web_authn_relying_party_id = "localhost"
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

# Ephemeral has no CloudFront distribution, so the edge WAF feature is nulled:
# zero WAF objects, zero cost, zero behavior change.
module "waf" {
  source = "../../modules/waf"

  name_prefix = local.name_prefix
  environment = var.environment
  create      = false
}

output "api_url" {
  description = "Invoke URL of the API Gateway REST API stage"
  value       = module.apigateway.invoke_url
}

output "exports_bucket_name" {
  description = "Name of the S3 bucket for generated reports and payment QR assets"
  value       = module.s3.exports_bucket_name
}

output "api_gateway_id" {
  description = "ID of the API Gateway REST API"
  value       = module.apigateway.rest_api_id
}

output "cognito_user_pool_id" {
  description = "ID of the ephemeral Cognito User Pool"
  value       = module.cognito.user_pool_id
}

output "cognito_client_id" {
  description = "Client ID for the ephemeral Cognito User Pool web application"
  value       = module.cognito.client_id
}

output "cognito_domain" {
  description = "Full Cognito prefix domain hostname (e.g. kernelworx-ue1-pr-123.auth.us-east-1.amazoncognito.com)"
  value       = "${module.cognito.domain}.auth.${var.aws_region}.amazoncognito.com"
}
