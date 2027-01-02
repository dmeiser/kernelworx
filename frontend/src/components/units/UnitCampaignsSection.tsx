/**
 * UnitCampaignsSection - the unit's campaigns (Show & Sell, slice 2).
 *
 * Lists the unit's campaigns with a joinCode copy button, an Active/Inactive
 * chip, and the active membership count, and hosts three writes:
 *
 * - create: CREATE_UNIT_CAMPAIGN from the Create dialog, whose catalog picker
 *   draws on LIST_MY_CATALOGS / LIST_MANAGED_CATALOGS (via useCatalogsData)
 * - edit / activate / deactivate: UPDATE_UNIT_CAMPAIGN, carrying the
 *   campaign's `expectedVersion` the section read
 * - roster removal: REMOVE_UNIT_CAMPAIGN_MEMBERSHIP for one active membership
 *
 * Every mutation carries a fresh `createIdempotencyKey()`. Each campaign row
 * also offers a *Join Invite* action opening the join-invite presentation
 * (`UnitCampaignJoinInviteDialog`): a scannable QR encoding the canonical
 * `/join/<code>` invite URL, the visible join code, and copy actions.
 */

import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { ContentCopy as CopyIcon, Edit as EditIcon, QrCode2 as QrIcon } from '@mui/icons-material';

import {
  CREATE_UNIT_CAMPAIGN,
  UPDATE_UNIT_CAMPAIGN,
  REMOVE_UNIT_CAMPAIGN_MEMBERSHIP,
} from '../../lib/unitGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import { toUnitCampaignUrlId } from '../../lib/ids';
import { useCatalogsData } from '../../hooks/useCatalogsData';
import { CatalogSection } from '../CatalogSection';
import { CampaignYearField } from '../CampaignYearField';
import { UnitCampaignJoinInviteDialog } from './UnitCampaignJoinInviteDialog';
import { isCampaignYearInRange } from '../../constants/campaign';
import type { GqlCatalog, GqlUnitFieldsFragment } from '../../types';

/** One campaign, as fetched by the unit fragment. */
type UnitCampaign = GqlUnitFieldsFragment['campaigns'][number];

/** One seller membership, as fetched by the unit fragment. */
type UnitCampaignMembership = GqlUnitFieldsFragment['campaigns'][number]['memberships'][number];

/** Default campaign year for new campaigns. */
const getDefaultCampaignYear = (): number => new Date().getFullYear();

/** Extracts an error message from a rejected mutation. */
const getMutationErrorMessage = (err: unknown): string =>
  err instanceof Error && err.message ? err.message : 'Request failed. Please try again.';

/** Retrieves or mints an idempotency key inside a keyed map ref. */
const getOrCreateKey = (map: Map<string, string>, key: string): string => {
  const existing = map.get(key);
  if (existing) {
    return existing;
  }
  const fresh = createIdempotencyKey();
  map.set(key, fresh);
  return fresh;
};

interface MembershipRowProps {
  membership: UnitCampaignMembership;
  busy: boolean;
  onRemove: () => void;
}

/** One seller row; already-removed memberships show a status chip instead of Remove. */
const MembershipRow: React.FC<MembershipRowProps> = ({ membership, busy, onRemove }) => {
  const isRemoved = membership.status === 'REMOVED';
  return (
    <Stack direction="row" spacing={1} alignItems="center">
      <Typography
        variant="body2"
        noWrap
        sx={{ flexGrow: 1, minWidth: 0 }}
        color={isRemoved ? 'text.secondary' : 'text.primary'}
      >
        {membership.sellerName ?? `Profile ${membership.profileId}`}
      </Typography>
      {isRemoved ? (
        <Chip label="Removed" size="small" variant="outlined" />
      ) : (
        <Button
          size="small"
          color="error"
          onClick={onRemove}
          disabled={busy || membership.status !== 'ACTIVE'}
        >
          Remove
        </Button>
      )}
    </Stack>
  );
};
/** Counts the memberships a campaign currently has (status ACTIVE). */
const countActiveMemberships = (campaign: UnitCampaign): number =>
  campaign.memberships.filter((membership) => membership.status === 'ACTIVE').length;

/** Roster-size label for a campaign row. */
const getSellerCountLabel = (count: number): string => `${count} ${count === 1 ? 'seller' : 'sellers'}`;

/** The route path to a campaign's inventory & fulfillment detail page: the
 * bare campaign UUID segment (toUnitCampaignUrlId strips the UC# composite
 * prefix), so the URL never carries an internal prefix or its encoding. */
const getCampaignDetailPath = (unitId: string, unitCampaignId: string): string =>
  `/units/${unitId}/campaigns/${encodeURIComponent(toUnitCampaignUrlId(unitCampaignId))}`;

/** Copies text to the clipboard without awaiting the (fire-and-forget) write. */
const copyToClipboard = (text: string): void => {
  void navigator.clipboard.writeText(text);
};

/** Validates the create-campaign form; returns an error message or null. */
const validateCampaignForm = (name: string, year: number, catalogId: string): string | null => {
  if (!name.trim()) {
    return 'Campaign name is required';
  }
  if (!isCampaignYearInRange(year)) {
    return 'Campaign year is required and must be a valid year';
  }
  if (!catalogId) {
    return 'Select a catalog to sell from';
  }
  return null;
};

interface CampaignRowProps {
  campaign: UnitCampaign;
  busy: boolean;
  onCopyJoinCode: (campaign: UnitCampaign) => void;
  onOpenJoinInvite: (campaign: UnitCampaign) => void;
  onEdit: (campaign: UnitCampaign) => void;
  onToggleActive: (campaign: UnitCampaign) => void;
  onRemoveMembership: (campaign: UnitCampaign, membership: UnitCampaignMembership) => void;
  onOpenCampaign: (campaign: UnitCampaign) => void;
}

/** One campaign card: identity, join code, roster, and the row actions. */
const CampaignRow: React.FC<CampaignRowProps> = ({
  campaign,
  busy,
  onCopyJoinCode,
  onOpenJoinInvite,
  onEdit,
  onToggleActive,
  onRemoveMembership,
  onOpenCampaign,
}) => (
  <Stack spacing={1} sx={{ py: 1 }}>
    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }} noWrap>
        {campaign.campaignName} {campaign.campaignYear}
      </Typography>
      <Chip
        label={campaign.isActive ? 'Active' : 'Inactive'}
        size="small"
        color={campaign.isActive ? 'success' : 'default'}
        variant="outlined"
      />
      <Typography variant="caption" color="text.secondary" noWrap>
        {campaign.catalogName ?? `Catalog ${campaign.catalogId}`} · {getSellerCountLabel(countActiveMemberships(campaign))}
      </Typography>
      <Button size="small" startIcon={<EditIcon />} onClick={() => onEdit(campaign)} disabled={busy}>
        Edit
      </Button>
      <Button size="small" onClick={() => onToggleActive(campaign)} disabled={busy}>
        {campaign.isActive ? 'Deactivate' : 'Activate'}
      </Button>
      <Button size="small" onClick={() => onOpenCampaign(campaign)}>
        Open Campaign
      </Button>
    </Stack>
    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
      <Typography variant="body2" sx={{ fontFamily: 'monospace' }} noWrap>
        Join code: {campaign.joinCode}
      </Typography>
      <Button size="small" startIcon={<CopyIcon />} onClick={() => onCopyJoinCode(campaign)}>
        Copy
      </Button>
      <Button size="small" startIcon={<QrIcon />} onClick={() => onOpenJoinInvite(campaign)}>
        Join Invite
      </Button>
    </Stack>
    <Stack spacing={0}>
      {campaign.memberships.map((membership) => (
        <MembershipRow
          key={membership.unitCampaignId + membership.profileId}
          membership={membership}
          busy={busy}
          onRemove={() => onRemoveMembership(campaign, membership)}
        />
      ))}
    </Stack>
  </Stack>
);

interface CreateUnitCampaignDialogProps {
  open: boolean;
  onClose: () => void;
  catalogsLoading: boolean;
  myCatalogs: GqlCatalog[];
  publicCatalogs: GqlCatalog[];
  mutationError: string | null;
  onDismissMutationError: () => void;
  onInputChange: () => void;
  onSubmit: (campaignName: string, campaignYear: number, catalogId: string) => Promise<void>;
  isLoading?: boolean;
}

/** The create-campaign dialog: name, year, and the catalog picker. */
const CreateUnitCampaignDialog: React.FC<CreateUnitCampaignDialogProps> = ({
  open,
  onClose,
  catalogsLoading,
  myCatalogs,
  publicCatalogs,
  mutationError,
  onDismissMutationError,
  onInputChange,
  onSubmit,
  isLoading = false,
}) => {
  const [campaignName, setCampaignName] = useState('');
  const [campaignYear, setCampaignYear] = useState(getDefaultCampaignYear);
  const [catalogId, setCatalogId] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  // Reset the form whenever the dialog opens.
  useEffect(() => {
    if (open) {
      setCampaignName('');
      setCampaignYear(getDefaultCampaignYear());
      setCatalogId('');
      setFormError(null);
    }
  }, [open]);

  const handleSubmit = async () => {
    const validationError = validateCampaignForm(campaignName, campaignYear, catalogId);
    if (validationError) {
      setFormError(validationError);
      return;
    }
    setFormError(null);
    try {
      await onSubmit(campaignName.trim(), campaignYear, catalogId);
      onClose();
    } catch {
      // The parent stores the mutation error shown inside this dialog.
    }
  };

  return (
    <Dialog open={open} onClose={onClose} fullWidth>
      <DialogTitle>Create Unit Campaign</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError && (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
            </Alert>
          )}
          {mutationError && (
            <Alert severity="error" onClose={onDismissMutationError}>
              {mutationError}
            </Alert>
          )}
          <TextField
            label="Campaign Name"
            value={campaignName}
            onChange={(event) => {
              onInputChange();
              setCampaignName(event.target.value);
            }}
            disabled={isLoading}
            required
          />
          <CampaignYearField
            label="Campaign Year"
            value={campaignYear}
            onChange={(year) => {
              onInputChange();
              setCampaignYear(year);
            }}
            disabled={isLoading}
          />
          <CatalogSection
            catalogId={catalogId}
            onCatalogChange={(id) => {
              onInputChange();
              setCatalogId(id);
            }}
            catalogsLoading={catalogsLoading}
            filteredPublicCatalogs={publicCatalogs}
            myCatalogs={myCatalogs}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Create Campaign
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface EditUnitCampaignDialogProps {
  campaign: UnitCampaign | null;
  onClose: () => void;
  mutationError: string | null;
  onDismissMutationError: () => void;
  onInputChange: () => void;
  onSubmit: (campaignName: string, campaignYear: number) => Promise<void>;
  isLoading?: boolean;
}

/** The edit-campaign dialog: rename and re-year; pre-filled from the campaign. */
const EditUnitCampaignDialog: React.FC<EditUnitCampaignDialogProps> = ({
  campaign,
  onClose,
  mutationError,
  onDismissMutationError,
  onInputChange,
  onSubmit,
  isLoading = false,
}) => {
  const [campaignName, setCampaignName] = useState('');
  const [campaignYear, setCampaignYear] = useState(getDefaultCampaignYear);
  const [formError, setFormError] = useState<string | null>(null);

  // Pre-fill whenever a different campaign is selected for editing.
  useEffect(() => {
    if (campaign) {
      setCampaignName(campaign.campaignName);
      setCampaignYear(campaign.campaignYear);
      setFormError(null);
    }
  }, [campaign]);

  const handleSubmit = async () => {
    /* v8 ignore start -- The edit dialog only opens while a campaign is selected, so this guard is unreachable in the UI */
    if (!campaign) {
      return;
    }
    /* v8 ignore stop */
    if (!campaignName.trim()) {
      setFormError('Campaign name is required');
      return;
    }
    if (!isCampaignYearInRange(campaignYear)) {
      setFormError('Campaign year is required and must be a valid year');
      return;
    }
    setFormError(null);
    try {
      await onSubmit(campaignName.trim(), campaignYear);
      onClose();
    } catch {
      // The parent stores the mutation error shown inside this dialog.
    }
  };

  return (
    <Dialog open={campaign !== null} onClose={onClose} fullWidth>
      <DialogTitle>Edit Unit Campaign</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError && (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
            </Alert>
          )}
          {mutationError && (
            <Alert severity="error" onClose={onDismissMutationError}>
              {mutationError}
            </Alert>
          )}
          <TextField
            label="Campaign Name"
            value={campaignName}
            onChange={(event) => {
              onInputChange();
              setCampaignName(event.target.value);
            }}
            disabled={isLoading}
            required
          />
          <CampaignYearField
            label="Campaign Year"
            value={campaignYear}
            onChange={(year) => {
              onInputChange();
              setCampaignYear(year);
            }}
            disabled={isLoading}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Save Changes
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export interface UnitCampaignsSectionProps {
  unit: GqlUnitFieldsFragment;
  /** Refreshes the parent page after a mutation settles. */
  onUnitChanged: () => void;
}

export const UnitCampaignsSection: React.FC<UnitCampaignsSectionProps> = ({ unit, onUnitChanged }) => {
  const navigate = useNavigate();
  const [createOpen, setCreateOpen] = useState(false);
  const [editingCampaign, setEditingCampaign] = useState<UnitCampaign | null>(null);
  const [inviteCampaign, setInviteCampaign] = useState<UnitCampaign | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);
  const [editError, setEditError] = useState<string | null>(null);

  const createKeyRef = useRef<string | null>(null);
  const editKeyRef = useRef<string | null>(null);
  const toggleKeyMapRef = useRef<Map<string, string>>(new Map());
  const removeKeyMapRef = useRef<Map<string, string>>(new Map());

  const { filteredPublicCatalogs, filteredMyCatalogs, catalogsLoading } = useCatalogsData();

  const [createCampaign, { loading: creating }] = useMutation(CREATE_UNIT_CAMPAIGN, {
    onCompleted: () => {
      createKeyRef.current = null;
      onUnitChanged();
    },
    onError: () => {
      onUnitChanged();
    },
  });

  const [updateCampaign, { loading: updating }] = useMutation(UPDATE_UNIT_CAMPAIGN, {
    onCompleted: () => {
      onUnitChanged();
    },
    onError: () => {
      onUnitChanged();
    },
  });

  const [removeMembership, { loading: removing }] = useMutation(REMOVE_UNIT_CAMPAIGN_MEMBERSHIP, {
    // Removing a membership can revoke the CALLER's own Show & Sells hub
    // eligibility (`hasJoinedScoutCampaign` when their last active membership
    // was removed): refresh the sidebar's access gate immediately while
    // AppLayout stays mounted. The operation-name form only refetches
    // `MyShowAndSellAccess` while that query is actively watched, so tests
    // that never mount AppLayout see a no-op.
    refetchQueries: ['MyShowAndSellAccess'],
    onCompleted: () => {
      onUnitChanged();
    },
    onError: () => {
      onUnitChanged();
    },
  });

  const busy = creating || updating || removing;

  const openCreateDialog = () => {
    createKeyRef.current = null;
    setCreateError(null);
    setCreateOpen(true);
  };

  const closeCreateDialog = () => {
    createKeyRef.current = null;
    setCreateError(null);
    setCreateOpen(false);
  };

  const openEditDialog = (campaign: UnitCampaign) => {
    editKeyRef.current = null;
    setEditError(null);
    setEditingCampaign(campaign);
  };

  const closeEditDialog = () => {
    editKeyRef.current = null;
    setEditError(null);
    setEditingCampaign(null);
  };

  const handleCreateCampaign = async (campaignName: string, campaignYear: number, catalogId: string) => {
    setCreateError(null);
    createKeyRef.current ??= createIdempotencyKey();
    try {
      await createCampaign({
        variables: {
          input: {
            unitId: unit.unitId,
            campaignName,
            campaignYear,
            catalogId,
            idempotencyKey: createKeyRef.current,
          },
        },
      });
    } catch (err) {
      setCreateError(getMutationErrorMessage(err));
      throw err;
    }
  };

  const handleUpdateCampaign = async (campaign: UnitCampaign, campaignName: string, campaignYear: number) => {
    setEditError(null);
    editKeyRef.current ??= createIdempotencyKey();
    try {
      await updateCampaign({
        variables: {
          input: {
            unitCampaignId: campaign.unitCampaignId,
            expectedVersion: campaign.version,
            campaignName,
            campaignYear,
            idempotencyKey: editKeyRef.current,
          },
        },
      });
      editKeyRef.current = null;
    } catch (err) {
      setEditError(getMutationErrorMessage(err));
      throw err;
    }
  };

  const handleToggleActive = async (campaign: UnitCampaign) => {
    setMutationError(null);
    const mapKey = `${campaign.unitCampaignId}:${campaign.version}:${String(!campaign.isActive)}`;
    const idempotencyKey = getOrCreateKey(toggleKeyMapRef.current, mapKey);
    try {
      await updateCampaign({
        variables: {
          input: {
            unitCampaignId: campaign.unitCampaignId,
            expectedVersion: campaign.version,
            isActive: !campaign.isActive,
            idempotencyKey,
          },
        },
      });
      toggleKeyMapRef.current.delete(mapKey);
    } catch (err) {
      setMutationError(getMutationErrorMessage(err));
    }
  };

  const handleRemoveMembership = async (campaign: UnitCampaign, membership: UnitCampaignMembership) => {
    setMutationError(null);
    const mapKey = `${campaign.unitCampaignId}:${membership.profileId}:${membership.version}`;
    const idempotencyKey = getOrCreateKey(removeKeyMapRef.current, mapKey);
    try {
      await removeMembership({
        variables: {
          input: {
            unitCampaignId: campaign.unitCampaignId,
            profileId: membership.profileId,
            expectedVersion: membership.version,
            idempotencyKey,
          },
        },
      });
      removeKeyMapRef.current.delete(mapKey);
    } catch (err) {
      setMutationError(getMutationErrorMessage(err));
    }
  };

  return (
    <Stack spacing={2}>
      {mutationError && (
        <Alert severity="error" onClose={() => setMutationError(null)}>
          {mutationError}
        </Alert>
      )}

      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
        <Button variant="contained" onClick={openCreateDialog} disabled={busy}>
          Create Unit Campaign
        </Button>
      </Stack>

      {unit.campaigns.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          No campaigns yet. Create one to let sellers join with its join code.
        </Typography>
      )}
      {unit.campaigns.map((campaign) => (
        <CampaignRow
          key={campaign.unitCampaignId}
          campaign={campaign}
          busy={busy}
          onCopyJoinCode={(c) => copyToClipboard(c.joinCode)}
          onOpenJoinInvite={(c) => setInviteCampaign(c)}
          onEdit={openEditDialog}
          onToggleActive={(c) => { void handleToggleActive(c); }}
          onRemoveMembership={(c, m) => { void handleRemoveMembership(c, m); }}
          onOpenCampaign={(c) => { void navigate(getCampaignDetailPath(unit.unitId, c.unitCampaignId)); }}
        />
      ))}

      <UnitCampaignJoinInviteDialog
        campaign={inviteCampaign}
        onClose={() => {
          setInviteCampaign(null);
        }}
      />
      <CreateUnitCampaignDialog
        open={createOpen}
        onClose={closeCreateDialog}
        catalogsLoading={catalogsLoading}
        myCatalogs={filteredMyCatalogs}
        publicCatalogs={filteredPublicCatalogs}
        mutationError={createError}
        onDismissMutationError={() => setCreateError(null)}
        onInputChange={() => {
          createKeyRef.current = null;
        }}
        onSubmit={handleCreateCampaign}
        isLoading={creating}
      />
      <EditUnitCampaignDialog
        campaign={editingCampaign}
        onClose={closeEditDialog}
        mutationError={editError}
        onDismissMutationError={() => setEditError(null)}
        onInputChange={() => {
          editKeyRef.current = null;
        }}
        onSubmit={(name, year) => {
          /* v8 ignore start -- The edit dialog is closed when editingCampaign is null; the defensive fallback is unreachable in the UI */
          if (editingCampaign) {
            return handleUpdateCampaign(editingCampaign, name, year);
          }
          return Promise.resolve();
          /* v8 ignore stop */
        }}
        isLoading={updating}
      />
    </Stack>
  );
};
