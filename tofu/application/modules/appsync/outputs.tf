
output "api_id" {
  value       = aws_appsync_graphql_api.main.id
  description = "AppSync GraphQL API ID"
}

output "api_url" {
  value       = aws_appsync_graphql_api.main.uris["GRAPHQL"]
  description = "AppSync GraphQL API URL"
}

output "api_domain" {
  value       = var.api_domain != null ? aws_appsync_domain_name.api[0].domain_name : null
  description = "AppSync custom domain name (null when using the AWS-managed URL)"
}

output "api_arn" {
  value       = aws_appsync_graphql_api.main.arn
  description = "AppSync GraphQL API ARN"
}

# Provider marks `key` sensitive; OpenTofu requires matching sensitivity on outputs.
locals {
  active_public_orders_api_key    = var.public_orders_key_slots == "a" ? aws_appsync_api_key.public_orders[0].key : aws_appsync_api_key.public_orders_rotation[0].key
  active_public_orders_api_key_id = var.public_orders_key_slots == "a" ? aws_appsync_api_key.public_orders[0].id : aws_appsync_api_key.public_orders_rotation[0].id
}

output "api_key" {
  value       = nonsensitive(local.active_public_orders_api_key)
  description = "AppSync API key for the public-orders (@aws_api_key) fields"
}

output "api_key_id" {
  value       = local.active_public_orders_api_key_id
  description = "AppSync public-orders API key ID (for import and recovery tooling)"
}

output "api_key_expires" {
  value       = var.public_orders_key_slots == "a" ? aws_appsync_api_key.public_orders[0].expires : aws_appsync_api_key.public_orders_rotation[0].expires
  description = "RFC3339 expiry of the public-orders AppSync API key"
}
