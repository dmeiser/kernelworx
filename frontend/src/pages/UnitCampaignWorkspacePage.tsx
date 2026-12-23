import React, { useEffect, useRef, useState } from 'react';
import { useApolloClient, useMutation, useQuery } from '@apollo/client/react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  IconButton,
  Stack,
  Tab,
  Tabs,
  TextField,
  Typography,
} from '@mui/material';
import ContentCopyIcon from '@mui/icons-material/ContentCopy';
import VisibilityIcon from '@mui/icons-material/Visibility';
import { GET_UNIT_CAMPAIGN, GET_UNIT_CAMPAIGN_CATALOG, UPDATE_UNIT_CAMPAIGN } from '../lib/graphql';
import { CampaignCatalogTable } from '../components/CampaignCatalogTable';
import { UnitCampaignToggleDialog } from '../components/UnitCampaignToggleDialog';
import { ErrorAlert, ErrorNote } from '../components/ErrorAlert';
import { LoadingState } from '../components/LoadingState';
import { PageHeader } from '../components/PageHeader';
import { QueryGate } from '../components/QueryGate';
import { useUrlTab } from '../hooks/useUrlTab';
import { UnitRosterPanel } from '../components/UnitRosterPanel';
import { InventoryPanel } from '../components/InventoryPanel';
import { ScoutCustodyPanel } from '../components/ScoutCustodyPanel';
import { OrderFulfillmentPanel } from '../components/OrderFulfillmentPanel';
import {
  SHOW_SELL_BASE,
  createWriteIntent,
  newIdempotencyKey,
  refreshQuery,
  unitCampaignStatusLabel,
} from '../lib/units';
import type {
  GqlGetUnitCampaignCatalogQuery,
  GqlGetUnitCampaignQuery,
  GqlUnitCampaignAdmin,
} from '../types/graphql-generated';

const CAMPAIGN_TABS = ['roster', 'catalog', 'inventory', 'custody', 'orders', 'show-sell', 'reports'] as const;
type CampaignTab = (typeof CAMPAIGN_TABS)[number];
type Campaign = GqlUnitCampaignAdmin;

interface PendingToggle {
  isActive: boolean;
  idempotencyKey: string;
}

function readCampaign(data: GqlGetUnitCampaignQuery | undefined): Campaign | null {
  return data?.unitCampaign ?? null;
}

export const UnitCampaignWorkspacePage: React.FC = () => {
  const { unitId = '', unitCampaignId = '' } = useParams();
  return <UnitCampaignWorkspace key={unitCampaignId} unitId={unitId} unitCampaignId={unitCampaignId} />;
};

const UnitCampaignWorkspace: React.FC<{ unitId: string; unitCampaignId: string }> = ({ unitId, unitCampaignId }) => {
  const [tab, setTab] = useUrlTab(CAMPAIGN_TABS, 'roster');
  const campaignQuery = useQuery<GqlGetUnitCampaignQuery>(GET_UNIT_CAMPAIGN, { variables: { unitCampaignId } });
  const client = useApolloClient();
  const pendingEviction = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  // Defer eviction so StrictMode's throwaway mount/unmount cancels it; keying by
  // unitCampaignId ensures switching campaigns still evicts the campaign we left.
  useEffect(() => {
    if (pendingEviction.current !== undefined) clearTimeout(pendingEviction.current);
    return () => {
      pendingEviction.current = setTimeout(() => {
        client.cache.evict({ id: 'ROOT_QUERY', fieldName: 'unitCampaign', args: { unitCampaignId } });
        client.cache.gc();
      }, 0);
    };
  }, [client, unitCampaignId]);

  if (campaignQuery.loading && !campaignQuery.data) return <LoadingState />;
  return (
    <CampaignWorkspaceBody
      campaign={readCampaign(campaignQuery.data)}
      unitId={unitId}
      unitCampaignId={unitCampaignId}
      tab={tab}
      onTabChange={setTab}
      onCampaignChanged={campaignQuery.refetch}
    />
  );
};

const CampaignWorkspaceBody: React.FC<{
  campaign: Campaign | null;
  unitId: string;
  unitCampaignId: string;
  tab: CampaignTab;
  onTabChange: (tab: CampaignTab) => void;
  onCampaignChanged: () => Promise<unknown>;
}> = ({ campaign, unitId, unitCampaignId, tab, onTabChange, onCampaignChanged }) => {
  if (!campaign) return <ErrorAlert message="This campaign is not yours, or it no longer exists." />;
  if (campaign.unitId !== unitId) {
    return <ErrorAlert message="This campaign is not part of that Unit." />;
  }
  return (
    <>
      <CampaignHeader campaign={campaign} />
      <JoinCodeCard campaign={campaign} />
      <CampaignSettingsCard key={campaign.unitCampaignId} campaign={campaign} onSaved={onCampaignChanged} />
      <Box sx={{ borderBottom: 1, borderColor: 'divider' }}>
        <Tabs
          value={tab}
          onChange={(_event, value: CampaignTab) => onTabChange(value)}
          aria-label="Campaign sections"
          variant="scrollable"
          scrollButtons="auto"
          allowScrollButtonsMobile
        >
          <Tab label="Roster" value="roster" data-testid="tab-roster" />
          <Tab label="Catalog" value="catalog" data-testid="tab-catalog" />
          <Tab label="Unit stock" value="inventory" data-testid="tab-inventory" />
          <Tab label="Stock with Scouts" value="custody" data-testid="tab-custody" />
          <Tab label="Order fulfillment" value="orders" data-testid="tab-orders" />
          <Tab label="Show &amp; Sells" value="show-sell" data-testid="tab-show-sell" />
          <Tab label="Reports" value="reports" data-testid="tab-reports" />
        </Tabs>
      </Box>
      <CampaignTabPanel tab={tab} unitId={campaign.unitId} unitCampaignId={unitCampaignId} />
    </>
  );
};

const CampaignHeader: React.FC<{ campaign: Campaign }> = ({ campaign }) => {
  const navigate = useNavigate();
  return (
    <PageHeader
      title={campaign.campaignName}
      subtitle={`${campaign.campaignYear} · ${unitCampaignStatusLabel(campaign.isActive)}`}
      backButton={{
        onClick: () => void navigate(`${SHOW_SELL_BASE}/units/${campaign.unitId}`),
        label: 'Back to Unit',
        'aria-label': 'Back to Unit',
      }}
      action={
        <Chip
          label={unitCampaignStatusLabel(campaign.isActive)}
          color={campaign.isActive ? 'success' : 'default'}
          data-testid="campaign-status"
        />
      }
    />
  );
};

const CAMPAIGN_TAB_PANELS: Readonly<Record<CampaignTab, React.FC<{ unitId: string; unitCampaignId: string }>>> = {
  roster: ({ unitCampaignId }) => <UnitRosterPanel unitCampaignId={unitCampaignId} />,
  catalog: ({ unitCampaignId }) => <CampaignCatalogCard unitCampaignId={unitCampaignId} />,
  inventory: ({ unitCampaignId }) => <InventoryPanel unitCampaignId={unitCampaignId} />,
  custody: ({ unitCampaignId }) => <ScoutCustodyPanel unitCampaignId={unitCampaignId} />,
  orders: ({ unitCampaignId }) => <OrderFulfillmentPanel unitCampaignId={unitCampaignId} />,
  'show-sell': ({ unitId, unitCampaignId }) => <ShowSellPanel unitId={unitId} unitCampaignId={unitCampaignId} />,
  reports: ({ unitId, unitCampaignId }) => <CampaignReportsPanel unitId={unitId} unitCampaignId={unitCampaignId} />,
};

const CampaignTabPanel: React.FC<{ tab: CampaignTab; unitId: string; unitCampaignId: string }> = ({
  tab,
  unitId,
  unitCampaignId,
}) => {
  const Panel = CAMPAIGN_TAB_PANELS[tab];
  return <Panel unitId={unitId} unitCampaignId={unitCampaignId} />;
};

const ShowSellPanel: React.FC<{ unitId: string; unitCampaignId: string }> = ({ unitId, unitCampaignId }) => {
  const eventsPath = `${SHOW_SELL_BASE}/units/${unitId}/campaigns/${unitCampaignId}/show-sell`;
  return (
    <Card variant="outlined" sx={{ mb: 3 }}>
      <CardContent data-testid="show-sell-entry">
        <Stack spacing={2} alignItems={{ xs: 'stretch', sm: 'flex-start' }}>
          <Typography color="text.secondary">
            Schedule and manage this campaign’s events. Open an event for its sales entry, finalization, and event
            report.
          </Typography>
          <Button
            component={Link}
            to={eventsPath}
            variant="contained"
            data-testid="open-show-sell-events"
            sx={{ minHeight: 44 }}
          >
            Open Show &amp; Sells
          </Button>
        </Stack>
      </CardContent>
    </Card>
  );
};

const CampaignReportsPanel: React.FC<{ unitId: string; unitCampaignId: string }> = ({ unitId, unitCampaignId }) => {
  const base = `${SHOW_SELL_BASE}/units/${unitId}/campaigns/${unitCampaignId}/reports`;
  return (
    <Card variant="outlined" sx={{ mb: 3 }}>
      <CardContent>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} data-testid="campaign-reports">
          <Button component={Link} to={`${base}/inventory`} data-testid="report-link-inventory" sx={{ minHeight: 44 }}>
            Inventory and Council Needs
          </Button>
          <Button component={Link} to={`${base}/we-owe`} data-testid="report-link-we-owe" sx={{ minHeight: 44 }}>
            We Owe
          </Button>
          <Button component={Link} to={`${base}/sellers`} data-testid="report-link-sellers" sx={{ minHeight: 44 }}>
            Unit sellers
          </Button>
        </Stack>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          Each report reads every page of the campaign's records before it shows a figure, names its scope, filters,
          generation time, and the records it was assembled from, and offers CSV, spreadsheet, and print.
        </Typography>
      </CardContent>
    </Card>
  );
};

const JoinCodeCard: React.FC<{ campaign: Campaign }> = ({ campaign }) => {
  const [revealed, setRevealed] = useState(true);
  return (
    <Card variant="outlined" sx={{ mb: 3 }}>
      <CardContent>
        <Stack direction="row" spacing={1} alignItems="center">
          <Typography variant="subtitle1">
            Join code: <strong data-testid="join-code">{revealed ? campaign.joinCode : '••••••••••••••••'}</strong>
          </Typography>
          <IconButton
            size="small"
            aria-label={revealed ? 'Hide join code' : 'Show join code'}
            data-testid="reveal-join-code"
            onClick={() => setRevealed((value) => !value)}
          >
            <VisibilityIcon fontSize="small" />
          </IconButton>
          <IconButton
            size="small"
            aria-label="Copy join code"
            data-testid="copy-join-code"
            onClick={() => void navigator.clipboard?.writeText(campaign.joinCode)}
          >
            <ContentCopyIcon fontSize="small" />
          </IconButton>
        </Stack>
        <Typography color="text.secondary" sx={{ mt: 1 }}>
          Scouts enter this code on the join screen. It stays valid while the campaign is open, and one code serves the
          whole roster.
        </Typography>
      </CardContent>
    </Card>
  );
};

const CampaignSettingsCard: React.FC<{ campaign: Campaign; onSaved: () => Promise<unknown> }> = ({
  campaign,
  onSaved,
}) => {
  const [name, setName] = useState(campaign.campaignName);
  const [yearText, setYearText] = useState(String(campaign.campaignYear));
  const [error, setError] = useState<string | null>(null);
  const [pendingToggle, setPendingToggle] = useState<PendingToggle | null>(null);
  const intent = useRef(createWriteIntent());
  const [updateCampaign, { loading }] = useMutation(UPDATE_UNIT_CAMPAIGN);

  const draft = campaignSettingsDraft(name, yearText, campaign);

  const save = async () => {
    const body = campaignSaveBody(draft, campaign);
    if (!body) return;
    setError(null);
    try {
      await updateCampaign({
        variables: { input: { ...body, idempotency: { idempotencyKey: intent.current.keyFor(body) } } },
      });
      intent.current.reset();
    } catch (mutationError) {
      setError(describeUpdateFailure(mutationError, 'Could not save the campaign settings.'));
    }
    await refreshQuery(onSaved);
  };

  const applyToggle = async (toggle: PendingToggle) => {
    setPendingToggle(null);
    try {
      await updateCampaign({
        variables: {
          input: {
            unitCampaignId: campaign.unitCampaignId,
            isActive: toggle.isActive,
            version: { expectedVersion: campaign.version },
            idempotency: { idempotencyKey: toggle.idempotencyKey },
          },
        },
      });
    } catch (mutationError) {
      setError(describeUpdateFailure(mutationError, 'Could not change this campaign.'));
    }
    await refreshQuery(onSaved);
  };

  return (
    <Card variant="outlined" sx={{ mb: 3 }}>
      <CardContent>
        <Typography variant="h6" gutterBottom>
          Campaign settings
        </Typography>
        <Stack spacing={2}>
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
            <TextField
              label="Campaign name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              disabled={loading}
              error={draft.nameError !== undefined}
              helperText={draft.nameError}
              data-testid="campaign-name"
              sx={{ flexGrow: 1 }}
            />
            <TextField
              label="Campaign year"
              value={yearText}
              onChange={(event) => setYearText(event.target.value)}
              disabled={loading}
              error={draft.yearError !== undefined}
              helperText={draft.yearError}
              inputMode="numeric"
              data-testid="campaign-year"
            />
          </Stack>
          <CatalogIsFixedNote catalogLabel={campaign.catalogName || 'Catalog unavailable'} />
          <ErrorNote message={error} />
          <Stack direction="row" spacing={2}>
            <SaveSettingsButton loading={loading} disabled={!draft.canSave} onSave={save} />
            <ActiveToggleButton
              isActive={campaign.isActive}
              onAskToggle={(isActive) => setPendingToggle({ isActive, idempotencyKey: newIdempotencyKey() })}
            />
          </Stack>
        </Stack>
      </CardContent>
      <UnitCampaignToggleDialog
        nextIsActive={pendingToggle?.isActive ?? null}
        onCancel={() => setPendingToggle(null)}
        onConfirm={async () => {
          if (pendingToggle) await applyToggle(pendingToggle);
        }}
      />
    </Card>
  );
};

interface CampaignSettingsDraft {
  trimmedName: string;
  parsedYear: number | null;
  nameError: string | undefined;
  yearError: string | undefined;
  canSave: boolean;
}

function campaignSettingsDraft(name: string, yearText: string, campaign: Campaign): CampaignSettingsDraft {
  const trimmedName = name.trim();
  const nameError = trimmedName.length === 0 ? 'Campaign name is required.' : undefined;
  const yearError = campaignYearError(yearText);
  const parsedYear = yearError === undefined ? Number(yearText.trim()) : null;
  const canSave = nameError === undefined && parsedYear !== null && settingsChanged(trimmedName, parsedYear, campaign);
  return { trimmedName, parsedYear, nameError, yearError, canSave };
}

function campaignSaveBody(draft: CampaignSettingsDraft, campaign: Campaign) {
  if (draft.nameError !== undefined || draft.parsedYear === null) return null;
  return {
    unitCampaignId: campaign.unitCampaignId,
    campaignName: draft.trimmedName,
    campaignYear: draft.parsedYear,
    version: { expectedVersion: campaign.version },
  };
}

const UNIT_CAMPAIGN_YEAR_MIN = 1900;
const UNIT_CAMPAIGN_YEAR_MAX = 2100;

function campaignYearError(raw: string): string | undefined {
  const trimmed = raw.trim();
  if (!/^\d{4}$/.test(trimmed)) return 'Enter a 4-digit integer year.';
  const year = Number(trimmed);
  if (year < UNIT_CAMPAIGN_YEAR_MIN || year > UNIT_CAMPAIGN_YEAR_MAX) {
    return `Campaign year must be between ${UNIT_CAMPAIGN_YEAR_MIN} and ${UNIT_CAMPAIGN_YEAR_MAX}.`;
  }
  return undefined;
}

function settingsChanged(name: string, year: number, campaign: Campaign): boolean {
  return name.trim() !== campaign.campaignName || year !== campaign.campaignYear;
}

function describeUpdateFailure(mutationError: unknown, fallback: string): string {
  return (mutationError as Error).message || fallback;
}

const CatalogIsFixedNote: React.FC<{ catalogLabel: string }> = ({ catalogLabel }) => (
  <Alert severity="info" data-testid="catalog-immutable-note">
    Catalog: <strong data-testid="catalog-id">{catalogLabel}</strong>. This cannot change after creation — to sell from
    another catalog, create another campaign.
  </Alert>
);

const SaveSettingsButton: React.FC<{ loading: boolean; disabled: boolean; onSave: () => Promise<void> }> = ({
  loading,
  disabled,
  onSave,
}) => (
  <Button variant="contained" onClick={() => void onSave()} disabled={loading || disabled} data-testid="save-campaign">
    {loading ? 'Saving…' : 'Save settings'}
  </Button>
);

const ActiveToggleButton: React.FC<{ isActive: boolean; onAskToggle: (isActive: boolean) => void }> = ({
  isActive,
  onAskToggle,
}) => (
  <Button
    variant="outlined"
    color={isActive ? 'error' : 'primary'}
    onClick={() => onAskToggle(!isActive)}
    data-testid="toggle-campaign"
  >
    {isActive ? 'Close campaign' : 'Open campaign'}
  </Button>
);

const CampaignCatalogCard: React.FC<{ unitCampaignId: string }> = ({ unitCampaignId }) => {
  const catalog = useQuery<GqlGetUnitCampaignCatalogQuery>(GET_UNIT_CAMPAIGN_CATALOG, {
    variables: { unitCampaignId },
  });
  const view = catalog.data?.unitCampaignCatalog ?? null;
  return (
    <QueryGate
      query={catalog}
      loading={<LoadingState minHeight="200px" />}
      failure={<ErrorAlert message="Could not load this campaign's catalog." />}
    >
      <CatalogBody catalog={view} />
    </QueryGate>
  );
};

const CatalogBody: React.FC<{ catalog: GqlGetUnitCampaignCatalogQuery['unitCampaignCatalog'] }> = ({ catalog }) => {
  if (!catalog) return <ErrorAlert message="This campaign has no catalog." />;
  return <CampaignCatalogTable catalog={catalog} />;
};
