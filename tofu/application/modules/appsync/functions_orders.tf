# AppSync Functions for Order Operations
#
# Show & Sell slice 3A: the createOrder/updateOrder/deleteOrder pipelines and
# their pipeline-step functions (lookup_order, update_order, delete_order,
# lookup_order_for_delete, verify_order_delete_propagation,
# get_campaign_for_order, get_catalog_for_update_order,
# fetch_catalog_for_update) are retired - those mutations are now UNIT
# resolvers on the order-operations Lambda, and the Lambda owns the write,
# fulfillment bookkeeping, and #746 campaign-total maintenance. What remains
# here serves the order READ pipelines (getOrder/listOrdersByCampaign) and
# the publicCreateOrder pipeline.

resource "aws_appsync_function" "get_catalog" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.catalogs.name
  name        = "GetCatalogFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/get_catalog_fn.js")
}

resource "aws_appsync_function" "query_order" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.orders.name
  name        = "QueryOrderFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/query_order_fn.js")
}

resource "aws_appsync_function" "return_order" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.none.name
  name        = "ReturnOrderFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/return_order_fn.js")
}

resource "aws_appsync_function" "lookup_campaign_for_orders" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.campaigns.name
  name        = "LookupCampaignForOrdersFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/lookup_campaign_for_orders_fn.js")
}

resource "aws_appsync_function" "query_orders_by_campaign" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.orders.name
  name        = "QueryOrdersByCampaignFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/query_orders_by_campaign_fn.js")
}

# publicCreateOrder pipeline step 5 (#679): the no-oracle payment-method clone.
# CLONE of validate_payment_method_fn.js: both rejections (off the allowlist,
# no longer on the account) share one message and never echo the submitted
# name, so the mutation cannot enumerate the owner's stored method names.
#
# templatefile() (not file(), SHOULD-4): the step also reads the campaign's
# unit-campaign join guard row (pk CAMPAIGN_JOIN#<campaignId>, sk GUARD on the
# units table) in the same BatchGetItem, and a BatchGetItem tables key is the
# LITERAL AWS table name - the same rule the create_public_order
# TransactWriteItems items follow. Both real table names are injected.
resource "aws_appsync_function" "validate_payment_method_public" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.accounts.name
  name        = "ValidatePaymentMethodPublicFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = templatefile("${local.js_resolvers_dir}/validate_payment_method_public_fn.js", {
    accounts_table_name = var.dynamodb_table_names.accounts
    units_table_name    = var.dynamodb_table_names.units
  })
}

# publicCreateOrder pipeline step 7 (#679): the order write. A CLONE of
# create_order_fn.js that reads the stash (not ctx.args.input) and adds
# orderSource, status, and the minted receiptToken.
resource "aws_appsync_function" "create_public_order" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.orders.name
  name        = "CreatePublicOrderFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  # templatefile() (not file()): the write is a TransactWriteItems spanning
  # three tables, and each transact item's `table` field must be the REAL AWS
  # table name - AppSync takes it literally rather than defaulting to the
  # datasource's table. The hardcoded logical names 'Orders'/'Campaigns'
  # produced AccessDenied on table/Orders in the deployed runtime. (SHOULD-4
  # added the third table: the units-table ConditionCheck that re-verifies the
  # campaign's unit-campaign join guard inside the transaction.) The escaping
  # rules are the module-wide ones (#570): every surviving
  # dollar-brace sequence is interpolated, so a literal must be written $${...}.
  code = templatefile("${local.js_resolvers_dir}/create_public_order_fn.js", {
    orders_table_name    = var.dynamodb_table_names.orders
    campaigns_table_name = var.dynamodb_table_names.campaigns
    units_table_name     = var.dynamodb_table_names.units
  })
}

# publicCreateOrder pipeline step 8 (KW-PUBLIC-ORDERS-SES-1): the best-effort
# order-confirmation email invoke on the public-orders Lambda. Runs AFTER the
# order write; both the handler and this function's response() swallow every
# failure so an email problem can never fail a committed order. The payload
# carries the explicit "send_order_emails" operation discriminator (there is
# no info.fieldName in an Invoke payload).
resource "aws_appsync_function" "send_public_order_emails" {
  api_id      = aws_appsync_graphql_api.main.id
  data_source = aws_appsync_datasource.public_orders.name
  name        = "SendPublicOrderEmailsFn${local.env_suffix}"

  runtime {
    name            = "APPSYNC_JS"
    runtime_version = "1.0.0"
  }

  code = file("${local.js_resolvers_dir}/send_public_order_emails_fn.js")
}
