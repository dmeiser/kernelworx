import React, { useCallback, useEffect, useState } from 'react';
import { useMutation, useQuery } from '@apollo/client/react';
import {
  Box,
  Button,
  Card,
  IconButton,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import ContentCopyIcon from '@mui/icons-material/ContentCopy';
import PersonAddIcon from '@mui/icons-material/PersonAdd';
import {
  CREATE_UNIT_INVITE,
  LIST_UNIT_ADMINS,
  LIST_UNIT_INVITES,
  REVOKE_UNIT_ACCESS_GRANT,
  REVOKE_UNIT_INVITE,
} from '../lib/graphql';
import { ConfirmDialog } from './ConfirmDialog';
import { ErrorAlert, ErrorNote } from './ErrorAlert';
import { LoadingState } from './LoadingState';
import { QueryGate } from './QueryGate';
import { ConnectionRestNotice } from './ConnectionRestNotice';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import { formatDate } from '../lib/api-utils';
import { stripPrefix } from '../lib/ids';
import { UNIT_PAGE_SIZE, createWriteIntent, isStaleVersionError, newIdempotencyKey, refreshQuery } from '../lib/units';
import type { WriteIntent } from '../lib/units';
import type {
  GqlListUnitAdminsQuery,
  GqlListUnitInvitesQuery,
  GqlUnit,
  GqlUnitAccessGrant,
  GqlUnitInvite,
} from '../types/graphql-generated';

interface UnitAccessPanelProps {
  unit: GqlUnit;
  callerAccountId: string;
  onUnitChanged: () => Promise<unknown> | void;
}

interface PendingGrantRevocation {
  grant: GqlUnitAccessGrant;
  idempotencyKey: string;
}

export const UnitAccessPanel: React.FC<UnitAccessPanelProps> = ({ unit, callerAccountId, onUnitChanged }) => {
  const unitPage = { unitId: unit.unitId };
  const admins = useQuery<GqlListUnitAdminsQuery>(LIST_UNIT_ADMINS, {
    variables: { ...unitPage, page: { limit: UNIT_PAGE_SIZE } },
  });
  const invites = useQuery<GqlListUnitInvitesQuery>(LIST_UNIT_INVITES, {
    variables: { ...unitPage, page: { limit: UNIT_PAGE_SIZE } },
  });
  const completeAdmins = useCompleteConnection<GqlUnitAccessGrant>(admins.data?.unitAdmins, {
    query: LIST_UNIT_ADMINS,
    field: 'unitAdmins',
    limit: UNIT_PAGE_SIZE,
    variables: unitPage,
  });
  const completeInvites = useCompleteConnection<GqlUnitInvite>(invites.data?.unitInvites, {
    query: LIST_UNIT_INVITES,
    field: 'unitInvites',
    limit: UNIT_PAGE_SIZE,
    variables: unitPage,
  });
  const [createdCode, setCreatedCode] = useState<string | null>(null);
  const [inviteError, setInviteError] = useState<string | null>(null);
  const [revokeInviteCode, setRevokeInviteCode] = useState<string | null>(null);
  const [pendingGrant, setPendingGrant] = useState<PendingGrantRevocation | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const grantList = completeAdmins.items;
  const inviteList = completeInvites.items;
  const caller = stripPrefix(callerAccountId);
  const pendingAccountId = stripPrefix(readPendingAccount(pendingGrant));

  const refreshAdminsConn = completeAdmins.refresh;
  const refreshInvitesConn = completeInvites.refresh;
  const refetchAdminsQuery = admins.refetch;
  const refetchInvitesQuery = invites.refetch;
  const refreshAdmins = useCallback(
    () => refreshAdminsConn(() => refetchAdminsQuery()),
    [refreshAdminsConn, refetchAdminsQuery],
  );
  const refreshInvites = useCallback(
    () => refreshInvitesConn(() => refetchInvitesQuery()),
    [refreshInvitesConn, refetchInvitesQuery],
  );

  const { handleCreateInvite, handleRevokeInvite, handleRevokeGrant, creatingInvite } = useAccessMutations({
    unitId: unit.unitId,
    unitVersion: unit.version,
    invites: inviteList,
    revokeInviteCode,
    pendingGrant,
    refetchInvites: refreshInvites,
    refetchAdmins: refreshAdmins,
    onUnitChanged,
    setActionError,
    setCreatedCode,
    setInviteError,
    setRevokeInviteCode,
    setPendingGrant,
  });

  return (
    <QueryGate
      query={admins}
      loading={<LoadingState minHeight="200px" />}
      failure={<ErrorAlert message="Could not load Unit Admins." />}
    >
      <Box sx={{ pt: 2 }}>
        <ErrorNote message={actionError} />

        <AdminSection
          grants={grantList}
          callerAccountId={caller}
          lastAdmin={unit.adminCount <= 1}
          onRequestRevoke={(grant) => setPendingGrant({ grant, idempotencyKey: newIdempotencyKey() })}
        />

        <ConnectionRestNotice
          loading={completeAdmins.loadingRest || completeInvites.loadingRest}
          failed={completeAdmins.failedRest || completeInvites.failedRest}
        />

        <InviteSection
          invites={inviteList}
          createdCode={createdCode}
          inviteError={inviteError}
          creatingInvite={creatingInvite}
          onCreateInvite={() => void handleCreateInvite()}
          onRequestRevoke={setRevokeInviteCode}
        />

        <ConfirmDialog
          open={revokeInviteCode !== null}
          title="Revoke this invite?"
          confirmLabel="Revoke invite"
          confirmColor="error"
          onClose={() => setRevokeInviteCode(null)}
          onConfirm={handleRevokeInvite}
        >
          <Typography>
            The code stops working immediately and cannot be recovered. Anyone who has already used it keeps their
            access.
          </Typography>
        </ConfirmDialog>

        <ConfirmDialog
          open={pendingGrant !== null}
          title="Remove this Unit Admin?"
          confirmLabel="Remove Unit Admin"
          confirmColor="error"
          onClose={() => setPendingGrant(null)}
          onConfirm={handleRevokeGrant}
        >
          <GrantRemovalWarning grantAccountId={pendingAccountId} callerAccountId={caller} />
        </ConfirmDialog>
      </Box>
    </QueryGate>
  );
};

interface AccessMutationArgs {
  unitId: string;
  unitVersion: number;
  invites: readonly GqlUnitInvite[];
  revokeInviteCode: string | null;
  pendingGrant: PendingGrantRevocation | null;
  refetchInvites: () => Promise<unknown>;
  refetchAdmins: () => Promise<unknown>;
  onUnitChanged: () => Promise<unknown> | void;
  setActionError: (message: string | null) => void;
  setCreatedCode: (code: string | null) => void;
  setInviteError: (message: string | null) => void;
  setRevokeInviteCode: (code: string | null) => void;
  setPendingGrant: (pending: PendingGrantRevocation | null) => void;
}

interface PendingCreateWindow {
  baseline: Set<string>;
  appeared: string[];
}

function observedNewCodes(pending: PendingCreateWindow, codes: string[]): string[] {
  return [...new Set([...pending.appeared, ...codes.filter((code) => !pending.baseline.has(code))])];
}

function forgetRevokedInviteFromCreate(
  pending: PendingCreateWindow,
  revokedCode: string,
  activeCodes: string[],
): PendingCreateWindow | null {
  if (pending.appeared.length === 0) return pending;
  const remaining = pending.appeared.filter((code) => code !== revokedCode && activeCodes.includes(code));
  return remaining.length > 0 ? { ...pending, appeared: remaining } : null;
}

function applyLocalRevokeToCreateWindow(
  pendingRef: { current: PendingCreateWindow | null },
  intentRef: { current: WriteIntent },
  revokedCode: string,
  activeCodes: string[],
): void {
  if (pendingRef.current === null) return;
  const next = forgetRevokedInviteFromCreate(pendingRef.current, revokedCode, activeCodes);
  pendingRef.current = next;
  if (next === null) intentRef.current.reset();
}

function useAccessMutations(args: AccessMutationArgs) {
  const {
    unitId,
    unitVersion,
    invites,
    revokeInviteCode,
    pendingGrant,
    refetchInvites,
    refetchAdmins,
    onUnitChanged,
    setActionError,
    setCreatedCode,
    setInviteError,
    setRevokeInviteCode,
    setPendingGrant,
  } = args;
  const [createInvite, { loading: creatingInvite }] = useMutation(CREATE_UNIT_INVITE);
  const [revokeInvite] = useMutation(REVOKE_UNIT_INVITE);
  const [revokeGrant] = useMutation(REVOKE_UNIT_ACCESS_GRANT);
  const createInviteIntent = React.useRef(createWriteIntent());
  const createPending = React.useRef<PendingCreateWindow | null>(null);
  const inviteCodesRef = React.useRef<string[]>([]);
  const revokeInviteIntents = React.useRef(new Map<string, WriteIntent>());

  useEffect(() => {
    const codes = invites.map((invite) => invite.inviteCode);
    inviteCodesRef.current = codes;
    const pending = createPending.current;
    if (!pending) return;
    const appeared = pending.appeared.length > 0 ? pending.appeared : observedNewCodes(pending, codes);
    if (appeared.length > 0 && !appeared.some((code) => codes.includes(code))) {
      createInviteIntent.current.reset();
      createPending.current = null;
      return;
    }
    createPending.current = { ...pending, appeared };
  }, [invites]);

  const handleCreateInvite = useCallback(async () => {
    setInviteError(null);
    if (!createPending.current) {
      createPending.current = { baseline: new Set(inviteCodesRef.current), appeared: [] };
    }
    try {
      const result = await createInvite({
        variables: {
          input: {
            unitId,
            idempotency: { idempotencyKey: createInviteIntent.current.keyFor({ unitId }) },
          },
        },
      });
      createInviteIntent.current.reset();
      createPending.current = null;
      setCreatedCode(readInviteCode(result));
    } catch (mutationError) {
      setInviteError((mutationError as Error).message || 'Could not create an invite.');
    }
    await refreshQuery(refetchInvites);
  }, [createInvite, refetchInvites, setCreatedCode, setInviteError, unitId]);

  const handleRevokeInvite = useCallback(async () => {
    setRevokeInviteCode(null);
    if (!revokeInviteCode) return;
    const intent = revokeInviteIntents.current.get(revokeInviteCode) ?? createWriteIntent();
    revokeInviteIntents.current.set(revokeInviteCode, intent);
    try {
      await revokeInvite({
        variables: {
          input: {
            unitId,
            inviteCode: revokeInviteCode,
            idempotency: { idempotencyKey: intent.keyFor({ unitId, inviteCode: revokeInviteCode }) },
          },
        },
      });
      intent.reset();
      revokeInviteIntents.current.delete(revokeInviteCode);
      applyLocalRevokeToCreateWindow(createPending, createInviteIntent, revokeInviteCode, inviteCodesRef.current);
    } catch (mutationError) {
      setActionError((mutationError as Error).message || 'That invite could not be revoked.');
    }
    await refreshQuery(refetchInvites);
  }, [refetchInvites, revokeInvite, revokeInviteCode, setActionError, setRevokeInviteCode, unitId]);

  const handleRevokeGrant = useCallback(async () => {
    setPendingGrant(null);
    if (!pendingGrant) return;
    try {
      await revokeGrant({
        variables: {
          input: {
            unitId,
            accountId: pendingGrant.grant.accountId,
            version: { expectedVersion: unitVersion },
            idempotency: { idempotencyKey: pendingGrant.idempotencyKey },
          },
        },
      });
    } catch (mutationError) {
      setActionError(describeGrantFailure(mutationError));
    }
    await Promise.all([refreshQuery(refetchAdmins), refreshQuery(refetchInvites), refreshQuery(onUnitChanged)]);
  }, [
    onUnitChanged,
    pendingGrant,
    refetchAdmins,
    refetchInvites,
    revokeGrant,
    setActionError,
    setPendingGrant,
    unitId,
    unitVersion,
  ]);

  return { handleCreateInvite, handleRevokeInvite, handleRevokeGrant, creatingInvite };
}

function readInviteCode(result: unknown): string | null {
  const code = (result as { data?: { createUnitInvite?: { inviteCode?: string } } } | undefined)?.data?.createUnitInvite
    ?.inviteCode;
  return code ?? null;
}

function readPendingAccount(pending: PendingGrantRevocation | null): string {
  return pending?.grant.accountId ?? '';
}

function describeGrantFailure(mutationError: unknown): string {
  if (isStaleVersionError(mutationError)) return 'This Unit changed while you were working. Reload it and try again.';
  return (mutationError as Error).message || 'That Unit Admin could not be removed.';
}

const AdminSection: React.FC<{
  grants: GqlUnitAccessGrant[];
  callerAccountId: string;
  lastAdmin: boolean;
  onRequestRevoke: (grant: GqlUnitAccessGrant) => void;
}> = ({ grants, callerAccountId, lastAdmin, onRequestRevoke }) => (
  <Box sx={{ mb: 3 }}>
    <Typography variant="h6" gutterBottom>
      Unit Admins
    </Typography>
    <Typography color="text.secondary" sx={{ mb: 2 }}>
      Every Unit Admin (Popcorn Kernel) has the same access to settings, invites, roster, and campaigns.
    </Typography>
    <Card variant="outlined">
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Unit Admin</TableCell>
            <TableCell>Role</TableCell>
            <TableCell align="right">Remove</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {grants.map((grant) => (
            <AdminRow
              key={grant.accountId}
              grant={grant}
              isSelf={stripPrefix(grant.accountId) === callerAccountId}
              removeBlocked={lastAdmin}
              onRequestRevoke={onRequestRevoke}
            />
          ))}
        </TableBody>
      </Table>
    </Card>
  </Box>
);

const AdminRow: React.FC<{
  grant: GqlUnitAccessGrant;
  isSelf: boolean;
  removeBlocked: boolean;
  onRequestRevoke: (grant: GqlUnitAccessGrant) => void;
}> = ({ grant, isSelf, removeBlocked, onRequestRevoke }) => (
  <TableRow data-testid={`admin-row-${grant.accountId}`}>
    <TableCell>
      <AdminLabel grant={grant} isSelf={isSelf} />
    </TableCell>
    <TableCell data-testid={`role-${grant.accountId}`}>Unit Admin</TableCell>
    <TableCell align="right">
      <GrantRemovalControl grant={grant} removeBlocked={removeBlocked} onRequestRevoke={onRequestRevoke} />
    </TableCell>
  </TableRow>
);

const AdminLabel: React.FC<{ grant: GqlUnitAccessGrant; isSelf: boolean }> = ({ grant, isSelf }) => (
  <>
    {grant.name || grant.email || grant.accountId}
    {isSelf ? ' (you)' : ''}
  </>
);

const GrantRemovalControl: React.FC<{
  grant: GqlUnitAccessGrant;
  removeBlocked: boolean;
  onRequestRevoke: (grant: GqlUnitAccessGrant) => void;
}> = ({ grant, removeBlocked, onRequestRevoke }) => {
  if (removeBlocked) {
    return (
      <Tooltip title="A Unit keeps at least one Unit Admin. Invite another Unit Admin first.">
        <span>
          <Button size="small" disabled data-testid={`revoke-blocked-${grant.accountId}`}>
            Remove
          </Button>
        </span>
      </Tooltip>
    );
  }
  return (
    <Button size="small" color="error" onClick={() => onRequestRevoke(grant)} data-testid={`revoke-${grant.accountId}`}>
      Remove
    </Button>
  );
};

const GrantRemovalWarning: React.FC<{ grantAccountId: string; callerAccountId: string }> = ({
  grantAccountId,
  callerAccountId,
}) => (
  <Typography>
    {grantAccountId === callerAccountId
      ? 'You are removing your own access. This Unit leaves your list immediately.'
      : 'They lose access to this Unit immediately. Their past actions stay in the Unit history.'}
  </Typography>
);

const InviteSection: React.FC<{
  invites: GqlUnitInvite[];
  createdCode: string | null;
  inviteError: string | null;
  creatingInvite: boolean;
  onCreateInvite: () => void;
  onRequestRevoke: (code: string) => void;
}> = ({ invites, createdCode, inviteError, creatingInvite, onCreateInvite, onRequestRevoke }) => (
  <Box>
    <Typography variant="h6" gutterBottom>
      Invites
    </Typography>
    <Typography color="text.secondary" sx={{ mb: 2 }}>
      An invite is a 16-character code, valid for 14 days and usable once. Only codes that can still be redeemed are
      listed.
    </Typography>
    <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 2 }}>
      <Button
        variant="contained"
        startIcon={<PersonAddIcon />}
        onClick={onCreateInvite}
        disabled={creatingInvite}
        data-testid="create-invite"
      >
        {creatingInvite ? 'Creating…' : 'Create invite'}
      </Button>
      <Typography variant="body2" color="text.secondary" data-testid="active-invite-count">
        {invites.length} active invite{invites.length === 1 ? '' : 's'}
      </Typography>
    </Stack>
    <ErrorNote message={inviteError} />
    <NewInviteCode code={createdCode} />
    <Card variant="outlined">
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Code</TableCell>
            <TableCell>Created by</TableCell>
            <TableCell>Expires</TableCell>
            <TableCell align="right">Revoke</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {invites.map((invite) => (
            <InviteRow key={invite.inviteCode} invite={invite} onRequestRevoke={onRequestRevoke} />
          ))}
          {invites.length === 0 && (
            <TableRow>
              <TableCell colSpan={4}>
                <Box sx={{ p: 2 }}>
                  <Typography color="text.secondary">No invites are waiting.</Typography>
                </Box>
              </TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>
    </Card>
  </Box>
);

const InviteRow: React.FC<{ invite: GqlUnitInvite; onRequestRevoke: (code: string) => void }> = ({
  invite,
  onRequestRevoke,
}) => (
  <TableRow data-testid={`invite-row-${invite.inviteCode}`}>
    <TableCell>{invite.inviteCode}</TableCell>
    <TableCell>{invite.createdByAccountId}</TableCell>
    <TableCell>{formatDate(invite.expiresAt, 'local') || invite.expiresAt}</TableCell>
    <TableCell align="right">
      <Button
        size="small"
        onClick={() => onRequestRevoke(invite.inviteCode)}
        data-testid={`revoke-invite-${invite.inviteCode}`}
      >
        Revoke
      </Button>
    </TableCell>
  </TableRow>
);

const NewInviteCode: React.FC<{ code: string | null }> = ({ code }) => {
  if (!code) return null;
  return (
    <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 2 }}>
      <Typography data-testid="invite-code-value">Share this code with the Unit Admin you are inviting: {code}</Typography>
      <IconButton
        size="small"
        aria-label="Copy invite code"
        data-testid="copy-invite"
        onClick={() => void copyText(code)}
      >
        <ContentCopyIcon fontSize="small" />
      </IconButton>
    </Stack>
  );
};

function copyText(value: string): Promise<void> | undefined {
  return navigator.clipboard?.writeText(value);
}
