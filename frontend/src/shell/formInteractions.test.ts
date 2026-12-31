// cspell:ignore pdesc pprice
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import htmx from 'htmx.org';
import * as urlSafety from '../lib/urlSafety';
import { installFormInteractions } from './formInteractions';
import * as bridge from './htmxBridge';
import * as router from './router';
import * as toast from './toast';

vi.mock('htmx.org', () => ({
  default: {
    ajax: vi.fn().mockResolvedValue(undefined),
    trigger: vi.fn(),
    process: vi.fn(),
    config: {},
  },
}));

describe('shell/formInteractions', () => {
  let cleanup: () => void;
  const origClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');

  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    document.body.innerHTML = '';
    window.history.replaceState({}, '', '/home');
    cleanup = installFormInteractions();
  });

  afterEach(() => {
    cleanup();
    if (origClipboard) {
      Object.defineProperty(navigator, 'clipboard', origClipboard);
    } else {
      delete (navigator as unknown as Record<string, unknown>).clipboard;
    }
    document.body.innerHTML = '';
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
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
    const accordion = trigger.closest('.kw-accordion')!;
    const panel = document.getElementById('panel-1')!;
    trigger.click();
    expect(trigger.getAttribute('aria-expanded')).toBe('true');
    expect(accordion.getAttribute('data-open')).toBe('true');
    expect(panel.hidden).toBe(false);
    trigger.click();
    expect(accordion.getAttribute('data-open')).toBe('false');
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
                <div class="kw-select-sizer">
                  <select name="productId">
                    <option value=""></option>
                    <option value="p1" data-price-cents="1050">Caramel</option>
                    <option value="p2" data-price-cents="1500">Cheese</option>
                  </select>
                </div>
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
    const sizer0 = document.querySelector<HTMLElement>('.kw-select-sizer')!;
    const select0 = document.querySelector<HTMLSelectElement>('select[name="productId"]')!;
    select0.value = 'p1';
    select0.dispatchEvent(new Event('change', { bubbles: true }));
    expect(sizer0.getAttribute('data-selected-label')).toBe('Caramel');
    expect(document.querySelector('h6')?.textContent).toBe('Total: $21.00');

    document.querySelector<HTMLButtonElement>('[data-add-line-item]')!.click();
    const rows = document.querySelectorAll<HTMLTableRowElement>('tr[data-line-item-row]');
    expect(rows).toHaveLength(2);
    const clonedId = rows[1].querySelector<HTMLInputElement>('input[name="lineItemId"]');
    expect(clonedId).not.toBeNull();
    expect(clonedId?.value).toBe('');
    const sizer1 = rows[1].querySelector<HTMLElement>('.kw-select-sizer')!;
    expect(sizer1.getAttribute('data-selected-label')).toBe('');
    const select1 = rows[1].querySelector<HTMLSelectElement>('select[name="productId"]')!;
    select1.value = 'p2';
    select1.dispatchEvent(new Event('change', { bubbles: true }));
    expect(sizer1.getAttribute('data-selected-label')).toBe('Cheese');
    expect(document.querySelector('h6')?.textContent).toBe('Total: $36.00');

    rows[1].querySelector<HTMLButtonElement>('[data-remove-line-item]')!.click();
    expect(document.querySelectorAll('tr[data-line-item-row]')).toHaveLength(1);
    expect(document.querySelector('h6')!.textContent).toBe('Total: $21.00');
  });

  it('handles missing select sizers, removed selects, and empty option lists', () => {
    document.body.innerHTML = `
      <div id="kw-order-editor-page">
        <table>
          <tbody data-line-items-body>
            <tr data-line-item-row>
              <td><select name="productId"></select></td>
              <td><input name="quantity" type="number" value="1"></td>
              <td></td><td></td><td></td>
            </tr>
            <tr data-line-item-row>
              <td><div class="kw-select-sizer"><select name="productId"></select></div></td>
              <td><input name="quantity" type="number" value="1"></td>
              <td></td><td></td><td></td>
            </tr>
          </tbody>
        </table>
      </div>
    `;
    const rows = document.querySelectorAll<HTMLTableRowElement>('tr[data-line-item-row]');
    const bareSelect = rows[0].querySelector<HTMLSelectElement>('select[name="productId"]')!;
    bareSelect.dispatchEvent(new Event('change', { bubbles: true }));
    bareSelect.remove();
    rows[0]
      .querySelector<HTMLInputElement>('input[name="quantity"]')!
      .dispatchEvent(new Event('input', { bubbles: true }));
    const emptySizer = rows[1].querySelector<HTMLElement>('.kw-select-sizer')!;
    emptySizer
      .querySelector<HTMLSelectElement>('select[name="productId"]')!
      .dispatchEvent(new Event('change', { bubbles: true }));
    expect(emptySizer.getAttribute('data-selected-label')).toBe('');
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
    const clonedProductId = rows[1].querySelector<HTMLInputElement>('input[name="productId"]');
    expect(clonedProductId).not.toBeNull();
    expect(clonedProductId?.value).toBe('');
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
    const adminPanel = document.getElementById('kw-admin-tab-panel')!;
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('catalog refresh failed'));
    delBtn.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { xhr: { status: 204 } } }));
    expect(document.getElementById('del-cat-1')?.hasAttribute('open')).toBe(false);
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/admin/catalogs', {
      target: adminPanel,
      source: adminPanel,
      swap: 'innerHTML',
    });

    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    document.querySelector<HTMLButtonElement>('[data-copy-value]')!.click();
    expect(writeText).toHaveBeenCalledWith('INVITE123');

    const toggle = document.getElementById('show-read-only-switch') as HTMLInputElement;
    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    toggle.checked = true;
    toggle.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/profiles?showReadOnlyProfiles=true', expect.anything()),
    );

    const navSpy = vi.spyOn(router, 'navigate').mockImplementation(() => {});
    const host = document.createElement('div');
    host.setAttribute('data-redirect-to', '/scouts');
    host.setAttribute('data-redirect-after-ms', '500');
    document.body.appendChild(host);
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: host } }));
    vi.advanceTimersByTime(500);
    expect(navSpy).toHaveBeenCalledWith('/scouts', true);
  });

  it('covers submit gate, accordion, and order editor fallback branches', () => {
    document.body.innerHTML = `
      <div id="kw-create-campaign-page">
        <form>
          <input name="profileId" value="p1">
          <input name="catalogId" value="c1">
        </form>
      </div>
      <div id="kw-campaign-settings-page">
        <form><input name="x" value="1"></form>
      </div>
      <div id="kw-public-settings-section">
        <form>
          <input type="checkbox" name="disclosureAckAccepted" checked>
          <button type="submit" name="action" value="enable" disabled>Enable</button>
          <button type="submit" name="action" value="disable">Disable</button>
        </form>
      </div>
      <button type="button" class="kw-accordion-trigger" aria-controls="">No panel</button>
      <button type="button" class="kw-accordion-trigger" aria-controls="missing-panel">Missing</button>
      <div id="kw-order-editor-page">
        <button type="button" data-add-line-item>Add</button>
        <button type="button" data-remove-line-item>Orphan remove</button>
        <table>
          <tbody data-line-items-body>
            <tr data-line-item-row>
              <td><select name="productId"><option value="p1" data-price-cents="bad">Bad</option></select></td>
              <td><input name="quantity" value=""></td>
              <td><button type="button" data-remove-line-item>Remove</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    `;
    document.querySelector('#kw-create-campaign-page input')!.dispatchEvent(new Event('input', { bubbles: true }));
    document.querySelector('#kw-campaign-settings-page input')!.dispatchEvent(new Event('input', { bubbles: true }));
    const enableBtn = document.querySelector<HTMLButtonElement>('button[value="enable"]')!;
    const disableBtn = document.querySelector<HTMLButtonElement>('button[value="disable"]')!;
    const disc = document.querySelector<HTMLInputElement>('input[name="disclosureAckAccepted"]')!;
    disc.dispatchEvent(new Event('change', { bubbles: true }));
    expect(enableBtn.disabled).toBe(true);

    disableBtn.disabled = true;
    disc.dispatchEvent(new Event('change', { bubbles: true }));
    expect(enableBtn.disabled).toBe(true);

    const paymentAck = document.createElement('input');
    paymentAck.type = 'checkbox';
    paymentAck.name = 'paymentAckAccepted';
    paymentAck.checked = false;
    disc.before(paymentAck);
    paymentAck.dispatchEvent(new Event('change', { bubbles: true }));
    expect(enableBtn.disabled).toBe(true);

    document.body.innerHTML +=
      '<div id="kw-create-campaign-page-2"></div><form id="bare-create"><button type="submit">Go</button></form>';
    const createWrap = document.getElementById('kw-create-campaign-page')!;
    const noSubmitForm = createWrap.querySelector('form')!;
    const submitBtn = document.createElement('button');
    submitBtn.type = 'submit';
    noSubmitForm.appendChild(submitBtn);
    noSubmitForm.querySelector('input')!.dispatchEvent(new Event('input', { bubbles: true }));
    expect(submitBtn.disabled).toBe(true);

    for (const btn of document.querySelectorAll<HTMLButtonElement>('.kw-accordion-trigger')) {
      btn.click();
    }

    const orderBody = document.querySelector('[data-line-items-body]')!;
    const orphanRemove = document.querySelector<HTMLButtonElement>('#kw-order-editor-page > [data-remove-line-item]')!;
    orphanRemove.click();
    orderBody.querySelector<HTMLButtonElement>('[data-remove-line-item]')!.click();
    expect(orderBody.querySelectorAll('tr')).toHaveLength(1);

    document.querySelector<HTMLButtonElement>('[data-add-line-item]')!.click();
    const rows = orderBody.querySelectorAll('tr');
    expect(rows).toHaveLength(2);
    rows[1].querySelector('select')?.remove();
    rows[1].querySelector('input')?.remove();
    rows[1].querySelector('[data-remove-line-item]')?.remove();
    rows[0]
      .querySelector<HTMLInputElement>('input[name="quantity"]')!
      .dispatchEvent(new Event('input', { bubbles: true }));

    const editorPage = document.getElementById('kw-order-editor-page')!;
    const totalHeading = document.createElement('h6');
    totalHeading.textContent = 'Total: $99.00';
    const customerName = document.createElement('input');
    customerName.name = 'customerName';
    editorPage.append(totalHeading, customerName);
    customerName.dispatchEvent(new Event('input', { bubbles: true }));
    expect(totalHeading.textContent).toBe('Total: $99.00');

    orderBody.remove();
    document.querySelector<HTMLButtonElement>('[data-add-line-item]')!.click();
    document.getElementById('kw-order-editor-page')!.dispatchEvent(new Event('input', { bubbles: true }));

    const noPage = document.createElement('div');
    document.body.appendChild(noPage);
    document.dispatchEvent(new Event('click', { bubbles: true }));
    document.dispatchEvent(new Event('input', { bubbles: true }));
    document.dispatchEvent(new CustomEvent('htmx:confirm', { bubbles: true }));
    document.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true }));
  });

  it('covers catalog row renumbering, missing elements, and public order dialog branches', async () => {
    document.body.innerHTML = `
      <dialog id="cat-dlg">
        <div data-product-list>
          <button type="button" data-add-product-row="cat-dlg">Add</button>
          <button type="button" data-add-product-row="">Add bare</button>
          <div data-product-row>
            <div class="kw-row kw-row--between"><h6 class="kw-subtitle2">Product 1</h6></div>
            <div class="kw-field"><input name="productName" value="A"></div>
            <input name="description" value="B">
          </div>
        </div>
      </dialog>
      <button type="button" data-add-product-row="orphan">Orphan add</button>
      <button type="button" data-remove-product-row>Orphan remove</button>
      <div data-product-list>
        <div data-product-row>
          <button type="button" data-remove-product-row>Remove solo</button>
        </div>
      </div>
      <div id="non-dialog-list" data-product-list>
        <div data-product-row><button type="button" data-remove-product-row>R1</button></div>
        <div data-product-row><button type="button" data-remove-product-row>R2</button></div>
      </div>
    `;
    document.querySelector<HTMLButtonElement>('[data-add-product-row="cat-dlg"]')!.click();
    document.querySelector<HTMLButtonElement>('[data-add-product-row=""]')!.click();
    const dlgRows = document.querySelectorAll('#cat-dlg [data-product-row]');
    expect(dlgRows).toHaveLength(3);
    expect(dlgRows[1].querySelector('[data-remove-product-row]')?.getAttribute('aria-label')).toBe('Remove product 2');

    dlgRows[0].querySelector('h6.kw-subtitle2')?.remove();
    dlgRows[2].querySelector<HTMLButtonElement>('[data-remove-product-row]')!.click();
    expect(document.querySelectorAll('#cat-dlg [data-product-row]')).toHaveLength(2);

    document.querySelector<HTMLButtonElement>('[data-add-product-row="orphan"]')!.click();
    document.querySelector<HTMLButtonElement>('body > [data-remove-product-row]')!.click();
    document.querySelector<HTMLButtonElement>('[data-remove-product-row]')!.click();
    document.querySelectorAll<HTMLButtonElement>('#non-dialog-list [data-remove-product-row]')[1].click();
    expect(document.querySelectorAll('#non-dialog-list [data-product-row]')).toHaveLength(1);

    const catRow = document.querySelector('#cat-dlg [data-product-row]')!;
    catRow.querySelector('.kw-row.kw-row--between')?.remove();
    document.querySelector<HTMLButtonElement>('[data-add-product-row="cat-dlg"]')!.click();

    document.body.innerHTML = `
      <form data-public-order-form>
        <div data-testid="product-row-p1" data-price-cents="bad"><input type="number" name="qty_p1" value="2"></div>
        <div data-testid="product-row-p2"><input type="number" name="qty_p2" value="1"></div>
        <input type="radio" name="paymentMethod" value="Cash">
        <button type="button" data-testid="no-email-continue">Continue</button>
      </form>
      <button type="button" id="orphan-continue" data-testid="no-email-continue">Orphan</button>
      <button type="button" id="unrelated">Unrelated</button>
      <dialog id="dlg-modal">
        <button type="button" data-admin-catalog-delete="dlg-modal">Del</button>
      </dialog>
      <button type="button" data-admin-catalog-delete="">Empty del</button>
      <button type="button" data-copy-value="">Empty copy</button>
      <input id="show-read-only-switch" type="checkbox">
    `;
    const qty = document.querySelector<HTMLInputElement>('input[name="qty_p1"]')!;
    qty.dispatchEvent(new Event('input', { bubbles: true }));
    const radio = document.querySelector<HTMLInputElement>('input[name="paymentMethod"]')!;
    radio.checked = true;
    radio.dispatchEvent(new Event('change', { bubbles: true }));

    const form = document.querySelector<HTMLFormElement>('form[data-public-order-form]')!;
    form.dispatchEvent(new CustomEvent('htmx:confirm', { bubbles: true, cancelable: true }));

    const dialog = document.createElement('dialog');
    dialog.id = 'kw-no-email-dialog';
    const showModal = vi.fn(() => {
      dialog.open = true;
    });
    const close = vi.fn(() => {
      dialog.open = false;
      dialog.dispatchEvent(new Event('close'));
    });
    Object.defineProperty(dialog, 'showModal', { value: showModal });
    Object.defineProperty(dialog, 'close', { value: close });
    const continueBtn = document.querySelector<HTMLButtonElement>('form [data-testid="no-email-continue"]')!;
    dialog.appendChild(continueBtn);
    form.appendChild(dialog);
    form.dispatchEvent(new CustomEvent('htmx:confirm', { bubbles: true, cancelable: true }));
    expect(showModal).toHaveBeenCalledTimes(1);
    form.dispatchEvent(new CustomEvent('htmx:confirm', { bubbles: true, cancelable: true }));
    expect(showModal).toHaveBeenCalledTimes(1);

    continueBtn.click();
    expect(close).toHaveBeenCalledTimes(1);
    expect(htmx.trigger).toHaveBeenCalledWith(form, 'submit');

    const email = document.createElement('input');
    email.id = 'kw-po-email';
    email.value = 'buyer@example.com';
    form.appendChild(email);
    form.dataset.noEmailConfirmed = '';
    const withEmailEvt = new CustomEvent('htmx:confirm', { bubbles: true, cancelable: true });
    form.dispatchEvent(withEmailEvt);
    expect(withEmailEvt.defaultPrevented).toBe(false);

    document.getElementById('orphan-continue')!.click();
    document.getElementById('unrelated')!.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true }));

    const delBtn = document.querySelector<HTMLButtonElement>('[data-admin-catalog-delete="dlg-modal"]')!;
    delBtn.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { xhr: { status: 500 } } }));
    delBtn.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: {} }));
    delBtn.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: true } }));
    document
      .querySelector<HTMLButtonElement>('[data-admin-catalog-delete=""]')!
      .dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: true } }));

    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined });
    document.querySelector<HTMLButtonElement>('[data-copy-value=""]')!.click();
    const rejBtn = document.createElement('button');
    rejBtn.setAttribute('data-copy-value', 'ABC');
    document.body.appendChild(rejBtn);
    rejBtn.click();
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockRejectedValue(new Error('denied')) },
    });
    rejBtn.click();
    await Promise.resolve();

    const ro = document.getElementById('show-read-only-switch') as HTMLInputElement;
    ro.dispatchEvent(new Event('change', { bubbles: true }));

    const navSpy = vi.spyOn(router, 'navigate').mockImplementation(() => {});
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: {} }));
    const wrapper = document.createElement('div');
    const nested = document.createElement('span');
    nested.setAttribute('data-redirect-to', '/one');
    wrapper.appendChild(nested);
    document.body.appendChild(wrapper);
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: wrapper } }));
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: wrapper } }));
    window.history.replaceState({}, '', '/other');
    vi.advanceTimersByTime(10);
    expect(navSpy).not.toHaveBeenCalled();

    const emptyDest = document.createElement('div');
    emptyDest.setAttribute('data-redirect-to', '');
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: emptyDest } }));

    const unsafeDest = document.createElement('div');
    unsafeDest.setAttribute('data-redirect-to', 'https://evil.example/phish');
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: unsafeDest } }));
    vi.advanceTimersByTime(100);
    expect(navSpy).not.toHaveBeenCalled();
  });

  it('covers remaining row reset, non-dialog removal, missing dialog/email, and bare afterRequest guards', () => {
    document.body.innerHTML = `
      <div id="kw-order-editor-page">
        <button type="button" data-add-line-item>Add</button>
        <table>
          <tbody data-line-items-body>
            <tr data-line-item-row><td>x</td><td>y</td></tr>
          </tbody>
        </table>
      </div>
      <div data-product-list>
        <div data-product-row><button type="button" data-remove-product-row>Solo</button></div>
      </div>
      <form data-public-order-form>
        <button type="button" data-testid="no-email-continue">Continue</button>
      </form>
      <div data-admin-catalog-delete="missing-dlg"></div>
    `;
    document.querySelector<HTMLButtonElement>('[data-add-line-item]')!.click();
    expect(document.querySelectorAll('#kw-order-editor-page tr[data-line-item-row]')).toHaveLength(2);

    document.querySelector<HTMLButtonElement>('[data-remove-product-row]')!.click();
    expect(document.querySelectorAll('[data-product-row]')).toHaveLength(1);

    const form = document.querySelector<HTMLFormElement>('form[data-public-order-form]')!;
    form.dataset.noEmailConfirmed = '1';
    const confirmEvt = new CustomEvent('htmx:confirm', { bubbles: true, cancelable: true });
    form.dispatchEvent(confirmEvt);
    expect(confirmEvt.defaultPrevented).toBe(false);

    document.querySelector<HTMLButtonElement>('[data-testid="no-email-continue"]')!.click();
    expect(htmx.trigger).toHaveBeenCalledWith(form, 'submit');

    const del = document.querySelector<HTMLElement>('[data-admin-catalog-delete="missing-dlg"]')!;
    del.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: true } }));

    const noDestTarget = document.createElement('div');
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: noDestTarget } }));

    const noDialogList = document.createElement('div');
    noDialogList.setAttribute('data-product-list', '');
    noDialogList.innerHTML =
      '<div data-product-row><button type="button" data-remove-product-row>A</button></div>' +
      '<div data-product-row><button type="button" data-remove-product-row>B</button></div>';
    document.body.appendChild(noDialogList);
    noDialogList.querySelector<HTMLButtonElement>('[data-remove-product-row]')!.click();
    expect(noDialogList.querySelectorAll('[data-product-row]')).toHaveLength(1);

    const noEmailEmpty = document.createElement('form');
    noEmailEmpty.setAttribute('data-public-order-form', '');
    document.body.appendChild(noEmailEmpty);
    noEmailEmpty.dispatchEvent(new CustomEvent('htmx:confirm', { bubbles: true, cancelable: true }));
    expect(noEmailEmpty.dataset.noEmailConfirmed).toBeUndefined();
  });

  it('handles no-email reset, read-only persistence, admin search refresh, share revoke, and transfer success', async () => {
    const authFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify([{ accountId: 'ACCOUNT#u2', email: 'new@example.com' }]), { status: 200 }),
      )
      .mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));

    document.body.innerHTML = `
      <div id="kw-scouts-page"></div>
      <input id="show-read-only-switch" type="checkbox" checked>
      <form data-public-order-form data-no-email-confirmed="1"><button type="submit">Go</button></form>
      <form id="kw-admin-user-search-form"></form>
      <div id="kw-user-data-tab-panel">
        <button type="button" data-admin-share-revoke data-refresh-url="/api/ui/admin/users/a1/tab/shares?profileId=p1">Revoke</button>
        <button type="button" data-admin-transfer-open data-profile-id="PROFILE#p1" data-seller-name="Alice" data-account-id="ACCOUNT#a1">Transfer</button>
      </div>
      <dialog id="kw-transfer-dialog">
        <div id="kw-transfer-error"></div>
        <p id="kw-transfer-target"></p>
        <form data-admin-transfer-search-form>
          <input id="kw-new-owner-email" value="ab">
          <button type="submit" data-admin-transfer-search>Search</button>
        </form>
        <div id="kw-transfer-results"></div>
        <button type="button" data-admin-transfer-confirm disabled>Confirm</button>
      </dialog>
    `;

    const pubForm = document.querySelector<HTMLFormElement>('form[data-public-order-form]')!;
    pubForm.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true }));
    expect(pubForm.dataset.noEmailConfirmed).toBeUndefined();

    const ro = document.getElementById('show-read-only-switch') as HTMLInputElement;
    ro.checked = false;
    ro.dispatchEvent(new Event('change', { bubbles: true }));
    expect(authFetch).toHaveBeenCalledWith('/api/ui/account/preferences', expect.objectContaining({ method: 'POST' }));
    await Promise.resolve();

    const searchForm = document.getElementById('kw-admin-user-search-form')!;
    document.dispatchEvent(new CustomEvent('kw:admin-users-refresh'));
    expect(htmx.trigger).toHaveBeenCalledWith(searchForm, 'submit');

    document
      .querySelector('[data-admin-share-revoke]')!
      .dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { xhr: { status: 200 } } }));
    const panelEl = document.getElementById('kw-user-data-tab-panel')!;
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/admin/users/a1/tab/shares?profileId=p1', {
      target: panelEl,
      source: panelEl,
      swap: 'innerHTML',
    });

    document.querySelector<HTMLButtonElement>('[data-admin-transfer-open]')!.click();
    expect(document.getElementById('kw-transfer-target')!.textContent).toBe('Alice (PROFILE#p1)');
    const transferSearchForm = document.querySelector<HTMLFormElement>('[data-admin-transfer-search-form]')!;
    const resultsBox = document.getElementById('kw-transfer-results')!;
    resultsBox.textContent = 'Stale result';
    const emailInput = document.getElementById('kw-new-owner-email') as HTMLInputElement;
    expect(emailInput.value).toBe('');
    emailInput.value = 'ab';
    transferSearchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(document.getElementById('kw-transfer-error')!.textContent).toContain('3 characters');
    expect(resultsBox.textContent).toBe('');

    emailInput.value = 'new@example.com';
    transferSearchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.querySelector('#kw-transfer-results input[type="radio"]')).not.toBeNull());

    const radio = document.querySelector<HTMLInputElement>('#kw-transfer-results input[type="radio"]')!;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
    const confirmBtn = document.querySelector<HTMLButtonElement>('[data-admin-transfer-confirm]')!;
    expect(confirmBtn.disabled).toBe(false);
    confirmBtn.click();
    await vi.waitFor(() =>
      expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/admin/users/ACCOUNT%23a1/tab/profiles?counts=1', {
        target: panelEl,
        source: panelEl,
        swap: 'innerHTML',
      }),
    );
  });

  it('handles admin transfer errors and missing DOM targets', async () => {
    document.body.innerHTML = `
      <input id="show-read-only-switch" type="checkbox" checked>
      <button type="button" data-admin-share-revoke data-refresh-url="/api/ui/admin/users/a1/tab/shares?profileId=p1">Revoke</button>
      <button type="button" data-admin-transfer-open data-profile-id="PROFILE#p1" data-account-id="ACCOUNT#a1">Transfer</button>
      <dialog id="kw-transfer-dialog">
        <div id="kw-transfer-error"></div>
        <form data-admin-transfer-search-form>
          <input id="kw-new-owner-email" value="new@example.com">
          <button type="submit" data-admin-transfer-search>Search</button>
        </form>
        <div id="kw-transfer-results"></div>
        <button type="button" data-admin-transfer-confirm>Confirm</button>
      </dialog>
    `;

    document.querySelector<HTMLButtonElement>('[data-admin-transfer-open]')!.click();
    (document.getElementById('kw-new-owner-email') as HTMLInputElement).value = 'new@example.com';
    const searchForm = document.querySelector<HTMLFormElement>('[data-admin-transfer-search-form]')!;
    const runSearch = () => searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    const confirmBtn = document.querySelector<HTMLButtonElement>('[data-admin-transfer-confirm]')!;
    const errorEl = document.getElementById('kw-transfer-error')!;
    const resultsEl = document.getElementById('kw-transfer-results')!;

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(
      new Response(JSON.stringify([{ accountId: 'ACCOUNT#a1', email: 'self@example.com' }]), { status: 200 }),
    );
    runSearch();
    await vi.waitFor(() => expect(resultsEl.textContent).toContain('No matching'));

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(null, { status: 500 }));
    runSearch();
    await vi.waitFor(() => expect(errorEl.textContent).toContain('500'));

    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce('plain search err');
    runSearch();
    await vi.waitFor(() => expect(errorEl.textContent).toContain('Search failed'));

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));
    runSearch();
    await vi.waitFor(() => expect(resultsEl.textContent).toContain('No matching'));

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(
      new Response(JSON.stringify([{ accountId: 'ACCOUNT#no-email' }]), { status: 200 }),
    );
    runSearch();
    await vi.waitFor(() => expect(resultsEl.textContent).toContain('ACCOUNT#no-email'));

    const radio = resultsEl.querySelector<HTMLInputElement>('input[type="radio"]')!;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(null, { status: 400 }));
    confirmBtn.click();
    await vi.waitFor(() => expect(errorEl.textContent).toContain('400'));

    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce('plain transfer err');
    confirmBtn.click();
    await vi.waitFor(() => expect(errorEl.textContent).toContain('Transfer failed'));

    resultsEl.remove();
    (document.getElementById('kw-new-owner-email') as HTMLInputElement).value = 'ab';
    runSearch();
    expect(errorEl.textContent).toContain('3 characters');

    document.getElementById('kw-transfer-dialog')!.remove();
    const blockedFetch = vi.spyOn(bridge, 'authenticatedFetch');
    blockedFetch.mockClear();
    confirmBtn.click();
    await Promise.resolve();
    expect(blockedFetch).not.toHaveBeenCalled();

    document.dispatchEvent(new CustomEvent('kw:admin-users-refresh'));
    const revokeBtn = document.querySelector('[data-admin-share-revoke]')!;
    revokeBtn.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { xhr: { status: 200 } } }));
    revokeBtn.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { xhr: { status: 500 } } }));
    document.querySelector<HTMLButtonElement>('[data-admin-transfer-open]')!.click();
    confirmBtn.click();

    const roSwitch = document.getElementById('show-read-only-switch') as HTMLInputElement;
    vi.spyOn(bridge, 'authenticatedFetch').mockReset();
    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce(new Error('pref offline'));
    roSwitch.checked = false;
    roSwitch.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(roSwitch.checked).toBe(true));

    const emptyOpen = document.createElement('button');
    emptyOpen.setAttribute('data-admin-transfer-open', '');
    document.body.appendChild(emptyOpen);
    emptyOpen.click();
  });

  it('locks transfer confirm while in flight, ignores stale search/transfer responses, and closes catalog delete dialog on 4xx', async () => {
    document.body.innerHTML = `
      <dialog id="cat-del-err" open><button type="button" data-admin-catalog-delete="cat-del-err">Del</button></dialog>
      <button type="button" data-admin-transfer-open data-profile-id="PROFILE#p1" data-account-id="ACCOUNT#a1">T1</button>
      <dialog id="kw-transfer-dialog">
        <div id="kw-transfer-error"></div>
        <form data-admin-transfer-search-form>
          <input id="kw-new-owner-email" value="abc@example.com">
          <button type="submit" data-admin-transfer-search>Search</button>
        </form>
        <div id="kw-transfer-results"></div>
        <button type="button" data-admin-transfer-confirm disabled>Confirm</button>
      </dialog>
    `;

    document
      .querySelector('[data-admin-catalog-delete]')!
      .dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { xhr: { status: 409 } } }));
    expect(document.getElementById('cat-del-err')!.hasAttribute('open')).toBe(false);

    const openBtn = document.querySelector<HTMLButtonElement>('[data-admin-transfer-open]')!;
    const searchForm = document.querySelector<HTMLFormElement>('[data-admin-transfer-search-form]')!;
    const confirmBtn = document.querySelector<HTMLButtonElement>('[data-admin-transfer-confirm]')!;
    const resultsEl = document.getElementById('kw-transfer-results')!;

    let resolveSlow!: (r: Response) => void;
    let rejectStaleErr!: (e: Error) => void;
    const authFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockImplementationOnce(
        () =>
          new Promise<Response>((r) => {
            resolveSlow = r;
          }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify([{ accountId: 'ACCOUNT#new', email: 'new@example.com' }]), { status: 200 }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<Response>((_r, rej) => {
            rejectStaleErr = rej;
          }),
      )
      .mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }));

    const emailInput = document.getElementById('kw-new-owner-email') as HTMLInputElement;
    openBtn.click();
    emailInput.value = 'abc@example.com';
    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(resultsEl.textContent).toContain('new@example.com'));
    resolveSlow(
      new Response(JSON.stringify([{ accountId: 'ACCOUNT#stale', email: 'stale@example.com' }]), { status: 200 }),
    );
    await Promise.resolve();
    expect(resultsEl.textContent).not.toContain('stale@example.com');

    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    openBtn.click();
    rejectStaleErr(new Error('stale fail'));
    await Promise.resolve();
    expect(document.getElementById('kw-transfer-error')!.textContent).toBe('');

    const fetchTransfer = authFetch;
    fetchTransfer.mockReset();
    fetchTransfer.mockResolvedValueOnce(
      new Response(JSON.stringify([{ accountId: 'ACCOUNT#u9', email: 'u9@example.com' }]), { status: 200 }),
    );
    emailInput.value = 'abc@example.com';
    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(resultsEl.querySelector('input[type="radio"]')).not.toBeNull());
    const radio = resultsEl.querySelector<HTMLInputElement>('input[type="radio"]')!;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
    let resolveTx!: (r: Response) => void;
    fetchTransfer.mockImplementationOnce(
      () =>
        new Promise<Response>((r) => {
          resolveTx = r;
        }),
    );
    const beforeTx = fetchTransfer.mock.calls.length;
    confirmBtn.click();
    confirmBtn.click();
    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fetchTransfer.mock.calls.length).toBe(beforeTx + 1);
    expect(confirmBtn.disabled).toBe(true);
    openBtn.click();
    resolveTx(new Response(JSON.stringify({}), { status: 200 }));
    await Promise.resolve();
    expect(document.getElementById('kw-transfer-target')).toBeNull();

    const otherForm = document.createElement('form');
    document.body.appendChild(otherForm);
    otherForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    document.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    const targetSummary = document.createElement('p');
    targetSummary.id = 'kw-transfer-target';
    document.body.appendChild(targetSummary);
    openBtn.click();
    expect(targetSummary.textContent).toBe('PROFILE#p1');

    const radio2 = document.createElement('input');
    radio2.type = 'radio';
    resultsEl.appendChild(radio2);
    fetchTransfer.mockResolvedValueOnce(
      new Response(JSON.stringify([{ accountId: 'ACCOUNT#u10', email: 'u10@example.com' }]), { status: 200 }),
    );
    emailInput.value = 'abc@example.com';
    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(resultsEl.textContent).toContain('u10@example.com'));
    const r10 = resultsEl.querySelector<HTMLInputElement>('input[type="radio"]')!;
    r10.checked = true;
    r10.dispatchEvent(new Event('change'));
    let rejectTx!: (e: Error) => void;
    fetchTransfer.mockImplementationOnce(
      () =>
        new Promise<Response>((_r, rej) => {
          rejectTx = rej;
        }),
    );
    confirmBtn.click();
    openBtn.click();
    rejectTx(new Error('stale tx err'));
    await Promise.resolve();
    expect(document.getElementById('kw-transfer-error')!.textContent).toBe('');
  });

  it('serializes rapid #show-read-only-switch toggles in order and coalesces intermediates', async () => {
    document.body.innerHTML =
      '<div id="kw-scouts-page"></div><input id="show-read-only-switch" type="checkbox" checked>';
    let resolveFirst!: (res: Response) => void;
    const authFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveFirst = resolve;
          }),
      )
      .mockResolvedValueOnce(new Response('{}', { status: 200 }));

    const sw = document.getElementById('show-read-only-switch') as HTMLInputElement;
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));

    expect(authFetch).toHaveBeenCalledTimes(1);
    resolveFirst(new Response('{}', { status: 200 }));
    await vi.waitFor(() => expect(authFetch).toHaveBeenCalledTimes(2));
    expect(authFetch.mock.calls[1]?.[1]?.body).toContain('"showReadOnlyProfiles":"false"');
    await vi.waitFor(() => expect(htmx.ajax).toHaveBeenCalledTimes(1));
  });

  it('reloads once after drain, keeps queued switch value on failure, and stops stale drains on cleanup', async () => {
    document.body.innerHTML = '<div id="kw-scouts-page"></div><input id="show-read-only-switch" type="checkbox">';
    const sw = document.getElementById('show-read-only-switch') as HTMLInputElement;
    let resolveFirst!: (res: Response) => void;
    const authFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockImplementationOnce(() => new Promise<Response>((r) => (resolveFirst = r)))
      .mockResolvedValueOnce(new Response('{}', { status: 200 }));
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined as never);

    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    resolveFirst(new Response(null, { status: 500 }));
    await vi.waitFor(() => expect(authFetch).toHaveBeenCalledTimes(2));
    expect(sw.checked).toBe(true);
    await vi.waitFor(() => expect(ajaxSpy).toHaveBeenCalledTimes(1));
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/profiles?showReadOnlyProfiles=true',
      expect.objectContaining({ swap: 'outerHTML' }),
    );
  });

  it('invalidates an in-flight read-only drain when cleaned up and reinstalled', async () => {
    document.body.innerHTML = '<div id="kw-scouts-page"></div><input id="show-read-only-switch" type="checkbox">';
    const sw = document.getElementById('show-read-only-switch') as HTMLInputElement;
    let resolveOld!: (res: Response) => void;
    const authFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockImplementationOnce(() => new Promise<Response>((r) => (resolveOld = r)));
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined as never);

    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    cleanup();
    cleanup = installFormInteractions();
    resolveOld(new Response('{}', { status: 200 }));
    await Promise.resolve();
    await Promise.resolve();
    expect(authFetch).toHaveBeenCalledTimes(1);
    expect(ajaxSpy).not.toHaveBeenCalled();

    let rejectOld!: (err: Error) => void;
    authFetch.mockImplementationOnce(() => new Promise<Response>((_r, rej) => (rejectOld = rej)));
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    cleanup();
    cleanup = installFormInteractions();
    rejectOld(new Error('stale fail'));
    await Promise.resolve();
    await Promise.resolve();
    expect(sw.checked).toBe(true);
    expect(document.body.textContent).not.toContain('Could not save profile visibility');
  });

  it('handles missing scouts container and missing switch on async completion', async () => {
    document.body.innerHTML = '<div id="kw-scouts-page"></div><input id="show-read-only-switch" type="checkbox">';
    const sw = document.getElementById('show-read-only-switch') as HTMLInputElement;
    let resolveOk!: (res: Response) => void;
    let resolveFail!: (res: Response) => void;
    vi.spyOn(bridge, 'authenticatedFetch')
      .mockImplementationOnce(() => new Promise<Response>((r) => (resolveOk = r)))
      .mockImplementationOnce(() => new Promise<Response>((r) => (resolveFail = r)));
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined as never);

    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    document.getElementById('kw-scouts-page')?.remove();
    resolveOk(new Response('{}', { status: 200 }));
    await vi.waitFor(() => expect(ajaxSpy).not.toHaveBeenCalled());

    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    sw.remove();
    await vi.waitFor(() => expect(typeof resolveFail).toBe('function'));
    resolveFail(new Response(null, { status: 500 }));
    await vi.waitFor(() => expect(document.body.textContent).toContain('Could not save profile visibility'));
  });

  it('guards disconnected transfer dialogs, validates admin refresh URLs, re-seeds read-only bursts, and resets on kw:auth-cleared', async () => {
    document.body.innerHTML = `
      <div id="kw-scouts-page"><input id="show-read-only-switch" type="checkbox"></div>
      <div id="kw-user-data-tab-panel">
        <button type="button" data-admin-share-revoke id="bad-url-1" data-refresh-url="https://evil.example/api/ui/admin/x">Bad1</button>
        <button type="button" data-admin-share-revoke id="bad-url-2" data-refresh-url="/api/ui/other">Bad2</button>
        <button type="button" data-admin-share-revoke id="bad-url-3" data-refresh-url="/api/ui/admin/../../home">Bad3</button>
      </div>
      <button type="button" data-admin-transfer-open data-profile-id="PROFILE#p1" data-account-id="ACCOUNT#a1">Open</button>
      <dialog id="kw-transfer-dialog">
        <div id="kw-transfer-error"></div>
        <form data-admin-transfer-search-form>
          <div class="kw-field kw-field--floating kw-field--filled">
            <input id="kw-new-owner-email" value="stale@example.com">
          </div>
          <button type="submit" data-admin-transfer-search>Search</button>
        </form>
        <div id="kw-transfer-results"></div>
        <button type="button" data-admin-transfer-confirm disabled>Confirm</button>
      </dialog>
    `;

    for (const id of ['bad-url-1', 'bad-url-2', 'bad-url-3']) {
      document
        .getElementById(id)!
        .dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { xhr: { status: 200 } } }));
    }
    expect(htmx.ajax).not.toHaveBeenCalled();

    const openBtn = document.querySelector<HTMLButtonElement>('[data-admin-transfer-open]')!;
    const dialog = document.getElementById('kw-transfer-dialog')!;
    const emailInput = document.getElementById('kw-new-owner-email') as HTMLInputElement;
    const searchForm = document.querySelector<HTMLFormElement>('[data-admin-transfer-search-form]')!;
    const resultsEl = document.getElementById('kw-transfer-results')!;
    const confirmBtn = document.querySelector<HTMLButtonElement>('[data-admin-transfer-confirm]')!;

    openBtn.click();
    expect(emailInput.value).toBe('');
    expect(emailInput.closest('.kw-field--floating')?.classList.contains('kw-field--filled')).toBe(false);

    let resolveSearch!: (res: Response) => void;
    const fetchSpy = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockImplementationOnce(() => new Promise<Response>((r) => (resolveSearch = r)));
    emailInput.value = 'abc@example.com';
    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    dialog.remove();
    resolveSearch(
      new Response(JSON.stringify([{ accountId: 'ACCOUNT#u2', email: 'u2@example.com' }]), { status: 200 }),
    );
    await Promise.resolve();
    expect(resultsEl.textContent).toBe('');

    document.body.appendChild(dialog);
    openBtn.click();
    fetchSpy.mockClear();
    dialog.remove();
    emailInput.value = 'abc@example.com';
    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(fetchSpy).not.toHaveBeenCalled();

    document.body.appendChild(dialog);
    openBtn.click();
    let rejectConfirm!: (err: Error) => void;
    fetchSpy
      .mockResolvedValueOnce(
        new Response(JSON.stringify([{ accountId: 'ACCOUNT#u3', email: 'u3@example.com' }]), { status: 200 }),
      )
      .mockImplementationOnce(() => new Promise<Response>((_r, rej) => (rejectConfirm = rej)));
    emailInput.value = 'u3@example.com';
    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(resultsEl.querySelector('input[type="radio"]')).not.toBeNull());
    const radio = resultsEl.querySelector<HTMLInputElement>('input[type="radio"]')!;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
    confirmBtn.click();
    dialog.remove();
    rejectConfirm(new Error('late error'));
    await Promise.resolve();
    expect(document.getElementById('kw-transfer-error')?.textContent ?? '').toBe('');

    const scoutsPage = document.getElementById('kw-scouts-page')!;
    const sw = document.getElementById('show-read-only-switch') as HTMLInputElement;
    fetchSpy.mockResolvedValueOnce(new Response('{}', { status: 200 }));
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/profiles?showReadOnlyProfiles=true', {
        target: scoutsPage,
        source: scoutsPage,
        swap: 'outerHTML',
      }),
    );

    fetchSpy.mockResolvedValueOnce(new Response(null, { status: 500 }));
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(sw.checked).toBe(true));

    document.body.appendChild(dialog);
    const searchBtn = document.querySelector<HTMLButtonElement>('[data-admin-transfer-search]')!;
    confirmBtn.disabled = false;
    searchBtn.disabled = true;
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    expect(confirmBtn.disabled).toBe(true);
    expect(searchBtn.disabled).toBe(false);
  });

  it('clears admin transfer dialog reference when closed', async () => {
    document.body.innerHTML = `
      <button type="button" data-admin-transfer-open data-profile-id="PROFILE#p1" data-account-id="ACCOUNT#a1">Open</button>
      <dialog id="kw-transfer-dialog">
        <div id="kw-transfer-error"></div>
        <form data-admin-transfer-search-form>
          <input id="kw-new-owner-email" value="abc@example.com">
          <button type="submit" data-admin-transfer-search>Search</button>
        </form>
        <div id="kw-transfer-results"></div>
        <button type="button" data-admin-transfer-confirm disabled>Confirm</button>
      </dialog>
    `;
    const openBtn = document.querySelector<HTMLButtonElement>('[data-admin-transfer-open]')!;
    const dialog = document.getElementById('kw-transfer-dialog')!;
    const searchForm = document.querySelector<HTMLFormElement>('[data-admin-transfer-search-form]')!;
    const emailInput = document.getElementById('kw-new-owner-email') as HTMLInputElement;
    const confirmBtn = document.querySelector<HTMLButtonElement>('[data-admin-transfer-confirm]')!;
    const fetchSpy = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify([{ accountId: 'ACCOUNT#u2', email: 'u2@example.com' }]), { status: 200 }),
      );

    openBtn.click();
    emailInput.value = 'u2@example.com';
    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.querySelector('#kw-transfer-results input[type="radio"]')).not.toBeNull());
    const radio = document.querySelector<HTMLInputElement>('#kw-transfer-results input[type="radio"]')!;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
    expect(confirmBtn.disabled).toBe(false);

    dialog.dispatchEvent(new Event('close'));
    fetchSpy.mockClear();
    confirmBtn.click();
    searchForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await Promise.resolve();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('posts each invite mode directly without any X-KW-Invite-Not-Found fallback', () => {
    document.body.innerHTML = `
      <div id="kw-accept-invite-result"><p>Old result</p></div>
      <form data-accept-invite-form hx-post="/api/ui/profiles/invites/redeem">
        <input name="inviteCode" value="SHORTY">
        <button type="submit">Accept</button>
      </form>
      <form data-accept-invite-form hx-post="/api/ui/units/invites/redeem">
        <input name="inviteCode" value="UNIT1234567890AB">
        <button type="submit">Accept Unit</button>
      </form>
      <div data-accept-invite-form><button type="button">Not a form</button></div>
    `;
    const profileForm = document.querySelectorAll<HTMLFormElement>('form[data-accept-invite-form]')[0];
    const unitForm = document.querySelectorAll<HTMLFormElement>('form[data-accept-invite-form]')[1];
    const profileBtn = profileForm.querySelector('button')!;
    const unitBtn = unitForm.querySelector('button')!;
    vi.mocked(htmx.ajax).mockClear();

    const xhr = {
      status: 422,
      getResponseHeader: (name: string) => (name === 'X-KW-Invite-Not-Found' ? 'true' : null),
    };
    const swapDetail = {
      xhr,
      elt: profileForm,
      shouldSwap: true,
      isError: true,
      requestConfig: { elt: profileForm, path: '/api/ui/profiles/invites/redeem' },
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: swapDetail }));
    document.body.dispatchEvent(new CustomEvent('htmx:responseError', { detail: swapDetail }));
    expect(swapDetail.shouldSwap).toBe(true);
    expect(swapDetail.isError).toBe(true);
    expect(htmx.ajax).not.toHaveBeenCalled();

    // Lock profile form directly (no path restriction); all invite buttons lock.
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        cancelable: true,
        detail: { requestConfig: { elt: profileForm, path: '/api/ui/profiles/invites/redeem' } },
      }),
    );
    expect(profileBtn.disabled).toBe(true);
    expect(unitBtn.disabled).toBe(true);
    expect(document.getElementById('kw-accept-invite-result')!.textContent).toBe('');

    // Settle via afterRequest detail.elt (no requestConfig) unlocks every invite button.
    document.body.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { detail: { elt: profileForm, xhr: { status: 422 } } }),
    );
    expect(profileBtn.disabled).toBe(false);
    expect(unitBtn.disabled).toBe(false);

    // Lock and unlock unit form directly via requestConfig.elt path and detail {} guard.
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: {} }));
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { elt: unitForm } }));
    expect(unitBtn.disabled).toBe(true);
    document.body.dispatchEvent(
      new CustomEvent('htmx:sendError', { detail: { requestConfig: { elt: unitForm } } }),
    );
    expect(unitBtn.disabled).toBe(false);

    // Non-form [data-accept-invite-form] element is ignored cleanly.
    const nonForm = document.querySelector<HTMLElement>('div[data-accept-invite-form]')!;
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { elt: nonForm } }));
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest'));
    expect(unitBtn.disabled).toBe(false);
  });

  it('locks accept-invite double submits, respects retries, and unlocks on settlement or auth clear', () => {
    document.body.innerHTML = `
      <div id="kw-accept-invite-result"></div>
      <form id="form-a" data-accept-invite-form hx-post="/api/ui/units/invites/redeem">
        <input data-enable-submit-min="4" name="inviteCode" value="CODE">
        <button type="submit">Accept</button>
      </form>
      <form id="rival" data-accept-invite-form><button type="submit">Rival</button></form>
      <div id="plain"></div>
    `;
    const formA = document.getElementById('form-a')!;
    const btnA = formA.querySelector('button')!;
    const rival = document.getElementById('rival')!;

    // Unrelated non-invite beforeRequest and afterRequest with no lock are ignored.
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: document.getElementById('plain') } }),
    );
    document.body.dispatchEvent(new CustomEvent('htmx:afterRequest', { detail: { elt: document.getElementById('plain') } }));
    expect(btnA.disabled).toBe(false);

    const req = new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: formA } });
    document.body.dispatchEvent(req);
    expect(req.defaultPrevented).toBe(false);
    expect(btnA.disabled).toBe(true);

    const dupSubmit = new Event('submit', { bubbles: true, cancelable: true });
    const stopSpy = vi.spyOn(dupSubmit, 'stopPropagation');
    formA.addEventListener('submit', () => {}, { once: true });
    formA.dispatchEvent(dupSubmit);
    expect(dupSubmit.defaultPrevented).toBe(true);
    expect(stopSpy).toHaveBeenCalledTimes(1);

    // Submit from a non-invite target while lock is active does not trip invite guard.
    document.getElementById('plain')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    // Rival form settlement and stale-auth-XHR settlement do not unlock form A.
    document.body.dispatchEvent(new CustomEvent('htmx:afterRequest', { detail: { elt: rival } }));
    const staleSpy = vi.spyOn(bridge, 'isStaleAuthXhr').mockReturnValueOnce(true);
    document.body.dispatchEvent(new CustomEvent('htmx:afterRequest', { detail: { elt: formA } }));
    expect(btnA.disabled).toBe(true);
    staleSpy.mockRestore();

    // Retry request passes through without unlocking or resetting lock.
    const retryReq = new CustomEvent('htmx:beforeRequest', {
      cancelable: true,
      detail: { elt: formA, requestConfig: { headers: { 'X-KW-Retry': '1' } } },
    });
    document.body.dispatchEvent(retryReq);
    expect(retryReq.defaultPrevented).toBe(false);
    expect(btnA.disabled).toBe(true);

    // Transport terminal events unlock when matching the active form.
    for (const evtName of ['htmx:sendAbort', 'htmx:timeout', 'htmx:afterRequest']) {
      document.body.dispatchEvent(new CustomEvent(evtName, { detail: { elt: formA } }));
      expect(btnA.disabled).toBe(false);
      document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: formA } }));
      expect(btnA.disabled).toBe(true);
    }

    // Duplicate beforeRequest while locked is prevented.
    const dupReq = new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: formA } });
    document.body.dispatchEvent(dupReq);
    expect(dupReq.defaultPrevented).toBe(true);

    // Auth clear unlocks and resets so fresh submits proceed.
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    expect(btnA.disabled).toBe(false);
    const freshSubmit = new Event('submit', { bubbles: true, cancelable: true });
    formA.dispatchEvent(freshSubmit);
    expect(freshSubmit.defaultPrevented).toBe(false);

    // Detached active form self-heals on a new form's beforeRequest.
    const freshForm = document.createElement('form');
    freshForm.setAttribute('data-accept-invite-form', '');
    freshForm.innerHTML = '<input name="inviteCode" value="ABCDEF"><button type="submit">Go</button>';
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: formA } }));
    expect(btnA.disabled).toBe(true);
    formA.remove();
    document.body.appendChild(freshForm);
    const freshReq = new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: freshForm } });
    document.body.dispatchEvent(freshReq);
    expect(freshReq.defaultPrevented).toBe(false);
    expect(freshForm.querySelector('button')!.disabled).toBe(true);
  });

  it('holds accept-invite lock during 401 auth retries and discards stale retry completions', async () => {
    document.body.innerHTML = `
      <div id="kw-accept-invite-result"></div>
      <form id="lock-form" data-accept-invite-form><input name="inviteCode" value="123456"><button type="submit">Go</button></form>
    `;
    const form = document.getElementById('lock-form')!;
    const btn = form.querySelector('button')!;
    let resolveRetry!: () => void;
    const retrySpy = vi
      .spyOn(bridge, 'awaitPendingTargetRetry')
      .mockImplementationOnce(() => new Promise<void>((r) => (resolveRetry = r)));

    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { elt: form } }));
    document.body.dispatchEvent(
      new CustomEvent('htmx:afterRequest', {
        detail: { elt: form, xhr: { status: 401 }, requestConfig: { elt: form, headers: {} } },
      }),
    );
    expect(btn.disabled).toBe(true);
    resolveRetry();
    await vi.waitFor(() => expect(btn.disabled).toBe(false));

    // 401 with X-KW-Retry: 1 unlocks immediately without awaiting target retry.
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { elt: form } }));
    document.body.dispatchEvent(
      new CustomEvent('htmx:afterRequest', {
        detail: { elt: form, xhr: { status: 401 }, requestConfig: { elt: form, headers: { 'X-KW-Retry': '1' } } },
      }),
    );
    expect(btn.disabled).toBe(false);
    expect(retrySpy).toHaveBeenCalledTimes(1);

    // Missing result container unlocks immediately on 401 without target retry.
    document.getElementById('kw-accept-invite-result')!.remove();
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { elt: form } }));
    document.body.dispatchEvent(
      new CustomEvent('htmx:afterRequest', {
        detail: { elt: form, xhr: { status: 401 }, requestConfig: { elt: form, headers: {} } },
      }),
    );
    expect(btn.disabled).toBe(false);
    expect(retrySpy).toHaveBeenCalledTimes(1);

    // Stale retry completion must not unlock a newer lock generation.
    const resultSlot = document.createElement('div');
    resultSlot.id = 'kw-accept-invite-result';
    document.body.prepend(resultSlot);
    retrySpy.mockImplementationOnce(() => new Promise<void>((r) => (resolveRetry = r)));
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { elt: form } }));
    document.body.dispatchEvent(
      new CustomEvent('htmx:afterRequest', {
        detail: { elt: form, xhr: { status: 401 }, requestConfig: { elt: form, headers: {} } },
      }),
    );
    expect(btn.disabled).toBe(true);
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { elt: form } }));
    expect(btn.disabled).toBe(true);
    resolveRetry();
    await Promise.resolve();
    await Promise.resolve();
    expect(btn.disabled).toBe(true);
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    expect(btn.disabled).toBe(false);
  });

  it('supports data-auto-redirect navigation, validation, and cancellation on navigation or auth change', async () => {
    const navSpy = vi.spyOn(router, 'navigate').mockImplementation(() => {});

    const directHost = document.createElement('div');
    directHost.setAttribute('data-auto-redirect', '/units/u1');
    document.body.appendChild(directHost);
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: directHost } }));
    vi.advanceTimersByTime(1999);
    expect(navSpy).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(navSpy).toHaveBeenCalledWith('/units/u1', true);

    // Nested target, replaced by a second timer, cancelled on pathname change.
    const wrapper = document.createElement('div');
    const inner = document.createElement('div');
    inner.setAttribute('data-auto-redirect', '/scouts');
    wrapper.appendChild(inner);
    document.body.appendChild(wrapper);
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: wrapper } }));
    const inner2 = document.createElement('div');
    inner2.setAttribute('data-auto-redirect', '/units');
    wrapper.replaceChildren(inner2);
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: wrapper } }));
    window.history.replaceState({}, '', '/somewhere-else');
    vi.advanceTimersByTime(2000);
    expect(navSpy).toHaveBeenCalledTimes(1);

    // Cancelled on popstate.
    window.history.replaceState({}, '', '/home');
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: wrapper } }));
    window.dispatchEvent(new PopStateEvent('popstate'));
    vi.advanceTimersByTime(2000);
    expect(navSpy).toHaveBeenCalledTimes(1);

    // Cancelled on auth clear.
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: wrapper } }));
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    vi.advanceTimersByTime(2000);
    expect(navSpy).toHaveBeenCalledTimes(1);

    // Unsafe or external destinations never schedule.
    for (const bad of ['https://evil.example/x', '//evil.example/x', 'javascript:alert(1)', '']) {
      const badHost = document.createElement('div');
      badHost.setAttribute('data-auto-redirect', bad);
      document.body.appendChild(badHost);
      document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: badHost } }));
    }
    // Valid isSafeRedirect but resolveSameOriginPathname rejects -> also skipped.
    const originSpy = vi.spyOn(urlSafety, 'resolveSameOriginPathname').mockReturnValueOnce(null);
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: directHost } }));
    originSpy.mockRestore();
    vi.advanceTimersByTime(5000);
    expect(navSpy).toHaveBeenCalledTimes(1);

    // Default target when detail is missing still resolves without throwing.
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: undefined }));
  });

  it('copies root-relative invite links and hydrates visible origin paths safely', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    document.body.innerHTML = `
      <button id="copy-ok" data-copy-path="/accept-invite/unit/INV123">Copy Link</button>
      <button id="copy-ext" data-copy-path="https://evil.example/x">Bad</button>
      <button id="copy-proto" data-copy-path="//evil.example/x">Proto</button>
      <button id="copy-bs" data-copy-path="/a\\b">BS</button>
      <button id="copy-empty" data-copy-path="">Empty</button>
      <span id="origin-ok" data-origin-path="/join/ABCD1234">https://hardcoded.example/join/ABCD1234</span>
      <span id="origin-bad" data-origin-path="https://evil.example/join">keep</span>
    `;

    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: {} }));
    expect(document.getElementById('origin-ok')!.textContent).toBe(`${window.location.origin}/join/ABCD1234`);
    expect(document.getElementById('origin-bad')!.textContent).toBe('keep');

    document.getElementById('copy-ok')!.click();
    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/accept-invite/unit/INV123`);
    for (const id of ['copy-ext', 'copy-proto', 'copy-bs', 'copy-empty']) {
      document.getElementById(id)!.click();
    }
    expect(writeText).toHaveBeenCalledTimes(1);

    // Missing clipboard and writeText branches.
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined });
    document.getElementById('copy-ok')!.click();
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {} });
    document.getElementById('copy-ok')!.click();

    // Rejected clipboard promise is swallowed.
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockRejectedValue(new Error('denied')) },
    });
    document.getElementById('copy-ok')!.click();
    await Promise.resolve();
  });

  it('auto-detects browser timezone in create-unit dialog until touched and supports dialog open hooks', () => {
    vi.useRealTimers();
    const baseOptions = new Intl.DateTimeFormat().resolvedOptions();
    const tzSpy = vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions');
    tzSpy.mockReturnValue({ ...baseOptions, timeZone: 'Pacific/Auckland' });

    document.body.innerHTML = `
      <dialog id="kw-create-unit-dialog">
        <form><input name="timezone" data-auto-timezone value="UTC"><input name="city" value=""></form>
      </dialog>
      <button id="open-tz" data-dialog-open="kw-create-unit-dialog">Open</button>
      <button id="open-empty" data-dialog-open="">Empty</button>
      <button id="open-missing" data-dialog-open="no-such-dialog">Missing</button>
    `;
    const dialog = document.getElementById('kw-create-unit-dialog') as HTMLDialogElement;
    const tzInput = dialog.querySelector<HTMLInputElement>('input[name="timezone"]')!;

    document.getElementById('open-tz')!.click();
    expect(tzInput.value).toBe('Pacific/Auckland');

    // User edit marks tzTouched and subsequent dialog opens preserve manual value.
    tzInput.dispatchEvent(new Event('input', { bubbles: true }));
    expect(tzInput.dataset.tzTouched).toBe('1');
    tzInput.value = 'Manual/Zone';
    const inner = tzInput;
    inner.dispatchEvent(new CustomEvent('kw:dialog-opened', { bubbles: true }));
    expect(tzInput.value).toBe('Manual/Zone');
    dialog.dispatchEvent(new CustomEvent('kw:dialog-opened', { bubbles: true }));
    expect(tzInput.value).toBe('Manual/Zone');

    // Non-timezone input events and non-input elements do not mark tzTouched.
    dialog.querySelector<HTMLInputElement>('input[name="city"]')!.dispatchEvent(new Event('input', { bubbles: true }));
    dialog.dispatchEvent(new Event('input'));

    // Document-level kw:dialog-opened events with dialogId detail or missing/invalid detail.
    tzSpy.mockReturnValue({ ...baseOptions, timeZone: '' });
    delete tzInput.dataset.tzTouched;
    document.dispatchEvent(new CustomEvent('kw:dialog-opened', { detail: { dialogId: 'kw-create-unit-dialog' } }));
    expect(tzInput.value).toBe('America/Denver');

    tzSpy.mockImplementation(() => {
      throw new Error('intl unavailable');
    });
    delete tzInput.dataset.tzTouched;
    document.dispatchEvent(new CustomEvent('kw:dialog-opened'));
    expect(tzInput.value).toBe('America/Denver');

    // Missing dialogId target, non-string dialogId, and unknown dialogId fall back to document cleanly.
    document.dispatchEvent(new CustomEvent('kw:dialog-opened', { detail: { dialogId: 'no-such' } }));
    document.dispatchEvent(new CustomEvent('kw:dialog-opened', { detail: { dialogId: 42 } }));
    document.body.dispatchEvent(new CustomEvent('kw:dialog-opened', { bubbles: true }));

    // Empty or missing trigger dialog ids fall back to document.
    document.getElementById('open-empty')!.click();
    document.getElementById('open-missing')!.click();

    // Dialog without timezone input exercises the missing-input branch.
    dialog.remove();
    document.getElementById('open-tz')!.click();
    tzSpy.mockRestore();
  });

  it('rotates join idempotencyKey only for profileId and joinCode inside join submit forms', () => {
    document.body.innerHTML = `
      <form data-join-submit-form id="join-form">
        <input name="idempotencyKey" value="seed-key">
        <select name="profileId"><option value="p1" selected>P1</option><option value="p2">P2</option></select>
        <input name="joinCode" value="ABCD">
        <input name="notes" value="x">
      </form>
      <div data-join-submit-form><select name="profileId" id="div-select"><option value="p1">P1</option></select></div>
      <select name="profileId" id="loose-select"><option value="p1">P1</option></select>
    `;
    const form = document.getElementById('join-form') as HTMLFormElement;
    const keyInput = form.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!;
    const profileSelect = form.querySelector<HTMLSelectElement>('select[name="profileId"]')!;
    const codeInput = form.querySelector<HTMLInputElement>('input[name="joinCode"]')!;
    const notesInput = form.querySelector<HTMLInputElement>('input[name="notes"]')!;

    profileSelect.value = 'p2';
    profileSelect.dispatchEvent(new Event('change', { bubbles: true }));
    const afterProfile = keyInput.value;
    expect(afterProfile).not.toBe('seed-key');

    codeInput.value = 'WXYZ';
    codeInput.dispatchEvent(new Event('input', { bubbles: true }));
    const afterCode = keyInput.value;
    expect(afterCode).not.toBe(afterProfile);

    notesInput.dispatchEvent(new Event('input', { bubbles: true }));
    expect(keyInput.value).toBe(afterCode);

    document.getElementById('div-select')!.dispatchEvent(new Event('change', { bubbles: true }));
    document.getElementById('loose-select')!.dispatchEvent(new Event('change', { bubbles: true }));
    expect(keyInput.value).toBe(afterCode);
  });

  it('navigates on delegated data-nav-select and data-nav checkbox change events', () => {
    const navSpy = vi.spyOn(router, 'navigate').mockImplementation(() => {});
    document.body.innerHTML = `
      <select id="nav-select" data-nav-select>
        <option value="">Choose</option>
        <option value="/campaign-reports/unit/u1/uc1">UC 1</option>
      </select>
      <select id="plain-select"><option value="/units">Units</option></select>
      <input id="nav-check" type="checkbox" data-nav-checked="/show-sells/past" data-nav-unchecked="/show-sells">
      <input id="empty-dest" type="checkbox" data-nav-checked="" data-nav-unchecked="">
      <input id="partial-check" type="checkbox" data-nav-checked="/units">
      <input id="plain-check" type="checkbox">
      <input id="text-input" type="text">
    `;
    const sel = document.getElementById('nav-select') as HTMLSelectElement;
    sel.value = '/campaign-reports/unit/u1/uc1';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(navSpy).toHaveBeenCalledWith('/campaign-reports/unit/u1/uc1');
    expect(navSpy).toHaveBeenCalledTimes(1);

    sel.value = '';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    const plainSel = document.getElementById('plain-select') as HTMLSelectElement;
    plainSel.value = '/units';
    plainSel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(navSpy).toHaveBeenCalledTimes(1);

    const cb = document.getElementById('nav-check') as HTMLInputElement;
    cb.checked = true;
    cb.dispatchEvent(new Event('change', { bubbles: true }));
    expect(navSpy).toHaveBeenLastCalledWith('/show-sells/past');
    cb.checked = false;
    cb.dispatchEvent(new Event('change', { bubbles: true }));
    expect(navSpy).toHaveBeenLastCalledWith('/show-sells');
    expect(navSpy).toHaveBeenCalledTimes(3);

    const emptyDest = document.getElementById('empty-dest') as HTMLInputElement;
    emptyDest.checked = true;
    emptyDest.dispatchEvent(new Event('change', { bubbles: true }));
    emptyDest.checked = false;
    emptyDest.dispatchEvent(new Event('change', { bubbles: true }));

    for (const id of ['partial-check', 'plain-check', 'text-input']) {
      document.getElementById(id)!.dispatchEvent(new Event('change', { bubbles: true }));
    }
    expect(navSpy).toHaveBeenCalledTimes(3);
  });

  it('rotates form idempotency keys once per edit cycle and resets on submit, reset, and auth clear', () => {
    const createDlg = document.createElement('dialog');
    createDlg.id = 'kw-create-unit-dialog';
    createDlg.innerHTML =
      '<form><input name="idempotencyKey" value="orig-key"><input name="city" value="Denver"></form>';
    document.body.appendChild(createDlg);
    const keyInput = createDlg.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!;
    const cityInput = createDlg.querySelector<HTMLInputElement>('input[name="city"]')!;
    const createForm = createDlg.querySelector<HTMLFormElement>('form')!;
    keyInput.dispatchEvent(new Event('input', { bubbles: true }));
    expect(keyInput.value).toBe('orig-key');
    cityInput.dispatchEvent(new Event('input', { bubbles: true }));
    const firstRotated = keyInput.value;
    expect(firstRotated).not.toBe('orig-key');
    expect(createForm.dataset.idemRotated).toBe('1');
    cityInput.dispatchEvent(new Event('input', { bubbles: true }));
    expect(keyInput.value).toBe(firstRotated);

    createForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(createForm.dataset.idemRotated).toBeUndefined();
    cityInput.dispatchEvent(new Event('input', { bubbles: true }));
    const afterSubmitRotated = keyInput.value;
    expect(afterSubmitRotated).not.toBe(firstRotated);

    createForm.dispatchEvent(new Event('reset', { bubbles: true }));
    expect(createForm.dataset.idemRotated).toBeUndefined();
    cityInput.dispatchEvent(new Event('input', { bubbles: true }));
    const afterResetRotated = keyInput.value;
    expect(afterResetRotated).not.toBe(afterSubmitRotated);

    document.dispatchEvent(new Event('reset'));
    expect(createForm.dataset.idemRotated).toBe('1');

    const optInForm = document.createElement('form');
    optInForm.setAttribute('data-rotate-idempotency-on-edit', '');
    optInForm.innerHTML = '<input name="idempotencyKey" value="opt-key"><input name="qty" value="2">';
    document.body.appendChild(optInForm);
    const optKey = optInForm.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!;
    const optQty = optInForm.querySelector<HTMLInputElement>('input[name="qty"]')!;
    optKey.dispatchEvent(new Event('input', { bubbles: true }));
    expect(optKey.value).toBe('opt-key');
    optQty.dispatchEvent(new Event('input', { bubbles: true }));
    const optRotated = optKey.value;
    expect(optRotated).not.toBe('opt-key');
    optQty.dispatchEvent(new Event('input', { bubbles: true }));
    expect(optKey.value).toBe(optRotated);

    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    expect(createForm.dataset.idemRotated).toBeUndefined();
    expect(optInForm.dataset.idemRotated).toBeUndefined();
    optQty.dispatchEvent(new Event('input', { bubbles: true }));
    expect(optKey.value).not.toBe(optRotated);
  });

  it('refreshes unit detail only when kw:unit-detail-refresh fires inside #kw-main-content with a safe URL', async () => {
    vi.mocked(htmx.ajax).mockClear();
    document.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    expect(htmx.ajax).not.toHaveBeenCalled();

    const main = document.createElement('main');
    main.id = bridge.MAIN_CONTENT_ID;
    document.body.appendChild(main);

    document.body.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    expect(htmx.ajax).not.toHaveBeenCalled();

    main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    expect(htmx.ajax).not.toHaveBeenCalled();

    const root = document.createElement('div');
    root.id = 'kw-unit-detail-root';
    main.appendChild(root);
    for (const bad of [
      '',
      'https://evil.example/api/ui/units/u1',
      '/api/ui/profiles',
      '/api/ui/units/../../home',
      '/api/ui/units/a\\b',
    ]) {
      root.setAttribute('data-refresh-url', bad);
      main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    }
    expect(htmx.ajax).not.toHaveBeenCalled();

    const seedSpy = vi.spyOn(router, 'seedTargetRenderSeq');
    const toastSpy = vi.spyOn(toast, 'showToast').mockImplementation(() => document.createElement('div'));
    vi.spyOn(router, 'getCurrentRenderSeq').mockReturnValue(7);
    root.setAttribute('data-refresh-url', '/api/ui/units/UNIT%231');
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('refresh boom'));
    main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    expect(htmx.trigger).toHaveBeenCalledWith(root, 'htmx:abort');
    expect(seedSpy).toHaveBeenCalledWith(main, 7);
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/units/UNIT%231', {
      target: main,
      source: root,
      swap: 'innerHTML',
    });
    await vi.waitFor(() =>
      expect(toastSpy).toHaveBeenCalledWith('Request failed due to a network error. Please try again.', 'error'),
    );

    toastSpy.mockClear();
    vi.mocked(htmx.ajax).mockImplementationOnce(async () => {
      root.dispatchEvent(new CustomEvent('htmx:sendAbort'));
      throw undefined;
    });
    main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    await Promise.resolve();
    expect(toastSpy).not.toHaveBeenCalled();

    toastSpy.mockClear();
    let rejectRetry!: (err: Error) => void;
    vi.mocked(htmx.ajax).mockResolvedValueOnce(undefined);
    vi.spyOn(bridge, 'awaitPendingTargetRetry').mockImplementationOnce(
      () => new Promise<void>((_r, rej) => (rejectRetry = rej)),
    );
    main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    await vi.waitFor(() => expect(typeof rejectRetry).toBe('function'));
    root.dispatchEvent(new CustomEvent('htmx:sendAbort'));
    rejectRetry(new Error('retry aborted'));
    await Promise.resolve();
    await Promise.resolve();
    expect(toastSpy).not.toHaveBeenCalled();
  });

  it('adds, renumbers, removes, and gates Show & Sell slot editor rows', () => {
    document.body.innerHTML = `
      <div data-ss-slots-editor data-min-slots="1" data-max-slots="3">
        <div data-ss-slots-list>
          <div data-ss-slot-row data-has-signups="true">
            <label for="slot-label-1">Label</label>
            <input id="slot-label-1" name="slotLabel" value="Morning">
            <button type="button" data-ss-remove-slot>Remove</button>
          </div>
        </div>
        <button type="button" data-ss-add-slot>Add Slot</button>
        <template data-ss-slot-template>
          <div data-ss-slot-row>
            <label for="slot-label-template">Label</label>
            <input id="slot-label-template" name="slotLabel" value="">
            <button type="button" data-ss-remove-slot>Remove</button>
          </div>
        </template>
      </div>
    `;
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: document.body } }));

    const addBtn = document.querySelector<HTMLButtonElement>('[data-ss-add-slot]')!;
    const firstRemove = document.querySelector<HTMLButtonElement>('[data-ss-remove-slot]')!;
    expect(addBtn.disabled).toBe(false);
    expect(firstRemove.disabled).toBe(true);

    addBtn.click();
    let rows = Array.from(document.querySelectorAll('[data-ss-slot-row]'));
    expect(rows).toHaveLength(2);
    expect(rows[0].querySelector('input')!.id).toBe('slot-label-1');
    expect(rows[0].querySelector('label')!.getAttribute('for')).toBe('slot-label-1');
    expect(rows[1].querySelector('input')!.id).toBe('slot-label-template-2');
    expect(rows[1].querySelector('label')!.getAttribute('for')).toBe('slot-label-template-2');
    // Row with signups stays non-removable even when row count > minSlots.
    expect(rows[0].querySelector<HTMLButtonElement>('[data-ss-remove-slot]')!.disabled).toBe(true);
    expect(rows[1].querySelector<HTMLButtonElement>('[data-ss-remove-slot]')!.disabled).toBe(false);

    addBtn.click();
    rows = Array.from(document.querySelectorAll('[data-ss-slot-row]'));
    expect(rows).toHaveLength(3);
    expect(addBtn.disabled).toBe(true);

    // Extra click while at max does not exceed data-max-slots.
    addBtn.disabled = false;
    addBtn.click();
    expect(document.querySelectorAll('[data-ss-slot-row]')).toHaveLength(3);
    expect(addBtn.disabled).toBe(true);

    // Attempting to remove a row with signups is a no-op.
    rows[0].querySelector<HTMLButtonElement>('[data-ss-remove-slot]')!.click();
    expect(document.querySelectorAll('[data-ss-slot-row]')).toHaveLength(3);

    rows[1].querySelector<HTMLButtonElement>('[data-ss-remove-slot]')!.click();
    rows = Array.from(document.querySelectorAll('[data-ss-slot-row]'));
    expect(rows).toHaveLength(2);
    expect(addBtn.disabled).toBe(false);
    expect(rows[1].querySelector('input')!.id).toBe('slot-label-template-2');

    // Removing down to minSlots disables remaining remove buttons.
    rows[1].querySelector<HTMLButtonElement>('[data-ss-remove-slot]')!.click();
    rows = Array.from(document.querySelectorAll('[data-ss-slot-row]'));
    expect(rows).toHaveLength(1);
    expect(rows[0].querySelector<HTMLButtonElement>('[data-ss-remove-slot]')!.disabled).toBe(true);

    // Force-clicking remove while at minSlots or on a signup-locked row does nothing.
    rows[0].querySelector<HTMLButtonElement>('[data-ss-remove-slot]')!.disabled = false;
    rows[0].querySelector<HTMLButtonElement>('[data-ss-remove-slot]')!.click();
    expect(document.querySelectorAll('[data-ss-slot-row]')).toHaveLength(1);

    // Edge cases: fallback bounds, missing list/template/buttons, unmatched label[for].
    document.body.innerHTML = `
      <div data-ss-slots-editor data-min-slots="bad" data-max-slots="-1">
        <button type="button" data-ss-add-slot>Add</button>
      </div>
      <div data-ss-slots-editor>
        <div data-ss-slots-list>
          <div data-ss-slot-row>
            <label for="unmatched">Orphan</label>
            <input id="slot-x" name="slotLabel" value="A">
          </div>
        </div>
        <button type="button" data-ss-add-slot>Add without template</button>
        <button type="button" data-ss-remove-slot>Remove outside row</button>
      </div>
      <div data-ss-slots-editor data-min-slots="1">
        <div data-ss-slots-list>
          <div data-ss-slot-row>
            <input id="only-1" name="slotLabel" value="Only">
            <button type="button" data-ss-remove-slot>Remove only</button>
          </div>
        </div>
      </div>
    `;
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: document.body } }));
    for (const btn of Array.from(document.querySelectorAll<HTMLButtonElement>('[data-ss-add-slot]'))) {
      btn.click();
    }
    for (const btn of Array.from(document.querySelectorAll<HTMLButtonElement>('[data-ss-remove-slot]'))) {
      btn.disabled = false;
      btn.click();
    }
    expect(document.querySelectorAll('[data-ss-slot-row]')).toHaveLength(2);
  });

  it('rotates form idempotency key on slot add and remove when allowed', () => {
    document.body.innerHTML = `
      <form data-rotate-idempotency-on-edit>
        <input type="hidden" name="idempotencyKey" value="seed-slot-key">
        <div data-ss-slots-editor data-min-slots="1" data-max-slots="2">
          <div data-ss-slots-list>
            <div data-ss-slot-row>
              <input id="slot-label-1" name="slotLabel" value="Morning">
              <button type="button" data-ss-remove-slot>Remove</button>
            </div>
          </div>
          <button type="button" data-ss-add-slot>Add Slot</button>
          <template data-ss-slot-template>
            <div data-ss-slot-row>
              <input id="slot-label-template" name="slotLabel" value="">
              <button type="button" data-ss-remove-slot>Remove</button>
            </div>
          </template>
        </div>
      </form>
    `;
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: { target: document.body } }));

    const form = document.querySelector<HTMLFormElement>('form[data-rotate-idempotency-on-edit]')!;
    const keyInput = form.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!;
    const addBtn = form.querySelector<HTMLButtonElement>('[data-ss-add-slot]')!;

    // Removing at minSlots is blocked and does not rotate.
    const onlyRemove = form.querySelector<HTMLButtonElement>('[data-ss-remove-slot]')!;
    onlyRemove.disabled = false;
    onlyRemove.click();
    expect(keyInput.value).toBe('seed-slot-key');
    expect(form.dataset.idemRotated).toBeUndefined();

    // Adding a slot rotates the idempotency key once.
    addBtn.click();
    const afterAddKey = keyInput.value;
    expect(afterAddKey).not.toBe('seed-slot-key');
    expect(form.dataset.idemRotated).toBe('1');

    // Removing while already rotated keeps the rotated key until reset/submit.
    const removeBtns = Array.from(form.querySelectorAll<HTMLButtonElement>('[data-ss-remove-slot]'));
    removeBtns[1].click();
    expect(keyInput.value).toBe(afterAddKey);

    // Re-add after reset rotates again; blocked add at maxSlots does not rotate.
    form.dispatchEvent(new Event('reset', { bubbles: true }));
    expect(form.dataset.idemRotated).toBeUndefined();
    addBtn.click();
    const afterReAddKey = keyInput.value;
    expect(afterReAddKey).not.toBe(afterAddKey);

    form.dispatchEvent(new Event('reset', { bubbles: true }));
    addBtn.disabled = false;
    addBtn.click();
    expect(keyInput.value).toBe(afterReAddKey);

    // Removing a slot after reset rotates the idempotency key.
    const addedRemove = form.querySelectorAll<HTMLButtonElement>('[data-ss-remove-slot]')[1];
    addedRemove.click();
    expect(keyInput.value).not.toBe(afterReAddKey);
    expect(form.dataset.idemRotated).toBe('1');
  });

  const stubDialogMethods = (dialog: HTMLDialogElement) => {
    const showModal = vi.fn(() => {
      dialog.open = true;
    });
    const close = vi.fn(() => {
      dialog.open = false;
    });
    Object.defineProperties(dialog, {
      showModal: { value: showModal, configurable: true },
      close: { value: close, configurable: true },
    });
    return { showModal, close };
  };

  it('refreshes only the unit tab panel for /tab/ refresh URLs and falls back to full root otherwise', async () => {
    vi.mocked(htmx.ajax).mockClear();
    const main = document.createElement('main');
    main.id = bridge.MAIN_CONTENT_ID;
    main.innerHTML =
      '<div id="kw-unit-detail-root" data-refresh-url="/api/ui/units/u1/tab/payments">' +
      '<div id="kw-unit-tab-panel"><p>Panel body</p></div></div>';
    document.body.appendChild(main);
    const root = document.getElementById('kw-unit-detail-root')!;
    const panel = document.getElementById('kw-unit-tab-panel')!;
    const seedSpy = vi.spyOn(router, 'seedTargetRenderSeq');

    main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    await vi.waitFor(() => expect(htmx.ajax).toHaveBeenCalledTimes(1));
    expect(htmx.trigger).toHaveBeenCalledWith(panel, 'htmx:abort');
    expect(seedSpy).toHaveBeenCalledWith(panel, expect.any(Number));
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/units/u1/tab/payments', {
      target: panel,
      source: panel,
      swap: 'innerHTML',
    });
    expect(document.getElementById('kw-unit-tab-panel')).toBe(panel);

    vi.mocked(htmx.ajax).mockClear();
    root.removeAttribute('data-refresh-url');
    panel.setAttribute('data-refresh-url', '/api/ui/units/u1/tab/access');
    main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    await vi.waitFor(() => expect(htmx.ajax).toHaveBeenCalledTimes(1));
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/u1/tab/access',
      expect.objectContaining({ target: panel, source: panel }),
    );

    vi.mocked(htmx.ajax).mockClear();
    panel.setAttribute('data-refresh-url', 'https://evil.example/api/ui/units/u1/tab/access');
    main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    expect(htmx.ajax).not.toHaveBeenCalled();

    panel.removeAttribute('data-refresh-url');
    root.setAttribute('data-refresh-url', '/api/ui/units/u1/tab/access');
    panel.remove();
    main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    await vi.waitFor(() => expect(htmx.ajax).toHaveBeenCalledTimes(1));
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/u1/tab/access',
      expect.objectContaining({ target: main, source: root }),
    );

    vi.mocked(htmx.ajax).mockClear();
    root.remove();
    main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    expect(htmx.ajax).not.toHaveBeenCalled();

    main.innerHTML = '<div id="kw-unit-detail-root"></div>';
    main.dispatchEvent(new CustomEvent('kw:unit-detail-refresh', { bubbles: true }));
    expect(htmx.ajax).not.toHaveBeenCalled();
  });

  it('wires stock dialog triggers with OCC version, labels, cleared fields, and idempotency keys', () => {
    document.body.innerHTML =
      '<dialog id="kw-stock-adjust-dialog"><form>' +
      '<input name="productId" value="old"><input name="expectedVersion" value="0">' +
      '<input name="quantity" value="5"><input name="quantityDelta" value="3">' +
      '<div class="kw-field--floating kw-field--filled"><textarea name="reason">stale</textarea></div>' +
      '<input name="idempotencyKey" value="seed-key">' +
      '<div data-dialog-error><span>old error</span></div>' +
      '<div data-stock-dialog-product></div><div data-stock-dialog-current></div>' +
      '</form></dialog>' +
      '<button data-open-stock-dialog="kw-stock-adjust-dialog" ' +
      'data-product-id="p-1" data-expected-version="4" data-product-name="Kernel Bar" data-current-on-order="7">Open</button>' +
      '<button data-open-stock-dialog="missing-dialog">Missing</button>' +
      '<button data-open-stock-dialog="">Empty</button>' +
      '<div id="not-a-dialog"></div>' +
      '<button data-open-stock-dialog="not-a-dialog">Not dialog</button>';

    const dialog = document.getElementById('kw-stock-adjust-dialog') as HTMLDialogElement;
    const { showModal } = stubDialogMethods(dialog);
    const trigger = document.querySelector<HTMLButtonElement>('[data-open-stock-dialog="kw-stock-adjust-dialog"]')!;
    trigger.click();
    expect(dialog.open).toBe(true);
    expect(showModal).toHaveBeenCalledTimes(1);
    expect(dialog.querySelector<HTMLInputElement>('input[name="productId"]')!.value).toBe('p-1');
    expect(dialog.querySelector<HTMLInputElement>('input[name="expectedVersion"]')!.value).toBe('4');
    expect(dialog.querySelector<HTMLInputElement>('input[name="quantity"]')!.value).toBe('');
    expect(dialog.querySelector<HTMLInputElement>('input[name="quantityDelta"]')!.value).toBe('');
    expect(dialog.querySelector<HTMLTextAreaElement>('textarea[name="reason"]')!.value).toBe('');
    expect(dialog.querySelector('.kw-field--filled')).toBeNull();
    expect(dialog.querySelector('[data-stock-dialog-product]')!.textContent).toBe('Kernel Bar');
    expect(dialog.querySelector('[data-stock-dialog-current]')!.textContent).toBe('7');
    expect(dialog.querySelector('[data-dialog-error]')!.childNodes).toHaveLength(0);
    const key = dialog.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!.value;
    expect(key).not.toBe('seed-key');
    expect(key.length).toBeGreaterThan(8);

    document.querySelector<HTMLButtonElement>('[data-open-stock-dialog="missing-dialog"]')!.click();
    document.querySelector<HTMLButtonElement>('[data-open-stock-dialog=""]')!.click();
    document.querySelector<HTMLButtonElement>('[data-open-stock-dialog="not-a-dialog"]')!.click();
    expect(showModal).toHaveBeenCalledTimes(1);

    vi.stubGlobal('crypto', { randomUUID: undefined });
    dialog.querySelector('form')!.innerHTML = '<input name="idempotencyKey" value="">';
    dialog.close();
    trigger.click();
    const fallbackKey = dialog.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!.value;
    expect(fallbackKey).toMatch(/^kw-\d+-/);
    vi.unstubAllGlobals();

    dialog.close();
    dialog.querySelector('form')!.innerHTML = '<input name="idempotencyKey" value="keep-none">';
    trigger.click();
    expect(dialog.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')).not.toBeNull();

    document.body.innerHTML =
      '<button id="bare-v3" data-open-stock-dialog="bare-dialog" data-version="3">Open</button>' +
      '<button id="bare-nov" data-open-stock-dialog="bare-dialog">No version</button>' +
      '<dialog id="bare-dialog"><form>' +
      '<input name="productId"><input name="expectedVersion" value="old">' +
      '</form></dialog>';
    const bareDialog = document.getElementById('bare-dialog') as HTMLDialogElement;
    stubDialogMethods(bareDialog);
    document.getElementById('bare-v3')!.click();
    expect(bareDialog.open).toBe(true);
    expect(bareDialog.querySelector<HTMLInputElement>('input[name="productId"]')!.value).toBe('');
    expect(bareDialog.querySelector<HTMLInputElement>('input[name="expectedVersion"]')!.value).toBe('3');
    document.getElementById('bare-nov')!.click();
    expect(bareDialog.querySelector<HTMLInputElement>('input[name="expectedVersion"]')!.value).toBe('');
  });

  it('wires custody issue dialog reset, idempotency, and balance version sync on open and change', () => {
    document.body.innerHTML =
      '<dialog id="kw-issue-custody-dialog"><form>' +
      '<input name="quantity" value="9"><textarea name="reason">r</textarea>' +
      '<input type="hidden" name="token" value="keep">' +
      '<input name="idempotencyKey" value="old-key">' +
      '<input name="expectedBalanceVersion" value="0">' +
      '<div data-dialog-error><b>bad</b></div>' +
      '<select name="productId">' +
      '<option value="" >None</option>' +
      '<option value="p1" data-version="3">P1</option>' +
      '<option value="p2" data-version="8" selected>P2</option>' +
      '</select>' +
      '<select name="profileId"><option value="s1" selected>S1</option></select>' +
      '</form></dialog>' +
      '<button data-open-custody-issue-dialog>Issue</button>';

    const trigger = document.querySelector<HTMLButtonElement>('[data-open-custody-issue-dialog]')!;
    trigger.click();
    const dialog = document.getElementById('kw-issue-custody-dialog') as HTMLDialogElement;
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector<HTMLInputElement>('input[name="quantity"]')!.value).toBe('');
    expect(dialog.querySelector<HTMLTextAreaElement>('textarea[name="reason"]')!.value).toBe('');
    expect(dialog.querySelector<HTMLInputElement>('input[name="token"]')!.value).toBe('keep');
    expect(dialog.querySelector('[data-dialog-error]')!.childNodes).toHaveLength(0);
    expect(dialog.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!.value).not.toBe('old-key');
    const versionInput = dialog.querySelector<HTMLInputElement>('input[name="expectedBalanceVersion"]')!;
    expect(versionInput.value).toBe('8');

    const productSelect = dialog.querySelector<HTMLSelectElement>('select[name="productId"]')!;
    productSelect.value = 'p1';
    productSelect.dispatchEvent(new Event('change', { bubbles: true }));
    expect(versionInput.value).toBe('3');

    productSelect.value = '';
    productSelect.dispatchEvent(new Event('change', { bubbles: true }));
    expect(versionInput.value).toBe('');

    dialog.querySelector<HTMLSelectElement>('select[name="profileId"]')!
      .dispatchEvent(new Event('change', { bubbles: true }));
    expect(versionInput.value).toBe('');

    versionInput.remove();
    productSelect.value = 'p1';
    productSelect.dispatchEvent(new Event('change', { bubbles: true }));

    dialog.innerHTML = '<input name="quantity" value="4">';
    trigger.click();
    expect(dialog.querySelector<HTMLInputElement>('input[name="quantity"]')!.value).toBe('');

    document.body.innerHTML = '<button data-open-custody-issue-dialog>Orphan</button>';
    document.querySelector<HTMLButtonElement>('button')!.click();
    expect(document.querySelector('dialog')).toBeNull();
  });

  it('wires fulfill dialog post URL, source reset, remaining max/value, and summary safely', () => {
    document.body.innerHTML =
      '<dialog id="kw-fulfill-line-dialog"><form hx-post="/api/ui/original">' +
      '<input name="lineItemId" value="old"><input name="expectedFulfillmentVersion" value="0">' +
      '<input name="quantity" type="number" min="1" max="50" value="50">' +
      '<select name="source"><option value="" selected>Choose</option><option value="KERNEL_STOCK">Stock</option></select>' +
      '<textarea name="reason">old</textarea><input name="idempotencyKey" value="seed">' +
      '<div data-dialog-error><span>err</span></div><div data-fulfill-dialog-summary></div>' +
      '</form></dialog>' +
      '<button id="ful-btn" data-open-fulfill-dialog data-post-url="/api/ui/inventory/fulfill" ' +
      'data-line-item-id="li-9" data-expected-version="2" data-remaining="12" data-summary="Line summary">Fulfill</button>' +
      '<button id="evil-btn" data-open-fulfill-dialog data-post-url="https://evil.example/api/ui/fulfill">Evil</button>' +
      '<button id="api-v1-btn" data-open-fulfill-dialog data-post-url="/api/v1/fulfill">V1</button>';

    const btn = document.getElementById('ful-btn')!;
    btn.click();
    const dialog = document.getElementById('kw-fulfill-line-dialog') as HTMLDialogElement;
    const form = dialog.querySelector('form')!;
    expect(dialog.open).toBe(true);
    expect(form.getAttribute('hx-post')).toBe('/api/ui/inventory/fulfill');
    expect(form.querySelector<HTMLInputElement>('input[name="lineItemId"]')!.value).toBe('li-9');
    expect(form.querySelector<HTMLInputElement>('input[name="expectedFulfillmentVersion"]')!.value).toBe('2');
    const qty = form.querySelector<HTMLInputElement>('input[name="quantity"]')!;
    expect(qty.max).toBe('12');
    expect(qty.value).toBe('12');
    expect(form.querySelector<HTMLSelectElement>('select[name="source"]')!.value).toBe('');
    expect(form.querySelector<HTMLTextAreaElement>('textarea[name="reason"]')!.value).toBe('');
    expect(dialog.querySelector('[data-dialog-error]')!.childNodes).toHaveLength(0);
    expect(dialog.querySelector('[data-fulfill-dialog-summary]')!.textContent).toBe('Line summary');
    expect(form.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!.value).not.toBe('seed');
    expect(htmx.process).toHaveBeenCalledWith(form);

    dialog.removeAttribute('open');
    document.getElementById('evil-btn')!.click();
    document.getElementById('api-v1-btn')!.click();
    expect(form.getAttribute('hx-post')).toBe('/api/ui/inventory/fulfill');
    expect(dialog.open).toBe(false);

    dialog.innerHTML = '';
    btn.click();
    expect(dialog.open).toBe(false);

    dialog.innerHTML = '<form></form>';
    btn.click();
    expect(dialog.open).toBe(true);

    document.body.innerHTML = '<button data-open-fulfill-dialog data-post-url="/api/ui/ok">Only button</button>';
    document.querySelector<HTMLButtonElement>('button')!.click();
    expect(document.querySelector('dialog')).toBeNull();
  });

  it('wires reverse dialog post URL, required reason reset, and summary safely', () => {
    document.body.innerHTML =
      '<dialog id="kw-reverse-fulfillment-dialog"><form>' +
      '<input name="expectedFulfillmentVersion" value="0">' +
      '<textarea name="reason">prior</textarea><input name="idempotencyKey" value="seed">' +
      '<div data-dialog-error>err</div><div data-reverse-dialog-summary></div>' +
      '</form></dialog>' +
      '<button id="rev-btn" data-open-reverse-dialog data-post-url="/api/ui/inventory/reverse" ' +
      'data-fulfillment-version="6" data-summary="Reverse line">Reverse</button>' +
      '<button id="rev-ver-btn" data-open-reverse-dialog data-post-url="/api/ui/inventory/reverse" data-version="9">V</button>' +
      '<button id="rev-bad-btn" data-open-reverse-dialog data-post-url="/api/ui-bad/reverse">Bad</button>';

    document.getElementById('rev-btn')!.click();
    const dialog = document.getElementById('kw-reverse-fulfillment-dialog') as HTMLDialogElement;
    const form = dialog.querySelector('form')!;
    expect(dialog.open).toBe(true);
    expect(form.getAttribute('hx-post')).toBe('/api/ui/inventory/reverse');
    expect(form.querySelector<HTMLInputElement>('input[name="expectedFulfillmentVersion"]')!.value).toBe('6');
    expect(form.querySelector<HTMLTextAreaElement>('textarea[name="reason"]')!.value).toBe('');
    expect(dialog.querySelector('[data-dialog-error]')!.childNodes).toHaveLength(0);
    expect(dialog.querySelector('[data-reverse-dialog-summary]')!.textContent).toBe('Reverse line');
    expect(form.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!.value).not.toBe('seed');
    expect(htmx.process).toHaveBeenCalledWith(form);

    dialog.removeAttribute('open');
    document.getElementById('rev-ver-btn')!.click();
    expect(form.querySelector<HTMLInputElement>('input[name="expectedFulfillmentVersion"]')!.value).toBe('9');

    dialog.removeAttribute('open');
    document.getElementById('rev-bad-btn')!.click();
    expect(dialog.open).toBe(false);

    form.remove();
    document.getElementById('rev-btn')!.click();
    expect(dialog.open).toBe(false);

    document.body.innerHTML = '<button data-open-reverse-dialog data-post-url="/api/ui/rev">Only button</button>';
    document.querySelector<HTMLButtonElement>('button')!.click();
    expect(document.querySelector('dialog')).toBeNull();
  });

  it('closes open hx-post dialogs after successful requests and keeps them open on failures', () => {
    document.body.innerHTML =
      '<dialog id="d-open" open><form hx-post="/api/ui/save"><input name="quantity" value="7"></form></dialog>' +
      '<dialog id="d-closed"><form hx-post="/api/ui/save"></form></dialog>' +
      '<form hx-post="/api/ui/outside"></form>' +
      '<dialog id="d-no-hx" open><form></form></dialog>';
    const openDialog = document.getElementById('d-open') as HTMLDialogElement;
    const closedDialog = document.getElementById('d-closed') as HTMLDialogElement;
    const { close: closeOpen } = stubDialogMethods(openDialog);
    const { close: closeClosed } = stubDialogMethods(closedDialog);
    const openForm = openDialog.querySelector('form')!;

    openForm.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: true } }));
    expect(closeOpen).toHaveBeenCalledTimes(1);
    openDialog.setAttribute('open', '');

    openForm.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: false, xhr: { status: 409 } } }),
    );
    expect(closeOpen).toHaveBeenCalledTimes(1);
    expect(openForm.querySelector<HTMLInputElement>('input')!.value).toBe('7');

    openForm.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: true, xhr: { status: 422 } } }),
    );
    openForm.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: true, xhr: { status: 409 } } }),
    );
    expect(closeOpen).toHaveBeenCalledTimes(1);

    openForm.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: false, xhr: { status: 500 } } }),
    );
    expect(closeOpen).toHaveBeenCalledTimes(1);

    openForm.dispatchEvent(new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { xhr: { status: 200 } } }));
    expect(closeOpen).toHaveBeenCalledTimes(2);

    document.getElementById('d-no-hx')!.querySelector('form')!.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: true } }),
    );
    document.querySelector('#d-closed form')!.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: true } }),
    );
    expect(closeClosed).not.toHaveBeenCalled();
    expect(closeOpen).toHaveBeenCalledTimes(2);
    document.querySelector('body > form[hx-post]')!.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { successful: true } }),
    );
    expect(closeOpen).toHaveBeenCalledTimes(2);
    expect(closeClosed).not.toHaveBeenCalled();
  });

  it('protects locked order lines from removal and strips lock state on cloned rows', () => {
    document.body.innerHTML =
      '<div id="kw-order-editor-page"><button data-add-line-item>Add</button>' +
      '<table><tbody data-line-items-body>' +
      '<tr data-line-item-row data-locked-line="true">' +
      '<td><input type="hidden" name="lineItemId" value="li-1">' +
      '<input type="hidden" name="productId" value="p1">' +
      '<div class="kw-select-sizer"><select name="productId" disabled><option value="p1" data-price-cents="500" selected>P1</option></select></div>' +
      '<span class="kw-line-locked-caption">2 fulfilled</span></td>' +
      '<td><input name="quantity" min="2" value="2"></td><td>$5.00</td><td>$10.00</td>' +
      '<td><button type="button" data-remove-line-item>Remove</button></td></tr>' +
      '<tr data-line-item-row>' +
      '<td><input type="hidden" name="lineItemId" value="li-2"><select name="productId"><option value="p2" data-price-cents="300" selected>P2</option></select></td>' +
      '<td><input name="quantity" min="1" value="1"></td><td>$3.00</td><td>$3.00</td>' +
      '<td><button type="button" data-remove-line-item>Remove</button></td></tr>' +
      '</tbody></table></div>';

    const body = document.querySelector('[data-line-items-body]')!;
    const removeBtns = body.querySelectorAll<HTMLButtonElement>('[data-remove-line-item]');
    removeBtns[1].click();
    expect(body.querySelectorAll('tr')).toHaveLength(1);
    expect(body.querySelector<HTMLButtonElement>('[data-remove-line-item]')!.disabled).toBe(true);

    document.querySelector<HTMLButtonElement>('[data-add-line-item]')!.click();
    let rows = body.querySelectorAll<HTMLTableRowElement>('tr[data-line-item-row]');
    expect(rows).toHaveLength(2);
    expect(rows[1].querySelector<HTMLButtonElement>('[data-remove-line-item]')!.disabled).toBe(false);

    // Single unlocked row alongside a locked row still disables only the locked row's button.
    rows[1].remove();
    expect(body.querySelector<HTMLButtonElement>('[data-remove-line-item]')!.disabled).toBe(true);

    // Fresh two-row fixture with locked first row and unlocked second row.
    const freshBody = body;
    freshBody.innerHTML =
      '<tr data-line-item-row data-locked-line="true">' +
      '<td><input type="hidden" name="lineItemId" value="li-1">' +
      '<input type="hidden" name="productId" value="p1">' +
      '<div class="kw-select-sizer"><select name="productId" disabled><option value="p1" data-price-cents="500" selected>P1</option></select></div>' +
      '<span class="kw-line-locked-caption">2 fulfilled</span></td>' +
      '<td><input name="quantity" min="2" value="2"></td><td>$5.00</td><td>$10.00</td>' +
      '<td><button type="button" data-remove-line-item>Remove</button></td></tr>' +
      '<tr data-line-item-row>' +
      '<td><input type="hidden" name="lineItemId" value="li-2"><select name="productId"><option value="p2" data-price-cents="300" selected>P2</option></select></td>' +
      '<td><input name="quantity" min="1" value="1"></td><td>$3.00</td><td>$3.00</td>' +
      '<td><button type="button" data-remove-line-item>Remove</button></td></tr>';

    document.querySelector<HTMLButtonElement>('[data-add-line-item]')!.click();
    rows = body.querySelectorAll<HTMLTableRowElement>('tr[data-line-item-row]');
    expect(rows).toHaveLength(3);
    const firstBtn = rows[0].querySelector<HTMLButtonElement>('[data-remove-line-item]')!;
    expect(firstBtn.disabled).toBe(true);
    expect(rows[1].querySelector<HTMLButtonElement>('[data-remove-line-item]')!.disabled).toBe(false);

    firstBtn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(body.querySelectorAll('tr')).toHaveLength(3);

    const clone = rows[2];
    expect(clone.hasAttribute('data-locked-line')).toBe(false);
    const cloneSelect = clone.querySelector<HTMLSelectElement>('select[name="productId"]')!;
    expect(cloneSelect.disabled).toBe(false);
    expect(cloneSelect.value).toBe('');
    expect(clone.querySelector('input[type="hidden"][name="productId"]')).toBeNull();
    expect(clone.querySelector('.kw-line-locked-caption')).toBeNull();
    expect(clone.querySelector<HTMLInputElement>('input[name="quantity"]')!.min).toBe('1');
    expect(clone.querySelector<HTMLInputElement>('input[name="quantity"]')!.value).toBe('1');
    expect(clone.querySelector<HTMLInputElement>('input[name="lineItemId"]')!.value).toBe('');
  });

  it('syncs and opens order payment QR preview for safe QR URLs only', () => {
    const qrUrl = 'https://bucket.s3.amazonaws.com/qr.png';
    const buildDom = (selectedValue: string) => {
      document.body.innerHTML =
        `<select id="kw-order-payment-method">` +
        `<option value="cash"${selectedValue === 'cash' ? ' selected' : ''}>Cash</option>` +
        `<option value="venmo" data-qr-url="${qrUrl}"${selectedValue === 'venmo' ? ' selected' : ''}>Venmo</option>` +
        `<option value="bad" data-qr-url="https://evil.example/qr.png"${selectedValue === 'bad' ? ' selected' : ''}>Bad</option>` +
        `</select>` +
        '<button id="kw-order-payment-qr-btn" data-open-order-payment-qr hidden>View QR</button>' +
        '<dialog id="kw-order-payment-qr-dialog"><h6 id="kw-order-payment-qr-title"></h6><img id="kw-order-payment-qr-img"></dialog>';
    };

    cleanup();
    buildDom('venmo');
    cleanup = installFormInteractions();
    const btn = document.getElementById('kw-order-payment-qr-btn') as HTMLButtonElement;
    expect(btn.hidden).toBe(false);

    const select = document.getElementById('kw-order-payment-method') as HTMLSelectElement;
    select.value = 'bad';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    expect(btn.hidden).toBe(true);

    select.value = 'venmo';
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { bubbles: true }));
    expect(btn.hidden).toBe(false);

    btn.click();
    const dialog = document.getElementById('kw-order-payment-qr-dialog') as HTMLDialogElement;
    const { showModal } = stubDialogMethods(dialog);
    dialog.removeAttribute('open');
    btn.click();
    expect(showModal).toHaveBeenCalledTimes(1);
    const img = document.getElementById('kw-order-payment-qr-img') as HTMLImageElement;
    expect(img.src).toBe(qrUrl);
    expect(img.alt).toBe('Venmo QR Code');
    expect(document.getElementById('kw-order-payment-qr-title')!.textContent).toBe('Venmo QR Code');

    select.value = 'bad';
    btn.click();
    expect(showModal).toHaveBeenCalledTimes(1);

    select.value = 'venmo';
    dialog.close();
    document.getElementById('kw-order-payment-qr-img')!.remove();
    document.getElementById('kw-order-payment-qr-title')!.remove();
    btn.click();
    expect(showModal).toHaveBeenCalledTimes(2);

    select.innerHTML = '<option value="">Empty</option>';
    btn.click();
    expect(showModal).toHaveBeenCalledTimes(2);

    select.remove();
    document.dispatchEvent(new Event('change', { bubbles: true }));
    btn.click();
    expect(showModal).toHaveBeenCalledTimes(2);

    buildDom('cash');
    expect((document.getElementById('kw-order-payment-qr-btn') as HTMLButtonElement).hidden).toBe(true);
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { bubbles: true }));
    expect((document.getElementById('kw-order-payment-qr-btn') as HTMLButtonElement).hidden).toBe(true);

    document.body.innerHTML = '<div id="kw-order-payment-qr-btn"></div>';
    document.getElementById('kw-order-payment-qr-btn')!.dispatchEvent(new Event('change', { bubbles: true }));
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { bubbles: true }));
    expect(document.getElementById('kw-order-payment-qr-btn')!.hasAttribute('hidden')).toBe(true);
  });

  it('sets QR img src when image starts without any src attribute (Phase 8 polish)', () => {
    const qrUrl = 'https://bucket.s3.amazonaws.com/qr.png';
    document.body.innerHTML =
      '<select id="kw-order-payment-method">' +
      `<option value="venmo" data-qr-url="${qrUrl}" selected>Venmo</option>` +
      '</select>' +
      '<button id="kw-order-payment-qr-btn" data-open-order-payment-qr>View QR</button>' +
      '<dialog id="kw-order-payment-qr-dialog"><h6 id="kw-order-payment-qr-title"></h6><img id="kw-order-payment-qr-img"></dialog>';
    cleanup();
    cleanup = installFormInteractions();

    const img = document.getElementById('kw-order-payment-qr-img') as HTMLImageElement;
    expect(img.hasAttribute('src')).toBe(false);
    document.getElementById('kw-order-payment-qr-btn')!.click();
    expect(img.hasAttribute('src')).toBe(true);
    expect(img.getAttribute('src')).toBe(qrUrl);
    expect(img.src).toBe(qrUrl);
    expect(document.getElementById('kw-order-payment-qr-dialog')?.hasAttribute('open')).toBe(true);
  });

  const openAndTrack = (dialog: HTMLDialogElement) => {
    const { showModal } = stubDialogMethods(dialog);
    return { dialog, showModal };
  };

  it('wires SS create dialog reset, weOwe default false, idempotency, safe post URL, and guards', () => {
    document.body.innerHTML =
      '<dialog id="kw-ss-create-dialog"><form hx-post="/api/ui/original">' +
      '<input type="text" name="locationName" value="Old Hall"><input type="text" name="address" value="123 St">' +
      '<input type="date" name="date" value="2026-01-01"><input type="time" name="startTime" value="08:00">' +
      '<input type="time" name="endTime" value="09:00"><input type="hidden" name="keepMe" value="unit-1">' +
      '<input type="checkbox" name="weOweEnabled" checked>' +
      '<input name="idempotencyKey" value="seed-key"><div data-dialog-error><b>bad</b></div>' +
      '</form></dialog>' +
      '<button id="c1" data-open-ss-create-dialog data-post-url="/api/ui/show-and-sells/uc1">Open</button>' +
      '<button id="c2" data-open-ss-create-dialog="kw-ss-create-dialog" data-post-url="https://evil.example/api/ui/x">Bad URL</button>' +
      '<button id="c3" data-open-ss-create-dialog="missing-dialog">Missing</button>' +
      '<div id="not-dialog"></div><button id="c4" data-open-ss-create-dialog="not-dialog">Not Dialog</button>';

    const dialog = document.getElementById('kw-ss-create-dialog') as HTMLDialogElement;
    const { showModal } = openAndTrack(dialog);
    document.getElementById('c1')!.click();
    expect(showModal).toHaveBeenCalledTimes(1);
    expect(dialog.open).toBe(true);
    for (const name of ['locationName', 'address', 'date', 'startTime', 'endTime']) {
      expect(dialog.querySelector<HTMLInputElement>(`input[name="${name}"]`)!.value).toBe('');
    }
    expect(dialog.querySelector<HTMLInputElement>('input[name="keepMe"]')!.value).toBe('unit-1');
    expect(dialog.querySelector<HTMLInputElement>('input[name="weOweEnabled"]')!.checked).toBe(false);
    expect(dialog.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!.value).not.toBe('seed-key');
    expect(dialog.querySelector('[data-dialog-error]')!.childNodes).toHaveLength(0);
    expect(dialog.querySelector('form')!.getAttribute('hx-post')).toBe('/api/ui/show-and-sells/uc1');
    expect(htmx.process).toHaveBeenCalled();

    dialog.close();
    document.getElementById('c2')!.click();
    expect(dialog.querySelector('form')!.getAttribute('hx-post')).toBe('/api/ui/show-and-sells/uc1');
    document.getElementById('c3')!.click();
    document.getElementById('c4')!.click();
    expect(showModal).toHaveBeenCalledTimes(2);

    // Dialog without a form still opens cleanly when a post URL is supplied.
    dialog.close();
    dialog.querySelector('form')!.remove();
    document.getElementById('c1')!.click();
    expect(showModal).toHaveBeenCalledTimes(3);

    cleanup();
    cleanup = installFormInteractions();
    document.getElementById('c1')!.click();
    expect(showModal).toHaveBeenCalledTimes(3);
  });

  it('wires SS edit dialog fields, original fold/multi-day window preservation, and edit invalidation', () => {
    document.body.innerHTML =
      '<dialog id="kw-ss-edit-dialog"><form>' +
      '<input name="locationName"><input name="address"><input name="date">' +
      '<input name="startTime"><input name="endTime">' +
      '<select name="splitMethod"><option value="EQUAL">Equal</option><option value="TIME_WORKED">Time</option></select>' +
      '<input name="expectedVersion"><input type="hidden" name="originalStartAt">' +
      '<input type="hidden" name="originalEndAt"><input type="hidden" name="preserveOriginalWindow" value="0">' +
      '<input name="idempotencyKey" value="old"><div data-dialog-error>err</div>' +
      '</form></dialog>' +
      '<input id="outside-date" name="date" value="2026-03-01">' +
      '<button id="e1" data-open-ss-edit-dialog data-location-name="Community Hall" data-address="9 Main St" ' +
      'data-date="2026-11-01" data-start-time="01:30" data-end-time="03:30" data-split-method="TIME_WORKED" ' +
      'data-expected-version="5" data-original-start-at="2026-11-01T08:30:00.000Z" ' +
      'data-original-end-at="2026-11-01T10:30:00.000Z" data-post-url="/api/ui/show-and-sells/e1/reschedule">Edit</button>' +
      '<button id="e2" data-open-ss-edit-dialog data-location="Alt Name" data-start="10:00" data-end="11:00" data-version="8">Alt</button>';

    const dialog = document.getElementById('kw-ss-edit-dialog') as HTMLDialogElement;
    openAndTrack(dialog);
    const preserve = dialog.querySelector<HTMLInputElement>('input[name="preserveOriginalWindow"]')!;
    document.getElementById('e1')!.click();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector<HTMLInputElement>('input[name="locationName"]')!.value).toBe('Community Hall');
    expect(dialog.querySelector<HTMLInputElement>('input[name="address"]')!.value).toBe('9 Main St');
    expect(dialog.querySelector<HTMLInputElement>('input[name="date"]')!.value).toBe('2026-11-01');
    expect(dialog.querySelector<HTMLInputElement>('input[name="startTime"]')!.value).toBe('01:30');
    expect(dialog.querySelector<HTMLInputElement>('input[name="endTime"]')!.value).toBe('03:30');
    expect(dialog.querySelector<HTMLSelectElement>('select[name="splitMethod"]')!.value).toBe('TIME_WORKED');
    expect(dialog.querySelector<HTMLInputElement>('input[name="expectedVersion"]')!.value).toBe('5');
    expect(preserve.value).toBe('1');
    expect(dialog.querySelector<HTMLInputElement>('input[name="originalStartAt"]')!.value).toBe(
      '2026-11-01T08:30:00.000Z',
    );
    expect(dialog.querySelector<HTMLInputElement>('input[name="originalEndAt"]')!.value).toBe(
      '2026-11-01T10:30:00.000Z',
    );
    expect(dialog.dataset.originalStartAt).toBe('2026-11-01T08:30:00.000Z');

    // Editing non-window field keeps preserveOriginalWindow="1"; editing window fields clears to "0".
    dialog.querySelector<HTMLInputElement>('input[name="locationName"]')!.dispatchEvent(
      new Event('input', { bubbles: true }),
    );
    expect(preserve.value).toBe('1');

    document.getElementById('outside-date')!.dispatchEvent(new Event('input', { bubbles: true }));
    expect(preserve.value).toBe('1');

    for (const [idx, field] of ['date', 'startTime', 'endTime'].entries()) {
      if (idx > 0) {
        preserve.value = '1';
        // Trigger reopen with minimal dataset to test dataset attribute fallbacks too.
        document.getElementById('e2')!.click();
        expect(preserve.value).toBe('1');
      }
      const input = dialog.querySelector<HTMLInputElement>(`input[name="${field}"]`)!;
      input.dispatchEvent(new Event(idx === 1 ? 'change' : 'input', { bubbles: true }));
      expect(preserve.value).toBe('0');
    }

    expect(dialog.querySelector<HTMLInputElement>('input[name="locationName"]')!.value).toBe('Alt Name');
    expect(dialog.querySelector<HTMLInputElement>('input[name="startTime"]')!.value).toBe('10:00');
    expect(dialog.querySelector<HTMLInputElement>('input[name="endTime"]')!.value).toBe('11:00');
    expect(dialog.querySelector<HTMLInputElement>('input[name="expectedVersion"]')!.value).toBe('8');
    expect(dialog.querySelector<HTMLInputElement>('input[name="originalStartAt"]')!.value).toBe('');
    expect(dialog.querySelector('[data-dialog-error]')!.childNodes).toHaveLength(0);

    document.body.innerHTML += '<button id="orphan-edit" data-open-ss-edit-dialog="nope">x</button>';
    document.getElementById('orphan-edit')!.click();
  });

  it('wires SS cancel dialog title, version, hx-post, reason/error reset, and idempotency', () => {
    document.body.innerHTML =
      '<dialog id="kw-ss-cancel-dialog"><h2 id="kw-ss-cancel-title">Cancel Show &amp; Sell Event</h2><form hx-post="/api/ui/old">' +
      '<span data-ss-cancel-title></span><input name="expectedVersion" value="1">' +
      '<textarea name="reason">stale reason</textarea>' +
      '<input name="idempotencyKey" value="old-key"><div data-dialog-error><span>bad</span></div>' +
      '</form></dialog>' +
      '<button id="x1" data-open-ss-cancel-dialog data-event-title="Spring Booth" data-expected-version="6" ' +
      'data-post-url="/api/ui/show-and-sells/e1/cancel">Cancel</button>' +
      '<button id="x2" data-open-ss-cancel-dialog data-title="Fallback Title" data-version="2" ' +
      'data-post-url="javascript:alert(1)">Cancel 2</button>' +
      '<button id="x3" data-open-ss-cancel-dialog="none">Missing</button>';

    const dialog = document.getElementById('kw-ss-cancel-dialog') as HTMLDialogElement;
    openAndTrack(dialog);
    document.getElementById('x1')!.click();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector('#kw-ss-cancel-title')!.textContent).toBe('Cancel Show & Sell Event');
    expect(dialog.querySelector('[data-ss-cancel-title]')!.textContent).toBe('Spring Booth');
    expect(dialog.querySelector<HTMLInputElement>('input[name="expectedVersion"]')!.value).toBe('6');
    expect(dialog.querySelector<HTMLTextAreaElement>('textarea[name="reason"]')!.value).toBe('');
    expect(dialog.querySelector('[data-dialog-error]')!.childNodes).toHaveLength(0);
    expect(dialog.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!.value).not.toBe('old-key');
    expect(dialog.querySelector('form')!.getAttribute('hx-post')).toBe('/api/ui/show-and-sells/e1/cancel');

    document.getElementById('x2')!.click();
    expect(dialog.querySelector('#kw-ss-cancel-title')!.textContent).toBe('Cancel Show & Sell Event');
    expect(dialog.querySelector('[data-ss-cancel-title]')!.textContent).toBe('Fallback Title');
    expect(dialog.querySelector('form')!.getAttribute('hx-post')).toBe('/api/ui/show-and-sells/e1/cancel');
    document.getElementById('x3')!.click();
  });

  it('wires SS time-only slot dialog fields, capacity default, and cleared error/idempotency', () => {
    document.body.innerHTML =
      '<dialog id="kw-ss-slot-dialog"><form>' +
      '<input name="startTime"><input name="endTime"><input name="capacity" value="9">' +
      '<input name="slotId" value="old"><input name="expectedVersion" value="0">' +
      '<input name="idempotencyKey" value="k0"><div data-dialog-error>bad</div>' +
      '</form></dialog>' +
      '<button id="s1" data-open-ss-slot-dialog data-start-time="09:00" data-end-time="11:00" data-capacity="4" ' +
      'data-slot-id="slot-7" data-expected-version="3">Edit Slot</button>' +
      '<button id="s2" data-open-ss-slot-dialog data-start-time="12:00" data-end-time="13:00" data-version="4">Add Slot</button>';

    const dialog = document.getElementById('kw-ss-slot-dialog') as HTMLDialogElement;
    openAndTrack(dialog);
    document.getElementById('s1')!.click();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector<HTMLInputElement>('input[name="startTime"]')!.value).toBe('09:00');
    expect(dialog.querySelector<HTMLInputElement>('input[name="endTime"]')!.value).toBe('11:00');
    expect(dialog.querySelector<HTMLInputElement>('input[name="capacity"]')!.value).toBe('4');
    expect(dialog.querySelector<HTMLInputElement>('input[name="slotId"]')!.value).toBe('slot-7');
    expect(dialog.querySelector<HTMLInputElement>('input[name="expectedVersion"]')!.value).toBe('3');
    expect(dialog.querySelector('[data-dialog-error]')!.childNodes).toHaveLength(0);
    expect(dialog.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!.value).not.toBe('k0');

    document.getElementById('s2')!.click();
    expect(dialog.querySelector<HTMLInputElement>('input[name="capacity"]')!.value).toBe('2');
    expect(dialog.querySelector<HTMLInputElement>('input[name="slotId"]')!.value).toBe('');
    expect(dialog.querySelector<HTMLInputElement>('input[name="expectedVersion"]')!.value).toBe('4');
  });

  it('wires generate slots dialog dataset, kw:init-bulk-slots event, and reset helpers', () => {
    document.body.innerHTML =
      '<dialog id="kw-generate-slots-dialog"><div x-data="kwBulkSlotGenerator">' +
      '<input name="startTime"><input name="endTime"><input name="expectedVersion">' +
      '<input name="existingCount"><input name="idempotencyKey" value="old-bulk">' +
      '</div><div data-dialog-error><b>bad</b></div></dialog>' +
      '<button id="g1" data-open-generate-slots-dialog data-start-time="10:00" data-end-time="14:00" ' +
      'data-expected-version="9" data-existing-count="3" data-existing-windows=\'["10:00-10:30"]\'>Generate</button>' +
      '<button id="g2" data-open-generate-slots-dialog data-start-time="11:00">Partial</button>';

    const dialog = document.getElementById('kw-generate-slots-dialog') as HTMLDialogElement;
    openAndTrack(dialog);
    const events: CustomEvent[] = [];
    const onInit = (evt: Event) => {
      events.push(evt as CustomEvent);
    };
    window.addEventListener('kw:init-bulk-slots', onInit);
    try {
      document.getElementById('g1')!.click();
      expect(dialog.open).toBe(true);
      expect(dialog.dataset.startTime).toBe('10:00');
      expect(dialog.dataset.endTime).toBe('14:00');
      expect(dialog.dataset.existingCount).toBe('3');
      expect(dialog.dataset.existingWindows).toBe('["10:00-10:30"]');
      const xRoot = dialog.querySelector<HTMLElement>('[x-data]')!;
      expect(xRoot.dataset.startTime).toBe('10:00');
      expect(xRoot.dataset.existingWindows).toBe('["10:00-10:30"]');
      expect(dialog.querySelector<HTMLInputElement>('input[name="startTime"]')!.value).toBe('10:00');
      expect(dialog.querySelector<HTMLInputElement>('input[name="endTime"]')!.value).toBe('14:00');
      expect(dialog.querySelector<HTMLInputElement>('input[name="expectedVersion"]')!.value).toBe('9');
      expect(dialog.querySelector<HTMLInputElement>('input[name="existingCount"]')!.value).toBe('3');
      expect(dialog.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')!.value).not.toBe('old-bulk');
      expect(dialog.querySelector('[data-dialog-error]')!.childNodes).toHaveLength(0);
      expect(events).toHaveLength(1);
      expect(events[0]!.detail).toEqual({
        startTime: '10:00',
        endTime: '14:00',
        existingCount: '3',
        existingWindows: '["10:00-10:30"]',
      });

      // Partial dataset copies only provided fields and works without an inner [x-data] wrapper.
      dialog.querySelector('[x-data]')!.remove();
      document.getElementById('g2')!.click();
      expect(dialog.dataset.startTime).toBe('11:00');
      expect(dialog.dataset.endTime).toBe('14:00');
      expect(events).toHaveLength(2);
    } finally {
      window.removeEventListener('kw:init-bulk-slots', onInit);
    }

    document.body.innerHTML = '<button id="g-missing" data-open-generate-slots-dialog="none">x</button>';
    document.getElementById('g-missing')!.click();
  });

  it('wires printable sheets lazy fetch from trigger and window event with safe URL checks', async () => {
    vi.mocked(htmx.ajax).mockClear();
    document.body.innerHTML =
      '<dialog id="kw-print-sheets-dialog" data-print-url="/api/ui/datasets/show-and-sells/e1/print">' +
      '<div id="kw-print-sheets-body"></div></dialog>' +
      '<button id="p1" data-open-print-sheets-dialog data-print-url="/api/ui/show-and-sells/e1/print">Print</button>' +
      '<button id="p2" data-open-print-sheets-dialog>Fallback Print</button>' +
      '<button id="p3" data-open-print-sheets-dialog data-print-url="https://evil.example/print">Evil</button>' +
      '<button id="p4" data-open-print-sheets-dialog data-print-url="/api/v1/show-and-sells/e1/print">V1</button>' +
      '<button id="p5" data-open-print-sheets-dialog="missing" data-print-url="/api/ui/x">Missing</button>';

    const dialog = document.getElementById('kw-print-sheets-dialog') as HTMLDialogElement;
    openAndTrack(dialog);
    const body = document.getElementById('kw-print-sheets-body')!;
    document.getElementById('p1')!.click();
    expect(dialog.open).toBe(true);
    expect(htmx.ajax).toHaveBeenCalledTimes(1);
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/ui/show-and-sells/e1/print',
      { target: body, source: dialog, swap: 'innerHTML' },
    );

    document.getElementById('p2')!.click();
    expect(htmx.ajax).toHaveBeenCalledTimes(2);
    expect(htmx.ajax).toHaveBeenLastCalledWith('get', '/api/ui/datasets/show-and-sells/e1/print', expect.any(Object));

    document.getElementById('p3')!.click();
    document.getElementById('p4')!.click();
    document.getElementById('p5')!.click();
    expect(htmx.ajax).toHaveBeenCalledTimes(2);

    // Window event paths: explicit detail URL, non-string detail URL fallback, missing detail fallback.
    window.dispatchEvent(
      new CustomEvent('kw:open-print-sheets', { detail: { printUrl: '/api/ui/show-and-sells/e1/print?sheet=pay' } }),
    );
    expect(htmx.ajax).toHaveBeenCalledTimes(3);
    window.dispatchEvent(new CustomEvent('kw:open-print-sheets', { detail: { printUrl: 42 } }));
    expect(htmx.ajax).toHaveBeenCalledTimes(4);
    window.dispatchEvent(new CustomEvent('kw:open-print-sheets'));
    expect(htmx.ajax).toHaveBeenCalledTimes(5);

    // Missing body element skips ajax but still opens dialog.
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('network down'));
    window.dispatchEvent(
      new CustomEvent('kw:open-print-sheets', { detail: { printUrl: '/api/ui/show-and-sells/e1/print' } }),
    );
    await Promise.resolve();
    body.remove();
    window.dispatchEvent(new CustomEvent('kw:open-print-sheets'));
    expect(htmx.ajax).toHaveBeenCalledTimes(6);

    dialog.setAttribute('data-print-url', 'https://evil.example/bad');
    window.dispatchEvent(new CustomEvent('kw:open-print-sheets'));
    expect(htmx.ajax).toHaveBeenCalledTimes(6);

    dialog.remove();
    window.dispatchEvent(new CustomEvent('kw:open-print-sheets'));

    // Cleanup removes the window listener.
    const otherDialog = document.createElement('dialog');
    otherDialog.id = 'kw-print-sheets-dialog';
    document.body.appendChild(otherDialog);
    cleanup();
    cleanup = installFormInteractions();
    window.dispatchEvent(new CustomEvent('kw:open-print-sheets'));
    expect(htmx.ajax).toHaveBeenCalledTimes(6);
  });

  it('recomputes live Work Confirmation total minutes on input within work forms', () => {
    document.body.innerHTML =
      '<form data-work-minutes-form>' +
      '<input type="number" data-work-minutes-input value="30">' +
      '<input type="number" data-work-minutes-input value="45">' +
      '<input type="number" data-work-minutes-input value="abc">' +
      '<input type="text" name="other">' +
      '<span data-work-total-minutes></span>' +
      '</form>' +
      '<div id="outside-work"></div>';

    const first = document.querySelectorAll<HTMLInputElement>('[data-work-minutes-input]')[0];
    first.value = '20';
    first.dispatchEvent(new Event('input', { bubbles: true }));
    const slot = document.querySelector('[data-work-total-minutes]')!;
    expect(slot.textContent).toBe('Total Confirmed Minutes: 65');

    // Any input inside the form recomputes from current minute inputs.
    document.querySelector<HTMLInputElement>('input[name="other"]')!.dispatchEvent(
      new Event('input', { bubbles: true }),
    );
    expect(slot.textContent).toBe('Total Confirmed Minutes: 65');

    // Input outside a work form does nothing; missing inner slot falls back to document-level slot.
    document.getElementById('outside-work')!.dispatchEvent(new Event('input', { bubbles: true }));
    document.querySelector('[data-work-minutes-form] span[data-work-total-minutes]')!.remove();
    const docSlot = document.createElement('div');
    docSlot.setAttribute('data-work-total-minutes', '');
    document.body.appendChild(docSlot);
    first.dispatchEvent(new Event('input', { bubbles: true }));
    expect(docSlot.textContent).toBe('Total Confirmed Minutes: 65');

    // When neither inner nor document slot exists, nothing throws.
    docSlot.remove();
    first.dispatchEvent(new Event('input', { bubbles: true }));
  });
});

describe('formInteractions auto-timezone select support', () => {
  it('auto-fills a select timezone option, avoids duplicate options, and respects change touches', () => {
    const cleanup = installFormInteractions();
    const baseOptions = new Intl.DateTimeFormat().resolvedOptions();
    const tzSpy = vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions');
    tzSpy.mockReturnValue({ ...baseOptions, timeZone: 'Pacific/Auckland' });

    document.body.innerHTML = `
      <dialog id="tz-select-dialog">
        <form>
          <select name="timezone" data-auto-timezone>
            <option value="UTC">UTC</option>
            <option value="America/Denver">America/Denver</option>
          </select>
          <div name="timezone" data-auto-timezone id="fake-tz-field"></div>
          <input name="other-tz" data-auto-timezone value="UTC" id="wrong-name-input">
        </form>
      </dialog>
      <button id="open-tz-select" data-dialog-open="tz-select-dialog">Open</button>
    `;
    const dialog = document.getElementById('tz-select-dialog')!;
    const select = dialog.querySelector<HTMLSelectElement>('select[name="timezone"]')!;

    document.getElementById('open-tz-select')!.click();
    expect(select.value).toBe('Pacific/Auckland');
    expect(select.options).toHaveLength(3);

    // Re-opening untouched select finds the existing option without appending a duplicate.
    dialog.dispatchEvent(new CustomEvent('kw:dialog-opened', { bubbles: true }));
    expect(select.options).toHaveLength(3);
    expect(select.value).toBe('Pacific/Auckland');

    // Changing the select via a change event marks tzTouched and preserves manual choice.
    select.value = 'America/Denver';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    expect(select.dataset.tzTouched).toBe('1');
    document.getElementById('open-tz-select')!.click();
    expect(select.value).toBe('America/Denver');

    // Non-input/non-select and differently named controls do not get marked touched.
    const fakeField = document.getElementById('fake-tz-field')!;
    fakeField.dispatchEvent(new Event('change', { bubbles: true }));
    expect(fakeField.getAttribute('data-tz-touched')).toBeNull();

    tzSpy.mockRestore();
    cleanup();
  });
});
