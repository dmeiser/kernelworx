/**
 * EditPaymentMethodDialog - Dialog for renaming an existing custom payment method
 *
 * Thin wrapper over the shared PaymentMethodDialog (mode="edit").
 *
 * Features:
 * - Pre-filled name input
 * - Validation against reserved and existing names. Reserved names default
 *   to the Account list (cash, check); Unit Settings passes
 *   UNIT_RESERVED_NAMES to also reject 'other'. The wrapper re-validates
 *   with the forwarded reservedNames in its submit handler because the
 *   shared dialog validates against the default list only; an invalid name
 *   throws so the dialog stays open and the message is shown inside the dialog content.
 * - Loading state during update
 */

import React, { useEffect, useState } from 'react';
import { PaymentMethodDialog } from './PaymentMethodDialog';
import { RESERVED_NAMES, validatePaymentMethodName } from '../lib/paymentMethodValidation';

interface EditPaymentMethodDialogProps {
  open: boolean;
  onClose: () => void;
  onUpdate: (oldName: string, newName: string) => Promise<void>;
  currentName: string;
  existingNames: string[];
  isLoading?: boolean;
  /** Reserved names to reject (case-insensitive); defaults to Account's cash/check. */
  reservedNames?: readonly string[];
}

export const EditPaymentMethodDialog: React.FC<EditPaymentMethodDialogProps> = ({
  open,
  onClose,
  onUpdate,
  currentName,
  existingNames,
  isLoading = false,
  reservedNames = RESERVED_NAMES,
}) => {
  const [nameError, setNameError] = useState<string | null>(null);

  // Clear a stale validation error whenever the dialog opens or closes.
  useEffect(() => {
    setNameError(null);
  }, [open]);

  const handleSubmit = async (newName: string): Promise<void> => {
    const result = validatePaymentMethodName(newName, existingNames, currentName, reservedNames);
    if (!result.valid && result.error) {
      setNameError(result.error);
      throw new Error(result.error);
    }
    setNameError(null);
    try {
      await onUpdate(currentName, newName);
    } catch (err) {
      setNameError(err instanceof Error ? err.message : 'Failed to update payment method');
      throw err;
    }
  };

  return (
    <PaymentMethodDialog
      mode="edit"
      open={open}
      onClose={onClose}
      onSubmit={handleSubmit}
      existingNames={existingNames}
      currentName={currentName}
      isLoading={isLoading}
      externalError={nameError}
      onExternalErrorClear={() => setNameError(null)}
    />
  );
};
