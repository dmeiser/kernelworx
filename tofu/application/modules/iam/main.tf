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
# #326 chunks reuse. Assigned to the campaign-domain handlers via the lambda
# module's domain-role map (lambda_domain_role_arns):
#   - delete-campaign-orders (handlers/campaign_operations.py)
#   - unit-reporting (handlers/campaign_reporting.py)
#
# DynamoDB scope was verified against the handler source (including the shared
# auth helpers in src/utils/auth.py):
#   - campaigns: Query on campaignId-index / unitCampaignKey-index, GetItem
#   - orders:    Query, GetItem, and one conditional DeleteItem per Order (the
#                fulfillmentVersion-pinned parent delete of the ARCH-1 lifecycle)
#   - order_fulfillments: Query + BatchWriteItem deletes (the children-first sweep of
#                each deleted Order's history)
#   - profiles:  Query / BatchGetItem via auth helpers (owner/share checks)
#   - shares:    GetItem / BatchGetItem via auth helpers
#
# Read-only actions where the handlers only read; the writes are BatchWriteItem scoped to
# the fulfillment table (the boto3 resource-style batch_writer issues BatchWriteItem,
# which cannot be restricted to delete-only at the IAM action level) plus DeleteItem on
# the orders table, where the delete must carry a condition a batch cannot express. No
# S3, CloudFront, or Cognito permissions: neither handler touches those services. The
# monolithic shared role was retired in #355 (chunk 5), the final chunk of the #326 split.

locals {
  # `order_fulfillments` is here because deleting a campaign's Orders takes their
  # fulfillment history with it (ARCH-1, children-first): the sweep reads each Order's
  # partition on the BASE table -- an index read cannot be strongly consistent, and a
  # stale index can miss a fulfillment committed moments before the delete -- and
  # batch-deletes the rows that read names.
  campaign_table_keys = ["campaigns", "orders", "profiles", "shares", "order_fulfillments"]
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

  # The fulfillment-history sweep (delete-campaign-orders) uses the resource-style
  # batch_writer, which issues BatchWriteItem deletes. Scoped to the fulfillment history
  # the Orders own: an Order deleted without its records strands append-only history
  # that the reversal and audit surfaces can no longer reach, next to inventory
  # movements that already moved stock (ARCH-1). The Orders themselves are NOT in this
  # statement: they go one at a time by conditional DeleteItem, below.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:BatchWriteItem"]
    resources = [var.dynamodb_table_arns["order_fulfillments"]]
  }

  # The Order row itself goes one at a time, by a conditional DeleteItem pinned to the
  # Order's fulfillmentVersion (ARCH-1 recovery): the pin is what makes a delete unsafe
  # when a fulfillment lands during the history sweep, and a failed pin leaves the Order
  # readable so the next cascade run still knows that partition needs cleanup. A batch
  # delete cannot carry that condition, so the parent row is deleted with it and the
  # children stay batched.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:DeleteItem"]
    resources = [var.dynamodb_table_arns["orders"]]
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
#     (profileId-index) and campaigns; one conditioned DeleteItem per Order (the
#     fulfillmentVersion pin of the ARCH-1 lifecycle) plus batch_writer deletes of
#     that Order's fulfillment history; strongly consistent GetItem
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
  # `order_fulfillments`: the cascade deletes each Order's fulfillment history in the
  # same step that deletes the Order itself (ARCH-1, children-first), reading the Order's
  # partition on the base table because an index read cannot be strongly consistent.
  profile_sharing_table_keys = ["profiles", "shares", "invites", "campaigns", "orders", "order_fulfillments"]
  profile_sharing_table_arns = [for k in local.profile_sharing_table_keys : var.dynamodb_table_arns[k]]
  profile_sharing_index_arns = [for arn in local.profile_sharing_table_arns : "${arn}/index/*"]

  # Tables the cascade handler's batch_writer deletes from (BatchWriteItem). Orders are
  # NOT among them: each Order goes by a conditional DeleteItem pinned to its
  # fulfillmentVersion, below, because the delete has to carry a condition the batch
  # cannot express.
  profile_sharing_batch_write_table_arns = [
    for k in ["shares", "invites", "campaigns", "order_fulfillments"] : var.dynamodb_table_arns[k]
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

  # delete-profile-cascade removes each Order of each of the profile's campaigns one at
  # a time, by a DeleteItem conditioned on the Order's fulfillmentVersion (ARCH-1
  # recovery). The condition is the retry mechanism: a fulfillment that lands while the
  # cascade is sweeping that Order's history fails the pin, the Order stays readable, and
  # the next run still knows the partition needs cleanup. Its history rows themselves stay
  # on the batch_writer below.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:DeleteItem"]
    resources = [var.dynamodb_table_arns["orders"]]
  }

  # Cascade deletes via the resource-style batch_writer, which issues
  # BatchWriteItem deletes. Scoped to exactly the tables it deletes from
  # (cannot be restricted to delete-only at the IAM action level).
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:BatchWriteItem"]
    resources = local.profile_sharing_batch_write_table_arns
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
# the account/reporting-domain handlers:
#   - request-report            (handlers/report_generation.py)
#   - list-catalogs-in-use      (handlers/list_catalogs_in_use.py)
#   - list-unit-catalogs        (handlers/list_unit_catalogs.py)
#   - list-unit-campaign-catalogs (handlers/list_unit_catalogs.py)
#
# The account-lifecycle handler delete-account (handlers/account_operations.py)
# is NOT attached here: it performs Cognito admin actions (AdminDeleteUser,
# ListUsers) and stays on the isolated admin role (#121), which takes
# precedence in the lambda module's role resolution. Issue #354 item 3.
#
# DynamoDB scope was verified against the handler source (including the shared
# helpers they invoke):
#   - request-report: Query on campaigns campaignId-index GSI, Query on the
#     orders base table (all orders for the campaign), and the single-profile
#     auth path utils.auth.check_profile_access (strongly consistent GetItem
#     on profiles base table, GetItem on shares, Query on profiles
#     profileId-index GSI). Read-only.
#   - list-catalogs-in-use: Query on the profiles base table (ownerAccountId),
#     Query on shares targetAccountId-index GSI, per-share owner re-validation
#     (#530, the #432 stale-share check) as a strongly consistent GetItem on
#     the profiles base table plus a profileId-index GSI Query for legacy
#     shares missing ownerAccountId, Query on the campaigns base table
#     (profileId). Read-only.
#   - list-unit-catalogs / list-unit-campaign-catalogs: Query on profiles
#     unitType-unitNumber-index GSI or campaigns unitCampaignKey-index GSI,
#     the batched auth path utils.auth.batch_check_profile_access
#     (BatchGetItem on profiles and shares, plus a profiles profileId-index
#     Query only for legacy shares without ownerAccountId), Query on the
#     campaigns base table, and GetItem on catalogs. Read-only.
#
# Every handler in this domain is read-only on DynamoDB: no PutItem,
# UpdateItem, DeleteItem, BatchWriteItem, or TransactWriteItems anywhere in
# the traced call chains, so the role grants only GetItem/Query/BatchGetItem.
#
# S3 scope: request-report writes the generated report under
# reports/<profileId>/<campaignId>/ in the exports bucket and returns a
# pre-signed GET URL valid for 3 hours. s3:PutObject covers the upload; the
# pre-signed download is authorized at request time against the signing
# role's policy, so the role must also hold s3:GetObject on the reports
# prefix (same reasoning as the #353 payment role's QR prefix). Scoped to
# the reports/* prefix only. No CloudFront or Cognito permissions. The
# monolithic shared role was retired in #355 (chunk 5), the final chunk of
# the #326 split.

locals {
  account_reporting_table_keys = ["profiles", "shares", "campaigns", "orders", "catalogs"]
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
}

resource "aws_iam_role_policy" "lambda_account_reporting_dynamodb" {
  name   = "dynamodb-access"
  role   = aws_iam_role.lambda_account_reporting_execution.id
  policy = data.aws_iam_policy_document.lambda_account_reporting_dynamodb.json
}

data "aws_iam_policy_document" "lambda_account_reporting_s3" {
  # request-report uploads the generated report and returns a pre-signed GET
  # URL; S3 authorizes the pre-signed request against the signing role's
  # policy at request time, so the role must hold GetObject on the reports
  # prefix. KICS flags scoped s3:GetObject as potential data exfiltration;
  # the keys are written by this same handler under reports/<profileId>/ and
  # access is ownership-validated in code, so this is expected access, not
  # exfiltration.
  # kics-scan disable-line
  statement {
    effect = "Allow"
    # kics-scan ignore-line
    actions = [
      "s3:PutObject",
      "s3:GetObject",
    ]
    resources = ["${var.exports_bucket_arn}/reports/*"]
  }
}

resource "aws_iam_role_policy" "lambda_account_reporting_s3" {
  name   = "s3-reports"
  role   = aws_iam_role.lambda_account_reporting_execution.id
  policy = data.aws_iam_policy_document.lambda_account_reporting_s3.json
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

# =============================================================================
# Unit tenant Lambda (Wave 2 §1.7 / SCOPE-1): one function serves the 19 Stage 1
# Unit/Unit Campaign operations. Scoped like every other domain role (#326).
#
# DynamoDB scope verified against the handler source including the shared
# helpers it calls, and pinned behaviorally by
# tests/unit/test_unit_tenant_role_scope.py (which records the real
# (table, action) pairs the ten mutations issue and fails on any pair this
# policy does not grant):
#   - units / unit_campaigns: the aggregate tables every Stage 1 row and
#     idempotency marker lives on — full item actions plus the transaction.
#   - public_order_throttles: GetItem/UpdateItem, the invite redemption counter,
#     plus ConditionCheckItem/TransactWriteItems for the redemption window guard.
#   - accounts / catalogs / profiles / shares / campaigns: reads (authorization,
#     display, and the join's campaign locator through campaignId-index).
#   - campaigns: one UpdateItem on the base table, the joined-scope link §8.2
#     requires in the join's transaction. The only legacy write in Stage 1.
# =============================================================================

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
  # Units aggregate: Unit metadata, admin grants, invites, payment methods, and
  # idempotency markers live on the units table and commit through conditional
  # TransactWriteItems.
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

  # The redemption throttle counter reuses the shared throttle table: one
  # atomic UpdateItem increment per failed invite redemption, TTL-expired.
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
  # The Unit payment-method QR images (checklist 4.1.2). Same three actions the
  # legacy payment role carries for its own QR prefix, and for the same reasons:
  # s3:PutObject is the browser's upload to the pre-signed POST that
  # requestUnitPaymentMethodQrUpload returns (S3 authorizes a pre-signed request
  # against the signing role's policy at request time, so the role must hold it),
  # s3:GetObject is the confirm step's HeadObject plus its one full-body read
  # (the magic numbers and the SHA-256 of those same bytes) and the download
  # URL's GET, and s3:DeleteObject is the object a replacement displaces, an
  # explicit removal, and the objects a failed earlier delete still owes. The resource is scoped to the
  # Unit QR root, not the whole payment-qr-codes prefix: the account scheme
  # payment-qr-codes/<accountId>/ belongs to the payment role, and holding it
  # here would let a Unit admin's handler delete another tenant's QR objects.
  # Every key is additionally prefix-validated in code
  # (unit_payment_models.unit_qr_key_is_mine). KICS flags any scoped
  # s3:GetObject as potential data exfiltration; this is the first-party bucket
  # this handler writes itself.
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

  # The one bucket-level grant, and it exists to keep a missing object readable.
  # S3 answers a HeadObject for a key that does not exist with 403 when the
  # caller cannot show the bucket that the key is simply absent, and the handler
  # would then report an infrastructure denial (FORBIDDEN) to a Scout who merely
  # confirmed before the browser finished its POST. ListBucket scoped to the Unit
  # QR prefixes is what lets S3 answer that question: a confirm or a download that
  # is refused HeadObject access lists the exact key, with MaxKeys set to one and
  # the key itself as the prefix, and answers present as FORBIDDEN and absent as
  # NOT_FOUND. So a real denial stays distinguishable from a missing object, and
  # the listing can never reach outside the two folders this role owns —
  # `uploads/`, which the browser's pre-signed POST writes, and `attachments/`,
  # which only the Lambda publishes to.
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

# =============================================================================
# Unit Campaign, inventory, Show & Sell, and participant-data Lambda roles
# (WORK-575): split out of the unit-operations container so each handler holds
# only the table writes its own operations perform.
# =============================================================================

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

  # The §8.2 joined-scope link on the legacy campaigns table is written in the
  # join's transaction; base table only, UpdateItem + TransactWriteItems.
  statement {
    effect    = "Allow"
    actions   = ["dynamodb:UpdateItem", "dynamodb:TransactWriteItems"]
    resources = [var.dynamodb_table_arns["campaigns"]]
  }

  # The catalog-usage delete guard (ARCH-9): createUnitCampaign increments
  # unitCampaignCount on the catalog row inside its create transaction, and
  # deleteCatalog's conditional soft delete requires that count to be zero or
  # absent, serializing both writes on the catalog item even before the
  # catalogId-index GSI has propagated. Base table only, UpdateItem only.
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

  # Reporting-only Query on the Unit Campaign order-line GSI so
  # unitCampaignOrderLines (served by inventory-operations) can seek across
  # pages instead of draining every Scout Campaign's base-table partition.
  statement {
    effect = "Allow"
    actions = [
      "dynamodb:Query",
    ]
    resources = [
      "${var.dynamodb_table_arns["orders"]}/index/unitCampaignId-orderSortKey-index",
    ]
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
  # DeleteItem on show_and_sells is for one row only: §3.3.3 lets an unused
  # slot row be deleted, conditioned on zero active signups.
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

  # Finalization writes Scout credit totals onto the Unit Campaign aggregate,
  # and moving a staffed slot deletes the old slot commitment row.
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
  # Participant-safe projections are strictly read-only: no PutItem, UpdateItem,
  # DeleteItem, ConditionCheckItem, or TransactWriteItems anywhere.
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
      # ConditionCheckItem is NOT permission to invoke TransactWriteItems
      # (docs/specs/show_sell/SHOW_AND_SELL_EXISTING_APPLICATION_IMPACT.md §4.2 IAM
      # notes). Show & Sell wave 1+ executes versioned conditional transactions
      # through direct AppSync data sources (§8 transaction boundaries), so the
      # role must hold TransactWriteItems itself; it is table/index-scoped by the
      # same resources list, and the no-Scan posture (#459) is unchanged.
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
  description = "ARN of the scoped Lambda execution role for the account/reporting domain (request-report, list-catalogs-in-use, list-unit-catalogs, list-unit-campaign-catalogs). Chunk 4 of the #326 per-domain role split; see lambda_domain_role_arns in the lambda module."
  value       = aws_iam_role.lambda_account_reporting_execution.arn
}

output "lambda_campaign_execution_role_arn" {
  description = "ARN of the scoped Lambda execution role for the campaign domain (delete-campaign-orders, unit-reporting). First entry of the #326 per-domain role split; see lambda_domain_role_arns in the lambda module."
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

output "appsync_service_role_arn" {
  description = "ARN of the AppSync service role"
  value       = aws_iam_role.appsync_service.arn
}

output "cognito_sms_role_arn" {
  description = "ARN of the Cognito SMS role"
  value       = aws_iam_role.cognito_sms.arn
  depends_on  = [aws_iam_role_policy.cognito_sms]
}
