

resource "aws_appsync_resolver" "create_profile_invite" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "createProfileInvite"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.verify_profile_owner_for_invite.function_id,
      aws_appsync_function.create_invite.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/create_profile_invite_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "revoke_share" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "revokeShare"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.verify_profile_owner_for_revoke.function_id,
      aws_appsync_function.delete_share.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/revoke_share_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "delete_profile_invite" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "deleteProfileInvite"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.delete_profile_invite.function_id,
      aws_appsync_function.delete_invite_item.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/delete_profile_invite_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "share_profile_direct" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "shareProfileDirect"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.verify_profile_owner_for_share.function_id,
      aws_appsync_function.lookup_account_by_email.function_id,
      aws_appsync_function.check_existing_share.function_id,
      aws_appsync_function.create_share.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/share_profile_direct_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "redeem_profile_invite" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "redeemProfileInvite"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.lookup_invite.function_id,
      aws_appsync_function.verify_invite_owner_current.function_id,
      aws_appsync_function.check_existing_share.function_id,
      aws_appsync_function.create_share.function_id,
      aws_appsync_function.mark_invite_used.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/redeem_profile_invite_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "update_campaign" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "updateCampaign"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.lookup_campaign.function_id,
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      aws_appsync_function.check_share_permissions.function_id,
      aws_appsync_function.verify_update_catalog_access.function_id,
      aws_appsync_function.check_joined_campaign_catalog.function_id,
      aws_appsync_function.update_campaign.function_id,
      aws_appsync_function.refresh_latest_campaign_lookup.function_id,
      aws_appsync_function.refresh_latest_campaign_write.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/update_campaign_pipeline_resolver_v2.js")
}

resource "aws_appsync_resolver" "delete_campaign" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "deleteCampaign"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.lookup_campaign_for_delete.function_id,
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      aws_appsync_function.check_share_permissions.function_id,
      aws_appsync_function.delete_campaign_orders_lambda.function_id,
      aws_appsync_function.delete_campaign.function_id,
      aws_appsync_function.refresh_latest_campaign_lookup.function_id,
      aws_appsync_function.refresh_latest_campaign_write.function_id,
      aws_appsync_function.verify_campaign_delete_propagation.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/delete_campaign_pipeline_resolver_v2.js")
}

resource "aws_appsync_resolver" "create_campaign" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "createCampaign"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      aws_appsync_function.check_share_permissions.function_id,
      aws_appsync_function.lookup_shared_campaign.function_id,
      aws_appsync_function.lookup_unit_campaign_for_join.function_id,
      aws_appsync_function.verify_shared_campaign_catalog.function_id,
      aws_appsync_function.create_campaign.function_id,
      # On a keyed replay, load the persisted campaign rather than the retry body.
      aws_appsync_function.load_replayed_campaign.function_id,
      aws_appsync_function.set_profile_latest_campaign.function_id,
      aws_appsync_function.create_campaign_share.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/create_campaign_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "update_campaign_public_order_settings" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "updateCampaignPublicOrderSettings"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.locate_campaign_public_settings.function_id,
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      aws_appsync_function.verify_public_settings_owner.function_id,
      aws_appsync_function.validate_campaign_settings_write.function_id,
      aws_appsync_function.validate_public_settings_catalog.function_id,
      aws_appsync_function.write_campaign_public_order_settings.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/update_campaign_public_order_settings_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "update_order" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "updateOrder"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.lookup_order.function_id,
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      aws_appsync_function.check_share_permissions.function_id,
      aws_appsync_function.validate_payment_method_appsync.function_id,
      aws_appsync_function.get_catalog_for_update_order.function_id,
      # FUNC-6: override the Scout Campaign's current catalog with the Order's
      # immutable originating Unit Campaign catalog when the Order was sold
      # while joined (independent Orders keep the step above's catalogId).
      aws_appsync_function.get_unit_campaign_catalog_for_update_order.function_id,
      aws_appsync_function.fetch_catalog_for_update.function_id,
      aws_appsync_function.update_order.function_id,
      aws_appsync_function.sync_campaign_totals.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/update_order_pipeline_resolver_v2.js")
}

resource "aws_appsync_resolver" "delete_order" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "deleteOrder"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.lookup_order_for_delete.function_id,
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      aws_appsync_function.check_share_permissions.function_id,
      aws_appsync_function.get_order_fulfillments_for_delete.function_id,
      aws_appsync_function.delete_order.function_id,
      aws_appsync_function.sync_campaign_totals.function_id,
      aws_appsync_function.verify_order_delete_propagation.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/delete_order_pipeline_resolver_v2.js")
}

resource "aws_appsync_resolver" "create_order" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "createOrder"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.verify_profile_write_access.function_id,
      aws_appsync_function.verify_profile_write_access_step2.function_id,
      aws_appsync_function.check_share_permissions.function_id,
      aws_appsync_function.get_campaign_for_order.function_id,
      aws_appsync_function.get_campaign_strong_for_order.function_id,
      aws_appsync_function.get_membership_guard_for_order.function_id,
      aws_appsync_function.validate_payment_method_appsync.function_id,
      aws_appsync_function.get_catalog.function_id,
      aws_appsync_function.create_order.function_id,
      aws_appsync_function.sync_campaign_totals.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/create_order_pipeline_resolver.js")

  lifecycle {
    replace_triggered_by = [terraform_data.create_order_resolver_code]
  }
}

resource "aws_appsync_resolver" "create_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "createCatalog"
  data_source = aws_appsync_datasource.catalogs.name

  request_template  = file("${local.mapping_templates_dir}/create_catalog_request.vtl")
  response_template = file("${local.mapping_templates_dir}/create_catalog_response.vtl")
}

resource "aws_appsync_resolver" "update_catalog" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "updateCatalog"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.get_catalog_for_update.function_id,
      aws_appsync_function.update_catalog.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/update_catalog_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "delete_catalog" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "deleteCatalog"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.get_catalog_for_delete.function_id,
      aws_appsync_function.check_catalog_usage.function_id,
      aws_appsync_function.check_shared_campaign_usage.function_id,
      aws_appsync_function.check_unit_campaign_usage.function_id,
      aws_appsync_function.delete_catalog_fn.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/delete_catalog_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "create_seller_profile" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "createSellerProfile"
  data_source = aws_appsync_datasource.profiles.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/create_seller_profile_resolver.js")
}

resource "aws_appsync_resolver" "update_seller_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "updateSellerProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.lookup_profile_for_update.function_id,
      aws_appsync_function.update_profile.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/update_seller_profile_resolver.js")
}

resource "aws_appsync_resolver" "delete_seller_profile" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "deleteSellerProfile"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.delete_profile_cascade.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/delete_seller_profile_resolver.js")
}

resource "aws_appsync_resolver" "create_shared_campaign" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "createSharedCampaign"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.count_user_shared_campaigns.function_id,
      aws_appsync_function.get_catalog_for_shared_campaign.function_id,
      aws_appsync_function.get_account_for_shared_campaign.function_id,
      aws_appsync_function.create_shared_campaign.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/create_shared_campaign_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "update_shared_campaign" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "updateSharedCampaign"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.get_shared_campaign_for_update.function_id,
      aws_appsync_function.update_shared_campaign.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/update_shared_campaign_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "delete_shared_campaign" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "deleteSharedCampaign"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.get_shared_campaign_for_delete.function_id,
      aws_appsync_function.delete_shared_campaign.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/delete_shared_campaign_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "update_my_account" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "updateMyAccount"
  data_source = aws_appsync_datasource.accounts.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/update_my_account_resolver.js")
}

resource "aws_appsync_resolver" "delete_my_account" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "deleteMyAccount"
  data_source = aws_appsync_datasource.delete_account.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "transfer_profile_ownership" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "transferProfileOwnership"
  data_source = aws_appsync_datasource.transfer_ownership.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "update_my_preferences" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "updateMyPreferences"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.get_preferences_for_update.function_id,
      aws_appsync_function.update_my_preferences.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/update_my_preferences_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "create_payment_method" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "createPaymentMethod"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.validate_create_payment_method.function_id,
      aws_appsync_function.create_payment_method.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/create_payment_method_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "update_payment_method" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "updatePaymentMethod"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.validate_update_payment_method.function_id,
      aws_appsync_function.update_payment_method.function_id,
      aws_appsync_function.batch_qr_urls.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/update_payment_method_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "delete_payment_method" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "deletePaymentMethod"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.get_payment_method_for_delete.function_id,
      aws_appsync_function.delete_payment_method_qr_code.function_id,
      aws_appsync_function.delete_payment_method_from_prefs.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/delete_payment_method_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "delete_payment_method_qr_code" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "deletePaymentMethodQRCode"
  data_source = aws_appsync_datasource.delete_qr_code.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "request_payment_method_qr_code_upload" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "requestPaymentMethodQRCodeUpload"
  data_source = aws_appsync_datasource.request_qr_upload.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "confirm_payment_method_qr_code_upload" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "confirmPaymentMethodQRCodeUpload"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.confirm_qr_upload.function_id,
      aws_appsync_function.batch_qr_urls.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/confirm_payment_method_qr_code_upload_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "admin_reset_user_password" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "adminResetUserPassword"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_purge_user_account" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "adminPurgeUserAccount"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_delete_user_orders" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "adminDeleteUserOrders"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_delete_user_campaigns" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "adminDeleteUserCampaigns"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_delete_user_shares" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "adminDeleteUserShares"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_delete_user_profiles" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "adminDeleteUserProfiles"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "create_managed_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "createManagedCatalog"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_delete_share" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "adminDeleteShare"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

resource "aws_appsync_resolver" "admin_update_campaign_shared_code" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "adminUpdateCampaignSharedCode"
  data_source = aws_appsync_datasource.admin_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_passthrough_resolver.js")
}

# At AppSync's 10-function cap (see ADR-0008).
resource "aws_appsync_resolver" "public_create_order" {
  api_id = aws_appsync_graphql_api.main.id
  type   = "Mutation"
  field  = "publicCreateOrder"
  kind   = "PIPELINE"

  pipeline_config {
    functions = [
      aws_appsync_function.validate_public_token.function_id,
      aws_appsync_function.validate_public_token_step2.function_id,
      aws_appsync_function.throttle_public_order_create.function_id,
      aws_appsync_function.get_profile_for_public_order.function_id,
      aws_appsync_function.get_profile_for_public_order_step2.function_id,
      aws_appsync_function.get_catalog.function_id,
      aws_appsync_function.validate_payment_method_public.function_id,
      aws_appsync_function.get_membership_guard_for_order.function_id,
      aws_appsync_function.create_public_order.function_id,
      aws_appsync_function.send_public_order_emails.function_id,
    ]
  }

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/public_create_order_pipeline_resolver.js")
}

resource "aws_appsync_resolver" "create_unit" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "createUnit"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "update_unit" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "updateUnit"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "create_unit_invite" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "createUnitInvite"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "revoke_unit_invite" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "revokeUnitInvite"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "redeem_unit_invite" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "redeemUnitInvite"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "revoke_unit_access_grant" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "revokeUnitAccessGrant"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "create_unit_payment_method" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "createUnitPaymentMethod"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "update_unit_payment_method" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "updateUnitPaymentMethod"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "deactivate_unit_payment_method" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "deactivateUnitPaymentMethod"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "request_unit_payment_method_qr_upload" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "requestUnitPaymentMethodQrUpload"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "confirm_unit_payment_method_qr_upload" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "confirmUnitPaymentMethodQrUpload"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "delete_unit_payment_method_qr_code" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "deleteUnitPaymentMethodQrCode"
  data_source = aws_appsync_datasource.unit_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "create_unit_campaign" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "createUnitCampaign"
  data_source = aws_appsync_datasource.unit_campaign_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "update_unit_campaign" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "updateUnitCampaign"
  data_source = aws_appsync_datasource.unit_campaign_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "join_unit_campaign" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "joinUnitCampaign"
  data_source = aws_appsync_datasource.unit_campaign_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "remove_unit_campaign_membership" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "removeUnitCampaignMembership"
  data_source = aws_appsync_datasource.unit_campaign_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "record_inventory_receipt" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "recordInventoryReceipt"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "adjust_inventory" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "adjustInventory"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "adjust_council_on_order" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "adjustCouncilOnOrder"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "issue_stock_to_scout" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "issueStockToScout"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "return_stock_from_scout" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "returnStockFromScout"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "fulfill_individual_order_line" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "fulfillIndividualOrderLine"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "reverse_individual_order_fulfillment" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "reverseIndividualOrderFulfillment"
  data_source = aws_appsync_datasource.inventory_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "create_show_and_sell" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "createShowAndSell"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "update_show_and_sell" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "updateShowAndSell"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "update_show_and_sell_rounding_draft" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "updateShowAndSellRoundingDraft"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "finalize_show_and_sell" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "finalizeShowAndSell"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "reopen_show_and_sell" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "reopenShowAndSell"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "cancel_show_and_sell" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "cancelShowAndSell"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "assign_show_and_sell_inventory" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "assignShowAndSellInventory"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "upsert_show_and_sell_slot" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "upsertShowAndSellSlot"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "delete_show_and_sell_slot" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "deleteShowAndSellSlot"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "signup_scout_for_show_and_sell_slot" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "signupScoutForShowAndSellSlot"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "cancel_show_and_sell_signup" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "cancelShowAndSellSignup"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "confirm_show_and_sell_work" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "confirmShowAndSellWork"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "create_show_and_sell_sale" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "createShowAndSellSale"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "correct_show_and_sell_sale" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "correctShowAndSellSale"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "void_show_and_sell_sale" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "voidShowAndSellSale"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "set_we_owe_reservation" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "setWeOweReservation"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}

resource "aws_appsync_resolver" "fulfill_we_owe" {
  api_id      = aws_appsync_graphql_api.main.id
  type        = "Mutation"
  field       = "fulfillWeOwe"
  data_source = aws_appsync_datasource.show_and_sell_operations.name

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lambda_unit_resolver.js")
}
