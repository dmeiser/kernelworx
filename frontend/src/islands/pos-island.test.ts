/* cspell:ignore describedby finalizable finalization finalized tabpanel */
vi.mock('htmx.org', () => ({
  default: { ajax: vi.fn().mockResolvedValue(undefined), config: {} },
}));

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import htmx from 'htmx.org';
import * as bridge from '../shell/htmxBridge';
import {
  computeSplitPreview,
  type EditSaleDetail,
  type FinalizationFormConfig,
  KwFinalizationForm,
  KwSalesDesk,
  parseDollarsToCents,
  registerPosIslands,
  type SalesDeskConfig,
  WriteIntent,
} from './pos-island';

function salesConfig(overrides: Partial<SalesDeskConfig> = {}): SalesDeskConfig {
  return {
    showAndSellId: 'EVENT#ev-1',
    status: 'ACTIVE',
    startAt: '2026-07-15T15:00:00Z',
    endAt: '2026-07-15T19:00:00Z',
    timezone: 'America/Denver',
    weOweEnabled: true,
    eventVersion: 3,
    products: [
      { productId: 'p-choc', productName: 'Chocolate Drizzle', priceCents: 2500, remainingQty: 2 },
      { productId: 'p-butter', productName: 'Butter Popcorn', priceCents: 2000 },
    ],
    paymentMethods: [
      { displayName: 'Cash' },
      { displayName: 'Venmo', qrCodeUrl: 'https://example.com/venmo.png', isActive: true },
      { displayName: 'UnsafePay', qrCodeUrl: 'javascript:alert(1)', isActive: true },
      { displayName: 'InactivePay', isActive: false },
    ],
    ...overrides,
  };
}

function finalizationConfig(overrides: Partial<FinalizationFormConfig> = {}): FinalizationFormConfig {
  return {
    showAndSellId: 'EVENT#ev-1',
    status: 'ENDED',
    eventVersion: 5,
    splitMethod: 'EQUAL',
    wholePoolCents: 10000,
    calculatedExpectedCashCents: 2500,
    returnProducts: [
      { productId: 'p-choc', productName: 'Chocolate Drizzle', allocatedQty: 2, soldImmediateQty: 2 },
      {
        productId: 'p-butter',
        productName: 'Butter Popcorn',
        allocatedQty: 3,
        soldImmediateQty: 1,
        expectedReturnQty: 2,
      },
      {
        productId: 'p-caramel',
        productName: 'Caramel Corn',
        allocatedQty: 4,
        soldImmediateQty: 2,
        actualReturnQty: 1,
      },
    ],
    eligibleScouts: [
      { profileId: 'avery', displayName: 'Avery', actualMinutes: 60 },
      { profileId: 'blake', displayName: 'Blake', actualMinutes: 60 },
      { profileId: 'charlie', displayName: 'Charlie', actualMinutes: 60 },
      { profileId: 'zero', displayName: 'Zero Min', actualMinutes: 0 },
    ],
    roundingDraftByProfileId: {},
    isReopen: false,
    ...overrides,
  };
}

function mountSalesDesk(config: SalesDeskConfig, viaAttribute = false): KwSalesDesk {
  const el = document.createElement('kw-sales-desk') as KwSalesDesk;
  if (viaAttribute) {
    el.setAttribute('data-config', JSON.stringify(config));
  } else {
    const script = document.createElement('script');
    script.type = 'application/json';
    script.setAttribute('data-kw-sales-desk-config', '');
    script.textContent = JSON.stringify(config);
    el.appendChild(script);
  }
  document.body.appendChild(el);
  return el;
}

function mountFinalization(config: FinalizationFormConfig, viaAttribute = false): KwFinalizationForm {
  const el = document.createElement('kw-finalization-form') as KwFinalizationForm;
  if (viaAttribute) {
    el.setAttribute('data-config', JSON.stringify(config));
  } else {
    const script = document.createElement('script');
    script.type = 'application/json';
    script.setAttribute('data-kw-finalization-config', '');
    script.textContent = JSON.stringify(config);
    el.appendChild(script);
  }
  document.body.appendChild(el);
  return el;
}

function setInput(el: HTMLInputElement | HTMLTextAreaElement, value: string): void {
  el.value = value;
  el.dispatchEvent(new Event('input', { bubbles: true }));
}

describe('islands/pos-island', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    registerPosIslands();
  });

  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  it('registers custom elements idempotently and handles pure money/split helpers', () => {
    registerPosIslands();
    expect(customElements.get('kw-sales-desk')).toBe(KwSalesDesk);
    expect(customElements.get('kw-finalization-form')).toBe(KwFinalizationForm);

    const intent = new WriteIntent();
    const first = intent.keyFor({ a: 1 });
    expect(intent.keyFor({ a: 1 })).toBe(first);
    const second = intent.keyFor({ a: 2 });
    expect(second).not.toBe(first);
    intent.reset();
    expect(intent.keyFor({ a: 2 })).not.toBe(second);

    expect(parseDollarsToCents('', false)).toBe(0);
    expect(parseDollarsToCents('42', false)).toBe(4200);
    expect(parseDollarsToCents('$12.5', false)).toBe(1250);
    expect(parseDollarsToCents('34.00', false)).toBe(3400);
    expect(parseDollarsToCents('-0.00', true)).toBe(0);
    expect(parseDollarsToCents('-5.25', true)).toBe(-525);
    expect(parseDollarsToCents('-5.25', false)).toBeNull();
    expect(parseDollarsToCents('abc', true)).toBeNull();
    expect(parseDollarsToCents('12.345', true)).toBeNull();

    const equal = computeSplitPreview(10000, 'EQUAL', [
      { profileId: 'a', displayName: 'A', actualMinutes: 60 },
      { profileId: 'b', displayName: 'B', actualMinutes: 60 },
      { profileId: 'c', displayName: 'C', actualMinutes: 60 },
    ]);
    expect(equal.baseSharesByProfileId).toEqual({ a: 3333, b: 3333, c: 3333 });
    expect(equal.unassignedCents).toBe(1);

    const timeWorked = computeSplitPreview(6000, 'TIME_WORKED', [
      { profileId: 'avery', displayName: 'Avery', actualMinutes: 180 },
      { profileId: 'blake', displayName: 'Blake', actualMinutes: 60 },
      { profileId: 'charlie', displayName: 'Charlie', actualMinutes: 60 },
      { profileId: 'devon', displayName: 'Devon', actualMinutes: 60 },
    ]);
    expect(timeWorked.baseSharesByProfileId).toEqual({ avery: 3000, blake: 1000, charlie: 1000, devon: 1000 });
    expect(timeWorked.unassignedCents).toBe(0);

    expect(computeSplitPreview(500, 'EQUAL', [{ profileId: 'z', displayName: 'Z', actualMinutes: 0 }])).toEqual({
      eligible: [],
      baseSharesByProfileId: {},
      unassignedCents: 500,
    });
  });

  it('handles missing/invalid config and non-recordable status on kw-sales-desk', () => {
    const missing = document.createElement('kw-sales-desk');
    document.body.appendChild(missing);
    expect(missing.querySelector('[role="alert"]')?.textContent).toContain('Unable to load sales desk');

    const invalid = document.createElement('kw-sales-desk');
    invalid.setAttribute('data-config', '{bad');
    document.body.appendChild(invalid);
    expect(invalid.querySelector('[role="alert"]')?.textContent).toContain('Unable to load sales desk');

    const locked = mountSalesDesk(
      salesConfig({
        status: 'SCHEDULED',
        weOweEnabled: false,
        timezone: 'Bad Zone!',
        startAt: 'invalid',
        endAt: 'invalid',
      }),
      true,
    );
    expect(locked.textContent).toContain('Sales cannot be recorded while event is SCHEDULED.');
    expect(locked.querySelector('input[data-qty-kind="we-owe"]')).toBeNull();
    expect(locked.querySelector<HTMLButtonElement>('button[type="submit"]')?.disabled).toBe(true);
    locked.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(locked.querySelector('[data-sales-desk-error] [role="alert"]')).toBeNull();
  });

  it('validates quantities, Other help text, QR toggle, and We Owe buyerName on kw-sales-desk', () => {
    const desk = mountSalesDesk(salesConfig());
    const form = desk.querySelector('form')!;
    const submit = () => form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    expect(desk.textContent).toContain('Remaining: 2');
    const options = Array.from(desk.querySelectorAll<HTMLOptionElement>('select[name="paymentMethod"] option')).map(
      (o) => o.value,
    );
    expect(options).toEqual(['Cash', 'Check', 'Other', 'Venmo', 'UnsafePay']);

    submit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('at least one product quantity');

    const chocImm = desk.querySelector<HTMLInputElement>('input[data-product-id="p-choc"][data-qty-kind="immediate"]')!;
    const chocWeOwe = desk.querySelector<HTMLInputElement>('input[data-product-id="p-choc"][data-qty-kind="we-owe"]')!;
    setInput(chocImm, 'abc');
    setInput(chocImm, '1');
    setInput(chocWeOwe, '2');
    expect(desk.querySelector('[data-line-subtotal="p-choc"]')!.textContent).toBe('$75.00');
    expect(desk.querySelector('[data-sales-desk-total]')!.textContent).toBe('$75.00');
    expect(desk.querySelector<HTMLInputElement>('input[name="buyerName"]')!.required).toBe(true);

    const paymentSelect = desk.querySelector<HTMLSelectElement>('select[name="paymentMethod"]')!;
    paymentSelect.value = 'UnsafePay';
    paymentSelect.dispatchEvent(new Event('change'));
    const qrBtn = desk.querySelector<HTMLButtonElement>('[data-toggle-qr]')!;
    expect(qrBtn.hidden).toBe(true);

    paymentSelect.value = 'Venmo';
    paymentSelect.dispatchEvent(new Event('change'));
    expect(qrBtn.hidden).toBe(false);
    qrBtn.click();
    const qrImg = desk.querySelector<HTMLImageElement>('img.kw-sales-desk__qr')!;
    expect(qrImg.referrerPolicy).toBe('no-referrer');
    expect(qrImg.getAttribute('src')).toBe('https://example.com/venmo.png');
    qrBtn.click();
    expect(qrImg.hasAttribute('src')).toBe(false);

    paymentSelect.value = 'Other';
    paymentSelect.dispatchEvent(new Event('change'));
    expect(desk.textContent).toContain('For split payments, select Other and enter each payment method and amount.');
    submit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('payment details');

    setInput(desk.querySelector<HTMLInputElement>('input[name="otherDetails"]')!, '$25 cash + $50 Venmo');
    submit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Buyer name is required');

    setInput(desk.querySelector<HTMLInputElement>('input[name="buyerName"]')!, 'Quinn');
    setInput(desk.querySelector<HTMLInputElement>('input[name="saleAt"]')!, '');
    submit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('valid sale date');
  });

  it('submits strict sales payload with WriteIntent retry reuse and refreshes panel on success', async () => {
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    document.body.appendChild(panel);
    const desk = mountSalesDesk(salesConfig());
    const form = desk.querySelector('form')!;
    const submit = () => form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    setInput(desk.querySelector<HTMLInputElement>('input[data-product-id="p-choc"][data-qty-kind="immediate"]')!, '1');
    setInput(desk.querySelector<HTMLInputElement>('input[data-product-id="p-choc"][data-qty-kind="we-owe"]')!, '2');
    const paymentSelect = desk.querySelector<HTMLSelectElement>('select[name="paymentMethod"]')!;
    paymentSelect.value = 'Other';
    paymentSelect.dispatchEvent(new Event('change'));
    setInput(desk.querySelector<HTMLInputElement>('input[name="otherDetails"]')!, '$25 cash + $50 Venmo');
    setInput(desk.querySelector<HTMLInputElement>('input[name="buyerName"]')!, 'Quinn');
    setInput(desk.querySelector<HTMLInputElement>('input[name="buyerPhone"]')!, '3035550101');
    setInput(desk.querySelector<HTMLInputElement>('input[name="buyerEmail"]')!, 'quinn@example.com');
    setInput(desk.querySelector<HTMLInputElement>('input[name="saleAt"]')!, '2026-07-15T10:30');

    const fetchSpy = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ message: 'Out of stock' }), { status: 409 }));
    submit();
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Out of stock'),
    );
    const firstBody = JSON.parse(String(fetchSpy.mock.calls[0][1]!.body));
    expect(firstBody.items).toEqual([{ productId: 'p-choc', immediateQty: 1, weOweQty: 2 }]);
    expect(firstBody).not.toHaveProperty('totalCents');
    expect(firstBody).not.toHaveProperty('unitPriceCents');

    fetchSpy.mockRejectedValueOnce(new Error('offline'));
    submit();
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Network error'),
    );
    const retryBody = JSON.parse(String(fetchSpy.mock.calls[1][1]!.body));
    expect(retryBody.idempotencyKey).toBe(firstBody.idempotencyKey);

    const updatedListener = vi.fn();
    desk.addEventListener('kw:ss-sales-updated', updatedListener);
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 201 }));
    submit();
    await vi.waitFor(() => expect(updatedListener).toHaveBeenCalledTimes(1));
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/ui/show-and-sells/EVENT%23ev-1/sales',
      expect.objectContaining({ target: panel }),
    );
    expect(document.getElementById('kw-toast-region')!.textContent).toContain('Sale recorded.');
  });

  it('supports inline correction via kw:ss-edit-sale, Cancel Edit, and UTC timezone fallback', async () => {
    const desk = mountSalesDesk(salesConfig({ timezone: 'Invalid/TZ' }));
    const detail: EditSaleDetail = {
      saleId: 'sale-99',
      saleAt: 'invalid-iso',
      paymentMethod: 'Cash',
      items: [
        { productId: 'p-butter', immediateQty: 1, weOweQty: 0 },
        { productId: 'unknown', immediateQty: 1, weOweQty: 0 },
      ],
    };
    document.dispatchEvent(new CustomEvent('kw:ss-edit-sale', { detail: undefined }));
    document.dispatchEvent(new CustomEvent('kw:ss-edit-sale', { detail }));
    expect(desk.querySelector('[data-edit-banner]')!.hasAttribute('hidden')).toBe(false);
    expect(desk.querySelector('[data-sales-desk-total]')!.textContent).toBe('$20.00');

    setInput(desk.querySelector<HTMLInputElement>('input[name="saleAt"]')!, '2026-07-15T16:15');
    const fetchSpy = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    desk.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    expect(fetchSpy.mock.calls[0][0]).toBe('/api/v1/show-and-sells/EVENT%23ev-1/sales/sale-99');
    expect(fetchSpy.mock.calls[0][1]!.method).toBe('PUT');
    expect(document.getElementById('kw-toast-region')!.textContent).toContain('Sale updated.');

    desk.dispatchEvent(new CustomEvent('kw:ss-edit-sale', { detail }));
    desk.querySelector<HTMLButtonElement>('[data-cancel-edit-sale]')!.click();
    expect(desk.querySelector('[data-edit-banner]')!.hasAttribute('hidden')).toBe(true);

    desk.remove();
    document.dispatchEvent(new CustomEvent('kw:ss-edit-sale', { detail }));
  });

  it('handles missing finalization config and non-finalizable status guards', () => {
    const missing = document.createElement('kw-finalization-form');
    document.body.appendChild(missing);
    expect(missing.querySelector('[role="alert"]')!.textContent).toContain('Unable to load finalization');

    const locked = mountFinalization(finalizationConfig({ status: 'SCHEDULED' }), true);
    expect(locked.textContent).toContain('Event cannot be finalized while status is SCHEDULED.');
    locked.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    const draftBtn = locked.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!;
    expect(draftBtn.disabled).toBe(true);
    draftBtn.disabled = false;
    draftBtn.click();
  });

  it('gates finalization on unassigned rounding cents and validates cash reconciliation reasons', () => {
    const fin = mountFinalization(finalizationConfig());
    const form = fin.querySelector('form')!;
    const finalizeBtn = fin.querySelector<HTMLButtonElement>('button[type="submit"]')!;

    expect(fin.querySelector('[data-unassigned-cents]')!.textContent).toBe('Unassigned cents: 1');
    expect(finalizeBtn.disabled).toBe(true);
    expect(finalizeBtn.getAttribute('aria-describedby')).toBe('kw-finalize-rounding-hint');
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    const blakeInput = fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!;
    setInput(blakeInput, '2');
    expect(fin.querySelector('[data-unassigned-cents]')!.textContent).toBe('Unassigned cents: -1');
    expect(fin.textContent).toContain('Rounding exceeds pool by 1 cent(s).');
    expect(finalizeBtn.disabled).toBe(true);

    setInput(blakeInput, '1');
    expect(fin.querySelector('[data-unassigned-cents]')!.textContent).toBe('Unassigned cents: 0');
    expect(fin.querySelector('[data-scout-final-cents="blake"]')!.textContent).toBe('$33.34');
    expect(finalizeBtn.disabled).toBe(false);

    const manualAdj = fin.querySelector<HTMLInputElement>('input[name="manualCashAdjustment"]')!;
    const actualCash = fin.querySelector<HTMLInputElement>('input[name="actualCashCounted"]')!;
    setInput(manualAdj, 'bad');
    expect(fin.querySelector('[data-adjusted-expected-cash]')!.textContent).toBe('Invalid');
    expect(finalizeBtn.disabled).toBe(true);
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    setInput(manualAdj, '10.00');
    setInput(actualCash, '34.00');
    expect(fin.querySelector('[data-adjusted-expected-cash]')!.textContent).toBe('$35.00');
    expect(fin.querySelector('[data-cash-discrepancy]')!.textContent).toBe('-$1.00');

    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Manual adjustment reason');
    setInput(fin.querySelector<HTMLInputElement>('input[name="manualCashAdjustmentReason"]')!, 'Starting till');

    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Discrepancy explanation');
  });

  it('saves rounding draft, finalizes with warnings, and refreshes panel', async () => {
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    document.body.appendChild(panel);
    const fin = mountFinalization(finalizationConfig());
    const form = fin.querySelector('form')!;
    const draftBtn = fin.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!;

    setInput(fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    setInput(fin.querySelector<HTMLInputElement>('input[name="manualCashAdjustment"]')!, '10.00');
    setInput(fin.querySelector<HTMLInputElement>('input[name="actualCashCounted"]')!, '34.00');
    setInput(fin.querySelector<HTMLInputElement>('input[name="manualCashAdjustmentReason"]')!, 'Starting till');
    setInput(fin.querySelector<HTMLInputElement>('input[name="cashDiscrepancyReason"]')!, 'Short $1');

    const fetchSpy = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ message: 'Version mismatch' }), { status: 409 }));
    draftBtn.click();
    await vi.waitFor(() =>
      expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Version mismatch'),
    );

    fetchSpy.mockRejectedValueOnce(new Error('offline'));
    draftBtn.click();
    await vi.waitFor(() =>
      expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Network error'),
    );

    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    draftBtn.click();
    await vi.waitFor(() =>
      expect(document.getElementById('kw-toast-region')!.textContent).toContain('Rounding draft saved.'),
    );
    document.getElementById('kw-toast-region')!.innerHTML = '';

    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ eventVersion: 6 }), { status: 200 }));
    draftBtn.click();
    await vi.waitFor(() =>
      expect(document.getElementById('kw-toast-region')!.textContent).toContain('Rounding draft saved.'),
    );

    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ message: 'Conflict' }), { status: 409 }));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Conflict'));

    fetchSpy.mockRejectedValueOnce(new Error('offline'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Network error'),
    );

    setInput(fin.querySelector<HTMLInputElement>('input[name="manualCashAdjustment"]')!, '0.00');
    setInput(fin.querySelector<HTMLInputElement>('input[name="actualCashCounted"]')!, '25.00');
    const finalizedEvt = vi.fn();
    fin.addEventListener('kw:ss-finalization-updated', finalizedEvt);
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(finalizedEvt).toHaveBeenCalledTimes(1));

    fetchSpy.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          warnings: [
            { code: 'AUTOMATIC_ALLOCATION_REDUCTION', message: 'Afternoon reduced 3 -> 2' },
            { code: 'FALLBACK_CODE' },
            {},
          ],
        }),
        { status: 200 },
      ),
    );
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(finalizedEvt).toHaveBeenCalledTimes(2));
    expect(fin.querySelector('[data-finalization-warnings]')!.textContent).toContain('Afternoon reduced 3 -> 2');
    expect(fin.querySelector('[data-finalization-warnings]')!.textContent).toContain('FALLBACK_CODE');
    expect(fin.querySelector('[data-finalization-warnings]')!.textContent).toContain('Allocation warning');
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/ui/show-and-sells/EVENT%23ev-1/finalization',
      expect.objectContaining({ target: panel }),
    );
  });

  it('renders and submits the reopen form when status is FINALIZED', async () => {
    const reopenDefault = mountFinalization(finalizationConfig({ status: 'FINALIZED' }));
    expect(reopenDefault.textContent).toContain('Approved snapshot is currently active.');
    reopenDefault.remove();

    const reopen = mountFinalization(finalizationConfig({ status: 'FINALIZED', approvedFinalizationVersion: 2 }));
    expect(reopen.textContent).toContain('Approved snapshot version 2.');
    const reopenForm = reopen.querySelector('form[data-reopen-form]')!;
    reopenForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(reopen.querySelector('[data-finalization-error]')!.textContent).toContain('Enter a reason');

    setInput(reopen.querySelector<HTMLTextAreaElement>('textarea[name="reason"]')!, 'Forgot one sale');
    const fetchSpy = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ message: 'Denied' }), { status: 403 }));
    reopenForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(reopen.querySelector('[data-finalization-error]')!.textContent).toContain('Denied'));

    fetchSpy.mockRejectedValueOnce(new Error('offline'));
    reopenForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(reopen.querySelector('[data-finalization-error]')!.textContent).toContain('Network error'),
    );

    const reopenEvt = vi.fn();
    reopen.addEventListener('kw:ss-finalization-updated', reopenEvt);
    let resolveReopen!: (res: Response) => void;
    fetchSpy.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveReopen = resolve;
        }),
    );
    reopenForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    reopenForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    resolveReopen(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    await vi.waitFor(() => expect(reopenEvt).toHaveBeenCalledTimes(1));
    expect(document.getElementById('kw-toast-region')!.textContent).toContain('Event reopened.');
  });

  it('voids active sales via data-void-sale buttons and guards mismatches/errors', async () => {
    const desk = mountSalesDesk(salesConfig());
    const makeBtn = (attrs: Record<string, string>) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.setAttribute('data-void-sale', '');
      for (const [k, v] of Object.entries(attrs)) btn.setAttribute(k, v);
      document.body.appendChild(btn);
      return btn;
    };

    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const unrelated = document.createElement('span');
    document.body.appendChild(unrelated);
    unrelated.click();
    document.dispatchEvent(new Event('click'));

    const wrongEventBtn = makeBtn({
      'data-show-and-sell-id': 'EVENT#other',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23other/sales/SALE%231/void',
    });
    wrongEventBtn.click();

    const missingUrlBtn = makeBtn({ 'data-show-and-sell-id': 'EVENT#ev-1' });
    missingUrlBtn.click();

    const badUrlBtn = makeBtn({
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-void-url': 'https://evil.example/void',
    });
    badUrlBtn.click();
    expect(fetchSpy).not.toHaveBeenCalled();

    const voidBtn = makeBtn({
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%231/void',
    });
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ message: 'Fulfilled We Owe' }), { status: 409 }));
    voidBtn.click();
    voidBtn.click();
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Fulfilled We Owe'),
    );

    voidBtn.setAttribute('data-expected-version', '5');
    fetchSpy.mockRejectedValueOnce(new Error('offline'));
    voidBtn.click();
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Network error'),
    );

    const updatedEvt = vi.fn();
    desk.addEventListener('kw:ss-sales-updated', updatedEvt);
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    voidBtn.click();
    await vi.waitFor(() => expect(updatedEvt).toHaveBeenCalledTimes(1));
    expect(document.getElementById('kw-toast-region')!.textContent).toContain('Sale voided.');
    desk.remove();
  });
});
