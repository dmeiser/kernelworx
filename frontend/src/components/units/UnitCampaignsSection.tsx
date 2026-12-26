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
 * Every mutation carries a fresh `createIdempotencyKey()`.
 */

import React, { useEffect, useState } from 'react';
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
import { ContentCopy as CopyIcon, Edit as EditIcon } from '@mui/icons-material';

import {
  CREATE_UNIT_CAMPAIGN,
  UPDATE_UNIT_CAMPAIGN,
  REMOVE_UNIT_CAMPAIGN_MEMBERSHIP,
} from '../../lib/unitGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import { useCatalogsData } from '../../hooks/useCatalogsData';
import { CatalogSection } from '../CatalogSection';
import { CampaignYearField } from '../CampaignYearField';
import { CAMPAIGN_YEAR_MIN, isCampaignYearInRange } from '../../constants/campaign';
import type { GqlCatalog, GqlUnitFieldsFragment } from '../../types';

/** One campaign, as fetched by the unit fragment. */
type UnitCampaign = GqlUnitFieldsFragment['campaigns'][number];

/** One seller membership, as fetched by the unit fragment. */
type UnitCampaignMembership = GqlUnitFieldsFragment['campaigns'][number]['memberships'][number];

/** Counts the memberships a campaign currently has (status ACTIVE). */
const countActiveMemberships = (campaign: UnitCampaign): number =>
  campaign.memberships.filter((membership) => membership.status === 'ACTIVE').length;

/** Roster-size label for a campaign row. */
const getSellerCountLabel = (count: number): string => `${count} ${count === 1 ? 'seller' : 'sellers'}`;

/** The route path to a campaign's inventory & fulfillment detail page. */
const getCampaignDetailPath = (unitId: string, unitCampaignId: string): string =>
  `/units/${unitId}/campaigns/${encodeURIComponent(unitCampaignId)}`;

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
    </Stack>
    <Stack spacing={0}>
      {campaign.memberships.map((membership) => (
        <Stack key={membership.unitCampaignId + membership.profileId} direction="row" spacing={1} alignItems="center">
          <Typography variant="body2" noWrap sx={{ flexGrow: 1, minWidth: 0 }}>
            {membership.sellerName ?? `Profile ${membership.profileId}`}
          </Typography>
          <Button
            size="small"
            color="error"
            onClick={() => onRemoveMembership(campaign, membership)}
            disabled={busy || membership.status !== 'ACTIVE'}
          >
            Remove
          </Button>
        </Stack>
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
  onSubmit,
  isLoading = false,
}) => {
  const [campaignName, setCampaignName] = useState('');
  const [campaignYear, setCampaignYear] = useState(CAMPAIGN_YEAR_MIN);
  const [catalogId, setCatalogId] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  // Reset the form whenever the dialog opens.
  useEffect(() => {
    if (open) {
      setCampaignName('');
      setCampaignYear(CAMPAIGN_YEAR_MIN);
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
      // The parent surfaces mutation errors via its alert; keep the dialog open.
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
          <TextField
            label="Campaign Name"
            value={campaignName}
            onChange={(event) => setCampaignName(event.target.value)}
            disabled={isLoading}
            required
          />
          <CampaignYearField
            label="Campaign Year"
            value={campaignYear}
            onChange={setCampaignYear}
            disabled={isLoading}
          />
          <CatalogSection
            catalogId={catalogId}
            onCatalogChange={setCatalogId}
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
  onSubmit: (campaignName: string, campaignYear: number) => Promise<void>;
  isLoading?: boolean;
}

/** The edit-campaign dialog: rename and re-year; pre-filled from the campaign. */
const EditUnitCampaignDialog: React.FC<EditUnitCampaignDialogProps> = ({
  campaign,
  onClose,
  onSubmit,
  isLoading = false,
}) => {
  const [campaignName, setCampaignName] = useState('');
  const [campaignYear, setCampaignYear] = useState(CAMPAIGN_YEAR_MIN);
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
      // The parent surfaces mutation errors via its alert; keep the dialog open.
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
          <TextField
            label="Campaign Name"
            value={campaignName}
            onChange={(event) => setCampaignName(event.target.value)}
            disabled={isLoading}
            required
          />
          <CampaignYearField
            label="Campaign Year"
            value={campaignYear}
            onChange={setCampaignYear}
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
  /** Refreshes the parent page after a successful mutation. */
  onUnitChanged: () => void;
}

export const UnitCampaignsSection: React.FC<UnitCampaignsSectionProps> = ({ unit, onUnitChanged }) => {
  const navigate = useNavigate();
  const [createOpen, setCreateOpen] = useState(false);
  const [editingCampaign, setEditingCampaign] = useState<UnitCampaign | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);

  const { filteredPublicCatalogs, filteredMyCatalogs, catalogsLoading } = useCatalogsData();

  const handleError = (error: Error) => {
    setMutationError(error.message);
  };

  const [createCampaign, { loading: creating }] = useMutation(CREATE_UNIT_CAMPAIGN, {
    onCompleted: () => {
      onUnitChanged();
    },
    onError: handleError,
  });

  const [updateCampaign, { loading: updating }] = useMutation(UPDATE_UNIT_CAMPAIGN, {
    onCompleted: () => {
      onUnitChanged();
    },
    onError: handleError,
  });

  const [removeMembership, { loading: removing }] = useMutation(REMOVE_UNIT_CAMPAIGN_MEMBERSHIP, {
    onCompleted: () => {
      onUnitChanged();
    },
    onError: handleError,
  });

  const busy = creating || updating || removing;

  const handleCreateCampaign = async (campaignName: string, campaignYear: number, catalogId: string) => {
    await createCampaign({
      variables: {
        input: {
          unitId: unit.unitId,
          campaignName,
          campaignYear,
          catalogId,
          idempotencyKey: createIdempotencyKey(),
        },
      },
    });
  };

  const handleUpdateCampaign = async (campaign: UnitCampaign, campaignName: string, campaignYear: number) => {
    await updateCampaign({
      variables: {
        input: {
          unitCampaignId: campaign.unitCampaignId,
          expectedVersion: campaign.version,
          campaignName,
          campaignYear,
          idempotencyKey: createIdempotencyKey(),
        },
      },
    });
  };

  const handleToggleActive = async (campaign: UnitCampaign) => {
    try {
      await updateCampaign({
        variables: {
          input: {
            unitCampaignId: campaign.unitCampaignId,
            expectedVersion: campaign.version,
            isActive: !campaign.isActive,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
    } catch {
      // onError already surfaced the message; swallow the rejection so it does
      // not surface as an unhandled promise rejection.
    }
  };

  const handleRemoveMembership = async (campaign: UnitCampaign, membership: UnitCampaignMembership) => {
    try {
      await removeMembership({
        variables: {
          input: {
            unitCampaignId: campaign.unitCampaignId,
            profileId: membership.profileId,
            expectedVersion: membership.version,
            idempotencyKey: createIdempotencyKey(),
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
      {mutationError && (
        <Alert severity="error" onClose={() => setMutationError(null)}>
          {mutationError}
        </Alert>
      )}

      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
        <Button variant="contained" onClick={() => setCreateOpen(true)} disabled={busy}>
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
          onEdit={setEditingCampaign}
          onToggleActive={(c) => { void handleToggleActive(c); }}
          onRemoveMembership={(c, m) => { void handleRemoveMembership(c, m); }}
          onOpenCampaign={(c) => { void navigate(getCampaignDetailPath(unit.unitId, c.unitCampaignId)); }}
        />
      ))}

      <CreateUnitCampaignDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        catalogsLoading={catalogsLoading}
        myCatalogs={filteredMyCatalogs}
        publicCatalogs={filteredPublicCatalogs}
        onSubmit={handleCreateCampaign}
        isLoading={creating}
      />
      <EditUnitCampaignDialog
        campaign={editingCampaign}
        onClose={() => setEditingCampaign(null)}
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
