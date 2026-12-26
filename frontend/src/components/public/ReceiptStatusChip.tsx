import { Chip } from '@mui/material';
import type { GqlOrderStatus } from '../../types/graphql-generated';
import { getOrderStatusPresentation } from '../../lib/orderStatus';

export const ReceiptStatusChip: React.FC<{ status: GqlOrderStatus }> = ({ status }) => {
  const presentation = getOrderStatusPresentation(status, 'receipt');
  return (
    <Chip
      size="small"
      color={presentation.color}
      label={presentation.label ?? status}
      data-testid="receipt-status-chip"
    />
  );
};

export default ReceiptStatusChip;
