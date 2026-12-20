# Forces AppSync resolver replacement on code change (see ADR-0006).

resource "terraform_data" "create_order_resolver_code" {
  input = filesha256("${local.js_resolvers_dir}/create_order_pipeline_resolver.js")
}
