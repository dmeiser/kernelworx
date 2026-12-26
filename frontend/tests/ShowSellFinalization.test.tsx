
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GraphQLError } from 'graphql';
import { MockedProvider } from '@apollo/client/testing/react';
import {
  FINALIZE_SHOW_AND_SELL,
  GET_SHOW_AND_SELL_FINALIZATION,
  GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_SHOW_AND_SELL_FINALIZATIONS,
  LIST_UNIT_CAMPAIGN_ROSTER,
  REOPEN_SHOW_AND_SELL,
  UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
} from '../src/lib/graphql';
import { FinalizationPanel } from '../src/components/showSell/FinalizationPanel';
import { savedPictureOf, write } from '../src/components/showSell/finalizationModel';
import { SHOW_AND_SELL_PAGE_SIZE } from '../src/lib/showSell';
import { UNIT_PAGE_SIZE } from '../src/lib/units';
import { clearField, focusByTab, scrollContainerOf, typeInto, withViewport } from './helpers/unitUi';
import type {
  GqlFinalizationBaseAllocationFieldsFragment,
  GqlFinalizationPreviewFieldsFragment,
  GqlFinalizationReturnLineFieldsFragment,
  GqlFinalizationStatus,
  GqlShowAndSellAdminFieldsFragment,
  GqlShowAndSellFinalizationFieldsFragment,
  GqlShowAndSellFinalizationSummaryFieldsFragment,
} from '../src/types/graphql-generated';

const UC = 'UNITCAMP#pack-3149-fall';
const SSE = 'SSE#rounding-garage';
const UNIT = 'UNIT#pack-3149';
const ZONE = 'America/Denver';
const CARAMEL = 'PROD#caramel';
const AVERY = 'PROFILE#avery';
const BRIDGE = 'PROFILE#bridge';
const CHEN = 'PROFILE#chen';
const VERSION_DETAIL_ID = 'FIN#v1';

const PREVIEW_VARIABLES = { showAndSellId: SSE };
const HISTORY_VARIABLES = { showAndSellId: SSE, page: { limit: SHOW_AND_SELL_PAGE_SIZE } };
const DETAIL_VARIABLES = { showAndSellId: SSE, finalizationId: VERSION_DETAIL_ID };

let keySequence = 0;
let sent: Record<string, Record<string, unknown>[]>;

let live: GqlFinalizationPreviewFieldsFragment;

function frozen(preview: GqlFinalizationPreviewFieldsFragment): () => GqlFinalizationPreviewFieldsFragment {
  return () => preview;
}

const liveRead = (): GqlFinalizationPreviewFieldsFragment => live;

beforeEach(() => {
  live = previewOf();
  keySequence = 0;
  sent = { rounding: [], finalize: [], reopen: [] };
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

function shareOf(profileId: string, roundingCreditCents = 0): GqlFinalizationBaseAllocationFieldsFragment {
  return {
    __typename: 'FinalizationBaseAllocation',
    profileId,
    campaignId: UC,
    actualMinutes: 120,
    baseAmountCents: 3333,
    roundingCreditCents,
    amountCents: 3333 + roundingCreditCents,
  };
}

function returnLineOf(productId: string, expectedQty: number): GqlFinalizationReturnLineFieldsFragment {
  return {
    __typename: 'FinalizationReturnPreviewLine',
    productId,
    allocatedQty: expectedQty + 6,
    soldQty: 6,
    expectedQty,
  };
}

function previewOf(
  overrides: Partial<GqlFinalizationPreviewFieldsFragment> = {},
): GqlFinalizationPreviewFieldsFragment {
  return {
    __typename: 'FinalizationPreview',
    wholePoolCents: 10000,
    unassignedCents: 1,
    eventVersion: 7,
    baseAllocations: [shareOf(AVERY), shareOf(BRIDGE), shareOf(CHEN)],
    returnLines: [],
    cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 10000 },
    issues: [
      {
        __typename: 'ValidationIssue',
        code: 'ROUNDING_CENTS_UNASSIGNED',
        field: 'roundingDraft',
        message: 'every leftover cent must be assigned before approval',
      },
    ],
    ...overrides,
  };
}

function eventOf(overrides: Partial<GqlShowAndSellAdminFieldsFragment> = {}): GqlShowAndSellAdminFieldsFragment {
  return {
    __typename: 'ShowAndSellAdmin',
    showAndSellId: SSE,
    unitId: UNIT,
    unitCampaignId: UC,
    locationName: 'Rounding Garage',
    address: null,
    startAt: '2026-03-28T15:00:00.000Z',
    endAt: '2026-03-28T18:30:00.000Z',
    status: 'ACTIVE',
    splitMethod: 'TIME_WORKED',
    weOweEnabled: true,
    productIds: [CARAMEL],
    allocations: [],
    slots: [],
    version: 7,
    createdAt: '2026-03-21T15:00:00.000Z',
    updatedAt: '2026-03-28T19:00:00.000Z',
    createdByAccountId: 'ACCOUNT#casey',
    currentFinalizationId: null,
    currentFinalizationVersion: null,
    ...overrides,
  } as GqlShowAndSellAdminFieldsFragment;
}

function summaryOf(
  versionNumber: number,
  status: GqlFinalizationStatus,
  overrides: Partial<GqlShowAndSellFinalizationSummaryFieldsFragment> = {},
): GqlShowAndSellFinalizationSummaryFieldsFragment {
  return {
    __typename: 'ShowAndSellFinalizationSummary',
    finalizationId: `FIN#v${versionNumber}`,
    versionNumber,
    status,
    approvedAt: '2026-03-28T19:05:00.000Z',
    previousFinalizationId: null,
    ...overrides,
  };
}

function detailOf(
  overrides: Partial<GqlShowAndSellFinalizationFieldsFragment> = {},
): GqlShowAndSellFinalizationFieldsFragment {
  return {
    __typename: 'ShowAndSellFinalization',
    finalizationId: VERSION_DETAIL_ID,
    showAndSellId: SSE,
    unitCampaignId: UC,
    versionNumber: 1,
    status: 'APPROVED',
    wholePoolCents: 10000,
    splitMethod: 'TIME_WORKED',
    previousFinalizationId: null,
    approvedByAccountId: 'ACCOUNT#casey',
    approvedAt: '2026-03-28T19:05:00.000Z',
    suspendedByAccountId: null,
    suspendedAt: null,
    suspensionReason: null,
    sourceEventVersion: 7,
    cash: {
      __typename: 'ShowAndSellCashReconciliation',
      calculatedExpectedCents: 10000,
      manualAdjustmentCents: 0,
      manualAdjustmentReason: null,
      adjustedExpectedCents: 10000,
      actualCashCents: 10000,
      discrepancyCents: 0,
      discrepancyExplanation: null,
    },
    ...overrides,
  };
}

function previewMock(read: () => GqlFinalizationPreviewFieldsFragment) {
  return {
    request: { query: GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, variables: PREVIEW_VARIABLES },
    result: () => ({ data: { showAndSellFinalizationPreview: read() } }),
  };
}

function historyMock(versions: GqlShowAndSellFinalizationSummaryFieldsFragment[]) {
  return {
    request: { query: LIST_SHOW_AND_SELL_FINALIZATIONS, variables: HISTORY_VARIABLES },
    result: {
      data: {
        showAndSellFinalizations: {
          __typename: 'ShowAndSellFinalizationSummaryConnection',
          items: versions,
          pageInfo: { endCursor: null, hasNextPage: false },
        },
      },
    },
  };
}

function detailMock(version: GqlShowAndSellFinalizationFieldsFragment) {
  return {
    request: { query: GET_SHOW_AND_SELL_FINALIZATION, variables: DETAIL_VARIABLES },
    result: { data: { showAndSellFinalization: version } },
  };
}

function saveDraftMock(cents: number, after: GqlFinalizationPreviewFieldsFragment, expectedKey = 'test-idem-1') {
  return {
    request: {
      query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
      variables: {
        input: {
          showAndSellId: SSE,
          assignments: cents > 0 ? [{ profileId: BRIDGE, cents }] : [],
          version: { expectedVersion: 7 },
          idempotency: { idempotencyKey: expectedKey },
        },
      },
    },
    result: (variables: Record<string, unknown>) => {
      sent.rounding.push(variables);
      const written = { ...after, eventVersion: 8 };
      live = written;
      return { data: { updateShowAndSellRoundingDraft: written } };
    },
  };
}

interface ExpectedApproval {
  returns: unknown[];
  cash: unknown;
  roundingAssignments: unknown[];
  key: string;
  atVersion?: number;
}

function finalizeMock(expected: ExpectedApproval, version?: GqlShowAndSellFinalizationFieldsFragment) {
  return {
    request: {
      query: FINALIZE_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          returns: expected.returns,
          cash: expected.cash,
          roundingAssignments: expected.roundingAssignments,
          version: { expectedVersion: expected.atVersion ?? 7 },
          idempotency: { idempotencyKey: expected.key },
        },
      },
    },
    result: (variables: Record<string, unknown>) => {
      sent.finalize.push(variables);
      return {
        data: {
          finalizeShowAndSell: {
            __typename: 'FinalizationResult',
            finalization: version ?? detailOf(),
            scoutAllocations: [],
            warnings: [],
          },
        },
      };
    },
  };
}

function finalizeFailure(expected: ExpectedApproval, error: GraphQLError) {
  return { ...finalizeRequest(expected), error };
}

function finalizeRequest(expected: ExpectedApproval) {
  return {
    request: {
      query: FINALIZE_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          returns: expected.returns,
          cash: expected.cash,
          roundingAssignments: expected.roundingAssignments,
          version: { expectedVersion: 7 },
          idempotency: { idempotencyKey: expected.key },
        },
      },
    },
  };
}

function reopenMock(reason: string, suspended: GqlShowAndSellFinalizationFieldsFragment, expectedKey = 'test-idem-1') {
  return {
    request: {
      query: REOPEN_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          reason,
          version: { expectedVersion: 7 },
          idempotency: { idempotencyKey: expectedKey },
        },
      },
    },
    result: (variables: Record<string, unknown>) => {
      sent.reopen.push(variables);
      return {
        data: {
          reopenShowAndSell: {
            __typename: 'ReopenShowAndSellResult',
            finalization: suspended,
            scoutAllocations: [],
          },
        },
      };
    },
  };
}

function displayNameMocks() {
  return [
    {
      request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: UC } },
      result: {
        data: {
          unitCampaignCatalog: {
            __typename: 'UnitCampaignCatalog',
            catalogId: 'CATALOG#fall',
            catalogName: 'Fall Catalog',
            products: [
              {
                __typename: 'CatalogProduct',
                productId: CARAMEL,
                productName: 'Caramel Corn',
                description: null,
                price: 6,
                sortOrder: 1,
              },
            ],
          },
        },
      },
    },
    {
      request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE } } },
      result: {
        data: {
          unitCampaignRoster: {
            __typename: 'UnitCampaignMembershipConnection',
            items: [
              {
                __typename: 'UnitCampaignMembership',
                unitCampaignId: UC,
                unitId: UNIT,
                campaignId: 'CAMPAIGN#avery',
                profileId: AVERY,
                scoutName: 'Avery Scout',
                campaignName: 'Avery Fall',
                scoutCampaignCatalogId: 'CATALOG#fall',
                status: 'ACTIVE',
                joinedByAccountId: 'ACCOUNT#avery',
                joinedAt: '2026-01-10T15:00:00Z',
                removedByAccountId: null,
                removedAt: null,
                version: 1,
                guardVersion: 1,
              },
              {
                __typename: 'UnitCampaignMembership',
                unitCampaignId: UC,
                unitId: UNIT,
                campaignId: 'CAMPAIGN#bridge',
                profileId: BRIDGE,
                scoutName: 'Bridge Scout',
                campaignName: 'Bridge Fall',
                scoutCampaignCatalogId: 'CATALOG#fall',
                status: 'ACTIVE',
                joinedByAccountId: 'ACCOUNT#bridge',
                joinedAt: '2026-01-10T15:00:00Z',
                removedByAccountId: null,
                removedAt: null,
                version: 1,
                guardVersion: 1,
              },
              {
                __typename: 'UnitCampaignMembership',
                unitCampaignId: UC,
                unitId: UNIT,
                campaignId: 'CAMPAIGN#chen',
                profileId: CHEN,
                scoutName: 'Chen Scout',
                campaignName: 'Chen Fall',
                scoutCampaignCatalogId: 'CATALOG#fall',
                status: 'ACTIVE',
                joinedByAccountId: 'ACCOUNT#chen',
                joinedAt: '2026-01-10T15:00:00Z',
                removedByAccountId: null,
                removedAt: null,
                version: 1,
                guardVersion: 1,
              },
            ],
            pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
          },
        },
      },
    },
  ];
}

function renderPanel(
  mocks: unknown[],
  event: GqlShowAndSellAdminFieldsFragment = eventOf(),
  displayMocks: unknown[] = displayNameMocks(),
) {
  const onChanged = vi.fn(async () => undefined);
  render(
    <MockedProvider mocks={[...displayMocks, ...mocks] as never[]}>
      <FinalizationPanel event={event} timezone={ZONE} onChanged={onChanged} />
    </MockedProvider>,
  );
  return onChanged;
}

function mocksFor(
  read: () => GqlFinalizationPreviewFieldsFragment,
  versions: GqlShowAndSellFinalizationSummaryFieldsFragment[],
  writes: unknown[] = [],
) {
  return [previewMock(read), historyMock(versions), ...writes];
}

const CLEAN = previewOf({
  unassignedCents: 1,
  issues: [],
  baseAllocations: [shareOf(AVERY), shareOf(BRIDGE, 1), shareOf(CHEN)],
});

describe('the pending picture', () => {
  it('prints the server’s preview and refuses approval while a cent is unplaced', async () => {
    renderPanel(mocksFor(frozen(previewOf()), []));

    expect((await screen.findByTestId('finalization-preview')).textContent).toContain('$100.00');
    expect(screen.getByTestId('finalization-unassigned').textContent).toContain('1 leftover cent');
    expect(screen.getByTestId('finalization-expected-cash').textContent).toContain('$100.00');
    expect(screen.getByTestId('finalization-participants').textContent).toContain('3 Scouts with confirmed work');
    expect(screen.getByTestId('finalization-issues').textContent).toContain(
      'every leftover cent must be assigned before approval',
    );
    expect(screen.getByTestId('finalize-event')).toBeDisabled();
    expect(screen.getByTestId('finalization-state-chip').textContent).toBe('Pending');
    await waitFor(() => expect(screen.getByTestId(`rounding-scout-${AVERY}`)).toHaveTextContent('Avery Scout'));
    expect(screen.getByTestId(`rounding-scout-${AVERY}`)).not.toHaveTextContent(AVERY);
    expect(screen.getByTestId(`rounding-cents-${AVERY}`).getAttribute('aria-label')).toBe(
      'Rounding cents for Scout Avery Scout',
    );
  });

  it('surfaces catalog and roster errors with retries and never falls back to raw IDs in cells or aria-labels', async () => {
    const user = userEvent.setup();
    const catalogRequest = { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: UC } };
    const rosterRequest = {
      query: LIST_UNIT_CAMPAIGN_ROSTER,
      variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE } },
    };
    const preview = previewOf({
      unassignedCents: 1,
      issues: [],
      baseAllocations: [shareOf(AVERY, 1), shareOf(BRIDGE), shareOf(CHEN)],
      returnLines: [returnLineOf(CARAMEL, 4)],
    });
    const failingDisplay = [
      { request: catalogRequest, error: new GraphQLError('catalog missing') },
      { request: rosterRequest, error: new GraphQLError('roster missing') },
      ...displayNameMocks(),
    ];
    renderPanel(mocksFor(frozen(preview), []), eventOf(), failingDisplay);

    expect(await screen.findByTestId('finalization-catalog-error')).toBeInTheDocument();
    expect(await screen.findByTestId('finalization-roster-error')).toBeInTheDocument();

    const scoutCell = screen.getByTestId(`rounding-scout-${AVERY}`);
    expect(scoutCell).toHaveTextContent('Unknown Scout');
    expect(scoutCell).not.toHaveTextContent(AVERY);
    expect(screen.getByTestId(`rounding-cents-${AVERY}`).getAttribute('aria-label')).not.toContain(AVERY);

    const productCell = await screen.findByTestId(`return-product-${CARAMEL}`);
    expect(productCell).toHaveTextContent('Unknown product');
    expect(productCell).not.toHaveTextContent(CARAMEL);

    await user.click(screen.getByTestId('finalization-catalog-retry'));
    await user.click(screen.getByTestId('finalization-roster-retry'));

    await waitFor(() => expect(screen.queryByTestId('finalization-catalog-error')).toBeNull());
    await waitFor(() => expect(screen.queryByTestId('finalization-roster-error')).toBeNull());
    await waitFor(() => expect(screen.getByTestId(`rounding-scout-${AVERY}`)).toHaveTextContent('Avery Scout'));
    await waitFor(() => expect(screen.getByTestId(`return-product-${CARAMEL}`)).toHaveTextContent('Caramel Corn'));
  });

  it('indicates lookup loading until roster names settle', async () => {
    const rosterMock = displayNameMocks()[1] as { delay?: number };
    const slowRoster = { ...rosterMock, delay: 150 };
    const preview = previewOf({ unassignedCents: 1, issues: [] });
    renderPanel(mocksFor(frozen(preview), []), eventOf(), [displayNameMocks()[0], slowRoster]);

    expect(await screen.findByTestId('finalization-names-loading')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId('finalization-names-loading')).toBeNull());
  });

  it('surfaces a failed roster rest page and retries it', async () => {
    const user = userEvent.setup();
    const baseRoster = (displayNameMocks()[1] as { result: { data: { unitCampaignRoster: { items: unknown[] } } } }).result.data.unitCampaignRoster;
    const page1 = {
      request: {
        query: LIST_UNIT_CAMPAIGN_ROSTER,
        variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE } },
      },
      result: {
        data: {
          unitCampaignRoster: {
            ...baseRoster,
            pageInfo: { __typename: 'PageInfo', endCursor: 'rc2', hasNextPage: true },
          },
        },
      },
    };
    const page2Request = {
      query: LIST_UNIT_CAMPAIGN_ROSTER,
      variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE, cursor: 'rc2' } },
    };
    const preview = previewOf({ unassignedCents: 1, issues: [] });
    renderPanel(mocksFor(frozen(preview), []), eventOf(), [
      displayNameMocks()[0],
      page1,
      { request: page2Request, error: new GraphQLError('page 2 offline') },
      {
        request: page2Request,
        result: {
          data: {
            unitCampaignRoster: {
              ...baseRoster,
              pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
            },
          },
        },
      },
    ]);

    expect(await screen.findByTestId('finalization-roster-rest-error')).toBeInTheDocument();
    await user.click(screen.getByTestId('finalization-roster-rest-retry'));
    await waitFor(() => expect(screen.queryByTestId('finalization-roster-rest-error')).toBeNull());
  });

  it('counts one Scout in the singular, because a one-Scout event is a real event', async () => {
    renderPanel(mocksFor(frozen(previewOf({ baseAllocations: [shareOf(AVERY, 1)] })), []));

    expect((await screen.findByTestId('finalization-participants')).textContent).toContain(
      '1 Scout with confirmed work',
    );
  });

  it('explains the residue for equal and time-based splits to a keyboard user without a hover', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), []));
    await screen.findByTestId('finalization-preview');

    const toggle = screen.getByTestId('rounding-help-toggle');
    await focusByTab(toggle, user);
    await user.keyboard('{Enter}');

    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const help = screen.getByTestId('rounding-help-text').textContent ?? '';
    expect(help).toContain('split equally or by confirmed minutes');
    expect(help).toContain('$100.00 across three equal Scouts is $33.33 each with one cent unplaced');
    expect(help).not.toContain('divided by the confirmed minutes');
  });
});

describe('the leftover cent, at $100.00 across three Scouts', () => {
  it('is blocked, then placed on one Scout, and approval unlocks', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(liveRead, [], [saveDraftMock(1, CLEAN)]));
    await screen.findByTestId('finalization-preview');

    expect(screen.getByTestId('rounding-remaining').textContent).toContain('1 cent to place; 1 still unplaced');
    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    await waitFor(() => expect(sent.rounding).toHaveLength(1));
    expect(sent.rounding[0]).toEqual({
      input: {
        showAndSellId: SSE,
        assignments: [{ profileId: BRIDGE, cents: 1 }],
        version: { expectedVersion: 7 },
        idempotency: { idempotencyKey: 'test-idem-1' },
      },
    });
    await waitFor(() => expect(screen.getByTestId('rounding-remaining').textContent).toContain('0 still unplaced'));
    await waitFor(() => expect(screen.getByTestId('finalize-event')).toBeEnabled());
  });

  it('refuses the same cent twice, in the table that offered it', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), []));
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await typeInto(`rounding-cents-${AVERY}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect(await screen.findByText(/assigns 2 cents but the split left 1/)).toBeTruthy();
    expect(sent.rounding).toHaveLength(0);
  });

  it('refuses a fractional cent before any write exists', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), []));
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '0.5', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    const roundingNote = await screen.findByText(/Rounding cents for Scout Bridge Scout.*whole number/);
    expect(roundingNote.textContent).not.toContain(BRIDGE);
    expect(sent.rounding).toHaveLength(0);
  });
});

describe('the answer that approval carries', () => {
  it('refuses an uncounted product instead of assuming zero', async () => {
    const user = userEvent.setup();
    const preview = previewOf({
      unassignedCents: 1,
      issues: [],
      baseAllocations: [shareOf(AVERY, 1), shareOf(BRIDGE), shareOf(CHEN)],
      returnLines: [returnLineOf(CARAMEL, 4)],
    });
    renderPanel(mocksFor(frozen(preview), []));
    await screen.findByTestId('return-card');

    expect(screen.getByTestId(`return-expected-${CARAMEL}`).textContent).toBe('4');
    await waitFor(() => expect(screen.getByTestId(`return-product-${CARAMEL}`)).toHaveTextContent('Caramel Corn'));
    expect(screen.getByTestId(`return-product-${CARAMEL}`)).not.toHaveTextContent(CARAMEL);
    expect(screen.getByTestId(`return-actual-${CARAMEL}`)).toHaveAttribute(
      'aria-label',
      'Units actually returned for Caramel Corn',
    );
    expect(screen.getByTestId(`return-reason-${CARAMEL}`)).toHaveAttribute(
      'aria-label',
      'Why the returned count differs for Caramel Corn',
    );
    await user.click(screen.getByTestId('finalize-event'));

    const missingNote = await screen.findByText(
      'Units returned for Caramel Corn is missing. Enter the number actually handed back, including zero.',
    );
    expect(missingNote.textContent).not.toContain(CARAMEL);
    expect(sent.finalize).toHaveLength(0);
  });

  it('requires the reason exactly where the count differs, then sends it', async () => {
    const user = userEvent.setup();
    const preview = previewOf({
      unassignedCents: 1,
      issues: [],
      baseAllocations: [shareOf(AVERY, 1), shareOf(BRIDGE), shareOf(CHEN)],
      returnLines: [returnLineOf(CARAMEL, 4)],
    });
    const expected = {
      returns: [{ productId: CARAMEL, actualQty: 3, reason: 'Crushed in transit' }],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: AVERY, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(preview), [], [finalizeMock(expected)]));
    await screen.findByTestId('return-card');
    await typeInto('cash-actual', '100.00', user);

    await typeInto(`return-actual-${CARAMEL}`, '3', user);
    await user.click(screen.getByTestId('finalize-event'));
    expect(
      await screen.findByText(
        'Units returned for Caramel Corn differs from the expected 4. Say why so the stock-only adjustment is explained.',
      ),
    ).toBeTruthy();

    await typeInto(`return-reason-${CARAMEL}`, 'Crushed in transit', user);
    await user.click(screen.getByTestId('finalize-event'));
    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    expect(sent.finalize[0]).toEqual({
      input: expect.objectContaining({
        returns: [{ productId: CARAMEL, actualQty: 3, reason: 'Crushed in transit' }],
        cash: { actualCashCents: 10000 },
        roundingAssignments: [{ profileId: AVERY, cents: 1 }],
      }),
    });
    expect(screen.getByTestId('approved-notice').textContent).toContain('Version 1 approved: $100.00 split');
  });

  it('keeps the typed cash answer while it refuses a fractional box', async () => {
    const user = userEvent.setup();
    const preview = previewOf({
      unassignedCents: 1,
      issues: [],
      baseAllocations: [shareOf(AVERY, 1), shareOf(BRIDGE), shareOf(CHEN)],
      returnLines: [returnLineOf(CARAMEL, 4)],
    });
    renderPanel(mocksFor(frozen(preview), []));
    await screen.findByTestId('cash-actual');

    await typeInto('cash-actual', '100.00', user);
    await typeInto(`return-actual-${CARAMEL}`, '4.5', user);
    await user.click(screen.getByTestId('finalize-event'));

    expect(await screen.findByText(/whole number/)).toBeTruthy();
    expect(sent.finalize).toHaveLength(0);
    expect((screen.getByTestId('cash-actual') as HTMLInputElement).value).toBe('100.00');
  });

  it('requires an explanation for cash that does not match, and records the difference beside it', async () => {
    const user = userEvent.setup();
    const expected = {
      returns: [],
      cash: { actualCashCents: 9850, discrepancyExplanation: 'Two sales were refunded in cash' },
      roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(CLEAN), [], [finalizeMock(expected)]));
    await screen.findByTestId('cash-actual');

    expect(screen.getByTestId('cash-expected').textContent).toContain('Expected cash from sales: $100.00');
    await typeInto('cash-actual', '98.50', user);
    expect(screen.getByTestId('cash-discrepancy').textContent).toContain('-$1.50');
    await user.click(screen.getByTestId('finalize-event'));
    expect(await screen.findByText(/differs from the expected \$100\.00/)).toBeTruthy();
    expect(sent.finalize).toHaveLength(0);

    await typeInto('cash-explanation', 'Two sales were refunded in cash', user);
    await user.click(screen.getByTestId('finalize-event'));
    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    expect(sent.finalize[0]).toEqual({
      input: expect.objectContaining({
        cash: { actualCashCents: 9850, discrepancyExplanation: 'Two sales were refunded in cash' },
      }),
    });
  });

  it('requires a reason for a manual adjustment', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(CLEAN), []));
    await screen.findByTestId('cash-adjustment');

    await typeInto('cash-actual', '100.00', user);
    await typeInto('cash-adjustment', '-5.00', user);
    await user.click(screen.getByTestId('finalize-event'));

    expect(await screen.findByText(/needs a reason/)).toBeTruthy();
    expect(sent.finalize).toHaveLength(0);
  });

  it('shows a visible label on each cash field and records dollars typed as dollars', async () => {
    const user = userEvent.setup();
    const expected = {
      returns: [],
      cash: { actualCashCents: 12550, discrepancyExplanation: 'Counted one cash sale twice' },
      roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(CLEAN), [], [finalizeMock(expected)]));
    await screen.findByTestId('cash-actual');

    expect(screen.getByLabelText('Cash counted ($)')).toBeTruthy();
    expect(screen.getByLabelText('Cash adjustment ($)')).toBeTruthy();
    expect(screen.getByLabelText('Reason for adjustment')).toBeTruthy();
    expect(screen.getByLabelText('Explanation for difference')).toBeTruthy();
    expect(screen.getByTestId('cash-actual')).toHaveAttribute('inputmode', 'decimal');
    expect(screen.getByTestId('cash-adjustment')).toHaveAttribute('inputmode', 'decimal');
    expect(screen.getByTestId('cash-adjustment-reason')).not.toHaveAttribute('inputmode');
    expect(screen.getByTestId('cash-explanation')).not.toHaveAttribute('inputmode');

    await typeInto('cash-actual', '125.50', user);
    await typeInto('cash-explanation', 'Counted one cash sale twice', user);
    await user.click(screen.getByTestId('finalize-event'));
    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    expect(sent.finalize[0]).toEqual({
      input: expect.objectContaining({
        cash: { actualCashCents: 12550, discrepancyExplanation: 'Counted one cash sale twice' },
      }),
    });
  });
});

describe('a picture that moved under the screen', () => {
  it('names a CONFLICT as a stale read and offers no approval until it is re-read', async () => {
    const user = userEvent.setup();
    const conflict = new GraphQLError('version condition failed', {
      extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
    });
    const expected = {
      returns: [],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(CLEAN), [], [finalizeFailure(expected, conflict)]));
    await screen.findByTestId('cash-actual');

    await typeInto('cash-actual', '100.00', user);
    await user.click(screen.getByTestId('finalize-event'));

    const staleNote = await screen.findByTestId('finalization-stale-note');
    expect(staleNote.textContent).toContain('This event was updated by someone else while this screen was open.');
    expect(staleNote.textContent).not.toMatch(/version|written/i);
    expect(screen.queryByTestId('approved-notice')).toBeNull();
  });
});

describe('the version the screen writes against', () => {
  it('approves against the version the displayed picture was computed for', async () => {
    const user = userEvent.setup();
    const atNine = { ...CLEAN, eventVersion: 9 };
    const expected = {
      returns: [],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(atNine), [], [finalizeAt(9, expected)]) as unknown as never[], eventOf({ version: 7 }));
    await screen.findByTestId('finalization-preview');

    await typeInto('cash-actual', '100.00', user);
    await user.click(screen.getByTestId('finalize-event'));

    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    expect((sent.finalize[0].input as Record<string, unknown>).version).toEqual({ expectedVersion: 9 });
  });

  it('keeps user-entered drafts when a business-rule CONFLICT has no stale-version subcode', async () => {
    const user = userEvent.setup();
    const conflict = new GraphQLError('Adjusted expected cash would go below zero.', {
      extensions: { code: 'CONFLICT' },
    });
    const expected = {
      returns: [],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(CLEAN), [], [finalizeFailure(expected, conflict)]));
    await screen.findByTestId('cash-actual');

    await typeInto('cash-actual', '100.00', user);
    await user.click(screen.getByTestId('finalize-event'));

    expect(await screen.findByText('Adjusted expected cash would go below zero.')).toBeInTheDocument();
    expect(screen.queryByTestId('finalization-stale-note')).toBeNull();
    expect((screen.getByTestId('cash-actual') as HTMLInputElement).value).toBe('100.00');
  });

  it('ARCH-4: saving the same rounding draft after a confirmed success mints a new idempotency key', async () => {
    const user = userEvent.setup();
    const sameVersion = {
      request: {
        query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
        variables: {
          input: {
            showAndSellId: SSE,
            assignments: [{ profileId: BRIDGE, cents: 1 }],
            version: { expectedVersion: 7 },
            idempotency: { idempotencyKey: 'test-idem-1' },
          },
        },
      },
      result: (variables: Record<string, unknown>) => {
        sent.rounding.push(variables);
        return { data: { updateShowAndSellRoundingDraft: previewOf({ eventVersion: 7 }) } };
      },
    };
    const secondSave = {
      request: {
        query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
        variables: {
          input: {
            showAndSellId: SSE,
            assignments: [{ profileId: BRIDGE, cents: 1 }],
            version: { expectedVersion: 7 },
            idempotency: { idempotencyKey: 'test-idem-2' },
          },
        },
      },
      result: (variables: Record<string, unknown>) => {
        sent.rounding.push(variables);
        return { data: { updateShowAndSellRoundingDraft: previewOf({ eventVersion: 8 }) } };
      },
    };
    renderPanel(
      [
        previewMock(frozen(previewOf())),
        historyMock([]),
        sameVersion,
        previewMock(frozen(previewOf())),
        secondSave,
        previewMock(frozen(previewOf({ eventVersion: 8 }))),
      ],
      eventOf({ version: 7 }),
    );
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));
    await waitFor(() => expect(sent.rounding).toHaveLength(1));

    await clearField(`rounding-cents-${BRIDGE}`, user);
    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));
    await waitFor(() => expect(sent.rounding).toHaveLength(2));
    expect((sent.rounding[1].input as Record<string, unknown>).idempotency).toEqual({
      idempotencyKey: 'test-idem-2',
    });
  });

  it('refuses approval while the picture is older than the event it describes', async () => {
    renderPanel(mocksFor(frozen(CLEAN), []), eventOf({ version: 9 }));

    const pictureStale = await screen.findByTestId('finalization-picture-stale-note');
    expect(pictureStale.textContent).toContain('Reload this page to load the latest figures before approving.');
    expect(pictureStale.textContent).toContain('Any unsaved entries on this form will be cleared.');
    expect(pictureStale.textContent).not.toMatch(/version|refresh the preview/i);
    expect(screen.getByTestId('finalize-event')).toBeDisabled();
  });

  it('throws away the typed answer after a version conflict and re-keys the retry at the new version', async () => {
    const user = userEvent.setup();
    const conflict = new GraphQLError('version condition failed', {
      extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
    });
    const atEight = previewOf({ eventVersion: 8, unassignedCents: 2 });
    renderPanel(
      [
        previewMock(frozen(previewOf())),
        historyMock([]),
        draftFailure(7, 'test-idem-1', conflict),
        previewMock(frozen(atEight)),
        draftSaved(8, 'test-idem-2', 2),
      ],
      eventOf({ version: 7 }),
    );
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect((await screen.findByTestId('finalization-stale-note')).textContent).toContain('have been cleared');

    await waitFor(() => expect(screen.getByTestId('rounding-remaining').textContent).toContain('2 cents to place'));
    expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe('0');

    await typeInto(`rounding-cents-${BRIDGE}`, '2', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    await waitFor(() => expect(sent.rounding).toHaveLength(1));
    expect(sent.rounding[0]).toEqual({
      input: {
        showAndSellId: SSE,
        assignments: [{ profileId: BRIDGE, cents: 2 }],
        version: { expectedVersion: 8 },
        idempotency: { idempotencyKey: 'test-idem-2' },
      },
    });
  });

  it('names an oversized write as the event being too big, and keeps the answer typed', async () => {
    const user = userEvent.setup();
    const tooLarge = new GraphQLError(
      'This request is too large for one atomic write. Split it into smaller independent requests.',
      {
        extensions: { code: 'CONFLICT' },
      },
    );
    renderPanel(mocksFor(frozen(previewOf()), [], [draftFailure(7, 'test-idem-1', tooLarge)]));
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    const typed = (screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value;
    await user.click(screen.getByTestId('save-rounding-draft'));

    const oversizedNote = await screen.findByTestId('finalization-oversized-note');
    expect(oversizedNote.textContent).toContain('too large to save all at once, so nothing was saved');
    expect(oversizedNote.textContent).toContain('stock allocations');
    expect(oversizedNote.textContent).toContain('signups and confirmed work');
    expect(oversizedNote.textContent).not.toMatch(/atomic transaction|write|written|before approving/i);
    expect(screen.queryByTestId('finalization-stale-note')).toBeNull();
    expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe(typed);
  });

  it('clears the answers when a refresh brings a version this screen did not write', async () => {
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([]),
      draftSaved(7, 'test-idem-1'),
      previewMock(frozen(previewOf({ eventVersion: 9, unassignedCents: 2 }))),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    const typed = (screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value;
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect(typed).toContain('1');
    const note = await screen.findByTestId('finalization-picture-moved');
    expect(note.textContent).toContain('This event changed while this screen was open');
    expect(note.textContent).not.toMatch(/version/i);
    await waitFor(() => expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe('0'));
    expect(sent.finalize).toHaveLength(0);
    expect(screen.getByTestId('finalization-unassigned').textContent).toContain('2 leftover cents');
  });

  it('keeps the answers through a refresh that repeats the version this screen is answering', async () => {
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([]),
      draftSaved(7, 'test-idem-1'),
      previewMock(frozen(previewOf({ eventVersion: 8 }))),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    const typed = (screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value;
    await user.click(screen.getByTestId('save-rounding-draft'));

    await waitFor(() => expect(sent.rounding).toHaveLength(1));
    expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe(typed);
    expect(typed).toContain('1');
    expect(screen.queryByTestId('finalization-picture-moved')).toBeNull();
    expect(await screen.findByTestId('finalization-unassigned')).toBeTruthy();
  });

  it('clears the answers when the save response itself carries an edit it did not make', async () => {
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([]),
      draftSaved(7, 'test-idem-1', 1, 9),
      previewMock(frozen(previewOf({ eventVersion: 9, unassignedCents: 2 }))),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    const note = await screen.findByTestId('finalization-picture-moved');
    expect(note.textContent).toContain('This event changed while this screen was open');
    expect(note.textContent).toContain('rounding draft you saved may already be recorded');
    expect(note.textContent).not.toMatch(/version/i);
    await waitFor(() => expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe('0'));
    expect(sent.rounding).toHaveLength(1);
    expect(sent.finalize).toHaveLength(0);
  });

  it('shows the server’s own sentence when a write fails for a third reason', async () => {
    const user = userEvent.setup();
    const internal = new GraphQLError('The table exceeded its item limit.', { extensions: { code: 'INTERNAL' } });
    renderPanel(mocksFor(frozen(previewOf()), [], [draftFailure(7, 'test-idem-1', internal)]));
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect(await screen.findByText('The table exceeded its item limit.')).toBeTruthy();
    expect(screen.queryByTestId('finalization-stale-note')).toBeNull();
    expect(screen.queryByTestId('finalization-oversized-note')).toBeNull();
    expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toContain('1');
  });
});

describe('a reopened event counts every product of the new version', () => {
  it('asks for a count for a product that joined while the event was open again', async () => {
    const user = userEvent.setup();
    const joined = 'PROD#cider';
    const preview = previewOf({
      issues: [],
      baseAllocations: [shareOf(AVERY, 1), shareOf(BRIDGE), shareOf(CHEN)],
      returnLines: [returnLineOf(CARAMEL, 2), returnLineOf(joined, 0)],
    });
    const expected = {
      returns: [
        { productId: CARAMEL, actualQty: 2 },
        { productId: joined, actualQty: 0 },
      ],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: AVERY, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(preview), [], [finalizeMock(expected)]), eventOf({ status: 'REOPENED' }));
    await screen.findByTestId('return-card');

    expect(screen.getByTestId(`return-actual-${joined}`)).toBeTruthy();
    await typeInto('cash-actual', '100.00', user);
    await typeInto(`return-actual-${CARAMEL}`, '2', user);
    await typeInto(`return-actual-${joined}`, '0', user);
    await user.click(screen.getByTestId('finalize-event'));

    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    expect((sent.finalize[0].input as Record<string, unknown>).returns).toEqual([
      { productId: CARAMEL, actualQty: 2 },
      { productId: joined, actualQty: 0 },
    ]);
  });
});

describe('the screen stays mounted through the write', () => {
  it('lists the version the approval just produced, without a reload', async () => {
    const user = userEvent.setup();
    const expected = {
      returns: [],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel([
      previewMock(frozen(CLEAN)),
      historyMock([]),
      historyMock([summaryOf(1, 'APPROVED')]),
      finalizeMock(expected),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');

    await user.click(screen.getByTestId('finalization-history-tab'));
    await screen.findByTestId('history-empty');
    await user.click(screen.getByTestId('finalization-approval-section'));

    await typeInto('cash-actual', '100.00', user);
    await user.click(screen.getByTestId('finalize-event'));

    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    await user.click(screen.getByTestId('finalization-history-tab'));
    expect((await screen.findByTestId('history-state-1')).textContent).toBe('Approved');
    expect(screen.getByTestId('finalization-state-chip').textContent).toBe('Approved');
  });

  it('relabels the version a reopen suspended, in the history already on screen', async () => {
    const user = userEvent.setup();
    const suspended = detailOf({ status: 'SUSPENDED' });
    renderPanel(
      [
        historyMock([summaryOf(1, 'APPROVED')]),
        historyMock([summaryOf(1, 'SUSPENDED')]),
        reopenMock('Counted the returned boxes twice', suspended),
      ] as unknown as never[],
      eventOf({ status: 'FINALIZED' }),
    );
    expect((await screen.findByTestId('history-state-1')).textContent).toBe('Approved');

    await typeInto('reopen-reason', 'Counted the returned boxes twice', user);
    await user.click(screen.getByTestId('reopen-request'));
    await user.click(screen.getByTestId('reopen-confirm-yes'));

    await waitFor(() => expect(sent.reopen).toHaveLength(1));
    await waitFor(() => expect(screen.getByTestId('history-state-1').textContent).toBe('Suspended'));
    expect(screen.getByTestId('finalization-state-chip').textContent).toBe('Pending');
  });

  it('reads the explanation the Kernel wrote for cash that did not match', async () => {
    const user = userEvent.setup();
    const versions = [summaryOf(1, 'APPROVED')];
    const differed = detailOf({
      cash: {
        __typename: 'ShowAndSellCashReconciliation',
        calculatedExpectedCents: 10000,
        manualAdjustmentCents: 0,
        manualAdjustmentReason: null,
        adjustedExpectedCents: 10000,
        actualCashCents: 9850,
        discrepancyCents: -150,
        discrepancyExplanation: 'Two sales were refunded in cash before the count',
      },
    });
    renderPanel(mocksFor(frozen(previewOf()), versions, [detailMock(differed)]));
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));
    await user.click(screen.getByTestId('history-select-1'));

    const record = await screen.findByTestId('version-record-1');
    expect(record.textContent).toContain('difference -$1.50');
    expect(screen.getByTestId('version-cash-explanation-1').textContent).toContain(
      'Difference explained: Two sales were refunded in cash before the count',
    );
    expect(screen.queryByTestId('version-cash-reason-1')).toBeNull();
  });

  it('says the history failed instead of saying the event has no versions', async () => {
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(CLEAN)),
      {
        request: { query: LIST_SHOW_AND_SELL_FINALIZATIONS, variables: HISTORY_VARIABLES },
        error: new GraphQLError('read failed'),
      },
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));

    expect(screen.getByTestId('finalization-approval-section')).toBeTruthy();
    expect((await screen.findAllByText("Could not read this event's version history.")).length).toBeGreaterThan(0);
    expect(screen.queryByTestId('history-empty')).toBeNull();
  });

  it('keeps the history as it stands when the reopen is refused', async () => {
    const user = userEvent.setup();
    const conflict = new GraphQLError('version condition failed', {
      extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
    });
    renderPanel(
      [
        historyMock([summaryOf(1, 'APPROVED')]),
        reopenFailure('Counted the returned boxes twice', conflict),
      ] as unknown as never[],
      finalizedEvent(),
    );
    expect((await screen.findByTestId('history-state-1')).textContent).toBe('Approved');

    await typeInto('reopen-reason', 'Counted the returned boxes twice', user);
    await user.click(screen.getByTestId('reopen-request'));
    await user.click(screen.getByTestId('reopen-confirm-yes'));

    const staleNote = await screen.findByTestId('finalization-stale-note');
    expect(staleNote.textContent).toContain('Nothing was saved');
    expect(staleNote.textContent).toContain('the reopen reason you entered has been cleared');
    expect(staleNote.textContent).not.toMatch(/version|written|returns, rounding/i);
    await waitFor(() => expect(sent.reopen).toHaveLength(0));
    expect(screen.getByTestId('history-state-1').textContent).toBe('Approved');
    expect(screen.queryByTestId('reopen-done')).toBeNull();
  });

  it('names the version that vanished between the list and the detail read, once the read has answered', async () => {
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([summaryOf(1, 'APPROVED')]),
      detailVanishedMock(),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));
    await user.click(screen.getByTestId('history-select-1'));

    const note = await screen.findByTestId('history-detail-missing');
    expect(note.textContent).toContain('no longer recorded');
    expect(note.textContent).toContain('Nothing here was changed');
    expect(screen.queryByTestId('version-record-1')).toBeNull();
    expect((await screen.findByTestId('history-row-1')).textContent).toContain('1');
  });

  it('says which read failed when the version detail cannot be read at all', async () => {
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([summaryOf(1, 'APPROVED')]),
      detailFailureMock(),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));
    await user.click(screen.getByTestId('history-select-1'));

    expect((await screen.findByTestId('history-detail-failed')).textContent).toContain('Could not read that version.');
    expect(screen.queryByTestId('history-detail-missing')).toBeNull();
  });

  it('reads the adjusted cash, its reason and the difference off the version record', async () => {
    const user = userEvent.setup();
    const versions = [summaryOf(1, 'APPROVED')];
    const adjusted = detailOf({
      cash: {
        __typename: 'ShowAndSellCashReconciliation',
        calculatedExpectedCents: 10000,
        manualAdjustmentCents: -500,
        manualAdjustmentReason: 'Two refunds were already out of the till',
        adjustedExpectedCents: 9500,
        actualCashCents: 9500,
        discrepancyCents: 0,
        discrepancyExplanation: null,
      },
    });
    renderPanel(mocksFor(frozen(previewOf()), versions, [detailMock(adjusted)]));
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));
    await user.click(screen.getByTestId('history-select-1'));

    const record = await screen.findByTestId('version-record-1');
    expect(record.textContent).toContain('adjustment -$5.00 to $95.00 · counted $95.00');
    expect(screen.getByTestId('version-cash-reason-1').textContent).toContain(
      'Adjustment reason: Two refunds were already out of the till',
    );
    expect(screen.queryByTestId('version-cash-explanation-1')).toBeNull();
  });
});

function reopenFailure(reason: string, error: GraphQLError) {
  return {
    request: {
      query: REOPEN_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          reason,
          version: { expectedVersion: 7 },
          idempotency: { idempotencyKey: 'test-idem-1' },
        },
      },
    },
    error,
  };
}

function detailFailureMock() {
  return {
    request: { query: GET_SHOW_AND_SELL_FINALIZATION, variables: DETAIL_VARIABLES },
    error: new Error('read failed'),
  };
}

function detailVanishedMock() {
  return {
    request: { query: GET_SHOW_AND_SELL_FINALIZATION, variables: DETAIL_VARIABLES },
    result: { data: { showAndSellFinalization: null } },
  };
}

function finalizedEvent() {
  return eventOf({ status: 'FINALIZED' });
}

function finalizeAt(expectedVersion: number, expected: ExpectedApproval) {
  return {
    request: {
      query: FINALIZE_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          returns: expected.returns,
          cash: expected.cash,
          roundingAssignments: expected.roundingAssignments,
          version: { expectedVersion },
          idempotency: { idempotencyKey: expected.key },
        },
      },
    },
    result: (variables: Record<string, unknown>) => {
      sent.finalize.push(variables);
      return {
        data: {
          finalizeShowAndSell: {
            __typename: 'FinalizationResult',
            finalization: detailOf(),
            scoutAllocations: [],
            warnings: [],
          },
        },
      };
    },
  };
}

function draftFailure(expectedVersion: number, key: string, error: GraphQLError, cents = 1) {
  return {
    request: {
      query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
      variables: {
        input: {
          showAndSellId: SSE,
          assignments: [{ profileId: BRIDGE, cents }],
          version: { expectedVersion },
          idempotency: { idempotencyKey: key },
        },
      },
    },
    error,
  };
}

function draftSaved(conditionedOn: number, key: string, cents = 1, respondedAt?: number) {
  return {
    request: {
      query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
      variables: {
        input: {
          showAndSellId: SSE,
          assignments: [{ profileId: BRIDGE, cents }],
          version: { expectedVersion: conditionedOn },
          idempotency: { idempotencyKey: key },
        },
      },
    },
    result: (variables: Record<string, unknown>) => {
      sent.rounding.push(variables);
      const writtenAt = respondedAt ?? conditionedOn + 1;
      return { data: { updateShowAndSellRoundingDraft: { ...CLEAN, eventVersion: writtenAt } } };
    },
  };
}

describe('reopening a finalized event', () => {
  const finalized = eventOf({ status: 'FINALIZED' });
  const versions = [summaryOf(2, 'APPROVED', { previousFinalizationId: 'FIN#v1' }), summaryOf(1, 'SUPERSEDED')];

  it('says reopening suspends approved credit rather than clearing it', async () => {
    renderPanel(mocksFor(frozen(previewOf()), versions), finalized);
    await screen.findByTestId('history-row-2');

    const card = screen.getByTestId('reopen-card').textContent ?? '';
    expect(card).toContain('Approved credit is suspended');
    expect(card).not.toContain('Approved credit is cleared');
  });

  it('refuses to set aside a version with no reason on it', async () => {
    const user = userEvent.setup();
    renderPanel([historyMock([summaryOf(1, 'APPROVED')])] as unknown as never[], finalized);
    await screen.findByTestId('history-state-1');

    await typeInto('reopen-reason', 'Counted the returned boxes twice', user);
    await user.click(screen.getByTestId('reopen-request'));
    await clearField('reopen-reason', user);
    await user.click(screen.getByTestId('reopen-confirm-yes'));

    expect(
      await screen.findByText('Say why the approved version is being set aside. The reason is kept on it permanently.'),
    ).toBeTruthy();
    expect(sent.reopen).toHaveLength(0);
    expect(screen.queryByTestId('reopen-confirm')).toBeNull();
  });

  it('asks for the reason before it asks for confirmation, and the confirmation repeats it', async () => {
    const user = userEvent.setup();
    const suspended = detailOf({
      finalizationId: 'FIN#v2',
      versionNumber: 2,
      status: 'SUSPENDED',
      suspendedByAccountId: 'ACCOUNT#casey',
      suspendedAt: '2026-03-28T20:00:00.000Z',
      suspensionReason: 'One sale was entered against the wrong Scout',
    });
    renderPanel(
      mocksFor(frozen(previewOf()), versions, [reopenMock('One sale was entered against the wrong Scout', suspended)]),
      finalized,
    );
    await screen.findByTestId('history-row-2');

    expect(screen.getByTestId('reopen-request')).toBeDisabled();
    expect(screen.getByTestId('reopen-current-version').textContent).toContain('version 2');
    expect(screen.getByTestId('reopen-state-chip').textContent).toBe('Approved');

    await typeInto('reopen-reason', 'One sale was entered against the wrong Scout', user);
    await user.click(screen.getByTestId('reopen-request'));

    expect(screen.getByTestId('reopen-confirm').textContent).toContain(
      'this reason stays on that version permanently: “One sale was entered against the wrong Scout”',
    );
    await user.click(screen.getByTestId('reopen-confirm-no'));
    expect(screen.queryByTestId('reopen-confirm')).toBeNull();
    expect(sent.reopen).toHaveLength(0);
  });

  it('confirms once, suspends the version, and says so in the reopen card', async () => {
    const user = userEvent.setup();
    const suspended = detailOf({
      finalizationId: 'FIN#v2',
      versionNumber: 2,
      status: 'SUSPENDED',
      suspendedByAccountId: 'ACCOUNT#casey',
      suspendedAt: '2026-03-28T20:00:00.000Z',
      suspensionReason: 'One sale was entered against the wrong Scout',
    });
    renderPanel(
      mocksFor(frozen(previewOf()), versions, [reopenMock('One sale was entered against the wrong Scout', suspended)]),
      finalized,
    );
    await screen.findByTestId('history-row-2');

    await typeInto('reopen-reason', 'One sale was entered against the wrong Scout', user);
    await user.click(screen.getByTestId('reopen-request'));
    await user.click(screen.getByTestId('reopen-confirm-yes'));

    await waitFor(() => expect(sent.reopen).toHaveLength(1));
    expect(sent.reopen[0]).toEqual({
      input: {
        showAndSellId: SSE,
        reason: 'One sale was entered against the wrong Scout',
        version: { expectedVersion: 7 },
        idempotency: { idempotencyKey: 'test-idem-1' },
      },
    });
    expect((await screen.findByTestId('reopen-done')).textContent).toContain('version 2 is suspended');
  });

  it('refuses to reopen with no reason, even when the button was reached by keyboard', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), versions), finalized);
    await screen.findByTestId('history-row-2');

    await typeInto('reopen-reason', ' ', user);
    expect(screen.getByTestId('reopen-request')).toBeDisabled();
  });
});

describe('the version history', () => {
  const versions = [summaryOf(2, 'APPROVED', { previousFinalizationId: 'FIN#v1' }), summaryOf(1, 'SUPERSEDED')];

  it('lists every version with its state, and calls an unapproved event pending', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), versions));
    await screen.findByTestId('finalization-preview');

    await user.click(screen.getByTestId('finalization-history-tab'));

    expect(screen.getByTestId('history-state-2').textContent).toBe('Approved');
    expect(screen.getByTestId('history-state-1').textContent).toBe('Superseded');
    expect(screen.getByTestId('history-previous-2').textContent).toContain('the version before it');
    expect(screen.getByTestId('history-previous-1').textContent).toContain('this was the first approval');
    expect(screen.getByTestId('finalization-state-chip').textContent).toBe('Approved');
  });

  it('opens one version and reads back what that approval recorded', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), versions, [detailMock(detailOf())]));
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));

    expect(screen.getByTestId('history-prompt').textContent).toContain('Choose a version');
    expect(screen.getByTestId('history-prompt').textContent).toContain('the cash count');
    expect(screen.getByTestId('history-prompt').textContent).not.toContain('reconciliation');
    await user.click(screen.getByTestId('history-select-1'));

    const record = await screen.findByTestId('version-record-1');
    expect(record.textContent).toContain('Pool $100.00 · Split by worked time');
    expect(record.textContent).not.toContain('TIME_WORKED');
    expect(record.textContent).toContain(
      'Expected $100.00 · adjustment $0.00 to $100.00 · counted $100.00 · difference $0.00',
    );
    expect(record.textContent).toContain('Approved by ACCOUNT#casey');
  });

  it('carries the suspension reason on the version it was written to', async () => {
    const user = userEvent.setup();
    const suspended = detailOf({
      status: 'SUSPENDED',
      suspendedByAccountId: 'ACCOUNT#casey',
      suspendedAt: '2026-03-28T20:00:00.000Z',
      suspensionReason: 'One sale was entered against the wrong Scout',
    });
    renderPanel(mocksFor(frozen(previewOf()), versions, [detailMock(suspended)]));
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));
    await user.click(screen.getByTestId('history-select-1'));

    expect((await screen.findByTestId('version-suspension-1')).textContent).toContain(
      'Suspended by ACCOUNT#casey at Mar 28, 2026, 2:00 PM: One sale was entered against the wrong Scout',
    );
  });

  it('says plainly when there is no history yet', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), []));
    await screen.findByTestId('finalization-preview');

    await user.click(screen.getByTestId('finalization-history-tab'));

    expect(screen.getByTestId('history-empty').textContent).toContain('History begins with the first approval');
  });
});

describe('a phone at the sales desk', () => {
  it('places the leftover cent and reaches approval with Tab and Enter alone', async () => {
    const user = userEvent.setup();
    await withViewport(390, async () => {
      const approval = {
        returns: [],
        cash: { actualCashCents: 10000 },
        roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
        key: 'test-idem-2',
        atVersion: 8,
      };
      renderPanel(mocksFor(liveRead, [], [saveDraftMock(1, CLEAN), finalizeMock(approval)]));
      await screen.findByTestId('finalization-preview');

      await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
      await focusByTab(screen.getByTestId('save-rounding-draft'), user);
      await user.keyboard('{Enter}');
      await waitFor(() => expect(sent.rounding).toHaveLength(1));
      await waitFor(() => expect(screen.getByTestId('finalize-event')).toBeEnabled());

      await typeInto('cash-actual', '100.00', user);
      await focusByTab(screen.getByTestId('finalize-event'), user);
      await user.keyboard('{Enter}');
      await waitFor(() => expect(sent.finalize).toHaveLength(1));
    });
  });

  it('keeps a wide rounding table inside a container that can scroll', async () => {
    await withViewport(390, async () => {
      renderPanel(mocksFor(frozen(previewOf()), []));
      const table = await screen.findByRole('table', { name: 'Rounding draft for this event' });
      expect(
        scrollContainerOf(table),
        'a phone would cut off the rounding column with nothing to scroll',
      ).not.toBeNull();
    });
  });
});

describe('the split oracles, printed as the Kernel computed them', () => {
  const DEVON = 'PROFILE#devon';

  function worked(profileId: string, actualMinutes: number, baseAmountCents: number): GqlFinalizationBaseAllocationFieldsFragment {
    return {
      __typename: 'FinalizationBaseAllocation',
      profileId,
      campaignId: UC,
      actualMinutes,
      baseAmountCents,
      roundingCreditCents: 0,
      amountCents: baseAmountCents,
    };
  }

  function cleanPreview(
    overrides: Partial<GqlFinalizationPreviewFieldsFragment>,
  ): GqlFinalizationPreviewFieldsFragment {
    return previewOf({ unassignedCents: 0, issues: [], baseAllocations: [], ...overrides });
  }

  it('shows $60.00 worked 180/60/60/60 as $30.00 and three $10.00 shares', async () => {
    renderPanel(
      mocksFor(
        frozen(
          cleanPreview({
            wholePoolCents: 6000,
            cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 6000 },
            baseAllocations: [
              worked(AVERY, 180, 3000),
              worked(BRIDGE, 60, 1000),
              worked(CHEN, 60, 1000),
              worked(DEVON, 60, 1000),
            ],
          }),
        ),
        [],
      ),
    );

    expect((await screen.findByTestId('finalization-pool')).textContent).toContain('$60.00');
    expect(screen.getByTestId('finalization-participants').textContent).toContain('4 Scouts with confirmed work');
    expect(screen.getByTestId('finalization-unassigned').textContent).toContain('0 leftover cents');
    expect(screen.queryByTestId('finalization-issues')).toBeNull();
    for (const [profileId, minutes, cents] of [
      [AVERY, '180', '$30.00'],
      [BRIDGE, '60', '$10.00'],
      [CHEN, '60', '$10.00'],
      [DEVON, '60', '$10.00'],
    ] as const) {
      expect(screen.getByTestId(`rounding-minutes-${profileId}`)).toHaveTextContent(minutes);
      expect(screen.getByTestId(`rounding-base-${profileId}`)).toHaveTextContent(cents);
      expect(screen.getByTestId(`rounding-total-${profileId}`)).toHaveTextContent(cents);
    }
    expect(screen.getByTestId('finalize-event')).toBeEnabled();
  });

  it('shows one $400.00 pool at $100.00 each, never a pool per slot', async () => {
    renderPanel(
      mocksFor(
        frozen(
          cleanPreview({
            wholePoolCents: 40000,
            cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 40000 },
            baseAllocations: [
              worked(AVERY, 120, 10000),
              worked(BRIDGE, 120, 10000),
              worked(CHEN, 120, 10000),
              worked(DEVON, 120, 10000),
            ],
          }),
        ),
        [],
      ),
    );

    expect((await screen.findByTestId('finalization-pool')).textContent).toContain('$400.00');
    const totals = [AVERY, BRIDGE, CHEN, DEVON].map((profileId) =>
      screen.getByTestId(`rounding-total-${profileId}`).textContent,
    );
    expect(totals).toEqual(['$100.00', '$100.00', '$100.00', '$100.00']);
  });
});

describe('finalizationModel', () => {
  it('clears a prior error before setting a stale or oversized write notice', async () => {
    const setError = vi.fn();
    const setNotice = vi.fn();

    const staleOutcome = await write(
      async () => {
        throw new GraphQLError('version conflict', {
          extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        });
      },
      setError,
      setNotice,
      'fallback',
    );
    expect(staleOutcome).toBe('stale');
    expect(setError).toHaveBeenCalledWith(null);
    expect(setNotice).toHaveBeenCalledWith('stale');

    setError.mockClear();
    setNotice.mockClear();

    const oversizedOutcome = await write(
      async () => {
        throw new GraphQLError('too large', {
          extensions: { code: 'CONFLICT', details: { subcode: 'OPERATION_TOO_LARGE' } },
        });
      },
      setError,
      setNotice,
      'fallback',
    );
    expect(oversizedOutcome).toBe('oversized');
    expect(setError).toHaveBeenCalledWith(null);
    expect(setNotice).toHaveBeenCalledWith('oversized');
  });

  it('returns null from savedPictureOf when the mutation payload is missing instead of zeroing figures', () => {
    expect(savedPictureOf(undefined)).toBeNull();
    expect(savedPictureOf({})).toBeNull();
    expect(savedPictureOf({ data: { updateShowAndSellRoundingDraft: null } })).toBeNull();

    const preview = previewOf({ wholePoolCents: 12345 });
    expect(savedPictureOf({ data: { updateShowAndSellRoundingDraft: preview } })).toBe(preview);
  });

  it('blocks saving a rounding draft when the displayed picture is older than the event', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), []), eventOf({ version: 9 }));

    await screen.findByTestId('finalization-picture-stale-note');
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect(await screen.findByText(/These figures are out of date\./i)).toBeInTheDocument();
    expect(sent.rounding).toHaveLength(0);
  });

  it('surfaces an error and keeps the idempotency key when rounding save returns null data', async () => {
    const user = userEvent.setup();
    const nullSave = {
      request: {
        query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
        variables: {
          input: {
            showAndSellId: SSE,
            assignments: [{ profileId: BRIDGE, cents: 1 }],
            version: { expectedVersion: 7 },
            idempotency: { idempotencyKey: 'test-idem-1' },
          },
        },
      },
      result: (variables: Record<string, unknown>) => {
        sent.rounding.push(variables);
        return { data: { updateShowAndSellRoundingDraft: null } };
      },
    };
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([]),
      nullSave,
      previewMock(frozen(previewOf())),
      draftSaved(7, 'test-idem-1', 1),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect(await screen.findByText('Could not save the rounding draft.')).toBeInTheDocument();
    expect(sent.rounding).toHaveLength(1);
    const keyOf = (entry: Record<string, unknown>) =>
      ((entry.input as Record<string, unknown>).idempotency as Record<string, unknown>).idempotencyKey;
    expect(keyOf(sent.rounding[0])).toBe('test-idem-1');

    // Retry reuses the same idempotency key because the null payload was treated as failed.
    await user.click(screen.getByTestId('save-rounding-draft'));
    await waitFor(() => expect(sent.rounding).toHaveLength(2));
    expect(keyOf(sent.rounding[1])).toBe('test-idem-1');
  });

  it('keeps drafts and hides MovedPictureNotice when a save response repeats the same version', async () => {
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([]),
      draftSaved(7, 'test-idem-1', 1, 7),
      previewMock(frozen(previewOf())),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    await waitFor(() => expect(sent.rounding).toHaveLength(1));
    expect(screen.queryByTestId('finalization-picture-moved')).toBeNull();
    expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe('01');
  });

  it('suppresses MovedPictureNotice after a stale write reloads a newer version', async () => {
    const user = userEvent.setup();
    const conflict = new GraphQLError('version condition failed', {
      extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
    });
    renderPanel(
      [
        previewMock(frozen(previewOf())),
        historyMock([]),
        draftFailure(7, 'test-idem-1', conflict),
        previewMock(frozen(previewOf({ eventVersion: 8, unassignedCents: 2 }))),
      ],
      eventOf({ version: 7 }),
    );
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect(await screen.findByTestId('finalization-stale-note')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('rounding-remaining')).toHaveTextContent('2 cents to place'));
    expect(screen.queryByTestId('finalization-picture-moved')).toBeNull();
  });

  it('disables ApproveButton while a rounding save is in flight and after approval succeeds', async () => {
    const user = userEvent.setup();
    let resolveSave!: () => void;
    const delayedSave = {
      request: {
        query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
        variables: {
          input: {
            showAndSellId: SSE,
            assignments: [{ profileId: BRIDGE, cents: 1 }],
            version: { expectedVersion: 7 },
            idempotency: { idempotencyKey: 'test-idem-1' },
          },
        },
      },
      delay: 400,
      result: (variables: Record<string, unknown>) => {
        sent.rounding.push(variables);
        resolveSave?.();
        return { data: { updateShowAndSellRoundingDraft: { ...CLEAN, eventVersion: 8 } } };
      },
    };
    const saveDone = new Promise<void>((resolve) => {
      resolveSave = resolve;
    });
    const cleanAtEight = { ...CLEAN, eventVersion: 8 };
    renderPanel(
      [
        previewMock(frozen(CLEAN)),
        historyMock([]),
        delayedSave,
        previewMock(frozen(cleanAtEight)),
        finalizeAt(8, {
          returns: [],
          cash: { actualCashCents: 10000 },
          roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
          key: 'test-idem-2',
        }),
        previewMock(frozen(cleanAtEight)),
      ] as unknown as never[],
      eventOf({ version: 7 }),
    );
    await screen.findByTestId('finalization-preview');
    await typeInto('cash-actual', '100.00', user);
    expect(screen.getByTestId('finalize-event')).toBeEnabled();

    await user.click(screen.getByTestId('save-rounding-draft'));
    await waitFor(() => expect(screen.getByTestId('finalize-event')).toBeDisabled());
    await saveDone;
    await waitFor(() => expect(screen.getByTestId('finalize-event')).toBeEnabled());

    await user.click(screen.getByTestId('finalize-event'));
    expect(await screen.findByTestId('approved-notice')).toBeInTheDocument();
    expect(screen.getByTestId('finalize-event')).toBeDisabled();
    expect(screen.getByTestId('save-rounding-draft')).toBeDisabled();
    expect(screen.getByTestId('save-rounding-draft')).toHaveTextContent('Save rounding draft');
    expect(screen.getByTestId(`rounding-cents-${BRIDGE}`)).toBeDisabled();

    // Dismissing the success banner hides the alert without unlocking repeat writes.
    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByTestId('approved-notice')).toBeNull();
    expect(screen.getByTestId('finalize-event')).toBeDisabled();
    expect(screen.getByTestId('save-rounding-draft')).toBeDisabled();
    expect(screen.getByTestId(`rounding-cents-${BRIDGE}`)).toBeDisabled();
  });
});
