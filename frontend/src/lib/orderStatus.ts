export interface OrderStatusPresentation {
  color: 'warning' | 'success';
  label: string;
}

export type OrderStatusChipVariant = 'table' | 'receipt';

export const getOrderStatusPresentation = (
  status: string,
  variant: OrderStatusChipVariant = 'table',
): OrderStatusPresentation => {
  if (status === 'CONFIRMED') {
    return { color: 'success', label: 'Payment confirmed' };
  }
  return {
    color: 'warning',
    label: variant === 'receipt' ? 'Awaiting payment confirmation' : 'New',
  };
};

export default getOrderStatusPresentation;
