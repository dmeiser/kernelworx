
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { createElement, type ReactElement } from 'react';
import { ApolloClient, ApolloLink, InMemoryCache, Observable, gql, type FetchResult } from '@apollo/client';
import { ApolloProvider, useApolloClient } from '@apollo/client/react';
import { render, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import {
  parse,
  type DocumentNode,
  type FieldNode,
  type FragmentDefinitionNode,
  type OperationDefinitionNode,
  type SelectionNode,
} from 'graphql';
import * as frontendDocuments from '../src/lib/graphql';
import * as publicDocuments from '../src/lib/publicOrderGraphQL';
import { InventoryReportPage } from '../src/pages/InventoryReportPage';
import { ScoutReportPage } from '../src/pages/ScoutReportPage';
import { SellerReportPage } from '../src/pages/SellerReportPage';
import { ShowSellReportPage } from '../src/pages/ShowSellReportPage';
import { WeOweReportPage } from '../src/pages/WeOweReportPage';
import { campaignFixture, catalogViewFixture, membershipFixture, scoutProfileFixture, unitFixture } from './helpers/unitFixtures';

const FRONTEND = process.cwd();
const REPO = join(FRONTEND, '..');

const REPORTING_SEAM = /useReportScreen|ReportControls|writeReportArtifact|useReportArtifacts|reportPrintHtml|buildSalesSheetHtml|buildPaymentHelpHtml|downloadInvite|attachQrImages/;

const SERVED_ARTIFACT_FIELD = /(Url$|(^|_)(file|html|pdf|ics|csv|xlsx|document|attachment)(_|$))/i;

const SERVER_REPORT_OPERATION =
  /(pdf|xls|xlsx|csv|spreadsheet|workbook|export|render|convert|attachment|download|document|html|calendar(?:File|Download)|(^|[^a-z0-9])ics([^a-z0-9]|$))/i;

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

const IDENTITY_READS = new Set(['listMyProfiles', 'myProfiles', 'listMyShares', 'listCampaignsByProfile', 'getMyAccount']);

const QR_URL_FIELDS = new Set(['unitPaymentMethodQrDownloadUrl', 'downloadUrl']);

function walk(dir: string, extensions: readonly string[]): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full, extensions));
    else if (extensions.some((extension) => full.endsWith(extension))) out.push(full);
  }
  return out;
}

function crossesSeam(file: string): boolean {
  if (/\.test\.tsx?$/.test(file)) return false;
  return REPORTING_SEAM.test(readFileSync(file, 'utf8'));
}

function reportingFiles(): string[] {
  const sourceDirs = ['src/pages', 'src/components', 'src/hooks', 'src/lib'];
  return sourceDirs
    .flatMap((dir) => walk(join(FRONTEND, dir), ['.ts', '.tsx']))
    .filter(crossesSeam)
    .sort();
}

interface FrontendOperation {
  constant: string;
  operation: 'query' | 'mutation';
  name: string;
  rootFields: string[];
  selectedFields: string[];
}

function operationsOf(module: Record<string, unknown>): Map<string, FrontendOperation> {
  const out = new Map<string, FrontendOperation>();
  for (const [constant, value] of Object.entries(module)) {
    for (const operation of operationsIn(constant, value)) out.set(constant, operation);
  }
  return out;
}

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

interface IssuedRead {
  file: string;
  operation: FrontendOperation;
}

const REPORT_UNIT_ID = 'UNIT-stage7';
const REPORT_CAMPAIGN_ID = 'UNITCAMP-stage7';
const REPORT_EVENT_ID = 'SS-stage7';
const REPORT_PROFILE_ID = 'PROFILE#devon';
const REPORT_SCOUT_CAMPAIGN_ID = 'CAMPAIGN#devon';

function emptyConnection<T>(typename: string, items: readonly T[] = []) {
  return {
    __typename: typename,
    items,
    pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
  };
}

const REPORT_RESPONSE_BUILDERS: Record<string, () => FetchResult['data']> = {
  GetUnit: () => ({ unit: unitFixture({ unitId: REPORT_UNIT_ID }) }),
  GetUnitCampaign: () => ({ unitCampaign: campaignFixture({ unitId: REPORT_UNIT_ID, unitCampaignId: REPORT_CAMPAIGN_ID }) }),
  GetUnitCampaignCatalog: () => ({ unitCampaignCatalog: catalogViewFixture() }),
  ListUnitCampaignRoster: () => ({
    unitCampaignRoster: emptyConnection('UnitCampaignMembershipConnection', [
      membershipFixture({
        unitId: REPORT_UNIT_ID,
        unitCampaignId: REPORT_CAMPAIGN_ID,
        profileId: REPORT_PROFILE_ID,
        campaignId: REPORT_SCOUT_CAMPAIGN_ID,
      }),
    ]),
  }),
  GetInventoryPositions: () => ({ inventoryPositions: emptyConnection('InventoryPositionConnection') }),
  GetScoutCustodyBalances: () => ({ scoutCustodyBalances: emptyConnection('ScoutCustodyBalanceConnection') }),
  ListEventInventoryAllocations: () => ({ eventInventoryAllocations: emptyConnection('ShowAndSellAllocationConnection') }),
  ListUnitCampaignOrderLines: () => ({ unitCampaignOrderLines: emptyConnection('AdminOrderLineFactConnection') }),
  ListUnitCampaignCreditAllocations: () => ({ unitCampaignCreditAllocations: emptyConnection('SellerCreditRowConnection') }),
  ListWeOweObligations: () => ({
    weOweObligations: emptyConnection('WeOweObligationConnection', [weOweFixture()]),
  }),
  GetWeOweObligation: () => ({
    weOweObligation: {
      __typename: 'WeOweObligationDetail',
      obligation: weOweFixture(),
      fulfillments: [],
    },
  }),
  GetShowAndSell: () => ({
    showAndSell: {
      __typename: 'ShowAndSellAdmin',
      showAndSellId: REPORT_EVENT_ID,
      unitId: REPORT_UNIT_ID,
      unitCampaignId: REPORT_CAMPAIGN_ID,
      locationName: 'Firehouse',
      address: null,
      startAt: '2026-03-07T18:00:00Z',
      endAt: '2026-03-07T21:00:00Z',
      status: 'ENDED',
      splitMethod: 'TIME_WORKED',
      weOweEnabled: true,
      productIds: ['PROD#cheese'],
      allocations: [],
      slots: [],
      version: 1,
      createdAt: '2026-03-01T15:00:00Z',
      updatedAt: '2026-03-07T18:00:00Z',
      createdByAccountId: 'account#admin',
      updatedByAccountId: 'account#admin',
      cancelledByAccountId: null,
      cancelledAt: null,
      cancellationReason: null,
    },
  }),
  ListShowAndSellFinalizations: () => ({
    showAndSellFinalizations: emptyConnection('ShowAndSellFinalizationSummaryConnection'),
  }),
  GetShowAndSellFinalizationPreview: () => ({
    showAndSellFinalizationPreview: {
      __typename: 'ShowAndSellFinalizationPreview',
      showAndSellId: REPORT_EVENT_ID,
      unitCampaignId: REPORT_CAMPAIGN_ID,
      eventVersion: 1,
      splitMethod: 'TIME_WORKED',
      canFinalize: true,
      blockingReasons: [],
      totalCashCents: 0,
      totalElectronicCents: 0,
      totalCollectedCents: 0,
      totalSalesCents: 0,
      totalWeOweCents: 0,
      totalPendingCashCents: 0,
      totalPendingElectronicCents: 0,
      totalMinutes: 0,
      totalAllocatedCents: 0,
      remainingRemainderCents: 0,
      baseAllocations: [],
      returnLines: [],
      workSnapshots: [],
      saleCount: 0,
      voidedSaleCount: 0,
      openWeOweCount: 0,
    },
  }),
  ListShowAndSellSales: () => ({ showAndSellSales: emptyConnection('ShowAndSellSaleConnection') }),
  ListShowAndSellSignups: () => ({ showAndSellSignups: emptyConnection('ShowAndSellSignupConnection') }),
  ListMyProfiles: () => ({
    listMyProfiles: {
      __typename: 'SellerProfilePage',
      profiles: [
        scoutProfileFixture({
          profileId: REPORT_PROFILE_ID,
          latestCampaign: {
            __typename: 'Campaign',
            campaignId: REPORT_SCOUT_CAMPAIGN_ID,
            campaignName: 'Devon 2026',
            campaignYear: 2026,
            isActive: true,
          },
        }),
      ],
      nextToken: null,
    },
  }),
  ListMyShares: () => ({ listMyShares: [] }),
  ListCampaignsByProfile: () => ({
    listCampaignsByProfile: {
      __typename: 'CampaignPage',
      campaigns: [
        {
          __typename: 'Campaign',
          campaignId: REPORT_SCOUT_CAMPAIGN_ID,
          profileId: REPORT_PROFILE_ID,
          campaignName: 'Devon 2026',
          campaignYear: 2026,
          startDate: '2026-01-01',
          endDate: '2026-12-31',
          catalogId: 'CATALOG#popcorn-2026',
          unitType: 'Pack',
          unitNumber: 3149,
          city: 'Springfield',
          state: 'IL',
          shareWithUnit: true,
          isActive: true,
          unitCampaignId: REPORT_CAMPAIGN_ID,
          createdAt: '2026-01-02T15:00:00Z',
          updatedAt: '2026-01-02T15:00:00Z',
        },
      ],
      nextToken: null,
    },
  }),
  MyScoutCustodyScopes: () => ({
    myScoutCustodyScopes: [
      {
        __typename: 'ScoutCustodyScope',
        unitCampaignId: REPORT_CAMPAIGN_ID,
        unitDisplayName: 'Pack 3149',
        campaignName: 'Fall Popcorn',
        campaignYear: 2026,
        campaignId: REPORT_SCOUT_CAMPAIGN_ID,
      },
    ],
  }),
  MyScoutCustody: () => ({ myScoutCustody: emptyConnection('ScoutCustodyBalanceConnection') }),
  ListScoutCampaignOrderLines: () => ({ scoutCampaignOrderLines: emptyConnection('ParticipantOrderLineFactConnection') }),
  ListScoutCampaignCreditAllocations: () => ({
    scoutCampaignCreditAllocations: emptyConnection('ParticipantSalesCreditConnection'),
  }),
  ListScoutCampaignPendingAllocations: () => ({
    scoutCampaignPendingAllocations: emptyConnection('ParticipantPendingAllocationConnection'),
  }),
};

function weOweFixture() {
  return {
    __typename: 'WeOweObligation',
    weOweId: 'WEOWE-stage7',
    unitCampaignId: REPORT_CAMPAIGN_ID,
    showAndSellId: REPORT_EVENT_ID,
    saleId: 'SALE-stage7',
    lineItemId: 'LINE-stage7',
    buyerName: 'Rosa Buyer',
    productId: 'PROD#cheese',
    productNameSnapshot: 'Cheese',
    originalQty: 2,
    fulfilledQty: 1,
    cancelledQty: 0,
    reservedQty: 0,
    remainingQty: 1,
    uncoveredQty: 0,
    valueCentsSnapshot: 2000,
    status: 'OPEN',
    closeReason: null,
    version: 1,
    createdAt: '2026-01-05T15:00:00Z',
    closedAt: null,
  };
}

function reportResponseData(operation: ApolloLink.Operation): FetchResult['data'] {
  const build = operation.operationName ? REPORT_RESPONSE_BUILDERS[operation.operationName] : undefined;
  return build ? build() : {};
}

async function captureApolloOperations(
  source: string,
  element: ReactElement,
  waitForNames: readonly string[] = [],
  responder: (operation: ApolloLink.Operation) => FetchResult['data'] = reportResponseData,
): Promise<IssuedRead[]> {
  const captured: IssuedRead[] = [];
  const link = new ApolloLink((operation) => {
    const label = operation.operationName || 'AnonymousOperation';
    for (const parsed of operationsIn(label, operation.query)) {
      captured.push({ file: source, operation: parsed });
    }
    return new Observable((observer) => {
      observer.next({ data: responder(operation) });
      observer.complete();
    });
  });
  const client = new ApolloClient({
    link,
    cache: new InMemoryCache(),
    defaultOptions: {
      watchQuery: { fetchPolicy: 'no-cache' },
      query: { fetchPolicy: 'no-cache' },
    },
  });

  const view = render(createElement(ApolloProvider, { client, children: element }));
  try {
    if (waitForNames.length > 0) {
      await waitFor(() => {
        const seen = new Set(captured.map((entry) => entry.operation.name));
        for (const wanted of waitForNames) {
          expect(seen, `${source} dispatched ${wanted}`).toContain(wanted);
        }
      });
    }
    await new Promise((resolve) => setTimeout(resolve, 25));
  } finally {
    view.unmount();
    await client.clearStore();
  }
  return captured;
}

interface ReportScreenMount {
  source: string;
  initialEntry: string;
  path: string;
  element: ReactElement;
  waitForOperations: readonly string[];
}

function reportScreenMounts(): ReportScreenMount[] {
  return [
    {
      source: 'src/pages/InventoryReportPage.tsx',
      initialEntry: `/units/${REPORT_UNIT_ID}/campaigns/${REPORT_CAMPAIGN_ID}/reports/inventory`,
      path: '/units/:unitId/campaigns/:unitCampaignId/reports/inventory',
      element: createElement(InventoryReportPage),
      waitForOperations: [
        'GetUnitCampaign',
        'GetUnit',
        'GetUnitCampaignCatalog',
        'ListUnitCampaignRoster',
        'GetInventoryPositions',
        'GetScoutCustodyBalances',
        'ListEventInventoryAllocations',
        'ListUnitCampaignOrderLines',
        'ListWeOweObligations',
      ],
    },
    {
      source: 'src/pages/WeOweReportPage.tsx',
      initialEntry: `/units/${REPORT_UNIT_ID}/campaigns/${REPORT_CAMPAIGN_ID}/reports/we-owe`,
      path: '/units/:unitId/campaigns/:unitCampaignId/reports/we-owe',
      element: createElement(WeOweReportPage),
      waitForOperations: ['GetUnitCampaign', 'GetUnitCampaignCatalog', 'ListWeOweObligations', 'GetWeOweObligation'],
    },
    {
      source: 'src/pages/SellerReportPage.tsx',
      initialEntry: `/units/${REPORT_UNIT_ID}/campaigns/${REPORT_CAMPAIGN_ID}/reports/sellers`,
      path: '/units/:unitId/campaigns/:unitCampaignId/reports/sellers',
      element: createElement(SellerReportPage),
      waitForOperations: [
        'GetUnitCampaign',
        'ListUnitCampaignRoster',
        'ListUnitCampaignOrderLines',
        'ListUnitCampaignCreditAllocations',
        'ListScoutCampaignPendingAllocations',
      ],
    },
    {
      source: 'src/pages/ShowSellReportPage.tsx',
      initialEntry: `/units/${REPORT_UNIT_ID}/campaigns/${REPORT_CAMPAIGN_ID}/show-sell/${REPORT_EVENT_ID}/report`,
      path: '/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId/report',
      element: createElement(ShowSellReportPage),
      waitForOperations: ['GetUnitCampaign', 'GetShowAndSell', 'ListShowAndSellFinalizations'],
    },
    {
      source: 'src/pages/ScoutReportPage.tsx',
      initialEntry: `/scout/report/${encodeURIComponent(REPORT_PROFILE_ID)}`,
      path: '/scout/report/:profileId',
      element: createElement(ScoutReportPage),
      waitForOperations: [
        'ListMyProfiles',
        'ListMyShares',
        'ListCampaignsByProfile',
        'MyScoutCustodyScopes',
        'MyScoutCustody',
        'ListScoutCampaignOrderLines',
        'ListScoutCampaignCreditAllocations',
        'ListScoutCampaignPendingAllocations',
      ],
    },
  ];
}

async function captureReportScreenOperations(): Promise<IssuedRead[]> {
  const captured: IssuedRead[] = [];
  for (const mount of reportScreenMounts()) {
    const router = createElement(
      MemoryRouter,
      { initialEntries: [mount.initialEntry] },
      createElement(Routes, null, createElement(Route, { path: mount.path, element: mount.element })),
    );
    captured.push(...(await captureApolloOperations(mount.source, router, mount.waitForOperations)));
  }
  return captured;
}

function readListOffenders(reads: readonly IssuedRead[]): string[] {
  return reads
    .filter((read) => read.operation.operation === 'query')
    .filter((read) => !read.operation.rootFields.every((root) => RAW_DATA_READS.has(root) || IDENTITY_READS.has(root) || QR_URL_FIELDS.has(root)))
    .map((read) => `${read.file} reads ${read.operation.rootFields.join(',')}`);
}

function mutationOffenders(reads: readonly IssuedRead[]): string[] {
  return reads
    .filter((read) => read.operation.operation === 'mutation')
    .filter((read) => SERVER_REPORT_OPERATION.test(read.operation.name) || read.operation.rootFields.some((root) => SERVER_REPORT_OPERATION.test(root)))
    .map((read) => `${read.file} calls ${read.operation.name}`);
}

function servedFieldOffenders(reads: readonly IssuedRead[]): string[] {
  return reads.flatMap((read) =>
    read.operation.selectedFields
      .filter((field) => SERVED_ARTIFACT_FIELD.test(field))
      .map((field) => `${read.file} selects ${field} from ${read.operation.name}`),
  );
}

describe('the reporting screens read facts, not artifacts (§7.5.5)', () => {
  const files = reportingFiles();
  let capturedPromise: Promise<IssuedRead[]> | null = null;

  function ensureCaptured(): Promise<IssuedRead[]> {
    capturedPromise ??= captureReportScreenOperations();
    return capturedPromise;
  }

  it('the reporting surface was found, so the checks below are not vacuous', async () => {
    const captured = await ensureCaptured();
    expect(files.map((file) => relative(FRONTEND, file))).toEqual(
      expect.arrayContaining([
        'src/pages/InventoryReportPage.tsx',
        'src/pages/WeOweReportPage.tsx',
        'src/pages/ShowSellReportPage.tsx',
        'src/pages/ScoutReportPage.tsx',
        'src/pages/SellerReportPage.tsx',
      ]),
    );
    expect(captured.length, 'the Apollo link capture found the reporting operations themselves').toBeGreaterThan(15);
  });

  it('every read a reporting screen actually issues through Apollo is on the raw-data read list', async () => {
    const captured = await ensureCaptured();
    expect(readListOffenders(captured), 'a reporting screen reads outside the raw-data list').toEqual([]);
    expect([...new Set(captured.map((read) => read.operation.name))]).toEqual(
      expect.arrayContaining(['GetInventoryPositions', 'ListUnitCampaignOrderLines', 'ListWeOweObligations', 'GetWeOweObligation']),
    );
  });

  it('no reporting screen calls a report-shaped mutation', async () => {
    const captured = await ensureCaptured();
    expect(mutationOffenders(captured), 'a report screen reached a report-shaped endpoint').toEqual([]);
  });

  it('no reporting read asks for a field that could carry a served document', async () => {
    const captured = await ensureCaptured();
    expect(servedFieldOffenders(captured), 'a reporting read selected an artifact field').toEqual([]);
  });

  it('catches forbidden operations issued through a delegated helper and separate inline document', async () => {
    const inlineExportQuery = gql`
      query DelegatedReportRead {
        exportReportPdf {
          downloadUrl
        }
      }
    `;
    const inlineExportMutation = gql`
      mutation DelegatedReportExport {
        renderWorkbook
      }
    `;
    async function delegatedHelper(client: ApolloClient): Promise<void> {
      await client.query({ query: inlineExportQuery, fetchPolicy: 'no-cache' });
      await client.mutate({ mutation: inlineExportMutation });
    }
    function DelegatedPage() {
      const client = useApolloClient();
      void delegatedHelper(client);
      return null;
    }

    const captured = await captureApolloOperations(
      'src/pages/DelegatedProbePage.tsx',
      createElement(DelegatedPage),
      ['DelegatedReportRead', 'DelegatedReportExport'],
      () => ({ exportReportPdf: { downloadUrl: 'https://example.invalid/report.pdf' }, renderWorkbook: true }),
    );
    expect(readListOffenders(captured)).toEqual(['src/pages/DelegatedProbePage.tsx reads exportReportPdf']);
    expect(servedFieldOffenders(captured)).toEqual([
      'src/pages/DelegatedProbePage.tsx selects downloadUrl from DelegatedReportRead',
    ]);
    expect(mutationOffenders(captured)).toEqual(['src/pages/DelegatedProbePage.tsx calls DelegatedReportExport']);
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

  it('catches argument-free and extended root fields in the schema AST', () => {
    const syntheticSchema = `
      type Query {
        downloadReportCsv: String
        listUnits: [String!]!
      }
      extend type Query {
        renderXlsx: String
      }
      type Mutation {
        exportPdf: Boolean
      }
    `;
    expect(schemaReportOffenders(syntheticSchema)).toEqual([
      'Query.downloadReportCsv',
      'Query.renderXlsx',
      'Mutation.exportPdf',
    ]);
  });
});

const ALLOWED_QR_OPERATIONS = new Set(['UnitPaymentMethodQrDownloadUrl']);

function serverReportOffenders(operation: FrontendOperation): string[] {
  const named = SERVER_REPORT_OPERATION.test(operation.name) && !ALLOWED_QR_OPERATIONS.has(operation.name);
  const roots = operation.rootFields.filter((root) => !QR_URL_FIELDS.has(root) && SERVER_REPORT_OPERATION.test(root));
  return [...(named ? [`${operation.operation} ${operation.name}`] : []), ...roots.map((root) => `${operation.name} reads ${root}`)];
}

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

const CONVERTER_DEPENDENCY = /(pdf|docx|pptx|wkhtml|puppeteer|chromium|headless|render-service|convertapi|cloudconvert|excel4js|google-docs|office)/i;

function dependencyOffenders(): string[] {
  const offenders: string[] = [];
  for (const manifest of ['package.json', join('frontend', 'package.json')]) {
    for (const [name, version] of manifestDependencies(join(REPO, manifest))) {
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

const QR_OBJECT_STORE = new Set([join('src', 'utils', 'qr_objects.py'), join('src', 'utils', 'payment_methods.py')]);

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

function iacArtifactOffenders(): string[] {
  const offenders: string[] = [];
  for (const file of walk(join(REPO, 'tofu'), ['.tf'])) {
    for (const block of readFileSync(file, 'utf8').matchAll(/resource\s+"aws_s3_object"\s+"(\w+)"([\s\S]*?)\n\}/g)) {
      if (/\/reports?\/|\.(?:pdf|ics|xlsx|csv)"/.test(block[2])) offenders.push(`${relative(REPO, file)}: ${block[1]}`);
    }
  }
  return offenders;
}

function schemaReportOffenders(
  schema: string = readFileSync(join(REPO, 'tofu', 'application', 'schema', 'schema.graphql'), 'utf8'),
): string[] {
  return ['Query', 'Mutation'].flatMap((root) =>
    rootFieldNames(schema, root)
      .filter((name) => !SCHEMA_ALLOWED_NAMES.has(name) && SERVER_REPORT_OPERATION.test(name))
      .map((name) => `${root}.${name}`),
  );
}

const SCHEMA_ALLOWED_NAMES = new Set(['getUnitReport', 'unitPaymentMethodQrDownloadUrl']);

function isRootTypeDefinition(
  definition: DocumentNode['definitions'][number],
  root: string,
): definition is Extract<DocumentNode['definitions'][number], { kind: 'ObjectTypeDefinition' | 'ObjectTypeExtension' }> {
  return (
    (definition.kind === 'ObjectTypeDefinition' || definition.kind === 'ObjectTypeExtension') &&
    definition.name.value === root
  );
}

function rootFieldNames(schema: string, root: string): string[] {
  return parse(schema)
    .definitions.filter((definition) => isRootTypeDefinition(definition, root))
    .flatMap((definition) => (definition.fields ?? []).map((field) => field.name.value));
}
