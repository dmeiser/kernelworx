
variable "environment" {
  description = "Deployment environment (e.g., dev, prod)"
  type        = string
}

variable "region_abbrev" {
  description = "Short region code used in bucket names (e.g., ue1)"
  type        = string
}

variable "name_prefix" {
  description = "Global name prefix for S3 buckets"
  type        = string
}

variable "site_domain" {
  description = "Fully qualified site domain for CORS allowed origins (e.g., dev.kernelworx.app or kernelworx.app)"
  type        = string
}

variable "extra_cors_origins" {
  description = "Additional allowed origins for the exports bucket CORS policy (e.g. http://localhost:4173 for ephemeral environments)."
  type        = list(string)
  default     = []
}

variable "prevent_destroy" {
  description = "Set to false for ephemeral environments that must be destroyed after use."
  type        = bool
  default     = true
}

variable "force_destroy" {
  description = "Force destroy S3 buckets (including non-empty buckets). Enable for ephemeral environments."
  type        = bool
  default     = false
}

locals {
  bucket_suffix = "-${var.region_abbrev}-${var.environment}"
}

# S3 access logging disabled to minimize storage costs.
# kics-scan ignore-line
resource "aws_s3_bucket" "static" {
  bucket        = "${var.name_prefix}-static${local.bucket_suffix}"
  force_destroy = var.force_destroy

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_s3_bucket_versioning" "static" {
  bucket = aws_s3_bucket.static.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "static" {
  bucket = aws_s3_bucket.static.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
    bucket_key_enabled       = false
    blocked_encryption_types = ["SSE-C"]
  }
}

resource "aws_s3_bucket_public_access_block" "static" {
  bucket = aws_s3_bucket.static.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# S3 access logging disabled to minimize storage costs.
# kics-scan ignore-line
resource "aws_s3_bucket" "exports" {
  bucket        = "${var.name_prefix}-exports${local.bucket_suffix}"
  force_destroy = var.force_destroy

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_s3_bucket_versioning" "exports" {
  bucket = aws_s3_bucket.exports.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "exports" {
  bucket = aws_s3_bucket.exports.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
    bucket_key_enabled       = false
    blocked_encryption_types = ["SSE-C"]
  }
}

resource "aws_s3_bucket_public_access_block" "exports" {
  bucket = aws_s3_bucket.exports.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "exports" {
  bucket = aws_s3_bucket.exports.id

  rule {
    id     = "expire-old-reports"
    status = "Enabled"

    expiration {
      days = 7
    }

    filter {
      prefix = "reports/"
    }
  }

  rule {
    id     = "whole-bucket-expiration"
    status = "Enabled"

    expiration {
      expired_object_delete_marker = true
    }

    noncurrent_version_expiration {
      noncurrent_days = 7
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

data "aws_iam_policy_document" "exports_deny_insecure_transport" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.exports.arn, "${aws_s3_bucket.exports.arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "exports" {
  bucket = aws_s3_bucket.exports.id
  policy = data.aws_iam_policy_document.exports_deny_insecure_transport.json
}

resource "aws_s3_bucket_cors_configuration" "exports" {
  bucket = aws_s3_bucket.exports.id

  cors_rule {
    allowed_headers = [
      "Content-Type",
      "Content-MD5",
      "x-amz-date",
      "Authorization"
    ]
    allowed_methods = ["GET", "PUT", "POST"]
    allowed_origins = concat(
      [
        "https://${var.site_domain}",
        "https://www.${var.site_domain}"
      ],
      var.extra_cors_origins
    )
    max_age_seconds = 3600
  }
}

output "static_bucket_id" {
  description = "ID of the static assets S3 bucket"
  value       = aws_s3_bucket.static.id
}

output "static_bucket_arn" {
  description = "ARN of the static assets S3 bucket"
  value       = aws_s3_bucket.static.arn
}

output "static_bucket_regional_domain" {
  description = "Regional domain name of the static assets S3 bucket"
  value       = aws_s3_bucket.static.bucket_regional_domain_name
}

output "exports_bucket_name" {
  description = "Name of the exports S3 bucket"
  value       = aws_s3_bucket.exports.bucket
}

output "exports_bucket_arn" {
  description = "ARN of the exports S3 bucket"
  value       = aws_s3_bucket.exports.arn
}
