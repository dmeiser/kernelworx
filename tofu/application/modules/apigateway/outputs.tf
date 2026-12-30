output "rest_api_name" {
  description = "Name of the REST API"
  value       = aws_api_gateway_rest_api.main.name
}

output "rest_api_id" {
  description = "ID of the REST API"
  value       = aws_api_gateway_rest_api.main.id
}

output "rest_api_arn" {
  description = "ARN of the REST API"
  value       = aws_api_gateway_rest_api.main.arn
}

output "execution_arn" {
  description = "Execution ARN prefix for Lambda permission source_arn wiring"
  value       = aws_api_gateway_rest_api.main.execution_arn
}

output "stage_name" {
  description = "Deployed stage name"
  value       = aws_api_gateway_stage.main.stage_name
}

output "invoke_url" {
  description = "Invoke URL for the stage"
  value       = aws_api_gateway_stage.main.invoke_url
}

output "authorizer_id" {
  description = "ID of the Cognito user pool authorizer"
  value       = aws_api_gateway_authorizer.cognito.id
}

output "origin_domain_name" {
  description = "Hostname of the API Gateway stage invoke URL for a CloudFront custom origin"
  value       = replace(aws_api_gateway_stage.main.invoke_url, "/^https:\\/\\/([^\\/]+).*$/", "$1")
}

output "origin_path" {
  description = "Origin path prefix for the deployed stage"
  value       = "/${aws_api_gateway_stage.main.stage_name}"
}
