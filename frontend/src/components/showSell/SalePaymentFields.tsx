import React from 'react';
import { IconButton, MenuItem, Select, Stack, TextField, Tooltip } from '@mui/material';
import HelpOutlineIcon from '@mui/icons-material/HelpOutline';
import {
  OTHER_DETAILS_MAX_CHARS,
  SPLIT_PAYMENT_TOOLTIP,
  isOtherMethodOption,
  type PaymentMethodOption,
} from '../../lib/saleDesk';

export const SalePaymentFields: React.FC<{
  idPrefix: string;
  optionTestIdPrefix: string;
  options: readonly PaymentMethodOption[];
  method: string;
  onMethodChange: (method: string, nextOtherDetails: string) => void;
  otherSelected: boolean;
  otherDetails: string;
  onOtherDetailsChange: (value: string) => void;
  otherDetailsLabel?: string;
  disabled: boolean;
}> = ({
  idPrefix,
  optionTestIdPrefix,
  options,
  method,
  onMethodChange,
  otherSelected,
  otherDetails,
  onOtherDetailsChange,
  otherDetailsLabel = 'Other details',
  disabled,
}) => (
  <>
    <Stack direction="row" spacing={1} alignItems="center" sx={{ minWidth: 220 }}>
      <Select
        size="small"
        label="Payment method"
        value={method}
        displayEmpty
        onChange={(change) => {
          const value = change.target.value;
          onMethodChange(value, isOtherMethodOption(options, value) ? otherDetails : '');
        }}
        disabled={disabled}
        data-testid={`${idPrefix}-payment-method`}
        inputProps={{ 'aria-label': 'Payment method' }}
        sx={{ minWidth: 220, flex: 1 }}
      >
        <MenuItem value="">Choose a payment method</MenuItem>
        {options.map((entry) => (
          <MenuItem key={entry.value} value={entry.value} data-testid={`${optionTestIdPrefix}-${entry.value}`}>
            {entry.label}
          </MenuItem>
        ))}
      </Select>
      <Tooltip title={SPLIT_PAYMENT_TOOLTIP} describeChild>
        <IconButton
          size="small"
          aria-label="How split payments are recorded"
          data-testid={`${idPrefix}-payment-help`}
          disabled={disabled}
        >
          <HelpOutlineIcon fontSize="small" />
        </IconButton>
      </Tooltip>
    </Stack>
    {otherSelected ? (
      <TextField
        label={otherDetailsLabel}
        value={otherDetails}
        onChange={(change) => onOtherDetailsChange(change.target.value)}
        disabled={disabled}
        inputProps={{
          'aria-label': 'Other payment details',
          'data-testid': `${idPrefix}-other-details`,
          maxLength: OTHER_DETAILS_MAX_CHARS,
        }}
        sx={{ minWidth: 220 }}
      />
    ) : null}
  </>
);
