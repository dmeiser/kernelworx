import React, { useState } from 'react';
import { useQuery } from '@apollo/client/react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import PrintIcon from '@mui/icons-material/Print';
import { Box, Button, Card, CardContent, Chip, Stack, Tab, Tabs, Typography } from '@mui/material';
import { GET_SHOW_AND_SELL, GET_UNIT } from '../lib/graphql';
import {
  acceptsEventEdits,
  durationLabel,
  intervalLabel,
  isCancellable,
  minutesBetween,
  showAndSellStatusLabel,
  splitMethodLabel,
} from '../lib/showSell';
import { SHOW_SELL_BASE } from '../lib/units';
import { ErrorAlert } from '../components/ErrorAlert';
import { LoadingState } from '../components/LoadingState';
import { PageHeader } from '../components/PageHeader';
import { UnitCampaignGateView, useUnitCampaignAccess } from '../components/UnitCampaignAccessGate';
import { AllocationEditor } from '../components/showSell/AllocationEditor';
import { SlotBoard } from '../components/showSell/SlotBoard';
import { SignupWorkBoard } from '../components/showSell/SignupWorkBoard';
import { SalesDesk } from '../components/showSell/SalesDesk';
import { WeOwePanel } from '../components/showSell/WeOwePanel';
import { FinalizationPanel } from '../components/showSell/FinalizationPanel';
import { EventPrintSheetsDialog } from '../components/showSell/EventPrintSheets';
import {
  EventActionDialogs,
  type CancelSummary,
  type EventUnitContext,
  type PendingEventAction,
} from '../components/showSell/EventDialogs';
import type {
  GqlGetShowAndSellQuery,
  GqlGetUnitQuery,
  GqlShowAndSellAdminFieldsFragment,
  GqlShowAndSellStatus,
  GqlUnitCampaignAdmin,
} from '../types/graphql-generated';

type Event = GqlShowAndSellAdminFieldsFragment;
type Unit = NonNullable<GqlGetUnitQuery['unit']>;
type EventTab = 'allocations' | 'slots' | 'signups' | 'sales' | 'weowe' | 'finalization';

function useRouteIds(): { unitId: string; unitCampaignId: string; showAndSellId: string } {
  const params = useParams();
  return {
    unitId: params.unitId ?? '',
    unitCampaignId: params.unitCampaignId ?? '',
    showAndSellId: params.showAndSellId ?? '',
  };
}

function eventOf(data?: GqlGetShowAndSellQuery): Event | null {
  return data?.showAndSell ?? null;
}

function unitOf(data?: GqlGetUnitQuery): Unit | null {
  return data?.unit ?? null;
}

function timezoneOf(unit: Unit | null): string {
  return unit?.timezone ?? 'UTC';
}

function contextOf(unit: Unit | null, unitCampaignId: string, timezone: string): EventUnitContext {
  return {
    unitCampaignId,
    timezone,
    splitDefault: unit?.splitDefault ?? 'EQUAL',
  };
}

export const ShowSellEventDetailPage: React.FC = () => {
  const { unitId, unitCampaignId, showAndSellId } = useRouteIds();
  const access = useUnitCampaignAccess(unitCampaignId, unitId);
  const eventQuery = useQuery<GqlGetShowAndSellQuery>(GET_SHOW_AND_SELL, {
    variables: { showAndSellId },
    skip: showAndSellId === '',
    context: { suppressErrorToast: true },
  });
  const unitQuery = useQuery<GqlGetUnitQuery>(GET_UNIT, {
    variables: { unitId },
    skip: unitId === '',
    context: { suppressErrorToast: true },
  });

  const retryGate = () => {
    access.retry();
    refetchIfErrored(eventQuery);
    refetchIfErrored(unitQuery);
  };
  const retryUnit = () => {
    void unitQuery.refetch().catch(() => undefined);
  };

  if (access.gate.kind !== 'ready') {
    return (
      <UnitCampaignGateView gate={access.gate} copy={access.copy} onRetry={retryGate}>
        {() => null}
      </UnitCampaignGateView>
    );
  }
  const campaign = access.gate.campaign;
  if (isDetailLoading(eventQuery, unitQuery)) {
    return <LoadingState />;
  }
  const event = eventOf(eventQuery.data);
  if (!eventBelongsToCampaign(event, campaign)) {
    return <ErrorAlert message="This event is not yours, or it no longer exists." />;
  }
  const unit = unitOf(unitQuery.data);
  const onChanged = async () => {
    await eventQuery.refetch();
  };
  return (
    <>
      {unitLoadFailed(unitQuery, unit) ? <UnitLoadNotice onRetry={retryUnit} /> : null}
      <EventDetailBody
        key={`${campaign.unitCampaignId}:${showAndSellId}`}
        event={event}
        unit={unit}
        unitCampaignId={campaign.unitCampaignId}
        onChanged={onChanged}
      />
    </>
  );
};

function refetchIfErrored(query: { error?: Error; refetch: () => Promise<unknown> }): void {
  if (query.error !== undefined) void query.refetch().catch(() => undefined);
}

function unitLoadFailed(unitQuery: { error?: Error }, unit: Unit | null): boolean {
  return unitQuery.error !== undefined && unit === null;
}

const UnitLoadNotice: React.FC<{ onRetry: () => void }> = ({ onRetry }) => (
  <Stack spacing={1.5} sx={{ mb: 3 }} data-testid="event-unit-load-error">
    <ErrorAlert
      sx={{}}
      message="Unit details could not be loaded. Times are shown in UTC and default settings fall back to equal split."
    />
    <Button onClick={onRetry} data-testid="event-unit-retry" sx={{ minHeight: 44, alignSelf: 'flex-start' }}>
      Load Unit details again
    </Button>
  </Stack>
);

function isDetailLoading(eventQuery: { loading: boolean; data?: unknown }, unitQuery: { loading: boolean; data?: unknown }): boolean {
  return (eventQuery.loading && !eventQuery.data) || (unitQuery.loading && !unitQuery.data);
}

function eventBelongsToCampaign(event: Event | null, campaign: GqlUnitCampaignAdmin): event is Event {
  return event !== null && event.unitCampaignId === campaign.unitCampaignId && event.unitId === campaign.unitId;
}

const EventDetailBody: React.FC<{
  event: Event;
  unit: Unit | null;
  unitCampaignId: string;
  onChanged: () => Promise<unknown>;
}> = ({ event, unit, unitCampaignId, onChanged }) => {
  const [tab, setTab] = useState<EventTab>('allocations');
  const [pending, setPending] = useState<PendingEventAction>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [printOpen, setPrintOpen] = useState(false);
  const timezone = timezoneOf(unit);
  const context = contextOf(unit, unitCampaignId, timezone);

  return (
    <>
      <EventHeader
        event={event}
        timezone={timezone}
        onEdit={() => setPending({ kind: 'edit', event })}
        onCancel={() => setPending({ kind: 'cancel', event })}
        onRecreate={() => setPending({ kind: 'recreate', from: event })}
        onPrint={() => setPrintOpen(true)}
      />
      <EventActionNotice message={notice} onDismiss={() => setNotice(null)} />
      <Box sx={{ borderBottom: 1, borderColor: 'divider' }}>
        <Tabs value={tab} onChange={(_event, value: EventTab) => setTab(value)} aria-label="Event sections">
          <Tab label="Stock" value="allocations" data-testid="tab-allocations" />
          <Tab label="Slots" value="slots" data-testid="tab-slots" />
          <Tab label="Signups and work" value="signups" data-testid="tab-signups" />
          <Tab label="Sales" value="sales" data-testid="tab-sales" />
          <Tab label="We Owe" value="weowe" data-testid="tab-weowe" />
          <Tab label="Finalization" value="finalization" data-testid="tab-finalization" />
        </Tabs>
      </Box>
      <EventPanels tab={tab} event={event} timezone={timezone} onChanged={onChanged} />
      <EventPrintSheetsDialog
        open={printOpen}
        event={event}
        unit={unit}
        timezone={timezone}
        onClose={() => setPrintOpen(false)}
      />
      <EventActionDialogs
        pending={pending}
        context={context}
        onClose={() => setPending(null)}
        onRefresh={onChanged}
        onCancelled={(summary) => setNotice(cancelledSentence(summary))}
        liveEvent={(target) => (target === event.showAndSellId ? event : null)}
      />
    </>
  );
};

const EventPanels: React.FC<{
  tab: EventTab;
  event: Event;
  timezone: string;
  onChanged: () => Promise<unknown>;
}> = (panel) => {
  const Panel = EVENT_PANELS[panel.tab];
  return <Panel {...panel} />;
};

const EVENT_PANELS: Record<
  EventTab,
  React.FC<{ event: Event; timezone: string; onChanged: () => Promise<unknown> }>
> = {
  allocations: AllocationEditor,
  slots: SlotBoard,
  signups: SignupWorkBoard,
  sales: SalesDesk,
  weowe: WeOwePanel,
  finalization: FinalizationPanel,
};

const EventHeader: React.FC<{
  event: Event;
  timezone: string;
  onEdit: () => void;
  onCancel: () => void;
  onRecreate: () => void;
  onPrint: () => void;
}> = ({ event, timezone, onEdit, onCancel, onRecreate, onPrint }) => {
  const navigate = useNavigate();
  const back = `${SHOW_SELL_BASE}/units/${event.unitId}/campaigns/${event.unitCampaignId}/show-sell`;
  return (
    <>
      <PageHeader
        title={event.locationName}
        subtitle={intervalLabel(event.startAt, event.endAt, timezone)}
        backButton={{
          onClick: () => void navigate(back),
          label: 'Back to events',
          'aria-label': 'Back to events',
        }}
        action={
          <Chip
            label={showAndSellStatusLabel(event.status)}
            color={statusChipColor(event.status)}
            data-testid="event-status"
          />
        }
      />
      <Card variant="outlined" sx={{ mb: 3 }}>
        <CardContent>
          <Stack spacing={1}>
            <Typography data-testid="event-interval" gutterBottom>
              {intervalLabel(event.startAt, event.endAt, timezone)}
            </Typography>
            <EventAddress event={event} />
            <Typography color="text.secondary" data-testid="event-settings">
              {splitMethodLabel(event.splitMethod)} · We Owe {event.weOweEnabled ? 'on' : 'off'} ·{' '}
              {durationLabel(minutesBetween(event.startAt, event.endAt))} long
            </Typography>
            <Typography color="text.secondary" data-testid="event-version">
              Event version {event.version} — every change here is written against it, so a board someone else has
              already changed is refused rather than overwritten.
            </Typography>
            <CancellationReason event={event} />
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
              <EventHeaderActions
                event={event}
                onEdit={onEdit}
                onCancel={onCancel}
                onRecreate={onRecreate}
                onPrint={onPrint}
              />
            </Stack>
            <CancelRefusalNote event={event} />
          </Stack>
        </CardContent>
      </Card>
    </>
  );
};

function statusChipColor(status: GqlShowAndSellStatus): 'default' | 'success' | 'info' {
  if (status === 'CANCELLED') return 'default';
  if (status === 'ACTIVE') return 'success';
  return 'info';
}

const EventAddress: React.FC<{ event: Event }> = ({ event }) => {
  if (!event.address) return null;
  return (
    <Typography color="text.secondary" data-testid="event-address">
      {event.address}
    </Typography>
  );
};

const CancellationReason: React.FC<{ event: Event }> = ({ event }) => {
  if (event.status !== 'CANCELLED' || !event.cancellationReason) return null;
  return (
    <Typography color="text.secondary" data-testid="cancellation-reason">
      Cancelled: {event.cancellationReason}
    </Typography>
  );
};

const EventHeaderActions: React.FC<{
  event: Event;
  onEdit: () => void;
  onCancel: () => void;
  onRecreate: () => void;
  onPrint: () => void;
}> = ({ event, onEdit, onCancel, onRecreate, onPrint }) => (
  <>
    <Button variant="outlined" startIcon={<PrintIcon />} onClick={onPrint} data-testid="print-sheets-open">
      Print sheets
    </Button>
    <Button variant="outlined" onClick={onEdit} disabled={!acceptsEventEdits(event.status)} data-testid="edit-event">
      Edit location or settings
    </Button>
    <Button
      variant="outlined"
      color="error"
      onClick={onCancel}
      disabled={!isCancellable(event.status)}
      data-testid="cancel-event"
    >
      Cancel event
    </Button>
    <Button
      variant="outlined"
      onClick={onRecreate}
      disabled={event.status !== 'CANCELLED'}
      data-testid="recreate-event"
    >
      Create another at a new time
    </Button>
    <Button
      component={Link}
      to={`${SHOW_SELL_BASE}/units/${event.unitId}/campaigns/${event.unitCampaignId}/show-sell/${event.showAndSellId}/report`}
      data-testid="show-sell-report-link"
    >
      Report
    </Button>
  </>
);

const CancelRefusalNote: React.FC<{ event: Event }> = ({ event }) => {
  if (isCancellable(event.status) || event.status === 'CANCELLED') return null;
  return (
    <Typography variant="body2" color="text.secondary" data-testid="cancel-refusal-note">
      This event has already started. A started event is finished by finalizing it — cancellation is only for a Show
      &amp; Sell that has not begun.
    </Typography>
  );
};

function cancelledSentence(summary: CancelSummary): string {
  const allocations = summary.released === 1 ? 'allocation' : 'allocations';
  const signups = summary.signups === 1 ? 'signup' : 'signups';
  return `Cancelled: ${summary.released} product ${allocations} released back to the campaign, ${summary.signups} Scout ${signups} cancelled.`;
}

const EventActionNotice: React.FC<{ message: string | null; onDismiss: () => void }> = ({ message, onDismiss }) => {
  if (message === null) return null;
  return (
    <Box
      sx={{ mb: 3 }}
      role="status"
      data-testid="event-action-notice"
      p={2}
      border="1px solid"
      borderColor="divider"
      borderRadius={1}
    >
      <Stack direction="row" spacing={2} alignItems="center" justifyContent="space-between" flexWrap="wrap" useFlexGap>
        <Typography data-testid="event-action-notice-text">{message}</Typography>
        <Button size="small" onClick={onDismiss} data-testid="dismiss-event-action-notice">
          Dismiss
        </Button>
      </Stack>
    </Box>
  );
};
