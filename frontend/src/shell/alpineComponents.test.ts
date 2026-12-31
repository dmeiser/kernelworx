import { describe, expect, it, vi } from 'vitest';
import type Alpine from '@alpinejs/csp';
import {
  createBulkSlotGeneratorState,
  createCollapsibleState,
  createDrawerState,
  createStockTableState,
  registerAlpineComponents,
} from './alpineComponents';

describe('shell/alpineComponents', () => {
  it('toggles and closes drawer state', () => {
    const state = createDrawerState();
    expect(state.open).toBe(false);
    expect(state.isHidden()).toBe(true);
    state.toggle();
    expect(state.open).toBe(true);
    expect(state.isHidden()).toBe(false);
    state.close();
    expect(state.open).toBe(false);
  });

  it('toggles collapsible state', () => {
    const state = createCollapsibleState();
    expect(state.expanded).toBe(false);
    state.toggle();
    expect(state.expanded).toBe(true);
    state.toggle();
    expect(state.expanded).toBe(false);
  });

  it('toggles stock table state', () => {
    const state = createStockTableState();
    expect(state.expanded).toBe(false);
    state.toggle();
    expect(state.expanded).toBe(true);
    state.toggle();
    expect(state.expanded).toBe(false);
  });

  it('registers all CSP-safe components with Alpine', () => {
    const data = vi.fn();
    const start = vi.fn();
    registerAlpineComponents({ data, start } as unknown as typeof Alpine);
    expect(data).toHaveBeenCalledTimes(4);
    expect(data.mock.calls[0]![0]).toBe('kwDrawer');
    expect(data.mock.calls[1]![0]).toBe('kwCollapsible');
    expect(data.mock.calls[2]![0]).toBe('kwStockTable');
    expect(data.mock.calls[3]![0]).toBe('kwBulkSlotGenerator');
    const drawerFactory = data.mock.calls[0]![1] as () => { open: boolean };
    const collapsibleFactory = data.mock.calls[1]![1] as () => { expanded: boolean };
    const stockFactory = data.mock.calls[2]![1] as () => { expanded: boolean };
    const bulkFactory = data.mock.calls[3]![1] as () => { capacity: number };
    expect(drawerFactory().open).toBe(false);
    expect(collapsibleFactory().expanded).toBe(false);
    expect(stockFactory().expanded).toBe(false);
    expect(bulkFactory().capacity).toBe(2);
  });

  it('computes bulk slot previews, remainder modes, duplicates, and limits', () => {
    const state = createBulkSlotGeneratorState();
    expect(state.startTime).toBe('09:00');
    expect(state.endTime).toBe('17:00');
    expect(state.capacity).toBe(2);
    expect(state.remainderMode).toBe('SKIP');
    expect(state.effectiveDuration()).toBe(60);
    expect(state.isCustomDuration()).toBe(false);
    expect(state.hasError()).toBe(false);
    expect(state.canSubmit()).toBe(true);
    expect(state.previewCount()).toBe(8);
    expect(state.totalAfterGenerate()).toBe(8);
    expect(state.isOverLimit()).toBe(false);
    expect(state.previewSlots()[0]).toBe('9:00 AM – 10:00 AM (cap 2)');

    // Preset durations and noon boundary labels.
    state.durationPreset = '180';
    state.startTime = '10:00';
    state.endTime = '16:00';
    expect(state.previewSlots()).toEqual(['10:00 AM – 1:00 PM (cap 2)', '1:00 PM – 4:00 PM (cap 2)']);
    state.startTime = '11:00';
    state.endTime = '13:00';
    state.durationPreset = '60';
    expect(state.previewSlots()).toEqual(['11:00 AM – 12:00 PM (cap 2)', '12:00 PM – 1:00 PM (cap 2)']);
    state.startTime = '00:00';
    state.endTime = '01:00';
    expect(state.previewSlots()).toEqual(['12:00 AM – 1:00 AM (cap 2)']);

    // Remainder handling: SKIP drops partial tail, SHORT_FINAL includes it.
    state.startTime = '09:00';
    state.endTime = '10:15';
    state.durationPreset = 'custom';
    state.customMinutes = 40;
    expect(state.isCustomDuration()).toBe(true);
    expect(state.effectiveDuration()).toBe(40);
    expect(state.previewSlots()).toEqual(['9:00 AM – 9:40 AM (cap 2)']);
    state.remainderMode = 'SHORT_FINAL';
    expect(state.previewSlots()).toEqual(['9:00 AM – 9:40 AM (cap 2)', '9:40 AM – 10:15 AM (cap 2)']);

    // Duplicate existing windows are skipped, including exact boundary matches.
    state.existingWindows = ['09:00-09:40', '09:40-10:15'];
    expect(state.previewSlots()).toEqual([]);
    expect(state.previewCount()).toBe(0);
    expect(state.canSubmit()).toBe(false);
    expect(state.errorMessage()).toBe('');

    // Over-limit check: existing + generated > 20.
    state.existingWindows = [];
    state.startTime = '09:00';
    state.endTime = '18:00';
    state.durationPreset = '30';
    state.existingCount = 5;
    expect(state.previewCount()).toBe(18);
    expect(state.totalAfterGenerate()).toBe(23);
    expect(state.isOverLimit()).toBe(true);
    expect(state.hasError()).toBe(true);
    expect(state.errorMessage()).toContain('cannot exceed 20');
    expect(state.canSubmit()).toBe(false);
    state.existingCount = 2;
    expect(state.isOverLimit()).toBe(false);
    expect(state.totalAfterGenerate()).toBe(20);
  });

  it('reports bulk validation errors for window, duration, and capacity bounds', () => {
    const state = createBulkSlotGeneratorState();
    state.startTime = 'bad';
    expect(state.hasError()).toBe(true);
    expect(state.errorMessage()).toBe('Enter valid start and end times.');
    expect(state.previewSlots()).toEqual([]);

    state.startTime = '25:00';
    expect(state.errorMessage()).toBe('Enter valid start and end times.');
    state.startTime = '09:00';
    state.endTime = '10:70';
    expect(state.errorMessage()).toBe('Enter valid start and end times.');
    state.endTime = '09:00';
    expect(state.errorMessage()).toBe('End time must be after start time.');
    state.endTime = '08:00';
    expect(state.errorMessage()).toBe('End time must be after start time.');
    state.endTime = '10:00';

    state.durationPreset = 'custom';
    for (const bad of [0, -5, 4, 1.5, 'abc', 721, Number.NaN]) {
      state.customMinutes = bad;
      expect(state.errorMessage()).toBe('Duration must be a whole number between 5 and 720 minutes.');
      expect(state.effectiveDuration()).toBe(Number(bad));
    }
    state.customMinutes = 5;
    expect(state.errorMessage()).toBe('');
    state.customMinutes = '45';
    expect(state.effectiveDuration()).toBe(45);
    expect(state.errorMessage()).toBe('');

    for (const bad of [0, 101, 1.5, 'x', -2]) {
      state.capacity = bad;
      expect(state.errorMessage()).toBe('Capacity must be a whole number between 1 and 100.');
    }
    state.capacity = '3';
    expect(state.errorMessage()).toBe('');
    expect(state.previewSlots()[0]).toBe('9:00 AM – 9:45 AM (cap 3)');
  });

  it('initializes bulk state from dataset JSON or CSV windows', () => {
    const state = createBulkSlotGeneratorState();
    state.initFromDataset(null);
    expect(state.startTime).toBe('09:00');

    const dialog = document.createElement('div');
    dialog.id = 'kw-generate-slots-dialog';
    dialog.dataset.startTime = '10:00';
    dialog.dataset.endTime = '13:30';
    dialog.dataset.existingCount = '4';
    dialog.dataset.existingWindows = '["10:00-10:30", " 10:30-11:00 ", "", 42]';
    document.body.appendChild(dialog);
    try {
      state.initFromDataset();
      expect(state.startTime).toBe('10:00');
      expect(state.endTime).toBe('13:30');
      expect(state.existingCount).toBe(4);
      expect(state.existingWindows).toEqual(['10:00-10:30', '10:30-11:00']);

      const explicit = document.createElement('div');
      explicit.dataset.existingWindows = ' 11:00-11:30 , ,12:00-12:30 ';
      state.initFromDataset(explicit);
      expect(state.existingWindows).toEqual(['11:00-11:30', '12:00-12:30']);
      expect(state.startTime).toBe('10:00');
      expect(state.endTime).toBe('13:30');
      expect(state.existingCount).toBe(4);

      // Malformed JSON starting with '[' falls back to CSV; non-JSON strings also use CSV.
      explicit.dataset.existingWindows = '["broken"';
      explicit.dataset.existingCount = '-3';
      state.initFromDataset(explicit);
      expect(state.existingWindows).toEqual(['["broken"']);
      expect(state.existingCount).toBe(0);

      explicit.dataset.existingWindows = '11:00-11:30, 12:00-12:30';
      explicit.dataset.existingCount = 'not-a-number';
      state.initFromDataset(explicit);
      expect(state.existingWindows).toEqual(['11:00-11:30', '12:00-12:30']);
      expect(state.existingCount).toBe(0);

      const empty = document.createElement('div');
      state.initFromDataset(empty);
      expect(state.existingWindows).toEqual(['11:00-11:30', '12:00-12:30']);
      expect(state.existingCount).toBe(0);

      state.existingCount = 'bad';
      expect(state.totalAfterGenerate()).toBe(state.previewCount());
    } finally {
      dialog.remove();
    }
  });
});
