/**
 * CreatePaymentMethodDialog - Dialog for creating a new custom payment method
 *
 * Thin wrapper over the shared PaymentMethodDialog (mode="create").
 *
 * Features:
 * - Name input with validation
 * - Reserved name checking: defaults to the Account list (cash, check);
 *   callers such as Unit Settings pass UNIT_RESERVED_NAMES to also reject
 *   'other'. The wrapper re-validates with the forwarded reservedNames in
 *   its submit handler because the shared dialog validates against the
 *   default list only; an invalid name throws so the dialog stays open and
 *   the message is shown inside the dialog content.
 * - Duplicate name prevention
 * - Loading state during creation
 */

import React, { useEffect, useState } from 'react';
import { PaymentMethodDialog } from './PaymentMethodDialog';
import { RESERVED_NAMES, validatePaymentMethodName } from '../lib/paymentMethodValidation';

interface CreatePaymentMethodDialogProps {
  open: boolean;
  onClose: () => void;
  onCreate: (name: string) => Promise<void>;
  existingNames: string[];
  isLoading?: boolean;
  /** Reserved names to reject (case-insensitive); defaults to Account's cash/check. */
  reservedNames?: readonly string[];
}

export const CreatePaymentMethodDialog: React.FC<CreatePaymentMethodDialogProps> = ({
  open,
  onClose,
  onCreate,
  existingNames,
  isLoading = false,
  reservedNames = RESERVED_NAMES,
}) => {
  const [nameError, setNameError] = useState<string | null>(null);

  // Clear a stale validation error whenever the dialog opens or closes.
  useEffect(() => {
    setNameError(null);
  }, [open]);

  const handleSubmit = async (name: string): Promise<void> => {
    const result = validatePaymentMethodName(name, existingNames, undefined, reservedNames);
    if (!result.valid && result.error) {
      setNameError(result.error);
      throw new Error(result.error);
    }
    setNameError(null);
    try {
      await onCreate(name);
    } catch (err) {
      setNameError(err instanceof Error ? err.message : 'Failed to create payment method');
      throw err;
    }
  };

  return (
    <PaymentMethodDialog
      mode="create"
      open={open}
      onClose={onClose}
      onSubmit={handleSubmit}
      existingNames={existingNames}
      isLoading={isLoading}
      externalError={nameError}
      onExternalErrorClear={() => setNameError(null)}
    />
  );
};
