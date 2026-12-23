import React from 'react';
import { Stack, TextField } from '@mui/material';
import { BUYER_EMAIL_MAX_CHARS, BUYER_NAME_MAX_CHARS, BUYER_PHONE_MAX_CHARS } from '../../lib/saleDesk';

export const SaleBuyerFields: React.FC<{
  idPrefix: string;
  buyerName: string;
  onBuyerNameChange: (value: string) => void;
  buyerPhone: string;
  onBuyerPhoneChange: (value: string) => void;
  buyerEmail: string;
  onBuyerEmailChange: (value: string) => void;
  disabled: boolean;
}> = ({
  idPrefix,
  buyerName,
  onBuyerNameChange,
  buyerPhone,
  onBuyerPhoneChange,
  buyerEmail,
  onBuyerEmailChange,
  disabled,
}) => (
  <Stack direction="row" spacing={2} flexWrap="wrap" useFlexGap sx={{ mt: 2 }}>
    <TextField
      label="Buyer name"
      value={buyerName}
      onChange={(change) => onBuyerNameChange(change.target.value)}
      disabled={disabled}
      inputProps={{
        'aria-label': 'Buyer name',
        'data-testid': `${idPrefix}-buyer-name`,
        maxLength: BUYER_NAME_MAX_CHARS,
      }}
      sx={{ minWidth: 200 }}
    />
    <TextField
      label="Buyer phone"
      value={buyerPhone}
      onChange={(change) => onBuyerPhoneChange(change.target.value)}
      disabled={disabled}
      inputProps={{
        'aria-label': 'Buyer phone',
        'data-testid': `${idPrefix}-buyer-phone`,
        maxLength: BUYER_PHONE_MAX_CHARS,
      }}
      sx={{ minWidth: 160 }}
    />
    <TextField
      label="Buyer email"
      value={buyerEmail}
      onChange={(change) => onBuyerEmailChange(change.target.value)}
      disabled={disabled}
      inputProps={{
        'aria-label': 'Buyer email',
        'data-testid': `${idPrefix}-buyer-email`,
        maxLength: BUYER_EMAIL_MAX_CHARS,
      }}
      sx={{ minWidth: 200 }}
    />
  </Stack>
);
