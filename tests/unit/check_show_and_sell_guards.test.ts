/**
 * Leaf 1.7.5 — static CI guards for the Show & Sell Stage 1 surface.
 *
 * Two guards, both read against the on-disk SDL through the shared parser (and,
 * for the reporting seam, the AppSync resolver wiring, the Lambda handlers, and
 * the frontend callers). These are the "from day one" security guards the
 * delivery checklist requires before any resolver, table, or UI ships:
 *
 *   1. TENANT AUTHORIZATION (AUTH-U / AUTH-P / AUTH-C + AC-45)
 *        - every Stage 1 Unit operation AND every existing Profile-scoped
 *          operation has a Cognito-only auth path (present and directive-free);
 *          a missing operation or a directive on it is a hole;
 *        - the @aws_api_key rule is whole-schema, not list-bound: the only
 *          names that may carry it are the explicit legacy public-orders set;
 *        - no participant-safe type leaks an administrative field; the
 *          participant set is DERIVED from the `# participant-safe` marker in
 *          the SDL, so a new participant type must opt in to be checked;
 *        - AC-45: administrative access is granted only by `createUnit` and
 *          `redeemUnitInvite` (a single-use credential), never by a
 *          self-service claim off legacy metadata - the SDL carries no
 *          claim/adopt/migrate/transfer/recover/import Unit-admin path;
 *        - passing (clean) and failing (malicious SDL) fixtures exercise the
 *          same detectors the live schema is checked with.
 *
 *   2. BROWSER-ONLY REPORTING (WEB-MIG-04, and the §7.4.8 Phase 1 guard)
 *        - no new server-side report / document / ICS path. A complete new
 *          server document path is SDL field + real AppSync resolver block +
 *          handler writing the artifact to S3 + frontend caller, so the seam
 *          guard reads ALL FOUR legs; the only live legacy path is
 *          `getUnitReport` (in-response, no S3), and the only pre-signed
 *          (AWSURL) output is `CampaignReport.reportUrl`;
 *        - `reportId` / `reportUrl` are scoped to the `CampaignReport` owner
 *          type - the same bare names on any other type are a new surface;
 *        - QR image GETs (`qrCodeUrl`, `unitPaymentMethodQrDownloadUrl`) are
 *          recognized by exact name as NON-reporting, and the QR image store
 *          (`src/utils/qr_objects.py`) by exact path AND by the one function
 *          that writes the image, so that write stays while any other write in
 *          the same module does not;
 *        - §7.4.8 widens the seam to the two legs Stage 1 did not reach: an
 *          `aws_s3_object` in the IaC (the server writing the artifact itself)
 *          and any S3 writer anywhere under `src/`, plus the frontend surface
 *          that names a served artifact (the S3 SDK, a `ReportDownload` type,
 *          a hard-coded artifact path in any of the URL forms a browser can be
 *          handed: root-relative, absolute, protocol-relative or template
 *          literal, with a query or fragment);
 *        - passing (clean) and failing (malicious) fixtures exercise the same
 *          detectors the live repo is checked with.
 *
 * The detector for each guard lives next to the fixture that proves it, so a
 * future SDL edit is rejected by the guard that owns the rule.
 */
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
  // Across ALL definitions of the root, extend blocks included: a field
  // declared only in `extend type Query` is still a real auth path.
  return rootFieldsByName(SCHEMA, rootName).find((f) => f.name === name);
}

function definition(name: string): Definition {
  const found = BY_NAME.get(name);
  expect(found, `schema.graphql must define ${name}`).toBeDefined();
  return found as Definition;
}

// --- The operation surface whose auth paths must exist (Unit + Profile) ---

// Stage 1 (§1) plus the Stage 2 balance surface (§2.1/§2.2): the auth guard
// below is only as wide as this list, so a new mutation that skips it is a
// mutation nobody checked for an auth path.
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

/**
 * The Profile-scoped seam: leaf 1.7.5 says "Unit/Profile auth paths", and
 * these are the pre-existing Profile-domain operations a regression could
 * re-directive (profile reads/writes, sharing, invites, ownership transfer).
 */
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

/**
 * Fields that are administrative or audit-bearing and must never appear on a
 * participant-safe projection. A participant (a caller with a bare join code or
 * a READ grant) sees the join preview / participant facts only — never the
 * identity/tenancy/admin bookkeeping of the types it participates in.
 */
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

/**
 * The participant-safe set is DERIVED from the SDL, not hardcoded: a type
 * opts in by carrying a `# participant-safe` marker comment directly above
 * its declaration, and every marked type is then rejected if it exposes an
 * administrative field. A new participant type without the marker is not
 * checked at all - which the marker-existing test below makes loud.
 */
export function participantTypes(source: string): string[] {
  const names: string[] = [];
  // Marker comment lines may be followed by the type's docstring before the
  // header, so the optional docstring block sits between the two.
  const marked = /((?:^[ \t]*#[^\n]*\n)+)(?:"""[\s\S]*?"""[ \t]*\n)?^type\s+(\w+)[^\n]*\{/gm;
  for (const match of source.matchAll(marked)) {
    if (match[1].includes("participant-safe")) {
      names.push(match[2]);
    }
  }
  return names;
}

/** AC-45: verbs that mark a self-service admin-grant path off legacy metadata. */
const LEGACY_CLAIM_RE = /(claim|adopt|transfer|recover|restore|migrate|import|sync|promote|reassign|assign)/i;

/**
 * The Show & Sell object types: no API-key reachability allowed on any of
 * them either (the seam a server-only report surface would ride).
 */
const SS_TYPE_NAMES: string[] = DEFINITIONS.filter(
  (d) =>
    /^[A-Z]/.test(d.name) &&
    (d.name.startsWith("Unit") ||
      d.name === "CreateUnitPayload" ||
      d.name.startsWith("UnitCampaign") ||
      d.name.startsWith("CreateUnitInvite")),
).map((d) => d.name);

/**
 * The ONLY names that may carry `@aws_api_key`: the pre-Show & Sell anonymous
 * public-orders surface. The rule is whole-schema - a NEW field or type with
 * the directive is an offender no matter which list it would or would not
 * have been on. A compliant schema returns [].
 */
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
  // Field-level directives inside non-root object types: the legacy allowance
  // is type-level on the six Legacy Public* types plus the three legacy root
  // fields ONLY, so ANY field-level @aws_api_key on a non-root type is an
  // offender no matter which list its owner type would sit on. (Root fields
  // are covered by the first loop above.)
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

/** The `(typeName, fieldName)` pairs leaked onto a participant-safe type. */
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

/**
 * The watched Mutation fields that violate AC-45: a self-service claim/
 * adopt/migrate-style verb, or a grant-credentialed return type from a
 * mutation outside the credentials' allowlist. Scope is the Show & Sell
 * mutation names (``watchNames``) - legacy mutations predate AC-45. A
 * compliant schema returns [].
 */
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
    // The Profile-scoped seam (leaf 1.7.5 says Unit/Profile auth paths).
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
    // Whole-schema rule: an offender is any @aws_api_key field or type outside
    // the explicit legacy set, no matter which list it sits on.
    expect(apiKeyOffenders(SCHEMA)).toEqual([]);
    // None of the watched Unit/Profile auth paths or Show & Sell types is
    // API-key reachable either.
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
    // The marker is load-bearing: the join preview and the three Stage 3.1
    // opportunity types opt in (§3.1.5 names them participant-safe), §3.4 adds the
    // Scout's own commitment projection (INV-Q-06-01 answers a cross-Unit schedule
    // that must name no other Unit), and the check set cannot silently drift away
    // from what the SDL declares.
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
    // (a) The only mutations that hand back an admin grant are the two
    // credential/creation paths - no other mutation returns a UnitAccessGrant
    // or a CreateUnitPayload.
    const grantReturners = SS_MUTATION_FIELDS.filter((name) => {
      const ret = returnTypeName(rootFieldByName("Mutation", name)!.text);
      return ret === "UnitAccessGrant" || ret === "CreateUnitPayload";
    });
    expect([...grantReturners].sort()).toEqual(["createUnit", "redeemUnitInvite"].sort());

    // (b) No self-service claim path: no Stage 1 mutation name is a
    // claim/adopt/transfer/recover/migrate/import of admin access, and the
    // grant-credentialed return types come only from the two credentials.
    expect(legacyAdminClaimMutations(SCHEMA, [...grantReturners], SS_MUTATION_FIELDS)).toEqual([]);

    // (c) redeemUnitInvite is credential-based: it requires the invite code and
    // carries no unit metadata (it cannot claim a unit by name/number/city/state).
    const redeemInput = new Set(parseFields(definition("RedeemUnitInviteInput").body).map((f) => f.name));
    expect(redeemInput.has("inviteCode"), "redeemUnitInvite requires the invite credential").toBe(true);
    for (const meta of ["unitType", "unitNumber", "city", "state", "metadataKey", "unitId"]) {
      expect(redeemInput.has(meta), `redeemUnitInvite must not accept ${meta}`).toBe(false);
    }

    // (d) createUnit is gated: an exact metadata match requires duplicateConfirmed,
    // so it is not a silent self-claim on legacy metadata.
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

// --- Browser-only reporting (WEB-MIG-04) ---

/**
 * Endpoints the target architecture explicitly does not expose
 * (BROWSER_REPORTING_ARCHITECTURE §4). Named so they are rejected unambiguously
 * regardless of return type.
 */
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

/**
 * The report-shaped names the schema may carry, and why each is there. Of the
 * two legacy paths only getUnitReport is LIVE: it answers in-response with no
 * S3 (the browser renders the UnitReport from data). The CampaignReport /
 * reportId / reportUrl type family is pre-existing schema surface whose
 * producing mutation (requestCampaignReport) was removed in #905; it stays
 * allowlisted so dead legacy types do not trip the guard - it is NOT
 * permission to extend the server-report surface. Any NEW report/document/ICS
 * artifact must be browser-generated (WEB-MIG-04).
 */
const LEGACY_REPORT_NAMES = new Set(["getUnitReport", "UnitReport", "CampaignReport"]);

/**
 * The ONLY pre-signed (AWSURL) output the schema may carry, owner-scoped:
 * `reportUrl`/`reportId` are exempt from the report-shaped-name check only on
 * the CampaignReport owner type; the same bare names on ANY other type are a
 * new server report surface.
 */
const LEGACY_REPORT_URL = { owner: "CampaignReport", field: "reportUrl" } as const;

/**
 * The `Url`-named fields the schema may carry, as exact `Owner.field` pairs.
 *
 * A served artifact does not have to be typed `AWSURL`: the live QR contract hands the
 * browser a `downloadUrl: String!` pointing at an object in the bucket. So a field whose
 * name ends in `Url` AND names a download/document is a server artifact whatever scalar it
 * carries, and only these exact pairs stay — the dead legacy campaign report, the QR
 * download shape and the root read that returns it. A URL field that names no artifact
 * (`receiptUrl`, `uploadUrl`, `qrCodeUrl`) is outside this rule; a new one that names an
 * artifact has to be added here on purpose, which is the review point.
 */
const ALLOWED_ARTIFACT_URL_FIELDS = new Set([
  "CampaignReport.reportUrl",
  "UnitPaymentMethodQrDownload.downloadUrl",
  "Query.unitPaymentMethodQrDownloadUrl",
]);

/** The words that make a `Url`-named field a served artifact rather than a link. */
const ARTIFACT_URL_WORD = /download|report|export|artifact|file|attachment|ics|pdf|xlsx|workbook|sheet|document|calendar/i;

function isArtifactUrlField(name: string): boolean {
  return /url$/i.test(name) && ARTIFACT_URL_WORD.test(name);
}

/**
 * Narrow QR image-GET recognition: the exact two names only (a regex such as
 * /[Qq]r(Code|Download)Url$/ is an escape hatch - unitSalesReportQrDownloadUrl
 * must NOT pass).
 */
const QR_GET_NAMES = new Set(["qrCodeUrl", "unitPaymentMethodQrDownloadUrl"]);

/**
 * The §3.4.5 calendar-data read, exempted by EXACT name (checklist §3.4.5, CAL-01).
 *
 * RPT-00's target is an artifact the server generates, stores, or serves. This read is none
 * of those: `CalendarInviteData` carries identity, location, the Unit's IANA timezone and
 * the slot's UTC interval — no file, no URL, and no timestamp of its own, because `DTSTAMP`
 * is a fact about the moment the browser generated the file (CAL-02). The exemption is a
 * name set, never a `calendar` substring, so `showAndSellSignupCalendar`, `calendarDataExport`
 * and `showAndSellSignupCalendarFile` remain offenders, and a URL added to the exempt shape is
 * still caught by the AWSURL seam below.
 */
const CALENDAR_DATA_NAMES = new Set([
  "showAndSellSignupCalendarData",
  "CalendarInviteData",
  // The browser's own operation for that same exempt read (WORK-167 §3.5.4). It is
  // named here exactly, like the field and type above: adding it does not widen the
  // rule to a `calendar` substring, and the AWSURL seam below still catches a URL
  // added to the shape.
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
  // "sheet"/"document"/"invoice"/"export" catch the printable-artifact names;
  // "calendar"/"ics"/"pdf"/"workbook" catch the ICS and document formats; the
  // ICS calendar endpoint named in REPORT_BAD_ENDPOINTS and, when it is served
  // as a pre-signed URL, the AWSURL seam below cover the rest.
  return (
    n.includes("report") ||
    n.includes("export") ||
    n.includes("sheet") ||
    n.includes("document") ||
    n.includes("invoice") ||
    n.includes("calendar") ||
    n.includes("pdf") ||
    n.includes("workbook") ||
    // An `ics` calendar artifact: the bare token, or a name ENDING in it
    // (councilNeedsIcs) - no live field name ends in `ics`, and metrics-like
    // collisions would be a loud, deliberate addition.
    n.endsWith("ics") ||
    /(?:^|[^a-z])ics(?:[^a-z]|$)/.test(n)
  );
}

/**
 * Every report/document/ICS-shaped name in a schema source that is not on the
 * legacy allowlist, plus every pre-signed (AWSURL) output field that is not
 * the legacy CampaignReport.reportUrl. A compliant schema returns [].
 */
function reportOffenders(source: string): string[] {
  const offenders: string[] = [];
  for (const def of parseDefinitions(source)) {
    if (isReportArtifact(def.name)) {
      offenders.push(def.name);
    }
    for (const field of parseFields(def.body)) {
      // Owner-scoped exemption: reportId/reportUrl exist only on CampaignReport.
      if (def.name === "CampaignReport" && (field.name === "reportUrl" || field.name === "reportId")) {
        continue;
      }
      if (isReportArtifact(field.name)) {
        offenders.push(`${def.name}.${field.name}`);
      }
      if (isArtifactUrlField(field.name) && !ALLOWED_ARTIFACT_URL_FIELDS.has(`${def.name}.${field.name}`)) {
        offenders.push(`${def.name}.${field.name}`);
      }
    }
  }
  for (const entry of urlFields(source)) {
    if (!(entry.owner === LEGACY_REPORT_URL.owner && entry.field.name === LEGACY_REPORT_URL.field)) {
      offenders.push(`${entry.owner}.${entry.field.name}`);
    }
  }
  return offenders;
}

// --- The reporting seam detectors (SDL + IaC + Lambda + frontend) ---

/**
 * Every `field = "<name>"` an AppSync resolver block wires (root or object
 * field). This is the IaC leg of the reporting seam: a new server document
 * path must be wired here before anything can call it.
 */
export function wiredResolverFields(tfSource: string): string[] {
  return [...tfSource.matchAll(/\bfield\s*=\s*"(\w+)"/g)].map((match) => match[1]);
}

/** Report-shaped resolver wirings outside the one live legacy path. */
export function reportResolverWiring(tfSource: string): string[] {
  // Only getUnitReport may be wired: it is the live legacy in-response report
  // (no S3). requestCampaignReport's wiring died with #905 and must not return.
  return wiredResolverFields(tfSource).filter((name) => isReportArtifact(name) && name !== "getUnitReport");
}

/** True when a Lambda handler source writes an object into S3 (the artifact store). */
export function handlerWritesS3Object(pySource: string): boolean {
  return /\b(?:put_object|upload_fileobj|upload_file)\s*\(/.test(pySource);
}

/** Every GraphQL operation name declared in gql-tagged documents. */
export function graphQLOperations(tsSource: string): string[] {
  const names: string[] = [];
  for (const doc of tsSource.matchAll(/gql`([\s\S]*?)`/g)) {
    for (const op of doc[1].matchAll(/\b(?:query|mutation)\s+(\w+)/g)) {
      names.push(op[1]);
    }
  }
  return names;
}

/** Report-shaped GraphQL operations outside the one live legacy client. */
export function reportFrontendOperations(tsSource: string): string[] {
  // GetUnitReport is the live legacy client: the browser renders the report
  // from the in-response data (no download URL is involved).
  return graphQLOperations(tsSource).filter(
    (name) => isReportArtifact(name) && name.toLowerCase() !== "getunitreport",
  );
}

/**
 * The Phase 1 §7.4.8 legs the Stage 1 seam did not reach.
 *
 * Stage 1's guard proved the SDL, the resolver wiring, one handler directory, and the
 * GraphQL operations. A server artifact can also arrive as an `aws_s3_object` in the
 * IaC (the server writing the file itself), as a writer outside `src/handlers`, or as
 * a frontend module that reaches for S3 or a served document path. All three are the
 * same forbidden shape, and each is checked the same narrow way: the artifact words,
 * with the QR image store recognized by exact path AND by the one write it is allowed to
 * make — a QR image is not a report, a writer hiding behind a QR-ish name is still a
 * writer, and a writer added inside the QR module is a writer too.
 */
const QR_OBJECT_STORE_PATHS = new Set(["src/utils/qr_objects.py"]);

/**
 * The exempt write: the `publish_qr_attachment` header and its indented body — the step
 * that publishes the bytes the attachment row is about to reference.
 *
 * The exemption has to be the write, not the file. Leaving the whole module exempt means
 * a report writer added next to the QR code passes the guard forever, and that module is
 * exactly where such a writer would be hidden.
 */
function exemptQrWrite(pySource: string): string {
  const block = /^def publish_qr_attachment\b[^\n]*(?:\n(?:[ \t]+\S.*|[ \t]*))*/m.exec(pySource);
  return block === null ? '' : block[0];
}

/** The top-level `def`/`class` a position falls under, or `<module>` for top-level code. */
function enclosingBlock(pySource: string, offset: number): string {
  const before = [...pySource.slice(0, offset).matchAll(/^(?:def|class) (\w+)/gm)];
  return before.length === 0 ? '<module>' : before[before.length - 1][1];
}

/**
 * Every S3 write in the QR store that is not the publish step, named by its block.
 *
 * The module-level scan is what catches a bare `put_object` sitting between functions,
 * and the block name is what makes a planted writer findable in the CI failure.
 */
export function qrStoreWriteOffender(pySource: string): string[] {
  const rest = pySource.replace(exemptQrWrite(pySource), '');
  const offenders = new Set<string>();
  for (const match of rest.matchAll(/\b(?:put_object|upload_fileobj|upload_file)\s*\(/g)) {
    offenders.add(enclosingBlock(rest, match.index));
  }
  return [...offenders];
}

/** Every `aws_s3_object` in IaC whose name or key is a report/document artifact. */
export function reportS3Output(tfSource: string): string[] {
  const offenders: string[] = [];
  for (const block of tfSource.matchAll(/resource\s+"aws_s3_object"\s+"(\w+)"([\s\S]*?)\n\}/g)) {
    if (isReportArtifact(block[1]) || /\/reports?\/|\.(?:pdf|ics|xlsx|csv)"/.test(block[2])) offenders.push(block[1]);
  }
  return offenders;
}

/**
 * True when a Python source under `src/` writes an object it may not write.
 *
 * Anywhere but the QR store, a writer is the forbidden shape. Inside the QR store, only
 * the publish step is exempt, so a report writer added beside the QR code is still an
 * offender.
 */
export function s3WriterOffender(relativePath: string, pySource: string): boolean {
  if (QR_OBJECT_STORE_PATHS.has(relativePath.replace(/\\/g, "/"))) {
    return qrStoreWriteOffender(pySource).length > 0;
  }
  return handlerWritesS3Object(pySource);
}

/** Every AppSync resolver file in the module: root queries, mutations, and object fields. */
export function appSyncResolverFiles(dir: string): string[] {
  return readdirSync(dir)
    .filter((name) => name.startsWith("resolvers") && name.endsWith(".tf"))
    .sort();
}

/**
 * The frontend surface that means a served artifact: the S3 SDK, a `ReportDownload`
 * type, or a hard-coded path to a generated artifact file.
 *
 * The SDL seam is what forbids a *field* carrying a report URL, so this leg catches the
 * other way a served document reaches a user: code that names the path itself. An
 * existing route such as `/campaign-reports` is not an artifact path and stays out of
 * the rule — Phase 2 migrates that page, and this guard does not decide that.
 */
/**
 * A quoted or template literal that names a served artifact path.
 *
 * Every form a browser can actually be handed has to match: root-relative, absolute with
 * a scheme, protocol-relative, and a template literal with `${...}` seams; a query string
 * or fragment may follow the file name. A bare download name the browser chose itself
 * (`sales-nov-2026.csv`) has no path separator and stays outside the rule.
 */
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
    // SDL leg (above) plus the three implementation legs: a complete new
    // server document path cannot reach production with any leg unguarded.
    const resolverFiles = appSyncResolverFiles(APPSYNC_MODULE_DIR);
    // The object-field resolvers live in their own file. A scan that names two of them
    // leaves the third unguarded, so the file list is read from the module and asserted.
    expect(resolverFiles, "the field-resolver file is inside the resolver scan").toContain("resolvers_fields.tf");
    const tfSources = resolverFiles.map((file) => readFileSync(join(APPSYNC_MODULE_DIR, file), "utf8"));
    for (const source of tfSources) {
      expect(reportResolverWiring(source), "a report-shaped AppSync resolver is wired").toEqual([]);
    }

    const handlerOffenders = [...walkFiles(SRC_DIR, [".py"])]
      .map((file) => relative(REPO_ROOT, file))
      .filter((file) => s3WriterOffender(file, readFileSync(join(REPO_ROOT, file), "utf8")));
    expect(handlerOffenders, "a Lambda writer writes a report artifact to S3").toEqual([]);

    // §7.4.8 Phase 1: the IaC must not write the artifact either, and the frontend must
    // not reach for S3 or a served document path.
    const iacOffenders = [...walkFiles(join(REPO_ROOT, "tofu"), [".tf"])]
      .flatMap((file) => reportS3Output(readFileSync(file, "utf8")).map((name) => `${relative(REPO_ROOT, file)}:${name}`));
    expect(iacOffenders, "the IaC writes a report artifact to S3").toEqual([]);

    const frontendArtifactOffenders = [...walkFiles(FRONTEND_SRC_DIR, [".ts", ".tsx"])]
      .filter((file) => !file.endsWith(join("types", "graphql-generated.ts")))
      .flatMap((file) =>
        frontendArtifactSurface(readFileSync(file, "utf8")).map((name) => `${relative(REPO_ROOT, file)}:${name}`),
      );
    expect(frontendArtifactOffenders, "a frontend module reaches for a served artifact").toEqual([]);

    // The generated type mirror is owned by the SDL guard; scan the hand-written
    // client surface for report-shaped operations.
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
    // SDL leg.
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

    // IaC leg: the resolver wiring for the new path.
    const badTf = [
      'resource "aws_appsync_resolver" "council_needs_report" {',
      '  field = "councilNeedsReport"',
      "}",
    ].join("\n");
    expect(reportResolverWiring(badTf)).toEqual(["councilNeedsReport"]);

    // Lambda leg: the handler that uploads the artifact.
    const badHandler = "def handler(event, context):\n    s3_client.put_object(Bucket=bucket, Key=key, Body=body)\n";
    expect(handlerWritesS3Object(badHandler)).toBe(true);
    expect(handlerWritesS3Object("def handler(event, context):\n    return table.get_item(Key=key)\n")).toBe(false);

    // Frontend leg: the caller of the new operation.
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
    // IaC leg: the server writing the artifact itself into the bucket.
    const iac = [
      'resource "aws_s3_object" "council_needs_report" {',
      '  bucket = aws_s3_bucket.artifacts.bucket',
      '  key    = "reports/council-needs.json"',
      "}",
    ].join("\n");
    expect(reportS3Output(iac)).toEqual(["council_needs_report"]);
    // The QR image store writes an object too, and it is not a report artifact.
    const qrObject = ['resource "aws_s3_object" "payment_qr" {', '  key = "payments/qr/unit-7.png"', "}"].join("\n");
    expect(reportS3Output(qrObject)).toEqual([]);

    // Writer leg: the scan covers `src/`, not only `src/handlers`, so a writer that
    // lives beside the models is caught.
    const writer = "def write(bucket: str, key: str, body: bytes) -> None:\n    s3.put_object(Bucket=bucket, Key=key, Body=body)\n";
    expect(s3WriterOffender("src/utils/report_writer.py", writer)).toBe(true);
    // The exemption is a path, not a substring — a QR-ish name elsewhere is still a writer.
    expect(s3WriterOffender("src/utils/qr_report_objects.py", writer)).toBe(true);
    // Cleaning an object up is not writing an artifact.
    expect(s3WriterOffender("src/utils/cleanup.py", "s3.delete_object(Bucket=b, Key=k)\n")).toBe(false);

    // The QR store is exempt for its one publish step, not for the file. Against the real
    // module the scan is clean; a report writer added beside the QR code is not.
    const qrStore = readFileSync(join(REPO_ROOT, "src", "utils", "qr_objects.py"), "utf8");
    expect(qrStoreWriteOffender(qrStore), "the QR store's publish step is the exempt write").toEqual([]);
    expect(s3WriterOffender("src/utils/qr_objects.py", qrStore)).toBe(false);
    const qrStoreWithReport = `${qrStore}\n\ndef write_council_needs_report(bucket: str, key: str, body: bytes) -> None:\n    get_s3_client().put_object(Bucket=bucket, Key=key, Body=body)\n`;
    expect(qrStoreWriteOffender(qrStoreWithReport)).toEqual(["write_council_needs_report"]);
    expect(s3WriterOffender("src/utils/qr_objects.py", qrStoreWithReport)).toBe(true);
    // A write sitting at module level, outside every function, is named too.
    expect(qrStoreWriteOffender(`s3.put_object(Bucket=b, Key=k, Body=b)\n${qrStore}\n`)).toEqual(["<module>"]);

    // Frontend leg: the S3 SDK, the ReportDownload type, and a served document path in
    // every form a browser can be handed.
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
    // The QR false positive stays a false positive: the image GET and its object URL are
    // not reporting, and no download the browser made itself names a server path.
    expect(
      frontendArtifactSurface(
        'const href = "/payment-methods/qr/unit-7.png";\nconst url = URL.createObjectURL(blob);\ndownloadCsv(report, csvFileName(report.header));',
      ),
    ).toEqual([]);
  });

  test("every AppSync resolver file is scanned, including the object-field resolvers", () => {
    // A report field resolver wired in resolvers_fields.tf is the same forbidden path as
    // one wired in resolvers_queries.tf; only scanning the latter let it through.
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
    // The AWSURL scalar is not the only way to hand a browser a served file: the live QR
    // contract hands back `downloadUrl: String!`. So the name, not the scalar, is the rule.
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

    // The QR contract, exactly as it exists today, stays clean.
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
    // And the live schema carries no artifact URL outside the allowlist: the QR pair, the
    // QR root read and the dead legacy report URL are the only three it names.
    expect(reportOffenders(SCHEMA).filter((name) => /url$/i.test(name.split(".").pop() ?? ""))).toEqual([]);
  });

  test("the only pre-signed (AWSURL) output is the legacy campaign reportUrl", () => {
    const urls = urlFields(SCHEMA).map((e) => `${e.owner}.${e.field.name}`);
    expect(urls).toEqual(["CampaignReport.reportUrl"]);
  });

  test("reportUrl/reportId are scoped to the CampaignReport owner type (failing fixture)", () => {
    // The same bare names on any OTHER type are a new server report surface.
    const bad = [
      "type Unit {",
      "  unitId: ID!",
      "  reportUrl: String",
      "}",
      "type SharedCampaign {",
      "  reportId: ID!",
      "}",
    ].join("\n");
    const offenders = reportOffenders(bad);
    expect(offenders).toContain("Unit.reportUrl");
    expect(offenders).toContain("SharedCampaign.reportId");
  });

  test("QR image GETs are recognized as non-reporting (not flagged)", () => {
    expect(isReportArtifact("qrCodeUrl")).toBe(false);
    expect(isReportArtifact("unitPaymentMethodQrDownloadUrl")).toBe(false);
    // The old regex escape hatch stays shut: a report name ending in a QR-ish
    // suffix is still a report.
    expect(isReportArtifact("unitSalesReportQrDownloadUrl")).toBe(true);
    // A schema whose only URL-ish field is a QR GET (a plain String) is clean.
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
    // Innocuous names, but the AWSURL output seam is what serves the artifact.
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
    // The one calendar-shaped surface the SDL is allowed to carry is the data read §3.4.5
    // names: the browser assembles, serializes and downloads the ICS itself (CAL-01, RPT-00).
    // The exemption must stay exact-name, or the artifact path reopens under a friendlier word.
    expect(isReportArtifact("showAndSellSignupCalendarData")).toBe(false);
    expect(isReportArtifact("CalendarInviteData")).toBe(false);
    for (const artifact of ["showAndSellSignupCalendar", "showAndSellSignupCalendarFile", "calendarDataExport", "signupIcs", "downloadIcs"]) {
      expect(isReportArtifact(artifact), `${artifact} is a server artifact, not calendar data`).toBe(true);
    }
    // The IaC leg: wiring the data read is allowed, wiring the artifact is not.
    const wired = (field: string) =>
      reportResolverWiring(`resource "aws_appsync_resolver" "x" {\n  field = "${field}"\n}`);
    expect(wired("showAndSellSignupCalendarData")).toEqual([]);
    expect(wired("showAndSellSignupCalendar")).toEqual(["showAndSellSignupCalendar"]);
    // And the exempt shape still cannot grow an artifact: a URL on it is a served file no
    // matter what the type is called.
    const bad = ["type CalendarInviteData {", "  icsUrl: AWSURL", "}"].join("\n");
    expect(reportOffenders(bad)).toContain("CalendarInviteData.icsUrl");
  });

  test("the detector also rejects a report name smuggled onto an existing type", () => {
    // The named-bad-endpoint list alone is not the whole guard: an unlisted
    // report-shaped field on any type is still a new server artifact, and a
    // pre-signed report URL is caught by the AWSURL seam even under a benign
    // field name.
    const bad = [
      "type Unit {",
      "  unitId: ID!",
      "  inventoryReportUrl: AWSURL",
      "}",
    ].join("\n");
    expect(reportOffenders(bad)).toContain("Unit.inventoryReportUrl");
  });

  test("the parser sees extended roots and four-space fields, so smuggling there is caught", () => {
    // A hostile edit hiding the new path in an `extend type` block or behind
    // four-space indentation must still parse - both shapes are legal SDL.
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
    // A field at column 0 is legal SDL too: a zero-indent pre-signed report
    // URL (AWSURL output seam) and a zero-indent @aws_api_key field must both
    // surface to their guards instead of parsing as invisible.
    const badReport = ["type Unit {", "reportUrl: AWSURL", "}"].join("\n");
    expect(reportOffenders(codeOnly(badReport))).toContain("Unit.reportUrl");
    const badApiKey = ["type Unit {", "joinCode: String @aws_api_key", "}"].join("\n");
    expect(apiKeyOffenders(codeOnly(badApiKey))).toContain("Unit.joinCode");
  });

  test("the parser sees capitalized fields, so smuggling there is caught", () => {
    // A capitalized field name is legal SDL too; the guards see every field
    // of every definition, whatever case its name begins with.
    const badReport = ["type Unit {", "  ReportUrl: AWSURL", "}"].join("\n");
    expect(reportOffenders(codeOnly(badReport))).toContain("Unit.ReportUrl");
    const badApiKey = ["type Unit {", "  JoinCode: String @aws_api_key", "}"].join("\n");
    expect(apiKeyOffenders(codeOnly(badApiKey))).toContain("Unit.JoinCode");
  });
});
