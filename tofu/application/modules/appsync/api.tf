
resource "aws_appsync_graphql_api" "main" {
  name                = local.api_name
  authentication_type = "AMAZON_COGNITO_USER_POOLS"

  user_pool_config {
    aws_region     = var.aws_region
    default_action = "ALLOW"
    user_pool_id   = var.user_pool_id
  }

  xray_enabled = false

  query_depth_limit    = 10
  resolver_count_limit = 1000

  log_config {
    cloudwatch_logs_role_arn = aws_iam_role.appsync_logging.arn
    field_log_level          = "ERROR"
    exclude_verbose_content  = true
  }

  additional_authentication_provider {
    authentication_type = "API_KEY"
  }

  schema = file("${path.module}/../../schema/schema.graphql")

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

# AppSync caps API key expiry at 365 days; rotation runbook: docs/PUBLIC_API_KEY_RUNBOOK.md
resource "aws_appsync_api_key" "public_orders" {
  count = contains(["a", "ab"], var.public_orders_key_slots) ? 1 : 0

  api_id      = aws_appsync_graphql_api.main.id
  description = "Public orders slot A (campaign-scoped share tokens)"
  expires     = "2027-10-01T00:00:00Z"
}

resource "aws_appsync_api_key" "public_orders_rotation" {
  count = contains(["ab", "b"], var.public_orders_key_slots) ? 1 : 0

  api_id      = aws_appsync_graphql_api.main.id
  description = "Public orders rotation slot B (campaign-scoped share tokens)"
  expires     = "2027-10-01T00:00:00Z"
}

resource "aws_cloudwatch_log_group" "appsync" {
  name = "/aws/appsync/apis/${aws_appsync_graphql_api.main.id}"
  # kics-scan ignore-line -- retention IS set dynamically below; KICS only matches static values
  retention_in_days = var.environment == "prod" ? 30 : 7

}

data "aws_iam_policy_document" "appsync_logging_assume_role" {
  statement {
    actions = ["sts:AssumeRole"]
    effect  = "Allow"

    principals {
      type        = "Service"
      identifiers = ["appsync.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "appsync_logging" {
  name               = "${local.api_name}-logs"
  assume_role_policy = data.aws_iam_policy_document.appsync_logging_assume_role.json
}

data "aws_iam_policy_document" "appsync_logging" {
  statement {
    effect = "Allow"

    actions = [
      "logs:CreateLogGroup",
    ]

    resources = ["*"]
  }

  statement {
    effect = "Allow"

    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]

    resources = [
      aws_cloudwatch_log_group.appsync.arn,
      "${aws_cloudwatch_log_group.appsync.arn}:*",
    ]
  }
}

resource "aws_iam_role_policy" "appsync_logging" {
  name   = "appsync-logging"
  role   = aws_iam_role.appsync_logging.id
  policy = data.aws_iam_policy_document.appsync_logging.json
}

resource "aws_appsync_domain_name" "api" {
  count = var.api_domain != null ? 1 : 0

  domain_name     = var.api_domain
  certificate_arn = var.api_certificate_arn

  lifecycle {
    precondition {
      condition     = var.api_certificate_arn != null
      error_message = "api_certificate_arn is required when api_domain is set"
    }
    precondition {
      condition     = var.certificate_validation == null ? true : try(length(var.certificate_validation.validation_record_fqdns) > 0, false)
      error_message = "Certificate validation must complete before creating AppSync domain"
    }
  }
}

resource "aws_appsync_domain_name_api_association" "api" {
  count = var.api_domain != null ? 1 : 0

  api_id      = aws_appsync_graphql_api.main.id
  domain_name = aws_appsync_domain_name.api[0].domain_name
}
