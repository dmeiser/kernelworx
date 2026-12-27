/**
 * Tests for CreateUnitDialog (Show & Sell, slice 2).
 *
 * Covers the closed/open states, the form's pre-filled timezone default, the
 * identity/location validation messages, the CREATE_UNIT submit (with the
 * idempotency key minted by lib/idempotency, mocked to a fixed value), the
 * duplicateMetadataWarning alert, and the mutation-error alert.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { CreateUnitDialog } from '../../../src/components/units/CreateUnitDialog';
import { CREATE_UNIT } from '../../../src/lib/unitGraphql';

// Controllable idempotency key so tests can assert reuse and rotation.
const mockCreateIdempotencyKey = vi.fn(() => 'test-idempotency-key');
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => mockCreateIdempotencyKey(),
}));

/** The timezone the dialog pre-fills: the browser's zone or America/Denver. */
const expectedDefaultTimezone =
  Intl.DateTimeFormat().resolvedOptions().timeZone || 'America/Denver';

/** A full unit-fragment record for the createUnit mutation result. */
const makeCreatedUnit = (duplicateMetadataWarning = false) => ({
  __typename: 'Unit',
  unitId: 'new-unit',
  unitType: 'Troop',
  unitNumber: 123,
  city: 'Springfield',
  state: 'IL',
  displayName: null,
  timezone: expectedDefaultTimezone,
  splitDefault: 'EQUAL',
  councilNeedBasis: 'PHYSICAL_STOCK',
  adminCount: 1,
  activeInviteCount: 0,
  version: 1,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  duplicateMetadataWarning,
  grants: [],
  invites: [],
  paymentMethods: [],
  campaigns: [],
});

/** The CREATE_UNIT mock; captures the submitted input for assertions. */
let capturedCreateInput: Record<string, unknown> | undefined;

const createUnitMock = (duplicateMetadataWarning = false): MockedResponse => ({
  request: {
    query: CREATE_UNIT,
    variables: (vars: any) => {
      capturedCreateInput = vars.input;
      return true;
    },
  },
  result: { data: { createUnit: makeCreatedUnit(duplicateMetadataWarning) } },
});

const createUnitErrorMock: MockedResponse = {
  request: {
    query: CREATE_UNIT,
    // The mutation always carries an input; a predicate matches any variables.
    variables: () => true,
  },
  error: new Error('create failed'),
};

interface RenderDialogOptions {
  open?: boolean;
  mocks?: MockedResponse[];
}

function renderDialog(options: RenderDialogOptions = {}) {
  const onClose = vi.fn();
  const onCreated = vi.fn();
  const result = render(
    <MockedProvider mocks={options.mocks ?? []}>
      <CreateUnitDialog
        open={options.open ?? true}
        onClose={onClose}
        onCreated={onCreated}
      />
    </MockedProvider>,
  );
  return { onClose, onCreated, rerender: result.rerender };
}

/** Fills the required identity/location fields with valid values. */
const fillValidUnitFields = async (user: ReturnType<typeof userEvent.setup>) => {
  const typeSelect = screen.getByRole('combobox', { name: /unit type/i });
  await user.click(typeSelect);
  await waitFor(() => {
    expect(screen.getByRole('option', { name: 'Troop' })).toBeInTheDocument();
  });
  await user.click(screen.getByRole('option', { name: 'Troop' }));

  await user.type(screen.getByLabelText(/^Unit Number/), '123');
  await user.type(screen.getByLabelText(/^City/), 'Springfield');
  await user.type(screen.getByRole('combobox', { name: /^State/i }), 'IL');
};

describe('CreateUnitDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedCreateInput = undefined;
  });

  test('renders nothing while closed', () => {
    renderDialog({ open: false });
    expect(screen.queryByText('Create Unit')).not.toBeInTheDocument();
  });

  test('renders the form fields and pre-fills the browser timezone', () => {
    renderDialog();

    // The DialogTitle is an h2; the submit Button shares the text, so query
    // the title by role to avoid the multiple-match error.
    expect(screen.getByRole('heading', { name: 'Create Unit' })).toBeInTheDocument();
    expect(screen.getByLabelText(/^Unit Number/)).toBeInTheDocument();
    expect(screen.getByLabelText(/^City/)).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^State/i })).toBeInTheDocument();
    expect(screen.getByLabelText(/^Display Name/)).toBeInTheDocument();
    expect(screen.getByLabelText(/^Timezone/)).toHaveValue(expectedDefaultTimezone);
    // The selects default to Equal split / Physical Stock council need; assert
    // via the closed combobox's displayed text (the options are unmounted).
    expect(screen.getByRole('combobox', { name: /default split method/i })).toHaveTextContent('Equal');
    expect(screen.getByRole('combobox', { name: /council need basis/i })).toHaveTextContent('Physical Stock');
  });

  test('resets the form when the dialog reopens', async () => {
    const user = userEvent.setup();
    const { rerender } = renderDialog();

    await user.type(screen.getByLabelText(/^City/), 'Springfield');

    rerender(
      <MockedProvider mocks={[]}>
        <CreateUnitDialog open={false} onClose={vi.fn()} onCreated={vi.fn()} />
      </MockedProvider>,
    );
    rerender(
      <MockedProvider mocks={[]}>
        <CreateUnitDialog open={true} onClose={vi.fn()} onCreated={vi.fn()} />
      </MockedProvider>,
    );

    await waitFor(() => {
      expect(screen.getByLabelText(/^City/)).toHaveValue('');
    });
  });

  test('rejects an empty form with the unit-type error', async () => {
    const user = userEvent.setup();
    renderDialog();

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(screen.getByText('Unit type is required')).toBeInTheDocument();
    });
    expect(capturedCreateInput).toBeUndefined();
  });

  test('rejects a non-positive or non-integer unit number', async () => {
    const user = userEvent.setup();
    renderDialog();

    const typeSelect = screen.getByRole('combobox', { name: /unit type/i });
    await user.click(typeSelect);
    await waitFor(() => {
      expect(screen.getByRole('option', { name: 'Troop' })).toBeInTheDocument();
    });
    await user.click(screen.getByRole('option', { name: 'Troop' }));

    await user.type(screen.getByLabelText(/^Unit Number/), '0');
    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(screen.getByText('Unit number must be a positive whole number')).toBeInTheDocument();
    });
    expect(capturedCreateInput).toBeUndefined();
  });

  test('rejects a missing city', async () => {
    const user = userEvent.setup();
    renderDialog();

    await fillValidUnitFields(user);
    await user.clear(screen.getByLabelText(/^City/));

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(screen.getByText('City is required')).toBeInTheDocument();
    });
  });

  test('rejects a state that is not two uppercase letters', async () => {
    const user = userEvent.setup();
    renderDialog();

    await fillValidUnitFields(user);
    await user.clear(screen.getByRole('combobox', { name: /^State/i }));
    await user.type(screen.getByRole('combobox', { name: /^State/i }), 'il');

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(
        screen.getByText('State must be two uppercase letters, for example CO'),
      ).toBeInTheDocument();
    });
  });

  test('submits CREATE_UNIT with a fresh idempotency key and closes on success', async () => {
    const user = userEvent.setup();
    const { onClose, onCreated } = renderDialog({ mocks: [createUnitMock()] });

    await fillValidUnitFields(user);
    await user.type(screen.getByLabelText(/^Display Name/), 'Springfield Troop 123');

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(capturedCreateInput).toBeDefined();
    });

    expect(capturedCreateInput).toMatchObject({
      unitType: 'Troop',
      unitNumber: 123,
      city: 'Springfield',
      state: 'IL',
      displayName: 'Springfield Troop 123',
      timezone: expectedDefaultTimezone,
      splitDefault: 'EQUAL',
      councilNeedBasis: 'PHYSICAL_STOCK',
      idempotencyKey: 'test-idempotency-key',
    });

    await waitFor(() => {
      expect(onCreated).toHaveBeenCalled();
    });
    expect(onClose).toHaveBeenCalled();
  });

  test('omits an empty display name from the submitted input', async () => {
    const user = userEvent.setup();
    renderDialog({ mocks: [createUnitMock()] });

    await fillValidUnitFields(user);

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(capturedCreateInput).toBeDefined();
    });

    expect(capturedCreateInput?.displayName).toBeUndefined();
  });

  test('submits the edited timezone, split method, and council need basis', async () => {
    const user = userEvent.setup();
    renderDialog({ mocks: [createUnitMock()] });

    await fillValidUnitFields(user);

    await user.clear(screen.getByLabelText(/^Timezone/));
    await user.type(screen.getByLabelText(/^Timezone/), 'America/New_York');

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

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(capturedCreateInput).toBeDefined();
    });
    expect(capturedCreateInput).toMatchObject({
      timezone: 'America/New_York',
      splitDefault: 'TIME_WORKED',
      councilNeedBasis: 'AFTER_ASSIGNMENTS',
    });
  });

  test('dismisses the validation alert with the alert close button', async () => {
    const user = userEvent.setup();
    renderDialog();

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(screen.getByText('Unit type is required')).toBeInTheDocument();
    });

    // The alert's close button clears the form and mutation errors.
    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    await waitFor(() => {
      expect(screen.queryByText('Unit type is required')).not.toBeInTheDocument();
    });
  });

  test('blocks Escape and backdrop close while create mutation is in flight', async () => {
    const user = userEvent.setup();
    const delayedMock: MockedResponse = {
      request: {
        query: CREATE_UNIT,
        variables: () => true,
      },
      error: new Error('slow fail'),
      delay: 1000,
    };
    const { onClose } = renderDialog({ mocks: [delayedMock] });

    await fillValidUnitFields(user);
    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(screen.getByRole('progressbar')).toBeInTheDocument();
    });

    await user.keyboard('{Escape}');
    expect(onClose).not.toHaveBeenCalled();

    const backdrop = document.querySelector('.MuiBackdrop-root');
    if (backdrop) {
      await user.click(backdrop);
    }
    expect(onClose).not.toHaveBeenCalled();

    await waitFor(() => {
      expect(screen.getByText('slow fail')).toBeInTheDocument();
    });
    expect(onClose).not.toHaveBeenCalled();
  });

  test('reuses the idempotency key on retry and rotates it when an input changes', async () => {
    const user = userEvent.setup();
    const capturedKeys: string[] = [];
    let keyCounter = 0;
    mockCreateIdempotencyKey.mockImplementation(() => `key-${++keyCounter}`);

    const captureErrorMock: MockedResponse = {
      request: {
        query: CREATE_UNIT,
        variables: (vars: { input: { idempotencyKey: string } }) => {
          capturedKeys.push(vars.input.idempotencyKey);
          return true;
        },
      },
      error: new Error('network error'),
    };
    const captureSuccessMock: MockedResponse = {
      request: {
        query: CREATE_UNIT,
        variables: (vars: { input: { idempotencyKey: string } }) => {
          capturedKeys.push(vars.input.idempotencyKey);
          return true;
        },
      },
      result: { data: { createUnit: makeCreatedUnit(false) } },
    };

    renderDialog({ mocks: [captureErrorMock, { ...captureErrorMock }, captureSuccessMock] });
    await fillValidUnitFields(user);

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));
    await waitFor(() => expect(screen.getByText('network error')).toBeInTheDocument());

    // Retrying with unchanged inputs reuses the same key.
    await user.click(screen.getByRole('button', { name: /^create unit$/i }));
    await waitFor(() => expect(capturedKeys).toHaveLength(2));
    expect(capturedKeys[0]).toBe('key-1');
    expect(capturedKeys[1]).toBe('key-1');
    await waitFor(() => expect(screen.getByLabelText(/^Display Name/)).toBeEnabled());

    // Editing a field rotates to a fresh key.
    await user.type(screen.getByLabelText(/^Display Name/), 'Edited');
    await user.click(screen.getByRole('button', { name: /^create unit$/i }));
    await waitFor(() => expect(capturedKeys).toHaveLength(3));
    expect(capturedKeys[2]).toBe('key-2');
    mockCreateIdempotencyKey.mockImplementation(() => 'test-idempotency-key');
  });

  test('calls onCreated, disables re-submit, and shows only Close on duplicate-metadata warning', async () => {
    const user = userEvent.setup();
    const { onClose, onCreated } = renderDialog({ mocks: [createUnitMock(true)] });

    await fillValidUnitFields(user);
    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/another Unit already shares the same type, number, city, and state/i),
      ).toBeInTheDocument();
    });

    expect(onCreated).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /^create unit$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^cancel$/i })).not.toBeInTheDocument();
    expect(screen.getByLabelText(/^City/)).toBeDisabled();

    await user.click(screen.getByRole('button', { name: /^close$/i }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  test('surfaces a mutation error and keeps the dialog open', async () => {
    const user = userEvent.setup();
    const { onClose, onCreated } = renderDialog({ mocks: [createUnitErrorMock] });

    await fillValidUnitFields(user);

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));

    await waitFor(() => {
      expect(screen.getByText('create failed')).toBeInTheDocument();
    });

    expect(onCreated).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });

  test('Cancel closes the dialog without creating', async () => {
    const user = userEvent.setup();
    const { onClose, onCreated } = renderDialog();

    await user.click(screen.getByRole('button', { name: /^cancel$/i }));

    expect(onClose).toHaveBeenCalled();
    expect(onCreated).not.toHaveBeenCalled();
  });
});
