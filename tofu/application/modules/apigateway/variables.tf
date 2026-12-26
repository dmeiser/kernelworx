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
  description = "Map of domain route entries keyed by logical name; primary entries mount prefix and {proxy+}, sub_path entries mount an explicit child resource"
  type = map(object({
    tier                 = string
    prefix               = string
    sub_path             = optional(string, null)
    lambda_key           = string
    lambda_invoke_arn    = string
    lambda_function_name = string
  }))

  validation {
    condition     = alltrue([for route in var.domain_routes : contains(["ui", "v1", "public"], route.tier)])
    error_message = "domain_routes tier must be one of ui, v1, public."
  }

  validation {
    condition     = alltrue([for route in var.domain_routes : length(route.lambda_key) > 0])
    error_message = "domain_routes lambda_key must be non-empty."
  }

  validation {
    condition = alltrue([
      for route in var.domain_routes :
      length(route.prefix) > 0 && length(split("/", route.prefix)) == 1 &&
      (route.sub_path == null || (length(route.sub_path) > 0 && length(split("/", route.sub_path)) == 1))
    ])
    error_message = "domain_routes prefix and sub_path must be non-empty and must not contain '/'."
  }
}

variable "stage_throttle_burst_limit" {
  description = "Stage-wide burst throttle limit applied to */* method settings"
  type        = number
  default     = 100
}

variable "stage_throttle_rate_limit" {
  description = "Stage-wide steady-state rate limit applied to */* method settings"
  type        = number
  default     = 50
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
  description = "Whether stage method settings (stage-wide and public route throttling) are created"
  type        = bool
  default     = true
}
