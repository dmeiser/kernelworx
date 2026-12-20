import { describe, test, expect } from "vitest";
import { readFileSync } from "fs";
import { join } from "path";
import { fileURLToPath } from "url";

const __dirname = fileURLToPath(new URL(".", import.meta.url));
const SCHEMA_PATH = join(__dirname, "..", "..", "tofu", "application", "schema", "schema.graphql");

const API_KEY = "aws_api_key";
const COGNITO = "aws_cognito_user_pools";

const PUBLIC_ROOT_FIELDS = new Set(["publicGetOrderOffer", "publicGetOrderReceipt", "publicCreateOrder"]);

const PUBLIC_TYPES = new Set([
  "PublicOrderOffer",
  "PublicProduct",
  "PublicPaymentMethod",
  "PublicLineItem",
  "PublicOrderReceipt",
  "PublicOrderReceiptLookup",
]);

const OWNER_SETTINGS_FIELDS = new Set(["getCampaignPublicOrderSettings", "updateCampaignPublicOrderSettings"]);

const PRIVATE_BEARING_TYPES = [
  "Account",
  "Campaign",
  "SellerProfile",
  "SharedProfile",
  "Order",
  "UnitOrderDetail",
  "UnitSellerSummary",
  "UnitReport",
  "CampaignReport",
];
const NEVER_EXPOSED_FIELDS = ["publicOrders", "shareToken", "publicOrderCount", "receiptToken"];

function blank(match: string): string {
  return match.replace(/[^\n]/g, " ");
}

function codeOnly(source: string): string {
  return source.replace(/"""[\s\S]*?"""/g, blank).replace(/#[^\n]*/g, "");
}

const SCHEMA = codeOnly(readFileSync(SCHEMA_PATH, "utf8"));

function returnTypeName(entry: string): string | null {
  const tail = entry.match(/\):\s*([\w![\]]+)/) ?? entry.match(/^ {2}[a-z]\w*:\s*([\w![\]]+)/m);
  if (!tail) {
    return null;
  }
  return tail[1].replace(/[![\]]/g, "");
}

function reachableTypes(byName: Map<string, Definition>, root: Field): string[] {
  const seen = new Set<string>();
  const queue: string[] = [];
  const first = returnTypeName(root.text);
  if (first) {
    queue.push(first);
  }
  while (queue.length > 0) {
    const name = queue.shift() as string;
    if (seen.has(name)) {
      continue;
    }
    seen.add(name);
    const definition = byName.get(name);
    if (!definition) {
      continue;
    }
    for (const field of parseFields(definition.body)) {
      const nested = returnTypeName(field.text);
      if (nested) {
        queue.push(nested);
      }
    }
  }
  return [...seen];
}

type Definition = {
  kind: string;
  name: string;
  directives: string[];
  body: string;
};

type Field = {
  name: string;
  directives: string[];
  text: string;
};

function parseDefinitions(source: string): Definition[] {
  const definitions: Definition[] = [];
  const header = /^(type|input|enum|interface)\s+(\w+)([^\n]*)$/gm;
  for (const match of source.matchAll(header)) {
    const [, kind, name, rest] = match;
    const start = (match.index ?? 0) + match[0].length;
    const close = source.indexOf("\n}", start);
    if (close === -1) {
      throw new Error(`unterminated ${kind} ${name} in schema.graphql`);
    }
    definitions.push({
      kind,
      name,
      directives: [...rest.matchAll(/@(\w+)/g)].map((m) => m[1]),
      body: source.slice(start, close),
    });
  }
  return definitions;
}

function parseFields(body: string): Field[] {
  const fields: Field[] = [];
  const starts: { name: string; index: number }[] = [];
  for (const match of body.matchAll(/^ {2}([a-z]\w*)(?=[(:])/gm)) {
    starts.push({ name: match[1], index: match.index ?? 0 });
  }
  starts.forEach((entry, i) => {
    const end = i + 1 < starts.length ? starts[i + 1].index : body.length;
    const text = body.slice(entry.index, end);
    fields.push({
      name: entry.name,
      directives: [...text.matchAll(/@(\w+)/g)].map((m) => m[1]),
      text,
    });
  });
  return fields;
}

const DEFINITIONS = parseDefinitions(SCHEMA);
const ROOT_FIELDS = DEFINITIONS.filter((d) => d.name === "Query" || d.name === "Mutation").flatMap((d) =>
  parseFields(d.body),
);

function definition(name: string): Definition {
  const found = DEFINITIONS.find((d) => d.name === name);
  expect(found, `schema.graphql must define ${name}`).toBeDefined();
  return found as Definition;
}

describe("public API key directive surface (schema.graphql)", () => {
  test("exactly the public root fields carry @aws_api_key", () => {
    const marked = ROOT_FIELDS.filter((f) => f.directives.includes(API_KEY));
    expect(new Set(marked.map((f) => f.name))).toEqual(PUBLIC_ROOT_FIELDS);
    expect(marked).toHaveLength(PUBLIC_ROOT_FIELDS.size);
  });

  test("each public root field carries @aws_api_key and nothing else", () => {
    for (const name of PUBLIC_ROOT_FIELDS) {
      const field = ROOT_FIELDS.find((f) => f.name === name);
      expect(field, `root field ${name} is missing`).toBeDefined();
      expect(field?.directives).toEqual([API_KEY]);
    }
  });

  test("exactly the public object types carry @aws_api_key at type level", () => {
    const marked = DEFINITIONS.filter((d) => d.directives.includes(API_KEY));
    expect(marked.map((d) => d.name).sort()).toEqual([...PUBLIC_TYPES].sort());
    for (const type of marked) {
      expect(type.kind).toBe("type");
      expect(type.directives).toEqual([API_KEY]);
    }
  });

  test("every object type reachable from a public root field carries @aws_api_key", () => {
    const byName = new Map(DEFINITIONS.map((d) => [d.name, d]));
    for (const name of PUBLIC_ROOT_FIELDS) {
      const root = ROOT_FIELDS.find((f) => f.name === name);
      expect(root, `root field ${name} is missing`).toBeDefined();
      const closure = reachableTypes(byName, root as Field);
      expect(closure.length, `${name} resolves to no named type`).toBeGreaterThan(0);
      for (const typeName of closure) {
        const type = byName.get(typeName);
        if (!type || type.kind !== "type") {
          continue;
        }
        expect(type.directives.includes(API_KEY), `${name} reaches ${typeName}, which must carry @aws_api_key`).toBe(
          true,
        );
      }
    }
  });

  test("nothing else in the schema carries @aws_api_key", () => {
    const occurrences = [...SCHEMA.matchAll(/@aws_api_key/g)].length;
    expect(occurrences).toBe(PUBLIC_TYPES.size + PUBLIC_ROOT_FIELDS.size);
  });

  test("the owner-side settings fields carry @aws_cognito_user_pools explicitly", () => {
    for (const name of OWNER_SETTINGS_FIELDS) {
      const field = ROOT_FIELDS.find((f) => f.name === name);
      expect(field, `root field ${name} is missing`).toBeDefined();
      expect(field?.directives).toEqual([COGNITO]);
    }
  });

  test("PublicOrderSettings itself carries no auth directive", () => {
    const settings = definition("PublicOrderSettings");
    expect(settings.directives).toEqual([]);
    expect(parseFields(settings.body).flatMap((f) => f.directives)).toEqual([]);
  });

  test("the pre-existing Cognito directive surface is unchanged", () => {
    const markedTypes = DEFINITIONS.filter((d) => d.directives.includes(COGNITO)).map((d) => d.name);
    expect(markedTypes.sort()).toEqual(["Catalog", "Product"]);
    const markedFields = ROOT_FIELDS.filter((f) => f.directives.includes(COGNITO)).map((f) => f.name);
    expect(markedFields.sort()).toEqual(
      [...OWNER_SETTINGS_FIELDS, "getCatalog", "getSharedCampaign", "listManagedCatalogs"].sort(),
    );
  });

  test("no campaign, profile, order, or report type exposes the settings blob or a token", () => {
    for (const typeName of PRIVATE_BEARING_TYPES) {
      const type = definition(typeName);
      const fields = new Set(parseFields(type.body).map((f) => f.name));
      for (const forbidden of NEVER_EXPOSED_FIELDS) {
        expect(
          fields.has(forbidden),
          `${typeName}.${forbidden} would hand the capability token to the authenticated audience`,
        ).toBe(false);
      }
    }
  });

  test("the public types are the only ones naming the settings blob fields", () => {
    const naming = DEFINITIONS.filter((d) =>
      parseFields(d.body).some((f) => NEVER_EXPOSED_FIELDS.includes(f.name)),
    ).map((d) => d.name);
    expect(naming).toEqual(["PublicOrderSettings"]);
  });

  test("PublicCreateOrderInput is campaign-keyed and carries no profileId", () => {
    const input = new Set(parseFields(definition("PublicCreateOrderInput").body).map((f) => f.name));
    expect(input.has("campaignId")).toBe(true);
    expect(input.has("token")).toBe(true);
    expect(input.has("profileId")).toBe(false);
  });

  test("UpdateOrderInput carries the lifecycle status but never the provenance", () => {
    const input = new Set(parseFields(definition("UpdateOrderInput").body).map((f) => f.name));
    expect(input.has("status")).toBe(true);
    for (const forbidden of ["receiptToken", "orderSource"]) {
      expect(input.has(forbidden), `UpdateOrderInput.${forbidden} would let a client forge it`).toBe(false);
    }
  });

  test("the public root fields are declared inside the root types, never via extend", () => {
    expect(SCHEMA).not.toMatch(/^\s*extend\s+type\s+(Query|Mutation)\b/m);
  });

  test("input types need no auth directive", () => {
    const inputDecls = (SCHEMA.match(/^input\s+\w+.*$/gm) || []);
    expect(inputDecls.length).toBeGreaterThan(0);
    for (const decl of inputDecls) {
      expect(decl).not.toMatch(/@aws_/);
    }
  });
});
