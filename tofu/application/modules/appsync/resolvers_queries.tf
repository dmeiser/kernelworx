

resource "aws_appsync_resolver" "get_my_account" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "getMyAccount"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.get_my_account_exact.function_id,
      aws_appsync_function.ensure_my_account_exists.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/get_my_account_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "get_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "getProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.fetch_profile.function_id,
      aws_appsync_function.fetch_profile_step2.function_id,
      aws_appsync_function.check_profile_read_auth.function_id,
    ]
  }

  request_template  = file("${local.mapping_templates_dir}/get_profile_request.vtl")
  response_template = file("${local.mapping_templates_dir}/get_profile_response.vtl")
}

resource "aws_appsync_resolver" "list_my_profiles" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listMyProfiles"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.list_my_profiles.function_id,
      aws_appsync_function.batch_latest_campaigns.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_my_profiles_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "list_my_shares" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listMyShares"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.query_my_shares.function_id,
      aws_appsync_function.batch_get_shared_profiles.function_id,
      aws_appsync_function.batch_latest_campaigns.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_my_shares_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "list_catalogs_in_use" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "listCatalogsInUse"
  data_source = aws_appsync_datasource.list_catalogs_in_use.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "get_campaign" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "getCampaign"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.query_campaign.function_id,
      aws_appsync_function.verify_profile_read_access.function_id,
      aws_appsync_function.verify_profile_read_access_step2.function_id,
      aws_appsync_function.check_share_read_permissions.function_id,
      aws_appsync_function.return_campaign.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/get_campaign_resolver.js")
}

resource "aws_appsync_resolver" "list_campaigns_by_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listCampaignsByProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.verify_profile_read_access.function_id,
      aws_appsync_function.verify_profile_read_access_step2.function_id,
      aws_appsync_function.check_share_read_permissions.function_id,
      aws_appsync_function.query_campaigns.function_id,
      aws_appsync_function.batch_get_catalogs.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_campaigns_by_profile_resolver.js")
}

resource "aws_appsync_resolver" "get_campaign_public_order_settings" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "getCampaignPublicOrderSettings"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.locate_campaign_public_settings.function_id,
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      aws_appsync_function.verify_public_settings_owner.function_id,
      aws_appsync_function.lookup_campaign_public_settings.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/get_campaign_public_order_settings_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "get_order" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "getOrder"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.query_order.function_id,
      aws_appsync_function.verify_profile_read_access.function_id,
      aws_appsync_function.verify_profile_read_access_step2.function_id,
      aws_appsync_function.check_share_read_permissions.function_id,
      aws_appsync_function.return_order.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/get_order_resolver.js")
}

resource "aws_appsync_resolver" "list_orders_by_campaign" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listOrdersByCampaign"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.lookup_campaign_for_orders.function_id,
      aws_appsync_function.verify_profile_read_access.function_id,
      aws_appsync_function.verify_profile_read_access_step2.function_id,
      aws_appsync_function.check_share_read_permissions.function_id,
      aws_appsync_function.query_orders_by_campaign.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_orders_by_campaign_resolver.js")
}

resource "aws_appsync_resolver" "list_shares_by_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listSharesByProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      aws_appsync_function.check_write_permission.function_id,
      aws_appsync_function.query_shares.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_shares_by_profile_resolver.js")
}

resource "aws_appsync_resolver" "list_invites_by_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listInvitesByProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      aws_appsync_function.check_write_permission.function_id,
      aws_appsync_function.query_invites.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_invites_by_profile_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "get_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "getCatalog"
  data_source = aws_appsync_datasource.catalogs.name

  request_template  = file("${local.mapping_templates_dir}/get_catalog_request.vtl")
  response_template = file("${local.mapping_templates_dir}/get_catalog_response.vtl")
}

resource "aws_appsync_resolver" "list_managed_catalogs" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "listManagedCatalogs"
  data_source = aws_appsync_datasource.catalogs.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_public_catalogs_resolver.js")
}

resource "aws_appsync_resolver" "list_my_catalogs" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "listMyCatalogs"
  data_source = aws_appsync_datasource.catalogs.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_my_catalogs_resolver.js")
}

resource "aws_appsync_resolver" "get_shared_campaign" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "getSharedCampaign"
  data_source = aws_appsync_datasource.shared_campaigns.name

  request_template  = file("${local.mapping_templates_dir}/get_shared_campaign_request.vtl")
  response_template = file("${local.mapping_templates_dir}/get_shared_campaign_response.vtl")
}

resource "aws_appsync_resolver" "list_my_shared_campaigns" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listMySharedCampaigns"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.query_my_shared_campaigns.function_id,
      aws_appsync_function.batch_get_shared_campaign_catalogs.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_my_shared_campaigns_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "find_shared_campaigns" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "findSharedCampaigns"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.find_shared_campaigns_by_unit.function_id,
      aws_appsync_function.batch_get_shared_campaign_catalogs.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/find_shared_campaigns_pipeline_resolver.js")
}


resource "aws_appsync_resolver" "my_payment_methods" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "myPaymentMethods"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.get_payment_methods.function_id,
      aws_appsync_function.inject_global_payment_methods.function_id,
      aws_appsync_function.set_owner_account_id_in_stash.function_id,
      aws_appsync_function.batch_qr_urls.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/my_payment_methods_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "payment_methods_for_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "paymentMethodsForProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.fetch_profile.function_id,
      aws_appsync_function.fetch_profile_step2.function_id,
      aws_appsync_function.check_payment_methods_access.function_id,
      aws_appsync_function.get_owner_payment_methods.function_id,
      aws_appsync_function.filter_payment_methods_by_access.function_id,
      aws_appsync_function.batch_qr_urls.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/payment_methods_for_profile_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "admin_list_users" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "adminListUsers"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_search_user" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "adminSearchUser"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_get_user_profiles" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "adminGetUserProfiles"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_get_user_catalogs" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "adminGetUserCatalogs"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_get_user_campaigns" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "adminGetUserCampaigns"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_get_user_shared_campaigns" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "adminGetUserSharedCampaigns"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_get_profile_shares" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "adminGetProfileShares"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "public_order_offer" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "publicGetOrderOffer"
  data_source = aws_appsync_datasource.public_orders.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "public_order_receipt" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "publicGetOrderReceipt"
  data_source = aws_appsync_datasource.public_orders.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "my_units" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "myUnits"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unit"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_admins" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitAdmins"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_invites" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitInvites"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_payment_methods" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitPaymentMethods"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_payment_method_qr_download_url" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitPaymentMethodQrDownloadUrl"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaign_join_info" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaignJoinInfo"
  data_source = aws_appsync_datasource.unit_campaign_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaign_join_context" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaignJoinContext"
  data_source = aws_appsync_datasource.unit_campaign_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaign" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaign"
  data_source = aws_appsync_datasource.unit_campaign_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaign_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaignCatalog"
  data_source = aws_appsync_datasource.unit_campaign_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaigns" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaigns"
  data_source = aws_appsync_datasource.unit_campaign_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaign_roster" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaignRoster"
  data_source = aws_appsync_datasource.unit_campaign_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "inventory_positions" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "inventoryPositions"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "inventory_movements" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "inventoryMovements"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "scout_custody_balances" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "scoutCustodyBalances"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "my_scout_custody" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "myScoutCustody"
  data_source = aws_appsync_datasource.participant_data.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "my_scout_custody_scopes" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "myScoutCustodyScopes"
  data_source = aws_appsync_datasource.participant_data.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "order_fulfillments_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "orderFulfillments"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_scout_campaign_orders_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitScoutCampaignOrders"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSell"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sells_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSells"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaign_scope_name_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaignScopeName"
  data_source = aws_appsync_datasource.participant_data.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaign_opportunities_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaignOpportunities"
  data_source = aws_appsync_datasource.participant_data.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_opportunity_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellOpportunity"
  data_source = aws_appsync_datasource.participant_data.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "event_inventory_allocations_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "eventInventoryAllocations"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_signups_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellSignups"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "my_scout_commitments_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "myScoutCommitments"
  data_source = aws_appsync_datasource.participant_data.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_signup_calendar_data_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellSignupCalendarData"
  data_source = aws_appsync_datasource.participant_data.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "we_owe_obligation_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "weOweObligation"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "we_owe_obligations_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "weOweObligations"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_sales_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellSales"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_finalization_preview_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellFinalizationPreview"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_finalizations_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellFinalizations"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_finalization_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellFinalization"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_finalization_sale_snapshots_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellFinalizationSaleSnapshots"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_finalization_work_snapshots_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellFinalizationWorkSnapshots"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_finalization_return_lines_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellFinalizationReturnLines"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "show_and_sell_finalization_credits_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "showAndSellFinalizationCredits"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaign_credit_allocations_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaignCreditAllocations"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaign_pending_allocations_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaignPendingAllocations"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "scout_campaign_credit_allocations_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "scoutCampaignCreditAllocations"
  data_source = aws_appsync_datasource.participant_data.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "scout_campaign_pending_allocations_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "scoutCampaignPendingAllocations"
  data_source = aws_appsync_datasource.participant_data.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "unit_campaign_order_lines_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "unitCampaignOrderLines"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "scout_campaign_order_lines_query" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "scoutCampaignOrderLines"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}
