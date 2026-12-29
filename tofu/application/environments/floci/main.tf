terraform {
  required_version = ">= 1.8.0"

  backend "local" {}

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.56"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.0"
    }
  }
}

provider "aws" {
  region     = var.aws_region
  access_key = var.floci_access_key
  secret_key = var.floci_secret_key

  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_requesting_account_id  = true
  s3_use_path_style           = true

  endpoints {
    apigateway = "http://localhost:4566"
    lambda     = "http://localhost:4566"
    dynamodb   = "http://localhost:4566"
    s3         = "http://localhost:4566"
    iam        = "http://localhost:4566"
    cognitoidp = "http://localhost:4566"
    ses        = "http://localhost:4566"
    logs       = "http://localhost:4566"
    sts        = "http://localhost:4566"
  }
}

locals {
  name_prefix = "kernelworx"

  # Floci resolves localhost inside its Lambda containers; never point this at 127.0.0.1.
  floci_runtime_endpoint = "http://localhost:4566"
  lambda_endpoint_overrides = {
    DYNAMODB_ENDPOINT        = local.floci_runtime_endpoint
    S3_ENDPOINT              = local.floci_runtime_endpoint
    COGNITO_ENDPOINT         = local.floci_runtime_endpoint
    SES_ENDPOINT             = local.floci_runtime_endpoint
    AWS_ENDPOINT_URL         = local.floci_runtime_endpoint
    KW_VISUAL_REFERENCE_TIME = "2026-10-15T14:00:00Z"
  }

  cognito_callback_urls = [
    "http://localhost:4173",
    "http://localhost:4173/",
    "http://localhost:4173/callback",
  ]

  cognito_logout_urls = [
    "http://localhost:4173",
    "http://localhost:4173/",
  ]
}

module "dynamodb" {
  source = "../../modules/dynamodb"

  environment                   = var.environment
  region_abbrev                 = var.region_abbrev
  name_prefix                   = local.name_prefix
  enable_point_in_time_recovery = false
  prevent_destroy               = false
  enable_deletion_protection    = false
}

module "s3" {
  source = "../../modules/s3"

  environment        = var.environment
  region_abbrev      = var.region_abbrev
  name_prefix        = local.name_prefix
  site_domain        = "localhost"
  extra_cors_origins = ["http://localhost:4173"]
  prevent_destroy    = false
  force_destroy      = true
}

module "iam" {
  source = "../../modules/iam"

  environment                 = var.environment
  region_abbrev               = var.region_abbrev
  name_prefix                 = local.name_prefix
  dynamodb_table_arns         = module.dynamodb.table_arns
  exports_bucket_arn          = module.s3.exports_bucket_arn
  lambda_function_arns        = module.lambda.function_arns
  cloudfront_distribution_arn = null
  prevent_destroy             = false
}

module "lambda" {
  source = "../../modules/lambda"

  environment   = var.environment
  region_abbrev = var.region_abbrev
  name_prefix   = local.name_prefix

  lambda_admin_role_arn = module.iam.lambda_admin_execution_role_arn
  lambda_domain_role_arns = {
    "delete-campaign-orders"         = module.iam.lambda_campaign_execution_role_arn
    "unit-reporting"                 = module.iam.lambda_campaign_execution_role_arn
    "transfer-ownership"             = module.iam.lambda_profile_sharing_execution_role_arn
    "delete-profile-cascade"         = module.iam.lambda_profile_sharing_execution_role_arn
    "request-qr-upload"              = module.iam.lambda_payment_execution_role_arn
    "confirm-qr-upload"              = module.iam.lambda_payment_execution_role_arn
    "generate-qr-code-presigned-url" = module.iam.lambda_payment_execution_role_arn
    "delete-qr-code"                 = module.iam.lambda_payment_execution_role_arn
    "list-catalogs-in-use"           = module.iam.lambda_account_reporting_execution_role_arn
    "post-auth"                      = module.iam.lambda_post_auth_execution_role_arn
    "public-orders"                  = module.iam.lambda_public_orders_execution_role_arn
    "account-operations"             = module.iam.lambda_account_reporting_execution_role_arn
    "catalog-operations"             = module.iam.lambda_account_reporting_execution_role_arn
    "payment-operations"             = module.iam.lambda_payment_execution_role_arn
    "profile-sharing-operations"     = module.iam.lambda_profile_sharing_execution_role_arn
    "campaign-order-operations"      = module.iam.lambda_campaign_execution_role_arn
    "unit-operations"                = module.iam.lambda_unit_ops_execution_role_arn
    "inventory-operations"           = module.iam.lambda_inventory_ops_execution_role_arn
    "show-and-sell-operations"       = module.iam.lambda_show_sell_ops_execution_role_arn
  }

  exports_bucket_name = module.s3.exports_bucket_name
  table_names         = module.dynamodb.table_names

  user_pool_id     = module.cognito.user_pool_id
  extra_common_env = local.lambda_endpoint_overrides
}

module "cognito" {
  source = "../../modules/cognito"

  environment                     = var.environment
  region_abbrev                   = var.region_abbrev
  name_prefix                     = local.name_prefix
  aws_region                      = var.aws_region
  login_domain                    = null
  login_certificate_arn           = null
  sms_role_arn                    = module.iam.cognito_sms_role_arn
  lambda_admin_execution_role_arn = module.iam.lambda_admin_execution_role_arn
  enable_google_idp               = false
  callback_urls                   = local.cognito_callback_urls
  logout_urls                     = local.cognito_logout_urls
  prevent_destroy                 = false
  aws_cli_endpoint_url            = "http://localhost:4566"

  enable_lambda_triggers          = true
  pre_signup_lambda_arn           = module.lambda.trigger_function_arns["pre-signup"]
  post_auth_lambda_arn            = module.lambda.trigger_function_arns["post-auth"]
  post_confirmation_lambda_arn    = module.lambda.trigger_function_arns["post-auth"]
  pre_token_generation_lambda_arn = module.lambda.trigger_function_arns["pre-token-generation"]

  enable_webauthn = false
}

data "aws_iam_policy_document" "floci_probe_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "floci_probe" {
  name               = "${local.name_prefix}-floci-probe-exec-${var.region_abbrev}-${var.environment}"
  assume_role_policy = data.aws_iam_policy_document.floci_probe_assume_role.json
}

data "aws_iam_policy_document" "floci_probe" {
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:GetItem"]
    resources = [module.dynamodb.table_arns["accounts"]]
  }

  statement {
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [module.s3.exports_bucket_arn]
  }

  statement {
    effect = "Allow"
    actions = [
      "logs:CreateLogGroup",
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "floci_probe" {
  name   = "floci-probe-access"
  role   = aws_iam_role.floci_probe.id
  policy = data.aws_iam_policy_document.floci_probe.json
}

resource "aws_lambda_function" "floci_probe" {
  function_name    = "${local.name_prefix}-floci-probe-${var.region_abbrev}-${var.environment}"
  role             = aws_iam_role.floci_probe.arn
  handler          = "handlers.floci_probe.lambda_handler"
  runtime          = module.lambda.python_runtime
  architectures    = ["arm64"]
  timeout          = 15
  memory_size      = 256
  filename         = module.lambda.payload_archive_path
  source_code_hash = module.lambda.payload_source_code_hash
  layers           = [module.lambda.layer_arn]

  environment {
    variables = merge(
      {
        ACCOUNTS_TABLE_NAME = module.dynamodb.accounts_table_name
        EXPORTS_BUCKET      = module.s3.exports_bucket_name
      },
      local.lambda_endpoint_overrides,
    )
  }
}

module "apigateway" {
  source = "../../modules/apigateway"

  name_prefix           = local.name_prefix
  environment           = var.environment
  region_abbrev         = var.region_abbrev
  stage_name            = "v1"
  cognito_user_pool_arn = module.cognito.user_pool_arn

  domain_routes = {
    public_health = {
      tier                 = "public"
      prefix               = "health"
      lambda_key           = "floci-probe"
      lambda_invoke_arn    = aws_lambda_function.floci_probe.invoke_arn
      lambda_function_name = aws_lambda_function.floci_probe.function_name
    }
    v1_health = {
      tier                 = "v1"
      prefix               = "health"
      lambda_key           = "floci-probe"
      lambda_invoke_arn    = aws_lambda_function.floci_probe.invoke_arn
      lambda_function_name = aws_lambda_function.floci_probe.function_name
    }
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
