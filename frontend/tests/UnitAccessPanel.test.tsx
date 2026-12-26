
import type { ComponentProps } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { ApolloClient, ApolloLink, InMemoryCache } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MockLink } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import { UnitAccessPanel } from '../src/components/UnitAccessPanel';
import {
  CREATE_UNIT_INVITE,
  LIST_UNIT_ADMINS,
  LIST_UNIT_INVITES,
  REVOKE_UNIT_ACCESS_GRANT,
  REVOKE_UNIT_INVITE,
} from '../src/lib/graphql';
import { UNIT_PAGE_SIZE } from '../src/lib/units';
import { grantFixture, inviteFixture, unitFixture } from './helpers/unitFixtures';

const UNIT_ID = 'UNIT#pack-3149';
const CALLER = 'ACCOUNT#avery';
const ADMIN_PAGE = { unitId: UNIT_ID, page: { limit: UNIT_PAGE_SIZE } };

const confirmDialogOnConfirm = vi.hoisted(() => [] as Array<() => Promise<void> | void>);

vi.mock('../src/components/ConfirmDialog', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/components/ConfirmDialog')>();
  const ReactModule = await import('react');
  return {
    ...actual,
    ConfirmDialog: (props: ComponentProps<typeof actual.ConfirmDialog>) => {
      confirmDialogOnConfirm.push(props.onConfirm);
      return ReactModule.createElement(actual.ConfirmDialog, props);
    },
  };
});

let keySequence = 0;

beforeEach(() => {
  keySequence = 0;
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

const adminsQuery = (items: unknown[]) => ({
  request: { query: LIST_UNIT_ADMINS, variables: ADMIN_PAGE },
  result: {
    data: {
      unitAdmins: {
        __typename: 'UnitAccessGrantConnection',
        items,
        pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
      },
    },
  },
});

const invitesQuery = (items: unknown[]) => ({
  request: { query: LIST_UNIT_INVITES, variables: ADMIN_PAGE },
  result: {
    data: {
      unitInvites: {
        __typename: 'UnitInviteConnection',
        items,
        pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
      },
    },
  },
});

function renderPanel(mocks: unknown[], unit = unitFixture(), onUnitChanged = vi.fn()) {
  render(
    <MockedProvider mocks={mocks as never}>
      <UnitAccessPanel unit={unit} callerAccountId={CALLER} onUnitChanged={onUnitChanged} />
    </MockedProvider>,
  );
  return onUnitChanged;
}

describe('UnitAccessPanel', () => {
  it('shows every admin with the one equal role, and no permission levels to choose', async () => {
    const grants = [grantFixture({ accountId: 'ACCOUNT#avery', name: 'Avery Admin' }), grantFixture()];
    renderPanel([adminsQuery(grants), invitesQuery([])]);

    const averyRow = await screen.findByTestId('admin-row-ACCOUNT#avery');
    const caseyRow = screen.getByTestId('admin-row-account-casey');
    expect(within(averyRow).getByTestId('role-ACCOUNT#avery')).toHaveTextContent('Unit Admin');
    expect(within(caseyRow).getByTestId('role-account-casey')).toHaveTextContent('Unit Admin');
    expect(within(averyRow).getByText(/\(you\)/)).toBeInTheDocument();

    expect(screen.getByRole('heading', { name: 'Unit Admins' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Unit Admin' })).toBeInTheDocument();
    expect(document.querySelector('.MuiSelect-select')).toBeNull();
    expect(screen.queryByText(/READ|WRITE|view only|read only/i)).not.toBeInTheDocument();
    expect(
      screen.getByText(
        'Every Unit Admin (Popcorn Kernel) has the same access to settings, invites, roster, and campaigns.',
      ),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/Popcorn Kernel/)).toHaveLength(1);
  });

  it('preserves mutation callback identities across unrelated re-renders', async () => {
    const grants = [grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()];
    const unit = unitFixture({ adminCount: 2 });
    const onUnitChanged = vi.fn();
    const { rerender } = render(
      <MockedProvider mocks={[adminsQuery(grants), invitesQuery([])]}>
        <UnitAccessPanel unit={unit} callerAccountId={CALLER} onUnitChanged={onUnitChanged} />
      </MockedProvider>,
    );
    await screen.findByTestId('admin-row-account-casey');

    confirmDialogOnConfirm.length = 0;
    rerender(
      <MockedProvider mocks={[adminsQuery(grants), invitesQuery([])]}>
        <UnitAccessPanel unit={{ ...unit }} callerAccountId={CALLER} onUnitChanged={onUnitChanged} />
      </MockedProvider>,
    );
    const afterRerender = confirmDialogOnConfirm.slice(-2);

    confirmDialogOnConfirm.length = 0;
    rerender(
      <MockedProvider mocks={[adminsQuery(grants), invitesQuery([])]}>
        <UnitAccessPanel unit={{ ...unit }} callerAccountId={CALLER} onUnitChanged={onUnitChanged} />
      </MockedProvider>,
    );
    const afterSecondRerender = confirmDialogOnConfirm.slice(-2);
    expect(afterRerender).toHaveLength(2);
    expect(afterSecondRerender[0]).toBe(afterRerender[0]);
    expect(afterSecondRerender[1]).toBe(afterRerender[1]);
  });

  it('will not let the last remaining admin be removed from here', async () => {
    renderPanel([adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery', name: 'Avery Admin' })]), invitesQuery([])], unitFixture({ adminCount: 1 }));

    const blocked = await screen.findByTestId('revoke-blocked-ACCOUNT#avery');
    expect(blocked).toBeDisabled();
  });

  it('revokes an invite code and drops it from the list of redeemable codes', async () => {
    const invite = inviteFixture();
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([invite]),
      {
        request: {
          query: REVOKE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, inviteCode: invite.inviteCode, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        result: { data: { revokeUnitInvite: true } },
      },
      invitesQuery([]),
    ];
    renderPanel(mocks);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId(`revoke-invite-${invite.inviteCode}`));
    await user.click(await screen.findByRole('button', { name: 'Revoke invite' }));

    expect(await screen.findByText('No invites are waiting.')).toBeInTheDocument();
    expect(screen.getByTestId('active-invite-count')).toHaveTextContent('0 active invites');
  });

  it('shows a new invite code once, at the moment it is created', async () => {
    const created = inviteFixture({ inviteCode: 'TESTCODE123456789' });
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        result: { data: { createUnitInvite: created } },
      },
      invitesQuery([created]),
    ];
    renderPanel(mocks);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('create-invite'));

    expect(await screen.findByTestId('invite-code-value')).toHaveTextContent(
      'Share this code with the Unit Admin you are inviting: TESTCODE123456789',
    );
    expect(await screen.findByTestId(`invite-row-${created.inviteCode}`)).toBeInTheDocument();
  });

  it('reports the server refusing a removal that would leave the Unit with no admin', async () => {
    const grants = [grantFixture({ accountId: 'ACCOUNT#avery', name: 'Avery Admin' }), grantFixture()];
    const onUnitChanged = renderPanel(
      [
        adminsQuery(grants),
        invitesQuery([]),
        {
          request: {
            query: REVOKE_UNIT_ACCESS_GRANT,
            variables: {
              input: {
                unitId: UNIT_ID,
                accountId: 'account-casey',
                version: { expectedVersion: 3 },
                idempotency: { idempotencyKey: 'test-idem-1' },
              },
            },
          },
          error: new GraphQLError('A Unit keeps at least one admin.', { extensions: { code: 'FORBIDDEN' } }),
        },
        adminsQuery(grants),
        invitesQuery([]),
      ],
      unitFixture({ adminCount: 2 }),
    );

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('revoke-account-casey'));
    expect(screen.getByText('Remove this Unit Admin?')).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Remove Unit Admin' }));

    expect(await screen.findByText('A Unit keeps at least one admin.')).toBeInTheDocument();
    expect(await screen.findByTestId('admin-row-account-casey')).toBeInTheDocument();
    expect(onUnitChanged).toHaveBeenCalled();
  });

  it('says why an invite could not be created', async () => {
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: new GraphQLError('This Unit already has 20 invites waiting.', { extensions: { code: 'CONFLICT' } }),
      },
      { ...invitesQuery([]), delay: 250 },
    ];
    renderPanel(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('create-invite'));

    expect(await screen.findByText('This Unit already has 20 invites waiting.')).toBeInTheDocument();
    expect(screen.queryByTestId('invite-code-value')).not.toBeInTheDocument();
  });

  it('ARCH-4: retrying a failed createInvite replays the key, and creating another after success mints a new key', async () => {
    const first = inviteFixture({ inviteCode: 'TESTCODE111111111' });
    const second = inviteFixture({ inviteCode: 'TESTCODE222222222' });
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: new Error('network dropped'),
      },
      invitesQuery([]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        result: { data: { createUnitInvite: first } },
      },
      invitesQuery([first]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-2' } } },
        },
        result: { data: { createUnitInvite: second } },
      },
      invitesQuery([first, second]),
    ];
    renderPanel(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('create-invite'));
    expect(await screen.findByText('network dropped')).toBeInTheDocument();

    await user.click(screen.getByTestId('create-invite'));
    expect(await screen.findByTestId('invite-code-value')).toHaveTextContent('TESTCODE111111111');

    await user.click(screen.getByTestId('create-invite'));
    await waitFor(() => expect(screen.getByTestId('invite-code-value')).toHaveTextContent('TESTCODE222222222'));
  });

  it('ARCH-4: revoking an invite does not evict a pending createInvite replay key', async () => {
    const existing = inviteFixture({ inviteCode: 'TESTCODE999999999' });
    const created = inviteFixture({ inviteCode: 'TESTCODE111111111' });
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([existing]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: new Error('network dropped'),
      },
      invitesQuery([existing]),
      {
        request: {
          query: REVOKE_UNIT_INVITE,
          variables: {
            input: { unitId: UNIT_ID, inviteCode: existing.inviteCode, idempotency: { idempotencyKey: 'test-idem-2' } },
          },
        },
        result: { data: { revokeUnitInvite: true } },
      },
      invitesQuery([]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        result: { data: { createUnitInvite: created } },
      },
      invitesQuery([created]),
    ];
    renderPanel(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('create-invite'));
    expect(await screen.findByText('network dropped')).toBeInTheDocument();

    await user.click(screen.getByTestId(`revoke-invite-${existing.inviteCode}`));
    await user.click(await screen.findByRole('button', { name: 'Revoke invite' }));
    expect(await screen.findByText('No invites are waiting.')).toBeInTheDocument();

    await user.click(screen.getByTestId('create-invite'));
    expect(await screen.findByTestId('invite-code-value')).toHaveTextContent('TESTCODE111111111');
  });

  it('ARCH-4: retrying after refetch reveals a still-active committed invite replays the original key', async () => {
    const committed = inviteFixture({ inviteCode: 'TESTCODE111111111' });
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: new Error('network dropped'),
      },
      invitesQuery([committed]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        result: { data: { createUnitInvite: committed } },
      },
      invitesQuery([committed]),
    ];
    renderPanel(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('create-invite'));
    expect(await screen.findByText('network dropped')).toBeInTheDocument();
    expect(await screen.findByTestId(`invite-row-${committed.inviteCode}`)).toBeInTheDocument();

    await user.click(screen.getByTestId('create-invite'));
    expect(await screen.findByTestId('invite-code-value')).toHaveTextContent(committed.inviteCode);
    expect(screen.getAllByTestId(`invite-row-${committed.inviteCode}`)).toHaveLength(1);
  });

  it('ARCH-4: creating again after a dropped invite appears on refetch and is revoked mints a new key', async () => {
    const committed = inviteFixture({ inviteCode: 'TESTCODE111111111' });
    const fresh = inviteFixture({ inviteCode: 'TESTCODE222222222' });
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: new Error('network dropped'),
      },
      invitesQuery([committed]),
      {
        request: {
          query: REVOKE_UNIT_INVITE,
          variables: {
            input: { unitId: UNIT_ID, inviteCode: committed.inviteCode, idempotency: { idempotencyKey: 'test-idem-2' } },
          },
        },
        result: { data: { revokeUnitInvite: true } },
      },
      invitesQuery([]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-3' } } },
        },
        result: { data: { createUnitInvite: fresh } },
      },
      invitesQuery([fresh]),
    ];
    renderPanel(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('create-invite'));
    expect(await screen.findByText('network dropped')).toBeInTheDocument();
    expect(await screen.findByTestId(`invite-row-${committed.inviteCode}`)).toBeInTheDocument();

    await user.click(screen.getByTestId(`revoke-invite-${committed.inviteCode}`));
    await user.click(await screen.findByRole('button', { name: 'Revoke invite' }));
    expect(await screen.findByText('No invites are waiting.')).toBeInTheDocument();

    await user.click(screen.getByTestId('create-invite'));
    expect(await screen.findByTestId('invite-code-value')).toHaveTextContent('TESTCODE222222222');
  });

  it('ARCH-4: a later post-baseline invite does not pin K1 after the dropped create invite disappears', async () => {
    const existing = inviteFixture({ inviteCode: 'TESTCODE999999999' });
    const committed = inviteFixture({ inviteCode: 'TESTCODE111111111' });
    const concurrent = inviteFixture({ inviteCode: 'TESTCODE555555555' });
    const fresh = inviteFixture({ inviteCode: 'TESTCODE333333333' });
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([existing]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: new Error('network dropped'),
      },
      invitesQuery([existing, committed]),
      {
        request: {
          query: REVOKE_UNIT_INVITE,
          variables: {
            input: { unitId: UNIT_ID, inviteCode: existing.inviteCode, idempotency: { idempotencyKey: 'test-idem-2' } },
          },
        },
        result: { data: { revokeUnitInvite: true } },
      },
      invitesQuery([concurrent]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-3' } } },
        },
        result: { data: { createUnitInvite: fresh } },
      },
      invitesQuery([concurrent, fresh]),
    ];
    renderPanel(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('create-invite'));
    expect(await screen.findByText('network dropped')).toBeInTheDocument();
    expect(await screen.findByTestId(`invite-row-${committed.inviteCode}`)).toBeInTheDocument();

    await user.click(screen.getByTestId(`revoke-invite-${existing.inviteCode}`));
    await user.click(await screen.findByRole('button', { name: 'Revoke invite' }));
    await waitFor(() => expect(screen.queryByTestId(`invite-row-${committed.inviteCode}`)).not.toBeInTheDocument());
    expect(screen.getByTestId(`invite-row-${concurrent.inviteCode}`)).toBeInTheDocument();

    await user.click(screen.getByTestId('create-invite'));
    expect(await screen.findByTestId('invite-code-value')).toHaveTextContent(fresh.inviteCode);
    expect(await screen.findByTestId(`invite-row-${fresh.inviteCode}`)).toBeInTheDocument();
  });

  it('ARCH-4: locally revoking the committed invite resets K1 even when refetch still echoes it', async () => {
    const committed = inviteFixture({ inviteCode: 'TESTCODE111111111' });
    const fresh = inviteFixture({ inviteCode: 'TESTCODE222222222' });
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: new Error('network dropped'),
      },
      invitesQuery([committed]),
      {
        request: {
          query: REVOKE_UNIT_INVITE,
          variables: {
            input: { unitId: UNIT_ID, inviteCode: committed.inviteCode, idempotency: { idempotencyKey: 'test-idem-2' } },
          },
        },
        result: { data: { revokeUnitInvite: true } },
      },
      invitesQuery([committed]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-3' } } },
        },
        result: { data: { createUnitInvite: fresh } },
      },
      invitesQuery([fresh]),
    ];
    renderPanel(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('create-invite'));
    expect(await screen.findByText('network dropped')).toBeInTheDocument();
    expect(await screen.findByTestId(`invite-row-${committed.inviteCode}`)).toBeInTheDocument();

    await user.click(screen.getByTestId(`revoke-invite-${committed.inviteCode}`));
    await user.click(await screen.findByRole('button', { name: 'Revoke invite' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    await user.click(screen.getByTestId('create-invite'));
    expect(await screen.findByTestId('invite-code-value')).toHaveTextContent(fresh.inviteCode);
    await waitFor(() => expect(screen.getByTestId(`invite-row-${fresh.inviteCode}`)).toBeInTheDocument());
  });

  it('ARCH-4: revoking a second invite does not evict a pending revokeInvite replay key', async () => {
    const inviteA = inviteFixture({ inviteCode: 'TESTCODE111111111' });
    const inviteB = inviteFixture({ inviteCode: 'TESTCODE222222222' });
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([inviteA, inviteB]),
      {
        request: {
          query: REVOKE_UNIT_INVITE,
          variables: {
            input: { unitId: UNIT_ID, inviteCode: inviteA.inviteCode, idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        error: new Error('network dropped'),
      },
      invitesQuery([inviteA, inviteB]),
      {
        request: {
          query: REVOKE_UNIT_INVITE,
          variables: {
            input: { unitId: UNIT_ID, inviteCode: inviteB.inviteCode, idempotency: { idempotencyKey: 'test-idem-2' } },
          },
        },
        result: { data: { revokeUnitInvite: true } },
      },
      invitesQuery([inviteA]),
      {
        request: {
          query: REVOKE_UNIT_INVITE,
          variables: {
            input: { unitId: UNIT_ID, inviteCode: inviteA.inviteCode, idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { revokeUnitInvite: true } },
      },
      invitesQuery([]),
    ];
    const sent: Array<{ inviteCode: string; key: string }> = [];
    const recording = new ApolloLink((operation, forward) => {
      if (operation.operationName === 'RevokeUnitInvite') {
        const input = operation.variables.input as { inviteCode: string; idempotency: { idempotencyKey: string } };
        sent.push({ inviteCode: input.inviteCode, key: input.idempotency.idempotencyKey });
      }
      return forward(operation);
    });
    const client = new ApolloClient({ link: recording.concat(new MockLink(mocks as never)), cache: new InMemoryCache() });
    render(
      <ApolloProvider client={client}>
        <UnitAccessPanel unit={unitFixture()} callerAccountId={CALLER} onUnitChanged={vi.fn()} />
      </ApolloProvider>,
    );
    const user = userEvent.setup();

    await user.click(await screen.findByTestId(`revoke-invite-${inviteA.inviteCode}`));
    await user.click(await screen.findByRole('button', { name: 'Revoke invite' }));
    expect(await screen.findByText('network dropped')).toBeInTheDocument();
    await waitFor(() => expect(sent).toHaveLength(1));

    await user.click(screen.getByTestId(`revoke-invite-${inviteB.inviteCode}`));
    await user.click(await screen.findByRole('button', { name: 'Revoke invite' }));
    await waitFor(() => expect(screen.queryByTestId(`invite-row-${inviteB.inviteCode}`)).not.toBeInTheDocument());
    await waitFor(() => expect(sent).toHaveLength(2));

    await user.click(screen.getByTestId(`revoke-invite-${inviteA.inviteCode}`));
    await user.click(await screen.findByRole('button', { name: 'Revoke invite' }));
    expect(await screen.findByText('No invites are waiting.')).toBeInTheDocument();
    await waitFor(() => expect(sent).toHaveLength(3));
    expect(sent).toEqual([
      { inviteCode: inviteA.inviteCode, key: 'test-idem-1' },
      { inviteCode: inviteB.inviteCode, key: 'test-idem-2' },
      { inviteCode: inviteA.inviteCode, key: 'test-idem-1' },
    ]);
    const errorAlerts = [...document.querySelectorAll('.MuiAlert-standardError')].map((el) => el.textContent);
    expect(errorAlerts).toEqual(['network dropped']);
  });

  it('names a stale Unit version as a reload, not a retry', async () => {
    const grants = [grantFixture({ accountId: 'ACCOUNT#avery', name: 'Avery Admin' }), grantFixture()];
    const onUnitChanged = renderPanel([
      adminsQuery(grants),
      invitesQuery([]),
      {
        request: {
          query: REVOKE_UNIT_ACCESS_GRANT,
          variables: {
            input: {
              unitId: UNIT_ID,
              accountId: 'account-casey',
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        error: new GraphQLError('The Unit changed underneath this write.', {
          extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
      adminsQuery(grants),
      invitesQuery([]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('revoke-account-casey'));
    await user.click(await screen.findByRole('button', { name: 'Remove Unit Admin' }));

    expect(await screen.findByText('This Unit changed while you were working. Reload it and try again.')).toBeInTheDocument();
    expect(onUnitChanged).toHaveBeenCalled();
  });

  it('offers the new code for copying, and shows an unreadable expiry as it was stored', async () => {
    const created = inviteFixture({ inviteCode: 'TESTCODE123456789', expiresAt: 'not a date' });
    const mocks = [
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([]),
      {
        request: {
          query: CREATE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        result: { data: { createUnitInvite: created } },
      },
      invitesQuery([created]),
    ];
    renderPanel(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('create-invite'));
    await user.click(await screen.findByTestId('copy-invite'));

    expect(screen.getByTestId('invite-code-value')).toHaveTextContent('TESTCODE123456789');
    expect(await screen.findByText('not a date')).toBeInTheDocument();
  });

  it('renders a valid invite expiry using the browser default locale date format', async () => {
    const expiresAt = '2026-01-18T12:00:00Z';
    renderPanel([
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([inviteFixture({ inviteCode: 'LOCAL-DATE-1', expiresAt })]),
    ]);

    const row = await screen.findByTestId('invite-row-LOCAL-DATE-1');
    expect(row).toHaveTextContent(new Date(expiresAt).toLocaleDateString());
    expect(row).not.toHaveTextContent('Jan 18, 2026');
  });

  it('names each admin by whatever the grant carries', async () => {
    const grants = [
      grantFixture({ accountId: 'ACCOUNT#nameless', name: null, email: 'nameless@example.com' }),
      grantFixture({ accountId: 'ACCOUNT#faceless', name: null, email: null }),
    ];
    renderPanel([adminsQuery(grants), invitesQuery([])], unitFixture({ adminCount: 3 }));

    expect((await screen.findByTestId('admin-row-ACCOUNT#nameless')).textContent).toContain('nameless@example.com');
    expect(screen.getByTestId('admin-row-ACCOUNT#faceless').textContent).toContain('ACCOUNT#faceless');
  });

  it('says plainly when an admin is removing themselves', async () => {
    const grants = [grantFixture({ accountId: 'ACCOUNT#avery', name: 'Avery Admin' }), grantFixture()];
    renderPanel([
      adminsQuery(grants),
      invitesQuery([]),
      {
        request: {
          query: REVOKE_UNIT_ACCESS_GRANT,
          variables: {
            input: {
              unitId: UNIT_ID,
              accountId: 'ACCOUNT#avery',
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { revokeUnitAccessGrant: unitFixture({ adminCount: 1 }) } },
      },
      adminsQuery([grantFixture()]),
      invitesQuery([]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('revoke-ACCOUNT#avery'));
    expect(await screen.findByText('You are removing your own access. This Unit leaves your list immediately.')).toBeInTheDocument();
    await user.click(within(screen.getAllByRole('dialog').at(-1) as HTMLElement).getByRole('button', { name: 'Remove Unit Admin' }));
    await waitFor(() => expect(screen.queryByTestId('admin-row-ACCOUNT#avery')).not.toBeInTheDocument());
  });

  it('states a refusal to create an invite even when the server sends no reason', async () => {
    const grants = [grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()];
    renderPanel([
      adminsQuery(grants),
      invitesQuery([]),
      {
        request: { query: CREATE_UNIT_INVITE, variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } } },
        error: new Error(''),
      },
      invitesQuery([]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('create-invite'));

    expect(await screen.findByText('Could not create an invite.')).toBeInTheDocument();
  });

  it('keeps the invite list honest when a revoke is refused without a reason', async () => {
    const invite = inviteFixture();
    renderPanel([
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([invite]),
      {
        request: {
          query: REVOKE_UNIT_INVITE,
          variables: { input: { unitId: UNIT_ID, inviteCode: invite.inviteCode, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: new Error(''),
      },
      invitesQuery([invite]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId(`revoke-invite-${invite.inviteCode}`));
    await user.click(await screen.findByRole('button', { name: 'Revoke invite' }));

    expect(await screen.findByText('That invite could not be revoked.')).toBeInTheDocument();
    expect(await screen.findByTestId(`invite-row-${invite.inviteCode}`)).toBeInTheDocument();
  });

  it('shows no code to share when the server answers without one', async () => {
    renderPanel([
      adminsQuery([grantFixture({ accountId: 'ACCOUNT#avery' }), grantFixture()]),
      invitesQuery([]),
      {
        request: { query: CREATE_UNIT_INVITE, variables: { input: { unitId: UNIT_ID, idempotency: { idempotencyKey: 'test-idem-1' } } } },
        result: { data: { createUnitInvite: {} } },
      },
      invitesQuery([]),
    ]);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('create-invite'));

    expect(await screen.findByText('No invites are waiting.')).toBeInTheDocument();
    expect(screen.queryByTestId('invite-code-value')).not.toBeInTheDocument();
  });

  it('lists every admin, not the first page of them', async () => {
    const extra = [
      grantFixture({ accountId: 'ACCOUNT#ten' }),
      grantFixture({ accountId: 'ACCOUNT#eleven' }),
    ];
    const mocks = [
      {
        request: { query: LIST_UNIT_ADMINS, variables: ADMIN_PAGE },
        result: {
          data: {
            unitAdmins: {
              __typename: 'UnitAccessGrantConnection',
              items: [grantFixture({ accountId: 'ACCOUNT#avery' })],
              pageInfo: { __typename: 'PageInfo', endCursor: 'admins-cursor-2', hasNextPage: true },
            },
          },
        },
      },
      {
        request: { query: LIST_UNIT_ADMINS, variables: { ...ADMIN_PAGE, page: { limit: UNIT_PAGE_SIZE, cursor: 'admins-cursor-2' } } },
        result: {
          data: {
            unitAdmins: {
              __typename: 'UnitAccessGrantConnection',
              items: extra,
              pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
            },
          },
        },
      },
      invitesQuery([]),
    ];
    renderPanel(mocks, unitFixture({ adminCount: 3 }));

    expect(await screen.findByTestId('admin-row-ACCOUNT#avery')).toBeInTheDocument();
    expect(await screen.findByTestId('admin-row-ACCOUNT#ten')).toBeInTheDocument();
    expect(await screen.findByTestId('admin-row-ACCOUNT#eleven')).toBeInTheDocument();
  });
});
