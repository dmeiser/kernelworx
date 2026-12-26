
terraform {
  required_version = ">= 1.8.0"

  encryption {
    key_provider "pbkdf2" "main" {
      passphrase = var.encryption_passphrase
    }

    method "aes_gcm" "main" {
      keys = key_provider.pbkdf2.main
    }

    state {
      method   = method.aes_gcm.main
      enforced = true
    }

    plan {
      method   = method.aes_gcm.main
      enforced = true
    }
  }

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.56"
    }
  }

  backend "s3" {
    bucket       = "kernelworx-dev-750620721302-tofu-state-ue1"
    key          = "bootstrap/dev/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region  = "us-east-1"
  profile = "default"

  default_tags {
    tags = {
      Project     = "kernelworx"
      Environment = "dev"
      ManagedBy   = "opentofu"
      Component   = "budgets"
    }
  }
}

data "aws_caller_identity" "current" {}

variable "encryption_passphrase" {
  type        = string
  sensitive   = true
  description = "Passphrase for state encryption (from TF_VAR_encryption_passphrase env var)"
}

module "budget" {
  source = "../../modules/budget"

  name_prefix         = "kernelworx-dev"
  budget_name         = "KernelWorxDev-Monthly"
  limit_amount        = "10.0"
  account_id          = data.aws_caller_identity.current.account_id
  alert_emails        = ["dave@repeatersolutions.com"]
  primary_alert_email = "dave@repeatersolutions.com"

  create_anomaly_monitor = true
}
