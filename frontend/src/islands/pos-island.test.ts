/* cspell:ignore describedby finalizable finalization finalized tabpanel */
vi.mock('htmx.org', () => ({
  default: { ajax: vi.fn().mockResolvedValue(undefined), config: {} },
}));

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import htmx from 'htmx.org';
import * as bridge from '../shell/htmxBridge';
import * as router from '../shell/router';
import {
  computeSplitPreview,
  type EditSaleDetail,
  type FinalizationFormConfig,
  KwFinalizationForm,
  KwSalesDesk,
  parseDollarsToCents,
  parseNonNegativeInt,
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
      { displayName: 'Venmo', qrCodeUrl: 'https://bucket.s3.us-east-1.amazonaws.com/venmo.png', isActive: true },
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

function mountSalesDesk(config: SalesDeskConfig, container: HTMLElement = document.body): KwSalesDesk {
  const el = document.createElement('kw-sales-desk') as KwSalesDesk;
  el.setAttribute('data-config', JSON.stringify(config));
  container.appendChild(el);
  return el;
}

function mountFinalization(config: FinalizationFormConfig, container: HTMLElement = document.body): KwFinalizationForm {
  const el = document.createElement('kw-finalization-form') as KwFinalizationForm;
  el.setAttribute('data-config', JSON.stringify(config));
  container.appendChild(el);
  return el;
}

function setInput(el: HTMLInputElement | HTMLTextAreaElement, value: string): void {
  el.value = value;
  el.dispatchEvent(new Event('input', { bubbles: true }));
}

function fillVoidReason(host: HTMLElement, reason = 'Duplicate sale'): void {
  const input = host.querySelector<HTMLInputElement>('input[data-void-reason]');
  if (input) input.value = reason;
}

function fillCorrectionReason(desk: HTMLElement, reason = 'Corrected items'): void {
  setInput(desk.querySelector<HTMLInputElement>('input[name="correctionReason"]')!, reason);
}

function fillCaramelVarianceReason(fin: HTMLElement, reason = 'One unit damaged'): void {
  const input = fin.querySelector<HTMLInputElement>('input[data-variance-reason-for="p-caramel"]');
  if (input) input.value = reason;
}

function assertRetiredScriptIgnored(tag: string, scriptAttr: string, config: object): void {
  const host = document.createElement(tag);
  const script = document.createElement('script');
  script.type = 'application/json';
  script.setAttribute(scriptAttr, '');
  script.textContent = JSON.stringify(config);
  host.appendChild(script);
  document.body.appendChild(host);
  expect(host.querySelector('[role="alert"]')?.textContent).toContain('Unable to load');
}

function createVoidTriggerButton(attrs: Record<string, string>): HTMLButtonElement {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.setAttribute('data-void-sale', '');
  for (const [k, v] of Object.entries(attrs)) btn.setAttribute(k, v);
  document.body.appendChild(btn);
  return btn;
}

function assertInvalidVoidButtonsRejected(): void {
  const invalidBtns: Array<Record<string, string>> = [
    {
      'data-show-and-sell-id': 'EVENT#other',
      'data-sale-id': 'SALE#1',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23other/sales/SALE%231/void',
    },
    { 'data-show-and-sell-id': 'EVENT#ev-1', 'data-sale-id': 'SALE#1' },
    { 'data-show-and-sell-id': 'EVENT#ev-1', 'data-sale-id': 'SALE#1', 'data-void-url': 'https://evil.example/void' },
    {
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%231/void',
    },
    {
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-sale-id': 'SALE#2',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%231/void',
    },
  ];
  for (const attrs of invalidBtns) createVoidTriggerButton(attrs).click();
}

function assertSalesDeskConfigRejection(): void {
  const badShape = document.createElement('kw-sales-desk');
  badShape.setAttribute('data-config', JSON.stringify({ showAndSellId: 'EVENT#1' }));
  document.body.appendChild(badShape);
  expect(badShape.querySelector('[role="alert"]')?.textContent).toContain('Unable to load sales desk');
  assertRetiredScriptIgnored('kw-sales-desk', 'data-kw-sales-desk-config', salesConfig());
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

    expect(parseDollarsToCents('', false)).toBeNull();
    expect(parseDollarsToCents('', false, true)).toBe(0);
    expect(parseDollarsToCents('42', false)).toBe(4200);
    expect(parseDollarsToCents('$12.5', false)).toBe(1250);
    expect(parseDollarsToCents('34.00', false)).toBe(3400);
    expect(parseDollarsToCents('1,234.56', false)).toBe(123456);
    expect(parseDollarsToCents('1,,2', false)).toBeNull();
    expect(parseDollarsToCents('-0.00', true)).toBe(0);
    expect(parseDollarsToCents('-5.25', true)).toBe(-525);
    expect(parseDollarsToCents('+10.00', false)).toBe(1000);
    expect(parseDollarsToCents('+-10.00', true)).toBeNull();
    expect(parseDollarsToCents('-5.25', false)).toBeNull();
    expect(parseDollarsToCents('abc', true)).toBeNull();
    expect(parseDollarsToCents('12.345', true)).toBeNull();

    expect(parseNonNegativeInt('')).toBeNull();
    expect(parseNonNegativeInt('', true)).toBe(0);
    expect(parseNonNegativeInt('-1')).toBeNull();
    expect(parseNonNegativeInt('1.5')).toBeNull();
    expect(parseNonNegativeInt('abc')).toBeNull();
    expect(parseNonNegativeInt('0')).toBe(0);
    expect(parseNonNegativeInt('42')).toBe(42);

    const equal = computeSplitPreview(10000, 'EQUAL', [
      { profileId: 'a', displayName: 'A', actualMinutes: 60 },
      { profileId: 'a', displayName: 'A dup', actualMinutes: 60 },
      { profileId: 'b', displayName: 'B', actualMinutes: 60 },
      { profileId: 'c', displayName: 'C', actualMinutes: 60 },
    ]);
    expect(equal.eligible).toHaveLength(3);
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

    assertSalesDeskConfigRejection();

    const locked = mountSalesDesk(
      salesConfig({
        status: 'SCHEDULED',
        weOweEnabled: false,
        timezone: 'Bad Zone!',
        startAt: 'invalid',
        endAt: 'invalid',
      }),
    );
    expect(locked.textContent).toContain('Sales cannot be recorded while event is SCHEDULED.');
    expect(locked.querySelector('input[data-qty-kind="we-owe"]')).toBeNull();
    expect(locked.querySelector<HTMLButtonElement>('button.kw-btn--primary[type="submit"]')?.disabled).toBe(true);
    locked.querySelector('form.kw-sales-desk')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(locked.querySelector('[data-sales-desk-error] [role="alert"]')).toBeNull();
  });

  it('validates quantities, Other help text, QR toggle, and We Owe buyerName on kw-sales-desk', () => {
    const desk = mountSalesDesk(salesConfig());
    const form = desk.querySelector('form.kw-sales-desk')!;
    const submit = () => form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    expect(desk.querySelector('select[name="paymentMethod"]')!.className).toBe('kw-select');
    expect(desk.querySelector('input[name="buyerName"]')!.getAttribute('autocomplete')).toBe('off');
    expect(desk.querySelector('input[name="buyerPhone"]')!.getAttribute('autocomplete')).toBe('off');
    expect(desk.querySelector('input[name="buyerPhone"]')!.getAttribute('maxlength')).toBe('50');
    expect(desk.querySelector('input[name="buyerEmail"]')!.getAttribute('autocomplete')).toBe('off');
    expect(desk.querySelector('input[name="buyerEmail"]')!.getAttribute('maxlength')).toBe('254');
    const wrap = desk.querySelector('.kw-table-wrap')!;
    expect(wrap.getAttribute('role')).toBe('region');
    expect(wrap.getAttribute('tabindex')).toBe('0');
    expect(desk.querySelectorAll('thead th[scope="col"]').length).toBeGreaterThanOrEqual(4);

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
    expect(desk.querySelector('[data-sales-desk-total]')!.textContent).toBe('$0.00');
    submit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain(
      'Enter whole numbers (0 or greater) for all product quantities.',
    );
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
    const qrError = desk.querySelector<HTMLElement>('[data-qr-error]')!;
    expect(qrImg.crossOrigin).toBe('anonymous');
    expect(qrImg.referrerPolicy).toBe('no-referrer');
    expect(qrImg.getAttribute('src')).toBe('https://bucket.s3.us-east-1.amazonaws.com/venmo.png');
    qrImg.dispatchEvent(new Event('error'));
    expect(qrImg.hidden).toBe(true);
    expect(qrError.hidden).toBe(false);
    expect(qrError.textContent).toContain('expired or unavailable');
    qrBtn.click();
    expect(qrImg.hasAttribute('src')).toBe(false);
    expect(qrError.hidden).toBe(true);

    paymentSelect.value = 'Other';
    paymentSelect.dispatchEvent(new Event('change'));
    expect(desk.textContent).toContain('For split payments, select Other and enter each payment method and amount.');
    submit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('payment details');

    setInput(desk.querySelector<HTMLInputElement>('input[name="otherDetails"]')!, '$25 cash + $50 Venmo');
    submit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Buyer name is required');

    setInput(desk.querySelector<HTMLInputElement>('input[name="buyerName"]')!, 'Quinn');
    setInput(chocImm, '3');
    submit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('exceeds remaining allocation');
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('We Owe');
    expect(desk.querySelector('[data-allocation-cap-hint]')!.textContent).toContain('unallocated units as We Owe');
  });

  it('submits strict sales payload with WriteIntent retry reuse and refreshes panel on success', async () => {
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    document.body.appendChild(panel);
    const desk = mountSalesDesk(salesConfig(), panel);
    const form = desk.querySelector('form.kw-sales-desk')!;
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
    const reloadBtn = desk.querySelector<HTMLButtonElement>('[data-reload-panel]')!;
    reloadBtn.click();
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/ui/show-and-sells/EVENT%23ev-1/sales',
      expect.objectContaining({ target: panel }),
    );
    const firstBody = JSON.parse(String(fetchSpy.mock.calls[0][1]!.body));
    expect(firstBody.items).toEqual([{ productId: 'p-choc', immediateQty: 1, weOweQty: 2 }]);
    expect(firstBody).not.toHaveProperty('totalCents');
    expect(firstBody).not.toHaveProperty('unitPriceCents');
    expect(firstBody).not.toHaveProperty('saleAt');
    expect(firstBody).not.toHaveProperty('reason');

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
    expect(desk.querySelector<HTMLButtonElement>('button.kw-btn--primary[type="submit"]')!.disabled).toBe(true);
    expect(desk.querySelector<HTMLButtonElement>('[data-confirm-void-sale]')!.disabled).toBe(true);
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/ui/show-and-sells/EVENT%23ev-1/sales',
      expect.objectContaining({ target: panel }),
    );
    expect(document.getElementById('kw-toast-region')!.textContent).toContain('Sale recorded.');

    // Failed panel refresh re-enables buttons and displays warning with Reload latest data.
    const desk2 = mountSalesDesk(salesConfig(), panel);
    setInput(
      desk2.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('panel refresh failed'));
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 201 }));
    desk2.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(desk2.querySelector('[data-sales-desk-error]')!.textContent).toContain('failed to refresh latest data'),
    );
    expect(desk2.querySelector<HTMLButtonElement>('button.kw-btn--primary[type="submit"]')!.disabled).toBe(false);
    expect(desk2.querySelector('[data-reload-panel]')).not.toBeNull();
  });

  it('supports inline correction via kw:ss-edit-sale, data-edit-sale buttons with legacy payment method, and stable saleAt retries', async () => {
    const desk = mountSalesDesk(salesConfig({ timezone: 'Invalid/TZ' }));
    const detail: EditSaleDetail = {
      saleId: 'sale-99',
      saleAt: 'invalid-iso',
      paymentMethod: 'RenamedLegacyPay',
      revision: 4,
      items: [
        { productId: 'p-butter', immediateQty: 1, weOweQty: 0 },
        { productId: 'unknown', immediateQty: 1, weOweQty: 0 },
      ],
    };
    const editBtn = document.createElement('button');
    editBtn.type = 'button';
    editBtn.setAttribute('data-show-and-sell-id', 'EVENT#ev-1');
    editBtn.setAttribute('data-edit-sale', JSON.stringify(detail));
    document.body.appendChild(editBtn);

    const badJsonBtn = document.createElement('button');
    badJsonBtn.type = 'button';
    badJsonBtn.setAttribute('data-show-and-sell-id', 'EVENT#ev-1');
    badJsonBtn.setAttribute('data-edit-sale', '{bad-json');
    document.body.appendChild(badJsonBtn);

    const badShapeBtn = document.createElement('button');
    badShapeBtn.type = 'button';
    badShapeBtn.setAttribute('data-show-and-sell-id', 'EVENT#ev-1');
    badShapeBtn.setAttribute('data-edit-sale', JSON.stringify({ saleId: 'x' }));
    document.body.appendChild(badShapeBtn);

    const missingPayloadBtn = document.createElement('button');
    missingPayloadBtn.type = 'button';
    missingPayloadBtn.setAttribute('data-show-and-sell-id', 'EVENT#ev-1');
    missingPayloadBtn.setAttribute('data-edit-sale', '');
    document.body.appendChild(missingPayloadBtn);

    const nonObjBtn = document.createElement('button');
    nonObjBtn.type = 'button';
    nonObjBtn.setAttribute('data-show-and-sell-id', 'EVENT#ev-1');
    nonObjBtn.setAttribute('data-edit-sale', JSON.stringify([1, 2]));
    document.body.appendChild(nonObjBtn);

    badJsonBtn.click();
    badShapeBtn.click();
    missingPayloadBtn.click();
    nonObjBtn.click();
    expect(desk.querySelector('[data-edit-banner]')!.hasAttribute('hidden')).toBe(true);

    document.dispatchEvent(new CustomEvent('kw:ss-edit-sale', { detail: undefined }));
    editBtn.click();
    expect(desk.querySelector('[data-edit-banner]')!.hasAttribute('hidden')).toBe(false);
    expect(desk.querySelector('[data-sales-desk-total]')!.textContent).toBe('$20.00');
    const paymentSelect = desk.querySelector<HTMLSelectElement>('select[name="paymentMethod"]')!;
    expect(paymentSelect.value).toBe('RenamedLegacyPay');
    expect(paymentSelect.querySelector('option[data-temp-payment-option="true"]')?.textContent).toBe(
      'RenamedLegacyPay',
    );

    const correctionInput = desk.querySelector<HTMLInputElement>('input[data-testid="ss-sale-correction-reason"]')!;
    expect(correctionInput.name).toBe('correctionReason');
    expect(correctionInput.required).toBe(true);
    expect(desk.querySelector<HTMLElement>('[data-correction-reason-group]')!.hidden).toBe(false);

    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('correction reason');
    expect(fetchSpy).not.toHaveBeenCalled();

    fillCorrectionReason(desk, 'Wrong item qty');
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    setInput(desk.querySelector<HTMLInputElement>('input[name="saleAt"]')!, '2026-07-15T16:15');
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('failed to refresh latest data'),
    );
    expect(fetchSpy.mock.calls[0][0]).toBe('/api/v1/show-and-sells/EVENT%23ev-1/sales/sale-99');
    expect(fetchSpy.mock.calls[0][1]!.method).toBe('PUT');
    const editBody0 = JSON.parse(String(fetchSpy.mock.calls[0][1]!.body));
    expect(editBody0.expectedRevision).toBe(4);
    expect(editBody0.reason).toBe('Wrong item qty');
    expect(editBody0.saleAt).toBe('2026-07-15T16:15:00.000Z');
    expect(document.getElementById('kw-toast-region')!.textContent).toContain('Sale updated.');
    expect(paymentSelect.querySelector('option[data-temp-payment-option="true"]')).toBeNull();

    // Edit with unchanged saleAt omits saleAt so server keeps stored saleAt; modified invalid saleAt is rejected.
    const unchangedDetail: EditSaleDetail = {
      ...detail,
      revision: undefined,
      paymentMethod: 'Cash',
      saleAt: '2026-07-15T16:00:00.000Z',
    };
    desk.dispatchEvent(new CustomEvent('kw:ss-edit-sale', { detail: unchangedDetail }));
    expect(correctionInput.value).toBe('');
    fillCorrectionReason(desk, 'Buyer name fix');
    setInput(desk.querySelector<HTMLInputElement>('input[name="saleAt"]')!, '');
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('valid sale date');
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    desk.dispatchEvent(new CustomEvent('kw:ss-edit-sale', { detail: unchangedDetail }));
    fillCorrectionReason(desk, 'Buyer name fix');
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-edit-banner]')!.hasAttribute('hidden')).toBe(true),
    );
    const body1 = JSON.parse(String(fetchSpy.mock.calls[1][1]!.body));
    expect(body1).not.toHaveProperty('saleAt');
    expect(body1.reason).toBe('Buyer name fix');
    expect(body1).not.toHaveProperty('expectedRevision');
    await vi.waitFor(() =>
      expect(desk.querySelector<HTMLButtonElement>('button.kw-btn--primary[type="submit"]')!.disabled).toBe(false),
    );

    // Create omits saleAt even if the datetime input is edited; retries reuse the same WriteIntent key.
    const initialSaleAt = desk.querySelector<HTMLInputElement>('input[name="saleAt"]')!.value;
    setInput(desk.querySelector<HTMLInputElement>('input[name="saleAt"]')!, '2026-07-15T11:00');
    setInput(
      desk.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    fetchSpy.mockRejectedValueOnce(new Error('offline 1'));
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Network error while saving sale'),
    );
    const retryBody1 = JSON.parse(String(fetchSpy.mock.calls[2][1]!.body));
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 201 }));
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(4));
    const retryBody2 = JSON.parse(String(fetchSpy.mock.calls[3][1]!.body));
    expect(desk.querySelector<HTMLInputElement>('input[name="saleAt"]')!.value).toBe('2026-07-15T11:00');
    expect(retryBody1).not.toHaveProperty('saleAt');
    expect(retryBody2).not.toHaveProperty('saleAt');
    expect(retryBody1).not.toHaveProperty('reason');
    expect(retryBody2.idempotencyKey).toBe(retryBody1.idempotencyKey);
    expect(desk.querySelector<HTMLInputElement>('input[name="saleAt"]')!.value).not.toBe(initialSaleAt);
    await vi.waitFor(() =>
      expect(desk.querySelector<HTMLButtonElement>('button.kw-btn--primary[type="submit"]')!.disabled).toBe(false),
    );

    desk.dispatchEvent(new CustomEvent('kw:ss-edit-sale', { detail }));
    expect(desk.querySelector<HTMLElement>('[data-correction-reason-group]')!.hidden).toBe(false);
    desk.querySelector<HTMLButtonElement>('[data-cancel-edit-sale]')!.click();
    expect(desk.querySelector('[data-edit-banner]')!.hasAttribute('hidden')).toBe(true);
    expect(desk.querySelector<HTMLElement>('[data-correction-reason-group]')!.hidden).toBe(true);
    expect(paymentSelect.querySelector('option[data-temp-payment-option="true"]')).toBeNull();

    desk.remove();
    document.dispatchEvent(new CustomEvent('kw:ss-edit-sale', { detail }));
  });

  it('handles missing finalization config and non-finalizable status guards', () => {
    const missing = document.createElement('kw-finalization-form');
    document.body.appendChild(missing);
    expect(missing.querySelector('[role="alert"]')!.textContent).toContain('Unable to load finalization');

    const badShape = document.createElement('kw-finalization-form');
    badShape.setAttribute('data-config', JSON.stringify({ showAndSellId: 'EVENT#1' }));
    document.body.appendChild(badShape);
    expect(badShape.querySelector('[role="alert"]')!.textContent).toContain('Unable to load finalization');

    const retiredScript = document.createElement('kw-finalization-form');
    const script = document.createElement('script');
    script.type = 'application/json';
    script.setAttribute('data-kw-finalization-config', '');
    script.textContent = JSON.stringify(finalizationConfig());
    retiredScript.appendChild(script);
    document.body.appendChild(retiredScript);
    expect(retiredScript.querySelector('[role="alert"]')!.textContent).toContain('Unable to load finalization');

    const locked = mountFinalization(finalizationConfig({ status: 'SCHEDULED' }));
    expect(locked.textContent).toContain('Finalization opens once the Show & Sell ends.');
    expect(locked.querySelector('form')).toBeNull();
    expect(locked.querySelectorAll('.kw-fin-tile')).toHaveLength(5);

    const activeEff = mountFinalization(finalizationConfig({ status: 'ENDED', effectiveStatus: 'ACTIVE' }));
    expect(activeEff.textContent).toContain('Finalization opens once the Show & Sell ends.');
    expect(activeEff.querySelector('form')).toBeNull();

    const scheduledEventFin = mountFinalization(finalizationConfig({ status: 'ENDED', eventStatus: 'SCHEDULED' }));
    expect(scheduledEventFin.textContent).toContain('Finalization opens once the Show & Sell ends.');

    const cancelled = mountFinalization(finalizationConfig({ status: 'CANCELLED' }));
    expect(cancelled.textContent).toContain('Event cannot be finalized while status is CANCELLED.');
    cancelled.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    const draftBtn = cancelled.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!;
    expect(draftBtn.disabled).toBe(true);
    draftBtn.disabled = false;
    draftBtn.click();

    const noScouts = mountFinalization(finalizationConfig({ eligibleScouts: [], wholePoolCents: 500 }));
    expect(noScouts.textContent).toContain('No eligible Scouts with positive worked minutes.');
    expect(noScouts.textContent).toContain(
      'No eligible Scouts with recorded minutes. Record Scout minutes before finalizing.',
    );
  });

  it('gates finalization on unassigned rounding cents and validates cash reconciliation reasons', async () => {
    const fin = mountFinalization(finalizationConfig());
    const form = fin.querySelector('form')!;
    const finalizeBtn = fin.querySelector<HTMLButtonElement>('button[type="submit"]')!;

    expect(fin.querySelector('[data-unassigned-cents]')!.textContent).toBe('Unassigned cents: 1');
    expect(finalizeBtn.disabled).toBe(true);
    expect(fin.textContent).toContain('Assign 1 remaining cent(s) before finalizing.');
    expect(fin.querySelector('[data-fin-tile="Whole-Event Pool"]')!.textContent).toContain('$100.00');
    expect(fin.querySelector('[data-fin-tile="Split Method"]')!.textContent).toBe('Split MethodEqual Split');
    expect(fin.querySelector('[data-fin-tile="Calculated Expected Cash"]')!.textContent).toContain('$25.00');
    expect(fin.querySelector('[data-fin-tile="Open We Owe"]')!.textContent).toContain('$0.00');
    expect(fin.querySelector('[data-fin-tile="Confirmed Minutes"]')!.textContent).toContain('180');
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('variance reason');
    fillCaramelVarianceReason(fin);

    const blakeInput = fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!;
    const returnInput = fin.querySelector<HTMLInputElement>('input[data-return-product-id="p-choc"]')!;
    setInput(returnInput, '');
    expect(fin.querySelector('[data-unassigned-cents]')!.textContent).toBe('Unassigned cents: Invalid');
    expect(finalizeBtn.disabled).toBe(true);
    // Save Rounding Draft is decoupled from blank return inputs.
    const draftFetchSpy = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ eventVersion: 5 }), { status: 200 }));
    const draftBtn = fin.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!;
    draftBtn.click();
    await vi.waitFor(() => expect(draftFetchSpy).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(draftBtn.disabled).toBe(false));
    draftFetchSpy.mockRestore();
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain(
      'Enter whole numbers (0 or greater) for all return and rounding quantities.',
    );
    setInput(returnInput, '0');
    // Fixing invalid integer clears errorSlot.
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toBe('');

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
    setInput(manualAdj, '');
    expect(fin.querySelector('[data-adjusted-expected-cash]')!.textContent).toBe('$25.00');
    setInput(actualCash, '');
    expect(fin.querySelector('[data-cash-discrepancy]')!.textContent).toBe('Invalid');
    expect(finalizeBtn.disabled).toBe(true);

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
    fillCaramelVarianceReason(fin, 'Crushed carton');

    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Discrepancy explanation');
  });

  it('saves rounding draft, finalizes with warnings, and refreshes panel', async () => {
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    document.body.appendChild(panel);
    const fin = mountFinalization(finalizationConfig(), panel);
    const form = fin.querySelector('form')!;
    fillCaramelVarianceReason(fin);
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
    expect(fin.querySelector<HTMLButtonElement>('button[type="submit"]')!.disabled).toBe(true);
    expect(draftBtn.disabled).toBe(true);
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/ui/show-and-sells/EVENT%23ev-1/finalization',
      expect.objectContaining({ target: panel }),
    );

    const fin2 = mountFinalization(finalizationConfig(), panel);
    fillCaramelVarianceReason(fin2);
    setInput(fin2.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('refresh boom'));
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    fin2.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(fin2.querySelector('[data-finalization-error]')!.textContent).toContain('failed to refresh latest data'),
    );
    expect(fin2.querySelector<HTMLButtonElement>('button[type="submit"]')!.disabled).toBe(true);
    expect(fin2.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.disabled).toBe(true);
    expect(fin2.querySelector('[data-reload-panel]')).not.toBeNull();
  });

  it('renders and submits the reopen form when status is FINALIZED', async () => {
    const reopenDefault = mountFinalization(finalizationConfig({ status: 'FINALIZED' }));
    expect(reopenDefault.textContent).toContain('Approved snapshot is currently active.');
    reopenDefault.remove();

    const reopen = mountFinalization(finalizationConfig({ status: 'FINALIZED', approvedFinalizationVersion: 2 }));
    expect(reopen.textContent).toContain('Approved snapshot version 2.');
    const reopenReason = reopen.querySelector<HTMLTextAreaElement>('textarea[name="reason"]')!;
    expect(reopenReason.className).toBe('kw-textarea');
    expect(reopenReason.maxLength).toBe(500);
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
    expect(reopen.querySelector('[data-reload-panel]')).not.toBeNull();
    expect(reopen.querySelector<HTMLButtonElement>('button[type="submit"]')!.disabled).toBe(true);

    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    document.body.appendChild(panel);
    const reopenInPanel = mountFinalization(
      finalizationConfig({ status: 'FINALIZED', approvedFinalizationVersion: 2 }),
      panel,
    );
    const panelReopenEvt = vi.fn();
    reopenInPanel.addEventListener('kw:ss-finalization-updated', panelReopenEvt);
    setInput(reopenInPanel.querySelector<HTMLTextAreaElement>('textarea[name="reason"]')!, 'Second reopen');
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    reopenInPanel
      .querySelector('form[data-reopen-form]')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(panelReopenEvt).toHaveBeenCalledTimes(1));
    expect(reopenInPanel.querySelector<HTMLButtonElement>('button[type="submit"]')!.disabled).toBe(true);
  });

  it('voids active sales via sibling void form with strict URL check, expectedRevision, mutual exclusion, and shared lock', async () => {
    const desk = mountSalesDesk(salesConfig());
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const unrelated = document.createElement('span');
    document.body.appendChild(unrelated);
    unrelated.click();
    document.dispatchEvent(new Event('click'));

    assertInvalidVoidButtonsRejected();
    expect(fetchSpy).not.toHaveBeenCalled();

    const voidBtn = createVoidTriggerButton({
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-sale-id': 'SALE#1',
      'data-expected-revision': '7',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%231/void',
    });
    const confirmBox = desk.querySelector<HTMLFormElement>('form[data-void-confirm-box]')!;
    const salesForm = desk.querySelector<HTMLFormElement>('form.kw-sales-desk')!;
    const reasonInput = desk.querySelector<HTMLInputElement>('input[data-void-reason]')!;
    const confirmBtn = desk.querySelector<HTMLButtonElement>('button[data-confirm-void-sale]')!;
    const cancelBtn = desk.querySelector<HTMLButtonElement>('button[data-cancel-void-sale]')!;
    const submitBtn = salesForm.querySelector<HTMLButtonElement>('button[type="submit"]')!;

    // Void confirmation box is a sibling <form> outside form.kw-sales-desk so Enter never records a sale.
    expect(salesForm.contains(confirmBox)).toBe(false);
    expect(confirmBox.tagName).toBe('FORM');
    expect(confirmBox.getAttribute('role')).toBe('region');
    expect(confirmBox.getAttribute('aria-label')).toBe('Confirm void sale');
    expect(reasonInput.id).toBe('kw-sd-void-reason');
    expect(reasonInput.maxLength).toBe(500);
    expect(reasonInput.value).toBe('');
    expect(reasonInput.required).toBe(true);
    voidBtn.click();
    expect(reasonInput.value).toBe('');
    confirmBox.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Enter a reason');
    expect(fetchSpy).not.toHaveBeenCalled();

    // Guard when no pendingVoid is active.
    confirmBox.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fetchSpy).not.toHaveBeenCalled();

    // Mutual exclusion: entering edit closes void; entering void exits edit.
    voidBtn.click();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(confirmBox.hidden).toBe(false);
    desk.dispatchEvent(
      new CustomEvent('kw:ss-edit-sale', {
        detail: { saleId: 'SALE#2', saleAt: '2026-07-15T16:00:00Z', paymentMethod: 'Cash', items: [] },
      }),
    );
    expect(confirmBox.hidden).toBe(true);
    expect(desk.querySelector('[data-edit-banner]')!.hasAttribute('hidden')).toBe(false);
    voidBtn.click();
    expect(confirmBox.hidden).toBe(false);
    expect(desk.querySelector('[data-edit-banner]')!.hasAttribute('hidden')).toBe(true);

    // Cancel hides box and clears state.
    cancelBtn.click();
    expect(confirmBox.hidden).toBe(true);

    // Reopen and reject blank trimmed reason on void form submit (never triggers salesForm).
    voidBtn.click();
    setInput(reasonInput, '   ');
    confirmBox.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Enter a reason');
    expect(fetchSpy).not.toHaveBeenCalled();

    // Failed sale leaves pending sale WriteIntent intact even across a void.
    setInput(
      desk.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    fetchSpy.mockRejectedValueOnce(new Error('sale timeout'));
    salesForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Network error while saving sale'),
    );
    const saleKey1 = JSON.parse(String(fetchSpy.mock.calls[0][1]!.body)).idempotencyKey;

    setInput(reasonInput, 'Duplicate entry');
    let resolveVoid409!: (res: Response) => void;
    fetchSpy.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveVoid409 = resolve;
        }),
    );
    confirmBox.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    confirmBox.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    // Edit/Void clicks while submitting are ignored.
    desk.dispatchEvent(
      new CustomEvent('kw:ss-edit-sale', {
        detail: { saleId: 'SALE#ignored', saleAt: '2026-07-15T16:00:00Z', paymentMethod: 'Cash', items: [] },
      }),
    );
    expect(desk.querySelector('[data-edit-banner]')!.hasAttribute('hidden')).toBe(true);
    expect(submitBtn.disabled).toBe(true);
    expect(confirmBtn.disabled).toBe(true);
    resolveVoid409(new Response(JSON.stringify({ message: 'Fulfilled We Owe' }), { status: 409 }));
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Fulfilled We Owe'),
    );
    expect(desk.querySelector('[data-reload-panel]')).not.toBeNull();
    const voidBody1 = JSON.parse(String(fetchSpy.mock.calls[1][1]!.body));
    expect(voidBody1.expectedRevision).toBe(7);
    expect(voidBody1.idempotencyKey).not.toBe(saleKey1);

    voidBtn.setAttribute('data-expected-version', '5');
    voidBtn.click();
    setInput(reasonInput, 'Duplicate entry');
    fetchSpy.mockRejectedValueOnce(new Error('offline'));
    confirmBox.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Network error'),
    );

    const updatedEvt = vi.fn();
    desk.addEventListener('kw:ss-sales-updated', updatedEvt);
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    confirmBox.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(updatedEvt).toHaveBeenCalledTimes(1));
    expect(document.getElementById('kw-toast-region')!.textContent).toContain('Sale voided.');
    expect(confirmBox.hidden).toBe(true);
    expect(desk.querySelector('[data-reload-panel]')).not.toBeNull();

    // Pending sale retry key must be preserved across a void!
    fetchSpy.mockRejectedValueOnce(new Error('sale timeout 2'));
    salesForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Network error while saving sale'),
    );
    const saleKey2 = JSON.parse(String(fetchSpy.mock.calls[4][1]!.body)).idempotencyKey;
    expect(saleKey2).toBe(saleKey1);

    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    document.body.appendChild(panel);
    const deskInPanel = mountSalesDesk(salesConfig(), panel);
    const panelUpdatedEvt = vi.fn();
    deskInPanel.addEventListener('kw:ss-sales-updated', panelUpdatedEvt);
    voidBtn.click();
    fillVoidReason(desk, 'Panel void');
    fillVoidReason(deskInPanel, 'Panel void');
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    deskInPanel
      .querySelector<HTMLFormElement>('form[data-void-confirm-box]')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(panelUpdatedEvt).toHaveBeenCalledTimes(1));
    expect(deskInPanel.querySelector<HTMLButtonElement>('button[data-confirm-void-sale]')!.disabled).toBe(true);
    expect(deskInPanel.querySelector<HTMLButtonElement>('form.kw-sales-desk button[type="submit"]')!.disabled).toBe(
      true,
    );
    desk.remove();
    deskInPanel.remove();
  });

  it('aborts in-flight requests on disconnect and kw:auth-cleared without touching DOM or toasts', async () => {
    const captureDeferredFetch = () => {
      let signal: AbortSignal | undefined;
      let resolve!: (res: Response) => void;
      vi.spyOn(bridge, 'authenticatedFetch').mockImplementationOnce((_url, init) => {
        signal = init?.signal as AbortSignal | undefined;
        return new Promise((res) => {
          resolve = res;
        });
      });
      return { getSignal: () => signal, resolve: (r: Response) => resolve(r) };
    };
    const assertNoToast = () => {
      const region = document.getElementById('kw-toast-region');
      expect(region ? region.textContent : '').toBe('');
    };

    const desk = mountSalesDesk(salesConfig());
    setInput(
      desk.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    const saleDeferred = captureDeferredFetch();
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(saleDeferred.getSignal()!.aborted).toBe(false);
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    expect(saleDeferred.getSignal()!.aborted).toBe(true);
    saleDeferred.resolve(new Response(JSON.stringify({ ok: true }), { status: 201 }));
    await Promise.resolve();
    assertNoToast();

    const fin = mountFinalization(finalizationConfig());
    setInput(fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    fillCaramelVarianceReason(fin);
    const finDeferred = captureDeferredFetch();
    fin.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(finDeferred.getSignal()!.aborted).toBe(false);
    fin.remove();
    expect(finDeferred.getSignal()!.aborted).toBe(true);
    finDeferred.resolve(new Response(JSON.stringify({}), { status: 200 }));
    await Promise.resolve();
    assertNoToast();
  });

  it('covers config shape guards, revision parsing, stale text/json/catch/panel-swap branches, and edit/void handoff', async () => {
    const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0));
    const clearAuth = async (el: HTMLElement): Promise<void> => {
      document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
      await flush();
      el.remove();
    };

    for (const bad of ['[]', '{"showAndSellId":"e1","status":"ACTIVE"}', 'null']) {
      const badDesk = document.createElement('kw-sales-desk');
      badDesk.setAttribute('data-config', bad);
      document.body.appendChild(badDesk);
      expect(badDesk.textContent).toContain('Unable to load sales desk configuration.');
      badDesk.remove();

      const badFin = document.createElement('kw-finalization-form');
      badFin.setAttribute('data-config', bad);
      document.body.appendChild(badFin);
      expect(badFin.textContent).toContain('Unable to load finalization configuration.');
      badFin.remove();
    }

    const shell = document.createElement('div');
    shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#1');
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    shell.appendChild(panel);
    document.body.appendChild(shell);

    const makeEditAndVoidButtons = (expectedRevision: string) => {
      const editBtn = document.createElement('button');
      editBtn.setAttribute('data-show-and-sell-id', 'EVENT#ev-1');
      editBtn.setAttribute(
        'data-edit-sale',
        JSON.stringify({
          saleId: 'SALE#rev0',
          saleAt: '2026-10-10T16:30:00Z',
          paymentMethod: 'Cash',
          revision: 0,
          items: [{ productId: 'p-butter', immediateQty: 1, weOweQty: 0 }],
        }),
      );
      const voidBtn = document.createElement('button');
      voidBtn.setAttribute('data-void-sale', '');
      voidBtn.setAttribute('data-show-and-sell-id', 'EVENT#ev-1');
      voidBtn.setAttribute('data-sale-id', 'SALE#rev0');
      voidBtn.setAttribute('data-expected-revision', expectedRevision);
      voidBtn.setAttribute('data-void-url', '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%23rev0/void');
      return { editBtn, voidBtn };
    };

    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');

    const desk = mountSalesDesk(salesConfig(), panel);
    const btns1 = makeEditAndVoidButtons('0');
    panel.append(btns1.editBtn, btns1.voidBtn);
    btns1.editBtn.click();
    expect(desk.querySelector<HTMLElement>('[data-edit-banner]')!.hidden).toBe(false);
    btns1.voidBtn.click();
    expect(desk.querySelector<HTMLElement>('[data-edit-banner]')!.hidden).toBe(true);
    expect(desk.querySelector<HTMLElement>('form[data-void-confirm-box]')!.hidden).toBe(false);
    expect(desk.querySelector<HTMLElement>('form[data-void-confirm-box]')!.textContent).toContain('SALE#rev0');

    let resolveVoidText!: (v: string) => void;
    fetchSpy.mockResolvedValueOnce({
      ok: true,
      status: 200,
      text: () => new Promise<string>((r) => (resolveVoidText = r)),
    } as unknown as Response);
    fillVoidReason(desk, 'Stale void');
    desk
      .querySelector<HTMLFormElement>('form[data-void-confirm-box]')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(typeof resolveVoidText).toBe('function'));
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    resolveVoidText('{"ok":true}');
    await flush();
    desk.remove();

    const deskVoidRej = mountSalesDesk(salesConfig(), panel);
    btns1.voidBtn.setAttribute('data-expected-revision', 'abc');
    btns1.voidBtn.click();
    let rejectVoid!: (e: Error) => void;
    fetchSpy.mockImplementationOnce(() => new Promise<Response>((_res, rej) => (rejectVoid = rej)));
    fillVoidReason(deskVoidRej, 'Abort void');
    deskVoidRej
      .querySelector<HTMLFormElement>('form[data-void-confirm-box]')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(typeof rejectVoid).toBe('function'));
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    rejectVoid(new Error('aborted'));
    await flush();
    deskVoidRej.remove();
    btns1.editBtn.remove();
    btns1.voidBtn.remove();

    const deskSwap = mountSalesDesk(salesConfig(), panel);
    setInput(
      deskSwap.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 201 }));
    vi.mocked(htmx.ajax).mockImplementationOnce(async () => {
      shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#2');
    });
    deskSwap
      .querySelector('form.kw-sales-desk')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(htmx.ajax).toHaveBeenCalled());
    await flush();
    deskSwap.remove();

    shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#1');
    const deskReload = mountSalesDesk(salesConfig(), panel);
    setInput(
      deskReload.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 201 }));
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('swap failed'));
    deskReload
      .querySelector('form.kw-sales-desk')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(deskReload.querySelector('[data-reload-panel]')).not.toBeNull());
    vi.mocked(htmx.ajax).mockResolvedValueOnce(undefined);
    deskReload.querySelector<HTMLButtonElement>('[data-reload-panel]')!.click();
    await flush();
    deskReload.remove();

    const deskSaleStale = mountSalesDesk(salesConfig(), panel);
    setInput(
      deskSaleStale.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    let resolveSaleText!: (v: string) => void;
    fetchSpy.mockResolvedValueOnce({
      ok: true,
      status: 201,
      text: () => new Promise<string>((r) => (resolveSaleText = r)),
    } as unknown as Response);
    deskSaleStale
      .querySelector('form.kw-sales-desk')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(typeof resolveSaleText).toBe('function'));
    await clearAuth(deskSaleStale);
    resolveSaleText('{}');
    await flush();

    const deskSaleRej = mountSalesDesk(salesConfig(), panel);
    setInput(
      deskSaleRej.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    let rejectSale!: (e: Error) => void;
    fetchSpy.mockImplementationOnce(() => new Promise<Response>((_res, rej) => (rejectSale = rej)));
    deskSaleRej
      .querySelector('form.kw-sales-desk')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(typeof rejectSale).toBe('function'));
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    rejectSale(new Error('aborted'));
    await flush();
    deskSaleRej.remove();

    const finDraftErr = mountFinalization(finalizationConfig(), panel);
    setInput(finDraftErr.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    const draftBtn1 = finDraftErr.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!;
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ message: 'Conflict draft' }), { status: 409 }));
    draftBtn1.click();
    await vi.waitFor(() => expect(finDraftErr.querySelector('[data-reload-panel]')).not.toBeNull());
    vi.mocked(htmx.ajax).mockResolvedValueOnce(undefined);
    finDraftErr.querySelector<HTMLButtonElement>('[data-reload-panel]')!.click();
    await flush();
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    draftBtn1.click();
    await vi.waitFor(() => expect(document.getElementById('kw-toast-region')!.textContent).toContain('Rounding draft'));
    finDraftErr.remove();

    const finDraftStaleText = mountFinalization(finalizationConfig(), panel);
    setInput(finDraftStaleText.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    let resolveDraftErrText!: (v: string) => void;
    fetchSpy.mockResolvedValueOnce({
      ok: false,
      status: 409,
      text: () => new Promise<string>((r) => (resolveDraftErrText = r)),
    } as unknown as Response);
    finDraftStaleText.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.click();
    await vi.waitFor(() => expect(typeof resolveDraftErrText).toBe('function'));
    await clearAuth(finDraftStaleText);
    resolveDraftErrText('{}');
    await flush();

    const finDraftStaleJson = mountFinalization(finalizationConfig(), panel);
    setInput(finDraftStaleJson.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    let resolveDraftJson!: (v: string) => void;
    fetchSpy.mockResolvedValueOnce({
      ok: true,
      status: 200,
      text: () => new Promise<string>((r) => (resolveDraftJson = r)),
    } as unknown as Response);
    finDraftStaleJson.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.click();
    await vi.waitFor(() => expect(typeof resolveDraftJson).toBe('function'));
    await clearAuth(finDraftStaleJson);
    resolveDraftJson('{"eventVersion":9}');
    await flush();

    const finDraftRej = mountFinalization(finalizationConfig(), panel);
    setInput(finDraftRej.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    let rejectDraft!: (e: Error) => void;
    fetchSpy.mockImplementationOnce(() => new Promise<Response>((_res, rej) => (rejectDraft = rej)));
    finDraftRej.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.click();
    await vi.waitFor(() => expect(typeof rejectDraft).toBe('function'));
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    rejectDraft(new Error('aborted'));
    await flush();
    finDraftRej.remove();

    const mountReadyFin = (): KwFinalizationForm => {
      const f = mountFinalization(finalizationConfig(), panel);
      setInput(f.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
      setInput(f.querySelector<HTMLInputElement>('input[name="actualCashCounted"]')!, '25.00');
      fillCaramelVarianceReason(f);
      return f;
    };

    const finErrText = mountReadyFin();
    let resolveFinErrText!: (v: string) => void;
    fetchSpy.mockResolvedValueOnce({
      ok: false,
      status: 409,
      text: () => new Promise<string>((r) => (resolveFinErrText = r)),
    } as unknown as Response);
    finErrText.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(typeof resolveFinErrText).toBe('function'));
    await clearAuth(finErrText);
    resolveFinErrText('{}');
    await flush();

    const finStaleJson = mountReadyFin();
    let resolveFinJson!: (v: unknown) => void;
    fetchSpy.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: () => new Promise((r) => (resolveFinJson = r)),
    } as unknown as Response);
    finStaleJson.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(typeof resolveFinJson).toBe('function'));
    await clearAuth(finStaleJson);
    resolveFinJson({ warnings: [] });
    await flush();

    const finRej = mountReadyFin();
    let rejectFin!: (e: Error) => void;
    fetchSpy.mockImplementationOnce(() => new Promise<Response>((_res, rej) => (rejectFin = rej)));
    finRej.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(typeof rejectFin).toBe('function'));
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    rejectFin(new Error('aborted'));
    await flush();
    finRej.remove();

    const reopenReload = mountFinalization(
      finalizationConfig({ status: 'FINALIZED', approvedFinalizationVersion: undefined }),
      panel,
    );
    setInput(reopenReload.querySelector<HTMLTextAreaElement>('#kw-reopen-reason')!, 'Fix cash count');
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ message: 'Stale reopen' }), { status: 409 }));
    reopenReload.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(reopenReload.querySelector('[data-reload-panel]')).not.toBeNull());
    vi.mocked(htmx.ajax).mockResolvedValueOnce(undefined);
    reopenReload.querySelector<HTMLButtonElement>('[data-reload-panel]')!.click();
    await flush();
    reopenReload.remove();

    const reopenStaleText = mountFinalization(
      finalizationConfig({ status: 'FINALIZED', approvedFinalizationVersion: undefined }),
      panel,
    );
    setInput(reopenStaleText.querySelector<HTMLTextAreaElement>('#kw-reopen-reason')!, 'Fix cash count');
    let resolveReopenText!: (v: string) => void;
    fetchSpy.mockResolvedValueOnce({
      ok: true,
      status: 200,
      text: () => new Promise<string>((r) => (resolveReopenText = r)),
    } as unknown as Response);
    reopenStaleText.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(typeof resolveReopenText).toBe('function'));
    await clearAuth(reopenStaleText);
    resolveReopenText('{}');
    await flush();

    const reopenRej = mountFinalization(
      finalizationConfig({ status: 'FINALIZED', approvedFinalizationVersion: undefined }),
      panel,
    );
    setInput(reopenRej.querySelector<HTMLTextAreaElement>('#kw-reopen-reason')!, 'Fix cash count');
    let rejectReopen!: (e: Error) => void;
    fetchSpy.mockImplementationOnce(() => new Promise<Response>((_res, rej) => (rejectReopen = rej)));
    reopenRej.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(typeof rejectReopen).toBe('function'));
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    rejectReopen(new Error('aborted'));
    await flush();
    reopenRej.remove();

    shell.remove();
  });

  it('keeps kw:ss-sales-updated and kw:ss-finalization-updated firing across real innerHTML swap disconnects', async () => {
    const shell = document.createElement('div');
    shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#1');
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    shell.appendChild(panel);
    document.body.appendChild(shell);

    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const salesUpdated = vi.fn();
    const finUpdated = vi.fn();
    panel.addEventListener('kw:ss-sales-updated', salesUpdated);
    panel.addEventListener('kw:ss-finalization-updated', finUpdated);

    const desk = mountSalesDesk(salesConfig(), panel);
    setInput(
      desk.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ eventVersion: 4 }), { status: 201 }));
    vi.mocked(htmx.ajax).mockImplementationOnce(async () => {
      // Simulate real HTMX innerHTML swap disconnecting the old element mid-swap.
      panel.innerHTML = '<div data-new-sales-view></div>';
    });
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(salesUpdated).toHaveBeenCalledTimes(1));
    expect(panel.querySelector('[data-new-sales-view]')).not.toBeNull();

    panel.innerHTML = '';
    const fin = mountFinalization(finalizationConfig(), panel);
    setInput(fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    fillCaramelVarianceReason(fin);
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ warnings: [] }), { status: 200 }));
    vi.mocked(htmx.ajax).mockImplementationOnce(async () => {
      panel.innerHTML = '<div data-new-fin-view></div>';
    });
    fin.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(finUpdated).toHaveBeenCalledTimes(1));
    expect(panel.querySelector('[data-new-fin-view]')).not.toBeNull();

    // authCleared during an in-flight swap still suppresses the update event.
    panel.innerHTML = '';
    salesUpdated.mockClear();
    const deskCleared = mountSalesDesk(salesConfig(), panel);
    setInput(
      deskCleared.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    let resolveClearedSwap!: () => void;
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ eventVersion: 5 }), { status: 201 }));
    vi.mocked(htmx.ajax).mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          resolveClearedSwap = resolve;
        }),
    );
    deskCleared
      .querySelector('form.kw-sales-desk')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(typeof resolveClearedSwap).toBe('function'));
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    resolveClearedSwap();
    await new Promise((r) => setTimeout(r, 0));
    expect(salesUpdated).not.toHaveBeenCalled();

    shell.remove();
  });

  it('suppresses panel refresh update event on authEpoch or renderSeq mismatch', async () => {
    const shell = document.createElement('div');
    shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#1');
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    shell.appendChild(panel);
    document.body.appendChild(shell);

    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const salesUpdated = vi.fn();
    panel.addEventListener('kw:ss-sales-updated', salesUpdated);

    // authEpoch mismatch during swap
    let epoch = 10;
    const epochSpy = vi.spyOn(bridge, 'getAuthEpoch').mockImplementation(() => epoch);
    const deskEpoch = mountSalesDesk(salesConfig(), panel);
    setInput(
      deskEpoch.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ eventVersion: 4 }), { status: 201 }));
    vi.mocked(htmx.ajax).mockImplementationOnce(async () => {
      epoch = 11;
    });
    deskEpoch
      .querySelector('form.kw-sales-desk')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(htmx.ajax).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    expect(salesUpdated).not.toHaveBeenCalled();
    deskEpoch.remove();
    epochSpy.mockRestore();

    // renderSeq mismatch during swap
    let seq = 20;
    const seqSpy = vi.spyOn(router, 'getCurrentRenderSeq').mockImplementation(() => seq);
    const deskSeq = mountSalesDesk(salesConfig(), panel);
    setInput(
      deskSeq.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!,
      '1',
    );
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ eventVersion: 5 }), { status: 201 }));
    vi.mocked(htmx.ajax).mockImplementationOnce(async () => {
      seq = 21;
    });
    deskSeq
      .querySelector('form.kw-sales-desk')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(htmx.ajax).toHaveBeenCalledTimes(2));
    await new Promise((r) => setTimeout(r, 0));
    expect(salesUpdated).not.toHaveBeenCalled();
    deskSeq.remove();
    seqSpy.mockRestore();

    shell.remove();
  });

  it('disables competing action buttons in flight and re-syncs finalization buttons after draft save', async () => {
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');

    // KwSalesDesk: cancelEditBtn and voidCancelBtn disabled while submitting
    const desk = mountSalesDesk(salesConfig());
    desk.dispatchEvent(
      new CustomEvent('kw:ss-edit-sale', {
        detail: {
          saleId: 'SALE#edit-lock',
          saleAt: '2026-07-15T16:00:00Z',
          paymentMethod: 'Cash',
          items: [{ productId: 'p-butter', immediateQty: 1, weOweQty: 0 }],
        },
      }),
    );
    const cancelEditBtn = desk.querySelector<HTMLButtonElement>('[data-cancel-edit-sale]')!;
    const voidCancelBtn = desk.querySelector<HTMLButtonElement>('[data-cancel-void-sale]')!;
    expect(cancelEditBtn.disabled).toBe(false);
    expect(voidCancelBtn.disabled).toBe(false);
    fillCorrectionReason(desk, 'Lock test');
    let resolveSale!: (res: Response) => void;
    fetchSpy.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSale = resolve;
        }),
    );
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(cancelEditBtn.disabled).toBe(true);
    expect(voidCancelBtn.disabled).toBe(true);
    resolveSale(new Response(JSON.stringify({ message: 'Server error' }), { status: 500 }));
    await vi.waitFor(() => expect(cancelEditBtn.disabled).toBe(false));
    expect(voidCancelBtn.disabled).toBe(false);
    desk.remove();

    // KwFinalizationForm: both buttons disabled during draft save and finalize; re-syncs finalizeBtn after input change mid-draft-save
    const fin = mountFinalization(finalizationConfig());
    fillCaramelVarianceReason(fin);
    const saveDraftBtn = fin.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!;
    const finalizeBtn = fin.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    const blakeInput = fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!;
    expect(saveDraftBtn.disabled).toBe(false);
    expect(finalizeBtn.disabled).toBe(true);
    setInput(blakeInput, '2');
    expect(finalizeBtn.disabled).toBe(true);
    setInput(blakeInput, '0');

    let resolveDraft!: (res: Response) => void;
    fetchSpy.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveDraft = resolve;
        }),
    );
    saveDraftBtn.click();
    expect(saveDraftBtn.disabled).toBe(true);
    expect(finalizeBtn.disabled).toBe(true);

    // Input changes to a valid ready state mid-draft-save.
    setInput(blakeInput, '1');
    expect(saveDraftBtn.disabled).toBe(true);
    expect(finalizeBtn.disabled).toBe(true);

    resolveDraft(new Response(JSON.stringify({ eventVersion: 6 }), { status: 200 }));
    await vi.waitFor(() => expect(saveDraftBtn.disabled).toBe(false));
    expect(finalizeBtn.disabled).toBe(false);

    // Both buttons disabled during finalize submit and re-enabled on failure.
    let resolveFin!: (res: Response) => void;
    fetchSpy.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFin = resolve;
        }),
    );
    fin.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(saveDraftBtn.disabled).toBe(true);
    expect(finalizeBtn.disabled).toBe(true);
    resolveFin(new Response(JSON.stringify({ message: 'Conflict' }), { status: 409 }));
    await vi.waitFor(() => expect(finalizeBtn.disabled).toBe(false));
    expect(saveDraftBtn.disabled).toBe(false);
    fin.remove();
  });

  it('updates config.eventVersion from 200/201 sale and void responses so retries after refresh failure send the new version', async () => {
    const shell = document.createElement('div');
    shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#1');
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    shell.appendChild(panel);
    document.body.appendChild(shell);

    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const desk = mountSalesDesk(salesConfig({ eventVersion: 3 }), panel);
    const butterInput = desk.querySelector<HTMLInputElement>(
      'input[data-product-id="p-butter"][data-qty-kind="immediate"]',
    )!;
    setInput(butterInput, '1');

    // Sale returns 201 with eventVersion: 4, panel swap fails -> retry uses expectedVersion: 4
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ eventVersion: 4 }), { status: 201 }));
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('swap failed'));
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(desk.querySelector('[data-reload-panel]')).not.toBeNull());

    // Void returns 200 with eventVersion: 5, panel swap fails -> next sale uses expectedVersion: 5
    const voidBtn = createVoidTriggerButton({
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-sale-id': 'SALE#v5',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%23v5/void',
    });
    voidBtn.click();
    fillVoidReason(desk, 'Version bump void');
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ eventVersion: 5 }), { status: 200 }));
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('swap failed'));
    desk
      .querySelector<HTMLFormElement>('form[data-void-confirm-box]')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('Sale voided'));
    expect(JSON.parse(String(fetchSpy.mock.calls[1][1]!.body)).expectedVersion).toBe(4);

    // Next sale returns non-JSON bodyText; expectedVersion must be 5 and eventVersion stays 5.
    setInput(butterInput, '1');
    fetchSpy.mockResolvedValueOnce(new Response('not-json', { status: 201 }));
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('swap failed'));
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(3));
    expect(JSON.parse(String(fetchSpy.mock.calls[2][1]!.body)).expectedVersion).toBe(5);
    await vi.waitFor(() => expect(desk.querySelector('[data-reload-panel]')).not.toBeNull());

    // Empty bodyText on 200 leaves eventVersion at 5.
    setInput(butterInput, '1');
    fetchSpy.mockResolvedValueOnce(new Response('', { status: 200 }));
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('swap failed'));
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(4));
    expect(JSON.parse(String(fetchSpy.mock.calls[3][1]!.body)).expectedVersion).toBe(5);

    voidBtn.remove();
    shell.remove();
  });

  it('PRIN-2: never downgrades expectedVersion from stale data-expected-version on void buttons', async () => {
    const desk = mountSalesDesk(salesConfig({ eventVersion: 9 }));
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const confirmForm = desk.querySelector<HTMLFormElement>('form[data-void-confirm-box]')!;

    const runVoid = async (attrValue: string): Promise<number> => {
      const before = fetchSpy.mock.calls.length;
      const btn = createVoidTriggerButton({
        'data-show-and-sell-id': 'EVENT#ev-1',
        'data-sale-id': 'SALE#1',
        'data-void-url': '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%231/void',
        'data-expected-version': attrValue,
      });
      btn.click();
      fillVoidReason(desk, 'Version guard void');
      fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
      confirmForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await vi.waitFor(() => expect(fetchSpy.mock.calls.length).toBe(before + 1));
      await vi.waitFor(() => expect(confirmForm.hidden).toBe(true));
      await new Promise((r) => setTimeout(r, 0));
      btn.remove();
      return JSON.parse(String(fetchSpy.mock.calls[before][1]!.body)).expectedVersion as number;
    };

    expect(await runVoid('3')).toBe(9);
    expect(await runVoid('12')).toBe(12);
    expect(await runVoid('not-an-int')).toBe(9);
  });

  it('FUNC-1: preserves request errors on failed syncFinalizeState and handles stale reopen swap result', async () => {
    const fin = mountFinalization(finalizationConfig());
    const returnInput = fin.querySelector<HTMLInputElement>('input[data-return-product-id="p-choc"]')!;
    setInput(returnInput, '');
    expect(fin.querySelector('[data-unassigned-cents]')!.textContent).toBe('Unassigned cents: Invalid');

    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ message: 'Draft rejected' }), { status: 400 }));
    fin.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.click();
    await vi.waitFor(() =>
      expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Draft rejected'),
    );
    expect(fin.querySelector('[data-unassigned-cents]')!.textContent).toBe('Unassigned cents: Invalid');

    fetchSpy.mockResolvedValueOnce(new Response('not-json', { status: 200 }));
    fin.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.click();
    await vi.waitFor(() =>
      expect(document.getElementById('kw-toast-region')!.textContent).toContain('Rounding draft saved.'),
    );
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toBe('');
  });

  it('covers stale swap catch, panel-disconnect dispatch, and empty draft body version handling', async () => {
    const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0));
    const shell = document.createElement('div');
    shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#1');
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    shell.appendChild(panel);
    document.body.appendChild(shell);
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const htmxMock = vi.mocked(htmx.ajax);

    // A) executePanelSwap catch returns 'stale' when shellKey changed
    htmxMock.mockReset();
    const finA = mountFinalization(finalizationConfig(), panel);
    setInput(finA.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    setInput(finA.querySelector<HTMLInputElement>('input[name="actualCashCounted"]')!, '25.00');
    fillCaramelVarianceReason(finA);
    htmxMock.mockImplementationOnce(async () => {
      shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#OTHER');
      throw new Error('swap rejected stale');
    });
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    finA.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    await flush();
    finA.remove();
    shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#1');

    // B) real innerHTML swap disconnects host but panel stays connected and result is 'ok' -> dispatch on panel
    const finB = mountFinalization(finalizationConfig(), panel);
    setInput(finB.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    setInput(finB.querySelector<HTMLInputElement>('input[name="actualCashCounted"]')!, '25.00');
    fillCaramelVarianceReason(finB);
    const panelUpdated = vi.fn();
    panel.addEventListener('kw:ss-finalization-updated', panelUpdated);
    htmxMock.mockImplementationOnce(async () => {
      finB.remove();
    });
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    finB.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(panelUpdated).toHaveBeenCalledTimes(1));

    // C) empty bodyText on rounding draft 200 still shows toast and leaves eventVersion unchanged
    const finC = mountFinalization(finalizationConfig());
    setInput(finC.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    fetchSpy.mockResolvedValueOnce(new Response('', { status: 200 }));
    const draftBtnC = finC.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!;
    draftBtnC.click();
    await vi.waitFor(() =>
      expect(document.getElementById('kw-toast-region')!.textContent).toContain('Rounding draft saved.'),
    );
    await flush();
    shell.remove();
  });

  it('covers sales desk guards while submitting and with invalid config, missing subtotal cell, and void reload', async () => {
    const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0));
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const htmxMock = vi.mocked(htmx.ajax);
    htmxMock.mockReset();
    htmxMock.mockResolvedValue(undefined);

    const desk = mountSalesDesk(salesConfig());
    const editBtn = document.createElement('button');
    editBtn.setAttribute('data-edit-sale', JSON.stringify({ saleId: 'SALE#9' }));
    editBtn.setAttribute('data-show-and-sell-id', 'EVENT#ev-1');
    document.body.appendChild(editBtn);
    const voidBtn = createVoidTriggerButton({
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-sale-id': 'SALE#1',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%231/void',
    });

    let resolveSale!: (res: Response) => void;
    fetchSpy.mockImplementationOnce(() => new Promise<Response>((res) => (resolveSale = res)));
    setInput(desk.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!, '1');
    desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));

    // Clicking edit/void while this.submitting is true hits early return guards.
    editBtn.click();
    voidBtn.click();
    expect(desk.querySelector<HTMLElement>('[data-edit-banner]')!.hidden).toBe(true);
    expect(desk.querySelector<HTMLFormElement>('form[data-void-confirm-box]')!.hidden).toBe(true);

    // Remove desk (aborts pending fetch) and reject deferred cleanly
    desk.remove();
    resolveSale(new Response(JSON.stringify({ ok: true }), { status: 201 }));
    await flush();

    // Invalid config desk -> !this.config true branch in both click handlers
    const badDesk = document.createElement('kw-sales-desk');
    badDesk.setAttribute('data-config', '{}');
    document.body.appendChild(badDesk);
    editBtn.click();
    voidBtn.click();
    badDesk.remove();

    // Missing subtotalCell map entry -> if (subtotalCell) false arm
    const desk2 = mountSalesDesk(salesConfig());
    const subMap = (desk2 as unknown as { subtotalCells: Map<string, HTMLElement> }).subtotalCells;
    subMap.delete('p-butter');
    setInput(desk2.querySelector<HTMLInputElement>('input[data-product-id="p-butter"][data-qty-kind="immediate"]')!, '1');

    // Failed void (409) shows reload button; clicking it runs void renderApiError reload callback.
    const shell = document.createElement('div');
    shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#1');
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    shell.appendChild(panel);
    document.body.appendChild(panel);
    const deskVoidReload = mountSalesDesk(salesConfig(), panel);
    const vBtn = createVoidTriggerButton({
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-sale-id': 'SALE#1',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%231/void',
    });
    vBtn.click();
    fillVoidReason(deskVoidReload, 'Reload void');
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ message: 'Void conflict' }), { status: 409 }));
    deskVoidReload
      .querySelector<HTMLFormElement>('form[data-void-confirm-box]')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(deskVoidReload.querySelector('[data-reload-panel]')).not.toBeNull());
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    htmxMock.mockResolvedValue(undefined);
    deskVoidReload.querySelector<HTMLButtonElement>('[data-reload-panel]')!.click();
    await flush();
    deskVoidReload.remove();
    editBtn.remove();
    voidBtn.remove();
    vBtn.remove();
    panel.remove();
  });

  it('covers void and reopen stale-after-text guards and finalize failed-refresh reload callback', async () => {
    const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0));
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const htmxMock = vi.mocked(htmx.ajax);
    htmxMock.mockReset();
    htmxMock.mockResolvedValue(undefined);

    // Void stale right after fetch promise resolves (before first isRequestStale check runs on response)
    const desk = mountSalesDesk(salesConfig());
    const vBtn = createVoidTriggerButton({
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-sale-id': 'SALE#1',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%231/void',
    });
    vBtn.click();
    fillVoidReason(desk, 'Stale fetch void');
    let resolveVoidFetch!: (res: Response) => void;
    fetchSpy.mockImplementationOnce(() => new Promise<Response>((res) => (resolveVoidFetch = res)));
    desk.querySelector<HTMLFormElement>('form[data-void-confirm-box]')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    desk.remove();
    resolveVoidFetch(new Response('{}', { status: 200 }));
    await flush();

    // Reopen stale right after fetch promise resolves
    const reopen = mountFinalization(finalizationConfig({ status: 'FINALIZED' }));
    setInput(reopen.querySelector<HTMLTextAreaElement>('#kw-reopen-reason')!, 'Fix');
    let resolveReopenFetch!: (res: Response) => void;
    fetchSpy.mockImplementationOnce(() => new Promise<Response>((res) => (resolveReopenFetch = res)));
    reopen.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(2));
    reopen.remove();
    resolveReopenFetch(new Response('{}', { status: 200 }));
    await flush();

    // Finalize 200 OK with failed htmx swap renders refresh warning with reload button; click it to run finishPanelRefresh onReload
    const shell = document.createElement('div');
    shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#1');
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    shell.appendChild(panel);
    document.body.appendChild(panel);
    const fin = mountFinalization(finalizationConfig(), panel);
    setInput(fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!, '1');
    setInput(fin.querySelector<HTMLInputElement>('input[name="actualCashCounted"]')!, '25.00');
    fillCaramelVarianceReason(fin);
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    htmxMock.mockRejectedValueOnce(new Error('swap network failure'));
    fin.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fin.querySelector('[data-reload-panel]')).not.toBeNull());
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    fin.querySelector<HTMLButtonElement>('[data-reload-panel]')!.click();
    await flush();
    shell.remove();
    vBtn.remove();
  });

  it('covers invalid rounding draft assignments and stale sendRoundingDraftFetch completion guards', async () => {
    const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0));
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const fin = mountFinalization(finalizationConfig());
    const blake = fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!;
    const shareCells = (fin as unknown as { finalShareCells: Map<string, HTMLTableCellElement> }).finalShareCells;
    shareCells.delete('avery');
    setInput(blake, '1');
    setInput(blake, 'abc');
    expect(fin.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.disabled).toBe(false);

    fin.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.click();
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain(
      'Enter whole numbers (0 or greater) for all rounding quantities.',
    );
    expect(fetchSpy).not.toHaveBeenCalled();

    // sendRoundingDraftFetch resolves after auth-cleared abort -> !isRequestStale false
    setInput(blake, '1');
    let resolveDraftFetch!: (res: Response) => void;
    fetchSpy.mockImplementationOnce(() => new Promise<Response>((res) => (resolveDraftFetch = res)));
    fin.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.click();
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    resolveDraftFetch(new Response(JSON.stringify({ eventVersion: 12 }), { status: 200 }));
    await flush();
    fin.remove();
  });

  it('FUNC-1: re-enables reopen button when a 200 OK swap resolves stale without request staleness', async () => {
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const shell = document.createElement('div');
    shell.setAttribute('data-kw-shell-key', 'ss|UNIT#1|UC#1|EVENT#1');
    const panel = document.createElement('div');
    panel.id = 'kw-ss-tab-panel';
    shell.appendChild(panel);
    document.body.appendChild(shell);
    const reopen = mountFinalization(finalizationConfig({ status: 'FINALIZED' }), panel);
    setInput(reopen.querySelector<HTMLTextAreaElement>('#kw-reopen-reason')!, 'Fix mistake');
    let seq = 20;
    const seqSpy = vi.spyOn(router, 'getCurrentRenderSeq').mockImplementation(() => seq);
    vi.mocked(htmx.ajax).mockReset();
    vi.mocked(htmx.ajax).mockImplementation(async () => {
      seq = 21;
    });
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    const reopenBtn = reopen.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    reopen.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(reopenBtn.disabled).toBe(false));
    seqSpy.mockRestore();
    shell.remove();
  });
});

describe('islands/pos-island phase 9 wave 1 parity', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    registerPosIslands();
  });

  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  it('enforces immediate allocation cap even with We Owe enabled while leaving We Owe uncapped', async () => {
    const desk = mountSalesDesk(
      salesConfig({
        products: [
          { productId: 'p-a', productName: 'A Kernel', priceCents: 1000, remainingAllocation: 1, remainingQty: 5 },
          { productId: 'p-b', productName: 'B Kernel', priceCents: 1000, remainingQty: 3 },
          { productId: 'p-c', productName: 'C Kernel', priceCents: 1000 },
          { productId: 'p-d', productName: 'D Kernel', priceCents: 1000, remainingAllocation: -2 },
        ],
      }),
    );
    const imm = (id: string) =>
      desk.querySelector<HTMLInputElement>(`input[data-product-id="${id}"][data-qty-kind="immediate"]`)!;
    const wo = (id: string) =>
      desk.querySelector<HTMLInputElement>(`input[data-product-id="${id}"][data-qty-kind="we-owe"]`)!;
    expect(imm('p-a').max).toBe('1');
    expect(imm('p-b').max).toBe('3');
    expect(imm('p-c').max).toBe('');
    expect(imm('p-d').max).toBe('0');

    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const submit = () => desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    setInput(imm('p-a'), '2');
    submit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('A Kernel immediate quantity (2) exceeds remaining allocation (1)');
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('unallocated units as We Owe');
    expect(fetchSpy).not.toHaveBeenCalled();

    setInput(imm('p-a'), '1');
    setInput(imm('p-d'), '1');
    submit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain('D Kernel');
    setInput(imm('p-d'), '0');

    setInput(wo('p-a'), '4');
    setInput(desk.querySelector<HTMLInputElement>('input[name="buyerName"]')!, 'Pat');
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 201 }));
    submit();
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    const body = JSON.parse(String(fetchSpy.mock.calls[0][1]!.body));
    expect(body.items).toContainEqual({ productId: 'p-a', immediateQty: 1, weOweQty: 4 });
    expect(body).not.toHaveProperty('saleAt');
    desk.remove();
  });

  it('accepts bare-UUID data-void-url and credits prior immediateQty when editing at 0 remaining allocation', () => {
    const desk = mountSalesDesk(
      salesConfig({
        products: [{ productId: 'p-a', productName: 'A Kernel', priceCents: 1000, remainingAllocation: 0 }],
      }),
    );
    const bareVoidBtn = createVoidTriggerButton({
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-sale-id': 'SALE#bare-1',
      'data-void-url': '/api/v1/show-and-sells/ev-1/sales/bare-1/void',
    });
    bareVoidBtn.click();
    expect(desk.querySelector<HTMLFormElement>('form[data-void-confirm-box]')!.hidden).toBe(false);
    desk.querySelector<HTMLButtonElement>('[data-cancel-void-sale]')!.click();
    bareVoidBtn.remove();

    document.dispatchEvent(
      new CustomEvent('kw:ss-edit-sale', {
        detail: {
          showAndSellId: 'EVENT#ev-1',
          saleId: 'SALE#edit-cap',
          revision: 1,
          saleAt: '2026-10-10T16:00:00Z',
          paymentMethod: 'Cash',
          buyerName: 'Orig',
          items: [{ productId: 'p-a', immediateQty: 1, weOweQty: 0 }],
        },
      }),
    );
    const editSubmit = () =>
      desk.querySelector('form.kw-sales-desk')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    editSubmit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain(
      'Enter a correction reason to update this sale.',
    );
    setInput(desk.querySelector<HTMLInputElement>('input[data-product-id="p-a"][data-qty-kind="immediate"]')!, '2');
    editSubmit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain(
      'A Kernel immediate quantity (2) exceeds remaining allocation (1)',
    );
    document.dispatchEvent(
      new CustomEvent('kw:ss-edit-sale', {
        detail: {
          showAndSellId: 'EVENT#ev-1',
          saleId: 'SALE#edit-cap',
          revision: 1,
          saleAt: '2026-10-10T16:00:00Z',
          paymentMethod: 'Cash',
          buyerName: 'Orig',
          items: [
            { productId: 'p-a', immediateQty: 1, weOweQty: 0 },
            { productId: 'p-a', immediateQty: 1, weOweQty: 0 },
          ],
        },
      }),
    );
    setInput(desk.querySelector<HTMLInputElement>('input[data-product-id="p-a"][data-qty-kind="immediate"]')!, '3');
    editSubmit();
    expect(desk.querySelector('[data-sales-desk-error]')!.textContent).toContain(
      'A Kernel immediate quantity (3) exceeds remaining allocation (2)',
    );
    desk.remove();
  });

  it('renders 5 finalization summary tiles with overrides and Open We Owe variants', () => {
    const cents = mountFinalization(finalizationConfig({ openWeOweCents: 1250, confirmedMinutes: 95 }));
    expect(cents.querySelectorAll('.kw-fin-tiles .kw-fin-tile')).toHaveLength(5);
    expect(cents.querySelector('[data-fin-tile="Open We Owe"]')!.textContent).toContain('$12.50');
    expect(cents.querySelector('[data-fin-tile="Confirmed Minutes"]')!.textContent).toContain('95');

    const count = mountFinalization(finalizationConfig({ openWeOweCount: 4, status: 'SCHEDULED' }));
    expect(count.querySelector('[data-fin-tile="Open We Owe"]')!.textContent).toContain('4');
    expect(count.querySelector('[data-fin-tile="Confirmed Minutes"]')!.textContent).toContain('180');
    expect(count.querySelectorAll('button[type="submit"]')).toHaveLength(0);
    expect(count.querySelector('.kw-callout--info')!.textContent).toContain('Finalization opens once the Show & Sell ends.');
  });

  it('computes live return variance, toggles variance reason visibility, and sends returnLines varianceReason', async () => {
    const fin = mountFinalization(
      finalizationConfig({
        wholePoolCents: 9000,
        returnProducts: [
          { productId: 'p-1', productName: 'Classic Corn', allocatedQty: 10, soldImmediateQty: 4, expectedReturnQty: 6, actualReturnQty: 6 },
        ],
      }),
    );
    expect(fin.querySelector('th')!.textContent).toBe('Product');
    const headers = Array.from(fin.querySelectorAll('thead th'));
    const roundingTh = headers.find((h) => h.textContent === 'Rounding Cents')!;
    expect(roundingTh.hasAttribute('hidden')).toBe(true);
    expect(fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="avery"]')!.closest('td')!.hidden).toBe(true);

    const actualInput = fin.querySelector<HTMLInputElement>('input[data-return-product-id="p-1"]')!;
    const varianceCell = fin.querySelector<HTMLElement>('[data-variance-for="p-1"]')!;
    const reasonGroup = fin.querySelector<HTMLElement>('[data-variance-reason-group="p-1"]')!;
    const reasonInput = fin.querySelector<HTMLInputElement>('input[data-variance-reason-for="p-1"]')!;
    expect(varianceCell.textContent).toBe('0');
    expect(reasonGroup.hidden).toBe(true);
    expect(reasonInput.required).toBe(false);
    expect(reasonInput.getAttribute('data-variance-reason-for')).toBe('p-1');

    setInput(actualInput, '5');
    expect(varianceCell.textContent).toBe('-1');
    expect(reasonGroup.hidden).toBe(false);
    expect(reasonInput.required).toBe(true);

    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const form = fin.querySelector('form')!;
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('variance reason');
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Classic Corn');
    expect(fetchSpy).not.toHaveBeenCalled();

    setInput(reasonInput, '  Short one bag  ');
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect((fin as unknown as { submitting: boolean }).submitting).toBe(false));
    const negPayload = JSON.parse(String(fetchSpy.mock.calls[0][1]!.body));
    expect(negPayload.returnLines).toEqual([
      { productId: 'p-1', expectedReturnQty: 6, actualReturnQty: 5, varianceQty: -1, varianceReason: 'Short one bag' },
    ]);

    setInput(actualInput, '8');
    expect(varianceCell.textContent).toBe('2');
    expect(reasonGroup.hidden).toBe(false);

    setInput(actualInput, '6');
    expect(varianceCell.textContent).toBe('0');
    expect(reasonGroup.hidden).toBe(true);
    expect(reasonInput.required).toBe(false);
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(2));
    const zeroPayload = JSON.parse(String(fetchSpy.mock.calls[1][1]!.body));
    expect(zeroPayload.returnLines[0]).not.toHaveProperty('varianceReason');

    const prefilledFin = mountFinalization(
      finalizationConfig({
        isReopen: true,
        status: 'REOPENED',
        returnProducts: [
          {
            productId: 'p-1',
            productName: 'Classic Corn',
            allocatedQty: 8,
            soldImmediateQty: 2,
            expectedReturnQty: 6,
            actualReturnQty: 5,
            varianceReason: 'Prior crushed bag',
          },
        ],
      }),
    );
    const prefilledReason = prefilledFin.querySelector<HTMLInputElement>('input[data-variance-reason-for="p-1"]')!;
    expect(prefilledReason.value).toBe('Prior crushed bag');
    expect(prefilledReason.required).toBe(true);
    prefilledFin.remove();
  });

  it('hides nothing when unassignedCents override is positive and validates sum <= unassignedCents on draft and finalize', async () => {
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch');
    const fin = mountFinalization(finalizationConfig({ unassignedCents: 7 }));
    const roundingTh = Array.from(fin.querySelectorAll('thead th')).find((h) => h.textContent === 'Rounding Cents')!;
    expect(roundingTh.hasAttribute('hidden')).toBe(false);
    expect(fin.querySelector('[data-unassigned-cents]')!.textContent).toBe('Unassigned cents: 7');

    const blake = fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!;
    setInput(blake, '8');
    fin.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.click();
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Rounding assignments cannot exceed unassigned cents.');
    expect(fetchSpy).not.toHaveBeenCalled();

    fin.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Rounding assignments cannot exceed unassigned cents.');
    expect(fetchSpy).not.toHaveBeenCalled();

    setInput(blake, '7');
    expect(fin.querySelector<HTMLButtonElement>('button[type="submit"]')!.disabled).toBe(false);
    setInput(blake, 'abc');
    fin.querySelector<HTMLButtonElement>('[data-save-rounding-draft]')!.click();
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Enter whole numbers (0 or greater) for all rounding quantities.');
  });

  it('restores roundingDraftByProfileId on reopen status', () => {
    const fin = mountFinalization(
      finalizationConfig({ status: 'REOPENED', isReopen: true, roundingDraftByProfileId: { avery: 1 } }),
    );
    expect(fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="avery"]')!.value).toBe('1');
    expect(fin.querySelector<HTMLInputElement>('input[data-rounding-profile-id="blake"]')!.value).toBe('0');
  });

  it('renders full Approved Snapshot card and modal Reopen dialog with native and fallback open/close', async () => {
    const fin = mountFinalization(
      finalizationConfig({
        status: 'FINALIZED',
        unitTimezone: 'America/Denver',
        approvedFinalizationVersion: 3,
        openWeOweCents: 500,
        approvedSnapshot: {
          wholePoolCents: 54321,
          approvedBy: 'Dana Lead',
          approvedByAccountId: 'acct-9',
          approvedAt: '2026-07-15T18:30:00.000Z',
          cash: {
            calculatedExpectedCashCents: 25000,
            manualAdjustmentCents: -500,
            adjustmentReason: 'Starting till',
            adjustedExpectedCashCents: 24500,
            actualCashCents: 24000,
            discrepancyCents: -500,
            discrepancyExplanation: 'Short change',
          },
          returnLines: [
            { productId: 'p-1', productName: 'Choc', expectedReturnQty: 4, actualReturnQty: 3, varianceQty: -1, varianceReason: 'Short' },
            { productId: 'p-2' },
            {},
          ],
          credits: [
            { profileId: 'avery', displayName: 'Avery', actualMinutes: 60, baseAmountCents: 30000, roundingCents: 1, amountCents: 30001 },
            { profileId: 'blake', baseAmountCents: 12000 },
            {},
          ],
          warnings: [{ message: 'Later event reduced' }, { code: 'SOME_CODE' }, {}],
        },
      }),
    );
    const card = fin.querySelector<HTMLElement>('.kw-snapshot-card')!;
    expect(card).not.toBeNull();
    expect(card.textContent).toContain('Approved snapshot version 3.');
    expect(card.textContent).toContain('Approved by Dana Lead at Jul 15, 2026, 12:30 PM MDT');
    expect(card.textContent).not.toContain('Whole-Event Pool: $543.21');
    expect(Array.from(card.querySelectorAll('h4.kw-subtitle2')).map((h) => h.textContent)).toEqual([
      'Cash Reconciliation',
      'Return Reconciliation',
      'Scout Credits',
    ]);
    const cashTable = card.querySelector('[aria-label="Approved snapshot cash reconciliation table"]')!;
    expect(cashTable.querySelector('table')!.classList.contains('kw-table--stack-mobile')).toBe(true);
    const cashCells = Array.from(cashTable.querySelectorAll('tbody tr')).map((tr) =>
      Array.from(tr.querySelectorAll('td')).map((td) => [td.getAttribute('data-label'), td.textContent]),
    );
    expect(cashCells[0]).toEqual([
      ['Cash Line', 'Calculated Expected Cash'],
      ['Amount', '$250.00'],
      ['Reason / Notes', '—'],
    ]);
    const returnTable = card.querySelector('[aria-label="Approved snapshot return lines table"]')!;
    const returnRows = Array.from(returnTable.querySelectorAll('tbody tr'));
    expect(returnRows[1].querySelectorAll('td')[4].textContent).toBe('—');
    expect(returnRows[1].querySelectorAll('td')[4].getAttribute('data-label')).toBe('Variance Reason');
    expect(card.textContent).toContain('Starting till');
    expect(card.textContent).toContain('Short change');
    expect(card.textContent).toContain('Short');
    expect(card.textContent).toContain('Avery');
    expect(fin.querySelectorAll('.kw-snapshot-warnings .kw-callout')).toHaveLength(3);
    expect(card.querySelectorAll('thead')).toHaveLength(3);
    const creditHeaders = Array.from(fin.querySelector('[aria-label="Approved snapshot credit table"]')!.querySelectorAll('th')).map((h) => h.textContent);
    expect(creditHeaders).toEqual(['Scout', 'Minutes', 'Base', 'Rounding', 'Total']);
    expect(fin.querySelector(':scope > form')).toBeNull();
    expect(fin.querySelectorAll('form')).toHaveLength(1);

    const dialog = fin.querySelector<HTMLDialogElement>('dialog.kw-dialog')!;
    expect(dialog.getAttribute('role')).toBe('dialog');
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(dialog.open).toBe(false);
    const opener = fin.querySelector<HTMLButtonElement>('[data-open-reopen-dialog]')!;
    expect(opener.textContent).toBe('Reopen Event');
    opener.click();
    expect(dialog.hasAttribute('open')).toBe(true);
    fin.querySelector<HTMLButtonElement>('[data-close-reopen-dialog]')!.click();
    expect(dialog.hasAttribute('open')).toBe(false);

    const showModalMock = vi.fn(function (this: HTMLDialogElement) { this.setAttribute('open', ''); });
    const closeMock = vi.fn(function (this: HTMLDialogElement) { this.removeAttribute('open'); });
    Object.defineProperty(dialog, 'showModal', { value: showModalMock, configurable: true });
    Object.defineProperty(dialog, 'close', { value: closeMock, configurable: true });
    opener.click();
    expect(showModalMock).toHaveBeenCalledTimes(1);
    fin.querySelector<HTMLButtonElement>('[data-close-reopen-dialog]')!.click();
    expect(closeMock).toHaveBeenCalledTimes(1);
    opener.click();
    fin.querySelector<HTMLButtonElement>('[data-close-reopen-icon]')!.click();
    expect(closeMock).toHaveBeenCalledTimes(2);

    opener.click();
    const form = fin.querySelector<HTMLFormElement>('form[data-reopen-form]')!;
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fin.querySelector('[data-finalization-error]')!.textContent).toContain('Enter a reason');
    setInput(fin.querySelector<HTMLTextAreaElement>('#kw-reopen-reason')!, 'Audit reopen');
    const fetchSpy = vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    expect(JSON.parse(String(fetchSpy.mock.calls[0][1]!.body)).reason).toBe('Audit reopen');
  });

  it('renders Approved Snapshot fallbacks for missing fields, invalid timestamps, and REOPENED with snapshot', () => {
    const noFields = mountFinalization(
      finalizationConfig({
        status: 'REOPENED',
        unitTimezone: undefined,
        approvedFinalizationVersion: undefined,
        approvedSnapshot: { approvedAt: '2026-07-15T18:30:00.000Z' },
      }),
    );
    expect(noFields.querySelector('.kw-snapshot-card')!.textContent).toContain('Unknown approver');
    expect(noFields.querySelector('.kw-snapshot-card')!.textContent).toContain('at 2026-07-15T18:30:00.000Z');

    const badTz = mountFinalization(
      finalizationConfig({
        status: 'FINALIZED',
        unitTimezone: 'Bad/Zone',
        approvedSnapshot: { approvedByAccountId: 'acct-7', approvedAt: '2026-07-15T18:30:00.000Z' },
      }),
    );
    expect(badTz.querySelector('.kw-snapshot-card')!.textContent).toContain('Approved by acct-7 at 2026-07-15T18:30:00.000Z');

    const badIso = mountFinalization(
      finalizationConfig({
        status: 'FINALIZED',
        unitTimezone: 'America/Denver',
        approvedSnapshot: { approvedAt: 'not-a-date' },
      }),
    );
    expect(badIso.querySelector('.kw-snapshot-card')!.textContent).toContain('at not-a-date');

    const emptyIso = mountFinalization(
      finalizationConfig({
        status: 'FINALIZED',
        unitTimezone: 'America/New_York',
        approvedSnapshot: { approvedAt: '' },
      }),
    );
    expect(emptyIso.querySelector('.kw-snapshot-card')!.textContent).toContain('at —');

    const fallbackReturns = mountFinalization(
      finalizationConfig({
        status: 'FINALIZED',
        approvedSnapshot: { returnLines: undefined },
      }),
    );
    const fallbackReason = fallbackReturns
      .querySelector('[aria-label="Approved snapshot return lines table"] tbody tr td:last-child')!;
    expect(fallbackReason.textContent).toBe('—');
  });

  it('renders Keep Sale void cancel action, scrolls confirm box into view, formats split tiles and stacks tables', () => {
    const desk = mountSalesDesk(salesConfig({ weOweEnabled: false }));
    const productsTable = desk.querySelector('.kw-sales-desk__products table')!;
    expect(productsTable.classList.contains('kw-table--stack-mobile')).toBe(true);
    const productRowLabels = Array.from(productsTable.querySelectorAll('tbody tr')[0].querySelectorAll('td')).map(
      (td) => td.getAttribute('data-label'),
    );
    expect(productRowLabels).toEqual(['Product', 'Price', 'Immediate Qty', 'Subtotal']);

    const voidBtn = createVoidTriggerButton({
      'data-show-and-sell-id': 'EVENT#ev-1',
      'data-sale-id': 'SALE#keep-1',
      'data-void-url': '/api/v1/show-and-sells/EVENT%23ev-1/sales/SALE%23keep-1/void',
    });
    const confirmBox = desk.querySelector<HTMLFormElement>('form[data-void-confirm-box]')!;
    const cancelBtn = confirmBox.querySelector<HTMLButtonElement>('[data-cancel-void-sale]')!;
    expect(cancelBtn.className).toBe('kw-btn kw-btn--text kw-btn--sm');
    expect(cancelBtn.textContent).toBe('Keep Sale');

    const scrollSpy = vi.fn();
    confirmBox.scrollIntoView = scrollSpy;
    voidBtn.click();
    expect(scrollSpy).toHaveBeenCalledWith({ block: 'nearest' });
    expect(confirmBox.hidden).toBe(false);
    cancelBtn.click();
    expect(confirmBox.hidden).toBe(true);

    Object.defineProperty(confirmBox, 'scrollIntoView', { value: undefined, configurable: true });
    voidBtn.click();
    expect(confirmBox.hidden).toBe(false);

    const bareDesk = mountSalesDesk(salesConfig({ showAndSellId: 'event-plain' }));
    const bareVoidBtn = document.createElement('button');
    bareVoidBtn.setAttribute('data-void-sale', '');
    bareVoidBtn.setAttribute('data-show-and-sell-id', 'event-plain');
    bareVoidBtn.setAttribute('data-sale-id', 'sale-plain');
    bareVoidBtn.setAttribute('data-void-url', '/api/v1/show-and-sells/event-plain/sales/sale-plain/void');
    bareDesk.appendChild(bareVoidBtn);
    bareVoidBtn.click();
    expect(bareDesk.querySelector<HTMLFormElement>('form[data-void-confirm-box]')!.hidden).toBe(false);

    const timeWorked = mountFinalization(finalizationConfig({ splitMethod: 'TIME_WORKED' }));
    expect(timeWorked.querySelector('[data-fin-tile="Split Method"]')!.textContent).toBe('Split MethodTime Worked');
    const returnTable = timeWorked.querySelector('[aria-label="Return reconciliation table"]')!;
    expect(returnTable.querySelector('table')!.classList.contains('kw-table--stack-mobile')).toBe(true);
    expect(Array.from(returnTable.querySelectorAll('tbody tr')[0].querySelectorAll('td')).map((td) => td.getAttribute('data-label'))).toEqual([
      'Product',
      'Expected Return',
      'Actual Return',
      'Variance',
      'Variance Reason',
    ]);
    const roundingTable = timeWorked.querySelector('[aria-label="Credit split preview table"]')!;
    expect(roundingTable.querySelector('table')!.classList.contains('kw-table--stack-mobile')).toBe(true);
    expect(Array.from(roundingTable.querySelectorAll('tbody tr')[0].querySelectorAll('td')).map((td) => td.getAttribute('data-label'))).toEqual([
      'Scout',
      'Minutes',
      'Base Share',
      'Rounding Cents',
      'Final Share',
    ]);
  });
});
