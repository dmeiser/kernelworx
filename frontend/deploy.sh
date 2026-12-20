#!/bin/bash

set -e

ENVIRONMENT="${ENVIRONMENT:-dev}"
REGION="${AWS_REGION:-us-east-1}"

echo "🚀 Deploying Frontend"
echo "   Environment: ${ENVIRONMENT}"
echo "   Region: ${REGION}"
echo ""

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

TOFU_DIR="$SCRIPT_DIR/../tofu/application/environments/$ENVIRONMENT"

tofu_output() {
    local key="$1"
    (cd "$TOFU_DIR" && tofu output -raw "$key" 2>/dev/null) || echo ""
}

echo "📡 Fetching configuration from OpenTofu outputs..."

USER_POOL_ID=$(tofu_output cognito_user_pool_id)
CLIENT_ID=$(tofu_output cognito_client_id)
COGNITO_DOMAIN=$(tofu_output cognito_domain)
S3_BUCKET=$(tofu_output static_assets_bucket)
CF_DISTRIBUTION=$(tofu_output cloudfront_distribution_id)
APPSYNC_API_URL=$(tofu_output appsync_api_url)
APPSYNC_API_KEY=$(tofu_output appsync_api_key)
SITE_URL=$(tofu_output site_url)

if [ -z "$USER_POOL_ID" ] || [ "$USER_POOL_ID" == "None" ]; then
    POOL_NAME="kernelworx-users-ue1-${ENVIRONMENT}"
    USER_POOL_ID=$(aws cognito-idp list-user-pools --max-results 50 \
        --query "UserPools[?Name=='$POOL_NAME'].Id | [0]" \
        --output text \
        --region "$REGION" 2>/dev/null || echo "")
fi

if [ -z "$CLIENT_ID" ] || [ "$CLIENT_ID" == "None" ]; then
    # Never use --max-results 1; dev pool has multiple clients (ADR-0005).
    # shellcheck disable=SC2016  # JMESPath literal: the backticks are aws CLI syntax, not shell command substitution
    CLIENT_ID=$(aws cognito-idp list-user-pool-clients \
        --user-pool-id "$USER_POOL_ID" \
        --query 'UserPoolClients[?ClientName==`KernelWorx-Web`].ClientId | [0]' \
        --output text \
        --region "$REGION" 2>/dev/null || echo "")
fi

if [ -z "$COGNITO_DOMAIN" ] || [ "$COGNITO_DOMAIN" == "None" ]; then
    COGNITO_DOMAIN=$(aws cognito-idp describe-user-pool \
        --user-pool-id "$USER_POOL_ID" \
        --query 'UserPool.CustomDomain' \
        --output text \
        --region "$REGION" 2>/dev/null || echo "")
fi

if [ -z "$S3_BUCKET" ] || [ "$S3_BUCKET" == "None" ]; then
    S3_BUCKET="kernelworx-static-ue1-${ENVIRONMENT}"
fi

if [ -z "$CF_DISTRIBUTION" ] || [ "$CF_DISTRIBUTION" == "None" ]; then
    if [ "$ENVIRONMENT" == "prod" ]; then
        SITE_ALIAS="kernelworx.app"
    else
        SITE_ALIAS="${ENVIRONMENT}.kernelworx.app"
    fi
    CF_DISTRIBUTION=$(aws cloudfront list-distributions \
        --query "DistributionList.Items[?contains(Aliases.Items, '$SITE_ALIAS')].Id | [0]" \
        --output text 2>/dev/null || echo "")
fi

if [ "$ENVIRONMENT" == "prod" ]; then
    SITE_DOMAIN="kernelworx.app"
else
    SITE_DOMAIN="${ENVIRONMENT}.kernelworx.app"
fi

if [ -z "$APPSYNC_API_URL" ] || [ "$APPSYNC_API_URL" == "None" ]; then
    API_NAME="kernelworx-api-ue1-${ENVIRONMENT}"
    APPSYNC_API_URL=$(aws appsync list-graphql-apis \
        --query "graphqlApis[?name=='$API_NAME'].uris['GRAPHQL'] | [0]" \
        --output text \
        --region "$REGION" 2>/dev/null || echo "")
fi

if [ -z "$SITE_URL" ] || [ "$SITE_URL" == "None" ]; then
    SITE_URL="https://${SITE_DOMAIN}"
fi

if [ -z "$USER_POOL_ID" ] || [ "$USER_POOL_ID" == "None" ]; then
    echo "❌ Error: Could not find Cognito User Pool"
    exit 1
fi

if [ -z "$CLIENT_ID" ] || [ "$CLIENT_ID" == "None" ]; then
    echo "❌ Error: Could not find the KernelWorx-Web Cognito App Client in pool $USER_POOL_ID"
    exit 1
fi

if [ -z "$CF_DISTRIBUTION" ] || [ "$CF_DISTRIBUTION" == "None" ]; then
    echo "❌ Error: Could not find CloudFront distribution"
    exit 1
fi

if ! aws s3api head-bucket --bucket "$S3_BUCKET" 2>/dev/null; then
    echo "❌ Error: S3 bucket $S3_BUCKET does not exist"
    exit 1
fi

echo "   User Pool ID: $USER_POOL_ID"
echo "   Client ID: $CLIENT_ID"
echo "   Cognito Domain: $COGNITO_DOMAIN"
echo "   S3 Bucket: $S3_BUCKET"
echo "   CloudFront Distribution: $CF_DISTRIBUTION"
echo "   Site URL: $SITE_URL"
echo "   API Endpoint: $APPSYNC_API_URL"

echo ""
echo "📝 Generating .env.production file..."

cat > .env.production << EOF
# Intentionally unset so deployed app uses same-origin /graphql (ADR-0004).
VITE_APPSYNC_REGION=${REGION}
VITE_APPSYNC_API_KEY=${APPSYNC_API_KEY}

VITE_COGNITO_USER_POOL_ID=${USER_POOL_ID}
VITE_COGNITO_USER_POOL_CLIENT_ID=${CLIENT_ID}
# Intentionally unset so deployed app uses login.<site-host> (ADR-0004).

VITE_OAUTH_REDIRECT_SIGNIN=${SITE_URL}
VITE_OAUTH_REDIRECT_SIGNOUT=${SITE_URL}
EOF

cp .env.production .env

echo "   .env.production file updated"

echo ""
echo "🔨 Building frontend..."
npm run build

cat >> .env << EOF
VITE_APPSYNC_ENDPOINT=${APPSYNC_API_URL}
VITE_COGNITO_DOMAIN=${COGNITO_DOMAIN}
EOF

echo ""
echo "☁️  Uploading to S3..."
# Omit --delete so open tabs with cached index.html keep fetching old hashed chunks.
aws s3 sync dist "s3://${S3_BUCKET}" --region "$REGION"

echo ""
echo "🔄 Invalidating CloudFront cache..."
INVALIDATION_ID=$(aws cloudfront create-invalidation \
    --distribution-id "$CF_DISTRIBUTION" \
    --paths "/*" \
    --query "Invalidation.Id" \
    --output text)

echo "   Invalidation ID: $INVALIDATION_ID"

DEPLOY_TIME=$(date '+%Y-%m-%d %H:%M:%S %Z')

echo ""
echo "✅ Deployment complete!"
echo ""
echo "   Site URL: ${SITE_URL}"
echo "   CloudFront invalidation may take 1-2 minutes to complete."
echo "   Deployed at: ${DEPLOY_TIME}"
echo ""
