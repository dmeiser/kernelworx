variable "environment" {
  type        = string
  default     = "floci"
  description = "Environment name; fixed to floci so resources never collide with dev/prod/ephemeral"
}

variable "region_abbrev" {
  type        = string
  default     = "ue1"
  description = "Abbreviated region for resource naming"
}

variable "aws_region" {
  type        = string
  default     = "us-east-1"
  description = "AWS region name reported to the emulator"
}
