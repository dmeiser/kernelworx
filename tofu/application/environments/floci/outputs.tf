output "rest_api_id" {
  description = "ID of the API Gateway REST API in Floci"
  value       = module.apigateway.rest_api_id
}

output "apigateway_invoke_url" {
  description = "Invoke URL of the REST API stage"
  value       = module.apigateway.invoke_url
}

output "cognito_user_pool_id" {
  description = "ID of the Cognito User Pool in Floci"
  value       = module.cognito.user_pool_id
}

output "cognito_client_id" {
  description = "Client ID for the Cognito User Pool web application"
  value       = module.cognito.client_id
}

output "exports_bucket" {
  description = "Name of the S3 exports bucket"
  value       = module.s3.exports_bucket_name
}

output "table_names" {
  description = "Map of DynamoDB table names in Floci"
  value       = module.dynamodb.table_names
}
