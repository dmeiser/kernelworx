import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import htmx from 'htmx.org';
import { installFormInteractions } from './formInteractions';
import * as router from './router';

vi.mock('htmx.org', () => ({
  default: {
    ajax: vi.fn().mockResolvedValue(undefined),
    trigger: vi.fn(),
    config: {},
  },
}));

describe('shell/formInteractions', () => {
  let cleanup: () => void;

  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    document.body.innerHTML = '';
    window.history.replaceState({}, '', '/home');
    cleanup = installFormInteractions();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('gates Create Campaign submit on required fields and enables Campaign Settings submit on change', () => {
    document.body.innerHTML = `
      <div id="kw-create-campaign-page">
        <form>
          <select name="profileId"><option value="p1">P1</option></select>
          <select name="catalogId"><option value="">None</option><option value="c1">C1</option></select>
          <input name="campaignName" value="">
          <input name="campaignYear" value="2026">
          <button type="submit" disabled>Create Campaign</button>
        </form>
      </div>
      <div id="kw-campaign-settings-page">
        <form>
          <input name="campaignName" value="Old">
          <button type="submit" disabled>Save Changes</button>
        </form>
      </div>
    `;
    const createSubmit = document.querySelector<HTMLButtonElement>('#kw-create-campaign-page button[type="submit"]')!;
    const catalog = document.querySelector<HTMLSelectElement>('select[name="catalogId"]')!;
    const name = document.querySelector<HTMLInputElement>('#kw-create-campaign-page input[name="campaignName"]')!;
    catalog.value = 'c1';
    catalog.dispatchEvent(new Event('change', { bubbles: true }));
    expect(createSubmit.disabled).toBe(true);
    name.value = 'Fall Sale';
    name.dispatchEvent(new Event('input', { bubbles: true }));
    expect(createSubmit.disabled).toBe(false);

    const settingsInput = document.querySelector<HTMLInputElement>('#kw-campaign-settings-page input')!;
    const settingsSubmit = document.querySelector<HTMLButtonElement>(
      '#kw-campaign-settings-page button[type="submit"]',
    )!;
    settingsInput.value = 'New';
    settingsInput.dispatchEvent(new Event('input', { bubbles: true }));
    expect(settingsSubmit.disabled).toBe(false);
  });

  it('toggles accordion panels and gates public settings Enable button', () => {
    document.body.innerHTML = `
      <div class="kw-accordion">
        <button type="button" class="kw-accordion-trigger" aria-expanded="false" aria-controls="panel-1">Unit</button>
        <div id="panel-1" hidden>Details</div>
      </div>
      <div id="kw-public-settings-section">
        <form>
          <input type="checkbox" name="paymentAckAccepted">
          <input type="checkbox" name="disclosureAckAccepted">
          <input type="checkbox" name="allowedPaymentMethods" value="Cash">
          <button type="submit" name="action" value="enable" disabled>Enable</button>
          <button type="submit" name="action" value="disable" disabled>Disable</button>
        </form>
      </div>
    `;
    const trigger = document.querySelector<HTMLButtonElement>('.kw-accordion-trigger')!;
    const panel = document.getElementById('panel-1')!;
    trigger.click();
    expect(trigger.getAttribute('aria-expanded')).toBe('true');
    expect(panel.hidden).toBe(false);
    trigger.click();
    expect(panel.hidden).toBe(true);

    const enableBtn = document.querySelector<HTMLButtonElement>('button[value="enable"]')!;
    const boxes = document.querySelectorAll<HTMLInputElement>('#kw-public-settings-section input[type="checkbox"]');
    boxes[0].checked = true;
    boxes[0].dispatchEvent(new Event('change', { bubbles: true }));
    expect(enableBtn.disabled).toBe(true);
    boxes[1].checked = true;
    boxes[2].checked = true;
    boxes[2].dispatchEvent(new Event('change', { bubbles: true }));
    expect(enableBtn.disabled).toBe(false);
  });

  it('adds, recalculates, and removes order line items in integer cents', () => {
    document.body.innerHTML = `
      <div id="kw-order-editor-page">
        <button type="button" data-add-line-item>Add Product</button>
        <table>
          <tbody data-line-items-body>
            <tr data-line-item-row>
              <td>
                <input type="hidden" name="lineItemId" value="li-1">
                <select name="productId">
                  <option value=""></option>
                  <option value="p1" data-price-cents="1050">Caramel</option>
                  <option value="p2" data-price-cents="1500">Cheese</option>
                </select>
              </td>
              <td><input name="quantity" type="number" value="2"></td>
              <td>—</td>
              <td>$0.00</td>
              <td><button type="button" data-remove-line-item disabled>Remove</button></td>
            </tr>
          </tbody>
        </table>
        <h6>Total: $0.00</h6>
      </div>
    `;
    const select0 = document.querySelector<HTMLSelectElement>('select[name="productId"]')!;
    select0.value = 'p1';
    select0.dispatchEvent(new Event('change', { bubbles: true }));
    expect(document.querySelector('h6')?.textContent).toBe('Total: $21.00');

    document.querySelector<HTMLButtonElement>('[data-add-line-item]')!.click();
    const rows = document.querySelectorAll<HTMLTableRowElement>('tr[data-line-item-row]');
    expect(rows).toHaveLength(2);
    expect(rows[1].querySelector('input[name="lineItemId"]')).toBeNull();
    const select1 = rows[1].querySelector<HTMLSelectElement>('select[name="productId"]')!;
    select1.value = 'p2';
    select1.dispatchEvent(new Event('change', { bubbles: true }));
    expect(document.querySelector('h6')?.textContent).toBe('Total: $36.00');

    rows[1].querySelector<HTMLButtonElement>('[data-remove-line-item]')!.click();
    expect(document.querySelectorAll('tr[data-line-item-row]')).toHaveLength(1);
    expect(document.querySelector('h6')?.textContent).toBe('Total: $21.00');
  });

  it('adds and removes catalog dialog product rows and renumbers controls', () => {
    document.body.innerHTML = `
      <dialog id="cat-dlg">
        <div data-product-list>
          <button type="button" data-add-product-row="cat-dlg">Add Product</button>
          <div data-product-row>
            <input type="hidden" name="productId" value="orig">
            <div class="kw-row kw-row--between"><h6 class="kw-subtitle2">Product 1</h6></div>
            <div class="kw-field kw-field--floating kw-field--filled">
              <label for="cat-dlg-pname-1">Product Name</label>
              <input id="cat-dlg-pname-1" name="productName" value="Popcorn">
            </div>
            <div class="kw-field"><label for="cat-dlg-pdesc-1">Desc</label><textarea id="cat-dlg-pdesc-1" name="description">Yum</textarea></div>
            <div class="kw-field"><label for="cat-dlg-pprice-1">Price</label><input id="cat-dlg-pprice-1" name="price" value="10"></div>
          </div>
        </div>
      </dialog>
    `;
    document.querySelector<HTMLButtonElement>('[data-add-product-row]')!.click();
    let rows = document.querySelectorAll('[data-product-row]');
    expect(rows).toHaveLength(2);
    expect(rows[1].querySelector('h6.kw-subtitle2')?.textContent).toBe('Product 2');
    expect(rows[1].querySelector<HTMLInputElement>('[name="productName"]')?.value).toBe('');
    expect(rows[1].querySelector('input[name="productId"]')).toBeNull();
    expect(rows[0].querySelector('[aria-label="Remove product 1"]')).not.toBeNull();

    rows[1].querySelector<HTMLButtonElement>('[aria-label="Remove product 2"]')!.click();
    rows = document.querySelectorAll('[data-product-row]');
    expect(rows).toHaveLength(1);
    expect(rows[0].querySelector('[data-remove-product-row]')).toBeNull();
  });

  it('handles public order totals, payment QR mount, no-email confirm dialog, admin delete refresh, redirect, copy, and read-only toggle', async () => {
    document.body.innerHTML = `
      <form data-public-order-form>
        <input id="kw-po-email" type="email" value="">
        <div data-testid="product-row-p1" data-price-cents="1250"><input type="number" name="qty_p1" value="0"></div>
        <p data-testid="order-total">Estimated total: $0.00</p>
        <input type="radio" name="paymentMethod" value="Venmo" data-qr-url="http://localhost:4566/qr.png">
        <div id="kw-public-payment-qr-slot"></div>
        <dialog id="kw-no-email-dialog">
          <button type="button" data-testid="no-email-go-back">Go back</button>
          <button type="button" data-testid="no-email-continue">Continue</button>
        </dialog>
      </form>
      <div id="kw-admin-tab-panel"></div>
      <dialog id="del-cat-1" open><button type="button" data-admin-catalog-delete="del-cat-1">Delete</button></dialog>
      <div id="kw-scouts-page"><input id="show-read-only-switch" type="checkbox"></div>
      <button type="button" data-copy-value="INVITE123">Copy</button>
    `;
    const qty = document.querySelector<HTMLInputElement>('input[name="qty_p1"]')!;
    qty.value = '3';
    qty.dispatchEvent(new Event('input', { bubbles: true }));
    expect(document.querySelector('[data-testid="order-total"]')?.textContent).toBe('Estimated total: $37.50');

    const radio = document.querySelector<HTMLInputElement>('input[name="paymentMethod"]')!;
    radio.checked = true;
    radio.dispatchEvent(new Event('change', { bubbles: true }));
    expect(document.querySelector('#kw-public-payment-qr-slot kw-qr-payment')?.getAttribute('data-method-name')).toBe(
      'Venmo',
    );

    const form = document.querySelector<HTMLFormElement>('form[data-public-order-form]')!;
    const issueSpy = vi.fn();
    const confirmEvt = new CustomEvent('htmx:confirm', {
      bubbles: true,
      cancelable: true,
      detail: { issueRequest: issueSpy },
    });
    form.dispatchEvent(confirmEvt);
    expect(confirmEvt.defaultPrevented).toBe(true);
    expect(document.getElementById('kw-no-email-dialog')?.hasAttribute('open')).toBe(true);
    document.querySelector<HTMLButtonElement>('[data-testid="no-email-go-back"]')!.click();
    expect(issueSpy).not.toHaveBeenCalled();

    const confirmEvt2 = new CustomEvent('htmx:confirm', {
      bubbles: true,
      cancelable: true,
      detail: { issueRequest: issueSpy },
    });
    form.dispatchEvent(confirmEvt2);
    document.querySelector<HTMLButtonElement>('[data-testid="no-email-continue"]')!.click();
    expect(issueSpy).toHaveBeenCalledWith(true);

    const delBtn = document.querySelector<HTMLButtonElement>('[data-admin-catalog-delete]')!;
    delBtn.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { xhr: { status: 204 } } }));
    expect(document.getElementById('del-cat-1')?.hasAttribute('open')).toBe(false);
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/admin/catalogs', expect.anything());

    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    document.querySelector<HTMLButtonElement>('[data-copy-value]')!.click();
    expect(writeText).toHaveBeenCalledWith('INVITE123');

    const toggle = document.getElementById('show-read-only-switch') as HTMLInputElement;
    toggle.checked = true;
    toggle.dispatchEvent(new Event('change', { bubbles: true }));
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/profiles?showReadOnlyProfiles=true', expect.anything());

    const navSpy = vi.spyOn(router, 'navigate').mockImplementation(() => {});
    const host = document.createElement('div');
    host.setAttribute('data-redirect-to', '/scouts');
    host.setAttribute('data-redirect-after-ms', '500');
    document.body.appendChild(host);
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: host } }));
    vi.advanceTimersByTime(500);
    expect(navSpy).toHaveBeenCalledWith('/scouts', true);
  });
});
