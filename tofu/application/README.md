# OpenTofu Infrastructure

This directory contains OpenTofu configurations for the KernelWorx infrastructure.

## Directory Structure

```
tofu/
├── bootstrap/              # CloudFormation for state bucket (one-time setup)
├── environments/
│   ├── dev/               # Dev environment configuration
│   ├── prod/              # Production environment configuration
│   ├── ephemeral/         # Per-PR ephemeral environment configuration
│   └── floci/             # Local Floci emulator configuration
├── modules/
│   ├── dynamodb/          # DynamoDB tables
│   ├── s3/                # S3 buckets
│   ├── iam/               # IAM roles
│   ├── cognito/           # Cognito User Pool
│   ├── lambda/            # Lambda functions
│   ├── apigateway/        # API Gateway REST API
│   ├── cloudfront/        # CloudFront distribution
│   ├── waf/               # CloudFront-scope WAF (per-IP rate limiting, #165; GitHub Actions CI exemption, #269)
│   └── certificates/      # ACM certificates
└── scripts/               # Deployment and import scripts
```

## Prerequisites

1. **OpenTofu 1.8+** installed
2. **AWS CLI** configured with appropriate credentials
3. **jq** installed for JSON processing
4. **TF_VAR_encryption_passphrase** set in root `.env` file

## Quick Start

```bash
# 1. Initialize (first time only)
cd environments/dev
./../../scripts/deploy.sh dev init

# 2. Import existing resources (first time only)
./../../scripts/import-resources.sh dev

# 3. Plan changes
./../../scripts/deploy.sh dev plan

# 4. Apply changes
./../../scripts/deploy.sh dev apply
```

## State Encryption

State files are encrypted using PBKDF2+AES-GCM with the passphrase from `TF_VAR_encryption_passphrase` environment variable.

**⚠️ IMPORTANT**: If you lose the passphrase, you cannot decrypt the state file!

## Migrated Resources

Core stack resources:
- DynamoDB tables and scoped per-domain IAM execution roles
- S3 buckets for static assets and report exports
- Lambda functions for the REST API handlers and Cognito triggers
- 1 Cognito User Pool + web Client + custom domain
- 1 API Gateway REST API
- 1 CloudFront distribution (dev/prod)
- ACM certificates and Route 53 records
- CloudWatch operational alarms (dev/prod)
