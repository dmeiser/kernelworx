import { describe, test, expect } from "vitest";
import { readFileSync, readdirSync } from "fs";
import { join, relative } from "path";
import { fileURLToPath } from "url";
import {
  loadCodeOnlySchema,
  loadSchema,
  codeOnly,
  parseDefinitions,
  parseFields,
  returnTypeName,
  rootFields,
  rootFieldsByName,
  urlFields,
  API_KEY,
  type Definition,
  type Field,
} from "./show_and_sell_schema";

const __dirname = fileURLToPath(new URL(".", import.meta.url));
const REPO_ROOT = join(__dirname, "..", "..");
const APPSYNC_MODULE_DIR = join(REPO_ROOT, "tofu", "application", "modules", "appsync");
const SRC_DIR = join(REPO_ROOT, "src");
const FRONTEND_SRC_DIR = join(REPO_ROOT, "frontend", "src");

const SCHEMA = loadCodeOnlySchema();
const RAW_SCHEMA = loadSchema();
const DEFINITIONS: Definition[] = parseDefinitions(SCHEMA);
const BY_NAME = new Map(DEFINITIONS.map((d) => [d.name, d]));

function* walkFiles(dir: string, extensions: string[]): Generator<string> {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      yield* walkFiles(full, extensions);
    } else if (extensions.some((ext) => entry.name.endsWith(ext))) {
      yield full;
    }
  }
}

function rootFieldByName(rootName: "Query" | "Mutation", name: string): Field | undefined {
  return rootFieldsByName(SCHEMA, rootName).find((f) => f.name === name);
}

function definition(name: string): Definition {
  const found = BY_NAME.get(name);
  expect(found, `schema.graphql must define ${name}`).toBeDefined();
  return found as Definition;
}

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
  "inventoryPositions",
  "inventoryMovements",
  "scoutCustodyBalances",
  "myScoutCustody",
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
  "recordInventoryReceipt",
  "adjustInventory",
  "adjustCouncilOnOrder",
];

const PROFILE_QUERY_FIELDS: string[] = [
  "getProfile",
  "listMyProfiles",
  "listSharesByProfile",
  "listInvitesByProfile",
  "paymentMethodsForProfile",
];

const PROFILE_MUTATION_FIELDS: string[] = [
  "createSellerProfile",
  "updateSellerProfile",
  "deleteSellerProfile",
  "createProfileInvite",
  "deleteProfileInvite",
  "redeemProfileInvite",
  "shareProfileDirect",
  "revokeShare",
  "transferProfileOwnership",
];

const ALL_WATCHED_FIELDS: string[] = [
  ...SS_QUERY_FIELDS,
  ...SS_MUTATION_FIELDS,
  ...PROFILE_QUERY_FIELDS,
  ...PROFILE_MUTATION_FIELDS,
];

const ADMIN_FIELDS = new Set([
  "joinCode",
  "inviteCode",
  "metadataKey",
  "adminCount",
  "isAdmin",
  "version",
  "expectedVersion",
  "expectedMembershipVersion",
  "expectedGuardVersion",
  "createdByAccountId",
  "updatedByAccountId",
  "joinedByAccountId",
  "removedByAccountId",
  "ownerAccountId",
  "adminAccountId",
  "createdAt",
  "updatedAt",
  "unitId",
  "unitCampaignId",
  "catalogId",
  "profileId",
  "campaignId",
  "accountId",
]);

export function participantTypes(source: string): string[] {
  const names: string[] = [];
  const marked = /((?:^[ \t]*#[^\n]*\n)+)(?:"""[\s\S]*?"""[ \t]*\n)?^type\s+(\w+)[^\n]*\{/gm;
  for (const match of source.matchAll(marked)) {
    if (match[1].includes("participant-safe")) {
      names.push(match[2]);
    }
  }
  return names;
}

const LEGACY_CLAIM_RE = /(claim|adopt|transfer|recover|restore|migrate|import|sync|promote|reassign|assign)/i;

const SS_TYPE_NAMES: string[] = DEFINITIONS.filter(
  (d) =>
    /^[A-Z]/.test(d.name) &&
    (d.name.startsWith("Unit") ||
      d.name === "CreateUnitPayload" ||
      d.name.startsWith("UnitCampaign") ||
      d.name.startsWith("CreateUnitInvite")),
).map((d) => d.name);

const LEGACY_API_KEY_SURFACE = new Set([
  "publicGetOrderOffer",
  "publicGetOrderReceipt",
  "publicCreateOrder",
  "PublicOrderOffer",
  "PublicProduct",
  "PublicPaymentMethod",
  "PublicLineItem",
  "PublicOrderReceipt",
  "PublicOrderReceiptLookup",
]);

export function apiKeyOffenders(source: string): string[] {
  const offenders: string[] = [];
  for (const field of rootFields(source)) {
    if (field.directives.includes(API_KEY) && !LEGACY_API_KEY_SURFACE.has(field.name)) {
      offenders.push(field.name);
    }
  }
  for (const def of parseDefinitions(source)) {
    if (def.directives.includes(API_KEY) && !LEGACY_API_KEY_SURFACE.has(def.name)) {
      offenders.push(def.name);
    }
  }
  for (const def of parseDefinitions(source)) {
    if (def.kind !== "type" || def.name === "Query" || def.name === "Mutation") {
      continue;
    }
    for (const field of parseFields(def.body)) {
      if (field.directives.includes(API_KEY)) {
        offenders.push(`${def.name}.${field.name}`);
      }
    }
  }
  return offenders;
}

export function adminFieldLeaks(source: string, participantTypes: string[]): string[] {
  const leaks: string[] = [];
  for (const def of parseDefinitions(source)) {
    if (!participantTypes.includes(def.name)) {
      continue;
    }
    for (const field of parseFields(def.body)) {
      if (ADMIN_FIELDS.has(field.name)) {
        leaks.push(`${def.name}.${field.name}`);
      }
    }
  }
  return leaks;
}

export function legacyAdminClaimMutations(
  source: string,
  allowedGrantReturners: string[],
  watchNames: string[],
): string[] {
  const allowed = new Set(allowedGrantReturners);
  const offenders: string[] = [];
  for (const def of parseDefinitions(source)) {
    if (def.kind !== "type" || def.name !== "Mutation") {
      continue;
    }
    for (const field of parseFields(def.body)) {
      if (!watchNames.includes(field.name)) {
        continue;
      }
      const ret = returnTypeName(field.text) ?? "";
      const returnsGrant = ret === "UnitAccessGrant" || ret === "CreateUnitPayload";
      if (LEGACY_CLAIM_RE.test(field.name) || (returnsGrant && !allowed.has(field.name))) {
        offenders.push(field.name);
      }
    }
  }
  return offenders;
}

describe("Show & Sell Stage 1 - tenant authorization (AUTH)", () => {
  test("every Unit and Profile operation has a Cognito-only auth path (present and directive-free)", () => {
    for (const name of SS_QUERY_FIELDS) {
      const field = rootFieldByName("Query", name);
      expect(field, `Query.${name} auth path is missing`).toBeDefined();
      expect(
        field!.directives,
        `${name} must be Cognito-only (directive-free); a directive would change who may call it`,
      ).toEqual([]);
    }
    for (const name of SS_MUTATION_FIELDS) {
      const field = rootFieldByName("Mutation", name);
      expect(field, `Mutation.${name} auth path is missing`).toBeDefined();
      expect(field!.directives, `${name} must be Cognito-only (directive-free)`).toEqual([]);
    }
    for (const name of PROFILE_QUERY_FIELDS) {
      const field = rootFieldByName("Query", name);
      expect(field, `Query.${name} auth path is missing`).toBeDefined();
      expect(field!.directives, `${name} must be Cognito-only (directive-free)`).toEqual([]);
    }
    for (const name of PROFILE_MUTATION_FIELDS) {
      const field = rootFieldByName("Mutation", name);
      expect(field, `Mutation.${name} auth path is missing`).toBeDefined();
      expect(field!.directives, `${name} must be Cognito-only (directive-free)`).toEqual([]);
    }
  });

  test("the only @aws_api_key surface anywhere is the legacy public-orders set", () => {
    expect(apiKeyOffenders(SCHEMA)).toEqual([]);
    for (const name of ALL_WATCHED_FIELDS) {
      const field = rootFieldByName("Query", name) ?? rootFieldByName("Mutation", name);
      expect(field, `${name} is missing`).toBeDefined();
      expect(field!.directives, `${name} must not be API-key reachable`).not.toContain(API_KEY);
    }
    for (const typeName of SS_TYPE_NAMES) {
      expect(definition(typeName).directives).not.toContain(API_KEY);
    }
  });

  test("any new @aws_api_key surface is rejected (failing fixture)", () => {
    const bad = [
      "type Query {",
      "  unit(id: ID!): Unit @aws_api_key",
      "}",
      "type Unit @aws_api_key {",
      "  unitId: ID!",
      "}",
    ].join("\n");
    expect(apiKeyOffenders(bad)).toEqual(["unit", "Unit"]);
  });

  test("a field-level @aws_api_key inside any non-root type is rejected, even inside a legacy Public* type", () => {
    const bad = [
      "type PublicOrderReceipt @aws_api_key {",
      "  orderId: ID!",
      "  joinCode: String @aws_api_key",
      "}",
      "type Unit {",
      "  unitId: ID!",
      "  secret: String @aws_api_key",
      "}",
    ].join("\n");
    expect(apiKeyOffenders(bad)).toEqual([
      "PublicOrderReceipt.joinCode",
      "Unit.secret",
    ]);
  });

  test("a participant-safe type never exposes administrative fields (and a leaking schema is rejected)", () => {
    const derived = participantTypes(RAW_SCHEMA);
    expect(derived).toEqual([
      "UnitCampaignJoinPreview",
      "ShowAndSellOpportunity",
      "ShowAndSellOpportunitySlot",
      "ParticipantSignup",
      "ParticipantCommitment",
    ]);
    for (const typeName of derived) {
      expect(BY_NAME.get(typeName), `participant type ${typeName} is missing`).toBeDefined();
    }
    expect(adminFieldLeaks(SCHEMA, derived)).toEqual([]);
    const bad = [
      "# participant-safe: bare join code callers see this preview",
      "type UnitJoinPreview {",
      "  unitDisplayName: String!",
      "  joinCode: String!",
      "  ownerAccountId: ID!",
      "}",
      "type UnitCampaign {",
      "  unitCampaignId: ID!",
      "  adminAccountId: ID!",
      "}",
    ].join("\n");
    const leaks = adminFieldLeaks(codeOnly(bad), participantTypes(bad));
    expect(leaks).toEqual(["UnitJoinPreview.joinCode", "UnitJoinPreview.ownerAccountId"]);
  });

  test("AC-45: admin is granted only by createUnit/redeemUnitInvite, never from legacy metadata", () => {
    const grantReturners = SS_MUTATION_FIELDS.filter((name) => {
      const ret = returnTypeName(rootFieldByName("Mutation", name)!.text);
      return ret === "UnitAccessGrant" || ret === "CreateUnitPayload";
    });
    expect([...grantReturners].sort()).toEqual(["createUnit", "redeemUnitInvite"].sort());

    expect(legacyAdminClaimMutations(SCHEMA, [...grantReturners], SS_MUTATION_FIELDS)).toEqual([]);

    const redeemInput = new Set(parseFields(definition("RedeemUnitInviteInput").body).map((f) => f.name));
    expect(redeemInput.has("inviteCode"), "redeemUnitInvite requires the invite credential").toBe(true);
    for (const meta of ["unitType", "unitNumber", "city", "state", "metadataKey", "unitId"]) {
      expect(redeemInput.has(meta), `redeemUnitInvite must not accept ${meta}`).toBe(false);
    }

    const createInput = new Set(parseFields(definition("CreateUnitInput").body).map((f) => f.name));
    expect(createInput.has("duplicateConfirmed"), "createUnit must gate on duplicateConfirmed").toBe(true);
  });

  test("a self-service legacy-metadata claim mutation is rejected (failing fixture)", () => {
    const bad = [
      "type Mutation {",
      "  claimUnitAdmin(input: LegacyMetadataKey!): UnitAccessGrant!",
      "}",
      "input LegacyMetadataKey {",
      "  metadataKey: String!",
      "}",
      "type UnitAccessGrant {",
      "  role: UnitRole!",
      "}",
    ].join("\n");
    const offenders = legacyAdminClaimMutations(bad, ["createUnit"], ["claimUnitAdmin"]);
    expect(offenders).toEqual(["claimUnitAdmin"]);
  });
});

const REPORT_BAD_ENDPOINTS = new Set([
  "showAndSellReport",
  "inventoryReport",
  "councilNeedsReport",
  "unitSellerReport",
  "weOweReport",
  "showAndSellSalesSheet",
  "showAndSellPaymentHelpSheet",
  "showAndSellSignupCalendar",
  "requestUnitReportExport",
  "ReportDownload",
]);

// Zero-legacy-allowlist policy (§8.3.3): getUnitReport, UnitReport, and
// CampaignReport are retired and must never be re-introduced.
const LEGACY_REPORT_NAMES = new Set<string>([]);

const ALLOWED_ARTIFACT_URL_FIELDS = new Set([
  "UnitPaymentMethodQrDownload.downloadUrl",
  "Query.unitPaymentMethodQrDownloadUrl",
]);

const ARTIFACT_URL_WORD = /download|report|export|artifact|file|attachment|ics|pdf|xlsx|workbook|sheet|document|calendar/i;

function isArtifactUrlField(name: string): boolean {
  return /url$/i.test(name) && ARTIFACT_URL_WORD.test(name);
}

const QR_GET_NAMES = new Set(["qrCodeUrl", "unitPaymentMethodQrDownloadUrl"]);

const CALENDAR_DATA_NAMES = new Set([
  "showAndSellSignupCalendarData",
  "CalendarInviteData",
  "GetSignupCalendarData",
]);

function isReportArtifact(name: string): boolean {
  if (LEGACY_REPORT_NAMES.has(name) || QR_GET_NAMES.has(name)) {
    return false;
  }
  if (REPORT_BAD_ENDPOINTS.has(name)) {
    return true;
  }
  if (CALENDAR_DATA_NAMES.has(name)) {
    return false;
  }
  const n = name.toLowerCase();
  return (
    n.includes("report") ||
    n.includes("export") ||
    n.includes("sheet") ||
    n.includes("document") ||
    n.includes("invoice") ||
    n.includes("calendar") ||
    n.includes("pdf") ||
    n.includes("workbook") ||
    n.endsWith("ics") ||
    /(?:^|[^a-z])ics(?:[^a-z]|$)/.test(n)
  );
}

function reportOffenders(source: string): string[] {
  const offenders: string[] = [];
  for (const def of parseDefinitions(source)) {
    if (isReportArtifact(def.name)) {
      offenders.push(def.name);
    }
    for (const field of parseFields(def.body)) {
      if (isReportArtifact(field.name)) {
        offenders.push(`${def.name}.${field.name}`);
      }
      if (isArtifactUrlField(field.name) && !ALLOWED_ARTIFACT_URL_FIELDS.has(`${def.name}.${field.name}`)) {
        offenders.push(`${def.name}.${field.name}`);
      }
    }
  }
  for (const entry of urlFields(source)) {
    offenders.push(`${entry.owner}.${entry.field.name}`);
  }
  return offenders;
}

export function wiredResolverFields(tfSource: string): string[] {
  return [...tfSource.matchAll(/\bfield\s*=\s*"(\w+)"/g)].map((match) => match[1]);
}

export function reportResolverWiring(tfSource: string): string[] {
  return wiredResolverFields(tfSource).filter((name) => isReportArtifact(name));
}

export function handlerWritesS3Object(pySource: string): boolean {
  return /\b(?:put_object|upload_fileobj|upload_file)\s*\(/.test(pySource);
}

export function graphQLOperations(tsSource: string): string[] {
  const names: string[] = [];
  for (const doc of tsSource.matchAll(/gql`([\s\S]*?)`/g)) {
    for (const op of doc[1].matchAll(/\b(?:query|mutation)\s+(\w+)/g)) {
      names.push(op[1]);
    }
  }
  return names;
}

export function reportFrontendOperations(tsSource: string): string[] {
  return graphQLOperations(tsSource).filter((name) => isReportArtifact(name));
}

const QR_OBJECT_STORE_PATHS = new Set(["src/utils/qr_objects.py"]);

function exemptQrWrite(pySource: string): string {
  const block = /^def publish_qr_attachment\b[^\n]*(?:\n(?:[ \t]+\S.*|[ \t]*))*/m.exec(pySource);
  return block === null ? '' : block[0];
}

function enclosingBlock(pySource: string, offset: number): string {
  const before = [...pySource.slice(0, offset).matchAll(/^(?:def|class) (\w+)/gm)];
  return before.length === 0 ? '<module>' : before[before.length - 1][1];
}

export function qrStoreWriteOffender(pySource: string): string[] {
  const rest = pySource.replace(exemptQrWrite(pySource), '');
  const offenders = new Set<string>();
  for (const match of rest.matchAll(/\b(?:put_object|upload_fileobj|upload_file)\s*\(/g)) {
    offenders.add(enclosingBlock(rest, match.index));
  }
  return [...offenders];
}

export function reportS3Output(tfSource: string): string[] {
  const offenders: string[] = [];
  for (const block of tfSource.matchAll(/resource\s+"aws_s3_object"\s+"(\w+)"([\s\S]*?)\n\}/g)) {
    if (isReportArtifact(block[1]) || /\/reports?\/|\.(?:pdf|ics|xlsx|csv)"/.test(block[2])) offenders.push(block[1]);
  }
  return offenders;
}

export function s3WriterOffender(relativePath: string, pySource: string): boolean {
  if (QR_OBJECT_STORE_PATHS.has(relativePath.replace(/\\/g, "/"))) {
    return qrStoreWriteOffender(pySource).length > 0;
  }
  return handlerWritesS3Object(pySource);
}

export function appSyncResolverFiles(dir: string): string[] {
  return readdirSync(dir)
    .filter((name) => name.startsWith("resolvers") && name.endsWith(".tf"))
    .sort();
}

const ARTIFACT_URL_LITERAL =
  /[`"']([^`"']*\/[^`"'?#\s]*\.(?:pdf|ics|xlsx|csv|html?)(?:[?#][^`"'\s]*)?)[`"']/gi;

export function frontendArtifactSurface(tsSource: string): string[] {
  const offenders: string[] = [];
  if (/from\s+["'](?:aws-sdk|@aws-sdk\/client-s3)["']/.test(tsSource)) offenders.push("s3-sdk");
  if (/\bReportDownload\b/.test(tsSource)) offenders.push("ReportDownload");
  for (const literal of tsSource.matchAll(ARTIFACT_URL_LITERAL)) {
    offenders.push(literal[1]);
  }
  return offenders;
}

describe("Show & Sell Stage 1 - browser-only reporting (WEB-MIG-04)", () => {
  test("the on-disk schema exposes no new report/document/ICS path", () => {
    expect(reportOffenders(SCHEMA), "a new server report/document/ICS path has appeared").toEqual([]);
  });

  test("the reporting seam is guarded across SDL, resolver wiring, Lambda handlers, and frontend callers", () => {
    const resolverFiles = appSyncResolverFiles(APPSYNC_MODULE_DIR);
    expect(resolverFiles, "the field-resolver file is inside the resolver scan").toContain("resolvers_fields.tf");
    const tfSources = resolverFiles.map((file) => readFileSync(join(APPSYNC_MODULE_DIR, file), "utf8"));
    for (const source of tfSources) {
      expect(reportResolverWiring(source), "a report-shaped AppSync resolver is wired").toEqual([]);
    }

    const handlerOffenders = [...walkFiles(SRC_DIR, [".py"])]
      .map((file) => relative(REPO_ROOT, file))
      .filter((file) => s3WriterOffender(file, readFileSync(join(REPO_ROOT, file), "utf8")));
    expect(handlerOffenders, "a Lambda writer writes a report artifact to S3").toEqual([]);

    const iacOffenders = [...walkFiles(join(REPO_ROOT, "tofu"), [".tf"])]
      .flatMap((file) => reportS3Output(readFileSync(file, "utf8")).map((name) => `${relative(REPO_ROOT, file)}:${name}`));
    expect(iacOffenders, "the IaC writes a report artifact to S3").toEqual([]);

    const frontendArtifactOffenders = [...walkFiles(FRONTEND_SRC_DIR, [".ts", ".tsx"])]
      .filter((file) => !file.endsWith(join("types", "graphql-generated.ts")))
      .flatMap((file) =>
        frontendArtifactSurface(readFileSync(file, "utf8")).map((name) => `${relative(REPO_ROOT, file)}:${name}`),
      );
    expect(frontendArtifactOffenders, "a frontend module reaches for a served artifact").toEqual([]);

    const frontendOffenders = [...walkFiles(FRONTEND_SRC_DIR, [".ts", ".tsx"])]
      .filter((file) => !file.endsWith(join("types", "graphql-generated.ts")))
      .flatMap((file) =>
        reportFrontendOperations(readFileSync(file, "utf8")).map(
          (name) => `${relative(FRONTEND_SRC_DIR, file)}:${name}`,
        ),
      );
    expect(frontendOffenders, "a frontend caller uses a new server report operation").toEqual([]);
  });

  test("a complete new server document path is rejected at every seam (failing fixtures)", () => {
    const badSdl = [
      "type Query {",
      "  councilNeedsReport: CouncilNeedsReport",
      "}",
      "type CouncilNeedsReport {",
      "  rows: [String!]",
      "}",
    ].join("\n");
    expect(reportOffenders(badSdl)).toContain("Query.councilNeedsReport");
    expect(reportOffenders(badSdl)).toContain("CouncilNeedsReport");

    const badTf = [
      'resource "aws_appsync_resolver" "council_needs_report" {',
      '  field = "councilNeedsReport"',
      "}",
    ].join("\n");
    expect(reportResolverWiring(badTf)).toEqual(["councilNeedsReport"]);

    const badHandler = "def handler(event, context):\n    s3_client.put_object(Bucket=bucket, Key=key, Body=body)\n";
    expect(handlerWritesS3Object(badHandler)).toBe(true);
    expect(handlerWritesS3Object("def handler(event, context):\n    return table.get_item(Key=key)\n")).toBe(false);

    const badClient = [
      "export const GET_COUNCIL_NEEDS_REPORT = gql`",
      "  query CouncilNeedsReport {",
      "    councilNeedsReport { rows }",
      "  }",
      "`;",
    ].join("\n");
    expect(reportFrontendOperations(badClient)).toEqual(["CouncilNeedsReport"]);
  });

  test("the §7.4.8 Phase 1 legs reject the artifact at the S3, writer, and frontend seams (failing fixtures)", () => {
    const iac = [
      'resource "aws_s3_object" "council_needs_report" {',
      '  bucket = aws_s3_bucket.artifacts.bucket',
      '  key    = "reports/council-needs.json"',
      "}",
    ].join("\n");
    expect(reportS3Output(iac)).toEqual(["council_needs_report"]);
    const qrObject = ['resource "aws_s3_object" "payment_qr" {', '  key = "payments/qr/unit-7.png"', "}"].join("\n");
    expect(reportS3Output(qrObject)).toEqual([]);

    const writer = "def write(bucket: str, key: str, body: bytes) -> None:\n    s3.put_object(Bucket=bucket, Key=key, Body=body)\n";
    expect(s3WriterOffender("src/utils/report_writer.py", writer)).toBe(true);
    expect(s3WriterOffender("src/utils/qr_report_objects.py", writer)).toBe(true);
    expect(s3WriterOffender("src/utils/cleanup.py", "s3.delete_object(Bucket=b, Key=k)\n")).toBe(false);

    const qrStore = readFileSync(join(REPO_ROOT, "src", "utils", "qr_objects.py"), "utf8");
    expect(qrStoreWriteOffender(qrStore), "the QR store's publish step is the exempt write").toEqual([]);
    expect(s3WriterOffender("src/utils/qr_objects.py", qrStore)).toBe(false);
    const qrStoreWithReport = `${qrStore}\n\ndef write_council_needs_report(bucket: str, key: str, body: bytes) -> None:\n    get_s3_client().put_object(Bucket=bucket, Key=key, Body=body)\n`;
    expect(qrStoreWriteOffender(qrStoreWithReport)).toEqual(["write_council_needs_report"]);
    expect(s3WriterOffender("src/utils/qr_objects.py", qrStoreWithReport)).toBe(true);
    expect(qrStoreWriteOffender(`s3.put_object(Bucket=b, Key=k, Body=b)\n${qrStore}\n`)).toEqual(["<module>"]);

    expect(frontendArtifactSurface("import { S3Client } from '@aws-sdk/client-s3';")).toEqual(["s3-sdk"]);
    expect(frontendArtifactSurface("export interface ReportDownload { url: string }")).toEqual(["ReportDownload"]);
    for (const served of [
      'const path = "/reports/council-needs.xlsx";',
      'const href = "https://cdn.example.com/reports/council-needs.pdf?token=abc";',
      'const href = "//cdn.example.com/downloads/sheet.ics";',
      'const href = `https://api.kernelworx.app/reports/${id}/export.csv`;',
      'const href = "/reports/finalization.ics#totals";',
    ]) {
      expect(frontendArtifactSurface(served), served).toHaveLength(1);
    }
    expect(
      frontendArtifactSurface(
        'const href = "/payment-methods/qr/unit-7.png";\nconst url = URL.createObjectURL(blob);\ndownloadCsv(report, csvFileName(report.header));',
      ),
    ).toEqual([]);
  });

  test("every AppSync resolver file is scanned, including the object-field resolvers", () => {
    const fields = readFileSync(join(APPSYNC_MODULE_DIR, "resolvers_fields.tf"), "utf8");
    expect(reportResolverWiring(fields), "the live field resolvers wire no report path").toEqual([]);
    const planted = [
      fields,
      'resource "aws_appsync_resolver" "council_needs_report_field" {',
      '  type  = "Unit"',
      '  field = "councilNeedsReport"',
      "}",
    ].join("\n");
    expect(reportResolverWiring(planted)).toEqual(["councilNeedsReport"]);
  });

  test("a String-typed report download URL is rejected, and the QR pair stays exempt", () => {
    const bad = [
      "type CouncilNeedsData {",
      "  rows: [String!]",
      "  downloadUrl: String",
      "}",
      "type Query {",
      "  signupCalendarFile: SignupFileLink",
      "}",
      "type SignupFileLink {",
      "  fileUrl: String!",
      "}",
    ].join("\n");
    const offenders = reportOffenders(bad);
    expect(offenders).toContain("CouncilNeedsData.downloadUrl");
    expect(offenders).toContain("SignupFileLink.fileUrl");

    const qrContract = [
      "type Query {",
      "  unitPaymentMethodQrDownloadUrl: UnitPaymentMethodQrDownload",
      "}",
      "type UnitPaymentMethodQrDownload {",
      "  downloadUrl: String!",
      "  expiresAt: AWSDateTime",
      "}",
      "type PaymentMethod {",
      "  qrCodeUrl: String",
      "}",
      "type PublicOrderReceipt {",
      "  receiptUrl: String",
      "}",
    ].join("\n");
    expect(reportOffenders(qrContract)).toEqual([]);
    expect(reportOffenders(SCHEMA).filter((name) => /url$/i.test(name.split(".").pop() ?? ""))).toEqual([]);
  });

  test("no pre-signed (AWSURL) report output remains after CampaignReport retirement (§8.3.1)", () => {
    const urls = urlFields(SCHEMA).map((e) => `${e.owner}.${e.field.name}`);
    expect(urls).toEqual([]);
  });

  test("zero-legacy-allowlist: retired report names and URLs are rejected if re-added (§8.3.3, WEB-MIG-04)", () => {
    expect(LEGACY_REPORT_NAMES.size).toBe(0);

    const reAddedSdl = [
      "type Query {",
      "  getUnitReport: UnitReport",
      "}",
      "type Mutation {",
      "  requestCampaignReport: CampaignReport",
      "}",
      "type UnitReport {",
      "  totalSales: Float",
      "}",
      "type CampaignReport {",
      "  reportId: ID!",
      "  reportUrl: AWSURL",
      "}",
      "type Unit {",
      "  unitId: ID!",
      "  reportUrl: String",
      "}",
      "type SharedCampaign {",
      "  reportId: ID!",
      "}",
    ].join("\n");
    const offenders = reportOffenders(reAddedSdl);
    expect(offenders).toContain("Query.getUnitReport");
    expect(offenders).toContain("Mutation.requestCampaignReport");
    expect(offenders).toContain("UnitReport");
    expect(offenders).toContain("CampaignReport");
    expect(offenders).toContain("CampaignReport.reportUrl");
    expect(offenders).toContain("CampaignReport.reportId");
    expect(offenders).toContain("Unit.reportUrl");
    expect(offenders).toContain("SharedCampaign.reportId");

    const reAddedTf = [
      'resource "aws_appsync_resolver" "get_unit_report" {',
      '  field = "getUnitReport"',
      "}",
    ].join("\n");
    expect(reportResolverWiring(reAddedTf)).toEqual(["getUnitReport"]);

    const reAddedClient = [
      "export const GET_UNIT_REPORT = gql`",
      "  query GetUnitReport {",
      "    getUnitReport { totalSales }",
      "  }",
      "`;",
    ].join("\n");
    expect(reportFrontendOperations(reAddedClient)).toEqual(["GetUnitReport"]);
  });

  test("QR image GETs are recognized as non-reporting (not flagged)", () => {
    expect(isReportArtifact("qrCodeUrl")).toBe(false);
    expect(isReportArtifact("unitPaymentMethodQrDownloadUrl")).toBe(false);
    expect(isReportArtifact("unitSalesReportQrDownloadUrl")).toBe(true);
    const qrClean = [
      "type PaymentMethod {",
      "  qrCodeUrl: String",
      "}",
      "type Query {",
      "  unitPaymentMethodQrDownloadUrl: UnitPaymentMethodQrDownload",
      "}",
      "type UnitPaymentMethodQrDownload {",
      "  downloadUrl: String",
      "  expiresAt: AWSDateTime",
      "}",
    ].join("\n");
    expect(reportOffenders(qrClean)).toEqual([]);
  });

  test("the ICS/calendar/pdf/workbook formats are recognized (failing fixture)", () => {
    const bad = [
      "type Query {",
      "  showAndSellSignupCalendar: String",
      "  councilNeedsIcs: String",
      "  unitSalesWorkbook: String",
      "  priceListPdf: String",
      "}",
    ].join("\n");
    const offenders = reportOffenders(bad);
    expect(offenders).toContain("Query.showAndSellSignupCalendar");
    expect(offenders).toContain("Query.councilNeedsIcs");
    expect(offenders).toContain("Query.unitSalesWorkbook");
    expect(offenders).toContain("Query.priceListPdf");
  });

  test("a new report/query path is rejected (failing fixture)", () => {
    const bad = [
      "type Query {",
      "  councilNeedsReport: CouncilNeedsReport",
      "}",
      "type CouncilNeedsReport {",
      "  rows: [String!]",
      "}",
    ].join("\n");
    const offenders = reportOffenders(bad);
    expect(offenders).toContain("Query.councilNeedsReport");
    expect(offenders).toContain("CouncilNeedsReport");
  });

  test("a pre-signed report/ICS download URL is rejected (failing fixture)", () => {
    const bad = [
      "type Query {",
      "  councilNeedsData: CouncilNeedsData",
      "}",
      "type CouncilNeedsData {",
      "  downloadUrl: AWSURL",
      "}",
    ].join("\n");
    expect(reportOffenders(bad)).toContain("CouncilNeedsData.downloadUrl");
  });

  test("a named ICS/document endpoint is rejected (failing fixture)", () => {
    const bad = [
      "type Query {",
      "  showAndSellSignupCalendar: String",
      "}",
    ].join("\n");
    expect(reportOffenders(bad)).toContain("Query.showAndSellSignupCalendar");
  });

  test("the §3.4.5 calendar-data read is exempt by exact name, and its neighbours are not", () => {
    expect(isReportArtifact("showAndSellSignupCalendarData")).toBe(false);
    expect(isReportArtifact("CalendarInviteData")).toBe(false);
    for (const artifact of ["showAndSellSignupCalendar", "showAndSellSignupCalendarFile", "calendarDataExport", "signupIcs", "downloadIcs"]) {
      expect(isReportArtifact(artifact), `${artifact} is a server artifact, not calendar data`).toBe(true);
    }
    const wired = (field: string) =>
      reportResolverWiring(`resource "aws_appsync_resolver" "x" {\n  field = "${field}"\n}`);
    expect(wired("showAndSellSignupCalendarData")).toEqual([]);
    expect(wired("showAndSellSignupCalendar")).toEqual(["showAndSellSignupCalendar"]);
    const bad = ["type CalendarInviteData {", "  icsUrl: AWSURL", "}"].join("\n");
    expect(reportOffenders(bad)).toContain("CalendarInviteData.icsUrl");
  });

  test("the detector also rejects a report name smuggled onto an existing type", () => {
    const bad = [
      "type Unit {",
      "  unitId: ID!",
      "  inventoryReportUrl: AWSURL",
      "}",
    ].join("\n");
    expect(reportOffenders(bad)).toContain("Unit.inventoryReportUrl");
  });

  test("the parser sees extended roots and four-space fields, so smuggling there is caught", () => {
    const bad = [
      "extend type Query {",
      "    councilNeedsReport: CouncilNeedsReport",
      "}",
      "type CouncilNeedsReport {",
      "  rows: [String!]",
      "}",
    ].join("\n");
    const code = codeOnly(bad);
    expect(rootFieldsByName(code, "Query").map((f) => f.name)).toContain("councilNeedsReport");
    expect(reportOffenders(code)).toContain("Query.councilNeedsReport");
    expect(reportOffenders(code)).toContain("CouncilNeedsReport");
  });

  test("the parser sees zero-indent fields, so smuggling there is caught", () => {
    const badReport = ["type Unit {", "reportUrl: AWSURL", "}"].join("\n");
    expect(reportOffenders(codeOnly(badReport))).toContain("Unit.reportUrl");
    const badApiKey = ["type Unit {", "joinCode: String @aws_api_key", "}"].join("\n");
    expect(apiKeyOffenders(codeOnly(badApiKey))).toContain("Unit.joinCode");
  });

  test("the parser sees capitalized fields, so smuggling there is caught", () => {
    const badReport = ["type Unit {", "  ReportUrl: AWSURL", "}"].join("\n");
    expect(reportOffenders(codeOnly(badReport))).toContain("Unit.ReportUrl");
    const badApiKey = ["type Unit {", "  JoinCode: String @aws_api_key", "}"].join("\n");
    expect(apiKeyOffenders(codeOnly(badApiKey))).toContain("Unit.JoinCode");
  });
});
