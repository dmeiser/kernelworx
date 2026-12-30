import { describe, expect, it, vi } from 'vitest';
import type Alpine from '@alpinejs/csp';
import {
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
    expect(data).toHaveBeenCalledTimes(3);
    expect(data.mock.calls[0]![0]).toBe('kwDrawer');
    expect(data.mock.calls[1]![0]).toBe('kwCollapsible');
    expect(data.mock.calls[2]![0]).toBe('kwStockTable');
    const drawerFactory = data.mock.calls[0]![1] as () => { open: boolean };
    const collapsibleFactory = data.mock.calls[1]![1] as () => { expanded: boolean };
    const stockFactory = data.mock.calls[2]![1] as () => { expanded: boolean };
    expect(drawerFactory().open).toBe(false);
    expect(collapsibleFactory().expanded).toBe(false);
    expect(stockFactory().expanded).toBe(false);
  });
});
