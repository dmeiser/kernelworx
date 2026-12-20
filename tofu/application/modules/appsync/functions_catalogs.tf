
resource "aws_appsync_function" "get_catalog_for_delete" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.catalogs.name
  name        = "GetCatalogForDeleteFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/get_catalog_for_delete_fn.js")
}

resource "aws_appsync_function" "get_catalog_for_update" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.catalogs.name
  name        = "GetCatalogForUpdateFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/get_catalog_for_update_fn.js")
}

resource "aws_appsync_function" "update_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.catalogs.name
  name        = "UpdateCatalogFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/update_catalog_fn.js")
}

resource "aws_appsync_function" "check_shared_campaign_usage" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.shared_campaigns.name
  name        = "CheckSharedCampaignUsageFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/check_shared_campaign_usage_fn.js")
}

resource "aws_appsync_function" "check_unit_campaign_usage" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.unit_campaigns.name
  name        = "CheckUnitCampaignUsageFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/check_unit_campaign_usage_fn.js")
}

resource "aws_appsync_function" "delete_catalog_fn" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.catalogs.name
  name        = "DeleteCatalogFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/delete_catalog_fn.js")
}

resource "aws_appsync_function" "batch_get_catalogs" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.catalogs.name
  name        = "BatchGetCatalogsFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = templatefile("${local.js_resolvers_dir}/batch_get_catalogs_fn.js", {
    table_name = var.dynamodb_table_names.catalogs
  })
}

resource "aws_appsync_function" "batch_get_shared_campaign_catalogs" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.catalogs.name
  name        = "BatchGetSharedCampaignCatalogsFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = templatefile("${local.js_resolvers_dir}/batch_get_shared_campaign_catalogs_fn.js", {
    table_name = var.dynamodb_table_names.catalogs
  })
}

resource "aws_appsync_function" "check_source_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.none.name
  name        = "CheckSourceCatalogFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/check_source_catalog_fn.js")
}

resource "aws_appsync_function" "get_campaign_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.catalogs.name
  name        = "GetCampaignCatalogFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/get_campaign_catalog_fn.js")
}

resource "aws_appsync_function" "get_shared_campaign_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.catalogs.name
  name        = "GetSharedCampaignCatalogFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/get_shared_campaign_catalog_fn.js")
}

resource "aws_appsync_function" "query_my_shared_campaigns" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.shared_campaigns.name
  name        = "QueryMySharedCampaignsFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/list_my_shared_campaigns_resolver.js")
}

resource "aws_appsync_function" "find_shared_campaigns_by_unit" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.shared_campaigns.name
  name        = "FindSharedCampaignsByUnitFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/find_shared_campaigns_resolver.js")
}

resource "aws_appsync_function" "validate_public_settings_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.catalogs.name
  name        = "ValidatePublicSettingsCatalogFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/validate_public_settings_catalog_fn.js")
}
