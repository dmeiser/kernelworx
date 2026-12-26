
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { GraphQLError } from 'graphql';
import {
  MAX_ALLOCATION_QUANTITY,
  MAX_LOCATION_NAME_LENGTH,
  MAX_SLOT_CAPACITY,
  MAX_SLOT_LABEL_LENGTH,
  MAX_WORK_LINES_PER_BATCH,
  SHOW_AND_SELL_PAGE_SIZE,
  acceptsAllocationEdits,
  acceptsEventEdits,
  acceptsSignups,
  acceptsSlotEdits,
  acceptsWorkConfirmation,
  allocationPlan,
  changedWorkLines,
  collidingCommitments,
  describeShowAndSellFailure,
  durationBySlot,
  durationLabel,
  formatInstant,
  hasAllocationChanges,
  intervalLabel,
  intervalsOverlap,
  isCancellable,
  isSignupConflictError,
  isSlotAvailable,
  minutesBetween,
  minutesUntil,
  openAllocationsByProduct,
  openPlaces,
  overageWarnings,
  parseAddress,
  parseCancellationReason,
  parseCapacity,
  parseInterval,
  parseLocationName,
  parseSlotInterval,
  parseSlotLabel,
  parseWorkMinutes,
  productQuantityOf,
  readSignupCalendarData,
  reportWriteFailure,
  signupForSlot,
  showAndSellStatusLabel,
  splitMethodLabel,
  slotAvailabilityLabel,
  slotIntervalOf,
  slotNameOf,
  sortBy,
  sortSlots,
  statusChipColor,
  trimmedOrNull,
  warningSentence,
  withIdempotency,
  workDraftsOf,
  workRowKey,
  zoneOffsetMinutes,
  zonedWallClockToUtc,
  utcToZonedWallClock,
  type AllocationTarget,
} from '../src/lib/showSell';

const ZONE = 'America/Denver';

const wall = (day: string, time: string) => `${day}T${time}`;

const BROWSER_ZONES = ['UTC', 'America/Denver', 'Asia/Kolkata', 'Pacific/Kiritimati'];

function withBrowserZone<T>(zone: string, run: () => T): T {
  const previous = process.env.TZ;
  process.env.TZ = zone;
  try {
    return run();
  } finally {
    if (previous === undefined) delete process.env.TZ;
    else process.env.TZ = previous;
  }
}

describe('Show & Sell state gates', () => {
  it('names every state in words an operator already uses', () => {
    expect(SHOW_AND_SELL_PAGE_SIZE).toBe(100);
    expect(acceptsSignups('SCHEDULED')).toBe(true);
    expect(acceptsSignups('ACTIVE')).toBe(false);
    expect(acceptsSlotEdits('SCHEDULED')).toBe(true);
    expect(acceptsSlotEdits('CANCELLED')).toBe(false);
    expect(isCancellable('SCHEDULED')).toBe(true);
    expect(isCancellable('ACTIVE')).toBe(false);
    expect(acceptsWorkConfirmation('ENDED')).toBe(true);
    expect(acceptsWorkConfirmation('REOPENED')).toBe(true);
    expect(acceptsWorkConfirmation('FINALIZED')).toBe(false);
    expect(acceptsAllocationEdits('REOPENED')).toBe(true);
    expect(acceptsAllocationEdits('FINALIZED')).toBe(false);
    expect(acceptsEventEdits('CANCELLED')).toBe(false);
  });
});

describe('zoned wall clock', () => {
  it('reads a wall-clock time in the Unit zone, not the browser zone', () => {
    const instant = zonedWallClockToUtc(wall('2026-03-14', '09:00'), ZONE);
    expect(instant?.toISOString()).toBe('2026-03-14T15:00:00.000Z');
  });

  it('follows the zone across a daylight-saving change', () => {
    expect(zonedWallClockToUtc(wall('2026-03-07', '09:00'), ZONE)?.toISOString()).toBe('2026-03-07T16:00:00.000Z');
    expect(zonedWallClockToUtc(wall('2026-03-09', '09:00'), ZONE)?.toISOString()).toBe('2026-03-09T15:00:00.000Z');
    expect(zoneOffsetMinutes(new Date('2026-03-07T16:00:00Z'), ZONE)).toBe(-420);
    expect(zoneOffsetMinutes(new Date('2026-03-09T15:00:00Z'), ZONE)).toBe(-360);
  });

  it('refuses text that is not a date and a time', () => {
    expect(zonedWallClockToUtc('', ZONE)).toBeNull();
    expect(zonedWallClockToUtc('March 14', ZONE)).toBeNull();
    expect(zonedWallClockToUtc('2026-13-45T09:00', ZONE)).toBeNull();
    expect(zonedWallClockToUtc('2026-13-45T09:00', ZONE)).toBeNull();
  });

  it('round-trips an instant back into the box the admin reads', () => {
    expect(utcToZonedWallClock('2026-03-14T15:00:00.000Z', ZONE)).toBe('2026-03-14T09:00');
    expect(utcToZonedWallClock('not a time', ZONE)).toBe('');
  });

  it('reads a zone the browser cannot name as plain UTC, never as the laptop’s zone', () => {
    expect(utcToZonedWallClock('2026-03-14T15:00:00.000Z', 'Mars/Olympus_Mons')).toBe('2026-03-14T15:00');
    expect(formatInstant('2026-03-14T15:00:00.000Z', 'Mars/Olympus_Mons')).toContain('UTC');
    for (const browser of BROWSER_ZONES) {
      withBrowserZone(browser, () => {
        expect(zonedWallClockToUtc('2026-03-14T09:00', 'Mars/Olympus_Mons')?.toISOString()).toBe('2026-03-14T09:00:00.000Z');
        expect(utcToZonedWallClock('2026-03-14T09:00:00.000Z', 'Mars/Olympus_Mons')).toBe('2026-03-14T09:00');
      });
    }
  });
});

describe('interval parsing', () => {
  it('turns the two boxes into the UTC instants the write carries', () => {
    const parsed = parseInterval(wall('2026-03-14', '09:00'), wall('2026-03-14', '12:30'), ZONE);
    expect(parsed.error).toBeNull();
    expect(parsed.startAt).toBe('2026-03-14T15:00:00.000Z');
    expect(parsed.endAt).toBe('2026-03-14T18:30:00.000Z');
  });

  it('refuses a missing or unparseable box', () => {
    const missing = parseInterval('', '', ZONE);
    expect(missing.error).toContain('Enter a start and an end');
    expect(parseInterval('March 14', 'March 15', ZONE).error).toContain('Enter a start and an end');
  });

  it('refuses an end that is not after the start', () => {
    const same = parseInterval(wall('2026-03-14', '09:00'), wall('2026-03-14', '09:00'), ZONE);
    expect(same.error).toBe('The end must be after the start.');
    const backwards = parseInterval(wall('2026-03-14', '12:00'), wall('2026-03-14', '09:00'), ZONE);
    expect(backwards.error).toBe('The end must be after the start.');
  });

  it('accepts an instant the server already stored, so an unedited row can be saved', () => {
    const parsed = parseInterval('2026-03-14T15:00:00.000Z', '2026-03-14T18:30:00.000Z', ZONE);
    expect(parsed.error).toBeNull();
  });
});

describe('durations and instants', () => {
  it('counts minutes between two instants', () => {
    expect(minutesBetween('2026-03-14T15:00:00.000Z', '2026-03-14T16:30:00.000Z')).toBe(90);
  });

  it('says a duration in words without inventing an hour', () => {
    expect(durationLabel(75)).toBe('1 hour 15 minutes');
    expect(durationLabel(90)).toBe('1 hour 30 minutes');
    expect(durationLabel(120)).toBe('2 hours');
    expect(durationLabel(180)).toBe('3 hours');
    expect(durationLabel(45)).toBe('45 minutes');
    expect(durationLabel(0)).toBe('0 minutes');
    expect(durationLabel(-5)).toBe('0 minutes');
  });

  it('renders an instant in the Unit zone and names the zone in the interval', () => {
    expect(formatInstant('2026-03-14T15:00:00.000Z', ZONE)).toContain('9:00 AM');
    expect(intervalLabel('2026-03-14T15:00:00.000Z', '2026-03-14T18:30:00.000Z', ZONE)).toContain('3 hours 30 minutes');
  });

  it('counts down only to an event that has not started', () => {
    const future = new Date(Date.now() + 90 * 60_000).toISOString();
    expect(minutesUntil(future)).toBeGreaterThan(80);
    expect(minutesUntil(new Date(Date.now() - 60_000).toISOString())).toBeNull();
  });
});

describe('field validators', () => {
  it('requires a short location name', () => {
    expect(parseLocationName('')).toContain('Name where the event is');
    expect(parseLocationName('   ')).toContain('Name where the event is');
    expect(parseLocationName('Library on Main')).toBeNull();
    expect(parseLocationName('x'.repeat(MAX_LOCATION_NAME_LENGTH + 1))).toContain('characters');
  });

  it('bounds an optional address', () => {
    expect(parseAddress('')).toBeNull();
    expect(parseAddress('200 Main St')).toBeNull();
    expect(parseAddress('x'.repeat(501))).toContain('characters');
  });

  it('requires a cancellation reason and bounds it', () => {
    expect(parseCancellationReason('')).toContain('reason');
    expect(parseCancellationReason('Store closed')).toBeNull();
    expect(parseCancellationReason('x'.repeat(501))).toContain('characters');
  });

  it('bounds a slot label and leaves it optional', () => {
    expect(parseSlotLabel('')).toBeNull();
    expect(parseSlotLabel('First Sales')).toBeNull();
    expect(parseSlotLabel('x'.repeat(MAX_SLOT_LABEL_LENGTH + 1))).toContain('characters');
  });

  it('holds a slot between 1 and 100 Scouts', () => {
    expect(parseCapacity('').error).toContain('how many Scouts');
    expect(parseCapacity('0').error).toContain('between 1 and 100');
    expect(parseCapacity(`${MAX_SLOT_CAPACITY + 1}`).error).toContain('between 1 and 100');
    expect(parseCapacity('two').error).toContain('whole number');
    expect(parseCapacity('1.5').error).toContain('whole number');
    expect(parseCapacity('1')).toEqual({ value: 1, error: null });
    expect(parseCapacity('100')).toEqual({ value: 100, error: null });
  });

  it('trims an optional field into the value a write carries', () => {
    expect(trimmedOrNull('  ')).toBeNull();
    expect(trimmedOrNull('  200 Main St  ')).toBe('200 Main St');
  });
});

describe('slot entry', () => {
  const event = { startAt: '2026-03-21T15:00:00.000Z', endAt: '2026-03-21T18:30:00.000Z' };

  it('accepts a slot of any length inside the event', () => {
    const draft = { label: 'First Sales', startAt: wall('2026-03-21', '09:00'), endAt: wall('2026-03-21', '10:30'), capacity: '1' };
    const parsed = parseSlotInterval(draft, event, ZONE);
    expect(parsed.error).toBeNull();
    expect(parsed.capacity).toBe(1);
    expect(minutesBetween(parsed.startAt as string, parsed.endAt as string)).toBe(90);
  });

  it('refuses a slot that reaches outside the event window', () => {
    const early = parseSlotInterval(
      { label: '', startAt: wall('2026-03-21', '08:00'), endAt: wall('2026-03-21', '10:00'), capacity: '1' },
      event,
      ZONE,
    );
    expect(early.error).toContain('fit inside the event');
    const late = parseSlotInterval(
      { label: '', startAt: wall('2026-03-21', '11:00'), endAt: wall('2026-03-21', '13:00'), capacity: '1' },
      event,
      ZONE,
    );
    expect(late.error).toContain('fit inside the event');
  });

  it('reports the first field that is wrong, in the order the form reads', () => {
    const bad = parseSlotInterval(
      { label: 'x'.repeat(MAX_SLOT_LABEL_LENGTH + 1), startAt: wall('2026-03-21', '09:00'), endAt: wall('2026-03-21', '10:00'), capacity: '1' },
      event,
      ZONE,
    );
    expect(bad.error).toContain('under 100 characters');
    const capacity = parseSlotInterval(
      { label: '', startAt: wall('2026-03-21', '09:00'), endAt: wall('2026-03-21', '10:00'), capacity: '0' },
      event,
      ZONE,
    );
    expect(capacity.error).toContain('between 1 and 100');
  });

  it('seeds a new slot with the event window, in the zone the board shows', () => {
    const seeded = slotIntervalOf(event, ZONE);
    expect(seeded.startAt).toBe('2026-03-21T09:00');
    expect(seeded.endAt).toBe('2026-03-21T12:30');
  });

  it('orders slots soonest first and names one by its label or its id', () => {
    const first = { slotId: 'SLOT#b', startAt: '2026-03-21T16:00:00.000Z', label: 'Midday' };
    const second = { slotId: 'SLOT#a', startAt: '2026-03-21T15:00:00.000Z', label: null };
    expect(sortSlots([first, second] as never).map((slot) => slot.slotId)).toEqual(['SLOT#a', 'SLOT#b']);
    expect(slotNameOf([first, second] as never, 'SLOT#a')).toBe('SLOT#a');
    expect(slotNameOf([first, second] as never, 'SLOT#b')).toBe('Midday');
    expect(sortBy([3, 1, 2], (value) => String(value))).toEqual([1, 2, 3]);
  });

  it('bounds work minutes by the slot the row belongs to, not the event', () => {
    const eventWithSlots = {
      slots: [
        { slotId: 'SLOT#first', startAt: '2026-03-21T15:00:00.000Z', endAt: '2026-03-21T16:30:00.000Z' },
        { slotId: 'SLOT#midday', startAt: '2026-03-21T16:30:00.000Z', endAt: '2026-03-21T18:30:00.000Z' },
      ],
    };
    const durationOf = durationBySlot(eventWithSlots);
    expect(durationOf('SLOT#first')).toBe(90);
    expect(durationOf('SLOT#midday')).toBe(120);
    expect(durationOf('SLOT#gone')).toBe(0);
    expect(parseWorkMinutes('75', 90)).toEqual({ value: 75, error: null });
    expect(parseWorkMinutes('115', 120)).toEqual({ value: 115, error: null });
    expect(parseWorkMinutes('115', 90).error).toContain('1 hour 30 minutes long');
  });

  it('treats zero as un-confirming rather than deleting', () => {
    expect(parseWorkMinutes('0', 90)).toEqual({ value: 0, error: null });
    expect(parseWorkMinutes('', 90).error).toContain('or 0 to leave the work unconfirmed');
    expect(parseWorkMinutes('-5', 90).error).toContain('whole number');
    expect(parseWorkMinutes('1.5', 90).error).toContain('whole number');
  });
});

describe('write shape', () => {
  it('keeps one idempotency token per unchanged body and mints a new one when it changes', () => {
    let sequence = 0;
    vi.stubGlobal('crypto', { randomUUID: () => `key-${++sequence}` });
    const body = { showAndSellId: 'SSE#1', capacity: 1 };
    const intent = withIdempotency(body, {
      keyFor: (input) => JSON.stringify(input) === JSON.stringify(body) ? 'key-a' : 'key-b',
      reset: () => {},
    });
    expect(intent.idempotency.idempotencyKey).toBe('key-a');
    expect(withIdempotency(body, { keyFor: () => 'key-c', reset: () => {} }).idempotency.idempotencyKey).toBe('key-c');
    vi.unstubAllGlobals();
  });

  it('reloads after a version conflict and still names the refusal', () => {
    const reload = vi.fn(async () => undefined);
    const conflict = new GraphQLError('version', {
      extensions: { errorCode: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
    });
    return reportWriteFailure(conflict, 'fallback', reload).then((message) => {
      expect(reload).toHaveBeenCalled();
      expect(message).toContain('has already moved');
    });
  });

  it('does not reload for a refusal that is not a version conflict', async () => {
    const reload = vi.fn(async () => undefined);
    const forbidden = new GraphQLError('no', { extensions: { errorCode: 'FORBIDDEN' } });
    const message = await reportWriteFailure(forbidden, 'fallback', reload);
    expect(reload).not.toHaveBeenCalled();
    expect(message).toContain('Only a Unit Admin');
  });
});

const allocation = (productId: string, allocatedQty: number, overrides: Record<string, unknown> = {}) => ({
  __typename: 'ShowAndSellAllocation',
  unitCampaignId: 'UNITCAMP#fall',
  productId,
  showAndSellId: 'SSE#1',
  startAt: '2026-03-21T15:00:00.000Z',
  endAt: '2026-03-21T18:30:00.000Z',
  status: 'OPEN',
  allocatedQty,
  soldQty: 0,
  releasedQty: 0,
  remainingQty: allocatedQty,
  version: 1,
  createdAt: '2026-03-01T15:00:00.000Z',
  updatedAt: '2026-03-01T15:00:00.000Z',
  ...overrides,
});

describe('allocation editor arithmetic', () => {
  const held = openAllocationsByProduct([
    allocation('PROD#caramel', 4),
    allocation('PROD#butter', 2, { status: 'RELEASED', remainingQty: 0 }),
  ] as never);

  it('keeps only the allocations that still reserve stock', () => {
    expect([...held.keys()]).toEqual(['PROD#caramel']);
    expect(openAllocationsByProduct([] as never).size).toBe(0);
  });

  it('sends an unchanged blank as nothing and a cleared field as target zero', () => {
    expect(allocationPlan(held, new Map([['PROD#caramel', '']])).targets).toEqual([]);
    const released = allocationPlan(held, new Map([['PROD#caramel', '0']]));
    expect(released.error).toBeNull();
    expect(released.targets).toEqual<AllocationTarget[]>([{ productId: 'PROD#caramel', quantity: 0 }]);
  });

  it('leaves a product the admin did not touch out of the write', () => {
    expect(allocationPlan(held, new Map([['PROD#caramel', '4']])).targets).toEqual([]);
    expect(hasAllocationChanges(held, new Map([['PROD#caramel', '4']]))).toBe(false);
    expect(hasAllocationChanges(held, new Map([['PROD#caramel', '5']]))).toBe(true);
  });

  it('refuses the whole batch when one box is not a quantity the API takes', () => {
    for (const text of ['four', '-1', '1.5', '12abc']) {
      const refused = allocationPlan(held, new Map([['PROD#caramel', text]]));
      expect(refused.targets).toEqual([]);
      expect(refused.error).toBe(
        "Enter a whole number of units for every product, or leave a product's box empty. Product PROD#caramel is not a quantity.",
      );
    }
    const mixed = allocationPlan(held, new Map([['PROD#caramel', '7'], ['PROD#butter', '12abc']]));
    expect(mixed.targets).toEqual([]);
    expect(mixed.error).toBe(
      "Enter a whole number of units for every product, or leave a product's box empty. Product PROD#butter is not a quantity.",
    );
    expect(allocationPlan(held, new Map([['legacy-7', 'x']])).error).toBe(
      "Enter a whole number of units for every product, or leave a product's box empty. legacy-7 is not a quantity.",
    );
    expect(hasAllocationChanges(held, new Map([['PROD#butter', '12abc']]))).toBe(true);
  });

  it('refuses a quantity above the bound the server enforces, per box', () => {
    const oversized = allocationPlan(held, new Map([['PROD#caramel', '1000001']]));
    expect(oversized.targets).toEqual([]);
    expect(oversized.error).toContain(`${MAX_ALLOCATION_QUANTITY}`);
    expect(oversized.error).toContain('1000001');
    const legal = allocationPlan(held, new Map([['PROD#caramel', `${MAX_ALLOCATION_QUANTITY}`]]));
    expect(legal.error).toBeNull();
    expect(legal.targets).toEqual([{ productId: 'PROD#caramel', quantity: MAX_ALLOCATION_QUANTITY }]);
  });

  it('sums what the campaign still has committed, which is remainingQty not allocatedQty', () => {
    const totals = productQuantityOf([
      allocation('PROD#caramel', 10, { soldQty: 6, remainingQty: 4 }),
      allocation('PROD#caramel', 3, { showAndSellId: 'SSE#2' }),
      allocation('PROD#caramel', 5, { showAndSellId: 'SSE#3', status: 'RELEASED', remainingQty: 0 }),
    ] as never);
    expect(totals.get('PROD#caramel')).toBe(7);
    expect(totals.get('PROD#gone')).toBeUndefined();
  });

  it('reads the server warnings and says them in one sentence each', () => {
    const warnings = overageWarnings([
      {
        __typename: 'AllocationWarning',
        code: 'ASSIGNMENT_OVERAGE',
        productId: 'PROD#caramel',
        currentStockQty: 4,
        assignedQty: 6,
        overageQty: 2,
        message: 'assigned more than the campaign holds',
      },
    ]);
    expect(warnings).toHaveLength(1);
    expect(warningSentence(warnings[0])).toBe('assigned more than the campaign holds');
    const silent = overageWarnings([{ ...warnings[0], message: '' }]);
    expect(warningSentence(silent[0])).toContain('6 assigned against 4 in stock');
    expect(warningSentence(silent[0])).toContain('2 more than the campaign holds');
    expect(overageWarnings(undefined)).toEqual([]);
    expect(overageWarnings(null)).toEqual([]);
  });

  it('puts the biggest overage first, which is the one to fix first', () => {
    const shape = {
      __typename: 'AllocationWarning' as const,
      code: 'ASSIGNMENT_OVERAGE',
      productId: 'PROD#caramel',
      currentStockQty: 4,
      assignedQty: 6,
      message: '',
    };
    const small = { ...shape, overageQty: 1 };
    const big = { ...shape, overageQty: 7 };
    expect(overageWarnings([small, big]).map((warning) => warning.overageQty)).toEqual([7, 1]);
  });
});

describe('slot availability', () => {
  const slot = { slotId: 'SLOT#first', startAt: '2026-03-21T15:00:00.000Z', endAt: '2026-03-21T16:30:00.000Z', capacity: 1, openCapacity: 0 };

  it('uses the server capacity rather than a browser subtraction', () => {
    expect(openPlaces(slot)).toBe(0);
    expect(openPlaces({ ...slot, openCapacity: 3 })).toBe(3);
    expect(openPlaces({ ...slot, openCapacity: undefined as unknown as number })).toBe(0);
  });

  it('says why a place is not on offer', () => {
    expect(slotAvailabilityLabel(slot, 'SCHEDULED')).toBe('This slot is full');
    expect(slotAvailabilityLabel({ ...slot, openCapacity: 2 }, 'SCHEDULED')).toBe('2 spots left');
    expect(slotAvailabilityLabel({ ...slot, openCapacity: 1 }, 'SCHEDULED')).toBe('1 spot left');
    expect(slotAvailabilityLabel({ ...slot, openCapacity: 5 }, 'ENDED')).toBe('This event is no longer accepting signups');
    expect(
      slotAvailabilityLabel({ ...slot, openCapacity: 5 }, 'SCHEDULED', { status: 'ACTIVE' } as never),
    ).toBe('You are signed up for this slot');
    expect(
      slotAvailabilityLabel({ ...slot, openCapacity: 5 }, 'SCHEDULED', { status: 'CANCELLED' } as never),
    ).toBe('Signup cancelled');
  });

  it('finds the signup this Scout holds for a slot', () => {
    const signups = [{ slotId: 'SLOT#a' }, { slotId: 'SLOT#first' }] as never;
    expect(signupForSlot(signups, 'SLOT#first')?.slotId).toBe('SLOT#first');
    expect(signupForSlot(signups, 'SLOT#missing')).toBeUndefined();
  });

  it('treats two intervals as overlapping only where they truly do (SLOT-04)', () => {
    const firstSales = { startAt: '2026-03-21T15:00:00.000Z', endAt: '2026-03-21T16:30:00.000Z' };
    const midday = { startAt: '2026-03-21T16:30:00.000Z', endAt: '2026-03-21T18:30:00.000Z' };
    const fullBooth = { startAt: '2026-03-21T15:00:00.000Z', endAt: '2026-03-21T18:00:00.000Z' };
    expect(intervalsOverlap(firstSales, midday)).toBe(false);
    expect(intervalsOverlap(fullBooth, firstSales)).toBe(true);
    expect(intervalsOverlap(fullBooth, midday)).toBe(true);
    expect(collidingCommitments(fullBooth, [firstSales, midday])).toHaveLength(2);
    expect(collidingCommitments(firstSales, [midday])).toHaveLength(0);
  });
});

describe('work rows', () => {
  const durationOf = (slotId: string) => (slotId === 'SLOT#first' ? 90 : 120);
  const key = (slotId: string, profileId: string) => workRowKey(slotId, profileId);

  it('keys a row by the pair the write is addressed by', () => {
    expect(key('SLOT#first', 'PROFILE#avery')).toBe('SLOT#first#PROFILE#avery');
  });

  const pair = (slotId: string, profileId: string) => ({ slotId, profileId, actualMinutes: 0 });

  it('keys a row by the pair the write is addressed by, and reads that pair whole', () => {
    expect(key('SLOT#first', 'PROFILE#avery')).toBe('SLOT#first#PROFILE#avery');
    const typed = new Map([[key('SLOT#first', 'PROFILE#avery'), '75']]);
    expect(workDraftsOf([pair('SLOT#first', 'PROFILE#avery')], typed)).toEqual([
      { slotId: 'SLOT#first', profileId: 'PROFILE#avery', raw: '75' },
    ]);
    expect(workDraftsOf([pair('SLOT#first', 'PROFILE#avery')], new Map())).toEqual([
      { slotId: 'SLOT#first', profileId: 'PROFILE#avery', raw: '' },
    ]);
  });

  it('sends the two rows SS-SM-06 step 9 enters, and nothing else', () => {
    const rows = [pair('SLOT#first', 'PROFILE#avery'), pair('SLOT#midday', 'PROFILE#avery'), pair('SLOT#first', 'PROFILE#blake')];
    const typed = new Map([
      [key('SLOT#first', 'PROFILE#avery'), '75'],
      [key('SLOT#midday', 'PROFILE#avery'), '115'],
      [key('SLOT#first', 'PROFILE#blake'), ''],
    ]);
    const collected = changedWorkLines(workDraftsOf(rows, typed), [], durationOf);
    expect(collected.error).toBeNull();
    expect(collected.lines).toEqual([
      { slotId: 'SLOT#first', profileId: 'PROFILE#avery', actualMinutes: 75 },
      { slotId: 'SLOT#midday', profileId: 'PROFILE#avery', actualMinutes: 115 },
    ]);
    expect(collected.lines.reduce((total, line) => total + line.actualMinutes, 0)).toBe(190);
  });

  it('refuses the whole batch rather than dropping the bad row', () => {
    const typed = new Map([[key('SLOT#first', 'PROFILE#avery'), '115']]);
    const collected = changedWorkLines(workDraftsOf([pair('SLOT#first', 'PROFILE#avery')], typed), [], durationOf);
    expect(collected.lines).toEqual([]);
    expect(collected.error).toContain('1 hour 30 minutes long');
  });

  it('leaves out a row whose minutes did not move', () => {
    const existing = [{ slotId: 'SLOT#first', profileId: 'PROFILE#avery', actualMinutes: 75 }];
    const typed = new Map([[key('SLOT#first', 'PROFILE#avery'), '75']]);
    expect(changedWorkLines(workDraftsOf([pair('SLOT#first', 'PROFILE#avery')], typed), existing, durationOf).lines).toEqual([]);
  });

  it('keeps zero as a row, because un-confirming is a write', () => {
    const existing = [{ slotId: 'SLOT#first', profileId: 'PROFILE#avery', actualMinutes: 75 }];
    const typed = new Map([[key('SLOT#first', 'PROFILE#avery'), '0']]);
    expect(changedWorkLines(workDraftsOf([pair('SLOT#first', 'PROFILE#avery')], typed), existing, durationOf).lines).toEqual([
      { slotId: 'SLOT#first', profileId: 'PROFILE#avery', actualMinutes: 0 },
    ]);
  });

  it('refuses a plan bigger than one batch may carry', () => {
    const rows = Array.from({ length: MAX_WORK_LINES_PER_BATCH + 1 }, (_, index) =>
      pair('SLOT#first', `PROFILE#${index}`),
    );
    const typed = new Map(rows.map((row) => [key(row.slotId, row.profileId), '10']));
    const collected = changedWorkLines(workDraftsOf(rows, typed), [], durationOf);
    expect(collected.error).toContain(`at most ${MAX_WORK_LINES_PER_BATCH}`);
  });
});

describe('failure copy', () => {
  it('names each Show & Sell refusal, preserves domain CONFLICT/INVALID_INPUT messages, and falls back to the transport sentence', () => {
    const coded = (errorCode: string, message = 'server said', details?: Record<string, unknown>) =>
      new GraphQLError(message, { extensions: { errorCode, ...(details ? { details } : {}) } });
    expect(describeShowAndSellFailure(coded('CONFLICT', 'server said', { subcode: 'VERSION_MISMATCH' }), 'fallback')).toContain(
      'already moved',
    );
    expect(describeShowAndSellFailure(coded('CONFLICT', 'Slot is now full.'), 'fallback')).toBe('Slot is now full.');
    expect(describeShowAndSellFailure(coded('CONFLICT', ''), 'fallback')).toContain('already moved');
    expect(describeShowAndSellFailure(coded('CONFLICT', 'DynamoDB ConditionalCheckFailedException'), 'fallback')).toContain(
      'already moved',
    );
    expect(describeShowAndSellFailure(coded('RESOURCE_BUSY'), 'fallback')).toContain('nothing was changed');
    expect(describeShowAndSellFailure(coded('FORBIDDEN'), 'fallback')).toContain('Unit Admin');
    expect(describeShowAndSellFailure(coded('NOT_FOUND'), 'fallback')).toContain('not one you can reach');
    expect(describeShowAndSellFailure(coded('INVALID_INPUT', 'An event holds at most 20 slots.'), 'fallback')).toBe(
      'An event holds at most 20 slots.',
    );
    expect(describeShowAndSellFailure(coded('INVALID_INPUT', ''), 'fallback')).toContain('refused what was entered');
    expect(describeShowAndSellFailure(coded('SOMETHING_NEW'), 'fallback')).toBe('server said');
    expect(describeShowAndSellFailure(new Error('plain'), 'fallback')).toBe('plain');
    expect(
      describeShowAndSellFailure(
        {
          message: 'Response not successful',
          errors: [{ message: 'nested graphql message', extensions: { errorCode: 'SOMETHING_NEW' } }],
        },
        'fallback',
      ),
    ).toBe('nested graphql message');
    expect(describeShowAndSellFailure(undefined, 'fallback')).toBe('fallback');
  });

  it('names an oversized write instead of stale-version copy', () => {
    const oversized = {
      message: 'too large',
      extensions: { code: 'CONFLICT', details: { subcode: 'OPERATION_TOO_LARGE' } },
    };
    const copy = describeShowAndSellFailure(oversized, 'fallback');
    expect(copy).toContain('too large for a single write');
    expect(copy).not.toContain('already moved');
  });

  it('recognizes the cross-event commitment collision as distinct from a version conflict', () => {
    const overlap = new GraphQLError('This slot overlaps a place this Scout already holds', {
      extensions: { errorCode: 'CONFLICT' },
    });
    expect(isSignupConflictError(overlap)).toBe(true);
    const apolloOverlap = {
      errors: [{ message: 'This slot overlaps a place this Scout already holds', extensions: { errorCode: 'CONFLICT' } }],
    };
    expect(isSignupConflictError(apolloOverlap)).toBe(true);
    const apolloDiffWrapper = {
      message: 'Response not successful',
      errors: [{ message: 'This slot overlaps a place this Scout already holds', extensions: { errorCode: 'CONFLICT' } }],
    };
    expect(isSignupConflictError(apolloDiffWrapper)).toBe(true);
    const stale = new GraphQLError('expectedVersion 4 does not match 7', { extensions: { errorCode: 'CONFLICT' } });
    expect(isSignupConflictError(stale)).toBe(false);
    expect(isSignupConflictError(undefined)).toBe(false);
  });
});

describe('statusChipColor', () => {
  it('maps Show & Sell statuses to chip colors', () => {
    expect(statusChipColor('CANCELLED')).toBe('default');
    expect(statusChipColor('ACTIVE')).toBe('success');
    expect(statusChipColor('SCHEDULED')).toBe('info');
    expect(statusChipColor('ENDED')).toBe('info');
    expect(statusChipColor('FINALIZED')).toBe('info');
    expect(statusChipColor('REOPENED')).toBe('info');
  });
});

describe('readSignupCalendarData', () => {
  it('returns calendar data when present and uses the caller fallback message when absent', async () => {
    const payload = { showAndSellId: 'SHOW#1', slotId: 'SLOT#1' };
    const presentClient = {
      query: vi.fn().mockResolvedValue({ data: { showAndSellSignupCalendarData: payload } }),
    };

    const result = await readSignupCalendarData(presentClient as never, {
      showAndSellId: 'SHOW#1',
      slotId: 'SLOT#1',
      profileId: 'PROFILE#1',
    });
    expect(result).toEqual(payload);
    expect(presentClient.query).toHaveBeenCalledWith(
      expect.objectContaining({
        variables: { showAndSellId: 'SHOW#1', slotId: 'SLOT#1', profileId: 'PROFILE#1' },
        fetchPolicy: 'network-only',
      }),
    );

    const emptyClient = {
      query: vi.fn().mockResolvedValue({ data: { showAndSellSignupCalendarData: null } }),
    };
    await expect(
      readSignupCalendarData(
        emptyClient as never,
        { showAndSellId: 'SHOW#1', slotId: 'SLOT#1', profileId: 'PROFILE#1' },
        'The server answered no calendar data for this shift.',
      ),
    ).rejects.toThrow('The server answered no calendar data for this shift.');
    await expect(
      readSignupCalendarData(emptyClient as never, {
        showAndSellId: 'SHOW#1',
        slotId: 'SLOT#1',
        profileId: 'PROFILE#1',
      }),
    ).rejects.toThrow('The server answered no calendar data for this signup.');
  });

  it('throws the GraphQL error returned by client.query', async () => {
    const error = new GraphQLError('denied', { extensions: { errorCode: 'FORBIDDEN' } });
    const failingClient = {
      query: vi.fn().mockResolvedValue({ data: undefined, error }),
    };

    await expect(
      readSignupCalendarData(failingClient as never, {
        showAndSellId: 'SHOW#1',
        slotId: 'SLOT#1',
        profileId: 'PROFILE#1',
      }),
    ).rejects.toBe(error);
  });
});

describe('the SS-SM-06 fixture shape', () => {
  it('holds the three slots of different length the scenario is built from', () => {
    const slots = [
      { slotId: 'SLOT#first', label: 'First Sales', startAt: '2026-03-28T15:00:00.000Z', endAt: '2026-03-28T16:30:00.000Z', capacity: 1 },
      { slotId: 'SLOT#midday', label: 'Midday', startAt: '2026-03-28T16:30:00.000Z', endAt: '2026-03-28T18:30:00.000Z', capacity: 1 },
      { slotId: 'SLOT#booth', label: 'Full Booth', startAt: '2026-03-28T15:00:00.000Z', endAt: '2026-03-28T18:00:00.000Z', capacity: 1 },
    ];
    expect(slots.map((slot) => minutesBetween(slot.startAt, slot.endAt))).toEqual([90, 120, 180]);
    expect(collidingCommitments(slots[0], [slots[1]])).toHaveLength(0);
    expect(collidingCommitments(slots[2], [slots[0], slots[1]])).toHaveLength(2);
  });
});

describe('degenerate answers', () => {
  it('labels a status or split method the client has never seen, instead of blanking it', () => {
    expect(showAndSellStatusLabel('SCHEDULED')).toBe('Scheduled');
    expect(showAndSellStatusLabel('NOT_IN_THE_CLIENT_ENUM' as never)).toBe('NOT_IN_THE_CLIENT_ENUM');
    expect(splitMethodLabel('EQUAL')).toBe('Split equally');
    expect(splitMethodLabel('NOT_IN_THE_CLIENT_ENUM' as never)).toBe('NOT_IN_THE_CLIENT_ENUM');
  });

  it('reads a wall clock that carries seconds, and refuses an instant that is not a real date', () => {
    expect(zonedWallClockToUtc('2026-03-14T09:00:30', ZONE)?.toISOString()).toBe('2026-03-14T15:00:30.000Z');
    expect(parseInterval('2026-13-45T00:00:00Z', '2026-03-14T18:30:00Z', ZONE).error).toContain('Enter a start and an end');
    expect(minutesUntil('not a time')).toBeNull();
  });

  it('refuses a wall clock the Unit zone does not contain, from any browser zone', () => {
    for (const browser of BROWSER_ZONES) {
      withBrowserZone(browser, () => {
        expect(zonedWallClockToUtc('2026-03-08T02:30', ZONE)).toBeNull();
        expect(parseInterval('2026-03-08T02:30', '2026-03-08T04:30', ZONE).error).toContain('does not exist in that zone');
        expect(zonedWallClockToUtc('2026-02-30T09:00', ZONE)).toBeNull();
        expect(zonedWallClockToUtc('2026-03-14T09:00', ZONE)?.toISOString()).toBe('2026-03-14T15:00:00.000Z');
        expect(zonedWallClockToUtc('2026-11-14T09:00', ZONE)?.toISOString()).toBe('2026-11-14T16:00:00.000Z');
        expect(utcToZonedWallClock('2026-03-14T15:00:00.000Z', ZONE)).toBe('2026-03-14T09:00');
      });
    }
  });

  it('settles the hour the autumn change-back repeats, and keeps the round trip honest', () => {
    const autumn = zonedWallClockToUtc('2026-11-01T01:30', ZONE);
    expect(autumn).not.toBeNull();
    expect([-420, -360]).toContain(zoneOffsetMinutes(autumn as Date, ZONE));
    const again = zonedWallClockToUtc('2026-11-01T01:30:00', ZONE);
    expect(again?.toISOString()).toBe(autumn?.toISOString());
    expect(utcToZonedWallClock((autumn as Date).toISOString(), ZONE)).toBe('2026-11-01T01:30');
  });

  it('refuses a slot whose two boxes are not dates at all', () => {
    const event = { startAt: '2026-03-21T15:00:00.000Z', endAt: '2026-03-21T18:30:00.000Z' };
    const parsed = parseSlotInterval({ label: 'First Sales', startAt: 'March 21', endAt: 'later', capacity: '4' }, event, ZONE);
    expect(parsed.error).toContain('Enter a start and an end');
  });

  it('treats a product the event does not hold as holding nothing', () => {
    const plan = allocationPlan(new Map(), new Map([['PROD#caramel', '3']]));
    expect(plan.error).toBeNull();
    expect(plan.targets).toEqual([{ productId: 'PROD#caramel', quantity: 3 } satisfies AllocationTarget]);
  });

  it('offers a place only while the event takes places and the slot has room', () => {
    const slot = { slotId: 'SLOT#first', startAt: '2026-03-21T15:00:00.000Z', endAt: '2026-03-21T16:30:00.000Z', capacity: 2, openCapacity: 2 };
    expect(isSlotAvailable(slot, 'SCHEDULED')).toBe(true);
    expect(isSlotAvailable({ ...slot, openCapacity: 0 }, 'SCHEDULED')).toBe(false);
    expect(isSlotAvailable(slot, 'ACTIVE')).toBe(false);
  });

  it('only calls a refusal a signup conflict when the code and the sentence both say so', () => {
    const overlap = new GraphQLError('This Scout already holds a place in an overlapping slot', {
      extensions: { errorCode: 'CONFLICT' },
    });
    expect(isSignupConflictError(overlap)).toBe(true);
    expect(isSignupConflictError({ message: undefined, extensions: { errorCode: 'CONFLICT' } })).toBe(false);
    expect(isSignupConflictError(new GraphQLError('The row already moved', { extensions: { errorCode: 'CONFLICT' } }))).toBe(false);
    expect(isSignupConflictError(undefined)).toBe(false);
  });

  it('caches Intl.DateTimeFormat instances by timeZone and style without caching invalid zones', () => {
    const OriginalDateTimeFormat = Intl.DateTimeFormat;
    const spy = vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(function (locales, options) {
      return new OriginalDateTimeFormat(locales, options);
    } as typeof Intl.DateTimeFormat);
    try {
      const displayZone = 'America/Anchorage';
      const otherZone = 'Pacific/Honolulu';
      const instant = '2026-03-14T15:00:00.000Z';

      expect(formatInstant(instant, displayZone)).toContain('7:00 AM');
      expect(formatInstant(instant, displayZone)).toContain('7:00 AM');
      expect(formatInstant(instant, displayZone)).toContain('7:00 AM');
      expect(spy).toHaveBeenCalledTimes(1);

      expect(utcToZonedWallClock(instant, displayZone)).toBe('2026-03-14T07:00');
      expect(utcToZonedWallClock(instant, displayZone)).toBe('2026-03-14T07:00');
      expect(zoneOffsetMinutes(new Date(instant), displayZone)).toBe(-480);
      expect(spy).toHaveBeenCalledTimes(2);

      expect(formatInstant(instant, otherZone)).toContain('5:00 AM');
      expect(formatInstant(instant, otherZone)).toContain('5:00 AM');
      expect(spy).toHaveBeenCalledTimes(3);

      expect(formatInstant(instant, 'Mars/Olympus_Mons')).toContain('UTC');
      expect(utcToZonedWallClock(instant, 'Mars/Olympus_Mons')).toBe('2026-03-14T15:00');
      const callsAfterInvalid = spy.mock.calls.length;
      expect(formatInstant(instant, displayZone)).toContain('7:00 AM');
      expect(spy).toHaveBeenCalledTimes(callsAfterInvalid);
    } finally {
      spy.mockRestore();
    }
  });
});

beforeEach(() => {
  document.body.innerHTML = '';
});

afterEach(() => {
  vi.useRealTimers();
});
