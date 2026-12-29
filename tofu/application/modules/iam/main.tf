# IAM Roles Module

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

# Restrict AppSync's Lambda invoke permissions to only the functions it needs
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
  # Include both the base function ARN and the qualifier variant (versions/aliases)
  lambda_invoke_arns = flatten([for arn in values(var.lambda_function_arns) : [arn, "${arn}:*"]])
}

# =============================================================================
# Shared Lambda assume-role policy and admin-role policy documents
# =============================================================================
#
# #326 (completed by #355): the monolithic shared Lambda execution role
# (kernelworx-lambda-exec-*) was retired once every Lambda function moved to a
# scoped per-domain role (campaign #351, profile/sharing #352, payment #353,
# account/reporting #354) or the Cognito-trigger roles below (post-auth here,
# pre-signup on the admin role via #121). No function falls back to a shared
# role anymore; the lambda module fails the plan loudly if a function lacks a
# role entry.
#
# #121: Cognito admin/destructive actions (AdminDeleteUser,
# AdminResetUserPassword, AdminLinkProviderForUser, ListUsers) are isolated on
# the separate aws_iam_role.lambda_admin_execution role, assigned only to the
# admin-operations, delete-account, and pre-signup functions, so a buggy or
# compromised non-admin handler cannot delete users or reset passwords.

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

# Lambda DynamoDB Access
# Shared by the admin role's inline policy; the scoped per-domain roles have
# their own narrower documents.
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
}

# Lambda S3 Access
# NOTE: S3 GetObject permission is required for Lambda functions to download reports
# from the exports bucket. This is expected behavior, not data exfiltration.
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

# Lambda CloudFront Access
# Scope invalidations to the site distribution used by the application.
# Omitted when no CloudFront distribution is configured (e.g. ephemeral environments).
data "aws_iam_policy_document" "lambda_cloudfront" {
  count = var.cloudfront_distribution_arn != null ? 1 : 0

  statement {
    effect    = "Allow"
    actions   = ["cloudfront:CreateInvalidation"]
    resources = [var.cloudfront_distribution_arn]
  }
}

# =============================================================================
# Lambda Post-Auth Trigger Execution Role (#355, chunk 5 of the #326 IAM role split)
# =============================================================================
#
# Scoped execution role for the Cognito post-authentication / post-confirmation
# account-bootstrap trigger (handlers/post_authentication.py). This was the
# last function on the retired monolithic shared role. DynamoDB scope was
# verified against the handler source: it only creates or refreshes the
# caller's own Account record in the accounts table —
#   - GetItem:    existence check before create-vs-update
#   - PutItem:    create the Account record on first sign-in
#   - UpdateItem: refresh updatedAt (and email when present)
# No other table, no S3, no CloudFront, no Cognito admin actions (it performs
# no admin calls, so it does NOT belong on the #121 admin role; pre-signup
# stays there). The trigger receives this role via the lambda module's
# lambda_domain_role_arns map (key "post-auth") in each environment.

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

# =============================================================================
# Lambda Admin Execution Role
# =============================================================================
#
# Separate role for the small set of Lambda handlers that perform Cognito admin
# actions (admin-operations, delete-account, pre-signup). It carries broad
# DynamoDB/S3/CloudFront access (the shared policy documents above), plus the
# Cognito admin policy attached in the cognito module (see
# lambda_admin_execution_role_arn). Isolating these destructive actions means
# the other functions cannot delete Cognito users or reset passwords even if
# their handler is buggy or compromised. See issue #121.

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

# =============================================================================
# Lambda Campaign Domain Execution Role (#351, chunk 1 of the #326 IAM role split)
# =============================================================================
#
# First scoped per-domain execution role, establishing the pattern the remaining
# #326 chunks reuse. Assigned to the campaign-domain handler via the lambda
# module's domain-role map (lambda_domain_role_arns):
#   - delete-campaign-orders (handlers/campaign_operations.py)
#
# DynamoDB scope was verified against the handler source (including the shared
# auth helpers in src/utils/auth.py):
#   - campaigns: Query on campaignId-index / unitCampaignKey-index, GetItem
#   - orders:    Query, GetItem, and BatchWriteItem deletes (order cleanup)
#   - profiles:  Query / BatchGetItem via auth helpers (owner/share checks)
#   - shares:    GetItem / BatchGetItem via auth helpers
#
# Read-only actions where the handler only reads; the single write action is
# BatchWriteItem scoped to the orders table (the boto3 resource-style
# batch_writer issues BatchWriteItem, which cannot be restricted to
# delete-only at the IAM action level). No S3, CloudFront, or Cognito
# permissions: the handler touches none of those services. The monolithic shared
# role was retired in #355 (chunk 5), the final chunk of the #326 split.

locals {
  campaign_table_keys = ["campaigns", "orders", "profiles", "shares"]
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
  # Read-only on every table the campaign handlers touch (including the auth
  # helpers' BatchGetItem), plus their GSIs.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.campaign_table_arns, local.campaign_index_arns)
  }

  # Order cleanup (delete-campaign-orders) uses the resource-style
  # batch_writer, which issues BatchWriteItem deletes. Scoped to the orders
  # table only.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:BatchWriteItem"]
    resources = [var.dynamodb_table_arns["orders"]]
  }

  # Show & Sell slice 3A: the campaign handlers read the units table and the
  # unit campaign ledger (and their GSIs) alongside the campaign-keyed rows.
  # GetItem + Query only - no writes, no Scan.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
    ]
    resources = [
      var.dynamodb_table_arns["units"],
      "${var.dynamodb_table_arns["units"]}/index/*",
      var.dynamodb_table_arns["unit_campaign_ledger"],
      "${var.dynamodb_table_arns["unit_campaign_ledger"]}/index/*",
    ]
  }
}

resource "aws_iam_role_policy" "lambda_campaign_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_campaign_execution.id
  policy = data.aws_iam_policy_document.lambda_campaign_dynamodb.json
}

# =============================================================================
# Lambda Profile & Sharing Domain Execution Role (#352, chunk 2 of the #326 IAM role split)
# =============================================================================
#
# Second scoped per-domain execution role, reusing the wiring pattern #351
# established (the lambda module's lambda_domain_role_arns map). Assigned to
# the profile/sharing-domain handlers:
#   - transfer-ownership   (handlers/transfer_profile_ownership.py)
#   - delete-profile-cascade (handlers/delete_profile_cascade.py)
# list-my-shares was removed in #371; listMyShares is served by the
# batch_get_shared_profiles AppSync JS pipeline.
#
# DynamoDB scope was verified against the handler source:
#   - transfer-ownership: Query on profiles profileId-index; TransactWriteItems
#     (Delete+Put) on profiles; GetItem/Query/UpdateItem/DeleteItem on shares.
#     is_admin() reads only the JWT claims, not DynamoDB.
#   - delete-profile-cascade: GetItem (ConsistentRead) on profiles plus
#     DeleteItem; Query + batch_writer deletes on shares, invites
#     (profileId-index), campaigns, and orders; strongly consistent GetItem
#     verification reads on campaigns/orders (shared helpers imported from
#     campaign_operations). It does NOT touch catalogs.
#
# S3 scope: delete-profile-cascade purges report exports under
# reports/<profileId>/ in the exports bucket (ListBucketVersions +
# DeleteObject/DeleteObjectVersion on that prefix only). The other handler
# does not touch S3. No CloudFront or Cognito permissions.
# The monolithic shared role was retired in #355 (chunk 5), the final chunk of
# the #326 split.

locals {
  profile_sharing_table_keys = ["profiles", "shares", "invites", "campaigns", "orders"]
  profile_sharing_table_arns = [for k in local.profile_sharing_table_keys : var.dynamodb_table_arns[k]]
  profile_sharing_index_arns = [for arn in local.profile_sharing_table_arns : "${arn}/index/*"]

  # Tables the cascade handler's batch_writer deletes from (BatchWriteItem).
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
  # Read actions on every table these handlers touch, plus their GSIs.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.profile_sharing_table_arns, local.profile_sharing_index_arns)
  }

  # transfer-ownership rewrites the profile base-table record in a
  # transaction (the ownerAccountId hash key cannot be updated in place);
  # delete-profile-cascade deletes the profile record outright.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:PutItem",
      "dynamodb:DeleteItem",
      "dynamodb:TransactWriteItems",
    ]
    resources = [var.dynamodb_table_arns["profiles"]]
  }

  # transfer-ownership updates third-party shares' ownerAccountId and deletes
  # the new owner's share after a transfer.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
    ]
    resources = [var.dynamodb_table_arns["shares"]]
  }

  # Cascade deletes via the resource-style batch_writer, which issues
  # BatchWriteItem deletes. Scoped to exactly the tables it deletes from
  # (cannot be restricted to delete-only at the IAM action level).
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:BatchWriteItem"]
    resources = local.profile_sharing_batch_write_table_arns
  }

  # Show & Sell slice 2: the cascade handlers read the units table (and its
  # GSIs) alongside the profile-keyed rows. GetItem + Query only — no writes.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:Query"]
    resources = [var.dynamodb_table_arns["units"], "${var.dynamodb_table_arns["units"]}/index/*"]
  }

  # Show & Sell slice 3A: the cascade handlers also read the unit campaign
  # ledger (and its GSIs) — the custody rows a deleted seller's campaign
  # leaves behind. GetItem + Query only — no writes.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:Query"]
    resources = [var.dynamodb_table_arns["unit_campaign_ledger"], "${var.dynamodb_table_arns["unit_campaign_ledger"]}/index/*"]
  }
}

resource "aws_iam_role_policy" "lambda_profile_sharing_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_profile_sharing_execution.id
  policy = data.aws_iam_policy_document.lambda_profile_sharing_dynamodb.json
}

data "aws_iam_policy_document" "lambda_profile_sharing_s3" {
  # delete-profile-cascade purges report exports under reports/<profileId>/
  # (all versions and delete markers). Scoped to that prefix only.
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

# =============================================================================
# Lambda Payment Domain Execution Role (#353, chunk 3 of the #326 IAM role split)
# =============================================================================
#
# Third scoped per-domain execution role, reusing the wiring pattern #351
# established (the lambda module's lambda_domain_role_arns map). Assigned to
# the payment-domain handlers:
#   - request-qr-upload              (handlers/payment_methods_handlers.py)
#   - confirm-qr-upload              (handlers/payment_methods_handlers.py)
#   - generate-qr-code-presigned-url (handlers/generate_qr_code_presigned_url.py)
#   - delete-qr-code                 (handlers/payment_methods_handlers.py)
#
# DynamoDB scope was verified against the handler source (including the shared
# helpers they invoke):
#   - accounts: GetItem (utils/payment_methods.get_payment_methods /
#     _get_existing_payment_methods, payment_methods_handlers.
#     _get_payment_method_qr_key) and UpdateItem
#     (utils/payment_methods._save_preferences, used by confirm_qr-upload to
#     store the new key and by delete-qr-code to clear it). Payment methods
#     live in the account record's preferences.paymentMethods attribute; the
#     handlers never touch any other table's items for payment CRUD.
#   - profiles/shares: only generate-qr-code-presigned-url reaches these, via
#     utils.auth.check_profile_access (owner check, share check, and
#     profile-exists verification): GetItem + Query on profileId-index on
#     profiles, GetItem on shares. That helper's single-profile path uses no
#     BatchGetItem, so it is not granted here.
#   - orders/catalogs: NOT touched by any payment handler (order paymentMethod
#     fields are read/written by AppSync direct resolvers, not these Lambdas).
#
# S3 scope: QR codes live under payment-qr-codes/<accountId>/ in the exports
# bucket. confirm-qr-upload HEADs the uploaded object
# (s3:GetObject covers HeadObject) and deletes the replaced object;
# delete-qr-code deletes the stored object. request-qr-upload returns a
# pre-signed POST URL: although the upload itself is performed by the browser
# directly against S3, S3 authorizes the pre-signed request against the
# SIGNING principal's policy at request time, so this role still needs
# s3:PutObject on the QR prefix or the browser upload fails with 403
# (the pre-signed GET from generate-qr-code-presigned-url is authorized by
# the s3:GetObject grant below). Scoped to the payment-qr-codes/* prefix
# only. No KMS (bucket is not SSE-KMS), CloudFront, or Cognito permissions.
# The monolithic shared role was retired in #355 (chunk 5), the final chunk of
# the #326 split.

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
  # Read actions split exactly per the traced calls: GetItem on all three
  # tables these handlers touch (accounts via utils.payment_methods,
  # profiles/shares via utils.auth.check_profile_access),
  # and Query only on the profiles table and its GSIs (the profileId-index
  # lookup in check_profile_access). No Query on accounts or shares — the
  # handlers never scan or look up those tables by key condition.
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

  # confirm-qr-upload / delete-qr-code rewrite the account record's
  # preferences via utils.payment_methods._save_preferences (optimistic-lock
  # UpdateItem). Scoped to the accounts table only.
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
  # confirm-qr-upload validates the uploaded object with HeadObject
  # (authorized by s3:GetObject) and deletes the replaced QR object;
  # delete-qr-code deletes the stored QR object. s3:PutObject covers the
  # browser's upload to the pre-signed POST URL that request-qr-upload
  # returns — S3 authorizes pre-signed requests against the signing role's
  # policy, so the role must hold PutObject on this prefix. Scoped to the QR
  # prefix. KICS flags scoped s3:GetObject as potential data exfiltration;
  # the keys are ownership-validated in code (validate_qr_s3_key) and the
  # prefix is account-scoped, so this is expected access, not exfiltration.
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

# =============================================================================
# Lambda Account & Reporting Domain Execution Role (#354, chunk 4 of the #326 IAM role split)
# =============================================================================
#
# Fourth scoped per-domain execution role, reusing the wiring pattern #351
# established (the lambda module's lambda_domain_role_arns map). Assigned to
# the account/reporting-domain handler:
#   - list-catalogs-in-use      (handlers/list_catalogs_in_use.py)
#
# The role originally also served list-unit-catalogs and
# list-unit-campaign-catalogs (both in handlers/list_unit_catalogs.py);
# those dead GraphQL operations were removed and are no longer part of
# this domain.
#
# The account-lifecycle handler delete-account (handlers/account_operations.py)
# is NOT attached here: it performs Cognito admin actions (AdminDeleteUser,
# ListUsers) and stays on the isolated admin role (#121), which takes
# precedence in the lambda module's role resolution. Issue #354 item 3.
#
# DynamoDB scope was verified against the handler source (including the shared
# helpers they invoke):
#   - list-catalogs-in-use: Query on the profiles base table (ownerAccountId),
#     Query on shares targetAccountId-index GSI, per-share owner re-validation
#     (#530, the #432 stale-share check) as a strongly consistent GetItem on
#     the profiles base table plus a profileId-index GSI Query for legacy
#     shares missing ownerAccountId, Query on the campaigns base table
#     (profileId). Read-only.
#
# Every handler in this domain is read-only on DynamoDB: no PutItem,
# UpdateItem, DeleteItem, BatchWriteItem, or TransactWriteItems anywhere in
# the traced call chains, so the role grants only GetItem/Query/BatchGetItem.
# No S3, CloudFront, or Cognito permissions: the domain's remaining handlers
# read only from DynamoDB. The monolithic shared role was retired in #355
# (chunk 5), the final chunk of the #326 split.

locals {
  # COULD-3: narrowed from ["profiles", "shares", "campaigns", "orders",
  # "catalogs"]. The domain's only remaining handler (list-catalogs-in-use)
  # reads profiles, shares, campaigns, and units (the units grant lives in
  # the separate slice-2 statement below) - nothing in the traced call chains
  # touches the orders or catalogs tables, so the grants are dropped.
  account_reporting_table_keys = ["profiles", "shares", "campaigns"]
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
  # Read-only: every handler in this domain only reads DynamoDB (see the
  # header comment for the per-handler trace), plus their GSIs.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.account_reporting_table_arns, local.account_reporting_index_arns)
  }

  # Show & Sell slice 2: unit campaigns reference catalogs, so the in-use
  # listing reads the units table (catalogId-index) alongside the seller
  # campaigns. GetItem + Query only — no writes.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:Query"]
    resources = [var.dynamodb_table_arns["units"], "${var.dynamodb_table_arns["units"]}/index/*"]
  }
}

resource "aws_iam_role_policy" "lambda_account_reporting_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_account_reporting_execution.id
  policy = data.aws_iam_policy_document.lambda_account_reporting_dynamodb.json
}

# =============================================================================
# Lambda Public Orders Domain Execution Role (#679 public-orders offer slice)
# =============================================================================
#
# Scoped per-domain role for the public-orders Lambda, reusing the wiring
# pattern #351 established (the lambda module's lambda_domain_role_arns map).
# Assigned to:
#   - public-orders  (handlers/public_orders_offer.py — publicGetOrderOffer and
#                     publicGetOrderReceipt)
#
# DynamoDB scope verified against the handler source including the shared
# helpers it calls:
#   - campaigns: GetItem on the base table (the strongly consistent anchor read)
#     plus Query on the table and its GSIs (the campaignId-index locator, the
#     campaign-keyed rework of the offer). The GSI is a locator only; the
#     consistent read + share token are what authorize (#545).
#   - profiles: GetItem on the base table (the owner-confirmation read for the
#     owner account id + seller name) plus Query on the table and its GSIs (the
#     profileId-index locator).
#   - catalogs: GetItem only (the anchor catalog).
#   - accounts: GetItem only (preferences.paymentMethods for the allowlist
#     intersection).
#   - orders: GetItem only, for the publicGetOrderReceipt read. Order WRITES
#     never touch this role: they run through the AppSync OrdersDS datasource
#     under the AppSync service role, so a PutItem/UpdateItem grant here would
#     be an unused permission on an anonymous-facing role.
#
# SES scope (KW-PUBLIC-ORDERS-SES-1): ses:SendTemplatedEmail on the
# environment's order-confirmation identity + templates + the account's own
# SES identities as recipients (SES authorizes the sandbox-verified recipient
# identity on every send), and only where the SES module is instantiated. The
# mailer is best-effort and the sandbox recipient set is verification-gated,
# so this grant deliberately cannot read or mutate identities, templates, or
# suppression lists.
#
# S3 scope: the offer hands the buyer pre-signed QR image URLs, and signing
# itself makes no S3 call. The grant is still load-bearing: S3 authorizes a
# pre-signed GET against the SIGNING principal's policy at request time (#353),
# so without s3:GetObject on the QR prefix every buyer's QR image fails with
# 403. The behavioral role-scope test cannot observe that grant, so
# tests/unit/test_public_orders_role_scope.py asserts it statically.
# KICS flags any scoped s3:GetObject as data exfiltration (same treatment as the
# #353 payment role): the keys are ownership-validated in code
# (validate_qr_s3_key inside generate_presigned_get_url) and the prefix is
# account-scoped, so this is expected access, not exfiltration.

locals {
  public_orders_table_keys = ["profiles", "campaigns", "catalogs", "accounts", "orders"]
  public_orders_table_arns = [for k in local.public_orders_table_keys : var.dynamodb_table_arns[k]]
  # The offer locates the campaign by its campaignId-index GSI (the campaign-
  # keyed rework) and the profile by its profileId-index GSI; both need Query
  # on the table plus its GSIs.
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
  # GetItem on exactly the five tables the two public reads touch. No
  # PutItem/UpdateItem/DeleteItem anywhere: this path is read-only, and the
  # public order write runs through the AppSync datasources instead.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:GetItem"]
    resources = local.public_orders_table_arns
  }

  # Query on profiles (profileId-index locator) and campaigns (campaignId-index
  # locator). No Query on catalogs or accounts.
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

data "aws_iam_policy_document" "lambda_public_orders_s3" {
  # Grants only what the buyer's pre-signed QR GETs need at request time. The
  # handler itself never calls S3 (signing is local), so this statement is
  # invisible to the behavioral scope test and is pinned statically.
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

# SES order-confirmation mailer grant (KW-PUBLIC-ORDERS-SES-1, spec §6): the
# best-effort email step of the publicCreateOrder pipeline sends through
# ses:SendTemplatedEmail, scoped to the environment's sending identity, its
# two namespaced templates, and the account's SES identities as recipients.
# Present only where the SES module is instantiated (dev); ephemeral and
# prod-until-its-slice pass null and the whole statement is omitted, matching
# the handler's "no SES env vars -> no client" branch.
#
# SEC-9 (review): scoped to the environment's own sending identity and its two
# namespaced templates only. Sandbox recipient verification happens before the
# send and is gated by SES on the recipient side, not by this IAM resource;
# production access removes the recipient-identity authorization need.
data "aws_iam_policy_document" "lambda_public_orders_ses" {
  count = var.ses_order_emails_enabled ? 1 : 0

  statement {
    effect  = "Allow"
    actions = ["ses:SendTemplatedEmail"]
    # The module's own sending identity plus its two namespaced templates.
    resources = concat([var.ses_order_identity_arn], var.ses_order_template_arns)
  }
}

resource "aws_iam_role_policy" "lambda_public_orders_ses" {
  count = var.ses_order_emails_enabled ? 1 : 0

  name   = "ses-order-emails"
  role   = aws_iam_role.lambda_public_orders_execution.id
  policy = data.aws_iam_policy_document.lambda_public_orders_ses[0].json
}

# =============================================================================
# Lambda Unit Operations Domain Execution Role (Show & Sell slice 2)
# =============================================================================
#
# Scoped per-domain role for the unit-operations Lambda, reusing the wiring
# pattern #351 established (the lambda module's lambda_domain_role_arns map).
# Assigned to:
#   - unit-operations  (handlers/unit_operations.py — the Show & Sell unit
#                       surface: units, unit invites/grants, unit payment
#                       methods + QR codes, and unit campaigns; the handler
#                       dispatches on info.fieldName)
#
# The account-deletion handlers (delete-account, admin-operations) deliberately
# do NOT land here: they run on the isolated admin role (#121), whose inline
# policy already covers values(var.dynamodb_table_arns) — including the units
# table the deletion cascade reads.
#
# DynamoDB scope:
#   - units: full CRUD plus ConditionCheckItem (the optimistic-lock writes
#     carry expectedVersion/expectedUnitVersion conditions) and BatchGetItem,
#     with Query on the table and its GSIs (accountId-unitId-index,
#     catalogId-index, profileId-unitCampaignId-index,
#     metadataKey-createdAt-index). NO Scan anywhere in this domain.
#   - public_order_throttles: GetItem + UpdateItem (the keyed idempotency/
#     throttle window writes; the table has no GSIs).
#   - accounts, catalogs, campaigns, profiles, shares: read-only
#     (GetItem/Query/BatchGetItem) for the join/redeem authorization reads —
#     the caller's account, the catalog a unit campaign sells from, and the
#     profile/campaign/share rows a join links — plus their GSIs.
#   - campaigns: PutItem + ConditionCheckItem ONLY, for the one-click join's
#     seller-campaign writes: the provisioned campaign row's PutItem and the
#     ConditionCheckItem that refuses to bind a membership to a campaign that
#     vanished or deactivated since it was read (joinUnitCampaign without a
#     campaignId creates the profile's seller campaign, #331).
#   - profiles: UpdateItem ONLY, for the provisioned campaign's
#     latestCampaignId pointer stamp (#331) — never a whole-item PutItem.
#     No other unit-operations handler writes these tables, and no index arns
#     are needed for writes.
#   - unit_campaign_ledger: read-only (GetItem/Query/BatchGetItem) so
#     removeUnitCampaignMembership can check the SCOUT_COMMIT# and EVENT#
#     ledger rows the membership release guards on — plus its GSIs.
#
# S3 scope: unit payment-method QR codes live under
# payment-qr-codes/units/<unitId>/ in the exports bucket. request-qr-upload
# returns a pre-signed POST URL: S3 authorizes pre-signed requests against
# the SIGNING principal's policy at request time (#353), so the role must
# hold s3:PutObject on the prefix; the confirm step HEADs the uploaded object
# (s3:GetObject covers HeadObject) and deletes the replaced object; the
# delete step deletes the stored object. The prefix is unit-scoped.

locals {
  unit_ops_write_table_keys = ["units"]
  # SHOULD-5: unit_campaign_ledger joins the read-only set so
  # removeUnitCampaignMembership can check the SCOUT_COMMIT# and EVENT# ledger
  # rows the membership release guards on (no write action is granted here -
  # the ledger writes belong to the inventory/order domains).
  unit_ops_read_table_keys  = ["accounts", "catalogs", "campaigns", "profiles", "shares", "unit_campaign_ledger"]
  unit_ops_write_arns       = [for k in local.unit_ops_write_table_keys : var.dynamodb_table_arns[k]]
  unit_ops_write_index_arns = [for arn in local.unit_ops_write_arns : "${arn}/index/*"]
  unit_ops_read_arns        = [for k in local.unit_ops_read_table_keys : var.dynamodb_table_arns[k]]
  unit_ops_read_index_arns  = [for arn in local.unit_ops_read_arns : "${arn}/index/*"]
}

resource "aws_iam_role" "lambda_unit_ops_execution" {
  name = "${var.name_prefix}-lambda-unit-ops-exec${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_unit_ops_basic" {
  role       = aws_iam_role.lambda_unit_ops_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_unit_ops_dynamodb" {
  # The units table: full CRUD, the condition-check action for the
  # optimistic-lock writes, BatchGetItem, and Query on the table and its
  # GSIs. No Scan.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.unit_ops_write_arns, local.unit_ops_write_index_arns)
  }

  # The idempotency/throttle window table: keyed GetItem + UpdateItem. The
  # table has no GSIs, so there are no index arns here.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
    resources = [var.dynamodb_table_arns["public_order_throttles"]]
  }

  # The one-click join's seller-campaign writes, split per table so neither
  # grant covers the other's action: campaigns carries the provisioned
  # campaign row's PutItem and the ConditionCheckItem that refuses to bind a
  # membership to a campaign that vanished or deactivated since it was read;
  # profiles carries ONLY the latestCampaignId stamp's UpdateItem (#331) —
  # never a whole-item PutItem. No index arns on either: both writes key the
  # base tables.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:PutItem", "dynamodb:ConditionCheckItem"]
    resources = [var.dynamodb_table_arns["campaigns"]]
  }

  statement {
    effect    = "Allow"
    actions   = ["dynamodb:UpdateItem"]
    resources = [var.dynamodb_table_arns["profiles"]]
  }

  # Read-only joins for the authorization reads, plus their GSIs.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.unit_ops_read_arns, local.unit_ops_read_index_arns)
  }
}

resource "aws_iam_role_policy" "lambda_unit_ops_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_unit_ops_execution.id
  policy = data.aws_iam_policy_document.lambda_unit_ops_dynamodb.json
}

data "aws_iam_policy_document" "lambda_unit_ops_s3" {
  # KICS flags scoped s3:GetObject as potential data exfiltration; the keys
  # are unit-scoped and ownership-validated in code, so this is expected
  # access, not exfiltration (same treatment as the #353 payment role).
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
}

resource "aws_iam_role_policy" "lambda_unit_ops_s3" {
  name   = "s3-unit-qr-codes"
  role   = aws_iam_role.lambda_unit_ops_execution.id
  policy = data.aws_iam_policy_document.lambda_unit_ops_s3.json
}

# =============================================================================
# Lambda Inventory & Order Operations Domain Execution Role (Show & Sell slice 3A)
# =============================================================================
#
# Fourth scoped per-domain execution role, reusing the wiring pattern #351
# established (the lambda module's lambda_domain_role_arns map). Assigned to
# the inventory/order-domain handlers:
#   - inventory-operations (handlers.inventory_operations.lambda_handler)
#   - order-operations     (handlers.order_operations.lambda_handler)
#
# DynamoDB scope (no Scan anywhere in this domain):
#   - unit_campaign_ledger, orders: full CRUD plus ConditionCheckItem (the
#     optimistic-lock and idempotency writes carry version conditions) and
#     BatchGetItem, with Query on the tables and their GSIs — the ledger
#     positions/custody rows, the movement log, and the order rows plus their
#     fulfillment records.
#   - campaigns: GetItem/UpdateItem/ConditionCheckItem/Query/BatchGetItem —
#     the fulfillment path reads and conditions on the campaign row (the
#     unit-scoped campaign's ledger pointer), no deletes.
#   - units: GetItem/ConditionCheckItem/Query/BatchGetItem — the membership and
#     access-grant proof reads plus the order-create race guard (a
#     ConditionCheckItem on the campaign's active-unit-campaign guard row); no
#     writes, no Scan.
#   - catalogs, profiles, shares, accounts: read-only
#     (GetItem/Query/BatchGetItem) for the product-name resolution and join
#     reads — plus their GSIs.
#
# No S3: neither handler touches the exports bucket. No Cognito: the handlers
# read identity from the AppSync event, never the Cognito API.

locals {
  inventory_ops_write_table_keys    = ["unit_campaign_ledger", "orders"]
  inventory_ops_campaign_table_keys = ["campaigns"]
  inventory_ops_units_table_keys    = ["units"]
  inventory_ops_read_table_keys     = ["catalogs", "profiles", "shares", "accounts"]
  inventory_ops_write_arns          = [for k in local.inventory_ops_write_table_keys : var.dynamodb_table_arns[k]]
  inventory_ops_write_index_arns    = [for arn in local.inventory_ops_write_arns : "${arn}/index/*"]
  inventory_ops_campaign_arns       = [for k in local.inventory_ops_campaign_table_keys : var.dynamodb_table_arns[k]]
  inventory_ops_campaign_index_arns = [for arn in local.inventory_ops_campaign_arns : "${arn}/index/*"]
  inventory_ops_units_arns          = [for k in local.inventory_ops_units_table_keys : var.dynamodb_table_arns[k]]
  inventory_ops_units_index_arns    = [for arn in local.inventory_ops_units_arns : "${arn}/index/*"]
  inventory_ops_read_arns           = [for k in local.inventory_ops_read_table_keys : var.dynamodb_table_arns[k]]
  inventory_ops_read_index_arns     = [for arn in local.inventory_ops_read_arns : "${arn}/index/*"]
}

resource "aws_iam_role" "lambda_inventory_ops_execution" {
  name = "${var.name_prefix}-lambda-inventory-ops-exec${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_inventory_ops_basic" {
  role       = aws_iam_role.lambda_inventory_ops_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_inventory_ops_dynamodb" {
  # The ledger and orders tables: full CRUD, the condition-check action for
  # the optimistic-lock and idempotency writes, BatchGetItem, and Query on
  # the tables and their GSIs. No Scan.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.inventory_ops_write_arns, local.inventory_ops_write_index_arns)
  }

  # The campaigns table: reads, the conditioned update the fulfillment path
  # carries, and Query/BatchGetItem — no deletes, no Scan.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:UpdateItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.inventory_ops_campaign_arns, local.inventory_ops_campaign_index_arns)
  }

  # The units table: membership and access-grant proof reads, plus the
  # ConditionCheckItem for the order-create race guard. No writes, no Scan.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.inventory_ops_units_arns, local.inventory_ops_units_index_arns)
  }

  # Read-only joins for the product-resolution and share/account lookups, plus
  # their GSIs.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.inventory_ops_read_arns, local.inventory_ops_read_index_arns)
  }
}

resource "aws_iam_role_policy" "lambda_inventory_ops_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_inventory_ops_execution.id
  policy = data.aws_iam_policy_document.lambda_inventory_ops_dynamodb.json
}

# =============================================================================
# Lambda Show & Sell Operations Domain Execution Role (slice 3B)
# =============================================================================
#
# Scoped per-domain execution role for the show-and-sell-operations handler
# (handlers.show_and_sell_operations.lambda_handler), mirroring the
# inventory-ops role's wiring pattern.
#
# DynamoDB scope (no Scan anywhere in this domain):
#   - unit_campaign_ledger: full CRUD plus ConditionCheckItem (the
#     optimistic-lock and idempotency writes carry version conditions) and
#     Query/BatchGetItem on the table and its GSIs — the event rows, slot
#     rows, signup rows, and event allocation rows.
#   - units: GetItem/ConditionCheckItem/Query/BatchGetItem — reads plus the
#     conditioned atomic active-membership checks; no writes.
#   - campaigns, catalogs, profiles, shares, orders: strictly read-only
#     (GetItem/Query/BatchGetItem) for the product-resolution, campaign, and
#     profile lookups — plus their GSIs.
#
# No S3, no Cognito: the handler reads identity from the AppSync event.

locals {
  show_sell_ops_write_table_keys      = ["unit_campaign_ledger"]
  show_sell_ops_membership_keys       = ["units"]
  show_sell_ops_read_table_keys       = ["campaigns", "catalogs", "profiles", "shares", "orders"]
  show_sell_ops_write_arns            = [for k in local.show_sell_ops_write_table_keys : var.dynamodb_table_arns[k]]
  show_sell_ops_write_index_arns      = [for arn in local.show_sell_ops_write_arns : "${arn}/index/*"]
  show_sell_ops_membership_arns       = [for k in local.show_sell_ops_membership_keys : var.dynamodb_table_arns[k]]
  show_sell_ops_membership_index_arns = [for arn in local.show_sell_ops_membership_arns : "${arn}/index/*"]
  show_sell_ops_read_arns             = [for k in local.show_sell_ops_read_table_keys : var.dynamodb_table_arns[k]]
  show_sell_ops_read_index_arns       = [for arn in local.show_sell_ops_read_arns : "${arn}/index/*"]
}

resource "aws_iam_role" "lambda_show_sell_ops_execution" {
  name = "${var.name_prefix}-lambda-show-sell-ops-exec${local.role_suffix}"

  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_iam_role_policy_attachment" "lambda_show_sell_ops_basic" {
  role       = aws_iam_role.lambda_show_sell_ops_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda_show_sell_ops_dynamodb" {
  # The ledger: full CRUD plus the condition-check action for the
  # optimistic-lock and idempotency writes, Query/BatchGetItem on the table
  # and its GSIs. No Scan.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.show_sell_ops_write_arns, local.show_sell_ops_write_index_arns)
  }

  # The units table: reads plus ConditionCheckItem for the atomic
  # active-membership checks. No writes, no Scan.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.show_sell_ops_membership_arns, local.show_sell_ops_membership_index_arns)
  }

  # Strictly read-only joins for the campaign, catalog, profile, share, and
  # order lookups, plus their GSIs. No Scan.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
    ]
    resources = concat(local.show_sell_ops_read_arns, local.show_sell_ops_read_index_arns)
  }
}

resource "aws_iam_role_policy" "lambda_show_sell_ops_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_show_sell_ops_execution.id
  policy = data.aws_iam_policy_document.lambda_show_sell_ops_dynamodb.json
}

# =============================================================================
# AppSync Service Role
# =============================================================================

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

# AppSync DynamoDB Access
data "aws_iam_policy_document" "appsync_dynamodb" {
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      # ConditionCheckItem is the IAM action for condition checks inside TransactWriteItems.
      "dynamodb:ConditionCheckItem",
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

# AppSync Lambda Invoke
# Guarded by count: when no Lambda ARNs are provided, the policy is omitted
# entirely rather than falling back to a wildcard on every Lambda in the account.
data "aws_iam_policy_document" "appsync_lambda" {
  count = length(local.lambda_invoke_arns) > 0 ? 1 : 0

  statement {
    effect  = "Allow"
    actions = ["lambda:InvokeFunction"]
    # Principle of least privilege: limit AppSync to specific Lambda functions it calls.
    # KICS recommendation: also allow qualified ARNs (":*") for versions/aliases.
    resources = local.lambda_invoke_arns
  }
}

resource "aws_iam_role_policy" "appsync_lambda" {
  count = length(local.lambda_invoke_arns) > 0 ? 1 : 0

  name   = "lambda-invoke"
  role   = aws_iam_role.appsync_service.id
  policy = data.aws_iam_policy_document.appsync_lambda[0].json
}

# =============================================================================
# Cognito SMS Role
# =============================================================================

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
  # NOTE: Cognito uses this role to publish SMS messages directly to phone numbers
  # via SNS. There is no application-managed SNS topic, so SNS SMS requires the
  # resource to remain "*". Scoping to a topic ARN is not possible here.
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

# =============================================================================
# Outputs
# =============================================================================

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

output "lambda_public_orders_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the public-orders domain (public-orders). #679 public-orders offer slice; see lambda_domain_role_arns in the lambda module."
  value       = aws_iam_role.lambda_public_orders_execution.arn
}

output "lambda_unit_ops_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the unit-operations domain (Show & Sell unit CRUD). See lambda_domain_role_arns in the lambda module."
  value       = aws_iam_role.lambda_unit_ops_execution.arn
}

output "lambda_unit_ops_execution_role_name" {
  description = "Name of the unit-operations Lambda execution role"
  value       = aws_iam_role.lambda_unit_ops_execution.name
}

output "lambda_inventory_ops_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the inventory/order-operations domain (Show & Sell slice 3A: inventory-operations, order-operations). See lambda_domain_role_arns in the lambda module."
  value       = aws_iam_role.lambda_inventory_ops_execution.arn
}

output "lambda_inventory_ops_execution_role_name" {
  description = "Name of the inventory-operations Lambda execution role"
  value       = aws_iam_role.lambda_inventory_ops_execution.name
}

output "lambda_show_sell_ops_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the show-and-sell-operations domain (Show & Sell slice 3B). See lambda_domain_role_arns in the lambda module."
  value       = aws_iam_role.lambda_show_sell_ops_execution.arn
}

output "lambda_show_sell_ops_execution_role_name" {
  description = "Name of the show-and-sell-operations Lambda execution role"
  value       = aws_iam_role.lambda_show_sell_ops_execution.name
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
