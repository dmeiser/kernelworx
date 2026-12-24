

resource "aws_appsync_resolver" "campaign_catalog" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Campaign"
  field  = "catalog"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.check_source_catalog.function_id,
      aws_appsync_function.get_campaign_catalog.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/campaign_catalog_pipeline_resolver.js")
}

# Uses APPSYNC_JS because VTL has no rounding helper (see ADR-0008).
resource "aws_appsync_resolver" "campaign_total_orders" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Campaign"
  field       = "totalOrders"
  data_source = aws_appsync_datasource.orders.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/campaign_total_orders_resolver.js")
}

resource "aws_appsync_resolver" "campaign_total_revenue" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Campaign"
  field       = "totalRevenue"
  data_source = aws_appsync_datasource.orders.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/campaign_total_revenue_resolver.js")
}

resource "aws_appsync_resolver" "campaign_active_unit_campaign_id" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Campaign"
  field       = "activeUnitCampaignId"
  data_source = aws_appsync_datasource.unit_campaigns.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/campaign_active_unit_campaign_id_resolver.js")
}

resource "aws_appsync_resolver" "seller_profile_owner_account_id" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "SellerProfile"
  field       = "ownerAccountId"
  data_source = aws_appsync_datasource.none.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/seller_profile_owner_account_id_resolver.js")
}

resource "aws_appsync_resolver" "seller_profile_id" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "SellerProfile"
  field       = "profileId"
  data_source = aws_appsync_datasource.none.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/seller_profile_id_resolver.js")
}

resource "aws_appsync_resolver" "seller_profile_is_owner" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "SellerProfile"
  field       = "isOwner"
  data_source = aws_appsync_datasource.none.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/seller_profile_is_owner_resolver.js")
}

resource "aws_appsync_resolver" "seller_profile_permissions" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "SellerProfile"
  field       = "permissions"
  data_source = aws_appsync_datasource.shares.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/seller_profile_permissions_resolver.js")
}

resource "aws_appsync_resolver" "seller_profile_latest_campaign" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "SellerProfile"
  field       = "latestCampaign"
  data_source = aws_appsync_datasource.campaigns.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/seller_profile_latest_campaign_resolver.js")
}

resource "aws_appsync_resolver" "shared_profile_latest_campaign" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "SharedProfile"
  field       = "latestCampaign"
  data_source = aws_appsync_datasource.campaigns.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/seller_profile_latest_campaign_resolver.js")
}

resource "aws_appsync_resolver" "shared_campaign_catalog" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "SharedCampaign"
  field  = "catalog"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.check_source_catalog.function_id,
      aws_appsync_function.get_shared_campaign_catalog.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/shared_campaign_catalog_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "order_fulfillments" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Order"
  field       = "fulfillments"
  data_source = aws_appsync_datasource.order_fulfillments.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/order_fulfillments_field_resolver.js")
}

# FUNC-6 read projection (ADR-0008 §3): Order.catalog resolves the Order's
# immutable originating catalog — the Unit Campaign catalog for a joined Order,
# the Scout Campaign catalog for an independent one. A joined Order priced
# against the Scout Campaign's current catalog after a removal would stale; this
# pipeline reads the originating catalog strongly consistently instead.
resource "aws_appsync_resolver" "order_catalog" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Order"
  field  = "catalog"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.resolve_order_unit_campaign_catalog.function_id,
      aws_appsync_function.resolve_order_scout_campaign_catalog.function_id,
      aws_appsync_function.fetch_order_catalog.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/order_catalog_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "share_target_account" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Share"
  field       = "targetAccount"
  data_source = aws_appsync_datasource.accounts.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/share_target_account_resolver.js")
}

resource "aws_appsync_resolver" "account_id" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Account"
  field       = "accountId"
  data_source = aws_appsync_datasource.none.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/account_id_resolver.js")
}

