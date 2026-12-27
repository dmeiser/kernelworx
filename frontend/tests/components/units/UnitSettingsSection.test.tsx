/**
 * Tests for UnitSettingsSection (Show & Sell, slice 2).
 *
 * Covers the form pre-filled from the unit fragment, the duplicate-metadata
 * warning, the identity/location validation messages, the UPDATE_UNIT save
 * (expectedVersion + a fresh idempotency key from lib/idempotency, mocked to a
 * fixed value), the success alert, the mutation-error alert, and the form
 * resync when the parent refetches a different unit.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { UnitSettingsSection } from '../../../src/components/units/UnitSettingsSection';
import { UPDATE_UNIT } from '../../../src/lib/unitGraphql';
import type { GqlUnitFieldsFragment } from '../../../src/types';

// Fixed idempotency key so the captured UPDATE_UNIT input is deterministic.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => 'test-idempotency-key',
}));

/** A full unit-fragment record; overrides replace individual fields. */
const makeUnit = (overrides: Partial<GqlUnitFieldsFragment> = {}): GqlUnitFieldsFragment => ({
  __typename: 'Unit',
  unitId: 'unit-1',
  unitType: 'Troop',
  unitNumber: 123,
  city: 'Springfield',
  state: 'IL',
  displayName: 'Springfield Troop 123',
  timezone: 'America/Chicago',
  splitDefault: 'EQUAL',
  councilNeedBasis: 'PHYSICAL_STOCK',
  adminCount: 2,
  activeInviteCount: 0,
  version: 7,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  duplicateMetadataWarning: false,
  grants: [],
  invites: [],
  paymentMethods: [],
  campaigns: [],
  ...overrides,
});

/** Captures the submitted UPDATE_UNIT input for assertions. */
let capturedUpdateInput: Record<string, unknown> | undefined;

const updateUnitMock = (): MockedResponse => ({
  request: {
    query: UPDATE_UNIT,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedUpdateInput = vars.input;
      return true;
    },
  },
  result: { data: { updateUnit: makeUnit() } },
});

const updateUnitErrorMock: MockedResponse = {
  request: { query: UPDATE_UNIT, variables: () => true },
  error: new Error('update refused'),
};

function renderSection(
  unit = makeUnit(),
  mocks: MockedResponse[] = [updateUnitMock()],
  onUnitChanged = vi.fn(),
) {
  return render(
    <MockedProvider mocks={mocks}>
      <UnitSettingsSection unit={unit} onUnitChanged={onUnitChanged} />
    </MockedProvider>,
  );
}

describe('UnitSettingsSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedUpdateInput = undefined;
  });

  test('pre-fills the form from the unit fragment', () => {
    renderSection();

    expect(screen.getByLabelText(/^Unit Number/)).toHaveValue(123);
    expect(screen.getByLabelText(/^City/)).toHaveValue('Springfield');
    expect(screen.getByRole('combobox', { name: /^State/i })).toHaveValue('IL');
    expect(screen.getByLabelText(/^Display Name/)).toHaveValue('Springfield Troop 123');
    expect(screen.getByLabelText(/^Timezone/)).toHaveValue('America/Chicago');
    expect(screen.getByRole('combobox', { name: /unit type/i })).toHaveTextContent('Troop');
    expect(screen.getByRole('combobox', { name: /default split method/i })).toHaveTextContent('Equal');
    expect(screen.getByRole('combobox', { name: /council need basis/i })).toHaveTextContent('Physical Stock');
  });

  test('renders the duplicate-metadata warning when the unit has one', () => {
    renderSection(makeUnit({ duplicateMetadataWarning: true }));

    expect(
      screen.getByText(/Another unit shares this type, number, city, and state/i),
    ).toBeInTheDocument();
  });

  test('rejects a non-positive unit number', async () => {
    const user = userEvent.setup();
    renderSection();

    await user.clear(screen.getByLabelText(/^Unit Number/));
    await user.type(screen.getByLabelText(/^Unit Number/), '0');
    await user.click(screen.getByRole('button', { name: /^save settings$/i }));

    await waitFor(() => {
      expect(screen.getByText('Unit number must be a positive whole number')).toBeInTheDocument();
    });
    expect(capturedUpdateInput).toBeUndefined();
  });

  test('rejects non-digit unit numbers and clears prior success and mutation alerts on validation failure', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [updateUnitMock()]);

    // Trigger a success message first.
    await user.click(screen.getByRole('button', { name: /^save settings$/i }));
    await waitFor(() => {
      expect(screen.getByText('Unit settings saved')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/^Unit Number/), { target: { value: '12.5' } });
    await user.click(screen.getByRole('button', { name: /^save settings$/i }));

    await waitFor(() => {
      expect(screen.getByText('Unit number must be a positive whole number')).toBeInTheDocument();
    });
    expect(screen.queryByText('Unit settings saved')).not.toBeInTheDocument();
  });

  test('includes a custom unit.unitType in the Select options', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit({ unitType: 'Brigade' }));

    const select = screen.getByRole('combobox', { name: /unit type/i });
    expect(select).toHaveTextContent('Brigade');
    await user.click(select);
    expect(await screen.findByRole('option', { name: 'Brigade' })).toBeInTheDocument();
  });

  test('rejects a missing city', async () => {
    const user = userEvent.setup();
    renderSection();

    await user.clear(screen.getByLabelText(/^City/));
    await user.click(screen.getByRole('button', { name: /^save settings$/i }));

    await waitFor(() => {
      expect(screen.getByText('City is required')).toBeInTheDocument();
    });
  });

  test('rejects a state that is not two uppercase letters', async () => {
    const user = userEvent.setup();
    renderSection();

    await user.clear(screen.getByRole('combobox', { name: /^State/i }));
    await user.type(screen.getByRole('combobox', { name: /^State/i }), 'il');
    await user.click(screen.getByRole('button', { name: /^save settings$/i }));

    await waitFor(() => {
      expect(
        screen.getByText('State must be two uppercase letters, for example CO'),
      ).toBeInTheDocument();
    });
  });

  test('rejects an empty unit type and pre-fills a null display name as empty', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit({ unitType: '', displayName: null }));

    // A null display name falls back to the empty string in the form.
    expect(screen.getByLabelText(/^Display Name/)).toHaveValue('');

    await user.click(screen.getByRole('button', { name: /^save settings$/i }));

    await waitFor(() => {
      expect(screen.getByText('Unit type is required')).toBeInTheDocument();
    });
    expect(capturedUpdateInput).toBeUndefined();
  });

  test('saves the edited unit type, split method, council basis, timezone, and display name', async () => {
    const user = userEvent.setup();
    renderSection();

    await user.click(screen.getByRole('combobox', { name: /unit type/i }));
    await waitFor(() => {
      expect(screen.getByRole('option', { name: 'Crew' })).toBeInTheDocument();
    });
    await user.click(screen.getByRole('option', { name: 'Crew' }));

    await user.click(screen.getByRole('combobox', { name: /default split method/i }));
    await waitFor(() => {
      expect(screen.getByRole('option', { name: 'Time Worked' })).toBeInTheDocument();
    });
    await user.click(screen.getByRole('option', { name: 'Time Worked' }));

    await user.click(screen.getByRole('combobox', { name: /council need basis/i }));
    await waitFor(() => {
      expect(screen.getByRole('option', { name: 'After Assignments' })).toBeInTheDocument();
    });
    await user.click(screen.getByRole('option', { name: 'After Assignments' }));

    await user.clear(screen.getByLabelText(/^Timezone/));
    await user.type(screen.getByLabelText(/^Timezone/), 'America/New_York');

    await user.clear(screen.getByLabelText(/^Display Name/));
    await user.type(screen.getByLabelText(/^Display Name/), 'Renamed Unit');

    await user.click(screen.getByRole('button', { name: /^save settings$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).toMatchObject({
      unitId: 'unit-1',
      expectedVersion: 7,
      unitType: 'Crew',
      splitDefault: 'TIME_WORKED',
      councilNeedBasis: 'AFTER_ASSIGNMENTS',
      timezone: 'America/New_York',
      displayName: 'Renamed Unit',
      idempotencyKey: 'test-idempotency-key',
    });
  });

  test('dismisses the alerts with the alert close button', async () => {
    const user = userEvent.setup();
    renderSection();

    await user.clear(screen.getByLabelText(/^City/));
    await user.click(screen.getByRole('button', { name: /^save settings$/i }));

    await waitFor(() => {
      expect(screen.getByText('City is required')).toBeInTheDocument();
    });

    // The alert's close button clears the form, mutation, and success errors.
    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    await waitFor(() => {
      expect(screen.queryByText('City is required')).not.toBeInTheDocument();
    });
  });

  test('saves with expectedVersion and a fresh idempotency key, then reports success', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(makeUnit(), [updateUnitMock()], onUnitChanged);

    await user.click(screen.getByRole('button', { name: /^save settings$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });

    expect(capturedUpdateInput).toMatchObject({
      unitId: 'unit-1',
      expectedVersion: 7,
      unitType: 'Troop',
      unitNumber: 123,
      city: 'Springfield',
      state: 'IL',
      displayName: 'Springfield Troop 123',
      timezone: 'America/Chicago',
      splitDefault: 'EQUAL',
      councilNeedBasis: 'PHYSICAL_STOCK',
      idempotencyKey: 'test-idempotency-key',
    });

    await waitFor(() => {
      expect(screen.getByText('Unit settings saved')).toBeInTheDocument();
    });
    expect(onUnitChanged).toHaveBeenCalled();
  });

  test('sends a null displayName when the display name is cleared', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [updateUnitMock()]);

    await user.clear(screen.getByLabelText(/^Display Name/));
    await user.click(screen.getByRole('button', { name: /^save settings$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput?.displayName).toBeNull();
  });

  test('surfaces a mutation error, does not report success, and calls onUnitChanged for OCC recovery', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(makeUnit(), [updateUnitErrorMock], onUnitChanged);

    await user.click(screen.getByRole('button', { name: /^save settings$/i }));

    await waitFor(() => {
      expect(screen.getByText('update refused')).toBeInTheDocument();
    });
    expect(screen.queryByText('Unit settings saved')).not.toBeInTheDocument();
    expect(onUnitChanged).toHaveBeenCalledTimes(1);
  });

  test('resyncs the form when the parent refetches a different unit', async () => {
    const unitOne = makeUnit({ displayName: 'First Troop' });
    const { rerender } = renderSection(unitOne);

    await waitFor(() => {
      expect(screen.getByLabelText(/^Display Name/)).toHaveValue('First Troop');
    });

    const unitTwo = makeUnit({ displayName: 'Second Troop', city: 'Shelbyville' });
    rerender(
      <MockedProvider mocks={[]}>
        <UnitSettingsSection unit={unitTwo} onUnitChanged={vi.fn()} />
      </MockedProvider>,
    );

    await waitFor(() => {
      expect(screen.getByLabelText(/^Display Name/)).toHaveValue('Second Troop');
    });
    expect(screen.getByLabelText(/^City/)).toHaveValue('Shelbyville');
  });
});
