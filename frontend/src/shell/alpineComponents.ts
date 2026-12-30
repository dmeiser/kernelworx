import type Alpine from '@alpinejs/csp';

export interface DrawerState {
  open: boolean;
  toggle: () => void;
  close: () => void;
  isHidden: () => boolean;
}

export interface CollapsibleState {
  expanded: boolean;
  toggle: () => void;
}

export interface StockTableState {
  expanded: boolean;
  toggle: () => void;
}

export function createDrawerState(): DrawerState {
  return {
    open: false,
    toggle() {
      this.open = !this.open;
    },
    close() {
      this.open = false;
    },
    isHidden() {
      return !this.open;
    },
  };
}

export function createCollapsibleState(): CollapsibleState {
  return {
    expanded: false,
    toggle() {
      this.expanded = !this.expanded;
    },
  };
}

export function createStockTableState(): StockTableState {
  return {
    expanded: false,
    toggle() {
      this.expanded = !this.expanded;
    },
  };
}

export function registerAlpineComponents(alpine: typeof Alpine): void {
  alpine.data('kwDrawer', () => createDrawerState() as unknown as Record<string, unknown>);
  alpine.data('kwCollapsible', () => createCollapsibleState() as unknown as Record<string, unknown>);
  alpine.data('kwStockTable', () => createStockTableState() as unknown as Record<string, unknown>);
}
