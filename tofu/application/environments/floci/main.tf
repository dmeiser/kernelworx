# Local Floci emulation root. Uses local backend and localhost:4566 endpoints only.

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
  access_key = "test"
  secret_key = "test"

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

  # Lambda containers share the host network namespace with Floci (§8.1), so they
  # reach the emulator on 127.0.0.1 rather than the provider's localhost alias.
  floci_runtime_endpoint = "http://127.0.0.1:4566"
  lambda_endpoint_overrides = {
    DYNAMODB_ENDPOINT = local.floci_runtime_endpoint
    S3_ENDPOINT       = local.floci_runtime_endpoint
    COGNITO_ENDPOINT  = local.floci_runtime_endpoint
    SES_ENDPOINT      = local.floci_runtime_endpoint
    AWS_ENDPOINT_URL  = local.floci_runtime_endpoint
  }

  cognito_callback_urls = [
    "http://localhost:4173",
    "http://localhost:4173/",
    "http://localhost:4173/callback",
    "http://127.0.0.1:4173",
    "http://127.0.0.1:4173/",
  ]

  cognito_logout_urls = [
    "http://localhost:4173",
    "http://localhost:4173/",
    "http://127.0.0.1:4173",
    "http://127.0.0.1:4173/",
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
  extra_cors_origins = ["http://localhost:4173", "http://127.0.0.1:4173"]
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
  }

  exports_bucket_name = module.s3.exports_bucket_name

  table_names = {
    accounts         = module.dynamodb.accounts_table_name
    catalogs         = module.dynamodb.catalogs_table_name
    profiles         = module.dynamodb.profiles_table_name
    campaigns        = module.dynamodb.campaigns_table_name
    orders           = module.dynamodb.orders_table_name
    shares           = module.dynamodb.shares_table_name
    invites          = module.dynamodb.invites_table_name
    shared_campaigns = module.dynamodb.shared_campaigns_table_name
  }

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

# Minimal least-privilege execution role for the Phase 0 REST proxy probe.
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

data "archive_file" "floci_probe" {
  type        = "zip"
  source_dir  = "${path.module}/../../../../src"
  output_path = "${path.module}/.build/floci_probe.zip"
  excludes    = ["**/__pycache__", "**/*.pyc", "**/*.pyo"]
}

resource "aws_lambda_function" "floci_probe" {
  function_name    = "${local.name_prefix}-floci-probe-${var.region_abbrev}-${var.environment}"
  role             = aws_iam_role.floci_probe.arn
  handler          = "handlers.floci_probe.lambda_handler"
  runtime          = "python3.14"
  architectures    = ["arm64"]
  timeout          = 15
  memory_size      = 256
  filename         = data.archive_file.floci_probe.output_path
  source_code_hash = data.archive_file.floci_probe.output_base64sha256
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
      lambda_invoke_arn    = aws_lambda_function.floci_probe.invoke_arn
      lambda_function_name = aws_lambda_function.floci_probe.function_name
    }
    v1_health = {
      tier                 = "v1"
      prefix               = "health"
      lambda_invoke_arn    = aws_lambda_function.floci_probe.invoke_arn
      lambda_function_name = aws_lambda_function.floci_probe.function_name
    }
  }
}
