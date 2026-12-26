import React, { useState } from 'react';
import { Alert, Box, Button, Card, CardContent, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from '@mui/material';
import { MAX_CASH_CENTS, centsLabel, emptyReturnOf } from '../../lib/finalization';
import type { CashDraft, ReturnDraft } from '../../lib/finalization';

import type { Preview, Share } from './finalizationModel';

export const RoundingTable: React.FC<{
  shares: readonly Share[];
  scoutNames: ReadonlyMap<string, string>;
  unassignedCents: number;
  drafts: ReadonlyMap<string, string>;
  remainingCents: number;
  saving: boolean;
  disabled?: boolean;
  onDraft: (profileId: string, value: string) => void;
  onSave: () => void;
}> = ({ shares, scoutNames, unassignedCents, drafts, remainingCents, saving, disabled, onDraft, onSave }) => {
  const [help, setHelp] = useState(false);
  const controlsDisabled = saving || Boolean(disabled);
  return (
    <Card variant="outlined" data-testid="rounding-card">
      <CardContent>
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }} flexWrap="wrap" useFlexGap>
          <Typography variant="subtitle1">Rounding of the leftover cents</Typography>
          <Button
            size="small"
            onClick={() => setHelp((current) => !current)}
            aria-expanded={help}
            aria-controls="rounding-help-text"
            data-testid="rounding-help-toggle"
          >
            Why this exists
          </Button>
        </Stack>
        {help ? <RoundingHelp /> : null}
        <Box sx={{ overflowX: 'auto' }}>
          <Table size="small" aria-label="Rounding draft for this event">
            <TableHead>
              <TableRow>
                <TableCell>Scout</TableCell>
                <TableCell>Confirmed minutes</TableCell>
                <TableCell>Base share</TableCell>
                <TableCell>Draft cents</TableCell>
                <TableCell>Pending amount</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {shares.map((share) => (
                <RoundingRow
                  key={share.profileId}
                  share={share}
                  scoutName={scoutNames.get(share.profileId) || 'Unknown Scout'}
                  value={drafts.get(share.profileId) ?? String(share.roundingCreditCents)}
                  saving={controlsDisabled}
                  onDraft={onDraft}
                />
              ))}
            </TableBody>
          </Table>
        </Box>
        <Stack direction="row" spacing={2} alignItems="center" sx={{ pt: 1 }} flexWrap="wrap" useFlexGap>
          <Button variant="outlined" onClick={onSave} disabled={controlsDisabled} data-testid="save-rounding-draft">
            {saving ? 'Saving…' : 'Save rounding draft'}
          </Button>
          <Typography variant="body2" color="text.secondary" data-testid="rounding-remaining">
            {unassignedCents} {unassignedCents === 1 ? 'cent' : 'cents'} to place; {remainingCents} still unplaced.
          </Typography>
        </Stack>
      </CardContent>
    </Card>
  );
};

const RoundingHelp: React.FC = () => (
  <Typography id="rounding-help-text" variant="body2" color="text.secondary" data-testid="rounding-help-text">
    A pool split equally or by confirmed minutes rounds each Scout's share down to whole cents and can leave a residue:
    $100.00 across three equal Scouts is $33.33 each with one cent unplaced. Nobody may keep it silently, and no share
    may be rounded up on its own, so the Kernel assigns the residue here — one whole cent at a time, never more than the
    residue — and approval waits until every cent has a Scout.
  </Typography>
);

const RoundingRow: React.FC<{
  share: Share;
  scoutName: string;
  value: string;
  saving: boolean;
  onDraft: (profileId: string, value: string) => void;
}> = ({ share, scoutName, value, saving, onDraft }) => (
  <TableRow data-testid={`rounding-row-${share.profileId}`}>
    <TableCell data-testid={`rounding-scout-${share.profileId}`}>{scoutName}</TableCell>
    <TableCell data-testid={`rounding-minutes-${share.profileId}`}>{share.actualMinutes}</TableCell>
    <TableCell data-testid={`rounding-base-${share.profileId}`}>{centsLabel(share.baseAmountCents)}</TableCell>
    <TableCell>
      <TextField
        size="small"
        inputMode="numeric"
        value={value}
        onChange={(input) => onDraft(share.profileId, input.target.value)}
        disabled={saving}
        inputProps={{
          'data-testid': `rounding-cents-${share.profileId}`,
          'aria-label': `Rounding cents for Scout ${scoutName}`,
        }}
        sx={{ width: 90 }}
      />
    </TableCell>
    <TableCell data-testid={`rounding-total-${share.profileId}`}>{centsLabel(share.amountCents)}</TableCell>
  </TableRow>
);

export const ReturnTable: React.FC<{
  lines: Preview['returnLines'];
  productNames: ReadonlyMap<string, string>;
  drafts: ReadonlyMap<string, ReturnDraft>;
  onDraft: (productId: string, draft: ReturnDraft) => void;
}> = ({ lines, productNames, drafts, onDraft }) => {
  if (lines.length === 0) {
    return (
      <Alert severity="info" data-testid="return-nothing-note">
        This event holds no stock to count back, so there is nothing to return. Approval records an empty return set.
      </Alert>
    );
  }
  return (
    <Card variant="outlined" data-testid="return-card">
      <CardContent>
        <Typography variant="subtitle1" gutterBottom>
          Physical count of what came back
        </Typography>
        <Box sx={{ overflowX: 'auto' }}>
          <Table size="small" aria-label="Returns at finalization">
            <TableHead>
              <TableRow>
                <TableCell>Product</TableCell>
                <TableCell>Held</TableCell>
                <TableCell>Sold</TableCell>
                <TableCell>Expected back</TableCell>
                <TableCell>Actually back</TableCell>
                <TableCell>Why it differs</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {lines.map((line) => (
                <ReturnRow
                  key={line.productId}
                  line={line}
                  productName={productNames.get(line.productId) || 'Unknown product'}
                  draft={drafts.get(line.productId) ?? emptyReturnOf(line, productNames.get(line.productId))}
                  onDraft={onDraft}
                />
              ))}
            </TableBody>
          </Table>
        </Box>
      </CardContent>
    </Card>
  );
};

const ReturnRow: React.FC<{
  line: Preview['returnLines'][number];
  productName: string;
  draft: ReturnDraft;
  onDraft: (productId: string, draft: ReturnDraft) => void;
}> = ({ line, productName, draft, onDraft }) => (
  <TableRow data-testid={`return-row-${line.productId}`}>
    <TableCell data-testid={`return-product-${line.productId}`}>{productName}</TableCell>
    <TableCell>{line.allocatedQty}</TableCell>
    <TableCell>{line.soldQty}</TableCell>
    <TableCell data-testid={`return-expected-${line.productId}`}>{line.expectedQty}</TableCell>
    <TableCell>
      <TextField
        size="small"
        inputMode="numeric"
        value={draft.actual}
        onChange={(input) => onDraft(line.productId, { ...draft, actual: input.target.value })}
        inputProps={{
          'data-testid': `return-actual-${line.productId}`,
          'aria-label': `Units actually returned for ${productName}`,
        }}
        sx={{ width: 90 }}
      />
    </TableCell>
    <TableCell>
      <TextField
        size="small"
        value={draft.reason}
        onChange={(input) => onDraft(line.productId, { ...draft, reason: input.target.value })}
        inputProps={{
          'data-testid': `return-reason-${line.productId}`,
          'aria-label': `Why the returned count differs for ${productName}`,
        }}
        sx={{ width: 220 }}
      />
    </TableCell>
  </TableRow>
);

export const CashForm: React.FC<{
  expectedCents: number;
  draft: CashDraft;
  discrepancyCents: number;
  onDraft: (draft: CashDraft) => void;
}> = ({ expectedCents, draft, discrepancyCents, onDraft }) => (
  <Card variant="outlined" data-testid="cash-card">
    <CardContent>
      <Typography variant="subtitle1" gutterBottom>
        Cash count
      </Typography>
      <Stack direction="row" spacing={2} flexWrap="wrap" useFlexGap alignItems="center">
        <Typography data-testid="cash-expected">
          Expected cash from sales: {centsLabel(expectedCents)}
        </Typography>
        <Typography data-testid="cash-discrepancy">Counted differs by {centsLabel(discrepancyCents)}</Typography>
      </Stack>
      <Stack direction="row" spacing={2} sx={{ pt: 1 }} flexWrap="wrap" useFlexGap>
        <CashField
          testId="cash-actual"
          label="Cash counted ($)"
          value={draft.actual}
          width={190}
          numeric
          onChange={(value) => onDraft({ ...draft, actual: value })}
        />
        <CashField
          testId="cash-adjustment"
          label="Cash adjustment ($)"
          value={draft.adjustment}
          width={190}
          numeric
          onChange={(value) => onDraft({ ...draft, adjustment: value })}
        />
        <CashField
          testId="cash-adjustment-reason"
          label="Reason for adjustment"
          value={draft.adjustmentReason}
          width={240}
          onChange={(value) => onDraft({ ...draft, adjustmentReason: value })}
        />
        <CashField
          testId="cash-explanation"
          label="Explanation for difference"
          value={draft.explanation}
          width={280}
          onChange={(value) => onDraft({ ...draft, explanation: value })}
        />
      </Stack>
      <Typography variant="body2" color="text.secondary" data-testid="cash-guidance">
        Enter amounts in dollars, like 125.50 — counted cash can be up to {centsLabel(MAX_CASH_CENTS)}. An adjustment
        needs its reason, and any difference between counted and expected needs an explanation — both are kept on the
        approved version.
      </Typography>
    </CardContent>
  </Card>
);

const CashField: React.FC<{
  testId: string;
  label: string;
  value: string;
  width: number;
  numeric?: boolean;
  onChange: (value: string) => void;
}> = ({ testId, label, value, width, numeric, onChange }) => (
  <TextField
    size="small"
    label={label}
    value={value}
    onChange={(input) => onChange(input.target.value)}
    slotProps={{ htmlInput: { 'data-testid': testId, inputMode: numeric ? 'decimal' : undefined } }}
    sx={{ width: { xs: '100%', sm: width } }}
  />
);
