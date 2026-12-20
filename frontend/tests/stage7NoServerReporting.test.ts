/**
 * Stage 7 is browser-only: the assertions that hold it (delivery checklist §7.5.5).
 *
 * §7.5.5 asks for two things at once. First, the operations the reporting screens
 * actually issue have to be captured, not assumed: a screen that quietly started
 * asking the server for a rendered document would look identical on screen. Second,
 * the target API has to be asserted statically — no report/document/ICS resolver,
 * no `ReportDownload`, no server HTML/PDF/ICS payload, no third-party converter, no
 * S3 report output — because a suite can only prove what it was written against.
 *
 * So the reporting surface is derived from the code rather than hand-listed: the
 * files that reach the reporting seam are found by what they use, the GraphQL
 * documents they import are read out of the shipped ASTs, and every operation those
 * files can issue is then held to the raw-data read list. A new reporting screen
 * joins the set on its own, and a screen that added a served-document read would
 * fail here rather than in review.
 */

import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { DocumentNode, FieldNode, FragmentDefinitionNode, OperationDefinitionNode, SelectionNode } from 'graphql';
import * as frontendDocuments from '../src/lib/graphql';
import * as publicDocuments from '../src/lib/publicOrderGraphQL';

// The suite reads the repository as it is checked out; vitest runs from `frontend/`,
// which is where CI runs it too (`working-directory: frontend`).
const FRONTEND = process.cwd();
const REPO = join(FRONTEND, '..');

/** The seam every Stage 7 screen crosses: loader, controls, writers, or the QR embed. */
const REPORTING_SEAM = /useReportScreen|ReportControls|writeReportArtifact|useReportArtifacts|reportPrintHtml|buildSalesSheetHtml|buildPaymentHelpHtml|downloadInvite|attachQrImages/;

/** A field that would carry a served document rather than a fact. */
const SERVED_ARTIFACT_FIELD = /(Url$|(^|_)(file|html|pdf|ics|csv|xlsx|document|attachment)(_|$))/i;

/**
 * An operation or root field that would be a server report, document, or calendar
 * endpoint. The word "report" is deliberately absent: this API already answers
 * `getUnitReport` and `unitCampaignReportAccess` with rows and permissions, and
 * those are raw data. What is forbidden is a field that hands back a file.
 */
const SERVER_REPORT_OPERATION =
  /(pdf|xls|xlsx|csv|spreadsheet|workbook|export|render|convert|attachment|download|document|html|calendar(?:File|Download)|(^|[^a-z0-9])ics([^a-z0-9]|$))/i;

/** The reads a Stage 7 report may issue, and nothing else. */
const RAW_DATA_READS = new Set([
  'unit',
  'unitCampaign',
  'unitCampaignCatalog',
  'unitCampaignRoster',
  'inventoryPositions',
  'inventoryMovements',
  'scoutCustodyBalances',
  'myScoutCustody',
  'myScoutCustodyScopes',
  'eventInventoryAllocations',
  'unitCampaignOrderLines',
  'unitCampaignCreditAllocations',
  'unitScoutCampaignOrders',
  'scoutCampaignOrderLines',
  'scoutCampaignCreditAllocations',
  'scoutCampaignPendingAllocations',
  'showAndSell',
  'showAndSells',
  'showAndSellSales',
  'showAndSellSignups',
  'showAndSellSignupCalendarData',
  'showAndSellOpportunity',
  'showAndSellFinalization',
  'showAndSellFinalizations',
  'showAndSellFinalizationPreview',
  'showAndSellFinalizationCredits',
  'showAndSellFinalizationSaleSnapshots',
  'showAndSellFinalizationWorkSnapshots',
  'showAndSellFinalizationReturnLines',
  'unitCampaignOpportunities',
  'weOweObligation',
  'weOweObligations',
  'weOweFulfillments',
  'myScoutCommitments',
  'paymentMethods',
  'unitPaymentMethods',
]);

/** The reads that only say whose scopes this is, and the campaign list behind them. */
const IDENTITY_READS = new Set(['listMyProfiles', 'myProfiles', 'listMyShares', 'listCampaignsByProfile', 'getMyAccount']);

/** The one artifact URL the application does serve, which is a payment QR and never a report. */
const QR_URL_FIELDS = new Set(['unitPaymentMethodQrDownloadUrl', 'downloadUrl']);

/** Every file under `dir` with one of `extensions`. */
function walk(dir: string, extensions: readonly string[]): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full, extensions));
    else if (extensions.some((extension) => full.endsWith(extension))) out.push(full);
  }
  return out;
}

/** Whether one source file crosses the reporting seam (test files do not count). */
function crossesSeam(file: string): boolean {
  if (/\.test\.tsx?$/.test(file)) return false;
  return REPORTING_SEAM.test(readFileSync(file, 'utf8'));
}

/** The files that crossed it, and are therefore held to the read list below. */
function reportingFiles(): string[] {
  const sourceDirs = ['src/pages', 'src/components', 'src/hooks', 'src/lib'];
  return sourceDirs
    .flatMap((dir) => walk(join(FRONTEND, dir), ['.ts', '.tsx']))
    .filter(crossesSeam)
    .sort();
}

// ---------------------------------------------------------------------------
// The frontend's own operations, read out of the shipped documents.
// ---------------------------------------------------------------------------

/** One named operation the frontend can send. */
interface FrontendOperation {
  constant: string;
  operation: 'query' | 'mutation';
  name: string;
  rootFields: string[];
  selectedFields: string[];
}

/** Every operation in every exported document, keyed by its exported constant. */
function operationsOf(module: Record<string, unknown>): Map<string, FrontendOperation> {
  const out = new Map<string, FrontendOperation>();
  for (const [constant, value] of Object.entries(module)) {
    for (const operation of operationsIn(constant, value)) out.set(constant, operation);
  }
  return out;
}

/** The named operations of one exported value, when it is a GraphQL document. */
function operationsIn(constant: string, value: unknown): FrontendOperation[] {
  const document = asDocument(value);
  if (document === null) return [];
  const fragments = fragmentsOf(document);
  return operationDefinitions(document).map((operation) => ({
    constant,
    operation: operation.operation === 'mutation' ? 'mutation' : 'query',
    name: String(operation.name?.value ?? ''),
    rootFields: fieldsOf(operation.selectionSet.selections).map((field) => field.name.value),
    selectedFields: namesBelow(operation.selectionSet.selections, fragments),
  }));
}

function asDocument(value: unknown): DocumentNode | null {
  if (value === null || typeof value !== 'object') return null;
  return 'kind' in (value as DocumentNode) ? (value as DocumentNode) : null;
}

function operationDefinitions(document: DocumentNode): OperationDefinitionNode[] {
  return document.definitions.filter(
    (definition): definition is OperationDefinitionNode =>
      definition.kind === 'OperationDefinition' && (definition.operation === 'query' || definition.operation === 'mutation'),
  );
}

function fragmentsOf(document: DocumentNode): Map<string, FragmentDefinitionNode> {
  return new Map(
    document.definitions.filter((definition) => definition.kind === 'FragmentDefinition').map((definition) => [String(definition.name.value), definition]),
  );
}

function fieldsOf(selections: readonly SelectionNode[]): FieldNode[] {
  return selections.filter((selection): selection is FieldNode => selection.kind === 'Field');
}

/** Every field name below a selection set, to any depth, resolving fragment spreads. */
function namesBelow(selections: readonly SelectionNode[], fragments: ReadonlyMap<string, FragmentDefinitionNode>, seen: ReadonlySet<string> = new Set()): string[] {
  return selections.flatMap((selection) => namesOf(selection, fragments, seen));
}

function namesOf(
  selection: SelectionNode,
  fragments: ReadonlyMap<string, FragmentDefinitionNode>,
  seen: ReadonlySet<string>,
): string[] {
  if (selection.kind === 'FragmentSpread') return namesOfSpread(selection.name.value, fragments, seen);
  if (selection.kind === 'InlineFragment') return namesBelow(selection.selectionSet.selections, fragments, seen);
  const nested = selection.selectionSet === undefined ? [] : namesBelow(selection.selectionSet.selections, fragments, seen);
  return [selection.name.value, ...nested];
}

function namesOfSpread(name: string, fragments: ReadonlyMap<string, FragmentDefinitionNode>, seen: ReadonlySet<string>): string[] {
  const fragment = fragments.get(name);
  if (fragment === undefined || seen.has(name)) return [];
  return namesBelow(fragment.selectionSet.selections, fragments, new Set([...seen, name]));
}

const OPERATIONS = operationsOf({ ...frontendDocuments, ...publicDocuments });

/** The GraphQL constants one source file imports from the frontend document module. */
function importedGraphqlConstants(source: string): string[] {
  const names: string[] = [];
  for (const statement of source.matchAll(/import\s*\{([^}]*)\}\s*from\s*['"][^'"]*lib\/graphql['"]/g)) {
    for (const clause of statement[1].split(',')) {
      const name = clause.trim().split(/\s+as\s+/)[0].trim();
      if (/^[A-Z][A-Z0-9_]*$/.test(name)) names.push(name);
    }
  }
  return names;
}

/** One operation a reporting screen can issue, with the file that can issue it. */
interface IssuedRead {
  file: string;
  operation: FrontendOperation;
}

/** Every operation the reporting surface can put on the wire. */
function issuedReads(files: readonly string[]): IssuedRead[] {
  const reads: IssuedRead[] = [];
  for (const file of files) {
    for (const constant of importedGraphqlConstants(readFileSync(file, 'utf8'))) {
      const operation = OPERATIONS.get(constant);
      if (operation !== undefined) reads.push({ file: relative(FRONTEND, file), operation });
    }
  }
  return reads;
}

/** A read outside the raw-data list, in the words a reviewer needs. */
function readListOffenders(reads: readonly IssuedRead[]): string[] {
  return reads
    .filter((read) => read.operation.operation === 'query')
    .filter((read) => !read.operation.rootFields.every((root) => RAW_DATA_READS.has(root) || IDENTITY_READS.has(root) || QR_URL_FIELDS.has(root)))
    .map((read) => `${read.file} reads ${read.operation.rootFields.join(',')}`);
}

/** A mutation that is report-shaped, which no screen next to a report may call. */
function mutationOffenders(reads: readonly IssuedRead[]): string[] {
  return reads
    .filter((read) => read.operation.operation === 'mutation')
    .filter((read) => SERVER_REPORT_OPERATION.test(read.operation.name) || read.operation.rootFields.some((root) => SERVER_REPORT_OPERATION.test(root)))
    .map((read) => `${read.file} calls ${read.operation.name}`);
}

/** A selection set that asked for a field able to carry a served document. */
function servedFieldOffenders(reads: readonly IssuedRead[]): string[] {
  return reads.flatMap((read) =>
    read.operation.selectedFields
      .filter((field) => SERVED_ARTIFACT_FIELD.test(field))
      .map((field) => `${read.file} selects ${field} from ${read.operation.name}`),
  );
}

// ---------------------------------------------------------------------------

describe('the reporting screens read facts, not artifacts (§7.5.5)', () => {
  const files = reportingFiles();
  const reads = issuedReads(files);

  it('the reporting surface was found, so the checks below are not vacuous', () => {
    expect(files.map((file) => relative(FRONTEND, file))).toEqual(
      expect.arrayContaining([
        'src/pages/InventoryReportPage.tsx',
        'src/pages/WeOweReportPage.tsx',
        'src/pages/ShowSellReportPage.tsx',
        'src/pages/ScoutReportPage.tsx',
        'src/pages/SellerReportPage.tsx',
      ]),
    );
    expect(reads.length, 'the capture found the reporting reads themselves').toBeGreaterThan(20);
  });

  it('every read a reporting screen can issue is on the raw-data read list', () => {
    expect(readListOffenders(reads), 'a reporting screen reads outside the raw-data list').toEqual([]);
    expect([...new Set(reads.map((read) => read.operation.name))]).toEqual(
      expect.arrayContaining(['GetInventoryPositions', 'ListUnitCampaignOrderLines', 'ListWeOweObligations', 'GetSignupCalendarData']),
    );
  });

  it('no reporting screen calls a report-shaped mutation', () => {
    expect(mutationOffenders(reads), 'a report screen reached a report-shaped endpoint').toEqual([]);
  });

  it('no reporting read asks for a field that could carry a served document', () => {
    expect(servedFieldOffenders(reads), 'a reporting read selected an artifact field').toEqual([]);
  });

  it('the calendar read asks for ICS inputs as facts, and no file, URL, or notification', () => {
    const calendar = OPERATIONS.get('GET_SIGNUP_CALENDAR_DATA');
    expect(calendar, 'the ICS input read exists').toBeDefined();
    expect(calendar?.rootFields).toEqual(['showAndSellSignupCalendarData']);
    const fields = new Set(calendar?.selectedFields ?? []);
    for (const wanted of ['timezone', 'slotStartAt', 'slotEndAt', 'locationName', 'address', 'slotLabel']) {
      expect(fields, `the ICS input read carries ${wanted}`).toContain(wanted);
    }
    expect([...fields].filter((field) => SERVED_ARTIFACT_FIELD.test(field)), 'a served artifact field').toEqual([]);
    expect([...fields].filter((field) => /(?:send|notify|notification|notified)/i.test(field)), 'a notification field').toEqual([]);
  });
});

describe('the client holds no served-artifact surface (§7.5.5)', () => {
  it('the frontend names no ReportDownload type, S3 client, or served artifact path', () => {
    const offenders = walk(join(FRONTEND, 'src'), ['.ts', '.tsx'])
      .filter((file) => !file.endsWith(join('types', 'graphql-generated.ts')))
      .flatMap(artifactSurfaceOf);
    expect(offenders, 'a frontend module reaches for a served artifact').toEqual([]);
  });

  it('no operation anywhere in the frontend is a report, document, export, or calendar endpoint', () => {
    const offenders = [...OPERATIONS.values()].flatMap((operation) => serverReportOffenders(operation));
    expect(offenders, 'the frontend calls a server-side report path').toEqual([]);
  });

  it('the workbook library stays out of the shipped bundle until a download is asked for', () => {
    const writer = readFileSync(join(FRONTEND, 'src', 'lib', 'reportXlsx.ts'), 'utf8');
    expect(writer, 'the workbook writer loads its library dynamically').toMatch(/await import\('xlsx'\)/);
    expect(writer, 'and never statically').not.toMatch(/^import .*from 'xlsx'/m);
  });
});

describe('nothing outside the browser produces the artifact (§7.5.5)', () => {
  it('no frontend or tooling dependency is a document converter or a report service', () => {
    expect(dependencyOffenders(), 'a dependency could turn a report into a served document').toEqual([]);
  });

  it('only the QR store hands out a pre-signed object, and no Lambda writes a document', () => {
    expect(backendArtifactOffenders(), 'the backend produces or hands out an artifact').toEqual([]);
  });

  it('the IaC writes no report object into the bucket', () => {
    expect(iacArtifactOffenders(), 'a deployed stack writes a report artifact to S3').toEqual([]);
  });

  it('the schema still carries no report endpoint outside the two legacy paths', () => {
    expect(schemaReportOffenders(), 'the SDL exposes a new server report path').toEqual([]);
  });
});

// ---------------------------------------------------------------------------
// The offender collectors. Each names the file and the offense, so a failure reads
// as a finding rather than as an empty-array assertion.
// ---------------------------------------------------------------------------

/** The payment QR GET is the one download the client may name; it is not a report. */
const ALLOWED_QR_OPERATIONS = new Set(['UnitPaymentMethodQrDownloadUrl']);

/** What one operation contributes to the served-artifact surface, QR URLs excepted. */
function serverReportOffenders(operation: FrontendOperation): string[] {
  const named = SERVER_REPORT_OPERATION.test(operation.name) && !ALLOWED_QR_OPERATIONS.has(operation.name);
  const roots = operation.rootFields.filter((root) => !QR_URL_FIELDS.has(root) && SERVER_REPORT_OPERATION.test(root));
  return [...(named ? [`${operation.operation} ${operation.name}`] : []), ...roots.map((root) => `${operation.name} reads ${root}`)];
}

/** What one frontend file contributes to the served-artifact surface. */
function artifactSurfaceOf(file: string): string[] {
  const source = readFileSync(file, 'utf8');
  const where = relative(FRONTEND, file);
  const offenders: string[] = [];
  if (/\bReportDownload\b/.test(source)) offenders.push(`${where}: ReportDownload`);
  if (/from ['"](?:@aws-sdk\/client-s3|aws-sdk)['"]/.test(source)) offenders.push(`${where}: the S3 SDK`);
  for (const literal of source.matchAll(/[`"']([^`"']*\/[^`"'?#\s]*\.(?:pdf|ics|xlsx|csv|html?)(?:[?#][^`"'\s]*)?)[`"']/gi)) {
    offenders.push(`${where}: ${String(literal[1])}`);
  }
  return offenders;
}

/** A dependency that could render or convert a document for the browser. */
const CONVERTER_DEPENDENCY = /(pdf|docx|pptx|wkhtml|puppeteer|chromium|headless|render-service|convertapi|cloudconvert|excel4js|google-docs|office)/i;

function dependencyOffenders(): string[] {
  const offenders: string[] = [];
  for (const manifest of ['package.json', join('frontend', 'package.json')]) {
    for (const [name, version] of manifestDependencies(join(REPO, manifest))) {
      // `xlsx` is the pinned client-side writer the browser itself runs; any other
      // name that says document, converter, or headless browser is a server path.
      if (name === 'xlsx') continue;
      if (CONVERTER_DEPENDENCY.test(name)) offenders.push(`${manifest}: ${name}@${String(version)}`);
    }
  }
  return offenders;
}

function manifestDependencies(path: string): [string, string][] {
  const parsed = JSON.parse(readFileSync(path, 'utf8')) as {
    dependencies?: Record<string, string>;
    devDependencies?: Record<string, string>;
  };
  return Object.entries({ ...parsed.dependencies, ...parsed.devDependencies });
}

/** The one place a pre-signed object URL is legitimate: the payment QR image store. */
const QR_OBJECT_STORE = new Set([join('src', 'utils', 'qr_objects.py'), join('src', 'utils', 'payment_methods.py')]);

/** A Python module that produces a document, or hands out an object URL. */
function backendArtifactOffenders(): string[] {
  const offenders: string[] = [];
  for (const file of walk(join(REPO, 'src'), ['.py'])) {
    const source = readFileSync(file, 'utf8');
    const where = relative(REPO, file);
    if (/(text\/html|application\/pdf|text\/calendar|application\/vnd\.openxmlformats)/.test(source)) offenders.push(`${where}: a served document content type`);
    if (/\bgenerate_presigned_url\b/.test(source) && !QR_OBJECT_STORE.has(where)) offenders.push(`${where}: a pre-signed object URL`);
  }
  return offenders;
}

/** An IaC `aws_s3_object` whose key says report, or names an artifact file. */
function iacArtifactOffenders(): string[] {
  const offenders: string[] = [];
  for (const file of walk(join(REPO, 'tofu'), ['.tf'])) {
    for (const block of readFileSync(file, 'utf8').matchAll(/resource\s+"aws_s3_object"\s+"(\w+)"([\s\S]*?)\n\}/g)) {
      if (/\/reports?\/|\.(?:pdf|ics|xlsx|csv)"/.test(block[2])) offenders.push(`${relative(REPO, file)}: ${block[1]}`);
    }
  }
  return offenders;
}

/** A `Query`/`Mutation` field that would be a new server report path. */
function schemaReportOffenders(): string[] {
  const schema = readFileSync(join(REPO, 'tofu', 'application', 'schema', 'schema.graphql'), 'utf8');
  const offenders: string[] = [];
  for (const root of ['Query', 'Mutation']) {
    for (const name of rootFieldNames(schema, root)) {
      if (!SCHEMA_ALLOWED_NAMES.has(name) && SERVER_REPORT_OPERATION.test(name)) offenders.push(`${root}.${name}`);
    }
  }
  return offenders;
}

/** The two legacy campaign-report reads the migration keeps, and the payment QR GET. */
const SCHEMA_ALLOWED_NAMES = new Set(['getUnitReport', 'unitPaymentMethodQrDownloadUrl']);

function rootFieldNames(schema: string, root: string): string[] {
  const block = new RegExp(`^type ${root} \\{([\\s\\S]*?)^}`, 'm').exec(schema);
  if (block === null) return [];
  return [...block[1].matchAll(/^ {2}([a-zA-Z][A-Za-z0-9_]*)\s*\(/gm)].map((match) => match[1]);
}
