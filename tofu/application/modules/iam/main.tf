
variable "environment" {
  description = "Deployment environment (e.g., dev, prod)"
  type        = string
}

variable "region_abbrev" {
  description = "Short region code used in IAM resource names (e.g., ue1)"
  type        = string
}

variable "name_prefix" {
  description = "Global name prefix for IAM roles and policies"
  type        = string
}

variable "dynamodb_table_arns" {
  description = "Map of DynamoDB table ARNs used by the application"
  type        = map(string)
}

variable "exports_bucket_arn" {
  description = "ARN of the S3 bucket used for report exports"
  type        = string
}

variable "lambda_function_arns" {
  type        = map(string)
  description = "Map of Lambda function ARNs that AppSync is permitted to invoke"
}

variable "cloudfront_distribution_arn" {
  description = "ARN of the CloudFront site distribution to scope invalidations to. When null, CloudFront invalidation permissions are omitted."
  type        = string
  default     = null
}

variable "ses_order_identity_arn" {
  description = "ARN of the SES identity the public-orders confirmation mailer sends from. When null (ephemeral, and prod until its SES slice lands), the public-orders role carries no SES grant."
  type        = string
  default     = null
}

variable "ses_order_template_arns" {
  description = "ARNs of the SES order-confirmation templates the public-orders mailer may send. Empty when no SES module is instantiated."
  type        = list(string)
  default     = []
}

variable "ses_order_emails_enabled" {
  description = "Static toggle for the SES order-confirmation grant. Must be known at plan time: the identity arn is apply-time-unknown on the creating apply, so count cannot key off it. true only where the SES module is instantiated (dev)."
  type        = bool
  default     = false
}

variable "prevent_destroy" {
  description = "Set to false for ephemeral environments that must be destroyed after use."
  type        = bool
  default     = true
}

locals {
  role_suffix         = "-${var.region_abbrev}-${var.environment}"
  dynamodb_table_arns = values(var.dynamodb_table_arns)
  dynamodb_index_arns = [for arn in values(var.dynamodb_table_arns) : "${arn}/index/*"]
  lambda_invoke_arns  = flatten([for arn in values(var.lambda_function_arns) : [arn, "${arn}:*"]])
}

data "aws_iam_policy_document" "lambda_assume_role" {
  statement {
    actions = ["sts:AssumeRole"]
    effect  = "Allow"

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "lambda_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:Query",
      "dynamodb:Scan",
      "dynamodb:BatchGetItem",
      "dynamodb:BatchWriteItem",
    ]
    resources = concat(local.dynamodb_table_arns, local.dynamodb_index_arns)
  }

  statement {
    effect  = "Allow"
    actions = ["dynamodb:TransactWriteItems"]
    resources = [
      var.dynamodb_table_arns["orders"],
      var.dynamodb_table_arns["order_fulfillments"],
      var.dynamodb_table_arns["units"],
    ]
  }
}

# KICS flags scoped s3:GetObject as data exfiltration; required for report downloads (ADR-0003).
# kics-scan disable-line
data "aws_iam_policy_document" "lambda_s3" {
  statement {
    effect = "Allow"
    # kics-scan ignore-line
    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
      "s3:DeleteObjectVersion",
      "s3:ListBucket",
      "s3:ListBucketVersions",
    ]
    resources = [
      var.exports_bucket_arn,
      "${var.exports_bucket_arn}/*",
    ]
  }
}

data "aws_iam_policy_document" "lambda_cloudfront" {
  count = var.cloudfront_distribution_arn != null ? 1 : 0

  statement {
    effect    = "Allow"
    actions   = ["cloudfront:CreateInvalidation"]
    resources = [var.cloudfront_distribution_arn]
  }
}

resource "aws_iam_role" "lambda_post_auth_execution" {
  name = "${var.name_prefix}-lambda-post-auth-exec${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_post_auth_basic" {
  role       = aws_iam_role.lambda_post_auth_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_post_auth_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
    ]
    resources = [var.dynamodb_table_arns["accounts"]]
  }
}

resource "aws_iam_role_policy" "lambda_post_auth_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_post_auth_execution.id
  policy = data.aws_iam_policy_document.lambda_post_auth_dynamodb.json
}

resource "aws_iam_role" "lambda_admin_execution" {
  name = "${var.name_prefix}-lambda-admin-exec${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_admin_basic" {
  role       = aws_iam_role.lambda_admin_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "lambda_admin_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_admin_execution.id
  policy = data.aws_iam_policy_document.lambda_dynamodb.json
}

resource "aws_iam_role_policy" "lambda_admin_s3" {
  name   = "s3-access"
  role   = aws_iam_role.lambda_admin_execution.id
  policy = data.aws_iam_policy_document.lambda_s3.json
}

resource "aws_iam_role_policy" "lambda_admin_cloudfront" {
  count = var.cloudfront_distribution_arn != null ? 1 : 0

  name   = "cloudfront-invalidation"
  role   = aws_iam_role.lambda_admin_execution.id
  policy = data.aws_iam_policy_document.lambda_cloudfront[0].json
}

locals {
  campaign_table_keys = [
    "campaigns",
    "orders",
    "profiles",
    "shares",
    "order_fulfillments",
    "unit_campaigns",
    "inventory",
    "show_and_sells",
  ]
  campaign_table_arns = [for k in local.campaign_table_keys : var.dynamodb_table_arns[k]]
  campaign_index_arns = [for arn in local.campaign_table_arns : "${arn}/index/*"]
}

resource "aws_iam_role" "lambda_campaign_execution" {
  name = "${var.name_prefix}-lambda-campaign-exec${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_campaign_basic" {
  role       = aws_iam_role.lambda_campaign_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_campaign_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.campaign_table_arns, local.campaign_index_arns)
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:DeleteItem",
      "dynamodb:BatchWriteItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [var.dynamodb_table_arns["orders"]]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:DeleteItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [var.dynamodb_table_arns["order_fulfillments"]]
  }

  # §7.2 (FUNC-2): claim deletionPending on the Campaign row and remove any
  # inert (REMOVED) membership + released guard in one conditional transaction
  # before any Order or the Campaign itself is deleted. DynamoDB evaluates the
  # underlying item-level action (DeleteItem/ConditionCheckItem/UpdateItem) for
  # every TransactItems entry.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:DeleteItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [var.dynamodb_table_arns["unit_campaigns"]]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:UpdateItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [var.dynamodb_table_arns["campaigns"]]
  }
}

resource "aws_iam_role_policy" "lambda_campaign_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_campaign_execution.id
  policy = data.aws_iam_policy_document.lambda_campaign_dynamodb.json
}

locals {
  profile_sharing_table_keys = ["profiles", "shares", "invites", "campaigns", "orders", "order_fulfillments"]
  profile_sharing_table_arns = [for k in local.profile_sharing_table_keys : var.dynamodb_table_arns[k]]
  profile_sharing_index_arns = [for arn in local.profile_sharing_table_arns : "${arn}/index/*"]

  profile_sharing_batch_write_table_arns = [
    for k in ["shares", "invites", "campaigns", "orders"] : var.dynamodb_table_arns[k]
  ]
}

resource "aws_iam_role" "lambda_profile_sharing_execution" {
  name = "${var.name_prefix}-lambda-profile-sharing-exec${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_profile_sharing_basic" {
  role       = aws_iam_role.lambda_profile_sharing_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_profile_sharing_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.profile_sharing_table_arns, local.profile_sharing_index_arns)
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:PutItem",
      "dynamodb:DeleteItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [var.dynamodb_table_arns["profiles"]]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
    ]
    resources = [var.dynamodb_table_arns["shares"]]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:DeleteItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [
      var.dynamodb_table_arns["orders"],
      var.dynamodb_table_arns["order_fulfillments"],
    ]
  }

  statement {
    effect    = "Allow"
    actions   = ["dynamodb:DeleteItem"]
    resources = [var.dynamodb_table_arns["campaigns"]]
  }

  # delete-profile-cascade marks an unjoined Scout Campaign deletionPending
  # before removing Orders/S3 reports so a concurrent Unit join cannot commit
  # mid-cascade (ARCH-4). Scoped to campaigns only.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:UpdateItem"]
    resources = [var.dynamodb_table_arns["campaigns"]]
  }

  statement {
    effect    = "Allow"
    actions   = ["dynamodb:BatchWriteItem"]
    resources = local.profile_sharing_batch_write_table_arns
  }

  # delete-profile-cascade preflights Unit-domain dependencies (roster
  # membership/join guard, commitments, custody, and credit) before deleting a
  # Profile (ARCH-4). It reads base tables consistently, never writes them.
  # Scan is only used on the unit_campaigns and show_and_sells base tables
  # (consistent membership/credit reads in unit_deletion.py); the units table
  # is never read by this Lambda and inventory is read via Query/GetItem.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:Scan"]
    resources = [var.dynamodb_table_arns["unit_campaigns"], var.dynamodb_table_arns["show_and_sells"]]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(
      [for k in ["unit_campaigns", "inventory", "show_and_sells"] : var.dynamodb_table_arns[k]],
      [for k in ["unit_campaigns", "inventory", "show_and_sells"] : "${var.dynamodb_table_arns[k]}/index/*"],
    )
  }
}

resource "aws_iam_role_policy" "lambda_profile_sharing_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_profile_sharing_execution.id
  policy = data.aws_iam_policy_document.lambda_profile_sharing_dynamodb.json
}

data "aws_iam_policy_document" "lambda_profile_sharing_s3" {
  statement {
    effect    = "Allow"
    actions   = ["s3:ListBucketVersions"]
    resources = [var.exports_bucket_arn]
  }

  statement {
    effect = "Allow"
    actions = [
      "s3:DeleteObject",
      "s3:DeleteObjectVersion",
    ]
    resources = ["${var.exports_bucket_arn}/reports/*"]
  }
}

resource "aws_iam_role_policy" "lambda_profile_sharing_s3" {
  name   = "s3-reports-cleanup"
  role   = aws_iam_role.lambda_profile_sharing_execution.id
  policy = data.aws_iam_policy_document.lambda_profile_sharing_s3.json
}

locals {
  payment_table_keys         = ["accounts", "profiles", "shares"]
  payment_table_arns         = [for k in local.payment_table_keys : var.dynamodb_table_arns[k]]
  payment_profile_arns       = [var.dynamodb_table_arns["profiles"]]
  payment_profile_index_arns = [for arn in local.payment_profile_arns : "${arn}/index/*"]
}

resource "aws_iam_role" "lambda_payment_execution" {
  name = "${var.name_prefix}-lambda-payment-exec${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_payment_basic" {
  role       = aws_iam_role.lambda_payment_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_payment_dynamodb" {
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:GetItem"]
    resources = local.payment_table_arns
  }

  statement {
    effect    = "Allow"
    actions   = ["dynamodb:Query"]
    resources = concat(local.payment_profile_arns, local.payment_profile_index_arns)
  }

  statement {
    effect    = "Allow"
    actions   = ["dynamodb:UpdateItem"]
    resources = [var.dynamodb_table_arns["accounts"]]
  }
}

resource "aws_iam_role_policy" "lambda_payment_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_payment_execution.id
  policy = data.aws_iam_policy_document.lambda_payment_dynamodb.json
}

data "aws_iam_policy_document" "lambda_payment_s3" {
  # KICS flags scoped s3:GetObject as data exfiltration (ADR-0003).
  # kics-scan disable-line
  statement {
    effect = "Allow"
    # kics-scan ignore-line
    actions = [
      "s3:PutObject",
      "s3:GetObject",
      "s3:DeleteObject",
    ]
    resources = ["${var.exports_bucket_arn}/payment-qr-codes/*"]
  }
}

resource "aws_iam_role_policy" "lambda_payment_s3" {
  name   = "s3-qr-codes"
  role   = aws_iam_role.lambda_payment_execution.id
  policy = data.aws_iam_policy_document.lambda_payment_s3.json
}

locals {
  account_reporting_table_keys = ["profiles", "shares", "campaigns", "orders", "catalogs", "units", "unit_campaigns"]
  account_reporting_table_arns = [for k in local.account_reporting_table_keys : var.dynamodb_table_arns[k]]
  account_reporting_index_arns = [for arn in local.account_reporting_table_arns : "${arn}/index/*"]
}

resource "aws_iam_role" "lambda_account_reporting_execution" {
  name = "${var.name_prefix}-lambda-account-reporting-exec${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_account_reporting_basic" {
  role       = aws_iam_role.lambda_account_reporting_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_account_reporting_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.account_reporting_table_arns, local.account_reporting_index_arns)
  }
}

resource "aws_iam_role_policy" "lambda_account_reporting_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_account_reporting_execution.id
  policy = data.aws_iam_policy_document.lambda_account_reporting_dynamodb.json
}

locals {
  public_orders_table_keys = ["profiles", "campaigns", "catalogs", "accounts", "orders"]
  public_orders_table_arns = [for k in local.public_orders_table_keys : var.dynamodb_table_arns[k]]
  public_orders_query_keys = ["profiles", "campaigns"]
  public_orders_query_arns = [for k in local.public_orders_query_keys : var.dynamodb_table_arns[k]]
  public_orders_index_arns = [for k in local.public_orders_query_keys : "${var.dynamodb_table_arns[k]}/index/*"]
}

resource "aws_iam_role" "lambda_public_orders_execution" {
  name = "${var.name_prefix}-lambda-public-orders-exec${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_public_orders_basic" {
  role       = aws_iam_role.lambda_public_orders_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_public_orders_dynamodb" {
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:GetItem"]
    resources = local.public_orders_table_arns
  }

  statement {
    effect    = "Allow"
    actions   = ["dynamodb:Query"]
    resources = concat(local.public_orders_query_arns, local.public_orders_index_arns)
  }
}

resource "aws_iam_role_policy" "lambda_public_orders_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_public_orders_execution.id
  policy = data.aws_iam_policy_document.lambda_public_orders_dynamodb.json
}

resource "aws_iam_role" "lambda_unit_tenant_execution" {
  name               = "${var.name_prefix}-lambda-unit-tenant-exec${local.role_suffix}"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_unit_tenant_basic" {
  role       = aws_iam_role.lambda_unit_tenant_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_unit_tenant_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:BatchGetItem",
      "dynamodb:Query",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [
      var.dynamodb_table_arns["units"],
      "${var.dynamodb_table_arns["units"]}/index/*",
    ]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:UpdateItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [var.dynamodb_table_arns["public_order_throttles"]]
  }

  statement {
    effect  = "Allow"
    actions = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query"]
    resources = concat(
      [for k in ["accounts", "campaigns", "catalogs", "inventory", "order_fulfillments", "orders", "profiles", "shares", "show_and_sells", "unit_campaigns"] : var.dynamodb_table_arns[k]],
      [for k in ["accounts", "campaigns", "catalogs", "inventory", "order_fulfillments", "orders", "profiles", "shares", "show_and_sells", "unit_campaigns"] : "${var.dynamodb_table_arns[k]}/index/*"],
    )
  }
}

resource "aws_iam_role_policy" "lambda_unit_tenant_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_unit_tenant_execution.id
  policy = data.aws_iam_policy_document.lambda_unit_tenant_dynamodb.json
}

data "aws_iam_policy_document" "lambda_unit_tenant_s3" {
  # KICS flags scoped s3:GetObject as data exfiltration (ADR-0003).
  # kics-scan disable-line
  statement {
    effect = "Allow"
    # kics-scan ignore-line
    actions = [
      "s3:PutObject",
      "s3:GetObject",
      "s3:DeleteObject",
    ]
    resources = ["${var.exports_bucket_arn}/payment-qr-codes/units/*"]
  }

  statement {
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [var.exports_bucket_arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["payment-qr-codes/units/*"]
    }
  }
}

resource "aws_iam_role_policy" "lambda_unit_tenant_s3" {
  name   = "s3-qr-codes"
  role   = aws_iam_role.lambda_unit_tenant_execution.id
  policy = data.aws_iam_policy_document.lambda_unit_tenant_s3.json
}

resource "aws_iam_role" "lambda_unit_campaign_execution" {
  name               = "${var.name_prefix}-lambda-unit-campaign-exec${local.role_suffix}"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_unit_campaign_basic" {
  role       = aws_iam_role.lambda_unit_campaign_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_unit_campaign_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:BatchGetItem",
      "dynamodb:Query",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [
      var.dynamodb_table_arns["unit_campaigns"],
      "${var.dynamodb_table_arns["unit_campaigns"]}/index/*",
    ]
  }

  statement {
    effect    = "Allow"
    actions   = ["dynamodb:UpdateItem", "dynamodb:TransactWriteItems"]
    resources = [var.dynamodb_table_arns["campaigns"]]
  }

  statement {
    effect    = "Allow"
    actions   = ["dynamodb:UpdateItem", "dynamodb:TransactWriteItems"]
    resources = [var.dynamodb_table_arns["catalogs"]]
  }

  statement {
    effect  = "Allow"
    actions = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query"]
    resources = concat(
      [for k in ["accounts", "campaigns", "catalogs", "inventory", "order_fulfillments", "orders", "profiles", "shares", "show_and_sells", "units"] : var.dynamodb_table_arns[k]],
      [for k in ["accounts", "campaigns", "catalogs", "inventory", "order_fulfillments", "orders", "profiles", "shares", "show_and_sells", "units"] : "${var.dynamodb_table_arns[k]}/index/*"],
    )
  }
}

resource "aws_iam_role_policy" "lambda_unit_campaign_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_unit_campaign_execution.id
  policy = data.aws_iam_policy_document.lambda_unit_campaign_dynamodb.json
}

resource "aws_iam_role" "lambda_inventory_execution" {
  name               = "${var.name_prefix}-lambda-inventory-exec${local.role_suffix}"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_inventory_basic" {
  role       = aws_iam_role.lambda_inventory_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_inventory_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:BatchGetItem",
      "dynamodb:Query",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [
      var.dynamodb_table_arns["inventory"],
      "${var.dynamodb_table_arns["inventory"]}/index/*",
    ]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [
      var.dynamodb_table_arns["order_fulfillments"],
      "${var.dynamodb_table_arns["order_fulfillments"]}/index/*",
    ]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:UpdateItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [var.dynamodb_table_arns["orders"]]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:Query",
    ]
    resources = [
      "${var.dynamodb_table_arns["orders"]}/index/unitCampaignId-orderSortKey-index",
      "${var.dynamodb_table_arns["orders"]}/index/orderId-index",
    ]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [var.dynamodb_table_arns["unit_campaigns"]]
  }

  statement {
    effect  = "Allow"
    actions = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query"]
    resources = concat(
      [for k in ["accounts", "campaigns", "catalogs", "profiles", "shares", "show_and_sells", "unit_campaigns", "units"] : var.dynamodb_table_arns[k]],
      [for k in ["accounts", "campaigns", "catalogs", "profiles", "shares", "show_and_sells", "unit_campaigns", "units"] : "${var.dynamodb_table_arns[k]}/index/*"],
    )
  }
}

resource "aws_iam_role_policy" "lambda_inventory_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_inventory_execution.id
  policy = data.aws_iam_policy_document.lambda_inventory_dynamodb.json
}

resource "aws_iam_role" "lambda_show_and_sell_execution" {
  name               = "${var.name_prefix}-lambda-show-and-sell-exec${local.role_suffix}"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_show_and_sell_basic" {
  role       = aws_iam_role.lambda_show_and_sell_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_show_and_sell_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:BatchGetItem",
      "dynamodb:Query",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [
      var.dynamodb_table_arns["show_and_sells"],
      "${var.dynamodb_table_arns["show_and_sells"]}/index/*",
    ]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:BatchGetItem",
      "dynamodb:Query",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [
      var.dynamodb_table_arns["inventory"],
      "${var.dynamodb_table_arns["inventory"]}/index/*",
    ]
  }

  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:BatchGetItem",
      "dynamodb:Query",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [
      var.dynamodb_table_arns["unit_campaigns"],
      "${var.dynamodb_table_arns["unit_campaigns"]}/index/*",
    ]
  }

  # Custom Unit payment methods guard each sale with a ConditionCheck on the
  # payment-method row in tables.units (payment_method_condition_action in
  # src/utils/sale_payment_models.py), staged inside the sale/correction
  # TransactWriteItems. DynamoDB authorizes every member action of a
  # transaction against the target table, so without these grants a sale or
  # correction using a CUSTOM:<paymentMethodId> method fails with
  # AccessDeniedException (WORK-658). Scoped to the units base table only:
  # transactions never target indexes.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [var.dynamodb_table_arns["units"]]
  }

  statement {
    effect  = "Allow"
    actions = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query"]
    resources = concat(
      [for k in ["accounts", "campaigns", "catalogs", "order_fulfillments", "orders", "profiles", "shares", "units"] : var.dynamodb_table_arns[k]],
      [for k in ["accounts", "campaigns", "catalogs", "order_fulfillments", "orders", "profiles", "shares", "units"] : "${var.dynamodb_table_arns[k]}/index/*"],
    )
  }
}

resource "aws_iam_role_policy" "lambda_show_and_sell_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_show_and_sell_execution.id
  policy = data.aws_iam_policy_document.lambda_show_and_sell_dynamodb.json
}

resource "aws_iam_role" "lambda_participant_data_execution" {
  name               = "${var.name_prefix}-lambda-participant-data-exec${local.role_suffix}"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_participant_data_basic" {
  role       = aws_iam_role.lambda_participant_data_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_participant_data_dynamodb" {
  statement {
    effect  = "Allow"
    actions = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query"]
    resources = concat(
      [for k in ["accounts", "campaigns", "catalogs", "inventory", "order_fulfillments", "orders", "profiles", "shares", "show_and_sells", "unit_campaigns", "units"] : var.dynamodb_table_arns[k]],
      [for k in ["accounts", "campaigns", "catalogs", "inventory", "order_fulfillments", "orders", "profiles", "shares", "show_and_sells", "unit_campaigns", "units"] : "${var.dynamodb_table_arns[k]}/index/*"],
    )
  }
}

resource "aws_iam_role_policy" "lambda_participant_data_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_participant_data_execution.id
  policy = data.aws_iam_policy_document.lambda_participant_data_dynamodb.json
}

data "aws_iam_policy_document" "lambda_public_orders_s3" {
  # KICS flags scoped s3:GetObject as data exfiltration; required for buyer pre-signed QR GETs (ADR-0003).
  # kics-scan disable-line
  statement {
    effect = "Allow"
    # kics-scan ignore-line
    actions = [
      "s3:GetObject",
    ]
    resources = ["${var.exports_bucket_arn}/payment-qr-codes/*"]
  }
}

resource "aws_iam_role_policy" "lambda_public_orders_s3" {
  name   = "s3-qr-codes"
  role   = aws_iam_role.lambda_public_orders_execution.id
  policy = data.aws_iam_policy_document.lambda_public_orders_s3.json
}

data "aws_iam_policy_document" "lambda_public_orders_ses" {
  count = var.ses_order_emails_enabled ? 1 : 0

  statement {
    effect    = "Allow"
    actions   = ["ses:SendTemplatedEmail"]
    resources = concat([var.ses_order_identity_arn], var.ses_order_template_arns)
  }
}

resource "aws_iam_role_policy" "lambda_public_orders_ses" {
  count = var.ses_order_emails_enabled ? 1 : 0

  name   = "ses-order-emails"
  role   = aws_iam_role.lambda_public_orders_execution.id
  policy = data.aws_iam_policy_document.lambda_public_orders_ses[0].json
}

resource "aws_iam_role" "appsync_service" {
  name = "${var.name_prefix}-appsync${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.appsync_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

data "aws_iam_policy_document" "appsync_assume_role" {
  statement {
    actions = ["sts:AssumeRole"]
    effect  = "Allow"

    principals {
      type        = "Service"
      identifiers = ["appsync.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "appsync_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
      "dynamodb:BatchWriteItem",
    ]
    resources = concat(local.dynamodb_table_arns, local.dynamodb_index_arns)
  }
}

resource "aws_iam_role_policy" "appsync_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.appsync_service.id
  policy = data.aws_iam_policy_document.appsync_dynamodb.json
}

data "aws_iam_policy_document" "appsync_lambda" {
  count = length(local.lambda_invoke_arns) > 0 ? 1 : 0

  statement {
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = local.lambda_invoke_arns
  }
}

resource "aws_iam_role_policy" "appsync_lambda" {
  count = length(local.lambda_invoke_arns) > 0 ? 1 : 0

  name   = "lambda-invoke"
  role   = aws_iam_role.appsync_service.id
  policy = data.aws_iam_policy_document.appsync_lambda[0].json
}

resource "aws_iam_role" "cognito_sms" {
  name = "${var.name_prefix}-${var.region_abbrev}-${var.environment}-UserPoolsmsRole"

  assume_role_policy = data.aws_iam_policy_document.cognito_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

data "aws_iam_policy_document" "cognito_assume_role" {
  statement {
    actions = ["sts:AssumeRole"]
    effect  = "Allow"

    principals {
      type        = "Service"
      identifiers = ["cognito-idp.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "sts:ExternalId"
      values   = ["kernelworx-sms-role"]
    }
  }
}

data "aws_iam_policy_document" "cognito_sms" {
  statement {
    effect    = "Allow"
    actions   = ["sns:Publish"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "cognito_sms" {
  name   = "sns-publish"
  role   = aws_iam_role.cognito_sms.id
  policy = data.aws_iam_policy_document.cognito_sms.json
}

output "lambda_post_auth_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the Cognito post-auth account-bootstrap trigger (accounts table only). Added in #355 (chunk 5 of the #326 per-domain role split) when the monolithic shared role was retired; wired via lambda_domain_role_arns with key post-auth."
  value       = aws_iam_role.lambda_post_auth_execution.arn
}

output "lambda_admin_execution_role_arn" {
  description = "ARN of the Lambda admin execution role (Cognito admin actions; assigned only to admin/destructive handlers)"
  value       = aws_iam_role.lambda_admin_execution.arn
}

output "lambda_admin_execution_role_name" {
  description = "Name of the Lambda admin execution role"
  value       = aws_iam_role.lambda_admin_execution.name
}

output "lambda_account_reporting_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the account/reporting domain (list-catalogs-in-use). Chunk 4 of the #326 per-domain role split; see lambda_domain_role_arns in the lambda module."
  value       = aws_iam_role.lambda_account_reporting_execution.arn
}

output "lambda_campaign_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the campaign domain (delete-campaign-orders). First entry of the #326 per-domain role split; see lambda_domain_role_arns in the lambda module."
  value       = aws_iam_role.lambda_campaign_execution.arn
}

output "lambda_payment_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the payment domain (request-qr-upload, confirm-qr-upload, generate-qr-code-presigned-url, delete-qr-code). Chunk 3 of the #326 per-domain role split; see lambda_domain_role_arns in the lambda module."
  value       = aws_iam_role.lambda_payment_execution.arn
}

output "lambda_profile_sharing_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the profile/sharing domain (transfer-ownership, delete-profile-cascade). Chunk 2 of the #326 per-domain role split; see lambda_domain_role_arns in the lambda module."
  value       = aws_iam_role.lambda_profile_sharing_execution.arn
}

output "lambda_unit_tenant_execution_role_arn" {
  description = "Scoped execution role for the unit-operations Lambda (Unit tenant, Wave 2)."
  value       = aws_iam_role.lambda_unit_tenant_execution.arn
}

output "lambda_unit_campaign_execution_role_arn" {
  description = "Scoped execution role for the unit-campaign-operations Lambda (WORK-575)."
  value       = aws_iam_role.lambda_unit_campaign_execution.arn
}

output "lambda_inventory_execution_role_arn" {
  description = "Scoped execution role for the inventory-operations Lambda (WORK-575)."
  value       = aws_iam_role.lambda_inventory_execution.arn
}

output "lambda_show_and_sell_execution_role_arn" {
  description = "Scoped execution role for the show-and-sell-operations Lambda (WORK-575)."
  value       = aws_iam_role.lambda_show_and_sell_execution.arn
}

output "lambda_participant_data_execution_role_arn" {
  description = "Scoped read-only execution role for the participant-data Lambda (WORK-575)."
  value       = aws_iam_role.lambda_participant_data_execution.arn
}

output "lambda_public_orders_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the public-orders domain (public-orders). #679 public-orders offer slice; see lambda_domain_role_arns in the lambda module."
  value       = aws_iam_role.lambda_public_orders_execution.arn
}

output "lambda_domain_role_arns" {
  description = "Map of Lambda function key to its scoped domain execution role ARN, wired into modules/lambda lambda_domain_role_arns"
  value = {
    "delete-campaign-orders"         = aws_iam_role.lambda_campaign_execution.arn
    "transfer-ownership"             = aws_iam_role.lambda_profile_sharing_execution.arn
    "delete-profile-cascade"         = aws_iam_role.lambda_profile_sharing_execution.arn
    "request-qr-upload"              = aws_iam_role.lambda_payment_execution.arn
    "confirm-qr-upload"              = aws_iam_role.lambda_payment_execution.arn
    "generate-qr-code-presigned-url" = aws_iam_role.lambda_payment_execution.arn
    "delete-qr-code"                 = aws_iam_role.lambda_payment_execution.arn
    "list-catalogs-in-use"           = aws_iam_role.lambda_account_reporting_execution.arn
    "post-auth"                      = aws_iam_role.lambda_post_auth_execution.arn
    "public-orders"                  = aws_iam_role.lambda_public_orders_execution.arn
    "unit-operations"                = aws_iam_role.lambda_unit_tenant_execution.arn
    "unit-campaign-operations"       = aws_iam_role.lambda_unit_campaign_execution.arn
    "inventory-operations"           = aws_iam_role.lambda_inventory_execution.arn
    "show-and-sell-operations"       = aws_iam_role.lambda_show_and_sell_execution.arn
    "participant-data"               = aws_iam_role.lambda_participant_data_execution.arn
  }
}

output "appsync_service_role_arn" {
  description = "ARN of the AppSync service role"
  value       = aws_iam_role.appsync_service.arn
}

output "cognito_sms_role_arn" {
  description = "ARN of the Cognito SMS role"
  value       = aws_iam_role.cognito_sms.arn
  depends_on  = [aws_iam_role_policy.cognito_sms]
}
