import { Button, Chip, Stack, Typography } from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import { REPORT_SCOPE_FIELDS } from '../lib/reportModel';
import type { ReportHeader } from '../lib/reportModel';

function scopeParts(header: ReportHeader): string[] {
  const parts: string[] = [];
  for (const [label, key] of REPORT_SCOPE_FIELDS) {
    const value = header.scope[key];
    if (value) parts.push(`${label} ${value}`);
  }
  return parts;
}

function versionEntries(versions: Record<string, number>): string[] {
  return Object.keys(versions)
    .sort()
    .map((id) => `${id} v${String(versions[id])}`);
}

const VISIBLE_VERSIONS = 6;

function versionsSentence(entries: readonly string[]): string {
  const named = entries.length === 0 ? '' : `: ${entries.slice(0, VISIBLE_VERSIONS).join(', ')}`;
  const remainder = entries.length > VISIBLE_VERSIONS ? ` … (+${String(entries.length - VISIBLE_VERSIONS)})` : '';
  const noun = entries.length === 1 ? 'source record' : 'source records';
  return `Assembled from ${String(entries.length)} ${noun}${named}${remainder}`;
}

const ScopeLine: React.FC<{ header: ReportHeader; onRefresh?: () => void }> = ({ header, onRefresh }) => (
  <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
    <Typography variant="subtitle2" data-testid="report-scope">
      {scopeParts(header).join(' · ') || 'No scope named'}
    </Typography>
    {header.finalizationId !== undefined && (
      <Chip size="small" label={`Finalization ${header.finalizationId}`} data-testid="report-finalization" />
    )}
    {onRefresh !== undefined && (
      <Button
        size="small"
        startIcon={<RefreshIcon />}
        onClick={onRefresh}
        data-testid="report-refresh"
        sx={{ minHeight: 44, ml: 'auto' }}
      >
        Refresh
      </Button>
    )}
  </Stack>
);

const FilterLine: React.FC<{ filters: readonly string[] }> = ({ filters }) =>
  filters.length === 0 ? (
    <Typography variant="body2" color="text.secondary">
      No filters — every row in this scope.
    </Typography>
  ) : (
    <Stack direction="row" spacing={1}>
      {filters.map((filter) => (
        <Chip key={filter} size="small" variant="outlined" label={filter} />
      ))}
    </Stack>
  );

export const ReportMeta: React.FC<{
  header: ReportHeader;
  versions: Record<string, number>;
  onRefresh?: () => void;
}> = ({ header, versions, onRefresh }) => {
  const entries = versionEntries(versions);
  return (
    <Stack spacing={1} data-testid="report-meta" sx={{ mb: 2 }}>
      <ScopeLine header={header} onRefresh={onRefresh} />
      <Stack direction="row" spacing={1} flexWrap="wrap" data-testid="report-filters">
        <FilterLine filters={header.filters} />
      </Stack>
      <Stack direction="row" spacing={2} flexWrap="wrap">
        <Typography variant="body2" data-testid="report-generated-at" title={header.generatedAt}>
          Generated {header.generatedAt}
        </Typography>
        <Typography variant="body2" data-testid="report-source-versions">
          {versionsSentence(entries)}
        </Typography>
      </Stack>
    </Stack>
  );
};
