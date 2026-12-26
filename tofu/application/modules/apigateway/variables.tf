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

  validation {
    condition = alltrue([
      for key in distinct([for route in var.domain_routes : route.lambda_key]) :
      length(distinct([for route in var.domain_routes : route.lambda_function_name if route.lambda_key == key])) == 1
    ])
    error_message = "Each domain_routes lambda_key must map to exactly one distinct lambda_function_name."
  }

  validation {
    condition     = alltrue([for route in var.domain_routes : route.sub_path != "{proxy+}"])
    error_message = "domain_routes sub_path must never be {proxy+}."
  }

  validation {
    condition = alltrue([
      for route in var.domain_routes :
      route.sub_path == null || contains(
        [for primary in var.domain_routes : "${primary.tier}/${primary.prefix}" if primary.sub_path == null],
        "${route.tier}/${route.prefix}",
      )
    ])
    error_message = "Every domain_routes sub_path entry must have a matching primary entry with the same tier and prefix."
  }

  validation {
    condition     = length(var.domain_routes) > 0
    error_message = "domain_routes must contain at least one route."
  }

  validation {
    condition = alltrue([
      for route in var.domain_routes :
      route.sub_path == null || (!strcontains(route.sub_path, "{") && !strcontains(route.sub_path, "}"))
    ])
    error_message = "domain_routes sub_path must not contain '{' or '}' path template braces."
  }

  validation {
    condition = length(distinct([
      for r in values(var.domain_routes) : [r.tier, r.prefix, r.sub_path]
    ])) == length(var.domain_routes)
    error_message = "domain_routes entries must have unique (tier, prefix, sub_path) tuples."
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
