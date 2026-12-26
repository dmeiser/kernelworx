locals {
  tier_names = toset(["ui", "v1", "public"])
  route_prefixes = {
    for route in values(var.domain_routes) : "${route.tier}/${route.prefix}" => route
  }
  lambda_function_names = toset(distinct([for route in values(var.domain_routes) : route.lambda_function_name]))
}

resource "aws_api_gateway_rest_api" "main" {
  name        = "${var.name_prefix}-rest-${var.region_abbrev}-${var.environment}"
  description = "KernelWorx REST v1 API (${var.environment})"

  endpoint_configuration {
    types = ["REGIONAL"]
  }
}

resource "aws_api_gateway_authorizer" "cognito" {
  name            = "cognito-user-pool"
  type            = "COGNITO_USER_POOLS"
  rest_api_id     = aws_api_gateway_rest_api.main.id
  identity_source = "method.request.header.Authorization"
  provider_arns   = [var.cognito_user_pool_arn]
}

resource "aws_api_gateway_resource" "api" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_rest_api.main.root_resource_id
  path_part   = "api"
}

resource "aws_api_gateway_resource" "tier" {
  for_each = local.tier_names

  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_resource.api.id
  path_part   = each.value
}

resource "aws_api_gateway_resource" "prefix" {
  for_each = local.route_prefixes

  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_resource.tier[each.value.tier].id
  path_part   = each.value.prefix
}

resource "aws_api_gateway_resource" "proxy" {
  for_each = local.route_prefixes

  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_resource.prefix[each.key].id
  path_part   = "{proxy+}"
}

resource "aws_api_gateway_method" "prefix" {
  for_each = local.route_prefixes

  rest_api_id      = aws_api_gateway_rest_api.main.id
  resource_id      = aws_api_gateway_resource.prefix[each.key].id
  http_method      = "ANY"
  authorization    = each.value.tier == "public" ? "NONE" : "COGNITO_USER_POOLS"
  authorizer_id    = each.value.tier == "public" ? null : aws_api_gateway_authorizer.cognito.id
  api_key_required = false
}

resource "aws_api_gateway_method" "proxy" {
  for_each = local.route_prefixes

  rest_api_id      = aws_api_gateway_rest_api.main.id
  resource_id      = aws_api_gateway_resource.proxy[each.key].id
  http_method      = "ANY"
  authorization    = each.value.tier == "public" ? "NONE" : "COGNITO_USER_POOLS"
  authorizer_id    = each.value.tier == "public" ? null : aws_api_gateway_authorizer.cognito.id
  api_key_required = false
}

resource "aws_api_gateway_integration" "prefix" {
  for_each = local.route_prefixes

  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = aws_api_gateway_resource.prefix[each.key].id
  http_method             = aws_api_gateway_method.prefix[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = each.value.lambda_invoke_arn
}

resource "aws_api_gateway_integration" "proxy" {
  for_each = local.route_prefixes

  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = aws_api_gateway_resource.proxy[each.key].id
  http_method             = aws_api_gateway_method.proxy[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = each.value.lambda_invoke_arn
}

resource "aws_api_gateway_deployment" "main" {
  rest_api_id = aws_api_gateway_rest_api.main.id

  triggers = {
    redeployment = sha1(jsonencode({
      routes            = var.domain_routes
      authorizer_id     = aws_api_gateway_authorizer.cognito.id
      prefix_method_ids = { for k, m in aws_api_gateway_method.prefix : k => m.id }
      proxy_method_ids  = { for k, m in aws_api_gateway_method.proxy : k => m.id }
    }))
  }

  depends_on = [
    aws_api_gateway_integration.prefix,
    aws_api_gateway_integration.proxy,
  ]

  lifecycle {
    create_before_destroy = true
  }
}

# Cost guardrail: stage cache clusters have a ~$14.60/mo floor and are never enabled.
resource "aws_api_gateway_stage" "main" {
  rest_api_id           = aws_api_gateway_rest_api.main.id
  deployment_id         = aws_api_gateway_deployment.main.id
  stage_name            = var.stage_name
  cache_cluster_enabled = false
}

resource "aws_api_gateway_method_settings" "public" {
  count = var.enable_method_settings ? 1 : 0

  rest_api_id = aws_api_gateway_rest_api.main.id
  stage_name  = aws_api_gateway_stage.main.stage_name
  method_path = "*/api/public/*"

  settings {
    throttling_burst_limit = var.public_throttle_burst_limit
    throttling_rate_limit  = var.public_throttle_rate_limit
    metrics_enabled        = false
    logging_level          = "OFF"
  }
}

resource "aws_lambda_permission" "apigateway" {
  for_each = local.lambda_function_names

  statement_id  = "AllowAPIGatewayInvoke_${substr(sha1(each.value), 0, 16)}"
  action        = "lambda:InvokeFunction"
  function_name = each.value
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.main.execution_arn}/*/*"
}
