import type Alpine from '@alpinejs/csp';
import { pad2 } from '../lib/timezone';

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

export type BulkDurationPreset = '30' | '60' | '90' | '120' | '180' | 'custom';
export type BulkRemainderMode = 'SKIP' | 'SHORT_FINAL';

export interface BulkSlotGeneratorState {
  startTime: string;
  endTime: string;
  durationPreset: BulkDurationPreset;
  customMinutes: number | string;
  capacity: number | string;
  remainderMode: BulkRemainderMode;
  existingCount: number | string;
  existingWindows: string[];
  initFromDataset: (el?: HTMLElement | null) => void;
  effectiveDuration: () => number;
  isCustomDuration: () => boolean;
  previewSlots: () => string[];
  previewCount: () => number;
  totalAfterGenerate: () => number;
  isOverLimit: () => boolean;
  hasError: () => boolean;
  errorMessage: () => string;
  canSubmit: () => boolean;
}

interface SlotRange {
  start: number;
  end: number;
}

const MAX_BULK_TOTAL_SLOTS = 20;

function parseClockMinutes(value: string): number | null {
  const match = /^(\d{2}):(\d{2})$/.exec(value);
  if (!match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours > 23 || minutes > 59) return null;
  return hours * 60 + minutes;
}

function windowError(startTime: string, endTime: string): string {
  const start = parseClockMinutes(startTime);
  const end = parseClockMinutes(endTime);
  if (start === null || end === null) return 'Enter valid start and end times.';
  if (end <= start) return 'End time must be after start time.';
  return '';
}

function effectiveDurationValue(state: BulkSlotGeneratorState): number {
  return state.durationPreset === 'custom' ? Number(state.customMinutes) : Number(state.durationPreset);
}

function durationError(state: BulkSlotGeneratorState): string {
  const duration = effectiveDurationValue(state);
  return Number.isInteger(duration) && duration >= 1 && duration <= 720
    ? ''
    : 'Duration must be a whole number between 1 and 720 minutes.';
}

function capacityError(capacity: number | string): string {
  const cap = Number(capacity);
  return Number.isInteger(cap) && cap >= 1 && cap <= 100 ? '' : 'Capacity must be a whole number between 1 and 100.';
}

function bulkFieldError(state: BulkSlotGeneratorState): string {
  return (
    windowError(state.startTime, state.endTime) ||
    durationError(state) ||
    capacityError(state.capacity)
  );
}

function computeSlotRanges(start: number, end: number, duration: number, remainderMode: string): SlotRange[] {
  const ranges: SlotRange[] = [];
  let cursor = start;
  while (cursor < end) {
    const slotEnd = Math.min(cursor + duration, end);
    if (slotEnd - cursor < duration && remainderMode === 'SKIP') break;
    ranges.push({ start: cursor, end: slotEnd });
    cursor = slotEnd;
  }
  return ranges;
}

function formatClockLabel(minutes: number): string {
  const hour24 = Math.floor(minutes / 60);
  const suffix = hour24 >= 12 ? 'PM' : 'AM';
  const hour12 = hour24 % 12 === 0 ? 12 : hour24 % 12;
  return `${hour12}:${pad2(minutes % 60)} ${suffix}`;
}

function rangeKey(range: SlotRange): string {
  const startHour = Math.floor(range.start / 60);
  const endHour = Math.floor(range.end / 60);
  return `${pad2(startHour)}:${pad2(range.start % 60)}-${pad2(endHour)}:${pad2(range.end % 60)}`;
}

function collectFreshRanges(state: BulkSlotGeneratorState): SlotRange[] {
  if (bulkFieldError(state)) return [];
  const start = Number(parseClockMinutes(state.startTime));
  const end = Number(parseClockMinutes(state.endTime));
  const existing = new Set(state.existingWindows);
  const ranges = computeSlotRanges(start, end, effectiveDurationValue(state), state.remainderMode);
  return ranges.filter((range) => !existing.has(rangeKey(range)));
}

function parseWindowsJson(raw: string): string[] | null {
  if (!raw.trim().startsWith('[')) return null;
  try {
    const list = JSON.parse(raw) as unknown[];
    return list.filter((item): item is string => typeof item === 'string');
  } catch {
    return null;
  }
}

function parseExistingWindows(raw: string): string[] {
  const list = parseWindowsJson(raw) ?? raw.split(',');
  return list.map((item) => item.trim()).filter((item) => item.length > 0);
}

function toCount(raw: string | undefined): number {
  const value = Number(raw);
  return Number.isInteger(value) && value >= 0 ? value : 0;
}

function applyTimeDataset(state: BulkSlotGeneratorState, dataset: DOMStringMap): void {
  if (dataset.startTime !== undefined) state.startTime = dataset.startTime;
  if (dataset.endTime !== undefined) state.endTime = dataset.endTime;
}

function applyExistingDataset(state: BulkSlotGeneratorState, dataset: DOMStringMap): void {
  if (dataset.existingCount !== undefined) state.existingCount = toCount(dataset.existingCount);
  if (dataset.existingWindows !== undefined) state.existingWindows = parseExistingWindows(dataset.existingWindows);
}

function defaultBulkDialog(): HTMLElement | null {
  return document.getElementById('kw-generate-slots-dialog');
}

export function createBulkSlotGeneratorState(): BulkSlotGeneratorState {
  return {
    startTime: '09:00',
    endTime: '17:00',
    durationPreset: '60',
    customMinutes: 60,
    capacity: 2,
    remainderMode: 'SKIP',
    existingCount: 0,
    existingWindows: [],
    initFromDataset(el?: HTMLElement | null) {
      const target = el ?? defaultBulkDialog();
      if (!target) return;
      applyTimeDataset(this, target.dataset);
      applyExistingDataset(this, target.dataset);
    },
    effectiveDuration() {
      return effectiveDurationValue(this);
    },
    isCustomDuration() {
      return this.durationPreset === 'custom';
    },
    previewSlots() {
      return collectFreshRanges(this).map(
        (range) => `${formatClockLabel(range.start)} – ${formatClockLabel(range.end)} (cap ${Number(this.capacity)})`,
      );
    },
    previewCount() {
      return collectFreshRanges(this).length;
    },
    totalAfterGenerate() {
      return toCount(String(this.existingCount)) + this.previewCount();
    },
    isOverLimit() {
      return this.totalAfterGenerate() > MAX_BULK_TOTAL_SLOTS;
    },
    hasError() {
      return this.errorMessage().length > 0;
    },
    errorMessage() {
      const fieldError = bulkFieldError(this);
      if (fieldError) return fieldError;
      return this.isOverLimit() ? 'Total slots after generating cannot exceed 20.' : '';
    },
    canSubmit() {
      return !this.hasError() && this.previewCount() > 0;
    },
  };
}

export function registerAlpineComponents(alpine: typeof Alpine): void {
  alpine.data('kwDrawer', () => createDrawerState() as unknown as Record<string, unknown>);
  alpine.data('kwCollapsible', () => createCollapsibleState() as unknown as Record<string, unknown>);
  alpine.data('kwStockTable', () => createStockTableState() as unknown as Record<string, unknown>);
  alpine.data('kwBulkSlotGenerator', () => createBulkSlotGeneratorState() as unknown as Record<string, unknown>);
}
