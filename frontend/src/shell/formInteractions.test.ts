// cspell:ignore pdesc pprice
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import htmx from 'htmx.org';
import { installFormInteractions } from './formInteractions';
import * as bridge from './htmxBridge';
import * as router from './router';
import * as toast from './toast';

vi.mock('htmx.org', () => ({
  default: {
    ajax: vi.fn().mockResolvedValue(undefined),
    trigger: vi.fn(),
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

  it('falls back from profile invite redeem to unit invite redeem on 422 not-found header only', async () => {
    document.body.innerHTML = `
      <div id="kw-accept-invite-result"></div>
      <form data-accept-invite-form>
        <input name="inviteCode" value="UNIT1234567890AB">
      </form>
      <form id="other-form"><input name="inviteCode" value="OTHER"></form>
    `;
    const form = document.querySelector<HTMLFormElement>('form[data-accept-invite-form]')!;
    const otherForm = document.getElementById('other-form')!;
    const mkXhr = (status: number, notFound: string | null) => ({
      status,
      getResponseHeader: (name: string) => (name === 'X-KW-Invite-Not-Found' ? notFound : null),
    });

    vi.mocked(htmx.ajax).mockClear();
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap'));
    for (const detail of [
      { xhr: mkXhr(400, 'true'), requestConfig: { elt: form, path: '/api/ui/profiles/invites/redeem' } },
      { xhr: mkXhr(422, null), requestConfig: { elt: form, path: '/api/ui/profiles/invites/redeem' } },
      { xhr: mkXhr(422, 'true'), requestConfig: { elt: form, path: '/api/ui/units/invites/redeem' } },
      { xhr: mkXhr(422, 'true'), pathInfo: { finalRequestPath: 'http://[bad' }, elt: form },
      { xhr: mkXhr(422, 'true'), elt: form },
      { xhr: mkXhr(422, 'true'), requestConfig: { elt: otherForm, path: '/api/ui/profiles/invites/redeem' } },
    ]) {
      const mutable = { ...detail, shouldSwap: true, isError: true };
      document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: mutable }));
      expect(mutable.shouldSwap).toBe(true);
    }
    expect(htmx.ajax).not.toHaveBeenCalled();

    const resultTarget = document.getElementById('kw-accept-invite-result')!;

    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('unit redeem offline'));
    const fallbackDetail = {
      xhr: mkXhr(422, 'true'),
      elt: form,
      pathInfo: { requestPath: '/api/ui/profiles/invites/redeem' },
      requestConfig: { parameters: new FormData(form) },
      shouldSwap: true,
      isError: true,
    };
    const respErrBubble = vi.fn();
    document.body.addEventListener('htmx:responseError', respErrBubble);
    document.body.dispatchEvent(new CustomEvent('htmx:responseError', { detail: fallbackDetail }));
    expect(respErrBubble).not.toHaveBeenCalled();
    document.body.removeEventListener('htmx:responseError', respErrBubble);

    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: fallbackDetail }));
    expect(fallbackDetail.shouldSwap).toBe(false);
    expect(fallbackDetail.isError).toBe(false);
    await Promise.resolve();
    await Promise.resolve();
    expect(htmx.ajax).toHaveBeenCalledWith('post', '/api/ui/units/invites/redeem', {
      target: resultTarget,
      source: form,
      swap: 'innerHTML',
      values: { inviteCode: 'UNIT1234567890AB' },
    });

    const recordParamDetail = {
      xhr: mkXhr(422, 'true'),
      requestConfig: {
        elt: form,
        path: '/api/ui/profiles/invites/redeem',
        parameters: { inviteCode: 'CODE1234567890AB' },
      },
      shouldSwap: true,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: recordParamDetail }));
    await Promise.resolve();
    await Promise.resolve();
    expect(htmx.ajax).toHaveBeenLastCalledWith('post', '/api/ui/units/invites/redeem', {
      target: resultTarget,
      source: form,
      swap: 'innerHTML',
      values: { inviteCode: 'CODE1234567890AB' },
    });

    form.querySelector('input')?.remove();
    const emptyCodeDetail = {
      xhr: mkXhr(422, 'true'),
      requestConfig: { elt: form, path: '/api/ui/profiles/invites/redeem' },
      shouldSwap: true,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: emptyCodeDetail }));
    await Promise.resolve();
    await Promise.resolve();
    expect(htmx.ajax).toHaveBeenLastCalledWith('post', '/api/ui/units/invites/redeem', {
      target: resultTarget,
      source: form,
      swap: 'innerHTML',
      values: { inviteCode: '' },
    });

    form.remove();
    vi.mocked(htmx.ajax).mockClear();
    const detachedDetail = {
      xhr: mkXhr(422, 'true'),
      elt: form,
      pathInfo: { requestPath: '/api/ui/profiles/invites/redeem' },
      shouldSwap: true,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: detachedDetail }));
    await Promise.resolve();
    await Promise.resolve();
    expect(htmx.ajax).not.toHaveBeenCalled();

    document.body.appendChild(form);
    resultTarget.remove();
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeSwap', { detail: { ...detachedDetail, shouldSwap: true, isError: true } }),
    );
    await Promise.resolve();
    await Promise.resolve();
    expect(htmx.ajax).not.toHaveBeenCalled();
  });

  it('locks /accept-invite across Leg 1 and Leg 2, clears prior results, unlocks on settlement, and blocks stale Leg 2', async () => {
    document.body.innerHTML = `
      <div id="kw-accept-invite-result"><p>Old result</p></div>
      <form data-accept-invite-form hx-post="/api/ui/profiles/invites/redeem">
        <input name="inviteCode" value="UNIT1234567890AB">
        <button type="submit">Accept Invite</button>
      </form>
      <div id="other"></div>
    `;
    const form = document.querySelector<HTMLFormElement>('form[data-accept-invite-form]')!;
    const submitBtn = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    const resultTarget = document.getElementById('kw-accept-invite-result')!;
    const other = document.getElementById('other')!;
    const mkXhr = (status: number, notFound: string | null) => ({
      status,
      getResponseHeader: (name: string) => (name === 'X-KW-Invite-Not-Found' ? notFound : null),
    });

    vi.mocked(htmx.ajax).mockClear();
    const leg1Req = new CustomEvent('htmx:beforeRequest', {
      cancelable: true,
      detail: { elt: form, requestConfig: { elt: form, path: '/api/ui/profiles/invites/redeem' } },
    });
    document.body.dispatchEvent(leg1Req);
    expect(leg1Req.defaultPrevented).toBe(false);
    expect(submitBtn.disabled).toBe(true);
    expect(resultTarget.textContent).toBe('');

    const dupSubmit = new Event('submit', { bubbles: true, cancelable: true });
    form.dispatchEvent(dupSubmit);
    expect(dupSubmit.defaultPrevented).toBe(true);

    const dupReq = new CustomEvent('htmx:beforeRequest', {
      cancelable: true,
      detail: { elt: form, requestConfig: { elt: form, path: '/api/ui/profiles/invites/redeem' } },
    });
    document.body.dispatchEvent(dupReq);
    expect(dupReq.defaultPrevented).toBe(true);

    const leg2Req = new CustomEvent('htmx:beforeRequest', {
      cancelable: true,
      detail: { elt: form, requestConfig: { elt: form, path: '/api/ui/units/invites/redeem' } },
    });
    document.body.dispatchEvent(leg2Req);
    expect(leg2Req.defaultPrevented).toBe(false);

    // Unrelated element afterRequest must not unlock the form.
    document.body.dispatchEvent(new CustomEvent('htmx:afterRequest', { detail: { elt: other } }));
    expect(submitBtn.disabled).toBe(true);

    // Non-fallback transport failures unlock the form.
    for (const evtName of ['htmx:afterRequest', 'htmx:sendError', 'htmx:sendAbort', 'htmx:timeout']) {
      document.body.dispatchEvent(new CustomEvent(evtName, { detail: { elt: form } }));
      expect(submitBtn.disabled).toBe(false);
      document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: form } }));
      expect(submitBtn.disabled).toBe(true);
    }

    // Leg 1 fallback keeps form locked even if Leg 1 afterRequest fires before Leg 2 settles.
    let resolveLeg2!: () => void;
    vi.mocked(htmx.ajax).mockImplementationOnce(() => new Promise<void>((r) => (resolveLeg2 = r)));
    const fallbackDetail = {
      xhr: mkXhr(422, 'true'),
      elt: form,
      pathInfo: { requestPath: '/api/ui/profiles/invites/redeem' },
      shouldSwap: true,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: fallbackDetail }));
    document.body.dispatchEvent(new CustomEvent('htmx:afterRequest', { detail: { elt: form } }));
    expect(submitBtn.disabled).toBe(true);
    await Promise.resolve();
    expect(htmx.ajax).toHaveBeenCalledTimes(1);
    resolveLeg2();
    await Promise.resolve();
    await Promise.resolve();
    expect(submitBtn.disabled).toBe(false);

    // Stale auth XHR skips responseError suppression and skips Leg 2 scheduling.
    const staleSpy = vi.spyOn(bridge, 'isStaleAuthXhr').mockReturnValue(true);
    const respBubble = vi.fn();
    document.body.addEventListener('htmx:responseError', respBubble);
    document.body.dispatchEvent(new CustomEvent('htmx:responseError', { detail: fallbackDetail }));
    expect(respBubble).toHaveBeenCalledTimes(1);
    document.body.removeEventListener('htmx:responseError', respBubble);
    vi.mocked(htmx.ajax).mockClear();
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeSwap', { detail: { ...fallbackDetail, shouldSwap: true, isError: true } }),
    );
    await Promise.resolve();
    expect(htmx.ajax).not.toHaveBeenCalled();
    staleSpy.mockRestore();

    // authEpoch changing before microtask runs aborts Leg 2 and unlocks immediately.
    const epochSpy = vi.spyOn(bridge, 'getAuthEpoch').mockReturnValue(1);
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeSwap', { detail: { ...fallbackDetail, shouldSwap: true, isError: true } }),
    );
    expect(submitBtn.disabled).toBe(true);
    epochSpy.mockReturnValue(2);
    await Promise.resolve();
    expect(htmx.ajax).not.toHaveBeenCalled();
    expect(submitBtn.disabled).toBe(false);

    // kw:auth-cleared while Leg 2 is in flight resets state cleanly.
    let resolveOldLeg2!: () => void;
    vi.mocked(htmx.ajax).mockImplementationOnce(() => new Promise<void>((r) => (resolveOldLeg2 = r)));
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeSwap', { detail: { ...fallbackDetail, shouldSwap: true, isError: true } }),
    );
    await Promise.resolve();
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    expect(submitBtn.disabled).toBe(false);
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: form } }));
    expect(submitBtn.disabled).toBe(true);
    resolveOldLeg2();
    await Promise.resolve();
    await Promise.resolve();
    expect(submitBtn.disabled).toBe(true);

    // Non-accept-invite beforeRequest is ignored.
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { elt: other } }));
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', {}));

    // Detached active invite form resets lock automatically so a fresh form works after SPA navigation.
    document.dispatchEvent(new CustomEvent('kw:auth-cleared'));
    const navOldForm = document.createElement('form');
    navOldForm.setAttribute('data-accept-invite-form', '');
    navOldForm.setAttribute('hx-post', '/api/ui/profiles/invites/redeem');
    navOldForm.innerHTML = '<input data-enable-submit-min="1" value="CODE"><button type="submit">Go</button>';
    document.body.appendChild(navOldForm);
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: navOldForm } }),
    );
    expect(navOldForm.dataset.submitLocked).toBe('1');
    navOldForm.remove();
    const freshForm = document.createElement('form');
    freshForm.setAttribute('data-accept-invite-form', '');
    freshForm.setAttribute('hx-post', '/api/ui/profiles/invites/redeem');
    freshForm.innerHTML = '<input data-enable-submit-min="1" value=""><button type="submit">Go</button>';
    document.body.appendChild(freshForm);
    const freshSubmit = freshForm.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    const freshInput = freshForm.querySelector<HTMLInputElement>('input')!;
    const freshReq = new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: freshForm } });
    document.body.dispatchEvent(freshReq);
    expect(freshReq.defaultPrevented).toBe(false);
    expect(freshSubmit.disabled).toBe(true);
    // Non-profile path settlement is ignored; profile path unlocks and respects data-enable-submit-min.
    document.body.dispatchEvent(
      new CustomEvent('htmx:afterRequest', {
        detail: { elt: freshForm, requestConfig: { path: '/api/ui/units/invites/redeem' } },
      }),
    );
    expect(freshForm.dataset.submitLocked).toBe('1');
    document.body.dispatchEvent(new CustomEvent('htmx:afterRequest', { detail: { elt: freshForm } }));
    expect(freshForm.dataset.submitLocked).toBeUndefined();
    expect(freshSubmit.disabled).toBe(true);
    freshInput.value = 'NEWCODE';
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: freshForm } }),
    );
    const retryReq = new CustomEvent('htmx:beforeRequest', {
      cancelable: true,
      detail: { elt: freshForm, requestConfig: { headers: { 'X-KW-Retry': '1' } } },
    });
    document.body.dispatchEvent(retryReq);
    expect(retryReq.defaultPrevented).toBe(false);

    // Leg 1 401 keeps form locked until awaitPendingTargetRetry resolves.
    let resolveLeg1Retry!: () => void;
    const retrySpy = vi
      .spyOn(bridge, 'awaitPendingTargetRetry')
      .mockImplementationOnce(() => new Promise<void>((r) => (resolveLeg1Retry = r)));
    document.body.dispatchEvent(
      new CustomEvent('htmx:afterRequest', {
        detail: { elt: freshForm, xhr: { status: 401 }, requestConfig: { headers: {} } },
      }),
    );
    expect(freshForm.dataset.submitLocked).toBe('1');
    resolveLeg1Retry();
    await vi.waitFor(() => expect(freshForm.dataset.submitLocked).toBeUndefined());
    expect(freshSubmit.disabled).toBe(false);

    // Leg 2 awaits pending target retry before unlocking.
    let resolveLeg2Retry!: () => void;
    retrySpy.mockImplementationOnce(() => new Promise<void>((r) => (resolveLeg2Retry = r)));
    vi.mocked(htmx.ajax).mockResolvedValueOnce(undefined);
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeSwap', {
        detail: { ...fallbackDetail, elt: freshForm, requestConfig: { elt: freshForm } },
      }),
    );
    await vi.waitFor(() => expect(typeof resolveLeg2Retry).toBe('function'));
    expect(freshForm.dataset.submitLocked).toBe('1');
    resolveLeg2Retry();
    await vi.waitFor(() => expect(freshForm.dataset.submitLocked).toBeUndefined());

    // Capture-phase submit interception stops propagation before target/bubble listeners fire while locked.
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', { cancelable: true, detail: { elt: freshForm } }),
    );
    const targetSubmitListener = vi.fn();
    freshForm.addEventListener('submit', targetSubmitListener, { once: true });
    const blockedSubmit = new Event('submit', { bubbles: true, cancelable: true });
    const stopPropSpy = vi.spyOn(blockedSubmit, 'stopPropagation');
    freshForm.dispatchEvent(blockedSubmit);
    expect(blockedSubmit.defaultPrevented).toBe(true);
    expect(stopPropSpy).toHaveBeenCalledTimes(1);
    expect(targetSubmitListener).not.toHaveBeenCalled();

    // Settlement from a different accept-invite form or stale auth XHR leaves active form locked.
    const rivalForm = document.createElement('form');
    rivalForm.setAttribute('data-accept-invite-form', '');
    rivalForm.setAttribute('hx-post', '/api/ui/profiles/invites/redeem');
    document.body.appendChild(rivalForm);
    document.body.dispatchEvent(new CustomEvent('htmx:afterRequest', { detail: { elt: rivalForm } }));
    expect(freshForm.dataset.submitLocked).toBe('1');

    const staleLeg1Spy = vi.spyOn(bridge, 'isStaleAuthXhr').mockReturnValue(true);
    document.body.dispatchEvent(new CustomEvent('htmx:afterRequest', { detail: { elt: freshForm } }));
    expect(freshForm.dataset.submitLocked).toBe('1');
    staleLeg1Spy.mockRestore();
    document.body.dispatchEvent(new CustomEvent('htmx:afterRequest', { detail: { elt: freshForm } }));
    expect(freshForm.dataset.submitLocked).toBeUndefined();

    // Create Unit dialog and opt-in forms skip idempotencyKey input and rotate once per edit cycle.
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

  it('filters join campaign options by selected profile and locks existing memberships', () => {
    const isOptDisabled = (sel: HTMLSelectElement, val: string) =>
      sel.querySelector<HTMLOptionElement>(`option[value="${val}"]`)!.disabled;
    document.body.innerHTML = `
      <form>
        <select data-join-profile-select>
          <option value="PROFILE#p1" data-membership-status="" data-membership-campaign-id="">One</option>
          <option value="PROFILE#p2" data-membership-status="" data-membership-campaign-id="">Two</option>
          <option value="PROFILE#p3" data-membership-status="ACTIVE" data-membership-campaign-id="CAMPAIGN#c3">Three</option>
        </select>
        <select data-join-campaign-select>
          <option value="">Create new</option>
          <optgroup label="One" data-profile-id="PROFILE#p1">
            <option value="CAMPAIGN#c1" data-profile-id="PROFILE#p1">C1</option>
          </optgroup>
          <optgroup label="Two" data-profile-id="PROFILE#p2">
            <option value="CAMPAIGN#c2" data-profile-id="PROFILE#p2">C2</option>
          </optgroup>
          <optgroup label="Three" data-profile-id="PROFILE#p3">
            <option value="CAMPAIGN#c3" data-profile-id="PROFILE#p3">C3</option>
          </optgroup>
        </select>
      </form>
    `;
    const profileSelect = document.querySelector<HTMLSelectElement>('[data-join-profile-select]')!;
    const campaignSelect = document.querySelector<HTMLSelectElement>('[data-join-campaign-select]')!;
    campaignSelect.value = 'CAMPAIGN#c1';
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap', { detail: {} }));
    expect(isOptDisabled(campaignSelect, 'CAMPAIGN#c1')).toBe(false);
    expect(isOptDisabled(campaignSelect, 'CAMPAIGN#c2')).toBe(true);

    profileSelect.value = 'PROFILE#p2';
    profileSelect.dispatchEvent(new Event('change', { bubbles: true }));
    expect(campaignSelect.value).toBe('');
    expect(isOptDisabled(campaignSelect, 'CAMPAIGN#c1')).toBe(true);
    expect(isOptDisabled(campaignSelect, 'CAMPAIGN#c2')).toBe(false);

    profileSelect.value = 'PROFILE#p3';
    profileSelect.dispatchEvent(new Event('change', { bubbles: true }));
    expect(campaignSelect.value).toBe('CAMPAIGN#c3');
    expect(campaignSelect.querySelector<HTMLOptGroupElement>('optgroup[data-profile-id="PROFILE#p3"]')?.disabled).toBe(
      false,
    );
    expect(isOptDisabled(campaignSelect, '')).toBe(true);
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
});
