variable "name_prefix" {
  description = "Global name prefix for API Gateway resources"
  type        = string
}

variable "environment" {
  description = "Deployment environment (e.g., dev, prod, floci)"
  type        = string
}

variable "region_abbrev" {
  description = "Short region code used in resource names (e.g., ue1)"
  type        = string
}

variable "stage_name" {
  description = "API Gateway stage name"
  type        = string
  default     = "v1"
}

variable "cognito_user_pool_arn" {
  description = "ARN of the Cognito User Pool trusted by the COGNITO_USER_POOLS authorizer"
  type        = string
}

variable "domain_routes" {
  description = "Map of domain route entries keyed by logical name; each mounts prefix and prefix/{proxy+} ANY AWS_PROXY routes"
  type = map(object({
    tier                 = string
    prefix               = string
    lambda_invoke_arn    = string
    lambda_function_name = string
  }))

  validation {
    condition     = alltrue([for route in var.domain_routes : contains(["ui", "v1", "public"], route.tier)])
    error_message = "domain_routes tier must be one of ui, v1, public."
  }
}

variable "public_throttle_burst_limit" {
  description = "Burst throttle limit applied to public method settings"
  type        = number
  default     = 20
}

variable "public_throttle_rate_limit" {
  description = "Steady-state request rate limit applied to public method settings"
  type        = number
  default     = 10
}

variable "enable_method_settings" {
  description = "Whether stage method settings (public route throttling) are created"
  type        = bool
  default     = true
}
