locals {
  tier_names = toset(["ui", "v1", "public"])
  primary_routes = {
    for route in values(var.domain_routes) : "${route.tier}/${route.prefix}" => route
    if route.sub_path == null
  }
  sub_routes = {
    for k, route in var.domain_routes : k => route
    if route.sub_path != null
  }
  public_primary_routes = {
    for k, route in local.primary_routes : k => route
    if route.tier == "public"
  }
  public_sub_routes = {
    for k, route in local.sub_routes : k => route
    if route.tier == "public"
  }
  public_method_paths = merge(
    {
      for k, route in local.public_primary_routes :
      "prefix:${k}" => "${trimprefix(aws_api_gateway_resource.prefix[k].path, "/")}/${aws_api_gateway_method.prefix[k].http_method}"
    },
    {
      for k, route in local.public_primary_routes :
      "proxy:${k}" => "${trimprefix(aws_api_gateway_resource.proxy[k].path, "/")}/${aws_api_gateway_method.proxy[k].http_method}"
    },
    {
      for k, route in local.public_sub_routes :
      "sub_route:${k}" => "${trimprefix(aws_api_gateway_resource.sub_route[k].path, "/")}/${aws_api_gateway_method.sub_route[k].http_method}"
    },
  )
  lambda_permissions = {
    for key, routes in {
      for route in values(var.domain_routes) : route.lambda_key => route...
    } : key => routes[0].lambda_function_name
  }
}

resource "aws_api_gateway_rest_api" "main" {
  name                     = "${var.name_prefix}-rest-${var.region_abbrev}-${var.environment}"
  description              = "KernelWorx REST v1 API (${var.environment})"
  minimum_compression_size = 1024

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
  for_each = local.primary_routes

  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_resource.tier[each.value.tier].id
  path_part   = each.value.prefix
}

resource "aws_api_gateway_resource" "proxy" {
  for_each = local.primary_routes

  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_resource.prefix[each.key].id
  path_part   = "{proxy+}"
}

resource "aws_api_gateway_resource" "sub_route" {
  for_each = local.sub_routes

  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_resource.prefix["${each.value.tier}/${each.value.prefix}"].id
  path_part   = each.value.sub_path
}

resource "aws_api_gateway_method" "prefix" {
  for_each = local.primary_routes

  rest_api_id      = aws_api_gateway_rest_api.main.id
  resource_id      = aws_api_gateway_resource.prefix[each.key].id
  http_method      = "ANY"
  authorization    = each.value.tier == "public" ? "NONE" : "COGNITO_USER_POOLS"
  authorizer_id    = each.value.tier == "public" ? null : aws_api_gateway_authorizer.cognito.id
  api_key_required = false
}

resource "aws_api_gateway_method" "proxy" {
  for_each = local.primary_routes

  rest_api_id      = aws_api_gateway_rest_api.main.id
  resource_id      = aws_api_gateway_resource.proxy[each.key].id
  http_method      = "ANY"
  authorization    = each.value.tier == "public" ? "NONE" : "COGNITO_USER_POOLS"
  authorizer_id    = each.value.tier == "public" ? null : aws_api_gateway_authorizer.cognito.id
  api_key_required = false
}

resource "aws_api_gateway_method" "sub_route" {
  for_each = local.sub_routes

  rest_api_id      = aws_api_gateway_rest_api.main.id
  resource_id      = aws_api_gateway_resource.sub_route[each.key].id
  http_method      = "ANY"
  authorization    = each.value.tier == "public" ? "NONE" : "COGNITO_USER_POOLS"
  authorizer_id    = each.value.tier == "public" ? null : aws_api_gateway_authorizer.cognito.id
  api_key_required = false
}

resource "aws_api_gateway_integration" "prefix" {
  for_each = local.primary_routes

  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = aws_api_gateway_resource.prefix[each.key].id
  http_method             = aws_api_gateway_method.prefix[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = each.value.lambda_invoke_arn
}

resource "aws_api_gateway_integration" "proxy" {
  for_each = local.primary_routes

  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = aws_api_gateway_resource.proxy[each.key].id
  http_method             = aws_api_gateway_method.proxy[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = each.value.lambda_invoke_arn
}

resource "aws_api_gateway_integration" "sub_route" {
  for_each = local.sub_routes

  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = aws_api_gateway_resource.sub_route[each.key].id
  http_method             = aws_api_gateway_method.sub_route[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = each.value.lambda_invoke_arn
}

resource "aws_api_gateway_deployment" "main" {
  rest_api_id = aws_api_gateway_rest_api.main.id

  triggers = {
    redeployment = sha1(jsonencode({
      cognito_user_pool_arn      = var.cognito_user_pool_arn
      minimum_compression_size   = aws_api_gateway_rest_api.main.minimum_compression_size
      routes                     = var.domain_routes
      authorizer_id              = aws_api_gateway_authorizer.cognito.id
      prefix_method_ids          = { for k, m in aws_api_gateway_method.prefix : k => m.id }
      proxy_method_ids           = { for k, m in aws_api_gateway_method.proxy : k => m.id }
      sub_route_method_ids       = { for k, m in aws_api_gateway_method.sub_route : k => m.id }
      prefix_integration_ids     = { for k, i in aws_api_gateway_integration.prefix : k => i.id }
      proxy_integration_ids      = { for k, i in aws_api_gateway_integration.proxy : k => i.id }
      sub_route_integration_ids  = { for k, i in aws_api_gateway_integration.sub_route : k => i.id }
      prefix_integration_uris    = { for k, i in aws_api_gateway_integration.prefix : k => i.uri }
      proxy_integration_uris     = { for k, i in aws_api_gateway_integration.proxy : k => i.uri }
      sub_route_integration_uris = { for k, i in aws_api_gateway_integration.sub_route : k => i.uri }
    }))
  }

  depends_on = [
    aws_api_gateway_integration.prefix,
    aws_api_gateway_integration.proxy,
    aws_api_gateway_integration.sub_route,
  ]

  lifecycle {
    create_before_destroy = true
  }
}

# Stage cache clusters carry a ~$14.60/mo floor and stay disabled (cost guardrail).
resource "aws_api_gateway_stage" "main" {
  rest_api_id           = aws_api_gateway_rest_api.main.id
  deployment_id         = aws_api_gateway_deployment.main.id
  stage_name            = var.stage_name
  cache_cluster_enabled = false
}

resource "aws_api_gateway_method_settings" "all" {
  count = var.enable_method_settings ? 1 : 0

  rest_api_id = aws_api_gateway_rest_api.main.id
  stage_name  = aws_api_gateway_stage.main.stage_name
  method_path = "*/*"

  settings {
    metrics_enabled        = false
    logging_level          = "OFF"
    data_trace_enabled     = false
    caching_enabled        = false
    throttling_burst_limit = var.stage_throttle_burst_limit
    throttling_rate_limit  = var.stage_throttle_rate_limit
  }

  depends_on = [aws_api_gateway_stage.main]
}

resource "aws_api_gateway_method_settings" "public" {
  for_each = var.enable_method_settings ? local.public_method_paths : {}

  rest_api_id = aws_api_gateway_rest_api.main.id
  stage_name  = aws_api_gateway_stage.main.stage_name
  method_path = each.value

  settings {
    throttling_burst_limit = var.public_throttle_burst_limit
    throttling_rate_limit  = var.public_throttle_rate_limit
    metrics_enabled        = false
    logging_level          = "OFF"
    data_trace_enabled     = false
    caching_enabled        = false
  }

  depends_on = [aws_api_gateway_stage.main, aws_api_gateway_method_settings.all]
}

resource "aws_lambda_permission" "apigateway" {
  for_each = local.lambda_permissions

  statement_id  = "AllowAPIGatewayInvoke_${substr(sha1(each.key), 0, 16)}"
  action        = "lambda:InvokeFunction"
  function_name = each.value
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.main.execution_arn}/*/*"
}
