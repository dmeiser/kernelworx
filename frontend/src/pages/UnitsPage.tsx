import React, { useState } from 'react';
import { useMutation, useQuery } from '@apollo/client/react';
import { useNavigate } from 'react-router-dom';
import { Alert, Box, Button, Card, CardContent, Stack, TextField, Typography } from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import GroupWorkIcon from '@mui/icons-material/GroupWork';
import { CREATE_UNIT, MY_UNITS, REDEEM_UNIT_INVITE } from '../lib/graphql';
import type { GateQuery } from '../components/QueryGate';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { FormDialog } from '../components/FormDialog';
import { QueryGate } from '../components/QueryGate';
import { ConnectionRestNotice } from '../components/ConnectionRestNotice';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import { EmptyState } from '../components/EmptyState';
import { ErrorAlert } from '../components/ErrorAlert';
import { LoadingState } from '../components/LoadingState';
import { PageHeader } from '../components/PageHeader';
import { UnitFormFields } from '../components/UnitFormFields';
import { createUnitInput, emptyUnitForm, unitFormErrors, type UnitFormValues } from '../lib/unitForm';
import {
  SHOW_SELL_BASE,
  UNIT_PAGE_SIZE,
  createWriteIntent,
  isDuplicateUnitError,
  refreshQuery,
  unitDisplayName,
} from '../lib/units';
import type { WriteIntent } from '../lib/units';
import type { GqlMyUnitsQuery, GqlUnit } from '../types/graphql-generated';

export const UnitsPage: React.FC = () => {
  const [createOpen, setCreateOpen] = useState(false);
  const unitList = useQuery<GqlMyUnitsQuery>(MY_UNITS, { variables: { page: { limit: UNIT_PAGE_SIZE } } });
  const completeUnits = useCompleteConnection<GqlUnit>(unitList.data?.myUnits, {
    query: MY_UNITS,
    field: 'myUnits',
    limit: UNIT_PAGE_SIZE,
  });
  const openCreate = () => setCreateOpen(true);
  const refreshUnits = () => completeUnits.refresh(() => unitList.refetch());

  return (
    <>
      <PageHeader
        title="Units"
        subtitle="The Units you administer. A Unit holds its own campaigns, roster, and inventory."
        icon={GroupWorkIcon}
        action={
          <Button variant="contained" startIcon={<AddIcon />} onClick={openCreate} data-testid="create-unit">
            Create Unit
          </Button>
        }
      />

      <RedeemInviteCard onRedeemed={refreshUnits} />

      <UnitListSection result={unitList} units={completeUnits.items} rest={completeUnits} onCreate={openCreate} />

      {createOpen && <CreateUnitDialog onClose={() => setCreateOpen(false)} onCreated={refreshUnits} />}
    </>
  );
};

const UnitListSection: React.FC<{
  result: GateQuery;
  units: GqlUnit[];
  rest: { loadingRest: boolean; failedRest: boolean };
  onCreate: () => void;
}> = ({ result, units, rest, onCreate }) => (
  <QueryGate query={result} loading={<LoadingState />} failure={<ErrorAlert message="Could not load your Units." />}>
    <UnitListBody units={units} onCreate={onCreate} />
    <ConnectionRestNotice loading={rest.loadingRest} failed={rest.failedRest} />
  </QueryGate>
);

const UnitListBody: React.FC<{ units: GqlUnit[]; onCreate: () => void }> = ({ units, onCreate }) =>
  units.length === 0 ? (
    <EmptyState
      testId="unit-list-empty"
      title="No Units yet"
      message="Create a Unit to run its campaigns, roster, and inventory."
      actionLabel="Create Unit"
      actionIcon={AddIcon}
      onAction={onCreate}
    />
  ) : (
    <Stack spacing={2} data-testid="unit-list">
      {units.map((unit) => (
        <UnitCard key={unit.unitId} unit={unit} />
      ))}
    </Stack>
  );

const UnitCard: React.FC<{ unit: GqlUnit }> = ({ unit }) => {
  const navigate = useNavigate();
  return (
    <Card variant="outlined">
      <CardContent>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems={{ sm: 'center' }}>
          <Box sx={{ flexGrow: 1 }}>
            <Typography variant="h6" data-testid={`unit-name-${unit.unitId}`}>
              {unitDisplayName(unit)}
            </Typography>
            <Typography color="text.secondary" data-testid={`unit-summary-${unit.unitId}`}>
              {unit.unitType} {unit.unitNumber} · {unit.city}, {unit.state} · {unit.adminCount} Unit Admin
              {unit.adminCount === 1 ? '' : 's'}
            </Typography>
          </Box>
          <Button
            variant="outlined"
            onClick={() => void navigate(`${SHOW_SELL_BASE}/units/${unit.unitId}`)}
            data-testid={`open-unit-${unit.unitId}`}
          >
            Manage
          </Button>
        </Stack>
      </CardContent>
    </Card>
  );
};

const RedeemInviteCard: React.FC<{ onRedeemed: () => Promise<unknown> }> = ({ onRedeemed }) => {
  const [code, setCode] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [redeemInvite, { loading }] = useMutation(REDEEM_UNIT_INVITE);
  const intents = React.useRef(new Map<string, WriteIntent>());

  const redeem = async () => {
    const inviteCode = code.trim();
    if (!inviteCode) {
      setError('Enter the invite code you were given.');
      return;
    }
    const intent = intents.current.get(inviteCode) ?? createWriteIntent();
    intents.current.set(inviteCode, intent);
    setError(null);
    setMessage(null);
    try {
      await redeemInvite({
        variables: { input: { inviteCode, idempotency: { idempotencyKey: intent.keyFor({ inviteCode }) } } },
      });
      intent.reset();
      intents.current.delete(inviteCode);
      setCode('');
      setMessage('Invite redeemed. The Unit now appears in your list.');
      await refreshQuery(onRedeemed);
    } catch (redeemFailure) {
      setError((redeemFailure as Error).message || 'That invite code could not be redeemed.');
    }
  };

  return (
    <Card variant="outlined" sx={{ mb: 3 }}>
      <CardContent>
        <Typography variant="subtitle1" gutterBottom>
          Redeem an invite code
        </Typography>
        <Typography color="text.secondary" sx={{ mb: 2 }}>
          A Unit Admin can invite you. Paste the 16-character code to become a Unit Admin of that Unit.
        </Typography>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1}>
          <TextField
            label="Invite code"
            value={code}
            onChange={(event) => setCode(event.target.value)}
            disabled={loading}
            sx={{ flexGrow: 1 }}
            inputProps={{ 'data-testid': 'invite-code' }}
          />
          <Button variant="outlined" onClick={() => void redeem()} disabled={loading} data-testid="redeem-invite">
            {loading ? 'Redeeming…' : 'Redeem'}
          </Button>
        </Stack>
        {message && (
          <Alert severity="success" sx={{ mt: 2 }} data-testid="redeem-success">
            {message}
          </Alert>
        )}
        {error && <ErrorAlert sx={{ mt: 2 }} message={error} />}
      </CardContent>
    </Card>
  );
};

const CreateUnitDialog: React.FC<{ onClose: () => void; onCreated: () => Promise<unknown> }> = ({
  onClose,
  onCreated,
}) => {
  const [values, setValues] = useState<UnitFormValues>(emptyUnitForm);
  const [formErrors, setFormErrors] = useState<Partial<Record<keyof UnitFormValues, string>>>({});
  const [pendingConfirm, setPendingConfirm] = useState<PendingDuplicate | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [createUnit, { loading }] = useMutation(CREATE_UNIT);

  const intent = React.useRef(createWriteIntent());

  const submit = async (formValues: UnitFormValues, duplicateConfirmed: boolean) => {
    setError(null);
    try {
      const body = createUnitInput(formValues, '', duplicateConfirmed);
      await createUnit({
        variables: { input: { ...body, idempotency: { idempotencyKey: intent.current.keyFor(body) } } },
      });
      intent.current.reset();
      setPendingConfirm(null);
      await refreshQuery(onCreated);
      onClose();
    } catch (mutationError) {
      if (isDuplicateUnitError(mutationError)) {
        setPendingConfirm({ values: formValues });
        return;
      }
      setError((mutationError as Error).message || 'Could not create the Unit.');
    }
  };

  const handleCreate = async () => {
    const errors = unitFormErrors(values);
    setFormErrors(errors);
    if (Object.keys(errors).length > 0) {
      throw new Error('Fill in the Unit type, number, city, and state.');
    }
    await submit(values, false);
  };

  return (
    <>
      <FormDialog
        title="Create a Unit"
        confirmLabel="Create Unit"
        onCancel={onClose}
        onConfirm={handleCreate}
        error={error}
        onDismissError={() => setError(null)}
      >
        <UnitFormFields values={values} onChange={setValues} errors={formErrors} disabled={loading} isCreate />
      </FormDialog>

      <ConfirmDialog
        open={pendingConfirm !== null}
        title="A Unit with these details already exists"
        confirmLabel="Create it as a separate Unit"
        confirmColor="warning"
        isLoading={loading}
        onClose={() => setPendingConfirm(null)}
        onConfirm={async () => {
          if (pendingConfirm) await submit(pendingConfirm.values, true);
        }}
      >
        <Typography>
          Another Unit already uses exactly this type, number, city, and state. Creating this one keeps them separate:
          no shared Unit Admins, no merged history.
        </Typography>
      </ConfirmDialog>
    </>
  );
};

interface PendingDuplicate {
  values: UnitFormValues;
}
