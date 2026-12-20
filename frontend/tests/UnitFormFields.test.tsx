/**
 * Shared Unit form unit-type vocabulary (§1.6.1).
 *
 * Unit creation and Unit settings both render `UnitFormFields`, so the unit-type
 * options must come from `constants/unitTypes.ts` rather than a hardcoded list
 * that drifts away from the rest of the app.
 */

import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter } from 'react-router-dom';
import { UnitFormFields } from '../src/components/UnitFormFields';
import { UnitSettingsPanel } from '../src/components/UnitSettingsPanel';
import { UnitsPage } from '../src/pages/UnitsPage';
import { UNIT_TYPES } from '../src/constants/unitTypes';
import { emptyUnitForm } from '../src/lib/unitForm';
import { UNIT_PAGE_SIZE } from '../src/lib/units';
import { CREATE_UNIT, MY_UNITS, UPDATE_UNIT } from '../src/lib/graphql';
import { unitFixture } from './helpers/unitFixtures';
import { clearAndType, typeInto } from './helpers/unitUi';

async function openUnitTypeOptions(user: ReturnType<typeof userEvent.setup>) {
  const field = await screen.findByTestId('unit-type');
  await user.click(field.querySelector('.MuiSelect-select') as HTMLElement);
  return screen.findAllByRole('option');
}

const selectableTypes = UNIT_TYPES.filter((option) => option.value !== '');

describe('UnitFormFields unit-type vocabulary', () => {
  it('renders the shared UNIT_TYPES options and selects Ship, Post, and Club', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<UnitFormFields values={emptyUnitForm()} onChange={onChange} />);

    const options = await openUnitTypeOptions(user);
    expect(options.map((option) => option.textContent)).toEqual(selectableTypes.map((option) => option.label));
    expect(options.map((option) => option.getAttribute('data-value'))).toEqual(selectableTypes.map((option) => option.value));

    for (const label of ['Ship', 'Post', 'Club']) {
      expect(screen.getByRole('option', { name: label })).toBeInTheDocument();
    }
    for (const drifted of ['Ships', 'District', 'Other']) {
      expect(screen.queryByRole('option', { name: drifted })).not.toBeInTheDocument();
    }

    await user.click(screen.getByRole('option', { name: 'Ship' }));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ unitType: 'Ship' }));
  });

  it('offers the shared vocabulary in the Unit create dialog and submits Ship', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('crypto', { randomUUID: () => 'work-574-create-key' });
    render(
      <MockedProvider
        mocks={[
          {
            request: { query: MY_UNITS, variables: { page: { limit: UNIT_PAGE_SIZE } } },
            result: {
              data: { myUnits: { __typename: 'UnitConnection', items: [], pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false } } },
            },
          },
          {
            request: {
              query: CREATE_UNIT,
              variables: {
                input: {
                  unitType: 'Ship',
                  unitNumber: 3149,
                  city: 'Springfield',
                  state: 'IL',
                  timezone: 'America/Chicago',
                  splitDefault: 'EQUAL',
                  councilNeedBasis: 'PHYSICAL_STOCK',
                  displayName: null,
                  duplicateConfirmed: false,
                  idempotency: { idempotencyKey: 'work-574-create-key' },
                },
              },
            },
            result: { data: { createUnit: unitFixture({ unitType: 'Ship' }) } },
          },
          {
            request: { query: MY_UNITS, variables: { page: { limit: UNIT_PAGE_SIZE } } },
            result: {
              data: {
                myUnits: {
                  __typename: 'UnitConnection',
                  items: [unitFixture({ unitType: 'Ship' })],
                  pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
                },
              },
            },
          },
        ]}
      >
        <MemoryRouter>
          <UnitsPage />
        </MemoryRouter>
      </MockedProvider>,
    );

    await user.click(await screen.findByTestId('create-unit'));
    const options = await openUnitTypeOptions(user);
    expect(options.map((option) => option.textContent)).toEqual(selectableTypes.map((option) => option.label));
    await user.click(screen.getByRole('option', { name: 'Ship' }));
    await typeInto('unit-number', '3149', user);
    await typeInto('unit-city', 'Springfield', user);
    await typeInto('unit-state', 'IL', user);
    await user.click(screen.getByRole('button', { name: 'Create Unit' }));

    expect(await screen.findByTestId('unit-name-UNIT#pack-3149')).toBeInTheDocument();
  });

  it('offers the shared vocabulary in Unit settings and submits Post', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('crypto', { randomUUID: () => 'work-574-update-key' });
    const unit = unitFixture();
    const onSaved = vi.fn();
    render(
      <MockedProvider
        mocks={[
          {
            request: {
              query: UPDATE_UNIT,
              variables: {
                input: {
                  unitId: unit.unitId,
                  unitType: 'Post',
                  duplicateConfirmed: false,
                  version: { expectedVersion: unit.version },
                  idempotency: { idempotencyKey: 'work-574-update-key' },
                },
              },
            },
            result: { data: { updateUnit: unitFixture({ unitType: 'Post', version: 4 }) } },
          },
        ]}
      >
        <UnitSettingsPanel unit={unit} onSaved={onSaved} />
      </MockedProvider>,
    );

    const options = await openUnitTypeOptions(user);
    expect(options.map((option) => option.textContent)).toEqual(selectableTypes.map((option) => option.label));
    await user.click(screen.getByRole('option', { name: 'Post' }));
    await user.click(screen.getByTestId('save-unit'));

    expect(await screen.findByText('Settings saved.')).toBeInTheDocument();
    expect(onSaved).toHaveBeenCalled();
  });

  it('keeps a stored legacy unit type visible in settings and preserves it on an unrelated save', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('crypto', { randomUUID: () => 'work-574-legacy-key' });
    const unit = unitFixture({ unitType: 'Ships' });
    const onSaved = vi.fn();
    render(
      <MockedProvider
        mocks={[
          {
            request: {
              query: UPDATE_UNIT,
              variables: {
                input: {
                  unitId: unit.unitId,
                  city: 'Shelbyville',
                  duplicateConfirmed: false,
                  version: { expectedVersion: unit.version },
                  idempotency: { idempotencyKey: 'work-574-legacy-key' },
                },
              },
            },
            result: { data: { updateUnit: unitFixture({ unitType: 'Ships', city: 'Shelbyville', version: 4 }) } },
          },
        ]}
      >
        <UnitSettingsPanel unit={unit} onSaved={onSaved} />
      </MockedProvider>,
    );

    expect(screen.getByTestId('unit-type').querySelector('.MuiSelect-select')).toHaveTextContent('Ships');
    const options = await openUnitTypeOptions(user);
    expect(options.map((option) => option.textContent)).toEqual([...selectableTypes.map((option) => option.label), 'Ships']);
    await user.keyboard('{Escape}');

    await clearAndType('unit-city', 'Shelbyville', user);
    await user.click(screen.getByTestId('save-unit'));

    expect(await screen.findByText('Settings saved.')).toBeInTheDocument();
    expect(onSaved).toHaveBeenCalled();
  });
});
