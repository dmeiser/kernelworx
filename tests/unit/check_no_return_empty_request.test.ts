import { describe, test, expect } from "vitest";
import { readdirSync, readFileSync } from "fs";
import { join } from "path";
import { fileURLToPath } from "url";

const __dirname = fileURLToPath(new URL(".", import.meta.url));

const RESOLVERS_DIR = join(
  __dirname,
  "..",
  "..",
  "tofu",
  "application",
  "appsync",
  "js-resolvers",
);

const PASSTHROUGH_FUNCTIONS = new Set([
  "check_payment_methods_access_fn.js",
  "check_source_catalog_fn.js",
  "filter_payment_methods_by_access_fn.js",
  "get_payment_method_for_delete_fn.js",
  "inject_global_payment_methods_fn.js",
  "return_campaign_fn.js",
  "return_order_fn.js",
  "set_owner_account_id_in_stash_fn.js",
  "validate_create_payment_method_fn.js",
  "validate_update_payment_method_fn.js",
]);

describe("AppSync resolver functions should not return empty object from request()", () => {
  const files = readdirSync(RESOLVERS_DIR).filter((f) => f.endsWith(".js"));

  for (const file of files) {
    if (!file.endsWith("_fn.js")) continue;

    if (PASSTHROUGH_FUNCTIONS.has(file)) continue;

    test(`${file} should not return {} from request()`, () => {
      const content = readFileSync(join(RESOLVERS_DIR, file), "utf8");
      const hasBadReturn =
        /export function request\([^)]*\)\s*\{[\s\S]*?return\s*\{\s*\}/m.test(
          content,
        );
      expect(hasBadReturn).toBe(false);
    });
  }
});
