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

variable "floci_access_key" {
  type        = string
  default     = "test"
  description = "Dummy access key for the local Floci emulator only"
}

variable "floci_secret_key" {
  type        = string
  default     = "test"
  sensitive   = true
  description = "Dummy secret key for the local Floci emulator only"
}
