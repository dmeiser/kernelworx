# Lambda Functions Module

variable "environment" {
  description = "Deployment environment (e.g., dev, prod)"
  type        = string
}

variable "region_abbrev" {
  description = "Short region code used in function naming (e.g., ue1)"
  type        = string
}

variable "name_prefix" {
  description = "Global name prefix for Lambda resources"
  type        = string
}

variable "lambda_admin_role_arn" {
  description = "IAM role ARN for the small set of handlers that perform Cognito admin/destructive actions (admin-operations, delete-account, pre-signup). When null, those functions must have entries in lambda_domain_role_arns like every other function. See issue #121."
  type        = string
  default     = null
}

# #326 IAM role split (completed by #355): map of Lambda function key (app or
# Cognito trigger) to a scoped per-domain execution role ARN. This is the
# reusable wiring mechanism for the per-domain roles created in the iam
# module — each chunk added its domain role as a new iam-module output plus
# entries here mapping its function keys to that ARN. The monolithic shared
# role was retired in #355, so EVERY non-admin function must have an entry;
# the resolution locals below index this map directly and a missing entry
# fails the plan loudly instead of silently falling back to a broad role.
# The admin role (when set) still takes precedence for admin handlers.
variable "lambda_domain_role_arns" {
  description = "Map of Lambda function key (app or trigger) to a scoped per-domain Lambda execution role ARN (#326 IAM role split). Every non-admin function must have an entry; the admin role still wins for admin handlers."
  type        = map(string)
  default     = {}
}

variable "exports_bucket_name" {
  description = "Name of the S3 bucket used for report exports"
  type        = string
}

variable "table_names" {
  description = "Map of DynamoDB table names used by the Lambdas"
  type        = map(string)
}

variable "user_pool_id" {
  description = "Cognito User Pool ID passed to relevant Lambdas"
  type        = string
}

# SES order-confirmation mailer env (KW-PUBLIC-ORDERS-SES-1). All four values
# come from the SES module; they are empty on every environment without one
# (ephemeral, and prod until its SES slice lands), so the public-orders Lambda
# carries NO SES env vars there and the handler's "no SES env vars -> no
# client, honestly not configured" branch is exactly the ephemeral shape.
variable "ses_order_from_address" {
  description = "Sending address for the public-orders confirmation mailer (empty = SES not configured)"
  type        = string
  default     = ""
}

variable "ses_order_template_name" {
  description = "Namespaced buyer confirmation template (empty = SES not configured)"
  type        = string
  default     = ""
}

variable "ses_order_seller_template_name" {
  description = "Namespaced seller notification template (empty = SES not configured)"
  type        = string
  default     = ""
}

variable "public_site_url" {
  description = "Public site origin used to compose absolute share and receipt links (empty = unset)"
  type        = string
  default     = ""
}

variable "origin_verify_secret" {
  description = "Shared secret CloudFront sends as X-Origin-Verify so API Lambdas can reject direct origin calls (empty = unset)"
  type        = string
  sensitive   = true
  default     = ""
}


variable "lambda_src_dir" {
  type        = string
  description = "Path to Lambda source code directory"
  default     = ""
}

variable "lambda_payload_dir" {
  type        = string
  description = "Path to directory for Lambda payload zip files"
  default     = ""
}

variable "extra_common_env" {
  description = "Additional environment variables merged into common_env (e.g. Floci endpoint overrides)"
  type        = map(string)
  default     = {}
}

locals {
  func_suffix = "-${var.region_abbrev}-${var.environment}"

  # SES slice env for the public-orders mailer: present only when the from
  # address is configured; the three other values are set together with it by
  # every environment that instantiates the SES module.
  ses_env = var.ses_order_from_address != "" ? {
    SES_ORDER_FROM_ADDRESS    = var.ses_order_from_address
    SES_ORDER_TEMPLATE        = var.ses_order_template_name
    SES_ORDER_SELLER_TEMPLATE = var.ses_order_seller_template_name
    SITE_URL                  = var.public_site_url
  } : {}

  site_url_env = var.public_site_url != "" ? {
    SITE_URL = var.public_site_url
  } : {}

  origin_verify_env = var.origin_verify_secret != "" ? {
    ORIGIN_VERIFY_SECRET = var.origin_verify_secret
  } : {}

  # Use provided paths or default to relative paths from module
  src_dir     = var.lambda_src_dir != "" ? var.lambda_src_dir : "${path.module}/../../../../src"
  payload_dir = var.lambda_payload_dir != "" ? var.lambda_payload_dir : "${path.module}/../../../.build/lambda"

  common_env = merge({
    EXPORTS_BUCKET                    = var.exports_bucket_name
    POWERTOOLS_SERVICE_NAME           = var.name_prefix
    LOG_LEVEL                         = "INFO"
    ACCOUNTS_TABLE_NAME               = var.table_names.accounts
    CATALOGS_TABLE_NAME               = var.table_names.catalogs
    PROFILES_TABLE_NAME               = var.table_names.profiles
    CAMPAIGNS_TABLE_NAME              = var.table_names.campaigns
    ORDERS_TABLE_NAME                 = var.table_names.orders
    SHARES_TABLE_NAME                 = var.table_names.shares
    INVITES_TABLE_NAME                = var.table_names.invites
    UNITS_TABLE_NAME                  = var.table_names.units
    UNIT_CAMPAIGN_LEDGER_TABLE_NAME   = var.table_names.unit_campaign_ledger
    PUBLIC_ORDER_THROTTLES_TABLE_NAME = var.table_names.public_order_throttles
  }, local.origin_verify_env, var.extra_common_env)

  # Lambda functions configuration
  functions = {
    "delete-account" = {
      handler     = "handlers.account_operations.delete_my_account"
      timeout     = 30
      memory_size = 256
      extra_env = {
        USER_POOL_ID = var.user_pool_id
      }
    }
    "admin-operations" = {
      handler     = "handlers.admin_operations.lambda_handler"
      timeout     = 30
      memory_size = 256
      extra_env = {
        USER_POOL_ID = var.user_pool_id
      }
    }
    "account-operations" = {
      handler     = "handlers.rest_account.lambda_handler"
      timeout     = 15
      memory_size = 256
    }
    "payment-operations" = {
      handler     = "handlers.rest_payments.lambda_handler"
      timeout     = 15
      memory_size = 256
    }
    "profile-sharing-operations" = {
      handler     = "handlers.rest_profiles.lambda_handler"
      timeout     = 30
      memory_size = 256
    }
    "catalog-operations" = {
      handler     = "handlers.rest_catalogs.lambda_handler"
      timeout     = 15
      memory_size = 256
    }
    "campaign-order-operations" = {
      handler     = "handlers.rest_campaigns_orders.lambda_handler"
      timeout     = 30
      memory_size = 256
      extra_env   = local.site_url_env
    }
    "unit-operations" = {
      handler     = "handlers.rest_units.lambda_handler"
      timeout     = 30
      memory_size = 256
    }
    "inventory-operations" = {
      handler     = "handlers.rest_inventory.lambda_handler"
      timeout     = 30
      memory_size = 256
    }
    "show-and-sell-operations" = {
      handler     = "handlers.rest_show_and_sell.lambda_handler"
      timeout     = 30
      memory_size = 256
    }
    "dataset-operations" = {
      handler     = "handlers.rest_datasets.lambda_handler"
      timeout     = 28
      memory_size = 256
    }
    "public-orders" = {
      handler     = "handlers.rest_public_orders.lambda_handler"
      timeout     = 15
      memory_size = 256
      extra_env   = local.ses_env
    }
  }

  # Cognito trigger functions are kept separate to avoid module-level dependency
  # cycles. These functions have no extra_env and do not reference var.user_pool_id,
  # so their ARNs can be passed to the cognito module without creating a cycle.
  trigger_functions = {
    "post-auth" = {
      # DLQ intentionally not configured for Cognito Post Authentication trigger.
      # Cognito invokes this synchronously and handles retries; introducing a DLQ adds
      # unnecessary cost/complexity without operational benefit for this flow.
      handler     = "handlers.post_authentication.lambda_handler"
      timeout     = 10
      memory_size = 256
    }
    "pre-signup" = {
      # DLQ intentionally not configured for Cognito Pre Sign-Up trigger.
      # Cognito manages retries for this trigger; failures are surfaced to the client
      # and are not suitable for asynchronous reprocessing via a DLQ.
      handler     = "handlers.pre_signup.lambda_handler"
      timeout     = 10
      memory_size = 256
    }
    "pre-token-generation" = {
      # DLQ intentionally not configured for the Cognito Pre Token Generation trigger.
      # Cognito invokes this synchronously before token issuance and the handler always
      # returns the event (it fails closed rather than raising), so a failure never
      # blocks sign-in and there is nothing for a DLQ to reprocess asynchronously.
      handler     = "handlers.pre_token_generation.lambda_handler"
      timeout     = 10
      memory_size = 256
    }
  }

  # Functions that perform Cognito admin/destructive actions and therefore use
  # the isolated admin execution role when lambda_admin_role_arn is set (#121).
  # pre-signup uses AdminLinkProviderForUser; admin-operations uses AdminDeleteUser
  # / AdminResetUserPassword / ListUsers; delete-account uses AdminDeleteUser;
  # pre-token-generation reads the user's MFA preference via AdminGetUser to set the
  # custom 'mfa' token claim (#336).
  admin_function_keys = ["admin-operations", "delete-account"]
  admin_trigger_keys  = ["pre-signup", "pre-token-generation"]
}

# Role resolution per function, in precedence order:
#   1. Admin role (#121) when configured and the function is an admin handler
#      or Cognito admin trigger (pre-signup, pre-token-generation).
#   2. Domain role (#326) via var.lambda_domain_role_arns. Every other
#      function MUST have an entry — the monolithic shared role was retired
#      in #355, so the direct map index fails the plan loudly when an entry
#      is missing rather than silently falling back to a broad role.
locals {
  app_role_arn = {
    for k in keys(local.functions) :
    k => (var.lambda_admin_role_arn != null && contains(local.admin_function_keys, k) ? var.lambda_admin_role_arn : var.lambda_domain_role_arns[k])
  }
  trigger_role_arn = {
    for k in keys(local.trigger_functions) :
    k => (var.lambda_admin_role_arn != null && contains(local.admin_trigger_keys, k) ? var.lambda_admin_role_arn : var.lambda_domain_role_arns[k])
  }
}

# Archive the Lambda source code
data "archive_file" "lambda_payload" {
  type       = "zip"
  source_dir = local.src_dir
  excludes = [
    "venv",
    "**/__pycache__",
    "**/*.pyc",
    "**/*.pyo",
    ".pytest_cache",
    ".mypy_cache"
  ]
  output_path = "${local.payload_dir}/lambda_payload.zip"
}

# Lambda Layer - Archive dependencies from .venv
data "archive_file" "lambda_layer" {
  type        = "zip"
  source_dir  = "${path.module}/../../../../.build/lambda-layer"
  output_path = "${local.payload_dir}/lambda_layer.zip"
  excludes = [
    "**/__pycache__",
    "**/*.pyc",
    "**/*.pyo",
    "*.dist-info",
    "*.egg-info"
  ]
}

resource "aws_lambda_layer_version" "shared" {
  layer_name               = "${var.name_prefix}-deps-${var.region_abbrev}-${var.environment}"
  compatible_runtimes      = ["python3.14"]
  compatible_architectures = ["arm64"]
  description              = "Shared Python dependencies for Lambda functions"

  # Archive gets regenerated every time (cheap), but layer only updates when the
  # layer zip content changes. Hash must reflect the actual layer archive, not uv.lock.
  filename         = data.archive_file.lambda_layer.output_path
  source_code_hash = filebase64sha256(data.archive_file.lambda_layer.output_path)
}

# Cognito trigger functions (post-auth, pre-signup) - separate resource block so
# their ARNs can be referenced by the cognito module without creating a cycle.
# These functions must NOT reference var.user_pool_id (directly or via extra_env).
# kics-scan ignore-line
resource "aws_lambda_function" "trigger_functions" {
  for_each = local.trigger_functions

  function_name = "${var.name_prefix}-${each.key}${local.func_suffix}"
  role          = local.trigger_role_arn[each.key]
  handler       = each.value.handler
  runtime       = "python3.14"
  architectures = ["arm64"]
  timeout       = each.value.timeout
  memory_size   = each.value.memory_size

  filename         = data.archive_file.lambda_payload.output_path
  source_code_hash = data.archive_file.lambda_payload.output_base64sha256

  layers = [aws_lambda_layer_version.shared.arn]

  environment {
    variables = local.common_env
  }
}

# State migration: post-auth and pre-signup were previously part of
# aws_lambda_function.functions and are now in aws_lambda_function.trigger_functions.
moved {
  from = aws_lambda_function.functions["post-auth"]
  to   = aws_lambda_function.trigger_functions["post-auth"]
}

moved {
  from = aws_lambda_function.functions["pre-signup"]
  to   = aws_lambda_function.trigger_functions["pre-signup"]
}

# App functions (all functions that may depend on var.user_pool_id via extra_env)
# kics-scan ignore-line
resource "aws_lambda_function" "functions" {
  for_each = local.functions

  function_name = "${var.name_prefix}-${each.key}${local.func_suffix}"
  role          = local.app_role_arn[each.key]
  handler       = each.value.handler
  runtime       = "python3.14"
  architectures = ["arm64"]
  timeout       = each.value.timeout
  memory_size   = each.value.memory_size

  filename         = data.archive_file.lambda_payload.output_path
  source_code_hash = data.archive_file.lambda_payload.output_base64sha256

  layers = [aws_lambda_layer_version.shared.arn]

  # Per-function concurrency-cap hook (SEC-6): no function sets this today
  # (see the public-orders entry for the captain's ruling); the lookup stays
  # so restoring a cap is a one-line change in the function map.
  reserved_concurrent_executions = lookup(each.value, "reserved_concurrent_executions", null)

  environment {
    variables = merge(local.common_env, lookup(each.value, "extra_env", {}))
  }
}

# Managed log groups for Lambda functions so retention is not "never expire".
# These adopt the names Lambda auto-creates on first invocation; existing groups
# must be imported into state before the first apply. for_each uses the local
# function maps so the instance keys are known during planning even when the
# Lambda functions themselves have not been created or imported yet.
resource "aws_cloudwatch_log_group" "functions" {
  for_each = local.functions

  name = "/aws/lambda/${var.name_prefix}-${each.key}${local.func_suffix}"
  # kics-scan ignore-line -- retention IS set dynamically below; KICS only matches static values
  retention_in_days = var.environment == "prod" ? 30 : 7
}

resource "aws_cloudwatch_log_group" "trigger_functions" {
  for_each = local.trigger_functions

  name = "/aws/lambda/${var.name_prefix}-${each.key}${local.func_suffix}"
  # kics-scan ignore-line -- retention IS set dynamically below; KICS only matches static values
  retention_in_days = var.environment == "prod" ? 30 : 7
}

# Outputs
output "function_arns" {
  description = "Map of app Lambda function logical names to their ARNs (excludes Cognito trigger functions)"
  value = {
    "delete-account"             = aws_lambda_function.functions["delete-account"].arn
    "admin-operations"           = aws_lambda_function.functions["admin-operations"].arn
    "account-operations"         = aws_lambda_function.functions["account-operations"].arn
    "payment-operations"         = aws_lambda_function.functions["payment-operations"].arn
    "profile-sharing-operations" = aws_lambda_function.functions["profile-sharing-operations"].arn
    "catalog-operations"         = aws_lambda_function.functions["catalog-operations"].arn
    "campaign-order-operations"  = aws_lambda_function.functions["campaign-order-operations"].arn
    "unit-operations"            = aws_lambda_function.functions["unit-operations"].arn
    "inventory-operations"       = aws_lambda_function.functions["inventory-operations"].arn
    "show-and-sell-operations"   = aws_lambda_function.functions["show-and-sell-operations"].arn
    "dataset-operations"         = aws_lambda_function.functions["dataset-operations"].arn
    "public-orders"              = aws_lambda_function.functions["public-orders"].arn
  }
}

output "function_names" {
  description = "Map of app Lambda function logical names to their function names (excludes Cognito trigger functions)"
  value = {
    "delete-account"             = aws_lambda_function.functions["delete-account"].function_name
    "admin-operations"           = aws_lambda_function.functions["admin-operations"].function_name
    "account-operations"         = aws_lambda_function.functions["account-operations"].function_name
    "payment-operations"         = aws_lambda_function.functions["payment-operations"].function_name
    "profile-sharing-operations" = aws_lambda_function.functions["profile-sharing-operations"].function_name
    "catalog-operations"         = aws_lambda_function.functions["catalog-operations"].function_name
    "campaign-order-operations"  = aws_lambda_function.functions["campaign-order-operations"].function_name
    "unit-operations"            = aws_lambda_function.functions["unit-operations"].function_name
    "inventory-operations"       = aws_lambda_function.functions["inventory-operations"].function_name
    "show-and-sell-operations"   = aws_lambda_function.functions["show-and-sell-operations"].function_name
    "dataset-operations"         = aws_lambda_function.functions["dataset-operations"].function_name
    "public-orders"              = aws_lambda_function.functions["public-orders"].function_name
  }
}

output "function_invoke_arns" {
  description = "Map of app Lambda function logical names to their invoke ARNs for API Gateway integrations"
  value = {
    "delete-account"             = aws_lambda_function.functions["delete-account"].invoke_arn
    "admin-operations"           = aws_lambda_function.functions["admin-operations"].invoke_arn
    "account-operations"         = aws_lambda_function.functions["account-operations"].invoke_arn
    "payment-operations"         = aws_lambda_function.functions["payment-operations"].invoke_arn
    "profile-sharing-operations" = aws_lambda_function.functions["profile-sharing-operations"].invoke_arn
    "catalog-operations"         = aws_lambda_function.functions["catalog-operations"].invoke_arn
    "campaign-order-operations"  = aws_lambda_function.functions["campaign-order-operations"].invoke_arn
    "unit-operations"            = aws_lambda_function.functions["unit-operations"].invoke_arn
    "inventory-operations"       = aws_lambda_function.functions["inventory-operations"].invoke_arn
    "show-and-sell-operations"   = aws_lambda_function.functions["show-and-sell-operations"].invoke_arn
    "dataset-operations"         = aws_lambda_function.functions["dataset-operations"].invoke_arn
    "public-orders"              = aws_lambda_function.functions["public-orders"].invoke_arn
  }
}

output "python_runtime" {
  description = "Python runtime identifier used by all Lambda functions in the module"
  value       = "python3.14"
}

output "trigger_function_arns" {
  description = "Map of Cognito trigger Lambda function names to their ARNs (no user_pool_id dependency)"
  value = {
    "post-auth"            = aws_lambda_function.trigger_functions["post-auth"].arn
    "pre-signup"           = aws_lambda_function.trigger_functions["pre-signup"].arn
    "pre-token-generation" = aws_lambda_function.trigger_functions["pre-token-generation"].arn
  }
}

output "layer_arn" {
  description = "ARN of the shared Lambda layer"
  value       = aws_lambda_layer_version.shared.arn
}

output "payload_archive_path" {
  description = "Local path to the shared Lambda payload archive"
  value       = data.archive_file.lambda_payload.output_path
}

output "payload_source_code_hash" {
  description = "Base64-encoded SHA-256 of the shared Lambda payload archive"
  value       = data.archive_file.lambda_payload.output_base64sha256
}



output "log_group_names" {
  description = "Map of app Lambda function logical names to their CloudWatch log group names"
  value = {
    "delete-account"             = aws_cloudwatch_log_group.functions["delete-account"].name
    "admin-operations"           = aws_cloudwatch_log_group.functions["admin-operations"].name
    "account-operations"         = aws_cloudwatch_log_group.functions["account-operations"].name
    "payment-operations"         = aws_cloudwatch_log_group.functions["payment-operations"].name
    "profile-sharing-operations" = aws_cloudwatch_log_group.functions["profile-sharing-operations"].name
    "catalog-operations"         = aws_cloudwatch_log_group.functions["catalog-operations"].name
    "campaign-order-operations"  = aws_cloudwatch_log_group.functions["campaign-order-operations"].name
    "unit-operations"            = aws_cloudwatch_log_group.functions["unit-operations"].name
    "inventory-operations"       = aws_cloudwatch_log_group.functions["inventory-operations"].name
    "show-and-sell-operations"   = aws_cloudwatch_log_group.functions["show-and-sell-operations"].name
    "dataset-operations"         = aws_cloudwatch_log_group.functions["dataset-operations"].name
    "public-orders"              = aws_cloudwatch_log_group.functions["public-orders"].name
  }
}
