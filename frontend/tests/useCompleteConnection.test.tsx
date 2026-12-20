
import { describe, expect, it } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { useMemo } from 'react';
import { useQuery } from '@apollo/client/react';
import { MockedProvider } from '@apollo/client/testing/react';
import { GraphQLError } from 'graphql';
import { useCompleteConnection } from '../src/hooks/useCompleteConnection';
import { LIST_UNIT_CAMPAIGN_ROSTER } from '../src/lib/graphql';
import { membershipFixture } from './helpers/unitFixtures';
import type { GqlListUnitCampaignRosterQuery } from '../src/types/graphql-generated';

const CAMPAIGN_ID = 'UNITCAMP#pack-3149-fall';
const FIRST_PAGE = { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 2 } };
const REST_PAGE = { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 2, cursor: 'cursor-1' } };

function connection(items: readonly unknown[], endCursor: string | null, hasNextPage: boolean) {
  return {
    __typename: 'UnitCampaignMembershipConnection',
    items,
    pageInfo: { __typename: 'PageInfo', endCursor, hasNextPage },
  };
}

function firstPageMock() {
  return {
    request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: FIRST_PAGE },
    result: {
      data: { unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#one' })], 'cursor-1', true) },
    },
  };
}

function restMock(fail = false) {
  return {
    request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: REST_PAGE },
    ...(fail
      ? { error: new GraphQLError('the roster read dropped') }
      : { result: { data: { unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#two' })], null, false) } } }),
  };
}

function Probe() {
  const query = useQuery<GqlListUnitCampaignRosterQuery>(LIST_UNIT_CAMPAIGN_ROSTER, { variables: FIRST_PAGE });
  const read = useMemo(
    () => ({ query: LIST_UNIT_CAMPAIGN_ROSTER, field: 'unitCampaignRoster', limit: 2, variables: { unitCampaignId: CAMPAIGN_ID } }),
    [],
  );
  const rest = useCompleteConnection(query.data?.unitCampaignRoster, read);
  const second = rest.items[1];
  return (
    <div>
      <span data-testid="rest-count">{rest.items.length}</span>
      <span data-testid="rest-failed">{String(rest.failedRest)}</span>
      <span data-testid="rest-second-name">{second ? (second as { scoutName?: string }).scoutName ?? '' : ''}</span>
      <button type="button" data-testid="rest-retry" onClick={rest.retry}>
        Try again
      </button>
      <button
        type="button"
        data-testid="rest-refresh"
        onClick={() => void rest.refresh(() => query.refetch()).catch(() => undefined)}
      >
        Refresh
      </button>
    </div>
  );
}

function renderProbe(mocks: unknown[]) {
  render(
    <MockedProvider mocks={mocks as never}>
      <Probe />
    </MockedProvider>,
  );
}

describe('useCompleteConnection', () => {
  it('hands back the rows past the first page, in order', async () => {
    renderProbe([firstPageMock(), restMock()]);

    await waitFor(() => expect(screen.getByTestId('rest-count').textContent).toBe('2'));
    expect(screen.getByTestId('rest-failed').textContent).toBe('false');
  });

  it('says the list is short when the first page promises more and names no way to reach it', async () => {
    renderProbe([
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: FIRST_PAGE },
        result: { data: { unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#one' })], null, true) } },
      },
    ]);

    await waitFor(() => expect(screen.getByTestId('rest-failed').textContent).toBe('true'));
    expect(screen.getByTestId('rest-count').textContent).toBe('1');
  });

  it('says the list is short when the continuation failed, and reads it again when asked', async () => {
    renderProbe([firstPageMock(), restMock(true), restMock()]);

    await waitFor(() => expect(screen.getByTestId('rest-failed').textContent).toBe('true'));
    expect(screen.getByTestId('rest-count').textContent).toBe('1');

    act(() => screen.getByTestId('rest-retry').click());

    await waitFor(() => expect(screen.getByTestId('rest-count').textContent).toBe('2'));
    expect(screen.getByTestId('rest-failed').textContent).toBe('false');
  });

  it('re-drains continuation pages on refresh even when the first page is unchanged', async () => {
    renderProbe([
      firstPageMock(),
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: REST_PAGE },
        result: {
          data: {
            unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#two', scoutName: 'Before' })], null, false),
          },
        },
      },
      firstPageMock(),
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: REST_PAGE },
        result: {
          data: {
            unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#two', scoutName: 'After' })], null, false),
          },
        },
      },
    ]);

    await waitFor(() => expect(screen.getByTestId('rest-second-name').textContent).toBe('Before'));

    act(() => screen.getByTestId('rest-refresh').click());

    await waitFor(() => expect(screen.getByTestId('rest-second-name').textContent).toBe('After'));
  });

  it('still re-drains continuation pages when the first-page refetch rejects', async () => {
    renderProbe([
      firstPageMock(),
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: REST_PAGE },
        result: {
          data: {
            unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#two', scoutName: 'Initial' })], null, false),
          },
        },
      },
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: FIRST_PAGE },
        error: new GraphQLError('first page temporarily failed'),
      },
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: REST_PAGE },
        result: {
          data: {
            unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#two', scoutName: 'Refreshed' })], null, false),
          },
        },
      },
    ]);

    await waitFor(() => expect(screen.getByTestId('rest-second-name').textContent).toBe('Initial'));

    act(() => screen.getByTestId('rest-refresh').click());

    await waitFor(() => expect(screen.getByTestId('rest-second-name').textContent).toBe('Refreshed'));
  });
});
