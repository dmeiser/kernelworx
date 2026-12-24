import { describe, test, expect } from "vitest";
import {
  loadCodeOnlySchema,
  parseDefinitions,
  parseFields,
  returnTypeName,
  rootFieldsByName,
  API_KEY,
  type Definition,
  type Field,
} from "./show_and_sell_schema";

const SCHEMA = loadCodeOnlySchema();
const DEFINITIONS: Definition[] = parseDefinitions(SCHEMA);
const BY_NAME = new Map(DEFINITIONS.map((d) => [d.name, d]));

const SS_ENUMS: Record<string, string[]> = {
  UnitRole: ["UNIT_ADMIN"],
  MembershipStatus: ["ACTIVE", "REMOVED"],
  SplitMethod: ["EQUAL", "TIME_WORKED"],
  CouncilNeedBasis: ["PHYSICAL_STOCK", "AFTER_ASSIGNMENTS"],
};

const SS_OBJECT_TYPES: string[] = [
  "Unit",
  "UnitAccessGrant",
  "UnitInvite",
  "UnitCampaignAdmin",
  "UnitCampaignJoinPreview",
  "UnitCampaignCatalog",
  "UnitCampaignMembership",
  "CreateUnitPayload",
];

const SS_INPUTS: string[] = [
  "PageInput",
  "IdempotencyInput",
  "VersionedInput",
  "CreateUnitInput",
  "UpdateUnitInput",
  "CreateUnitInviteInput",
  "RevokeUnitInviteInput",
  "RedeemUnitInviteInput",
  "RevokeUnitAccessGrantInput",
  "CreateUnitCampaignInput",
  "UpdateUnitCampaignInput",
  "JoinUnitCampaignInput",
  "RemoveUnitCampaignMembershipInput",
];

const SS_QUERY_FIELDS: string[] = [
  "myUnits",
  "unit",
  "unitAdmins",
  "unitInvites",
  "unitCampaignJoinInfo",
  "unitCampaign",
  "unitCampaignCatalog",
  "unitCampaigns",
  "unitCampaignRoster",
];

const SS_MUTATION_FIELDS: string[] = [
  "createUnit",
  "updateUnit",
  "createUnitInvite",
  "revokeUnitInvite",
  "redeemUnitInvite",
  "revokeUnitAccessGrant",
  "createUnitCampaign",
  "updateUnitCampaign",
  "joinUnitCampaign",
  "removeUnitCampaignMembership",
];

const TYPE_FIELDS: Record<string, string[]> = {
  Unit: [
    "unitId", "unitType", "unitNumber", "city", "state", "displayName", "metadataKey",
    "timezone", "splitDefault", "councilNeedBasis", "adminCount", "version",
    "createdAt", "updatedAt", "createdByAccountId",
  ],
  UnitAccessGrant: ["unitId", "accountId", "email", "name", "role", "createdByAccountId", "createdAt"],
  UnitInvite: ["inviteCode", "unitId", "createdByAccountId", "createdAt", "expiresAt"],
  UnitCampaignAdmin: [
    "unitCampaignId", "unitId", "campaignName", "campaignYear", "catalogId", "catalogName", "joinCode",
    "isActive", "version", "createdAt", "updatedAt", "createdByAccountId", "updatedByAccountId",
  ],
  UnitCampaignJoinPreview: ["unitDisplayName", "campaignName", "campaignYear", "catalogName", "isActive"],
  UnitCampaignCatalog: ["catalogId", "catalogName", "products"],
  UnitCampaignMembership: [
    "unitCampaignId", "unitId", "campaignId", "profileId", "scoutName", "campaignName",
    "scoutCampaignCatalogId", "status", "joinedByAccountId", "joinedAt", "removedByAccountId",
    "removedAt", "version", "guardVersion",
  ],
  CreateUnitPayload: ["unit", "grant"],
};

const CONNECTION_ITEMS: Record<string, string> = {
  UnitConnection: "Unit",
  UnitAccessGrantConnection: "UnitAccessGrant",
  UnitInviteConnection: "UnitInvite",
  UnitCampaignConnection: "UnitCampaignAdmin",
  UnitCampaignMembershipConnection: "UnitCampaignMembership",
};

const LIST_QUERY_RETURN: Record<string, string> = {
  myUnits: "UnitConnection",
  unitAdmins: "UnitAccessGrantConnection",
  unitInvites: "UnitInviteConnection",
  unitCampaigns: "UnitCampaignConnection",
  unitCampaignRoster: "UnitCampaignMembershipConnection",
};

function definition(name: string): Definition {
  const found = BY_NAME.get(name);
  expect(found, `schema.graphql must define ${name}`).toBeDefined();
  return found as Definition;
}

function fieldsOf(def: Definition): Field[] {
  return parseFields(def.body);
}

function fieldNameSet(def: Definition): Set<string> {
  return new Set(fieldsOf(def).map((f) => f.name));
}

function rootFieldByName(rootName: "Query" | "Mutation", name: string): Field | undefined {
  return rootFieldsByName(SCHEMA, rootName).find((f) => f.name === name);
}

describe("Show & Sell Stage 1 SDL (schema.graphql)", () => {
  test("every Stage 1 enum is present with exactly the contract values", () => {
    for (const [name, values] of Object.entries(SS_ENUMS)) {
      const def = definition(name);
      expect(def.kind, `${name} must be an enum`).toBe("enum");
      const found = def.body.split("\n").map((l) => l.trim()).filter((l) => /^[A-Z][A-Z0-9_]*$/.test(l));
      expect(found, `${name} values`).toEqual(values);
    }
  });

  test("every Stage 1 object type and input is present with exactly the contract fields", () => {
    for (const name of [...SS_OBJECT_TYPES, ...SS_INPUTS]) {
      const def = definition(name);
      expect(["type", "input"].includes(def.kind), `${name} must be a type or input`).toBe(true);
    }
    for (const [name, expected] of Object.entries(TYPE_FIELDS)) {
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
  });

  test("every Stage 1 query and mutation root field is present", () => {
    for (const name of SS_QUERY_FIELDS) {
      expect(rootFieldByName("Query", name), `Query.${name} is missing`).toBeDefined();
    }
    for (const name of SS_MUTATION_FIELDS) {
      expect(rootFieldByName("Mutation", name), `Mutation.${name} is missing`).toBeDefined();
    }
  });

  test("the shared pagination contract is in place", () => {
    const pageInput = definition("PageInput");
    expect([...fieldNameSet(pageInput)]).toEqual(expect.arrayContaining(["limit", "cursor"]));
    const limit = fieldsOf(pageInput).find((f) => f.name === "limit");
    expect(limit?.text, "PageInput.limit defaults to 50").toMatch(/limit\s*:\s*Int\s*=\s*50/);
    const cursor = fieldsOf(pageInput).find((f) => f.name === "cursor");
    expect(cursor?.text, "PageInput.cursor is opaque").toMatch(/cursor\s*:\s*String/);

    const pageInfo = definition("PageInfo");
    expect([...fieldNameSet(pageInfo)]).toEqual(expect.arrayContaining(["endCursor", "hasNextPage"]));
    expect(
      fieldsOf(pageInfo).find((f) => f.name === "hasNextPage")?.text,
      "PageInfo.hasNextPage is a Boolean",
    ).toMatch(/hasNextPage\s*:\s*Boolean!/);
  });

  test("every Show & Sell connection carries `items` of the right type plus `pageInfo`", () => {
    for (const [conn, element] of Object.entries(CONNECTION_ITEMS)) {
      const def = definition(conn);
      const names = fieldNameSet(def);
      expect(names.has("items"), `${conn}.items is missing`).toBe(true);
      expect(names.has("pageInfo"), `${conn}.pageInfo is missing`).toBe(true);
      const items = fieldsOf(def).find((f) => f.name === "items");
      expect(returnTypeName(items!.text), `${conn}.items element`).toBe(element);
      const pageInfo = fieldsOf(def).find((f) => f.name === "pageInfo");
      expect(returnTypeName(pageInfo!.text), `${conn}.pageInfo type`).toBe("PageInfo");
    }
  });

  test("every Show & Sell list query takes `page: PageInput` and returns a non-null connection", () => {
    for (const [query, conn] of Object.entries(LIST_QUERY_RETURN)) {
      const field = rootFieldByName("Query", query);
      expect(field, `Query.${query} is missing`).toBeDefined();
      expect(field!.text, `${query} takes a PageInput`).toMatch(/page\s*:\s*PageInput/);
      expect(returnTypeName(field!.text), `${query} return type`).toBe(conn);
      expect(field!.text, `${query} returns a non-null connection`).toMatch(new RegExp(`\\):\\s*${conn}!`));
    }
  });

  test("the member-safe join preview carries exactly the participant-safe fields", () => {
    expect([...fieldNameSet(definition("UnitCampaignJoinPreview"))]).toEqual([
      "unitDisplayName",
      "campaignName",
      "campaignYear",
      "catalogName",
      "isActive",
    ]);
  });

  test("AUTH-C: no Show & Sell field carries @aws_api_key (Cognito-only)", () => {
    for (const name of [...SS_QUERY_FIELDS, ...SS_MUTATION_FIELDS]) {
      const field = rootFieldByName("Query", name) ?? rootFieldByName("Mutation", name);
      expect(field, `${name} is missing`).toBeDefined();
      expect(
        field!.directives,
        `${name} must be directive-free (Cognito-only by the default auth modes)`,
      ).toEqual([]);
      expect(field!.directives).not.toContain(API_KEY);
    }
    for (const name of [...SS_OBJECT_TYPES, ...SS_INPUTS]) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
  });

  test("the Stage 1 SDL is structurally well-formed and rejects a hostile definition", () => {
    const parsed = parseDefinitions(loadCodeOnlySchema());
    expect(parsed.length).toBeGreaterThan(0);
    for (const name of [...SS_OBJECT_TYPES, ...SS_INPUTS]) {
      expect(parsed.some((d) => d.name === name), `${name} must parse`).toBe(true);
    }
    expect(() => parseDefinitions("type Malicious {")).toThrow(/unterminated/i);
  });

  test("no Show & Sell field or type name is a reserved or invalid GraphQL token", () => {
    const RESERVED = new Set([
      "query", "mutation", "subscription", "type", "input", "interface", "enum", "union",
      "scalar", "implements", "extend", "directive", "schema", "fragment", "on", "repeatable",
    ]);
    const NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;
    const names = [
      ...SS_QUERY_FIELDS,
      ...SS_MUTATION_FIELDS,
      ...SS_OBJECT_TYPES,
      ...SS_INPUTS,
      ...Object.keys(SS_ENUMS),
    ];
    for (const name of names) {
      expect(NAME.test(name), `${name} must be a valid GraphQL Name`).toBe(true);
      expect(RESERVED.has(name), `${name} is a reserved GraphQL keyword`).toBe(false);
    }
  });

  test("removeUnitCampaignMembership nests both versions in VersionedInput", () => {
    const input = definition("RemoveUnitCampaignMembershipInput");
    const names = fieldNameSet(input);
    expect(names.has("membershipVersion")).toBe(true);
    expect(names.has("guardVersion")).toBe(true);
    expect(names.has("version"), "must not also carry the generic VersionedInput").toBe(false);
    expect(fieldsOf(input).find((f) => f.name === "membershipVersion")!.text).toMatch(
      /membershipVersion\s*:\s*VersionedInput!/,
    );
    expect(fieldsOf(input).find((f) => f.name === "guardVersion")!.text).toMatch(
      /guardVersion\s*:\s*VersionedInput!/,
    );
    const versioned = definition("VersionedInput");
    expect([...fieldNameSet(versioned)]).toEqual(["expectedVersion"]);
  });
});

const SS2_ENUMS: Record<string, string[]> = {
  InventoryMovementType: [
    "RECEIPT",
    "STOCK_ADJUSTMENT",
    "COUNCIL_ON_ORDER_ADJUST",
    "EVENT_ASSIGN",
    "EVENT_MANUAL_REDUCE",
    "EVENT_AUTO_REDUCE",
    "EVENT_IMMEDIATE_SALE",
    "EVENT_RELEASE",
    "EVENT_RETURN_RECONCILE",
    "EVENT_RE_FINALIZE_ADJUST",
    "SCOUT_ISSUE",
    "SCOUT_SALE_CONSUME",
    "SCOUT_RETURN",
    "INDIVIDUAL_FULFILL",
    "WE_OWE_RESERVE",
    "WE_OWE_RELEASE",
    "WE_OWE_FULFILL",
    "REVERSAL",
  ],
};

const SS2_OUTPUT_TYPES: string[] = [
  "InventoryPosition",
  "InventoryMovement",
  "InventoryMovementConnection",
  "InventoryPositionConnection",
  "ScoutCustodyBalance",
  "ScoutCustodyBalanceConnection",
  "IssueStockToScoutPayload",
  "ReturnStockFromScoutPayload",
];

const SS2_INPUT_TYPES: string[] = [
  "DateRangeFilter",
  "RecordInventoryReceiptInput",
  "AdjustInventoryInput",
  "AdjustCouncilOnOrderInput",
  "ProductQuantityInput",
  "IssueStockToScoutInput",
  "ReturnStockFromScoutInput",
];

const SS2_QUERY_FIELDS: string[] = [
  "inventoryPositions",
  "inventoryMovements",
  "scoutCustodyBalances",
  "myScoutCustody",
];

const SS2_MUTATION_FIELDS: string[] = [
  "recordInventoryReceipt",
  "adjustInventory",
  "adjustCouncilOnOrder",
  "issueStockToScout",
  "returnStockFromScout",
];

const SS2_CONNECTION_ITEMS: Record<string, string> = {
  InventoryMovementConnection: "InventoryMovement",
  InventoryPositionConnection: "InventoryPosition",
  ScoutCustodyBalanceConnection: "ScoutCustodyBalance",
};

const SS2_LIST_QUERY_RETURN: Record<string, string> = {
  inventoryMovements: "InventoryMovementConnection",
  scoutCustodyBalances: "ScoutCustodyBalanceConnection",
};

const SS2_TYPE_FIELDS: Record<string, string[]> = {
  InventoryPosition: [
    "unitCampaignId",
    "productId",
    "kernelPhysicalQty",
    "soldInPossessionQty",
    "councilOnOrderQty",
    "version",
    "createdAt",
    "updatedAt",
    "sellableKernelQty",
    "assignedOpenQty",
    "unassignedKernelQty",
    "assignmentOverageQty",
    "withScoutQty",
    "totalUnitOwnedUndeliveredQty",
  ],
  InventoryMovement: [
    "movementId",
    "unitCampaignId",
    "productId",
    "movementType",
    "kernelPhysicalDelta",
    "soldPossessionDelta",
    "withScoutDelta",
    "assignedDelta",
    "councilOnOrderDelta",
    "profileId",
    "showAndSellId",
    "saleId",
    "orderId",
    "weOweId",
    "fulfillmentId",
    "finalizationId",
    "reason",
    "actorAccountId",
    "actorDisplayName",
    "occurredAt",
    "inventoryVersion",
    "idempotencyKey",
  ],
  InventoryMovementConnection: ["items", "pageInfo"],
  InventoryPositionConnection: ["items", "pageInfo"],
  ScoutCustodyBalance: [
    "unitCampaignId",
    "productId",
    "profileId",
    "campaignId",
    "withScoutQty",
    "version",
    "createdAt",
    "updatedAt",
  ],
  ScoutCustodyBalanceConnection: ["items", "pageInfo", "totalWithScoutQty"],
  IssueStockToScoutPayload: ["inventoryPosition", "custodyBalance"],
  ReturnStockFromScoutPayload: ["inventoryPositions", "custodyBalances"],
  DateRangeFilter: ["startAt", "endAt"],
  RecordInventoryReceiptInput: ["unitCampaignId", "productId", "quantity", "occurredAt", "idempotency"],
  AdjustInventoryInput: ["unitCampaignId", "productId", "quantityDelta", "reason", "occurredAt", "idempotency"],
  AdjustCouncilOnOrderInput: ["unitCampaignId", "productId", "quantityDelta", "reason", "occurredAt", "idempotency"],
  ProductQuantityInput: ["productId", "quantity"],
  IssueStockToScoutInput: ["unitCampaignId", "campaignId", "profileId", "productId", "quantity", "occurredAt", "idempotency"],
  ReturnStockFromScoutInput: ["unitCampaignId", "campaignId", "profileId", "items", "occurredAt", "idempotency"],
};

describe("Show & Sell Stage 2 inventory SDL (schema.graphql)", () => {
  test("the movement type enum carries exactly the DATA_MODEL §5.11 values", () => {
    for (const [name, values] of Object.entries(SS2_ENUMS)) {
      const def = definition(name);
      expect(def.kind, `${name} must be an enum`).toBe("enum");
      const found = def.body.split("\n").map((l) => l.trim()).filter((l) => /^[A-Z][A-Z0-9_]*$/.test(l));
      expect(found, `${name} values`).toEqual(values);
    }
  });

  test("every Stage 2 type and input is present with exactly the contract fields", () => {
    for (const name of [...SS2_OUTPUT_TYPES, ...SS2_INPUT_TYPES]) {
      const def = definition(name);
      expect(["type", "input"].includes(def.kind), `${name} must be a type or input`).toBe(true);
    }
    for (const [name, expected] of Object.entries(SS2_TYPE_FIELDS)) {
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
  });

  test("every Stage 2 query and mutation root field is present", () => {
    for (const name of SS2_QUERY_FIELDS) {
      expect(rootFieldByName("Query", name), `Query.${name} is missing`).toBeDefined();
    }
    for (const name of SS2_MUTATION_FIELDS) {
      expect(rootFieldByName("Mutation", name), `Mutation.${name} is missing`).toBeDefined();
    }
  });

  test("the Stage 2 connections and list query keep the shared pagination contract", () => {
    const positions = rootFieldByName("Query", "inventoryPositions")!;
    for (const [conn, element] of Object.entries(SS2_CONNECTION_ITEMS)) {
      const def = definition(conn);
      const items = fieldsOf(def).find((f) => f.name === "items");
      expect(returnTypeName(items!.text), `${conn}.items element`).toBe(element);
      const pageInfo = fieldsOf(def).find((f) => f.name === "pageInfo");
      expect(returnTypeName(pageInfo!.text), `${conn}.pageInfo type`).toBe("PageInfo");
    }
    for (const [query, conn] of Object.entries(SS2_LIST_QUERY_RETURN)) {
      const field = rootFieldByName("Query", query)!;
      expect(field.text, `${query} takes a PageInput`).toMatch(/page\s*:\s*PageInput/);
      expect(returnTypeName(field.text), `${query} return type`).toBe(conn);
      expect(field.text, `${query} returns a non-null connection`).toMatch(new RegExp(`\\):\\s*${conn}!`));
    }
    expect(positions.text).toMatch(/page\s*:\s*PageInput/);
    expect(returnTypeName(positions.text)).toBe("InventoryPositionConnection");
    const range = fieldsOf(definition("DateRangeFilter"));
    expect(range.find((f) => f.name === "startAt")!.text).toMatch(/startAt\s*:\s*AWSDateTime(?!!)/);
    expect(range.find((f) => f.name === "endAt")!.text).toMatch(/endAt\s*:\s*AWSDateTime(?!!)/);
    const movements = rootFieldByName("Query", "inventoryMovements")!;
    for (const arg of ["unitCampaignId: ID!", "productId: ID", "movementType: InventoryMovementType", "showAndSellId: ID", "profileId: ID", "dateRange: DateRangeFilter", "page: PageInput"]) {
      expect(movements.text, `inventoryMovements(${arg}) is missing`).toContain(arg);
    }
    expect(positions.text).toContain("productIds: [ID!]");
  });

  test("every Stage 2 mutation is idempotent and carries no client version", () => {
    for (const name of SS2_MUTATION_FIELDS) {
      const field = rootFieldByName("Mutation", name)!;
      expect(field.text, `${name} takes its input`).toMatch(/input\s*:\s*\w+Input!/);
    }
    for (const name of ["RecordInventoryReceiptInput", "AdjustInventoryInput", "AdjustCouncilOnOrderInput", "IssueStockToScoutInput", "ReturnStockFromScoutInput"]) {
      const input = definition(name);
      const idem = fieldsOf(input).find((f) => f.name === "idempotency");
      expect(idem!.text, `${name}.idempotency is required`).toMatch(/idempotency\s*:\s*IdempotencyInput!/);
      expect(fieldNameSet(input).has("version"), `${name} must not carry a version`).toBe(false);
      expect(fieldNameSet(input).has("movementType"), `${name} must not choose the movement type`).toBe(false);
    }
    const receipt = fieldsOf(definition("RecordInventoryReceiptInput"));
    expect(receipt.find((f) => f.name === "quantity")!.text).toMatch(/quantity\s*:\s*Int!/);
    expect(receipt.some((f) => f.name === "reason"), "a receipt needs no reason").toBe(false);
    const adjust = fieldsOf(definition("AdjustInventoryInput"));
    expect(adjust.find((f) => f.name === "quantityDelta")!.text).toMatch(/quantityDelta\s*:\s*Int!/);
    expect(adjust.find((f) => f.name === "reason")!.text, "a stock adjustment must be explained").toMatch(/reason\s*:\s*String!/);
    const council = fieldsOf(definition("AdjustCouncilOnOrderInput"));
    expect(council.find((f) => f.name === "reason")!.text, "an on-order note is optional").toMatch(/reason\s*:\s*String(?!!)/);
  });

  test("the Scout custody reads and writes keep the §2.3.3 and §5.9 contract", () => {
    const connection = fieldsOf(definition("ScoutCustodyBalanceConnection"));
    expect(connection.find((f) => f.name === "totalWithScoutQty")!.text).toMatch(/totalWithScoutQty\s*:\s*Int!/);
    const custodyRead = rootFieldByName("Query", "scoutCustodyBalances")!;
    for (const arg of ["unitCampaignId: ID!", "profileId: ID", "productId: ID", "page: PageInput"]) {
      expect(custodyRead.text, `scoutCustodyBalances(${arg}) is missing`).toContain(arg);
    }

    const mine = rootFieldByName("Query", "myScoutCustody")!;
    for (const arg of ["profileId: ID!", "unitCampaignId: ID!"]) {
      expect(mine.text, `myScoutCustody(${arg}) is missing`).toContain(arg);
    }
    expect(mine.text, "myScoutCustody is not a paged list").not.toMatch(/page\s*:\s*PageInput/);
    expect(mine.text).toMatch(/\):\s*\[ScoutCustodyBalance!\]!/);

    const custody = fieldsOf(definition("ScoutCustodyBalance"));
    for (const forbidden of ["actorAccountId", "reason", "ownerAccountId", "email", "name", "idempotencyKey"]) {
      expect(custody.some((f) => f.name === forbidden), `ScoutCustodyBalance.${forbidden} would leak`).toBe(false);
    }
    expect(custody.find((f) => f.name === "withScoutQty")!.text).toMatch(/withScoutQty\s*:\s*Int!/);

    const batch = fieldsOf(definition("ReturnStockFromScoutInput"));
    expect(batch.find((f) => f.name === "items")!.text).toMatch(/items\s*:\s*\[ProductQuantityInput!\]!/);
    const pair = fieldsOf(definition("ProductQuantityInput"));
    expect([...fieldNameSet(definition("ProductQuantityInput"))]).toEqual(["productId", "quantity"]);
    expect(pair.find((f) => f.name === "quantity")!.text).toMatch(/quantity\s*:\s*Int!/);
    for (const name of ["IssueStockToScoutInput", "ReturnStockFromScoutInput"]) {
      const input = fieldsOf(definition(name));
      expect(input.some((f) => f.name === "campaignId"), `${name}.campaignId`).toBe(true);
      expect(input.some((f) => f.name === "profileId"), `${name}.profileId`).toBe(true);
    }
    const issuePayload = fieldsOf(definition("IssueStockToScoutPayload"));
    expect(returnTypeName(issuePayload.find((f) => f.name === "inventoryPosition")!.text)).toBe("InventoryPosition");
    expect(returnTypeName(issuePayload.find((f) => f.name === "custodyBalance")!.text)).toBe("ScoutCustodyBalance");
    const returnPayload = fieldsOf(definition("ReturnStockFromScoutPayload"));
    expect(returnPayload.find((f) => f.name === "inventoryPositions")!.text).toMatch(/:\s*\[InventoryPosition!\]!/);
    expect(returnPayload.find((f) => f.name === "custodyBalances")!.text).toMatch(/:\s*\[ScoutCustodyBalance!\]!/);
  });

  test("AUTH: no Stage 2 field or type carries an auth directive (Cognito-only)", () => {
    for (const name of [...SS2_QUERY_FIELDS, ...SS2_MUTATION_FIELDS]) {
      const field = rootFieldByName("Query", name) ?? rootFieldByName("Mutation", name);
      expect(field, `${name} is missing`).toBeDefined();
      expect(field!.directives, `${name} must be directive-free`).toEqual([]);
      expect(field!.directives).not.toContain(API_KEY);
    }
    for (const name of [...SS2_OUTPUT_TYPES, ...SS2_INPUT_TYPES]) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
  });

  test("no Stage 2 type or field name is a reserved or invalid GraphQL token", () => {
    const RESERVED = new Set([
      "query", "mutation", "subscription", "type", "input", "interface", "enum", "union",
      "scalar", "implements", "extend", "directive", "schema", "fragment", "on", "repeatable",
    ]);
    const NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;
    const names = [
      ...SS2_QUERY_FIELDS,
      ...SS2_MUTATION_FIELDS,
      ...SS2_OUTPUT_TYPES,
      ...SS2_INPUT_TYPES,
      ...Object.keys(SS2_ENUMS),
    ];
    for (const name of names) {
      expect(NAME.test(name), `${name} must be a valid GraphQL Name`).toBe(true);
      expect(RESERVED.has(name), `${name} is a reserved GraphQL keyword`).toBe(false);
    }
  });
});

const SS3_ENUMS: Record<string, string[]> = {
  OrderFulfillmentSource: ["KERNEL_STOCK", "SCOUT_CUSTODY", "EXTERNAL_COUNCIL"],
  OrderFulfillmentRecordType: ["FULFILL", "REVERSAL"],
};

const SS3_TYPE_FIELDS: Record<string, string[]> = {
  OrderFulfillment: [
    "fulfillmentId",
    "orderId",
    "campaignId",
    "profileId",
    "unitId",
    "unitCampaignId",
    "lineItemId",
    "productId",
    "recordType",
    "quantity",
    "source",
    "inventoryMovementId",
    "reversalOfFulfillmentId",
    "actorAccountId",
    "createdAt",
  ],
  ParticipantOrderFulfillment: [
    "fulfillmentId",
    "lineItemId",
    "productId",
    "recordType",
    "quantity",
    "source",
    "reversalOfFulfillmentId",
    "createdAt",
  ],
  FulfillIndividualOrderLinePayload: ["order", "fulfillment", "inventoryPosition"],
  ReverseIndividualOrderFulfillmentPayload: ["order", "reversal", "inventoryPosition"],
  OrderFulfillmentConnection: ["items", "pageInfo"],
  ParticipantOrderFulfillmentConnection: ["items", "pageInfo"],
  UnitOrder: [
    "orderId",
    "profileId",
    "campaignId",
    "unitId",
    "unitCampaignId",
    "customerName",
    "orderDate",
    "fulfillmentVersion",
    "lineItems",
  ],
  UnitOrderLine: ["lineItemId", "productId", "productName", "quantity", "fulfilledQuantity"],
  UnitOrderConnection: ["items", "pageInfo"],
};

const SS3_INPUT_FIELDS: Record<string, string[]> = {
  FulfillIndividualOrderLineInput: ["orderId", "lineItemId", "quantity", "source", "fulfillmentVersion", "idempotency"],
  ReverseIndividualOrderFulfillmentInput: ["orderId", "fulfillmentId", "fulfillmentVersion", "idempotency"],
};

const SS3_MUTATION_FIELDS: string[] = ["fulfillIndividualOrderLine", "reverseIndividualOrderFulfillment"];

const SS3_MODE_ENUM = "OrderFulfillmentMode";
const SS3_MODE_VALUES: string[] = ["NONE", "CONSUME_SCOUT_CUSTODY"];
const SS3_CREATE_ORDER_NEW_FIELDS: string[] = ["fulfillmentMode", "idempotencyKey"];

describe("Show & Sell Stage 3 order-fulfillment SDL (schema.graphql)", () => {
  test("the two fulfillment enums carry exactly the DATA_MODEL §5.19 values", () => {
    for (const [name, values] of Object.entries(SS3_ENUMS)) {
      const def = definition(name);
      expect(def.kind, `${name} must be an enum`).toBe("enum");
      const found = def.body.split("\n").map((l) => l.trim()).filter((l) => /^[A-Z][A-Z0-9_]*$/.test(l));
      expect(found, `${name} values`).toEqual(values);
    }
  });

  test("OrderFulfillment is the full audit and ParticipantOrderFulfillment the projection", () => {
    for (const [name, expected] of Object.entries(SS3_TYPE_FIELDS)) {
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
    for (const audit of ["actorAccountId", "inventoryMovementId"]) {
      expect(fieldNameSet(definition("OrderFulfillment")).has(audit), `OrderFulfillment.${audit} is the audit`).toBe(true);
    }
  });

  test("the participant projection never carries either administrative audit field (§10.2)", () => {
    const participant = fieldNameSet(definition("ParticipantOrderFulfillment"));
    for (const forbidden of ["actorAccountId", "inventoryMovementId"]) {
      expect(participant.has(forbidden), `ParticipantOrderFulfillment.${forbidden} would leak the audit`).toBe(false);
    }
  });

  test("Order.fulfillments answers a paginated page of the participant projection, not the audit type", () => {
    const field = fieldsOf(definition("Order")).find((f) => f.name === "fulfillments");
    expect(field, "Order.fulfillments is missing").toBeDefined();
    expect(returnTypeName(field!.text), "Order.fulfillments page type").toBe("ParticipantOrderFulfillmentConnection");
    expect(field!.text, "Order.fulfillments takes the shared PageInput").toMatch(/page\s*:\s*PageInput/);
    expect(field!.text, "Order.fulfillments is a non-null connection").toMatch(/\)\s*:\s*ParticipantOrderFulfillmentConnection!/);

    const connection = definition("ParticipantOrderFulfillmentConnection");
    expect(connection.kind, "the page is a type").toBe("type");
    const items = fieldsOf(connection).find((f) => f.name === "items");
    expect(items, "the page carries items").toBeDefined();
    expect(returnTypeName(items!.text), "ParticipantOrderFulfillmentConnection.items element type").toBe("ParticipantOrderFulfillment");
    expect(items!.text, "items is [ParticipantOrderFulfillment!]!").toMatch(/items\s*:\s*\[ParticipantOrderFulfillment!\]!/);
    expect(fieldNameSet(connection).has("pageInfo"), "the page carries a cursor for the next page").toBe(true);
    expect(connection.body, "pageInfo is the shared PageInfo type").toMatch(/pageInfo\s*:\s*PageInfo!/);
  });

  test("§2.4.3/§2.4.4: the inputs carry exactly the fields a caller may choose", () => {
    for (const [name, fields] of Object.entries(SS3_INPUT_FIELDS)) {
      expect(fieldNameSet(definition(name)), `${name} field set`).toEqual(new Set(fields));
    }
    for (const name of SS3_MUTATION_FIELDS) {
      const field = rootFieldByName("Mutation", name)!;
      expect(field.text, `${name} takes its input`).toMatch(/input\s*:\s*\w+Input!/);
      expect(returnTypeName(field.text), `${name} return type`).toMatch(/Payload$/);
      expect(field.text, `${name} returns a non-null payload`).toMatch(/\):\s*\w+Payload!/);
    }
  });

  test("§2.4.3/§2.4.4: nothing the server derives is a caller argument", () => {
    for (const name of Object.keys(SS3_INPUT_FIELDS)) {
      const input = fieldNameSet(definition(name));
      for (const forbidden of ["unitId", "unitCampaignId", "campaignId", "profileId", "productId", "pricePerUnit"]) {
        expect(input.has(forbidden), `${name}.${forbidden} would let the caller choose the scope`).toBe(false);
      }
      const idem = fieldsOf(definition(name)).find((f) => f.name === "idempotency");
      expect(idem!.text, `${name}.idempotency is required`).toMatch(/idempotency\s*:\s*IdempotencyInput!/);
      const version = fieldsOf(definition(name)).find((f) => f.name === "fulfillmentVersion");
      expect(version!.text, `${name}.fulfillmentVersion is required`).toMatch(/fulfillmentVersion\s*:\s*VersionedInput!/);
    }
    const fulfill = fieldsOf(definition("FulfillIndividualOrderLineInput"));
    expect(fulfill.find((f) => f.name === "source")!.text).toMatch(/source\s*:\s*OrderFulfillmentSource!/);
    expect(fulfill.find((f) => f.name === "quantity")!.text).toMatch(/quantity\s*:\s*Int!/);
    const reversal = fieldNameSet(definition("ReverseIndividualOrderFulfillmentInput"));
    expect(reversal.has("source"), "a reversal inherits its source").toBe(false);
    expect(reversal.has("quantity"), "a reversal inherits its quantity").toBe(false);
  });

  test("§2.4.3/§2.4.4: the payload answers the Order, the record, and a position only when stock moved", () => {
    for (const [payload, record] of [["FulfillIndividualOrderLinePayload", "fulfillment"], ["ReverseIndividualOrderFulfillmentPayload", "reversal"]]) {
      const order = fieldsOf(definition(payload)).find((f) => f.name === "order");
      expect(returnTypeName(order!.text), `${payload}.order`).toBe("UnitOrder");
      expect(order!.text, `${payload}.order is non-null`).toMatch(/order\s*:\s*UnitOrder!/);
      const row = fieldsOf(definition(payload)).find((f) => f.name === record);
      expect(returnTypeName(row!.text), `${payload}.${record}`).toBe("OrderFulfillment");
      expect(row!.text, `${payload}.${record} is non-null`).toMatch(new RegExp(`${record}:\\s*OrderFulfillment!`));
      const position = fieldsOf(definition(payload)).find((f) => f.name === "inventoryPosition");
      expect(returnTypeName(position!.text), `${payload}.inventoryPosition`).toBe("InventoryPosition");
      expect(position!.text, `${payload}.inventoryPosition is nullable`).toMatch(/inventoryPosition\s*:\s*InventoryPosition\s*$/);
    }
  });

  test("§2.4.5: orderFulfillments is a paged read of the full audit type", () => {
    const field = rootFieldByName("Query", "orderFulfillments")!;
    expect(field.text, "orderFulfillments takes orderId").toMatch(/orderId\s*:\s*ID!/);
    expect(field.text, "orderFulfillments takes a PageInput").toMatch(/page\s*:\s*PageInput/);
    expect(returnTypeName(field.text), "orderFulfillments return type").toBe("OrderFulfillmentConnection");
    expect(field.text, "orderFulfillments returns a non-null connection").toMatch(/\):\s*OrderFulfillmentConnection!/);
    const items = fieldsOf(definition("OrderFulfillmentConnection")).find((f) => f.name === "items");
    expect(returnTypeName(items!.text), "the audit page is the full audit type").toBe("OrderFulfillment");
    expect(items!.text, "items is [OrderFulfillment!]!").toMatch(/items\s*:\s*\[OrderFulfillment!\]!/);
    expect(items!.text, "the audit page carries no participant projection").not.toMatch(/Participant/);
  });

  test("§2.4.2: createOrder gains the custody mode and its key, and nothing else (§10.1)", () => {
    const mode = definition(SS3_MODE_ENUM);
    expect(mode.kind, `${SS3_MODE_ENUM} must be an enum`).toBe("enum");
    const found = mode.body.split("\n").map((l) => l.trim()).filter((l) => /^[A-Z][A-Z0-9_]*$/.test(l));
    expect(found, `${SS3_MODE_ENUM} values`).toEqual(SS3_MODE_VALUES);

    const input = definition("CreateOrderInput");
    const fields = fieldsOf(input);
    const names = fieldNameSet(input);
    for (const name of SS3_CREATE_ORDER_NEW_FIELDS) {
      expect(names.has(name), `CreateOrderInput.${name} is missing`).toBe(true);
      const field = fields.find((f) => f.name === name)!;
      expect(field.text, `${name} is optional`).not.toMatch(/:\s*\w+!\s*$/);
    }
    expect(fields.find((f) => f.name === "fulfillmentMode")!.text).toMatch(/fulfillmentMode\s*:\s*OrderFulfillmentMode/);
    expect(fields.find((f) => f.name === "idempotencyKey")!.text).toMatch(/idempotencyKey\s*:\s*String/);

    for (const forbidden of ["unitId", "unitCampaignId", "consumedQuantity", "source", "expectedVersion"]) {
      expect(names.has(forbidden), `CreateOrderInput.${forbidden} would let the caller choose it`).toBe(false);
    }

    const mutation = rootFieldByName("Mutation", "createOrder")!;
    expect(mutation.text, "createOrder takes CreateOrderInput").toMatch(/input\s*:\s*CreateOrderInput!/);
    expect(returnTypeName(mutation.text), "createOrder still answers the Order it wrote").toBe("Order");
  });

  test("§2.6.3: the Order list a Unit Admin fulfills from is its own read, and a narrow one", () => {
    const field = rootFieldByName("Query", "unitScoutCampaignOrders");
    expect(field, "Query.unitScoutCampaignOrders is missing").toBeDefined();
    expect(field!.text, "the read names the Unit Campaign whose admin is asking").toMatch(/unitCampaignId\s*:\s*ID!/);
    expect(field!.text, "the read names the Scout Campaign the Orders were placed under").toMatch(/campaignId\s*:\s*ID!/);
    expect(field!.text, "the read takes the shared PageInput").toMatch(/page\s*:\s*PageInput/);
    expect(returnTypeName(field!.text), "the read answers a page of Orders").toBe("UnitOrderConnection");
    expect(field!.text, "the read returns a non-null connection").toMatch(/\)\s*:\s*UnitOrderConnection!/);

    const connection = definition("UnitOrderConnection");
    const items = fieldsOf(connection).find((f) => f.name === "items");
    expect(returnTypeName(items!.text), "UnitOrderConnection.items element type").toBe("UnitOrder");
    expect(connection.body, "pageInfo is the shared PageInfo type").toMatch(/pageInfo\s*:\s*PageInfo!/);

    const order = fieldNameSet(definition("UnitOrder"));
    for (const forbidden of ["customerPhone", "phone", "address", "notes", "paymentMethod", "totalAmount", "status", "createdAt"]) {
      expect(order.has(forbidden), `UnitOrder.${forbidden} is not part of administering stock`).toBe(false);
    }
    for (const needed of ["orderId", "unitId", "unitCampaignId", "fulfillmentVersion", "lineItems"]) {
      expect(order.has(needed), `UnitOrder.${needed} is what the next fulfillment carries`).toBe(true);
    }
    const line = fieldNameSet(definition("UnitOrderLine"));
    for (const needed of ["lineItemId", "productId", "quantity", "fulfilledQuantity"]) {
      expect(line.has(needed), `UnitOrderLine.${needed} is what a fulfillment names`).toBe(true);
    }
    for (const forbidden of ["pricePerUnit", "subtotal"]) {
      expect(line.has(forbidden), `UnitOrderLine.${forbidden} is money this wave does not touch`).toBe(false);
    }

    const lineItemId = fieldsOf(definition("UnitOrderLine")).find((f) => f.name === "lineItemId");
    expect(lineItemId!.text, "a pre-Wave-3 line answers no identity").not.toMatch(/lineItemId\s*:\s*ID!/);
    expect(lineItemId!.text, "the line identity is the field a fulfillment names").toMatch(/lineItemId\s*:\s*ID/);
  });

  test("AUTH: no Stage 3 fulfillment type, input, enum, or field carries an auth directive", () => {
    for (const name of [...Object.keys(SS3_TYPE_FIELDS), ...Object.keys(SS3_INPUT_FIELDS), ...Object.keys(SS3_ENUMS), SS3_MODE_ENUM]) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
    for (const name of [...SS3_MUTATION_FIELDS, "orderFulfillments", "unitScoutCampaignOrders"]) {
      const field = rootFieldByName("Mutation", name) ?? rootFieldByName("Query", name);
      expect(field, `${name} is missing`).toBeDefined();
      expect(field!.directives, `${name} must be directive-free`).toEqual([]);
    }
  });
});

const SS31_ENUMS: Record<string, string[]> = {
  ShowAndSellStatus: ["SCHEDULED", "ACTIVE", "ENDED", "CANCELLED", "FINALIZED", "REOPENED"],
};

const SS31_QUERY_FIELDS: string[] = [
  "showAndSell",
  "showAndSells",
  "unitCampaignOpportunities",
  "showAndSellOpportunity",
];

const SS31_MUTATION_FIELDS: string[] = ["createShowAndSell", "updateShowAndSell", "cancelShowAndSell"];

const SS31_INPUTS: string[] = ["CreateShowAndSellInput", "UpdateShowAndSellInput", "CancelShowAndSellInput"];

const SS31_CONNECTION_ITEMS: Record<string, string> = {
  ShowAndSellAdminConnection: "ShowAndSellAdmin",
  ShowAndSellOpportunityConnection: "ShowAndSellOpportunity",
};

const SS31_OUTPUT_TYPES: string[] = [
  "ShowAndSellAdmin",
  "ShowAndSellAdminConnection",
  "ShowAndSellOpportunity",
  "ShowAndSellOpportunitySlot",
  "ParticipantSignup",
  "ShowAndSellOpportunityConnection",
  "CancelShowAndSellPayload",
];

const SS31_TYPE_FIELDS: Record<string, string[]> = {
  ShowAndSellAdmin: [
    "showAndSellId", "unitId", "unitCampaignId", "locationName", "address", "startAt", "endAt",
    "status", "splitMethod", "weOweEnabled", "productIds", "allocations", "slots",
    "openAllocationCount", "slotCount",
    "approvedFinalizationId", "latestFinalizationId", "version", "createdAt", "updatedAt",
    "createdByAccountId", "updatedByAccountId", "cancelledByAccountId", "cancelledAt",
    "cancellationReason",
  ],
  ShowAndSellAdminConnection: ["items", "pageInfo"],
  ShowAndSellOpportunity: [
    "showAndSellId", "locationName", "address", "startAt", "endAt", "status", "splitMethod",
    "weOweEnabled", "timezone", "eventVersion", "slots", "mySignups",
  ],
  ShowAndSellOpportunitySlot: ["slotId", "label", "startAt", "endAt", "capacity", "openCapacity"],
  ParticipantSignup: ["showAndSellId", "slotId", "startAt", "endAt", "status", "actualMinutes", "signupVersion"],
  ShowAndSellOpportunityConnection: ["items", "pageInfo", "unitCampaignName"],
  CancelShowAndSellPayload: ["event", "releasedAllocations", "cancelledSignups"],
  ShowAndSellAllocation: [
    "unitCampaignId", "productId", "showAndSellId", "startAt", "endAt", "status", "allocatedQty",
    "soldQty", "releasedQty", "remainingQty", "version", "createdAt", "updatedAt",
  ],
  ShowAndSellSlot: [
    "showAndSellId", "slotId", "label", "startAt", "endAt", "capacity", "activeSignupCount",
    "version", "createdAt", "updatedAt",
  ],
  ShowAndSellSignup: [
    "showAndSellId", "slotId", "profileId", "unitCampaignId", "campaignId", "status",
    "actualMinutes", "signedUpByAccountId", "confirmedByAccountId", "confirmedAt", "version",
    "createdAt", "updatedAt",
  ],
};

describe("Show & Sell Stage 3.1 event SDL (schema.graphql)", () => {
  test("the event state enum carries exactly the six §9.1 states", () => {
    for (const [name, values] of Object.entries(SS31_ENUMS)) {
      const def = definition(name);
      expect(def.kind, `${name} must be an enum`).toBe("enum");
      const found = def.body.split("\n").map((l) => l.trim()).filter((l) => /^[A-Z][A-Z0-9_]*$/.test(l));
      expect(found, `${name} values`).toEqual(values);
    }
    const signup = definition("SignupStatus");
    expect(signup.kind).toBe("enum");
    const signupValues = signup.body.split("\n").map((l) => l.trim()).filter((l) => /^[A-Z][A-Z0-9_]*$/.test(l));
    expect(signupValues, "SignupStatus values").toEqual(["ACTIVE", "CANCELLED"]);
  });

  test("every §3.1 type and input is present with exactly the contract fields", () => {
    for (const name of [...SS31_OUTPUT_TYPES, ...SS31_INPUTS]) {
      const def = definition(name);
      expect(["type", "input"].includes(def.kind), `${name} must be a type or input`).toBe(true);
    }
    for (const [name, expected] of Object.entries(SS31_TYPE_FIELDS)) {
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
  });

  test("the three event writes are declared, take one input, and answer their own result", () => {
    for (const [mutation, input, returns] of [
      ["createShowAndSell", "CreateShowAndSellInput", "ShowAndSellAdmin"],
      ["updateShowAndSell", "UpdateShowAndSellInput", "ShowAndSellAdmin"],
      ["cancelShowAndSell", "CancelShowAndSellInput", "CancelShowAndSellPayload"],
    ] as const) {
      const field = rootFieldByName("Mutation", mutation);
      expect(field, `Mutation.${mutation} is missing`).toBeDefined();
      expect(field!.text, `${mutation} takes ${input}`).toMatch(new RegExp(`input\\s*:\\s*${input}!`));
      expect(returnTypeName(field!.text), `${mutation} return type`).toBe(returns);
      expect(field!.text, `${mutation} returns a non-null result`).toMatch(new RegExp(`\\):\\s*${returns}!`));
    }
    const payload = fieldsOf(definition("CancelShowAndSellPayload"));
    expect(returnTypeName(payload.find((f) => f.name === "event")!.text)).toBe("ShowAndSellAdmin");
    expect(payload.find((f) => f.name === "releasedAllocations")!.text).toMatch(/:\s*\[ShowAndSellAllocation!\]!/);
    expect(payload.find((f) => f.name === "cancelledSignups")!.text).toMatch(/:\s*\[ShowAndSellSignup!\]!/);
  });

  test("the times are created once and never edited, and every write is idempotent and versioned", () => {
    const create = fieldsOf(definition("CreateShowAndSellInput"));
    for (const [name, pattern] of [
      ["unitCampaignId", /unitCampaignId\s*:\s*ID!/],
      ["locationName", /locationName\s*:\s*String!/],
      ["startAt", /startAt\s*:\s*AWSDateTime!/],
      ["endAt", /endAt\s*:\s*AWSDateTime!/],
    ] as const) {
      expect(create.find((f) => f.name === name)!.text, `CreateShowAndSellInput.${name}`).toMatch(pattern);
    }
    for (const name of ["splitMethod", "weOweEnabled"]) {
      const field = create.find((f) => f.name === name)!;
      expect(field.text, `${name} is chosen, not required`).toMatch(new RegExp(`\\??:\\s*(SplitMethod|Boolean)(?!!)`));
    }

    const update = fieldNameSet(definition("UpdateShowAndSellInput"));
    for (const forbidden of ["startAt", "endAt", "status", "productIds", "unitCampaignId", "hostProfileId"]) {
      expect(update.has(forbidden), `UpdateShowAndSellInput.${forbidden} would break an immutable fact`).toBe(false);
    }

    for (const name of SS31_INPUTS) {
      const fields = fieldsOf(definition(name));
      const idem = fields.find((f) => f.name === "idempotency");
      expect(idem!.text, `${name}.idempotency is required`).toMatch(/idempotency\s*:\s*IdempotencyInput!/);
      const version = fields.find((f) => f.name === "version");
      if (name === "CreateShowAndSellInput") {
        expect(version, "a create carries no version to condition on").toBeUndefined();
      } else {
        expect(returnTypeName(version!.text), `${name}.version is the VersionedInput block`).toBe("VersionedInput");
        expect(version!.text, `${name}.version is required`).toMatch(/version\s*:\s*VersionedInput!/);
      }
    }
    const cancel = fieldsOf(definition("CancelShowAndSellInput"));
    expect(cancel.find((f) => f.name === "reason")!.text).toMatch(/reason\s*:\s*String!/);
  });

  test("the four §3.1 reads keep the admin/participant split and the paging contract", () => {
    const one = rootFieldByName("Query", "showAndSell")!;
    expect(one.text).toContain("showAndSellId: ID!");
    expect(returnTypeName(one.text)).toBe("ShowAndSellAdmin");

    const list = rootFieldByName("Query", "showAndSells")!;
    for (const arg of ["unitCampaignId: ID!", "status: ShowAndSellStatus", "dateRange: DateRangeFilter", "page: PageInput"]) {
      expect(list.text, `showAndSells(${arg}) is missing`).toContain(arg);
    }
    expect(returnTypeName(list.text)).toBe("ShowAndSellAdminConnection");
    expect(list.text).toMatch(/\):\s*ShowAndSellAdminConnection!/);
    expect(list.text, "showAndSells filters to one state").not.toMatch(/status:\s*\[/);

    const opportunities = rootFieldByName("Query", "unitCampaignOpportunities")!;
    for (const arg of ["unitCampaignId: ID!", "includePast: Boolean = false", "page: PageInput"]) {
      expect(opportunities.text, `unitCampaignOpportunities(${arg}) is missing`).toContain(arg);
    }
    expect(returnTypeName(opportunities.text)).toBe("ShowAndSellOpportunityConnection");
    expect(opportunities.text, "unitCampaignOpportunities takes no profileId").not.toContain("profileId");

    const opportunity = rootFieldByName("Query", "showAndSellOpportunity")!;
    for (const arg of ["showAndSellId: ID!", "profileId: ID!"]) {
      expect(opportunity.text, `showAndSellOpportunity(${arg}) is missing`).toContain(arg);
    }
    expect(opportunity.text, "one event's participant view is not a paged list").not.toMatch(/page\s*:\s*PageInput/);
    expect(returnTypeName(opportunity.text)).toBe("ShowAndSellOpportunity");

    for (const [conn, element] of Object.entries(SS31_CONNECTION_ITEMS)) {
      const def = definition(conn);
      expect(returnTypeName(fieldsOf(def).find((f) => f.name === "items")!.text), `${conn}.items`).toBe(element);
      expect(returnTypeName(fieldsOf(def).find((f) => f.name === "pageInfo")!.text), `${conn}.pageInfo`).toBe("PageInfo");
    }
    const slot = fieldsOf(definition("ShowAndSellOpportunitySlot"));
    expect(slot.find((f) => f.name === "openCapacity")!.text).toMatch(/openCapacity\s*:\s*Int!/);
    expect(fieldNameSet(definition("ShowAndSellOpportunitySlot")).has("activeSignupCount"), "a participant must not see the maintained counter itself").toBe(false);
  });

  test("the participant projections carry no administrative field, under any spelling", () => {
    const ADMINISTRATIVE = [
      "unitId", "unitCampaignId", "campaignId", "profileId", "version", "createdAt", "updatedAt",
      "createdByAccountId", "updatedByAccountId", "cancelledByAccountId", "cancelledAt",
      "cancellationReason", "allocatedQty", "soldQty", "releasedQty", "remainingQty",
      "activeSignupCount", "productIds", "approvedFinalizationId", "latestFinalizationId",
      "signedUpByAccountId", "confirmedByAccountId", "confirmedAt", "amountCents", "buyerName",
      "reason", "actorAccountId",
    ];
    for (const type of ["ShowAndSellOpportunity", "ShowAndSellOpportunitySlot", "ParticipantSignup"]) {
      const names = fieldNameSet(definition(type));
      for (const field of ADMINISTRATIVE) {
        expect(names.has(field), `${type}.${field} would disclose an administrative fact`).toBe(false);
      }
    }
    const admin = fieldNameSet(definition("ShowAndSellAdmin"));
    for (const needed of ["unitId", "unitCampaignId", "version", "productIds", "cancellationReason", "cancelledByAccountId"]) {
      expect(admin.has(needed), `ShowAndSellAdmin.${needed} is the audit the admin surface exists to carry`).toBe(true);
    }
  });

  test("AUTH: no §3.1 type, input, enum, or root field carries an auth directive", () => {
    for (const name of [...SS31_OUTPUT_TYPES, ...SS31_INPUTS, ...Object.keys(SS31_ENUMS)]) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
    for (const name of [...SS31_QUERY_FIELDS, ...SS31_MUTATION_FIELDS]) {
      const field = rootFieldByName("Query", name) ?? rootFieldByName("Mutation", name);
      expect(field, `${name} is missing`).toBeDefined();
      expect(field!.directives, `${name} must be directive-free (Cognito-only)`).toEqual([]);
    }
  });

  test("no §3.1 type or field name is a reserved or invalid GraphQL token", () => {
    const RESERVED = new Set([
      "query", "mutation", "subscription", "type", "input", "interface", "enum", "union",
      "scalar", "implements", "extend", "directive", "schema", "fragment", "on", "repeatable",
    ]);
    const NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;
    const names = [
      ...SS31_QUERY_FIELDS, ...SS31_MUTATION_FIELDS, ...SS31_OUTPUT_TYPES, ...SS31_INPUTS,
      ...Object.keys(SS31_ENUMS),
    ];
    for (const name of names) {
      expect(NAME.test(name), `${name} must be a valid GraphQL Name`).toBe(true);
      expect(RESERVED.has(name), `${name} is a reserved GraphQL keyword`).toBe(false);
    }
  });
});

const SS32_QUERY_FIELDS: string[] = ["eventInventoryAllocations"];

const SS32_MUTATION_FIELDS: string[] = ["assignShowAndSellInventory"];

const SS32_INPUTS: string[] = ["AssignShowAndSellInventoryInput", "AllocationTargetInput"];

const SS32_OUTPUT_TYPES: string[] = [
  "AssignShowAndSellInventoryPayload",
  "AllocationWarning",
  "EventInventoryAllocationConnection",
];

const SS32_TYPE_FIELDS: Record<string, string[]> = {
  AssignShowAndSellInventoryInput: ["showAndSellId", "items", "version", "idempotency"],
  AllocationTargetInput: ["productId", "quantity"],
  AssignShowAndSellInventoryPayload: ["allocations", "inventoryPositions", "warnings"],
  AllocationWarning: ["code", "productId", "currentStockQty", "assignedQty", "overageQty", "message"],
  EventInventoryAllocationConnection: ["items", "pageInfo"],
};

describe("Show & Sell Stage 3.2 stock-assignment SDL (schema.graphql)", () => {
  test("every §3.2 type and input is present with exactly the contract fields", () => {
    for (const name of [...SS32_OUTPUT_TYPES, ...SS32_INPUTS]) {
      const def = definition(name);
      expect(["type", "input"].includes(def.kind), `${name} must be a type or input`).toBe(true);
    }
    for (const [name, expected] of Object.entries(SS32_TYPE_FIELDS)) {
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
  });

  test("one save names a batch of absolute targets, is versioned and idempotent, and edits no immutable fact", () => {
    const field = rootFieldByName("Mutation", "assignShowAndSellInventory");
    expect(field, "Mutation.assignShowAndSellInventory is missing").toBeDefined();
    expect(field!.text, "the mutation takes one input").toMatch(/input\s*:\s*AssignShowAndSellInventoryInput!/);
    expect(field!.text, "and answers a non-null result").toMatch(/\):\s*AssignShowAndSellInventoryPayload!/);

    const input = fieldsOf(definition("AssignShowAndSellInventoryInput"));
    expect(input.find((f) => f.name === "showAndSellId")!.text).toMatch(/showAndSellId\s*:\s*ID!/);
    expect(input.find((f) => f.name === "items")!.text, "items is a non-empty list of non-null targets").toMatch(
      /items\s*:\s*\[AllocationTargetInput!\]!/,
    );
    expect(returnTypeName(input.find((f) => f.name === "version")!.text)).toBe("VersionedInput");
    expect(input.find((f) => f.name === "version")!.text).toMatch(/version\s*:\s*VersionedInput!/);
    expect(input.find((f) => f.name === "idempotency")!.text).toMatch(/idempotency\s*:\s*IdempotencyInput!/);

    const target = fieldsOf(definition("AllocationTargetInput"));
    expect(target.find((f) => f.name === "productId")!.text).toMatch(/productId\s*:\s*ID!/);
    expect(target.find((f) => f.name === "quantity")!.text).toMatch(/quantity\s*:\s*Int!/);
    const names = fieldNameSet(definition("AssignShowAndSellInventoryInput"));
    names.forEach((name) => expect(name, "the input block carries no quantity").not.toMatch(/Qty$|quantity/i));
    for (const forbidden of [
      "deltaQty",
      "changeQty",
      "kernelPhysicalQty",
      "soldQty",
      "releasedQty",
      "status",
      "startAt",
      "endAt",
      "unitCampaignId",
      "profileId",
    ]) {
      expect(names.has(forbidden), `AssignShowAndSellInventoryInput.${forbidden} would let a caller move what only a workflow moves`).toBe(false);
    }
    expect(fieldNameSet(definition("AllocationTargetInput")).has("status"), "an assignment cannot close or re-open a row").toBe(false);
  });

  test("the answer is the event's rows, its positions, and its warnings — never a verdict or a total", () => {
    const payload = fieldsOf(definition("AssignShowAndSellInventoryPayload"));
    expect(payload.find((f) => f.name === "allocations")!.text).toMatch(/:\s*\[ShowAndSellAllocation!\]!/);
    expect(payload.find((f) => f.name === "inventoryPositions")!.text).toMatch(/:\s*\[InventoryPosition!\]!/);
    expect(payload.find((f) => f.name === "warnings")!.text).toMatch(/:\s*\[AllocationWarning!\]!/);

    const warning = fieldsOf(definition("AllocationWarning"));
    for (const [name, pattern] of [
      ["productId", /productId\s*:\s*ID!/],
      ["currentStockQty", /currentStockQty\s*:\s*Int!/],
      ["assignedQty", /assignedQty\s*:\s*Int!/],
      ["overageQty", /overageQty\s*:\s*Int!/],
      ["message", /message\s*:\s*String!/],
      ["code", /code\s*:\s*String!/],
    ] as const) {
      expect(warning.find((f) => f.name === name)!.text, `AllocationWarning.${name}`).toMatch(pattern);
    }
    for (const forbidden of ["severity", "allowed", "ok", "isWarning", "clamped"]) {
      expect(fieldNameSet(definition("AllocationWarning")).has(forbidden), `${forbidden} would grade a warning the caller must state`).toBe(false);
    }
  });

  test("the allocation read is raw rows with its three filters and paging, and no server-side aggregate", () => {
    const query = rootFieldByName("Query", "eventInventoryAllocations");
    expect(query, "Query.eventInventoryAllocations is missing").toBeDefined();
    for (const arg of [
      "unitCampaignId: ID!",
      "productId: ID",
      "showAndSellId: ID",
      "status: AllocationStatus",
      "page: PageInput",
    ]) {
      expect(query!.text, `eventInventoryAllocations(${arg}) is missing`).toContain(arg);
    }
    expect(query!.text).toMatch(/\):\s*EventInventoryAllocationConnection!/);
    for (const name of ["productId", "showAndSellId", "status"]) {
      expect(query!.text, `eventInventoryAllocations.${name} filters to one value`).not.toMatch(new RegExp(`${name}:\\s*\\[`));
    }
    expect(query!.text, "the caller does not choose the Unit").not.toMatch(/unitId\s*:/);
    expect(query!.text, "the caller does not choose a Scout").not.toMatch(/profileId\s*:/);

    const connection = fieldsOf(definition("EventInventoryAllocationConnection"));
    expect(connection.find((f) => f.name === "items")!.text).toMatch(/:\s*\[ShowAndSellAllocation!\]!/);
    expect(returnTypeName(connection.find((f) => f.name === "pageInfo")!.text)).toBe("PageInfo");
    const aggregate = [...fieldNameSet(definition("EventInventoryAllocationConnection"))].filter((name) =>
      /total|summary|report|count|assigned|overage/i.test(name),
    );
    expect(aggregate, "the allocation connection carries no aggregate").toEqual([]);
  });

  test("AUTH: no §3.2 type, input, or root field carries an auth directive", () => {
    for (const name of [...SS32_OUTPUT_TYPES, ...SS32_INPUTS]) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
    for (const name of [...SS32_QUERY_FIELDS, ...SS32_MUTATION_FIELDS]) {
      const field = rootFieldByName("Query", name) ?? rootFieldByName("Mutation", name);
      expect(field, `${name} is missing`).toBeDefined();
      expect(field!.directives, `${name} must be directive-free (Cognito-only)`).toEqual([]);
    }
  });
});

const SS33_MUTATION_FIELDS: string[] = ["upsertShowAndSellSlot", "deleteShowAndSellSlot"];

const SS33_INPUTS: string[] = ["UpsertShowAndSellSlotInput", "DeleteShowAndSellSlotInput"];

const SS33_TYPE_FIELDS: Record<string, string[]> = {
  UpsertShowAndSellSlotInput: [
    "showAndSellId", "slotId", "label", "startAt", "endAt", "capacity",
    "version", "slotVersion", "idempotency",
  ],
  DeleteShowAndSellSlotInput: ["showAndSellId", "slotId", "version", "idempotency"],
};

describe("Show & Sell Stage 3.3 slot-board SDL (schema.graphql)", () => {
  test("every §3.3 input is present with exactly the contract fields", () => {
    for (const name of SS33_INPUTS) {
      expect(definition(name).kind, `${name} must be an input`).toBe("input");
    }
    for (const [name, expected] of Object.entries(SS33_TYPE_FIELDS)) {
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
  });

  test("a create names no slot, an edit names its version, and neither names a tenant", () => {
    const field = rootFieldByName("Mutation", "upsertShowAndSellSlot");
    expect(field, "Mutation.upsertShowAndSellSlot is missing").toBeDefined();
    expect(field!.text, "the mutation takes one input").toMatch(/input\s*:\s*UpsertShowAndSellSlotInput!/);
    expect(field!.text).toMatch(/\):\s*ShowAndSellSlot!/);
    expect(returnTypeName(field!.text), "upsertShowAndSellSlot answers the §3.1 slot type").toBe("ShowAndSellSlot");

    const input = fieldsOf(definition("UpsertShowAndSellSlotInput"));
    expect(input.find((f) => f.name === "showAndSellId")!.text).toMatch(/showAndSellId\s*:\s*ID!/);
    expect(input.find((f) => f.name === "slotId")!.text, "slotId is optional: a create omits it").toMatch(/slotId\s*:\s*ID\s*$/m);
    expect(input.find((f) => f.name === "slotVersion")!.text, "slotVersion is optional").toMatch(
      /slotVersion\s*:\s*VersionedInput\s*$/m,
    );
    expect(input.find((f) => f.name === "version")!.text).toMatch(/version\s*:\s*VersionedInput!/);
    expect(input.find((f) => f.name === "idempotency")!.text).toMatch(/idempotency\s*:\s*IdempotencyInput!/);
    for (const [name, pattern] of [
      ["startAt", /startAt\s*:\s*AWSDateTime!/],
      ["endAt", /endAt\s*:\s*AWSDateTime!/],
      ["capacity", /capacity\s*:\s*Int!/],
      ["label", /label\s*:\s*String\s*$/m],
    ] as const) {
      expect(input.find((f) => f.name === name)!.text, `UpsertShowAndSellSlotInput.${name}`).toMatch(pattern);
    }
    const names = fieldNameSet(definition("UpsertShowAndSellSlotInput"));
    for (const forbidden of [
      "unitId",
      "unitCampaignId",
      "profileId",
      "status",
      "activeSignupCount",
      "createdAt",
      "updatedAt",
      "durationMinutes",
      "startMinute",
      "step",
    ]) {
      expect(names.has(forbidden), `UpsertShowAndSellSlotInput.${forbidden} would move a fact only the server owns`).toBe(false);
    }
  });

  test("a deletion names parent, slot, version and key, and answers a plain boolean", () => {
    const field = rootFieldByName("Mutation", "deleteShowAndSellSlot");
    expect(field, "Mutation.deleteShowAndSellSlot is missing").toBeDefined();
    expect(field!.text).toMatch(/input\s*:\s*DeleteShowAndSellSlotInput!/);
    expect(returnTypeName(field!.text), "deleteShowAndSellSlot answers a plain boolean").toBe("Boolean");
    expect(field!.text).toMatch(/\):\s*Boolean!/);

    const input = fieldsOf(definition("DeleteShowAndSellSlotInput"));
    expect(input.find((f) => f.name === "showAndSellId")!.text, "the parent is part of the slot's key").toMatch(
      /showAndSellId\s*:\s*ID!/,
    );
    expect(input.find((f) => f.name === "slotId")!.text, "a deletion always names its row").toMatch(/slotId\s*:\s*ID!/);
    expect(input.find((f) => f.name === "version")!.text).toMatch(/version\s*:\s*VersionedInput!/);
    expect(input.find((f) => f.name === "idempotency")!.text).toMatch(/idempotency\s*:\s*IdempotencyInput!/);
    for (const forbidden of ["slotVersion", "status", "force", "cascade", "cancelSignups", "unitId", "profileId"]) {
      expect(
        fieldNameSet(definition("DeleteShowAndSellSlotInput")).has(forbidden),
        `DeleteShowAndSellSlotInput.${forbidden} would let a deletion drop a participant or re-check a number the caller cannot hold`,
      ).toBe(false);
    }
  });

  test("AUTH: no §3.3 input or root field carries an auth directive", () => {
    for (const name of SS33_INPUTS) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
    for (const name of SS33_MUTATION_FIELDS) {
      const field = rootFieldByName("Mutation", name);
      expect(field, `${name} is missing`).toBeDefined();
      expect(field!.directives, `${name} must be directive-free (Cognito-only)`).toEqual([]);
    }
  });
});

const SS34_QUERY_FIELDS: string[] = [
  "showAndSellSignups",
  "myScoutCommitments",
  "showAndSellSignupCalendarData",
];

const SS34_MUTATION_FIELDS: string[] = [
  "signupScoutForShowAndSellSlot",
  "cancelShowAndSellSignup",
  "confirmShowAndSellWork",
];

const SS34_INPUTS: string[] = [
  "SignupShowAndSellSlotInput",
  "CancelShowAndSellSignupInput",
  "ConfirmShowAndSellWorkInput",
  "ConfirmShowAndSellWorkLineInput",
];

const SS34_OUTPUT_TYPES: string[] = [
  "ParticipantCommitment",
  "ParticipantCommitmentConnection",
  "ShowAndSellSignupConnection",
  "ShowAndSellWorkPreview",
  "ConfirmShowAndSellWorkPayload",
  "CalendarInviteData",
];

const SS34_TYPE_FIELDS: Record<string, string[]> = {
  SignupShowAndSellSlotInput: ["showAndSellId", "slotId", "campaignId", "profileId", "idempotency"],
  CancelShowAndSellSignupInput: ["showAndSellId", "slotId", "profileId", "version", "idempotency"],
  ConfirmShowAndSellWorkInput: ["showAndSellId", "work", "version", "idempotency"],
  ConfirmShowAndSellWorkLineInput: ["slotId", "profileId", "actualMinutes"],
  ParticipantCommitment: ["showAndSellId", "slotId", "startAt", "endAt", "status", "signupVersion"],
  ShowAndSellWorkPreview: [
    "eventVersion",
    "totalConfirmedMinutes",
    "confirmedWorkRows",
    "confirmedParticipants",
    "minimumFinalizationActions",
  ],
  ConfirmShowAndSellWorkPayload: ["work", "preview"],
  CalendarInviteData: [
    "unitId",
    "unitDisplayName",
    "unitCampaignId",
    "unitCampaignName",
    "showAndSellId",
    "slotId",
    "profileId",
    "slotLabel",
    "locationName",
    "address",
    "timezone",
    "slotStartAt",
    "slotEndAt",
  ],
};

describe("Show & Sell Stage 3.4 signup and work SDL (schema.graphql)", () => {
  test("every §3.4 type and input is present with exactly the contract fields", () => {
    for (const name of SS34_INPUTS) {
      expect(definition(name).kind, `${name} must be an input`).toBe("input");
    }
    for (const name of SS34_OUTPUT_TYPES) {
      expect(definition(name).kind, `${name} must be an object type`).toBe("type");
    }
    for (const [name, expected] of Object.entries(SS34_TYPE_FIELDS)) {
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
  });

  test("a signup names event, slot, Scout Campaign and Scout, and never a Unit", () => {
    const input = fieldsOf(definition("SignupShowAndSellSlotInput"));
    expect(input.find((f) => f.name === "showAndSellId")!.text).toMatch(/showAndSellId\s*:\s*ID!/);
    expect(input.find((f) => f.name === "slotId")!.text).toMatch(/slotId\s*:\s*ID!/);
    expect(input.find((f) => f.name === "campaignId")!.text).toMatch(/campaignId\s*:\s*ID!/);
    expect(input.find((f) => f.name === "profileId")!.text).toMatch(/profileId\s*:\s*ID!/);
    expect(input.find((f) => f.name === "idempotency")!.text).toMatch(/idempotency\s*:\s*IdempotencyInput!/);
    const names = fieldNameSet(definition("SignupShowAndSellSlotInput"));
    for (const forbidden of ["unitId", "unitCampaignId", "version", "capacity", "signedUpByAccountId", "status"]) {
      expect(names.has(forbidden), `SignupShowAndSellSlotInput.${forbidden} would move a fact only the server owns`).toBe(false);
    }
  });

  test("a cancellation carries the signup version, and a work row the slot and Scout it belongs to", () => {
    const cancel = fieldsOf(definition("CancelShowAndSellSignupInput"));
    expect(cancel.find((f) => f.name === "version")!.text, "the caller names the signup version it read").toMatch(
      /version\s*:\s*VersionedInput!/,
    );
    for (const forbidden of ["slotVersion", "reason", "force", "unitId"]) {
      expect(fieldNameSet(definition("CancelShowAndSellSignupInput")).has(forbidden)).toBe(false);
    }

    const line = fieldsOf(definition("ConfirmShowAndSellWorkLineInput"));
    expect(line.find((f) => f.name === "actualMinutes")!.text).toMatch(/actualMinutes\s*:\s*Int!/);
    const batch = fieldsOf(definition("ConfirmShowAndSellWorkInput"));
    expect(batch.find((f) => f.name === "work")!.text, "one batch is a list of non-null rows").toMatch(
      /work\s*:\s*\[ConfirmShowAndSellWorkLineInput!\]!/,
    );
    expect(batch.find((f) => f.name === "version")!.text).toMatch(/version\s*:\s*VersionedInput!/);
  });

  test("the two reads answer connections on the shared pagination contract", () => {
    const connections: Record<string, string> = {
      ShowAndSellSignupConnection: "ShowAndSellSignup",
      ParticipantCommitmentConnection: "ParticipantCommitment",
    };
    for (const [connection, element] of Object.entries(connections)) {
      const item = fieldsOf(definition(connection)).find((f) => f.name === "items")!;
      expect(item.text, `${connection}.items`).toMatch(new RegExp(`items\\s*:\\s*\\[${element}!\\]!`));
      expect(fieldsOf(definition(connection)).find((f) => f.name === "pageInfo")!.text).toMatch(/pageInfo\s*:\s*PageInfo!/);
    }
    for (const name of ["showAndSellSignups", "myScoutCommitments"]) {
      const field = rootFieldByName("Query", name);
      expect(field, `Query.${name} is missing`).toBeDefined();
      expect(field!.text, `${name} takes the shared page input`).toMatch(/page\s*:\s*PageInput/);
    }
  });

  test("the calendar-data answer is facts only: no file, URL, artifact, or timestamp of its own", () => {
    const calendar = definition("CalendarInviteData");
    for (const field of fieldsOf(calendar)) {
      expect(field.text, `CalendarInviteData.${field.name} must not be a URL scalar`).not.toMatch(/AWSURL/);
    }
    for (const forbidden of [
      "url",
      "downloadUrl",
      "fileUrl",
      "ics",
      "vevent",
      "content",
      "body",
      "bytes",
      "fileName",
      "mimeType",
      "attachment",
      "dtStamp",
      "generatedAt",
      "sentAt",
      "notification",
      "message",
    ]) {
      expect(fieldNameSet(calendar).has(forbidden), `CalendarInviteData.${forbidden} would be a server artifact`).toBe(false);
    }
    for (const required of ["unitId", "unitCampaignId", "showAndSellId", "slotId", "profileId", "timezone", "slotStartAt", "slotEndAt"]) {
      expect(fieldNameSet(calendar).has(required), `CalendarInviteData.${required} is part of the stable identity`).toBe(true);
    }
    expect(rootFieldByName("Query", "showAndSellSignupCalendarData")!.text).toMatch(/\):\s*CalendarInviteData!/);
  });

  test("the work preview is computed and never approved: no credit or sale fields", () => {
    const preview = fieldNameSet(definition("ShowAndSellWorkPreview"));
    for (const forbidden of ["credit", "creditCents", "approval", "approvedAt", "sales", "revenue", "weOwe"]) {
      expect(preview.has(forbidden), `ShowAndSellWorkPreview.${forbidden} would approve what only finalization approves`).toBe(false);
    }
    const payload = fieldsOf(definition("ConfirmShowAndSellWorkPayload"));
    expect(payload.find((f) => f.name === "work")!.text, "the rows it wrote, with their audit").toMatch(/work\s*:\s*\[ShowAndSellSignup!\]!/);
    expect(payload.find((f) => f.name === "preview")!.text).toMatch(/preview\s*:\s*ShowAndSellWorkPreview!/);
  });

  test("the participant answers carry no actor, account, or Unit-bookkeeping field", () => {
    for (const name of ["ParticipantSignup", "ParticipantCommitment"]) {
      const names = fieldNameSet(definition(name));
      for (const forbidden of [
        "signedUpByAccountId",
        "confirmedByAccountId",
        "confirmedAt",
        "updatedByAccountId",
        "unitId",
        "unitName",
        "allocatedProductCount",
        "actualMinutesOnEvent",
      ]) {
        expect(names.has(forbidden), `${name}.${forbidden} would leak the administrative surface (SEC-04)`).toBe(false);
      }
    }
  });

  test("AUTH: no §3.4 type, input, or root field carries an auth directive", () => {
    for (const name of [...SS34_INPUTS, ...SS34_OUTPUT_TYPES]) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
    for (const name of [...SS34_QUERY_FIELDS, ...SS34_MUTATION_FIELDS]) {
      const field = rootFieldByName("Query", name) ?? rootFieldByName("Mutation", name);
      expect(field, `${name} is missing`).toBeDefined();
      expect(field!.directives, `${name} must be directive-free (Cognito-only)`).toEqual([]);
    }
  });
});

const SS5_SALE_TYPE_FIELDS: Record<string, string[]> = {
  ShowAndSellSaleLine: [
    "lineItemId",
    "productId",
    "productNameSnapshot",
    "unitPriceCentsSnapshot",
    "immediateQty",
    "weOweQty",
    "subtotalCents",
  ],
  SalePaymentSnapshot: ["methodCode", "displayName", "otherDetails"],
  ShowAndSellSale: [
    "saleId",
    "showAndSellId",
    "unitId",
    "unitCampaignId",
    "saleAt",
    "enteredByAccountId",
    "buyerName",
    "buyerPhone",
    "buyerEmail",
    "lineItems",
    "totalCents",
    "paymentMethodSnapshot",
    "revision",
    "status",
    "voidedByAccountId",
    "voidedAt",
    "createdAt",
    "updatedAt",
    "expectedCashCents",
  ],
  ShowAndSellSaleRevision: [
    "saleId",
    "showAndSellId",
    "revision",
    "saleAt",
    "enteredByAccountId",
    "buyerName",
    "buyerPhone",
    "buyerEmail",
    "lineItems",
    "totalCents",
    "paymentMethodSnapshot",
    "status",
    "correctedByAccountId",
    "correctedAt",
    "reason",
  ],
  WeOweObligation: [
    "weOweId",
    "unitCampaignId",
    "showAndSellId",
    "saleId",
    "lineItemId",
    "buyerName",
    "productId",
    "productNameSnapshot",
    "originalQty",
    "fulfilledQty",
    "cancelledQty",
    "reservedQty",
    "remainingQty",
    "uncoveredQty",
    "valueCentsSnapshot",
    "status",
    "closeReason",
    "version",
    "createdAt",
    "closedAt",
  ],
  ShowAndSellSalePayload: [
    "sale",
    "priorRevision",
    "obligations",
    "allocations",
    "inventoryPositions",
    "eventVersion",
    "draftOnly",
    "warnings",
  ],
};

const SS5_INPUT_FIELDS: Record<string, string[]> = {
  ShowAndSellSaleLineInput: ["productId", "immediateQty", "weOweQty"],
  ShowAndSellCorrectionLineInput: ["lineItemId", "productId", "immediateQty", "weOweQty"],
  CreateShowAndSellSaleInput: [
    "showAndSellId",
    "saleAt",
    "buyerName",
    "buyerPhone",
    "buyerEmail",
    "lineItems",
    "paymentMethodCode",
    "otherDetails",
    "version",
    "idempotency",
  ],
  CorrectShowAndSellSaleInput: [
    "showAndSellId",
    "saleId",
    "saleVersion",
    "version",
    "buyerName",
    "buyerPhone",
    "buyerEmail",
    "lineItems",
    "paymentMethodCode",
    "otherDetails",
    "reason",
    "idempotency",
  ],
  VoidShowAndSellSaleInput: ["showAndSellId", "saleId", "saleVersion", "version", "reason", "idempotency"],
};

describe("Show & Sell Wave 5.2 sale SDL (schema.graphql)", () => {
  test("every sale type is an object type carrying exactly the contract fields", () => {
    for (const [name, expected] of Object.entries(SS5_SALE_TYPE_FIELDS)) {
      expect(definition(name).kind, `${name} must be an object type`).toBe("type");
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
  });

  test("every sale input carries exactly the fields a caller may choose", () => {
    for (const [name, expected] of Object.entries(SS5_INPUT_FIELDS)) {
      expect(definition(name).kind, `${name} must be an input`).toBe("input");
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
  });

  test("the archived prior revision is reachable, and a create has none", () => {
    const payload = fieldsOf(definition("ShowAndSellSalePayload"));
    const prior = payload.find((f) => f.name === "priorRevision");
    expect(prior, "ShowAndSellSalePayload.priorRevision is missing").toBeDefined();
    expect(prior!.text).toMatch(/priorRevision\s*:\s*ShowAndSellSaleRevision(?!!)/);
    expect(returnTypeName(prior!.text)).toBe("ShowAndSellSaleRevision");
    expect(definition("ShowAndSellSaleRevision").kind).toBe("type");
  });

  test("the sale answer reports the rows the write moved, not a count of them", () => {
    const payload = fieldsOf(definition("ShowAndSellSalePayload"));
    const listTypes: Record<string, string> = {
      sale: "ShowAndSellSale",
      obligations: "WeOweObligation",
      allocations: "ShowAndSellAllocation",
      inventoryPositions: "InventoryPosition",
      warnings: "AllocationWarning",
    };
    for (const [field, typeName] of Object.entries(listTypes)) {
      const entry = payload.find((f) => f.name === field);
      expect(entry, `ShowAndSellSalePayload.${field} is missing`).toBeDefined();
      expect(returnTypeName(entry!.text), `ShowAndSellSalePayload.${field}`).toBe(typeName);
    }
  });

  test("a correction and a void both carry the sale revision and the event version, and a reason", () => {
    for (const name of ["CorrectShowAndSellSaleInput", "VoidShowAndSellSaleInput"]) {
      const input = fieldsOf(definition(name));
      expect(input.find((f) => f.name === "saleVersion")!.text).toMatch(/saleVersion\s*:\s*VersionedInput!/);
      expect(input.find((f) => f.name === "version")!.text).toMatch(/version\s*:\s*VersionedInput!/);
      expect(input.find((f) => f.name === "reason")!.text).toMatch(/reason\s*:\s*String!/);
      expect(input.find((f) => f.name === "idempotency")!.text).toMatch(/idempotency\s*:\s*IdempotencyInput!/);
    }
    const create = fieldNameSet(definition("CreateShowAndSellSaleInput"));
    for (const forbidden of ["saleId", "saleVersion", "reason"]) {
      expect(create.has(forbidden), `CreateShowAndSellSaleInput.${forbidden} would let a caller name the sale`).toBe(false);
    }
  });

  test("nothing the server derives is a sale or correction line argument (§7.1)", () => {
    for (const name of ["ShowAndSellSaleLineInput", "ShowAndSellCorrectionLineInput"]) {
      const names = fieldNameSet(definition(name));
      for (const forbidden of [
        "lineItemId",
        "unitPriceCentsSnapshot",
        "productNameSnapshot",
        "subtotalCents",
        "totalCents",
        "quantity",
        "unitCampaignId",
        "profileId",
      ]) {
        if (name === "ShowAndSellCorrectionLineInput" && forbidden === "lineItemId") {
          expect(names.has(forbidden), "a correction addresses an existing line by its stable id").toBe(true);
          continue;
        }
        expect(names.has(forbidden), `${name}.${forbidden} would be a caller-supplied price or identity`).toBe(false);
      }
    }
    for (const name of ["CreateShowAndSellSaleInput", "CorrectShowAndSellSaleInput", "VoidShowAndSellSaleInput"]) {
      const names = fieldNameSet(definition(name));
      for (const forbidden of ["totalCents", "expectedCashCents", "paymentMethodName", "amountCents", "saleId2"]) {
        expect(names.has(forbidden), `${name}.${forbidden} would be a caller-supplied amount`).toBe(false);
      }
    }
  });

  test("each sale mutation takes its one input and answers ShowAndSellSalePayload", () => {
    const roots: Record<string, string> = {
      createShowAndSellSale: "CreateShowAndSellSaleInput",
      correctShowAndSellSale: "CorrectShowAndSellSaleInput",
      voidShowAndSellSale: "VoidShowAndSellSaleInput",
    };
    for (const [field, input] of Object.entries(roots)) {
      const entry = rootFieldByName("Mutation", field);
      expect(entry, `Mutation.${field} is missing`).toBeDefined();
      expect(entry!.text).toMatch(new RegExp(`${field}\\(\\s*input:\\s*${input}!\\s*\\)`));
      expect(returnTypeName(entry!.text)).toBe("ShowAndSellSalePayload");
      expect(entry!.directives, `${field} must be directive-free (Cognito-only)`).toEqual([]);
    }
  });

  test("AUTH: no sale type, input, or root field carries an auth directive", () => {
    for (const name of [...Object.keys(SS5_SALE_TYPE_FIELDS), ...Object.keys(SS5_INPUT_FIELDS)]) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
  });
});

const SS53_ENUMS: Record<string, string[]> = {
  WeOweStatus: ["OPEN", "CLOSED"],
  WeOweCloseReason: ["FULFILLED", "CANCELLED"],
  WeOweFulfillmentSource: ["KERNEL_STOCK", "EXTERNAL_COUNCIL"],
};

const SS53_TYPE_FIELDS: Record<string, string[]> = {
  WeOweObligation: [
    "weOweId",
    "unitCampaignId",
    "showAndSellId",
    "saleId",
    "lineItemId",
    "buyerName",
    "productId",
    "productNameSnapshot",
    "originalQty",
    "fulfilledQty",
    "cancelledQty",
    "reservedQty",
    "remainingQty",
    "uncoveredQty",
    "valueCentsSnapshot",
    "status",
    "closeReason",
    "version",
    "createdAt",
    "closedAt",
  ],
  WeOweFulfillment: [
    "fulfillmentId",
    "weOweId",
    "quantity",
    "source",
    "inventoryMovementId",
    "actorAccountId",
    "createdAt",
  ],
  WeOweObligationDetail: ["obligation", "fulfillments"],
  WeOweObligationConnection: ["items", "pageInfo"],
  SetWeOweReservationPayload: ["obligation", "inventoryPosition"],
  FulfillWeOwePayload: ["obligation", "fulfillment", "inventoryPosition"],
};

const SS53_INPUT_FIELDS: Record<string, string[]> = {
  SetWeOweReservationInput: ["weOweId", "targetReservedQty", "version", "idempotency"],
  FulfillWeOweInput: ["weOweId", "quantity", "source", "version", "idempotency"],
};

describe("Show & Sell Wave 5.3 We Owe SDL (schema.graphql)", () => {
  test("every We Owe enum carries exactly the report vocabulary", () => {
    for (const [name, values] of Object.entries(SS53_ENUMS)) {
      const def = definition(name);
      expect(def.kind, `${name} must be an enum`).toBe("enum");
      const found = def.body
        .split("\n")
        .map((line) => line.trim())
        .filter((line) => /^[A-Z][A-Z0-9_]*$/.test(line));
      expect(found, `${name} values`).toEqual(values);
    }
  });

  test("every We Owe object type and payload carries exactly the contract fields", () => {
    for (const [name, expected] of Object.entries(SS53_TYPE_FIELDS)) {
      expect(definition(name).kind, `${name} must be an object type`).toBe("type");
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
  });

  test("every We Owe input carries exactly the caller-chosen fields", () => {
    for (const [name, expected] of Object.entries(SS53_INPUT_FIELDS)) {
      expect(definition(name).kind, `${name} must be an input`).toBe("input");
      expect([...fieldNameSet(definition(name))], `${name} fields`).toEqual(expected);
    }
  });

  test("the We Owe inputs take the obligation identity and the write, never a derived number", () => {
    const reservation = fieldsOf(definition("SetWeOweReservationInput"));
    expect(reservation.find((f) => f.name === "targetReservedQty")!.text).toMatch(/targetReservedQty\s*:\s*Int!/);
    const fulfillment = fieldsOf(definition("FulfillWeOweInput"));
    expect(fulfillment.find((f) => f.name === "quantity")!.text).toMatch(/quantity\s*:\s*Int!/);
    expect(fulfillment.find((f) => f.name === "source")!.text).toMatch(/source\s*:\s*WeOweFulfillmentSource!/);
    for (const field of [...reservation, ...fulfillment]) {
      if (field.name === "idempotency") {
        expect(field.text).toMatch(/idempotency\s*:\s*IdempotencyInput!/);
      } else if (field.name !== "weOweId") {
        expect(field.text).not.toMatch(/ID!$/);
      }
    }
  });

  test("the direct read answers the obligation and its history; the list answers a page of obligations", () => {
    const direct = rootFieldByName("Query", "weOweObligation");
    expect(direct, "Query.weOweObligation is missing").toBeDefined();
    expect(direct!.text).toMatch(/weOweObligation\(\s*weOweId:\s*ID!\s*\)/);
    expect(returnTypeName(direct!.text)).toBe("WeOweObligationDetail");
    expect(direct!.directives).toEqual([]);

    const list = rootFieldByName("Query", "weOweObligations");
    expect(list, "Query.weOweObligations is missing").toBeDefined();
    expect(returnTypeName(list!.text)).toBe("WeOweObligationConnection");
    expect(list!.directives).toEqual([]);
    const args = fieldsOf(definition("WeOweObligationConnection"));
    expect([...fieldNameSet(definition("WeOweObligationConnection"))]).toEqual(["items", "pageInfo"]);
    expect(args.find((f) => f.name === "items")!.text).toMatch(/items\s*:\s*\[WeOweObligation!\]!/);

    const connection = fieldsOf(definition("WeOweObligationConnection"));
    expect(connection.find((f) => f.name === "pageInfo")!.text).toMatch(/pageInfo\s*:\s*PageInfo!/);
  });

  test("setWeOweReservation and fulfillWeOwe take their one input and answers the contract payload", () => {
    const roots: Record<string, string> = {
      setWeOweReservation: "SetWeOweReservationInput",
      fulfillWeOwe: "FulfillWeOweInput",
    };
    const answers: Record<string, string> = {
      setWeOweReservation: "SetWeOweReservationPayload",
      fulfillWeOwe: "FulfillWeOwePayload",
    };
    for (const [field, input] of Object.entries(roots)) {
      const entry = rootFieldByName("Mutation", field);
      expect(entry, `Mutation.${field} is missing`).toBeDefined();
      expect(entry!.text).toMatch(new RegExp(`${field}\\(\\s*input:\\s*${input}!\\s*\\)`));
      expect(returnTypeName(entry!.text)).toBe(answers[field]);
      expect(entry!.directives, `${field} must be directive-free (Cognito-only)`).toEqual([]);
    }
  });

  test("the fulfillment's inventory position is nullable, the reservation's is not", () => {
    const fulfillment = fieldsOf(definition("FulfillWeOwePayload"));
    expect(fulfillment.find((f) => f.name === "inventoryPosition")!.text).toMatch(/inventoryPosition\s*:\s*InventoryPosition(?!!)/);
    const reservation = fieldsOf(definition("SetWeOweReservationPayload"));
    expect(reservation.find((f) => f.name === "inventoryPosition")!.text).toMatch(/inventoryPosition\s*:\s*InventoryPosition!/);
    const detail = fieldsOf(definition("WeOweObligationDetail"));
    expect(detail.find((f) => f.name === "fulfillments")!.text).toMatch(/fulfillments\s*:\s*\[WeOweFulfillment!\]!/);
    expect(detail.find((f) => f.name === "obligation")!.text).toMatch(/obligation\s*:\s*WeOweObligation!/);
  });

  test("the obligation carries no due date, assignee, or aging — the Unit prioritizes by looking at the list", () => {
    const names = fieldNameSet(definition("WeOweObligation"));
    for (const forbidden of ["dueDate", "aging", "assignee", "assigneeId", "assignedTo"]) {
      expect(names.has(forbidden), `WeOweObligation.${forbidden} would be a report the spec forbids`).toBe(false);
    }
  });

  test("AUTH: no We Owe type, input, enum, or root field carries an auth directive", () => {
    for (const name of [...Object.keys(SS53_TYPE_FIELDS), ...Object.keys(SS53_INPUT_FIELDS), ...Object.keys(SS53_ENUMS)]) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
    for (const name of ["weOweObligation", "weOweObligations", "setWeOweReservation", "fulfillWeOwe"]) {
      const entry = rootFieldByName(name.startsWith("we") ? "Query" : "Mutation", name);
      expect(entry!.directives, `${name} must be directive-free`).toEqual([]);
    }
  });
});

describe("Show & Sell Wave 5.5 raw sale SDL (schema.graphql)", () => {
  test("the connection carries items and pageInfo, the list takes showAndSellId, status and page", () => {
    expect(definition("ShowAndSellSaleConnection").kind, "ShowAndSellSaleConnection must be an object type").toBe("type");
    expect([...fieldNameSet(definition("ShowAndSellSaleConnection"))]).toEqual(["items", "pageInfo"]);
    const items = fieldsOf(definition("ShowAndSellSaleConnection")).find((f) => f.name === "items")!;
    expect(items.text).toMatch(/items\s*:\s*\[ShowAndSellSale!\]!/);
    expect(fieldsOf(definition("ShowAndSellSaleConnection")).find((f) => f.name === "pageInfo")!.text).toMatch(
      /pageInfo\s*:\s*PageInfo!/,
    );

    const list = rootFieldByName("Query", "showAndSellSales");
    expect(list, "Query.showAndSellSales is missing").toBeDefined();
    expect(list!.text).toMatch(/showAndSellId\s*:\s*ID!/);
    expect(list!.text).toMatch(/status\s*:\s*SaleStatus(?!\s*!)/);
    expect(list!.text).toMatch(/page\s*:\s*PageInput/);
    expect(returnTypeName(list!.text)).toBe("ShowAndSellSaleConnection");
    expect(list!.text).toMatch(/\):\s*ShowAndSellSaleConnection!/);
    expect(list!.directives, "showAndSellSales must be directive-free (Cognito-only)").toEqual([]);
  });

  test("the raw sale read carries no totals, no participant projection and no artifact", () => {
    const names = fieldNameSet(definition("ShowAndSellSaleConnection"));
    for (const forbidden of ["totalCents", "totalExpectedCashCents", "summary", "report", "fileUrl", "downloadUrl", "url"]) {
      expect(names.has(forbidden), `ShowAndSellSaleConnection.${forbidden} would be a derived total or an artifact`).toBe(false);
    }
    const items = fieldsOf(definition("ShowAndSellSaleConnection")).find((f) => f.name === "items")!;
    expect(items.text).toContain("ShowAndSellSale");
    expect("showAndSellSales").not.toMatch(/Sheet|Report/);
  });

  test("AUTH: ShowAndSellSaleConnection carries no auth directive", () => {
    expect(definition("ShowAndSellSaleConnection").directives, "must carry no auth directive").toEqual([]);
  });
});

describe("Show & Sell Wave 6.1 finalization preview SDL (schema.graphql)", () => {
  const SS61_TYPES = [
    "FinalizationPreview",
    "FinalizationBaseAllocation",
    "FinalizationReturnPreviewLine",
    "FinalizationCashPreview",
    "ValidationIssue",
  ];

  test("the preview query takes only showAndSellId and returns FinalizationPreview non-null", () => {
    const preview = rootFieldByName("Query", "showAndSellFinalizationPreview");
    expect(preview, "Query.showAndSellFinalizationPreview is missing").toBeDefined();
    expect(preview!.text).toMatch(/showAndSellId\s*:\s*ID!/);
    expect(returnTypeName(preview!.text)).toBe("FinalizationPreview");
    expect(preview!.text).toMatch(/\):\s*FinalizationPreview!/);
    expect(preview!.directives, "showAndSellFinalizationPreview must be directive-free (Cognito-only)").toEqual([]);
    expect(preview!.text, "the preview addresses exactly one event — no page, no filter").not.toMatch(/\bpage\s*:/);
    expect(preview!.text).not.toMatch(/\bstatus\s*:/);
  });

  test("the preview answers pool, shares, residue, returns, cash, issues and version", () => {
    expect(definition("FinalizationPreview").kind, "FinalizationPreview must be an object type").toBe("type");
    expect([...fieldNameSet(definition("FinalizationPreview"))]).toEqual([
      "wholePoolCents",
      "baseAllocations",
      "unassignedCents",
      "returnLines",
      "cashPreview",
      "issues",
      "eventVersion",
    ]);
    const preview = fieldsOf(definition("FinalizationPreview"));
    expect(preview.find((f) => f.name === "wholePoolCents")!.text).toMatch(/wholePoolCents\s*:\s*Int!/);
    expect(preview.find((f) => f.name === "unassignedCents")!.text).toMatch(/unassignedCents\s*:\s*Int!/);
    expect(preview.find((f) => f.name === "eventVersion")!.text).toMatch(/eventVersion\s*:\s*Int!/);
    expect(preview.find((f) => f.name === "baseAllocations")!.text).toMatch(/baseAllocations\s*:\s*\[FinalizationBaseAllocation!\]!/);
    expect(preview.find((f) => f.name === "returnLines")!.text).toMatch(/returnLines\s*:\s*\[FinalizationReturnPreviewLine!\]!/);
    expect(preview.find((f) => f.name === "cashPreview")!.text).toMatch(/cashPreview\s*:\s*FinalizationCashPreview!/);
    expect(preview.find((f) => f.name === "issues")!.text).toMatch(/issues\s*:\s*\[ValidationIssue!\]!/);
  });

  test("a base allocation carries minutes, base, draft rounding and their sum — never an approved flag", () => {
    expect([...fieldNameSet(definition("FinalizationBaseAllocation"))]).toEqual([
      "profileId",
      "campaignId",
      "actualMinutes",
      "baseAmountCents",
      "roundingCreditCents",
      "amountCents",
    ]);
    for (const numeric of ["actualMinutes", "baseAmountCents", "roundingCreditCents", "amountCents"]) {
      expect(fieldsOf(definition("FinalizationBaseAllocation")).find((f) => f.name === numeric)!.text).toMatch(
        new RegExp(`${numeric}:\\s*Int!`),
      );
    }
  });

  test("a return line is the allocated/sold/expected triple; cash preview is the snapshot total alone", () => {
    expect([...fieldNameSet(definition("FinalizationReturnPreviewLine"))]).toEqual([
      "productId",
      "allocatedQty",
      "soldQty",
      "expectedQty",
    ]);
    expect([...fieldNameSet(definition("FinalizationCashPreview"))]).toEqual(["calculatedExpectedCents"]);
    expect(fieldsOf(definition("FinalizationCashPreview"))[0].text).toMatch(/calculatedExpectedCents\s*:\s*Int!/);
  });

  test("a ValidationIssue names code, field and message, and optionally one product or participant", () => {
    expect([...fieldNameSet(definition("ValidationIssue"))]).toEqual(["code", "field", "message", "productId", "profileId"]);
    const issue = fieldsOf(definition("ValidationIssue"));
    for (const required of ["code", "field", "message"]) {
      expect(issue.find((f) => f.name === required)!.text).toMatch(new RegExp(`${required}:\\s*String!`));
    }
    expect(issue.find((f) => f.name === "productId")!.text).toMatch(/productId\s*:\s*ID(?!\s*!)/);
    expect(issue.find((f) => f.name === "profileId")!.text).toMatch(/profileId\s*:\s*ID(?!\s*!)/);
  });

  test("the preview stores nothing: no finalization id, no approval flag, no artifact, no draft map", () => {
    for (const name of SS61_TYPES) {
      const names = fieldNameSet(definition(name));
      for (const forbidden of [
        "finalizationId",
        "approvedAt",
        "approved",
        "finalizedAt",
        "fileUrl",
        "downloadUrl",
        "url",
        "roundingDraftByProfileId",
      ]) {
        expect(names.has(forbidden), `${name}.${forbidden} would put an approved answer or a stored draft on the preview`).toBe(false);
      }
    }
  });

  test("AUTH: no preview type carries an auth directive", () => {
    for (const name of SS61_TYPES) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
  });
});

describe("Show & Sell Wave 6.1 rounding draft SDL (schema.graphql)", () => {
  test("the mutation takes one complete draft and answers the whole preview", () => {
    const mutation = rootFieldByName("Mutation", "updateShowAndSellRoundingDraft");
    expect(mutation, "Mutation.updateShowAndSellRoundingDraft is missing").toBeDefined();
    expect(mutation!.text).toMatch(/input\s*:\s*UpdateShowAndSellRoundingDraftInput!/);
    expect(returnTypeName(mutation!.text)).toBe("FinalizationPreview");
    expect(mutation!.text).toMatch(/\):\s*FinalizationPreview!/, "the draft answers the fresh preview, never a receipt");
    expect(mutation!.directives, "updateShowAndSellRoundingDraft must be directive-free (Cognito-only)").toEqual([]);

    expect([...fieldNameSet(definition("UpdateShowAndSellRoundingDraftInput"))]).toEqual([
      "showAndSellId",
      "assignments",
      "version",
      "idempotency",
    ]);
    const input = fieldsOf(definition("UpdateShowAndSellRoundingDraftInput"));
    expect(input.find((f) => f.name === "assignments")!.text).toMatch(/assignments\s*:\s*\[RoundingDraftAssignmentInput!\]!/);
    expect(input.find((f) => f.name === "version")!.text).toMatch(/version\s*:\s*VersionedInput!/);
    expect(input.find((f) => f.name === "idempotency")!.text).toMatch(/idempotency\s*:\s*IdempotencyInput!/);

    expect([...fieldNameSet(definition("RoundingDraftAssignmentInput"))]).toEqual(["profileId", "cents"]);
    expect(fieldsOf(definition("RoundingDraftAssignmentInput")).find((f) => f.name === "cents")!.text).toMatch(
      /cents\s*:\s*Int!/,
    );
  });

  test("the draft input carries no approved-credit shape and no directive", () => {
    for (const name of ["UpdateShowAndSellRoundingDraftInput", "RoundingDraftAssignmentInput"]) {
      expect(definition(name).kind, `${name} must be an input type`).toBe("input");
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
      const names = fieldNameSet(definition(name));
      for (const forbidden of ["finalizationId", "approved", "expectedVersion", "unassignedCents", "splitMethod"]) {
        expect(names.has(forbidden), `${name}.${forbidden} would move ceiling or approval into the caller's hands`).toBe(false);
      }
    }
  });
});

describe("Show & Sell Wave 6.1 finalization history SDL (schema.graphql)", () => {
  test("the six reads exist with the right arguments and return shapes", () => {
    const list = rootFieldByName("Query", "showAndSellFinalizations");
    expect(list, "Query.showAndSellFinalizations is missing").toBeDefined();
    expect(list!.text).toMatch(/showAndSellId\s*:\s*ID!/);
    expect(list!.text).toMatch(/page\s*:\s*PageInput/);
    expect(list!.text).toMatch(/\):\s*ShowAndSellFinalizationSummaryConnection!/);

    const detail = rootFieldByName("Query", "showAndSellFinalization");
    expect(detail, "Query.showAndSellFinalization is missing").toBeDefined();
    expect(detail!.text).toMatch(/finalizationId\s*:\s*ID!/);
    expect(returnTypeName(detail!.text)).toBe("ShowAndSellFinalization");
    expect(detail!.text).toMatch(/\):\s*ShowAndSellFinalization(?!!)/, "an absent version answers null, not an error");

    for (const [field, connection] of [
      ["showAndSellFinalizationSaleSnapshots", "FinalizationSaleSnapshotConnection"],
      ["showAndSellFinalizationWorkSnapshots", "FinalizationWorkSnapshotConnection"],
      ["showAndSellFinalizationReturnLines", "ReturnReconciliationLineConnection"],
      ["showAndSellFinalizationCredits", "ScoutSalesAllocationConnection"],
    ] as const) {
      const read = rootFieldByName("Query", field);
      expect(read, `Query.${field} is missing`).toBeDefined();
      expect(read!.text).toMatch(/showAndSellId\s*:\s*ID!/);
      expect(read!.text).toMatch(/finalizationId\s*:\s*ID!/);
      expect(read!.text).toMatch(/page\s*:\s*PageInput/);
      expect(read!.text).toMatch(new RegExp(`\\):\\s*${connection}!`));
      expect(read!.directives, `${field} must be directive-free (Cognito-only)`).toEqual([]);
    }
    expect(list!.directives).toEqual([]);
    expect(detail!.directives).toEqual([]);
  });

  test("each connection carries exactly items and pageInfo", () => {
    for (const [connection, element] of [
      ["ShowAndSellFinalizationSummaryConnection", "ShowAndSellFinalizationSummary"],
      ["FinalizationSaleSnapshotConnection", "FinalizationSaleSnapshot"],
      ["FinalizationWorkSnapshotConnection", "FinalizationWorkSnapshot"],
      ["ReturnReconciliationLineConnection", "ReturnReconciliationLine"],
      ["ScoutSalesAllocationConnection", "ScoutSalesAllocation"],
    ] as const) {
      expect([...fieldNameSet(definition(connection))]).toEqual(["items", "pageInfo"]);
      const items = fieldsOf(definition(connection)).find((f) => f.name === "items")!;
      expect(items.text, `${connection}.items element`).toContain(`[${element}!]!`);
    }
  });

  test("the version record, summary, and child rows carry their declared fields and nothing else", () => {
    expect([...fieldNameSet(definition("ShowAndSellFinalizationSummary"))]).toEqual([
      "finalizationId",
      "versionNumber",
      "status",
      "approvedAt",
      "previousFinalizationId",
    ]);
    expect([...fieldNameSet(definition("ShowAndSellFinalization"))]).toEqual([
      "finalizationId",
      "showAndSellId",
      "unitCampaignId",
      "versionNumber",
      "status",
      "wholePoolCents",
      "splitMethod",
      "cash",
      "previousFinalizationId",
      "approvedByAccountId",
      "approvedAt",
      "suspendedByAccountId",
      "suspendedAt",
      "suspensionReason",
      "sourceEventVersion",
    ]);
    expect([...fieldNameSet(definition("ShowAndSellCashReconciliation"))]).toEqual([
      "calculatedExpectedCents",
      "manualAdjustmentCents",
      "manualAdjustmentReason",
      "adjustedExpectedCents",
      "actualCashCents",
      "discrepancyCents",
      "discrepancyExplanation",
    ]);
    expect([...fieldNameSet(definition("FinalizationSaleSnapshot"))]).toEqual([
      "finalizationId",
      "saleId",
      "saleAt",
      "enteredByAccountId",
      "buyerName",
      "buyerPhone",
      "buyerEmail",
      "lineItems",
      "totalCents",
      "paymentMethodSnapshot",
      "revision",
    ]);
    expect([...fieldNameSet(definition("FinalizationWorkSnapshot"))]).toEqual([
      "finalizationId",
      "slotId",
      "profileId",
      "campaignId",
      "actualMinutes",
      "sourceSignupVersion",
    ]);
    expect([...fieldNameSet(definition("ReturnReconciliationLine"))]).toEqual([
      "finalizationId",
      "productId",
      "allocatedQty",
      "expectedQty",
      "actualQty",
      "varianceQty",
      "netStockEffectQty",
      "reconciliationMovementId",
      "reason",
    ]);
    expect([...fieldNameSet(definition("ScoutSalesAllocation"))]).toEqual([
      "allocationId",
      "finalizationId",
      "versionNumber",
      "showAndSellId",
      "unitCampaignId",
      "campaignId",
      "profileId",
      "actualMinutes",
      "baseAmountCents",
      "roundingCreditCents",
      "amountCents",
      "status",
      "createdAt",
      "updatedAt",
    ]);
  });

  test("account ids and timestamps use the scalars every other Show & Sell type uses", () => {
    const scalar = (type: string, field: string) => {
      const found = fieldsOf(definition(type)).find((f) => f.name === field);
      expect(found, `${type}.${field} is missing`).toBeDefined();
      return found!.text;
    };
    expect(scalar("FinalizationSaleSnapshot", "enteredByAccountId")).toMatch(/enteredByAccountId\s*:\s*ID!/);
    expect(scalar("FinalizationSaleSnapshot", "saleAt")).toMatch(/saleAt\s*:\s*AWSDateTime!/);
    expect(scalar("ShowAndSellFinalization", "approvedByAccountId")).toMatch(/approvedByAccountId\s*:\s*ID!/);
    expect(scalar("ShowAndSellFinalization", "approvedAt")).toMatch(/approvedAt\s*:\s*AWSDateTime!/);
    expect(scalar("ShowAndSellFinalization", "suspendedByAccountId")).toMatch(/suspendedByAccountId\s*:\s*ID(?!!)/);
    expect(scalar("ShowAndSellFinalization", "suspendedAt")).toMatch(/suspendedAt\s*:\s*AWSDateTime(?!!)/);
    expect(scalar("ShowAndSellFinalizationSummary", "approvedAt")).toMatch(/approvedAt\s*:\s*AWSDateTime!/);
    expect(scalar("ScoutSalesAllocation", "createdAt")).toMatch(/createdAt\s*:\s*AWSDateTime!/);
    expect(scalar("ScoutSalesAllocation", "updatedAt")).toMatch(/updatedAt\s*:\s*AWSDateTime!/);
  });

  test("history is data, never an artifact, and no type carries an auth directive", () => {
    for (const name of [
      "ShowAndSellFinalization",
      "ShowAndSellFinalizationSummary",
      "FinalizationSaleSnapshot",
      "FinalizationWorkSnapshot",
      "ReturnReconciliationLine",
      "ScoutSalesAllocation",
      "ShowAndSellCashReconciliation",
    ]) {
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
      const names = fieldNameSet(definition(name));
      for (const forbidden of ["fileUrl", "downloadUrl", "url", "report", "sheet"]) {
        expect(names.has(forbidden), `${name}.${forbidden} would be a server-generated artifact`).toBe(false);
      }
    }
  });
});

describe("Show & Sell Wave 6.4 credit projection SDL (schema.graphql)", () => {
  test("the three scoped reads exist with their arguments and return shapes", () => {
    const admin = rootFieldByName("Query", "unitCampaignCreditAllocations");
    expect(admin, "Query.unitCampaignCreditAllocations is missing").toBeDefined();
    expect(admin!.text).toMatch(/unitCampaignId\s*:\s*ID!/);
    for (const filter of ["campaignId", "profileId", "status", "showAndSellId"]) {
      const pattern = filter === "status"
        ? /status\s*:\s*AllocationCreditStatus(?!\s*!)/
        : new RegExp(`${filter}\\s*:\\s*ID?\\b`);
      expect(admin!.text, `the ${filter} filter is part of the contract`).toMatch(pattern);
    }
    expect(admin!.text).toMatch(/page\s*:\s*PageInput/);
    expect(returnTypeName(admin!.text)).toBe("ScoutSalesAllocationConnection");

    const credit = rootFieldByName("Query", "scoutCampaignCreditAllocations");
    expect(credit, "Query.scoutCampaignCreditAllocations is missing").toBeDefined();
    expect(credit!.text).toMatch(/campaignId\s*:\s*ID!/);
    expect(credit!.text).toMatch(/unitCampaignId\s*:\s*ID(?!!)/, "the Unit Campaign scope is optional");
    expect(credit!.text).toMatch(/creditState\s*:\s*ParticipantCreditState(?!\s*!)/);
    expect(credit!.text).toMatch(/\):\s*ParticipantSalesCreditConnection!/);

    const pending = rootFieldByName("Query", "scoutCampaignPendingAllocations");
    expect(pending, "Query.scoutCampaignPendingAllocations is missing").toBeDefined();
    expect(pending!.text).toMatch(/campaignId\s*:\s*ID!/);
    expect(pending!.text).toMatch(/\):\s*ParticipantPendingAllocationConnection!/);

    for (const read of [admin, credit, pending]) {
      expect(read!.directives, `${read!.name} must be directive-free (Cognito-only)`).toEqual([]);
    }
  });

  test("the two new connections carry exactly items and pageInfo", () => {
    for (const [connection, element] of [
      ["ParticipantSalesCreditConnection", "ParticipantSalesCredit"],
      ["ParticipantPendingAllocationConnection", "ParticipantPendingAllocation"],
    ] as const) {
      expect([...fieldNameSet(definition(connection))]).toEqual(["items", "pageInfo"]);
      const items = fieldsOf(definition(connection)).find((f) => f.name === "items")!;
      expect(items.text, `${connection}.items element`).toContain(`[${element}!]!`);
      expect(definition(connection).directives).toEqual([]);
    }
  });

  test("the participant credit and pending types carry exactly the contract fields", () => {
    expect([...fieldNameSet(definition("ParticipantSalesCredit"))]).toEqual([
      "showAndSellId",
      "unitCampaignId",
      "campaignId",
      "profileId",
      "actualMinutes",
      "amountCents",
      "creditState",
      "eventVersion",
      "updatedAt",
    ]);
    expect([...fieldNameSet(definition("ParticipantPendingAllocation"))]).toEqual([
      "showAndSellId",
      "unitCampaignId",
      "campaignId",
      "profileId",
      "pendingAmountCents",
      "eventVersion",
      "computedAt",
    ]);
    expect(fieldsOf(definition("ParticipantPendingAllocation")).find((f) => f.name === "computedAt")!.text).toMatch(
      /computedAt\s*:\s*AWSDateTime!/,
    );
  });

  test("the participant surfaces carry no administrative fact, under any spelling", () => {
    for (const name of ["ParticipantSalesCredit", "ParticipantPendingAllocation"]) {
      const names = fieldNameSet(definition(name));
      for (const forbidden of [
        "finalizationId",
        "allocationId",
        "versionNumber",
        "approvedByAccountId",
        "suspendedByAccountId",
        "suspensionReason",
        "enteredByAccountId",
        "createdAt",
        "baseAmountCents",
        "roundingCreditCents",
        "cash",
        "actualCashCents",
        "calculatedExpectedCents",
        "discrepancyCents",
        "wholePoolCents",
        "unassignedCents",
        "returnLines",
        "buyerName",
        "buyerPhone",
        "buyerEmail",
        "issues",
      ]) {
        expect(names.has(forbidden), `${name}.${forbidden} is an administrative field on a participant type`).toBe(false);
      }
      expect(definition(name).directives, `${name} must carry no auth directive`).toEqual([]);
    }
  });

  test("the admin credit read answers the admin type, so pending never shares its surface", () => {
    expect(returnTypeName(rootFieldByName("Query", "unitCampaignCreditAllocations")!.text)).toBe(
      "ScoutSalesAllocationConnection",
    );
    const names = fieldNameSet(definition("ScoutSalesAllocation"));
    for (const required of ["finalizationId", "baseAmountCents", "roundingCreditCents", "actualMinutes", "status"]) {
      expect(names.has(required), `the admin row must carry ${required}`).toBe(true);
    }
  });
});

describe("Show & Sell Wave 7.1 raw Order-line reporting SDL (schema.graphql)", () => {
  test("the two raw Order-line reads exist with their arguments and return shapes", () => {
    const admin = rootFieldByName("Query", "unitCampaignOrderLines");
    expect(admin, "Query.unitCampaignOrderLines is missing (§2.5.1)").toBeDefined();
    expect(admin!.text).toMatch(/unitCampaignId\s*:\s*ID!/);
    for (const filter of ["campaignId", "profileId", "productId"]) {
      expect(admin!.text, `the ${filter} filter is part of the contract`).toMatch(new RegExp(`${filter}\\s*:\\s*ID(?!!)`));
    }
    expect(admin!.text).toMatch(/fulfilled\s*:\s*Boolean/);
    expect(admin!.text).toMatch(/dateRange\s*:\s*DateRangeFilter/);
    expect(admin!.text).toMatch(/page\s*:\s*PageInput/);
    expect(returnTypeName(admin!.text)).toBe("AdminOrderLineFactConnection");

    const participant = rootFieldByName("Query", "scoutCampaignOrderLines");
    expect(participant, "Query.scoutCampaignOrderLines is missing (§2.5.2)").toBeDefined();
    expect(participant!.text).toMatch(/campaignId\s*:\s*ID!/);
    expect(participant!.text).toMatch(/unitCampaignId\s*:\s*ID(?!!)/, "the Unit Campaign scope is optional");
    expect(participant!.text).toMatch(/fulfilled\s*:\s*Boolean/);
    expect(returnTypeName(participant!.text)).toBe("ParticipantOrderLineFactConnection");

    for (const read of [admin, participant]) {
      expect(read!.directives, `${read!.name} must be directive-free (Cognito-only)`).toEqual([]);
    }
  });

  test("the two new connections carry exactly items and pageInfo", () => {
    for (const [connection, element] of [
      ["AdminOrderLineFactConnection", "AdminOrderLineFact"],
      ["ParticipantOrderLineFactConnection", "ParticipantOrderLineFact"],
    ] as const) {
      expect([...fieldNameSet(definition(connection))]).toEqual(["items", "pageInfo"]);
      const items = fieldsOf(definition(connection)).find((f) => f.name === "items")!;
      expect(items.text, `${connection}.items element`).toContain(`[${element}!]!`);
      expect(definition(connection).directives).toEqual([]);
    }
  });

  test("the administrative line fact carries the Order Details contract in whole cents", () => {
    const names = fieldNameSet(definition("AdminOrderLineFact"));
    for (const required of [
      "orderId",
      "campaignId",
      "profileId",
      "unitId",
      "unitCampaignId",
      "customerName",
      "customerPhone",
      "customerAddress",
      "productId",
      "productName",
      "lineItemId",
      "quantity",
      "fulfilledQuantity",
      "pricePerUnitCents",
      "subtotalCents",
      "orderTotalCents",
      "paymentMethod",
      "orderDate",
      "fulfillmentVersion",
    ]) {
      expect(names.has(required), `the admin line fact must carry ${required}`).toBe(true);
    }
    for (const field of fieldsOf(definition("AdminOrderLineFact"))) {
      if (field.name.endsWith("Cents")) {
        expect(field.text, `${field.name} is integer cents`).toMatch(/:\s*Int!/);
      }
    }
    expect(definition("AdminOrderLineFact").directives).toEqual([]);
  });

  test("the participant line fact answers its own sale and nothing of the buyer or the audit", () => {
    const admin = fieldNameSet(definition("AdminOrderLineFact"));
    const participant = fieldNameSet(definition("ParticipantOrderLineFact"));
    for (const required of [
      "orderId",
      "campaignId",
      "profileId",
      "productId",
      "productName",
      "quantity",
      "fulfilledQuantity",
      "pricePerUnitCents",
      "subtotalCents",
      "orderTotalCents",
      "orderDate",
    ]) {
      expect(participant.has(required), `the participant line fact must carry ${required}`).toBe(true);
    }
    for (const buyerField of ["customerName", "customerPhone", "customerAddress", "paymentMethod"]) {
      expect(admin.has(buyerField), `the admin type is the one that carries ${buyerField}`).toBe(true);
      expect(participant.has(buyerField), `ParticipantOrderLineFact.${buyerField} is buyer data`).toBe(false);
    }
    for (const forbidden of ["notes", "status", "confirmedBy", "confirmedAt", "actorAccountId", "finalizationId"]) {
      expect(participant.has(forbidden), `ParticipantOrderLineFact.${forbidden} is audit data`).toBe(false);
    }
    expect(definition("ParticipantOrderLineFact").directives).toEqual([]);
  });

  test("neither reporting read answers a report type — the totals stay in the browser", () => {
    for (const field of ["unitCampaignOrderLines", "scoutCampaignOrderLines"]) {
      const returned = returnTypeName(rootFieldByName("Query", field)!.text);
      expect(returned, `${field} returns a fact connection`).toMatch(/OrderLineFactConnection$/);
    }
    for (const type of ["AdminOrderLineFact", "ParticipantOrderLineFact"]) {
      for (const field of fieldsOf(definition(type))) {
        expect(field.name, `${type} carries no per-seller or per-campaign aggregate`).not.toMatch(/seller|campaignTotal|scoutTotal|summary/i);
      }
    }
  });
});

describe("Show & Sell enum typing and contract boundaries (WORK-785)", () => {
  test("every cited Show & Sell enum exists with its data-model values", () => {
    const expectedEnums: Record<string, string[]> = {
      SaleStatus: ["ACTIVE", "VOIDED"],
      FinalizationStatus: ["APPROVED", "SUSPENDED", "SUPERSEDED"],
      AllocationCreditStatus: ["APPROVED", "SUSPENDED", "SUPERSEDED"],
      ParticipantCreditState: ["APPROVED", "SUSPENDED"],
    };
    for (const [name, values] of Object.entries(expectedEnums)) {
      const def = definition(name);
      expect(def.kind, `${name} must be an enum`).toBe("enum");
      const found = def.body.split("\n").map((l) => l.trim()).filter((l) => /^[A-Z][A-Z0-9_]*$/.test(l));
      expect(found, `${name} values`).toEqual(values);
    }
  });

  test("cited Show & Sell output fields use enums while AdminUser.status stays String!", () => {
    const fieldTypes: Array<[string, string, string]> = [
      ["ShowAndSellFinalization", "splitMethod", "SplitMethod!"],
      ["ShowAndSellFinalization", "status", "FinalizationStatus!"],
      ["ShowAndSellFinalizationSummary", "status", "FinalizationStatus!"],
      ["ShowAndSellSale", "status", "SaleStatus!"],
      ["ShowAndSellSaleRevision", "status", "SaleStatus!"],
      ["ScoutSalesAllocation", "status", "AllocationCreditStatus!"],
      ["ParticipantSalesCredit", "creditState", "ParticipantCreditState!"],
      ["AdminUser", "status", "String!"],
    ];
    for (const [typeName, fieldName, expectedType] of fieldTypes) {
      const field = fieldsOf(definition(typeName)).find((f) => f.name === fieldName);
      expect(field, `${typeName}.${fieldName} is missing`).toBeDefined();
      expect(field!.text, `${typeName}.${fieldName}`).toMatch(
        new RegExp(`\\b${fieldName}\\s*:\\s*${expectedType.replace("!", "\\!")}(?!\\w)`),
      );
    }
  });

  test("legacy CreateCampaignInput and CreateOrderInput keep optional flat idempotencyKey", () => {
    for (const inputName of ["CreateCampaignInput", "CreateOrderInput"]) {
      const field = fieldsOf(definition(inputName)).find((f) => f.name === "idempotencyKey");
      expect(field, `${inputName}.idempotencyKey is missing`).toBeDefined();
      expect(field!.text, `${inputName}.idempotencyKey`).toMatch(/idempotencyKey\s*:\s*String(?!\s*!)/);
    }
  });
});
