import React, { useState } from 'react';
import { Box, Button, Chip, Stack } from '@mui/material';
import { finalizationStateLabel } from '../../lib/finalization';
import { ErrorAlert } from '../ErrorAlert';
import { LoadingState } from '../LoadingState';
import { QueryGate } from '../QueryGate';

import { approvalIsOpen } from './finalizationModel';
import type { FinalizationSection, PanelProps, Preview, Version } from './finalizationModel';
import { usePreview, useVersionHistory } from './useFinalizationQueries';
import { ApprovalForm } from './FinalizationApprovalForm';
import { ReopenFinalization } from './FinalizationReopen';
import { FinalizationHistory } from './FinalizationHistoryPanel';

export const FinalizationPanel: React.FC<PanelProps> = ({ event, timezone, onChanged }) => {
  const [section, setSection] = useState<FinalizationSection>('approval');
  const [revision, setRevision] = useState(0);
  const open = approvalIsOpen(event.status);
  const preview = usePreview(event, open);
  const versions = useVersionHistory(event.showAndSellId, revision);
  const markWritten = () => setRevision((current) => current + 1);
  return (
    <Box sx={{ pt: 2 }}>
      <SectionTabs section={section} open={open} onSection={setSection} />
      <CurrentApproval versions={versions.rest.items} />
      <ReopenOrApproval
        event={event}
        open={open}
        preview={preview}
        versions={versions}
        section={section}
        timezone={timezone}
        revision={revision}
        onChanged={onChanged}
        onWritten={markWritten}
      />
    </Box>
  );
};

const SectionTabs: React.FC<{
  section: FinalizationSection;
  open: boolean;
  onSection: (section: FinalizationSection) => void;
}> = ({ section, open, onSection }) => (
  <Stack direction="row" spacing={1} sx={{ mb: 2 }} flexWrap="wrap" useFlexGap>
    <Button
      variant={section === 'approval' ? 'contained' : 'outlined'}
      onClick={() => onSection('approval')}
      disabled={!open}
      data-testid="finalization-approval-section"
    >
      Approve
    </Button>
    <Button
      variant={section === 'history' ? 'contained' : 'outlined'}
      onClick={() => onSection('history')}
      data-testid="finalization-history-tab"
    >
      Version history
    </Button>
  </Stack>
);

const CurrentApproval: React.FC<{ versions: readonly Version[] }> = ({ versions }) => {
  const current = versions.find((version) => version.status === 'APPROVED');
  return <Chip sx={{ mb: 2 }} label={finalizationStateLabel(current?.status)} data-testid="finalization-state-chip" />;
};

const ReopenOrApproval: React.FC<
  PanelProps & {
    open: boolean;
    preview: ReturnType<typeof usePreview>;
    versions: ReturnType<typeof useVersionHistory>;
    section: FinalizationSection;
    revision: number;
    onWritten: () => void;
  }
> = ({ event, open, preview, versions, section, timezone, revision, onChanged, onWritten }) => {
  if (!open) {
    return (
      <FinishedEvent
        event={event}
        versions={versions}
        timezone={timezone}
        revision={revision}
        onChanged={onChanged}
        onWritten={onWritten}
      />
    );
  }
  if (section === 'history') {
    return <FinalizationHistory event={event} versions={versions} timezone={timezone} revision={revision} />;
  }
  return (
    <QueryGate
      query={preview}
      loading={<LoadingState minHeight="240px" />}
      failure={<ErrorAlert message="Could not load the pending finalization picture for this event." />}
    >
      <ApprovalForm
        event={event}
        preview={preview.data?.showAndSellFinalizationPreview as Preview}
        onChanged={onChanged}
        refetchPreview={preview.refetch}
        onWritten={onWritten}
      />
    </QueryGate>
  );
};

const FinishedEvent: React.FC<
  PanelProps & { versions: ReturnType<typeof useVersionHistory>; revision: number; onWritten: () => void }
> = ({ event, versions, timezone, revision, onChanged, onWritten }) => (
  <>
    <ReopenFinalization event={event} versions={versions.rest.items} onChanged={onChanged} onWritten={onWritten} />
    <FinalizationHistory event={event} versions={versions} timezone={timezone} revision={revision} />
  </>
);
