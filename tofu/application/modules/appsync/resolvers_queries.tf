# AppSync Query Resolvers

# === ACCOUNT & PROFILE QUERIES ===

# getMyAccount Pipeline (JS)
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

# getProfile Pipeline
resource "aws_appsync_resolver" "get_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "getProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.fetch_profile.function_id,
      # Step 2 of the two-phase owner check (#545): runs only for non-owners to
      # query the GSI for the profile so the share check can run.
      aws_appsync_function.fetch_profile_step2.function_id,
      aws_appsync_function.check_profile_read_auth.function_id,
    ]
  }

  request_template  = file("${local.mapping_templates_dir}/get_profile_request.vtl")
  response_template = file("${local.mapping_templates_dir}/get_profile_response.vtl")
}

# listMyProfiles Pipeline (JS)
# Batch-attaches latestCampaign to profiles carrying the denormalized
# latestCampaignId field in a single BatchGetItem per page (#331);
# unmigrated profiles fall through to the field resolver's per-item Query.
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

# listMyShares Pipeline (JS) - migrated from the list-my-shares Lambda (#334)
resource "aws_appsync_resolver" "list_my_shares" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listMyShares"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.query_my_shares.function_id,
      aws_appsync_function.batch_get_shared_profiles.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_my_shares_pipeline_resolver.js")
}

# listCatalogsInUse (Lambda)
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

# === CAMPAIGN QUERIES ===

# getCampaign Pipeline
resource "aws_appsync_resolver" "get_campaign" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "getCampaign"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.query_campaign.function_id,
      aws_appsync_function.verify_profile_read_access.function_id,
      # Step 2 of the two-phase owner check (#508): runs only for non-owners to
      # query the GSI for the profile so the share check can run.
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

# listCampaignsByProfile Pipeline
# Last step batch-resolves every campaign's catalog in one BatchGetItem
# instead of one GetItem per campaign via the field resolver (#332).
resource "aws_appsync_resolver" "list_campaigns_by_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listCampaignsByProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.verify_profile_read_access.function_id,
      # Step 2 of the two-phase owner check (#508).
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

# === PUBLIC ORDER SETTINGS QUERIES (#679 rev 7, campaign-keyed) ===

# getCampaignPublicOrderSettings Pipeline. Rev 7 keys the public-order settings
# by campaign, so the pipeline starts by locating the campaign (the base table
# is keyed {profileId, campaignId} and the client only knows the campaign id),
# then authorizes through the campaign's own profileId with the two-phase
# write-access pair (#438: ownership comes from the strongly consistent
# base-table read, never the eventually-consistent GSI), refuses everyone but the
# profile owner, and finally re-reads the campaign consistently so the settings
# the owner just saved are what comes back rather than a lagging GSI projection.
resource "aws_appsync_resolver" "get_campaign_public_order_settings" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "getCampaignPublicOrderSettings"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      # CampaignsDS GSI locator: campaignId -> profileId, for the pair below.
      aws_appsync_function.locate_campaign_public_settings.function_id,
      # Two-phase owner check (#438) over the campaign's own profileId.
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      # Gate: isOwner === true, else FORBIDDEN (share collaborators included).
      aws_appsync_function.verify_public_settings_owner.function_id,
      # CampaignsDS consistent read: the publicOrders map, the counter, and the
      # campaign's name and active state, all off one item.
      aws_appsync_function.lookup_campaign_public_settings.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/get_campaign_public_order_settings_pipeline_resolver.js")
}

# === ORDER QUERIES ===

# getOrder Pipeline
resource "aws_appsync_resolver" "get_order" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "getOrder"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.query_order.function_id,
      aws_appsync_function.verify_profile_read_access.function_id,
      # Step 2 of the two-phase owner check (#508).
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

# listOrdersByCampaign Pipeline
resource "aws_appsync_resolver" "list_orders_by_campaign" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listOrdersByCampaign"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.lookup_campaign_for_orders.function_id,
      aws_appsync_function.verify_profile_read_access.function_id,
      # Step 2 of the two-phase owner check (#508).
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

# === SHARE & INVITE QUERIES ===

# listSharesByProfile Pipeline
resource "aws_appsync_resolver" "list_shares_by_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listSharesByProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      # #547: two-phase owner check (#438) - the strongly consistent base-table
      # GetItem decides ownership; the GSI runs only for non-owners. This was
      # previously the pre-#438 verify_profile_write_or_owner single-step GSI
      # read, which authorized off the eventually-consistent GSI.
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

# listInvitesByProfile Pipeline
resource "aws_appsync_resolver" "list_invites_by_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "listInvitesByProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      # #547: two-phase owner check (#438), same as listSharesByProfile - ownership
      # is decided by the strongly consistent base-table GetItem, never the GSI.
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

# === CATALOG QUERIES ===

# getCatalog (VTL)
resource "aws_appsync_resolver" "get_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "getCatalog"
  data_source = aws_appsync_datasource.catalogs.name

  request_template  = file("${local.mapping_templates_dir}/get_catalog_request.vtl")
  response_template = file("${local.mapping_templates_dir}/get_catalog_response.vtl")
}

# listManagedCatalogs (JS)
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

# listMyCatalogs (JS)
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

# === SHARED CAMPAIGN QUERIES ===

# getSharedCampaign (VTL)
resource "aws_appsync_resolver" "get_shared_campaign" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "getSharedCampaign"
  data_source = aws_appsync_datasource.shared_campaigns.name

  request_template  = file("${local.mapping_templates_dir}/get_shared_campaign_request.vtl")
  response_template = file("${local.mapping_templates_dir}/get_shared_campaign_response.vtl")
}

# listMySharedCampaigns Pipeline (#332)
# Batch-resolves every shared campaign's catalog in one BatchGetItem instead
# of one GetItem per campaign via the field resolver.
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

# findSharedCampaigns Pipeline (#332)
# Batch-resolves every shared campaign's catalog in one BatchGetItem instead
# of one GetItem per campaign via the field resolver.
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

# === REPORTING QUERIES ===

# getUnitReport (Lambda)
resource "aws_appsync_resolver" "get_unit_report" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Query"
  field       = "getUnitReport"
  data_source = aws_appsync_datasource.unit_reporting.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}


# === PAYMENT METHODS QUERIES ===

# myPaymentMethods Pipeline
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
      # Batch-sign all QR URLs in one Lambda invocation (last step; #330)
      aws_appsync_function.batch_qr_urls.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/my_payment_methods_pipeline_resolver.js")
}

# paymentMethodsForProfile Pipeline
resource "aws_appsync_resolver" "payment_methods_for_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Query"
  field  = "paymentMethodsForProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.fetch_profile.function_id,
      # Step 2 of the two-phase owner check (#545): runs only for non-owners to
      # query the GSI for the profile so the share check can run.
      aws_appsync_function.fetch_profile_step2.function_id,
      aws_appsync_function.check_payment_methods_access.function_id,
      aws_appsync_function.get_owner_payment_methods.function_id,
      aws_appsync_function.filter_payment_methods_by_access.function_id,
      # Batch-sign all QR URLs in one Lambda invocation (last step; #330)
      aws_appsync_function.batch_qr_urls.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/payment_methods_for_profile_pipeline_resolver.js")
}

# === ADMIN QUERIES ===

# adminListUsers (Lambda)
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

# adminSearchUser (Lambda)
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

# adminGetUserProfiles (Lambda)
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

# adminGetUserCatalogs (Lambda)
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

# adminGetUserCampaigns (Lambda)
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

# adminGetUserSharedCampaigns (Lambda)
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

# adminGetProfileShares (Lambda)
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

# publicGetOrderOffer (Lambda unit resolver, #679). Anonymous API-key read; the
# share token in the argument is the authorization. The offer is six datastore
# reads plus QR pre-signing, which exceeds one APPSYNC_JS function's single
# datastore call, so it is a Lambda, not a pipeline. The handler dispatches on
# info.fieldName; identity is null under API_KEY and is never read.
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

# publicGetOrderReceipt (Lambda unit resolver, #679). The second field on the
# same public-orders Lambda: the receipt read is one strongly consistent orders
# GetItem, and the per-order receipt token in the argument is the capability.
# Unknown campaign/suffix, absent or mismatched token, and a campaign mismatch
# all answer the identical NOT_FOUND.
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

# === SHOW & SELL — UNIT TENANT QUERIES (Stage 1, §1.5.6 / §1.7) ===============
# All nine Stage 1 Unit reads run on the unit-operations Lambda through one
# data source: each query needs the same Unit Admin grant lookup as the
# mutations, so splitting the reads out would put tenant isolation in two
# places. lambda_unit_resolver.js is the module's standard direct Lambda
# invoker (#337 payload, #329 structured errors). The handler refuses any
# fieldName it does not own, so an unwired SDL field fails closed.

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

# Stage 2 inventory reads (§2.2.4). Same UnitOperationsDS unit resolver as the
# Stage 1 Unit reads: tenant isolation and the Unit Admin check live in the one
# handler, so a new read is a new field name in its router, not a new data source.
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

# Stage 2 Scout custody reads (§2.3.3). Same unit resolver on the same UnitOperationsDS
# data source as every other Unit/inventory field: the tenant check and the Profile
# share check are in the handler, so a new read only adds a field name to its router.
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

# Stage 3 §2.4.5: one Order's full fulfillment audit, administrative fields and all,
# on the same unit resolver and data source as every other Unit field. Kept separate
# from the Order.fulfillments field resolver because the two answers are different on
# purpose: this one is the Unit Admin's audit trail, that one is the participant-safe
# projection with the actor and movement ids removed (§10.2).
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

# Stage 3 §2.6.3: the individual Orders a Unit Admin fulfills, read by the Order's
# immutable origin instead of by Profile ownership. The legacy listOrdersByCampaign and
# getOrder pipelines authorize Profile ownership and READ shares only, so the admin who
# owes the stock those Orders sold sees an empty list through them. Same unit resolver and
# same data source as every other Unit field: the tenant check lives in the one handler
# that enforces it, so a new read only adds a field name to its router.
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

# Stage 3.1 §3.1.5: the two administrative event reads and the two participant
# opportunity reads. Same unit resolver and same UnitOperationsDS as every other
# Unit field — the Unit Admin check, the Profile share check, and the tenancy that
# comes off the event or campaign row all live in the one handler, so a new read
# adds a field name to its router and nothing else. The participant reads are
# separate resolver bindings from the administrative one because they answer
# different types: `showAndSell`/`showAndSells` return `ShowAndSellAdmin` with
# allocations, stock quantities, audit actors and finalization pointers, while
# `unitCampaignOpportunities`/`showAndSellOpportunity` return the participant-safe
# projection with none of that on it (SEC-04). Keeping them apart is what makes
# "a Scout cannot read stock through the event API" a fact about the deployed
# surface rather than a filter inside one payload.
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

# Show & Sell We Owe obligation reads (checklist §4.4.4). Both ride the unit_operations
# Lambda, which is where the Unit Admin check and the tenant scoping live: the schema
# authorizes nothing on its own, so a We Owe read with no resolver would be readable by
# every signed-in account.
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

# Wave 7.1 §2.5.1/§2.5.2: the raw Order-line reporting reads the browser report engine
# assembles Seller Report, Order Details, and Council Needs from. Same unit resolver and
# same data source as every other Unit field: the tenant check and the participant
# projection are enforced in the one handler, and the orders table is already inside that
# handler's table closure for unitScoutCampaignOrders, so these two add no new grant.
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
