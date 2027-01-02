/**
 * UnitAccessSection - unit admins and invites (Show & Sell, slice 2).
 *
 * Lists the unit's access grants with a Revoke action (disabled while the
 * caller is the sole admin, since a unit must keep at least one admin), lists
 * pending invites with Copy Code / Copy Link actions (the link points at the
 * shared accept-invite page in unit mode) and a Revoke action, and hosts the
 * Create Invite form (expiry 1-14 days, capped at 20 active invites per unit).
 * Every mutation carries a fresh `createIdempotencyKey()`.
 */

import React, { useRef, useState } from 'react';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  CircularProgress,
  Chip,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { ContentCopy as CopyIcon } from '@mui/icons-material';

import {
  CREATE_UNIT_INVITE,
  REVOKE_UNIT_ACCESS_GRANT,
  REVOKE_UNIT_INVITE,
} from '../../lib/unitGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import type { GqlUnitFieldsFragment } from '../../types';

/** One access grant, as fetched by the unit fragment. */
type UnitGrant = GqlUnitFieldsFragment['grants'][number];

/** One pending invite, as fetched by the unit fragment. */
type UnitInvite = GqlUnitFieldsFragment['invites'][number];

/** The server's cap on simultaneously active invites for one unit. */
const MAX_ACTIVE_INVITES = 20;

/** Invite expiry bounds the create-invite form accepts (days). */
const MIN_INVITE_DAYS = 1;
const MAX_INVITE_DAYS = 14;

/** The canonical clean-path accept-invite link for a unit invite code:
 * /accept-invite/unit/:code with the code percent-encoded, the path shape
 * AcceptInvitePage reads its mode and code from (zero query strings). */
const buildInviteLink = (inviteCode: string): string =>
  `${window.location.origin}/accept-invite/unit/${encodeURIComponent(inviteCode)}`;

/** Copies text to the clipboard without awaiting the (fire-and-forget) write. */
const copyToClipboard = (text: string): void => {
  void navigator.clipboard.writeText(text);
};

/** Validates the invite-expiry input; returns an error message or null. */
const validateInviteDays = (text: string): string | null => {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed)) {
    return `Invite expiry must be between ${MIN_INVITE_DAYS} and ${MAX_INVITE_DAYS} days`;
  }
  const days = Number(trimmed);
  if (days < MIN_INVITE_DAYS || days > MAX_INVITE_DAYS) {
    return `Invite expiry must be between ${MIN_INVITE_DAYS} and ${MAX_INVITE_DAYS} days`;
  }
  return null;
};

/** Best-effort label for a grant holder: display name, email, or account id. */
const getGrantHolderLabel = (grant: UnitGrant): string =>
  grant.displayName ?? grant.email ?? `Account ${grant.accountId}`;

/** True when any of the section's mutations is in flight. */
const anyMutationInFlight = (...flags: boolean[]): boolean => flags.some(Boolean);

interface AccessAlertsProps {
  formError: string | null;
  mutationError: string | null;
  onDismiss: () => void;
}

/** Stacks the validation and mutation-error alerts. */
const AccessAlerts: React.FC<AccessAlertsProps> = ({ formError, mutationError, onDismiss }) => (
  <Stack spacing={1}>
    {formError && (
      <Alert severity="error" onClose={onDismiss}>
        {formError}
      </Alert>
    )}
    {mutationError && (
      <Alert severity="error" onClose={onDismiss}>
        {mutationError}
      </Alert>
    )}
  </Stack>
);

interface GrantRowProps {
  grant: UnitGrant;
  canRevoke: boolean;
  busy: boolean;
  onRevoke: (grant: UnitGrant) => void;
}

/** One admin row: who they are, their role, and the revoke action. */
const GrantRow: React.FC<GrantRowProps> = ({ grant, canRevoke, busy, onRevoke }) => (
  <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" sx={{ py: 0.5 }}>
    <Typography sx={{ flexGrow: 1, minWidth: 0 }} noWrap>
      {getGrantHolderLabel(grant)}
    </Typography>
    <Chip label="Unit Admin" size="small" variant="outlined" />
    <Button
      color="error"
      size="small"
      onClick={() => onRevoke(grant)}
      disabled={!canRevoke || busy}
    >
      Revoke
    </Button>
  </Stack>
);

interface InviteRowProps {
  invite: UnitInvite;
  busy: boolean;
  onCopyCode: (invite: UnitInvite) => void;
  onCopyLink: (invite: UnitInvite) => void;
  onRevoke: (invite: UnitInvite) => void;
}

/** One pending invite: its code, expiry, and the copy/revoke actions. */
const InviteRow: React.FC<InviteRowProps> = ({ invite, busy, onCopyCode, onCopyLink, onRevoke }) => (
  <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" sx={{ py: 0.5 }}>
    <Typography sx={{ flexGrow: 1, minWidth: 0, fontFamily: 'monospace' }} noWrap>
      {invite.inviteCode}
    </Typography>
    <Typography variant="caption" color="text.secondary">
      expires {new Date(invite.expiresAt).toLocaleDateString()}
    </Typography>
    <Button size="small" startIcon={<CopyIcon />} onClick={() => onCopyCode(invite)}>
      Copy Code
    </Button>
    <Button size="small" startIcon={<CopyIcon />} onClick={() => onCopyLink(invite)}>
      Copy Link
    </Button>
    <Button color="error" size="small" onClick={() => onRevoke(invite)} disabled={busy}>
      Revoke
    </Button>
  </Stack>
);

interface CreateInviteFormProps {
  daysText: string;
  disabled: boolean;
  loading: boolean;
  onDaysChange: (value: string) => void;
  onSubmit: () => void;
}

/** The create-invite form: expiry days plus the submit button. */
const CreateInviteForm: React.FC<CreateInviteFormProps> = ({
  daysText,
  disabled,
  loading,
  onDaysChange,
  onSubmit,
}) => (
  <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
    <TextField
      label="Days Until Invite Expires"
      type="number"
      value={daysText}
      onChange={(event) => onDaysChange(event.target.value)}
      disabled={disabled || loading}
      inputProps={{ min: MIN_INVITE_DAYS, max: MAX_INVITE_DAYS, step: 1 }}
      helperText={`Between ${MIN_INVITE_DAYS} and ${MAX_INVITE_DAYS} days`}
      sx={{ maxWidth: 260 }}
    />
    <Button variant="contained" onClick={onSubmit} disabled={disabled || loading}>
      {loading ? <CircularProgress size={20} /> : 'Create Invite'}
    </Button>
  </Stack>
);

export interface UnitAccessSectionProps {
  unit: GqlUnitFieldsFragment;
  /** Refreshes the parent page after a successful mutation. */
  onUnitChanged: () => void;
}

export const UnitAccessSection: React.FC<UnitAccessSectionProps> = ({ unit, onUnitChanged }) => {
  const [inviteDaysText, setInviteDaysText] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const inviteIdempotencyKeyRef = useRef<string | null>(null);

  const rotateInviteIdempotencyKey = () => {
    inviteIdempotencyKeyRef.current = null;
  };

  const getInviteIdempotencyKey = (): string => {
    inviteIdempotencyKeyRef.current ??= createIdempotencyKey();
    return inviteIdempotencyKeyRef.current;
  };

  const handleError = (error: Error) => {
    setMutationError(error.message);
  };

  const [revokeGrant, { loading: revokingGrant }] = useMutation(REVOKE_UNIT_ACCESS_GRANT, {
    // Revoking an admin grant can revoke the CALLER's own Show & Sells hub
    // eligibility (e.g. they were the unit admin): refresh the sidebar's
    // access gate immediately while AppLayout stays mounted. The
    // operation-name form only refetches `MyShowAndSellAccess` while that
    // query is actively watched, so tests that never mount AppLayout see a
    // no-op.
    refetchQueries: ['MyShowAndSellAccess'],
    onCompleted: () => {
      onUnitChanged();
    },
    onError: handleError,
  });

  const [revokeInvite, { loading: revokingInvite }] = useMutation(REVOKE_UNIT_INVITE, {
    onCompleted: () => {
      onUnitChanged();
    },
    onError: handleError,
  });

  const [createInvite, { loading: creatingInvite }] = useMutation(CREATE_UNIT_INVITE, {
    onCompleted: () => {
      setInviteDaysText('');
      rotateInviteIdempotencyKey();
      onUnitChanged();
    },
    onError: handleError,
  });

  const busy = anyMutationInFlight(revokingGrant, revokingInvite, creatingInvite);
  // A unit must keep at least one admin, so revoking is refused at count <= 1.
  const isSoleAdmin = unit.adminCount <= 1;
  const atInviteCap = unit.activeInviteCount >= MAX_ACTIVE_INVITES;

  const handleRevokeGrant = async (grant: UnitGrant) => {
    setMutationError(null);
    try {
      await revokeGrant({
        variables: {
          input: {
            unitId: unit.unitId,
            targetAccountId: grant.accountId,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
    } catch {
      // onError already surfaced the message; swallow the rejection so it does
      // not surface as an unhandled promise rejection.
    }
  };

  const handleRevokeInvite = async (invite: UnitInvite) => {
    setMutationError(null);
    try {
      await revokeInvite({
        variables: {
          input: {
            unitId: unit.unitId,
            inviteCode: invite.inviteCode,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
    } catch {
      // onError already surfaced the message; swallow the rejection so it does
      // not surface as an unhandled promise rejection.
    }
  };

  const handleInviteDaysChange = (value: string) => {
    rotateInviteIdempotencyKey();
    setInviteDaysText(value);
  };

  const handleCreateInvite = async () => {
    const validationError = validateInviteDays(inviteDaysText);
    if (validationError) {
      setFormError(validationError);
      return;
    }
    setFormError(null);
    setMutationError(null);
    try {
      await createInvite({
        variables: {
          input: {
            unitId: unit.unitId,
            expiresInDays: Number(inviteDaysText.trim()),
            idempotencyKey: getInviteIdempotencyKey(),
          },
        },
      });
    } catch {
      // onError already surfaced the message; swallow the rejection so it does
      // not surface as an unhandled promise rejection.
    }
  };

  return (
    <Stack spacing={2}>
      <AccessAlerts
        formError={formError}
        mutationError={mutationError}
        onDismiss={() => {
          setFormError(null);
          setMutationError(null);
        }}
      />

      <Stack spacing={0}>
        <Typography variant="h6">Unit Admins</Typography>
        {isSoleAdmin && (
          <Typography variant="caption" color="text.secondary">
            You are the only unit admin, so access cannot be removed. Create an invite so another
            admin can take over first.
          </Typography>
        )}
        {unit.grants.map((grant) => (
          <GrantRow key={grant.accountId} grant={grant} canRevoke={!isSoleAdmin} busy={busy} onRevoke={(g) => { void handleRevokeGrant(g); }} />
        ))}
      </Stack>

      <Stack spacing={0}>
        <Typography variant="h6">Invites</Typography>
        {atInviteCap && (
          <Typography variant="caption" color="text.secondary">
            This unit already has {MAX_ACTIVE_INVITES} active invites; revoke one before creating
            another.
          </Typography>
        )}
        {unit.invites.length === 0 && (
          <Typography variant="body2" color="text.secondary">
            No pending invites.
          </Typography>
        )}
        {unit.invites.map((invite) => (
          <InviteRow
            key={invite.inviteCode}
            invite={invite}
            busy={busy}
            onCopyCode={(i) => copyToClipboard(i.inviteCode)}
            onCopyLink={(i) => copyToClipboard(buildInviteLink(i.inviteCode))}
            onRevoke={(i) => { void handleRevokeInvite(i); }}
          />
        ))}
      </Stack>

      <CreateInviteForm
        daysText={inviteDaysText}
        disabled={atInviteCap}
        loading={creatingInvite}
        onDaysChange={handleInviteDaysChange}
        onSubmit={() => { void handleCreateInvite(); }}
      />
    </Stack>
  );
};
