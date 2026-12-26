import { Button, Chip, Stack, Typography } from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import { formatReportScope } from '../lib/reportModel';
import type { ReportHeader } from '../lib/reportModel';

const ScopeLine: React.FC<{ header: ReportHeader; onRefresh?: () => void }> = ({ header, onRefresh }) => (
  <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
    <Typography variant="subtitle2" data-testid="report-scope">
      {formatReportScope(header) || 'No campaign or Scout filter'}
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
      No filters applied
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
  versions?: Record<string, number>;
  onRefresh?: () => void;
}> = ({ header, onRefresh }) => (
  <Stack spacing={1} data-testid="report-meta" sx={{ mb: 2 }}>
    <ScopeLine header={header} onRefresh={onRefresh} />
    <Stack direction="row" spacing={1} flexWrap="wrap" data-testid="report-filters">
      <FilterLine filters={header.filters} />
    </Stack>
    <Stack direction="row" spacing={2} flexWrap="wrap">
      <Typography variant="body2" data-testid="report-generated-at" title={header.generatedAt}>
        Last updated {header.generatedAt}
      </Typography>
    </Stack>
  </Stack>
);
