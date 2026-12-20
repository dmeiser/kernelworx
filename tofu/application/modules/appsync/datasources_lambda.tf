# AppSync Lambda Data Sources

# Lambda Data Sources - one per Lambda function that AppSync calls

resource "aws_appsync_datasource" "list_catalogs_in_use" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "ListCatalogsInUseDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["list-catalogs-in-use"]
  }
}


resource "aws_appsync_datasource" "unit_reporting" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "UnitReportingDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["unit-reporting"]
  }
}

# Wave 2 Unit tenant (§1.7 / SCOPE-1): one data source behind all 19 Stage 1
# Unit/Unit Campaign operations. The handler routes on info.fieldName, exactly
# as the public-orders router does, so tenant isolation lives in one place.
resource "aws_appsync_datasource" "unit_operations" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "UnitOperationsDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["unit-operations"]
  }
}

resource "aws_appsync_datasource" "unit_campaign_operations" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "UnitCampaignOperationsDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["unit-campaign-operations"]
  }
}

resource "aws_appsync_datasource" "inventory_operations" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "InventoryOperationsDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["inventory-operations"]
  }
}

resource "aws_appsync_datasource" "show_and_sell_operations" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "ShowAndSellOperationsDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["show-and-sell-operations"]
  }
}

resource "aws_appsync_datasource" "participant_data" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "ParticipantDataDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["participant-data"]
  }
}

resource "aws_appsync_datasource" "delete_campaign_orders" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "DeleteCampaignOrdersDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["delete-campaign-orders"]
  }
}

resource "aws_appsync_datasource" "delete_profile_cascade" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "DeleteProfileCascadeDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["delete-profile-cascade"]
  }
}


resource "aws_appsync_datasource" "delete_account" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "DeleteAccountDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["delete-account"]
  }
}

resource "aws_appsync_datasource" "transfer_ownership" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "TransferOwnershipDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["transfer-ownership"]
  }
}

resource "aws_appsync_datasource" "request_qr_upload" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "RequestQRUploadDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["request-qr-upload"]
  }
}

resource "aws_appsync_datasource" "confirm_qr_upload" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "ConfirmQRUploadDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["confirm-qr-upload"]
  }
}

resource "aws_appsync_datasource" "generate_qr_presigned_url" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "GenerateQRPresignedUrlDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["generate-qr-code-presigned-url"]
  }
}

resource "aws_appsync_datasource" "delete_qr_code" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "DeleteQRCodeDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["delete-qr-code"]
  }
}

resource "aws_appsync_datasource" "admin_operations" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "AdminOperationsDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["admin-operations"]
  }
}

# Public buyer order offer + receipt (API key auth mode, #679). One unit
# resolver per public read field, both on this Lambda; the handler dispatches
# on info.fieldName. The publicCreateOrder mutation is a separate pipeline on
# the DynamoDB datasources and does not touch this datasource.
resource "aws_appsync_datasource" "public_orders" {
  api_id           = aws_appsync_graphql_api.main.id
  name             = "PublicOrdersDS"
  type             = "AWS_LAMBDA"
  service_role_arn = var.appsync_service_role_arn

  lambda_config {
    function_arn = var.lambda_function_arns["public-orders"]
  }
}
