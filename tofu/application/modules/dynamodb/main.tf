
variable "environment" {
  description = "Deployment environment (e.g., dev, prod)"
  type        = string
}

variable "region_abbrev" {
  description = "Short region code used in table names (e.g., ue1)"
  type        = string
}

variable "name_prefix" {
  description = "Global name prefix for DynamoDB tables"
  type        = string
}

variable "enable_point_in_time_recovery" {
  description = "Enable DynamoDB point-in-time recovery (recommended for production)"
  type        = bool
  default     = false
}

variable "prevent_destroy" {
  description = "Set to false for ephemeral environments that must be destroyed after use."
  type        = bool
  default     = true
}

variable "enable_deletion_protection" {
  description = "Enable AWS deletion protection on DynamoDB tables. Disable for ephemeral environments."
  type        = bool
  default     = true
}

locals {
  table_suffix = "-${var.region_abbrev}-${var.environment}"
  tags = {
    Environment = var.environment
    ManagedBy   = "opentofu"
    Project     = var.name_prefix
  }
}

resource "aws_dynamodb_table" "accounts" {
  name                        = "${var.name_prefix}-accounts${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "accountId"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "accountId"
    type = "S"
  }

  attribute {
    name = "email"
    type = "S"
  }

  attribute {
    name = "emailSearchKey"
    type = "S"
  }

  global_secondary_index {
    name            = "email-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "email"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "emailSearchIndex"
    projection_type = "ALL"

    key_schema {
      attribute_name = "emailSearchKey"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "email"
      key_type       = "RANGE"
    }
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_dynamodb_table" "catalogs" {
  name                        = "${var.name_prefix}-catalogs${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "catalogId"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "catalogId"
    type = "S"
  }

  attribute {
    name = "ownerAccountId"
    type = "S"
  }

  attribute {
    name = "isPublicStr"
    type = "S"
  }

  attribute {
    name = "createdAt"
    type = "S"
  }

  global_secondary_index {
    name            = "ownerAccountId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "ownerAccountId"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "isPublic-createdAt-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "isPublicStr"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "createdAt"
      key_type       = "RANGE"
    }
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_dynamodb_table" "profiles" {
  name                        = "${var.name_prefix}-profiles${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "ownerAccountId"
  range_key                   = "profileId"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "ownerAccountId"
    type = "S"
  }

  attribute {
    name = "profileId"
    type = "S"
  }

  attribute {
    name = "unitType"
    type = "S"
  }

  attribute {
    name = "unitNumber"
    type = "N"
  }

  global_secondary_index {
    name            = "profileId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "profileId"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "unitType-unitNumber-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "unitType"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "unitNumber"
      key_type       = "RANGE"
    }
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_dynamodb_table" "campaigns" {
  name                        = "${var.name_prefix}-campaigns${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "profileId"
  range_key                   = "campaignId"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "profileId"
    type = "S"
  }

  attribute {
    name = "campaignId"
    type = "S"
  }

  attribute {
    name = "catalogId"
    type = "S"
  }

  attribute {
    name = "unitCampaignKey"
    type = "S"
  }

  attribute {
    name = "createdAt"
    type = "S"
  }

  global_secondary_index {
    name            = "campaignId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "campaignId"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "catalogId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "catalogId"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "unitCampaignKey-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "unitCampaignKey"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "profileId-createdAt-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "profileId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "createdAt"
      key_type       = "RANGE"
    }
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_dynamodb_table" "orders" {
  name                        = "${var.name_prefix}-orders${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "campaignId"
  range_key                   = "orderId"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "campaignId"
    type = "S"
  }

  attribute {
    name = "orderId"
    type = "S"
  }

  attribute {
    name = "unitCampaignId"
    type = "S"
  }

  attribute {
    name = "orderSortKey"
    type = "S"
  }

  global_secondary_index {
    name            = "orderId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "orderId"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "unitCampaignId-orderSortKey-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "unitCampaignId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "orderSortKey"
      key_type       = "RANGE"
    }
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_dynamodb_table" "shares" {
  name                        = "${var.name_prefix}-shares${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "profileId"
  range_key                   = "targetAccountId"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "profileId"
    type = "S"
  }

  attribute {
    name = "targetAccountId"
    type = "S"
  }

  global_secondary_index {
    name            = "targetAccountId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "targetAccountId"
      key_type       = "HASH"
    }
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_dynamodb_table" "invites" {
  name                        = "${var.name_prefix}-invites${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "inviteCode"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "inviteCode"
    type = "S"
  }

  attribute {
    name = "profileId"
    type = "S"
  }

  global_secondary_index {
    name            = "profileId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "profileId"
      key_type       = "HASH"
    }
  }

  ttl {
    attribute_name = "expiresAt"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_dynamodb_table" "shared_campaigns" {
  name                        = "${var.name_prefix}-shared-campaigns${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "sharedCampaignCode"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "sharedCampaignCode"
    type = "S"
  }

  attribute {
    name = "createdBy"
    type = "S"
  }

  attribute {
    name = "createdAt"
    type = "S"
  }

  attribute {
    name = "unitCampaignKey"
    type = "S"
  }

  attribute {
    name = "catalogId"
    type = "S"
  }

  global_secondary_index {
    name            = "GSI1"
    projection_type = "ALL"

    key_schema {
      attribute_name = "createdBy"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "createdAt"
      key_type       = "RANGE"
    }
  }

  global_secondary_index {
    name            = "GSI2"
    projection_type = "ALL"

    key_schema {
      attribute_name = "unitCampaignKey"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "catalogId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "catalogId"
      key_type       = "HASH"
    }
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

resource "aws_dynamodb_table" "public_order_throttles" {
  name                        = "${var.name_prefix}-public-order-throttles${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "key"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "key"
    type = "S"
  }

  ttl {
    attribute_name = "expiresAt"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

# PK: pk   ("UNIT#<unitId>" | "INVITE#<inviteCode>")
# SK: sk   ("METADATA" | "GRANT#<accountId>" | "PAYMENT#<normalizedName>" | "UNIT#<unitId>")
#   UNIT#<unitId>       / METADATA                  Unit
#   UNIT#<unitId>       / GRANT#<accountId>         UnitAccessGrant
#   UNIT#<unitId>       / PAYMENT#<normalizedName>  UnitPaymentMethod
#   INVITE#<inviteCode> / UNIT#<unitId>             UnitInvite (TTL: expiresAtEpoch)
resource "aws_dynamodb_table" "units" {
  name                        = "${var.name_prefix}-units${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  range_key                   = "sk"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  attribute {
    name = "accountId"
    type = "S"
  }

  attribute {
    name = "unitId"
    type = "S"
  }

  attribute {
    name = "createdAt"
    type = "S"
  }

  attribute {
    name = "metadataKey"
    type = "S"
  }

  global_secondary_index {
    name            = "accountId-unitId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "accountId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "unitId"
      key_type       = "RANGE"
    }
  }

  global_secondary_index {
    name            = "unitId-createdAt-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "unitId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "createdAt"
      key_type       = "RANGE"
    }
  }

  global_secondary_index {
    name            = "metadataKey-createdAt-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "metadataKey"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "createdAt"
      key_type       = "RANGE"
    }
  }

  # TTL: UnitInvite = 14 days; idempotency marker = 7 days.
  ttl {
    attribute_name = "expiresAtEpoch"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

# PK: UNIT#<unitId> | PROFILE#<profileId> | JOIN_CODE#<joinCode> | SCOUT_CAMPAIGN#<campaignId>
# SK: sk ("METADATA" | "MEMBERSHIP#<profileId>" | "COMMITMENT_GUARD"
#         | "MEMBERSHIP_GUARD" | "SHOW_AND_SELL_TOTAL")
resource "aws_dynamodb_table" "unit_campaigns" {
  name                        = "${var.name_prefix}-unit-campaigns${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  range_key                   = "sk"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  attribute {
    name = "unitId"
    type = "S"
  }

  attribute {
    name = "createdAt"
    type = "S"
  }

  attribute {
    name = "campaignId"
    type = "S"
  }

  attribute {
    name = "profileId"
    type = "S"
  }

  attribute {
    name = "unitCampaignId"
    type = "S"
  }

  attribute {
    name = "catalogId"
    type = "S"
  }

  global_secondary_index {
    name            = "unitId-createdAt-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "unitId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "createdAt"
      key_type       = "RANGE"
    }
  }

  global_secondary_index {
    name            = "campaignId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "campaignId"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "profileId-unitCampaignId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "profileId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "unitCampaignId"
      key_type       = "RANGE"
    }
  }

  global_secondary_index {
    name            = "catalogId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "catalogId"
      key_type       = "HASH"
    }
  }

  ttl {
    attribute_name = "expiresAtEpoch"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

# SK: sk ("PRODUCT#<productId>#BALANCE"                          InventoryBalance
#         | "PRODUCT#<productId>#EVENT#<showAndSellId>"          EventInventoryAllocation
#         | "PRODUCT#<productId>#CUSTODY#<profileId>"            ScoutCustodyBalance
#         | "PRODUCT#<productId>#MOVEMENT#<occurredAt>#<movementId>"  InventoryMovement (append-only))
resource "aws_dynamodb_table" "inventory" {
  name                        = "${var.name_prefix}-inventory${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  range_key                   = "sk"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  attribute {
    name = "showAndSellId"
    type = "S"
  }

  attribute {
    name = "profileId"
    type = "S"
  }

  attribute {
    name = "unitCampaignId"
    type = "S"
  }

  attribute {
    name = "movementType"
    type = "S"
  }

  attribute {
    name = "occurredAt"
    type = "S"
  }

  global_secondary_index {
    name            = "showAndSellId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "showAndSellId"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "profileId-unitCampaignId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "profileId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "unitCampaignId"
      key_type       = "RANGE"
    }
  }

  global_secondary_index {
    name            = "movementType-occurredAt-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "movementType"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "occurredAt"
      key_type       = "RANGE"
    }
  }

  ttl {
    attribute_name = "expiresAtEpoch"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

# SK: REVERSAL#<reversalOfFulfillmentId> (at-most-once)
resource "aws_dynamodb_table" "order_fulfillments" {
  name                        = "${var.name_prefix}-order-fulfillments${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  range_key                   = "sk"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  attribute {
    name = "campaignId"
    type = "S"
  }

  attribute {
    name = "createdAt"
    type = "S"
  }

  global_secondary_index {
    name            = "campaignId-createdAt-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "campaignId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "createdAt"
      key_type       = "RANGE"
    }
  }

  ttl {
    attribute_name = "expiresAtEpoch"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

# SK: sk ("METADATA"                                                      ShowAndSell
#         | "SLOT#<slotId>"                                               ShowAndSellSlot
#         | "SIGNUP#<slotId>#<profileId>"                                 ShowAndSellSignup
#         | "SALE#<saleId>"                                               current ShowAndSellSale revision
#         | "SALE#<saleId>#REVISION#<revision>"                           immutable prior-revision audit
#         | "FINALIZATION#<finalizationId>"                               ShowAndSellFinalization
#         | "FINALIZATION#<finalizationId>#RETURN#<productId>"            ReturnReconciliationLine
#         | "FINALIZATION#<finalizationId>#SALE#<saleId>"                 FinalizationSaleSnapshot
#         | "FINALIZATION#<finalizationId>#WORK#<slotId>#<profileId>"     FinalizationWorkSnapshot
#         | "CREDIT#<finalizationId>#<profileId>"                         ScoutSalesAllocation
#         | "WE_OWE#<weOweId>"                                            WeOweObligation
#         | "WE_OWE#<weOweId>#FULFILLMENT#<fulfillmentId>")               WeOweFulfillment
resource "aws_dynamodb_table" "show_and_sells" {
  name                        = "${var.name_prefix}-show-and-sells${local.table_suffix}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  range_key                   = "sk"
  deletion_protection_enabled = var.enable_deletion_protection

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  attribute {
    name = "unitCampaignId"
    type = "S"
  }

  attribute {
    name = "startAt"
    type = "S"
  }

  attribute {
    name = "saleId"
    type = "S"
  }

  attribute {
    name = "weOweId"
    type = "S"
  }

  attribute {
    name = "campaignId"
    type = "S"
  }

  attribute {
    name = "status"
    type = "S"
  }

  global_secondary_index {
    name            = "unitCampaignId-startAt-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "unitCampaignId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "startAt"
      key_type       = "RANGE"
    }
  }

  global_secondary_index {
    name            = "saleId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "saleId"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "weOweId-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "weOweId"
      key_type       = "HASH"
    }
  }

  global_secondary_index {
    name            = "campaignId-status-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "campaignId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "status"
      key_type       = "RANGE"
    }
  }

  global_secondary_index {
    name            = "unitCampaignId-status-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "unitCampaignId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "status"
      key_type       = "RANGE"
    }
  }

  ttl {
    attribute_name = "expiresAtEpoch"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = var.enable_point_in_time_recovery
  }

  server_side_encryption {
    enabled = false
  }

  tags = local.tags

  lifecycle {
    prevent_destroy = var.prevent_destroy
  }
}

output "table_arns" {
  description = "Map of all DynamoDB table ARNs"
  value = {
    accounts               = aws_dynamodb_table.accounts.arn
    catalogs               = aws_dynamodb_table.catalogs.arn
    profiles               = aws_dynamodb_table.profiles.arn
    campaigns              = aws_dynamodb_table.campaigns.arn
    orders                 = aws_dynamodb_table.orders.arn
    shares                 = aws_dynamodb_table.shares.arn
    invites                = aws_dynamodb_table.invites.arn
    shared_campaigns       = aws_dynamodb_table.shared_campaigns.arn
    public_order_throttles = aws_dynamodb_table.public_order_throttles.arn
    units                  = aws_dynamodb_table.units.arn
    unit_campaigns         = aws_dynamodb_table.unit_campaigns.arn
    inventory              = aws_dynamodb_table.inventory.arn
    order_fulfillments     = aws_dynamodb_table.order_fulfillments.arn
    show_and_sells         = aws_dynamodb_table.show_and_sells.arn
  }
}

output "table_names" {
  description = "Map of all DynamoDB table names"
  value = {
    accounts               = aws_dynamodb_table.accounts.name
    catalogs               = aws_dynamodb_table.catalogs.name
    profiles               = aws_dynamodb_table.profiles.name
    campaigns              = aws_dynamodb_table.campaigns.name
    orders                 = aws_dynamodb_table.orders.name
    shares                 = aws_dynamodb_table.shares.name
    invites                = aws_dynamodb_table.invites.name
    shared_campaigns       = aws_dynamodb_table.shared_campaigns.name
    public_order_throttles = aws_dynamodb_table.public_order_throttles.name
    units                  = aws_dynamodb_table.units.name
    unit_campaigns         = aws_dynamodb_table.unit_campaigns.name
    inventory              = aws_dynamodb_table.inventory.name
    order_fulfillments     = aws_dynamodb_table.order_fulfillments.name
    show_and_sells         = aws_dynamodb_table.show_and_sells.name
  }
}

output "accounts_table_name" {
  description = "Name of the accounts DynamoDB table"
  value       = aws_dynamodb_table.accounts.name
}

output "catalogs_table_name" {
  description = "Name of the catalogs DynamoDB table"
  value       = aws_dynamodb_table.catalogs.name
}

output "profiles_table_name" {
  description = "Name of the profiles DynamoDB table"
  value       = aws_dynamodb_table.profiles.name
}

output "campaigns_table_name" {
  description = "Name of the campaigns DynamoDB table"
  value       = aws_dynamodb_table.campaigns.name
}

output "orders_table_name" {
  description = "Name of the orders DynamoDB table"
  value       = aws_dynamodb_table.orders.name
}

output "shares_table_name" {
  description = "Name of the shares DynamoDB table"
  value       = aws_dynamodb_table.shares.name
}

output "invites_table_name" {
  description = "Name of the invites DynamoDB table"
  value       = aws_dynamodb_table.invites.name
}

output "shared_campaigns_table_name" {
  description = "Name of the shared campaigns DynamoDB table"
  value       = aws_dynamodb_table.shared_campaigns.name
}

output "public_order_throttles_table_name" {
  description = "Name of the public order throttles DynamoDB table"
  value       = aws_dynamodb_table.public_order_throttles.name
}

output "units_table_name" {
  description = "Name of the units DynamoDB table"
  value       = aws_dynamodb_table.units.name
}

output "unit_campaigns_table_name" {
  description = "Name of the unit campaigns DynamoDB table"
  value       = aws_dynamodb_table.unit_campaigns.name
}

output "inventory_table_name" {
  description = "Name of the inventory DynamoDB table"
  value       = aws_dynamodb_table.inventory.name
}

output "show_and_sells_table_name" {
  description = "Name of the show and sells DynamoDB table"
  value       = aws_dynamodb_table.show_and_sells.name
}

output "order_fulfillments_table_name" {
  description = "Name of the order fulfillments DynamoDB table"
  value       = aws_dynamodb_table.order_fulfillments.name
}
