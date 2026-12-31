// cspell:ignore pdesc pprice recalc
import htmx from 'htmx.org';
import { getSafeRedirect, isSafeRedirect } from '../lib/redirect';
import { formatCents } from '../lib/reportExport';
import { isRootRelativePath, isSafeQrImageUrl, resolveSameOriginPathname } from '../lib/urlSafety';
import { clearEl, createCallout, createIcon, el } from './dom';
import {
  authenticatedFetch,
  awaitPendingTargetRetry,
  isRetryRequest,
  isStaleAuthXhr,
  MAIN_CONTENT_ID,
} from './htmxBridge';
import {
  closeModalDialog,
  getCurrentRenderSeq,
  navigate,
  openModalDialog,
  rotateFormIdempotencyKey,
  seedTargetRenderSeq,
} from './router';
import { showToast } from './toast';

interface HtmxConfirmDetail {
  issueRequest?: (skipConfirmation?: boolean) => void;
}

interface HtmxAfterRequestDetail {
  successful?: boolean;
  xhr?: { status?: number };
}

interface HtmxAfterSwapDetail {
  target?: Element | null;
}

interface HtmxBeforeSwapDetail {
  elt?: Element | null;
  xhr?: XMLHttpRequest;
  shouldSwap?: boolean;
  isError?: boolean;
  requestConfig?: {
    elt?: Element | null;
    path?: unknown;
    headers?: Record<string, string>;
    parameters?: FormData | Record<string, unknown>;
  };
  pathInfo?: { requestPath?: unknown; finalRequestPath?: unknown };
}

let pendingNoEmailIssue: ((skipConfirmation?: boolean) => void) | null = null;
let redirectTimer: number | null = null;
let redirectPath = '';
const adminTransferState: {
  profileId: string;
  accountId: string;
  newOwnerId: string;
  inFlight: boolean;
  dialog: HTMLDialogElement | null;
} = { profileId: '', accountId: '', newOwnerId: '', inFlight: false, dialog: null };
let transferSearchSeq = 0;
let transferConfirmSeq = 0;
let readOnlyToggleInFlight = false;
let readOnlyQueueGeneration = 0;
let pendingReadOnlyValue: boolean | null = null;
let lastCommittedReadOnlyValue: boolean | null = null;
let inviteRedeemInFlight = false;
let inviteRedeemGen = 0;
let activeInviteForm: HTMLFormElement | null = null;

interface AdminSearchCandidate {
  accountId: string;
  email?: string;
  givenName?: string;
  familyName?: string;
}

function readFieldValue(form: HTMLFormElement, name: string): string {
  const field = form.elements.namedItem(name);
  if (field instanceof HTMLInputElement || field instanceof HTMLSelectElement) {
    return field.value.trim();
  }
  return '';
}

function syncRequiredFieldsSubmit(form: HTMLFormElement): void {
  const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]');
  if (!submit) return;
  const required = ['profileId', 'catalogId', 'campaignName', 'campaignYear'];
  submit.disabled = required.some((name) => readFieldValue(form, name).length === 0);
}

function syncCreateCampaignSubmit(root: ParentNode = document): void {
  const form = root.querySelector<HTMLFormElement>('#kw-create-campaign-page form');
  if (form) syncRequiredFieldsSubmit(form);
}

function enableCampaignSettingsSubmit(target: Element): void {
  const form = target.closest<HTMLFormElement>('#kw-campaign-settings-page form');
  const submit = form?.querySelector<HTMLButtonElement>('button[type="submit"]');
  if (submit) submit.disabled = false;
}

function isPublicSettingsGateActive(form: HTMLFormElement): { enableBtn: HTMLButtonElement } | null {
  const enableBtn = form.querySelector<HTMLButtonElement>('button[name="action"][value="enable"]');
  const disableBtn = form.querySelector<HTMLButtonElement>('button[name="action"][value="disable"]');
  if (!enableBtn || !disableBtn?.disabled) return null;
  return { enableBtn };
}

function isInputChecked(form: HTMLFormElement, name: string): boolean {
  return form.querySelector<HTMLInputElement>(`input[name="${name}"]`)?.checked ?? false;
}

function hasAllPublicSettingsRequirements(form: HTMLFormElement): boolean {
  if (!isInputChecked(form, 'paymentAckAccepted')) return false;
  if (!isInputChecked(form, 'disclosureAckAccepted')) return false;
  return Array.from(form.querySelectorAll<HTMLInputElement>('input[name="allowedPaymentMethods"]')).some(
    (box) => box.checked,
  );
}

function syncPublicSettingsEnable(root: ParentNode = document): void {
  const form = root.querySelector<HTMLFormElement>('#kw-public-settings-section form');
  const gate = form ? isPublicSettingsGateActive(form) : null;
  if (form && gate) gate.enableBtn.disabled = !hasAllPublicSettingsRequirements(form);
}

function toggleAccordion(trigger: HTMLElement): void {
  const panelId = trigger.getAttribute('aria-controls');
  const panel = panelId ? document.getElementById(panelId) : null;
  if (!panel) return;
  const nextOpen = trigger.getAttribute('aria-expanded') !== 'true';
  trigger.setAttribute('aria-expanded', String(nextOpen));
  panel.hidden = !nextOpen;
  trigger.closest('.kw-accordion')?.setAttribute('data-open', nextOpen ? 'true' : 'false');
}

function parseIntAttr(raw: string | null): number | null {
  if (!raw) return null;
  const parsed = Number.parseInt(raw, 10);
  return Number.isFinite(parsed) ? parsed : null;
}

function parsePositiveQty(raw: string | undefined): number {
  const parsed = Number.parseInt(raw ?? '0', 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
}

function setCellText(cells: NodeListOf<HTMLTableCellElement>, index: number, text: string): void {
  if (cells[index]) cells[index].textContent = text;
}

function readSelectedPriceCents(row: HTMLTableRowElement): number | null {
  const select = row.querySelector<HTMLSelectElement>('select[name="productId"]');
  const opt = select ? select.selectedOptions[0] : undefined;
  return parseIntAttr(opt ? opt.getAttribute('data-price-cents') : null);
}

function readSelectedOptionLabel(select: HTMLSelectElement): string {
  const opt = select.selectedOptions[0];
  return (opt?.textContent ?? '').trim();
}

function syncSelectSizer(select: HTMLSelectElement | null): void {
  if (!select) return;
  const box = select.parentElement;
  if (!box?.classList.contains('kw-select-sizer')) return;
  box.setAttribute('data-selected-label', readSelectedOptionLabel(select));
}

function recalcOrderRow(row: HTMLTableRowElement): number {
  syncSelectSizer(row.querySelector<HTMLSelectElement>('select[name="productId"]'));
  const priceCents = readSelectedPriceCents(row);
  const qtyInput = row.querySelector<HTMLInputElement>('input[name="quantity"]');
  const qty = parsePositiveQty(qtyInput ? qtyInput.value : undefined);
  const cells = row.querySelectorAll('td');
  const subtotal = (priceCents ?? 0) * qty;
  setCellText(cells, 2, priceCents !== null ? formatCents(priceCents) : '—');
  setCellText(cells, 3, formatCents(subtotal));
  return subtotal;
}

function recalcOrderEditor(): void {
  const page = document.getElementById('kw-order-editor-page');
  if (!page) return;
  const rows = Array.from(page.querySelectorAll<HTMLTableRowElement>('tr[data-line-item-row]'));
  const total = rows.reduce((sum, row) => sum + recalcOrderRow(row), 0);
  const totalHeading = Array.from(page.querySelectorAll('h6')).find((h) => h.textContent?.includes('Total:'));
  if (totalHeading) totalHeading.textContent = `Total: ${formatCents(total)}`;
}

function syncLineItemRemoveButtons(tbody: Element): void {
  const rows = Array.from(tbody.querySelectorAll<HTMLTableRowElement>('tr[data-line-item-row]'));
  const single = rows.length <= 1;
  for (const row of rows) {
    const btn = row.querySelector<HTMLButtonElement>('[data-remove-line-item]');
    if (btn) btn.disabled = single || row.dataset.lockedLine === 'true';
  }
}

function clearClonedLockMarkers(clone: HTMLTableRowElement): void {
  delete clone.dataset.lockedLine;
  for (const hidden of Array.from(clone.querySelectorAll('input[type="hidden"][name="productId"]'))) {
    hidden.remove();
  }
  for (const caption of Array.from(clone.querySelectorAll('.kw-line-locked-caption'))) {
    caption.remove();
  }
}

function resetClonedOrderRow(clone: HTMLTableRowElement): void {
  clearClonedLockMarkers(clone);
  const lineItemId = clone.querySelector<HTMLInputElement>('input[name="lineItemId"]');
  if (lineItemId) lineItemId.value = '';
  const select = clone.querySelector<HTMLSelectElement>('select[name="productId"]');
  if (select) {
    select.disabled = false;
    select.value = '';
    syncSelectSizer(select);
  }
  const qty = clone.querySelector<HTMLInputElement>('input[name="quantity"]');
  if (qty) {
    qty.min = '1';
    qty.value = '1';
  }
  const cells = clone.querySelectorAll('td');
  setCellText(cells, 2, '—');
  setCellText(cells, 3, '$0.00');
}

function addOrderLineItem(): void {
  const tbody = document.querySelector('#kw-order-editor-page [data-line-items-body]');
  const template = tbody?.querySelector<HTMLTableRowElement>('tr[data-line-item-row]');
  if (!tbody || !template) return;
  const clone = template.cloneNode(true) as HTMLTableRowElement;
  resetClonedOrderRow(clone);
  tbody.appendChild(clone);
  syncLineItemRemoveButtons(tbody);
  recalcOrderEditor();
}

function isLineItemRemovalBlocked(tbody: Element, row: HTMLTableRowElement): boolean {
  if (row.dataset.lockedLine === 'true') return true;
  return tbody.querySelectorAll('tr[data-line-item-row]').length <= 1;
}

function removeOrderLineItem(btn: Element): void {
  const tbody = btn.closest('[data-line-items-body]');
  const row = btn.closest<HTMLTableRowElement>('tr[data-line-item-row]');
  if (!tbody || !row || isLineItemRemovalBlocked(tbody, row)) return;
  row.remove();
  syncLineItemRemoveButtons(tbody);
  recalcOrderEditor();
}

function buildRemoveProductButton(index: number): HTMLButtonElement {
  return el('button', {
    className: 'kw-icon-btn kw-icon-btn--sm kw-icon-btn--error',
    attrs: { type: 'button', 'aria-label': `Remove product ${index}`, 'data-remove-product-row': '' },
    children: [createIcon('Delete', 'kw-icon--sm')],
  });
}

function renumberProductField(row: Element, dialogId: string, index: number, suffix: string, name: string): void {
  const input = row.querySelector<HTMLInputElement | HTMLTextAreaElement>(`[name="${name}"]`);
  const label = input?.closest('.kw-field')?.querySelector<HTMLLabelElement>('label');
  const id = `${dialogId}-${suffix}-${index}`;
  if (input) input.id = id;
  if (label) label.setAttribute('for', id);
}

function syncProductRowRemoveButton(row: Element, index: number, show: boolean): void {
  const header = row.querySelector('.kw-row.kw-row--between');
  const existing = row.querySelector<HTMLButtonElement>('[data-remove-product-row]');
  if (!show) {
    existing?.remove();
    return;
  }
  if (existing) {
    existing.setAttribute('aria-label', `Remove product ${index}`);
    return;
  }
  header?.appendChild(buildRemoveProductButton(index));
}

function renumberProductRows(list: Element, dialogId: string): void {
  const rows = Array.from(list.querySelectorAll('[data-product-row]'));
  const showRemove = rows.length > 1;
  rows.forEach((row, idx) => {
    const number = idx + 1;
    const heading = row.querySelector('h6.kw-subtitle2');
    if (heading) heading.textContent = `Product ${number}`;
    renumberProductField(row, dialogId, number, 'pname', 'productName');
    renumberProductField(row, dialogId, number, 'pdesc', 'description');
    renumberProductField(row, dialogId, number, 'pprice', 'price');
    syncProductRowRemoveButton(row, number, showRemove);
  });
}

function clearClonedProductRow(clone: HTMLElement): void {
  for (const field of clone.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('input, textarea')) {
    field.value = '';
    field.closest('.kw-field--floating')?.classList.remove('kw-field--filled');
  }
}

function addCatalogProductRow(btn: Element): void {
  const dialogId = btn.getAttribute('data-add-product-row') ?? '';
  const list = btn.closest('[data-product-list]');
  const firstRow = list?.querySelector<HTMLElement>('[data-product-row]');
  if (!list || !firstRow) return;
  const clone = firstRow.cloneNode(true) as HTMLElement;
  clearClonedProductRow(clone);
  list.appendChild(clone);
  renumberProductRows(list, dialogId);
}

function removeCatalogProductRow(btn: Element): void {
  const list = btn.closest('[data-product-list]');
  const row = btn.closest('[data-product-row]');
  if (!list || !row) return;
  if (list.querySelectorAll('[data-product-row]').length <= 1) return;
  row.remove();
  const dialog = btn.closest('dialog');
  renumberProductRows(list, dialog ? dialog.id : '');
}

function readSlotBound(editor: Element, attr: string, fallback: number): number {
  const parsed = parseIntAttr(editor.getAttribute(attr));
  return parsed !== null && parsed >= 0 ? parsed : fallback;
}

function renumberedSlotId(rawId: string, num: number): string {
  return /-\d+$/.test(rawId) ? rawId.replace(/-\d+$/, `-${num}`) : `${rawId}-${num}`;
}

function renumberSlotRow(row: Element, num: number): void {
  const idMap = new Map<string, string>();
  for (const control of Array.from(row.querySelectorAll<HTMLElement>('[id]'))) {
    const nextId = renumberedSlotId(control.id, num);
    idMap.set(control.id, nextId);
    control.id = nextId;
  }
  for (const label of Array.from(row.querySelectorAll<HTMLLabelElement>('label[for]'))) {
    const mapped = idMap.get(label.getAttribute('for') ?? '');
    if (mapped) label.setAttribute('for', mapped);
  }
}

function syncSlotEditor(editor: Element): void {
  const list = editor.querySelector('[data-ss-slots-list]');
  const rows = list ? Array.from(list.querySelectorAll('[data-ss-slot-row]')) : [];
  const maxSlots = readSlotBound(editor, 'data-max-slots', 20);
  const minSlots = readSlotBound(editor, 'data-min-slots', 1);
  const addBtn = editor.querySelector<HTMLButtonElement>('[data-ss-add-slot]');
  if (addBtn) addBtn.disabled = rows.length >= maxSlots;
  const canRemoveCount = rows.length > minSlots;
  rows.forEach((row, idx) => {
    renumberSlotRow(row, idx + 1);
    const removeBtn = row.querySelector<HTMLButtonElement>('[data-ss-remove-slot]');
    if (removeBtn) {
      removeBtn.disabled = !canRemoveCount || row.getAttribute('data-has-signups') === 'true';
    }
  });
}

function syncAllSlotEditors(root: ParentNode = document): void {
  for (const editor of Array.from(root.querySelectorAll('[data-ss-slots-editor]'))) {
    syncSlotEditor(editor);
  }
}

function resolveSlotEditorContext(btn: Element): { editor: Element; list: Element } | null {
  const editor = btn.closest('[data-ss-slots-editor]');
  const list = editor?.querySelector('[data-ss-slots-list]');
  return editor && list ? { editor, list } : null;
}

function handleAddSlot(btn: Element): void {
  const ctx = resolveSlotEditorContext(btn);
  const template = ctx?.editor.querySelector<HTMLTemplateElement>('template[data-ss-slot-template]');
  if (!ctx || !template) return;
  const maxSlots = readSlotBound(ctx.editor, 'data-max-slots', 20);
  if (ctx.list.querySelectorAll('[data-ss-slot-row]').length >= maxSlots) {
    syncSlotEditor(ctx.editor);
    return;
  }
  ctx.list.appendChild(template.content.cloneNode(true));
  syncSlotEditor(ctx.editor);
  rotateFormIdempotencyKeyOnce(ctx.editor);
}

function handleRemoveSlot(btn: Element): void {
  const ctx = resolveSlotEditorContext(btn);
  const row = btn.closest('[data-ss-slot-row]');
  if (!ctx || !row || row.getAttribute('data-has-signups') === 'true') return;
  const minSlots = readSlotBound(ctx.editor, 'data-min-slots', 1);
  if (ctx.list.querySelectorAll('[data-ss-slot-row]').length <= minSlots) return;
  row.remove();
  syncSlotEditor(ctx.editor);
  rotateFormIdempotencyKeyOnce(ctx.editor);
}

function recalcPublicOrderTotal(form: Element): void {
  const rows = Array.from(form.querySelectorAll<HTMLElement>('[data-testid^="product-row-"]'));
  const total = rows.reduce((sum, row) => {
    const priceCents = parseIntAttr(row.getAttribute('data-price-cents')) ?? 0;
    const qty = parsePositiveQty(row.querySelector<HTMLInputElement>('input[type="number"]')?.value);
    return sum + priceCents * qty;
  }, 0);
  const label = form.querySelector('[data-testid="order-total"]');
  if (label) label.textContent = `Estimated total: ${formatCents(total)}`;
}

function renderSelectedPaymentQr(radio: HTMLInputElement): void {
  const slot = document.getElementById('kw-public-payment-qr-slot');
  if (!slot) return;
  clearEl(slot);
  const qr = document.createElement('kw-qr-payment');
  qr.setAttribute('data-qr-url', radio.getAttribute('data-qr-url') ?? '');
  qr.setAttribute('data-method-name', radio.value);
  slot.appendChild(qr);
}

function shouldPromptNoEmail(form: HTMLFormElement): boolean {
  if (form.dataset.noEmailConfirmed === '1') return false;
  return (form.querySelector<HTMLInputElement>('#kw-po-email')?.value.trim() ?? '').length === 0;
}

function promptNoEmailDialog(evt: Event, form: HTMLFormElement): void {
  const dialog = form.querySelector<HTMLDialogElement>('#kw-no-email-dialog');
  if (!dialog) return;
  evt.preventDefault();
  pendingNoEmailIssue = (evt as CustomEvent<HtmxConfirmDetail>).detail?.issueRequest ?? null;
  openModalDialog(dialog);
}

function handlePublicOrderConfirm(evt: Event): void {
  if (!(evt.target instanceof Element)) return;
  const form = evt.target.closest<HTMLFormElement>('form[data-public-order-form]');
  if (form && shouldPromptNoEmail(form)) promptNoEmailDialog(evt, form);
}

function handleNoEmailContinue(btn: Element): void {
  const form = btn.closest<HTMLFormElement>('form[data-public-order-form]');
  const dialog = btn.closest('dialog');
  const issue = pendingNoEmailIssue;
  pendingNoEmailIssue = null;
  if (dialog instanceof HTMLDialogElement) closeModalDialog(dialog);
  if (!form) return;
  form.dataset.noEmailConfirmed = '1';
  if (issue) {
    issue(true);
    return;
  }
  htmx.trigger(form, 'submit');
}

function isStatusOk(status: number | undefined): boolean {
  const code = status ?? 0;
  return code >= 200 && code < 300;
}

function isRequestSuccessful(detail: HtmxAfterRequestDetail | undefined): boolean {
  const status = detail?.xhr?.status;
  if (typeof status === 'number') return isStatusOk(status);
  return detail?.successful === true;
}

function closeCatalogDeleteDialog(target: Element): void {
  const dialog = document.getElementById(target.getAttribute('data-admin-catalog-delete') ?? '');
  if (dialog instanceof HTMLDialogElement) closeModalDialog(dialog);
}

function reloadAdminCatalogsAfterDelete(target: Element): void {
  closeCatalogDeleteDialog(target);
  const panel = document.getElementById('kw-admin-tab-panel');
  if (panel) {
    void Promise.resolve(
      htmx.ajax('get', '/api/ui/admin/catalogs', { target: panel, source: panel, swap: 'innerHTML' }),
    ).catch(() => {});
  }
}

function attrValue(el: Element, name: string): string {
  return el.getAttribute(name) ?? '';
}

function readFirstAttr(el: Element, names: readonly string[]): string {
  for (const name of names) {
    const value = el.getAttribute(name);
    if (value !== null) return value;
  }
  return '';
}

function freshIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `kw-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}

function setDialogIdempotencyKey(dialog: ParentNode): void {
  const input = dialog.querySelector<HTMLInputElement>('input[name="idempotencyKey"]');
  if (input) input.value = freshIdempotencyKey();
}

function setInputValue(scope: ParentNode, selector: string, value: string): void {
  const input = scope.querySelector<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>(selector);
  if (input) input.value = value;
}

function setCheckboxChecked(scope: ParentNode, selector: string, checked: boolean): void {
  for (const input of scope.querySelectorAll<HTMLInputElement>(selector)) {
    input.checked = checked;
  }
}

function clearDialogFields(scope: ParentNode, selector: string): void {
  for (const field of Array.from(scope.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(selector))) {
    field.value = '';
    field.closest('.kw-field--floating')?.classList.remove('kw-field--filled');
  }
}

function clearDialogErrorSlots(dialog: ParentNode): void {
  for (const slot of Array.from(dialog.querySelectorAll('[data-dialog-error]'))) {
    clearEl(slot);
  }
}

function setSlotText(scope: ParentNode, selector: string, text: string): void {
  const slot = scope.querySelector<HTMLElement>(selector);
  if (slot) slot.textContent = text;
}

function openStockDialogFromTrigger(btn: Element): void {
  const dialogId = btn.getAttribute('data-open-stock-dialog');
  const dialog = dialogId ? document.getElementById(dialogId) : null;
  if (!(dialog instanceof HTMLDialogElement)) return;
  setInputValue(dialog, 'input[name="productId"]', attrValue(btn, 'data-product-id'));
  setInputValue(dialog, 'input[name="expectedVersion"]', readFirstAttr(btn, ['data-expected-version', 'data-version']));
  setSlotText(dialog, '[data-stock-dialog-product]', attrValue(btn, 'data-product-name'));
  setSlotText(dialog, '[data-stock-dialog-current]', attrValue(btn, 'data-current-on-order'));
  clearDialogFields(dialog, 'input[name="quantity"], input[name="quantityDelta"], input[name="reason"], textarea[name="reason"]');
  clearDialogErrorSlots(dialog);
  setDialogIdempotencyKey(dialog);
  openModalDialog(dialog);
}

function syncCustodyBalanceVersion(scope: ParentNode): void {
  const select = scope.querySelector<HTMLSelectElement>('select[name="productId"]');
  const input = scope.querySelector<HTMLInputElement>('input[name="expectedBalanceVersion"]');
  if (!select || !input) return;
  input.value = select.selectedOptions[0]?.getAttribute('data-version') ?? '';
}

function handleCustodyProductChange(select: HTMLSelectElement): void {
  const dialog = select.closest('#kw-issue-custody-dialog');
  if (!dialog || !select.matches('select[name="productId"]')) return;
  syncCustodyBalanceVersion(dialog);
}

function openCustodyIssueDialog(): void {
  const dialog = document.getElementById('kw-issue-custody-dialog');
  if (!(dialog instanceof HTMLDialogElement)) return;
  clearDialogFields(dialog, 'input:not([type="hidden"]), textarea');
  clearDialogErrorSlots(dialog);
  setDialogIdempotencyKey(dialog);
  syncCustodyBalanceVersion(dialog);
  openModalDialog(dialog);
}

function resolveDialogFormWithPostUrl(
  dialogId: string,
  postUrl: string | null,
): { dialog: HTMLDialogElement; form: HTMLFormElement } | null {
  const dialog = document.getElementById(dialogId);
  if (!(dialog instanceof HTMLDialogElement)) return null;
  const form = dialog.querySelector('form');
  if (!form || !isSafeRefreshUrl(postUrl, '/api/ui/')) return null;
  form.setAttribute('hx-post', postUrl);
  return { dialog, form };
}

function openFulfillDialog(btn: Element): void {
  const resolved = resolveDialogFormWithPostUrl('kw-fulfill-line-dialog', btn.getAttribute('data-post-url'));
  if (!resolved) return;
  const { dialog, form } = resolved;
  setInputValue(form, 'input[name="lineItemId"]', attrValue(btn, 'data-line-item-id'));
  setInputValue(
    form,
    'input[name="expectedFulfillmentVersion"]',
    readFirstAttr(btn, ['data-expected-version', 'data-fulfillment-version', 'data-version']),
  );
  const remaining = attrValue(btn, 'data-remaining');
  const qty = form.querySelector<HTMLInputElement>('input[name="quantity"]');
  if (qty) {
    qty.max = remaining;
    qty.value = remaining;
  }
  const source = form.querySelector<HTMLSelectElement>('select[name="source"]');
  if (source) source.value = '';
  clearDialogFields(form, 'input[name="reason"], textarea[name="reason"]');
  clearDialogErrorSlots(dialog);
  setDialogIdempotencyKey(dialog);
  setSlotText(dialog, '[data-fulfill-dialog-summary]', attrValue(btn, 'data-summary'));
  htmx.process?.(form);
  openModalDialog(dialog);
}

function openReverseDialog(btn: Element): void {
  const resolved = resolveDialogFormWithPostUrl('kw-reverse-fulfillment-dialog', btn.getAttribute('data-post-url'));
  if (!resolved) return;
  const { dialog, form } = resolved;
  setInputValue(
    form,
    'input[name="expectedFulfillmentVersion"]',
    readFirstAttr(btn, ['data-expected-version', 'data-fulfillment-version', 'data-version']),
  );
  clearDialogFields(form, 'textarea[name="reason"], input[name="reason"]');
  clearDialogErrorSlots(dialog);
  setDialogIdempotencyKey(dialog);
  setSlotText(dialog, '[data-reverse-dialog-summary]', attrValue(btn, 'data-summary'));
  htmx.process?.(form);
  openModalDialog(dialog);
}

function handleDialogFormAfterRequest(evt: Event): void {
  if (!(evt.target instanceof Element)) return;
  const form = evt.target.closest('form[hx-post]');
  const dialog = form?.closest('dialog[open]');
  if (!(dialog instanceof HTMLDialogElement)) return;
  if (isRequestSuccessful((evt as CustomEvent<HtmxAfterRequestDetail>).detail)) {
    closeModalDialog(dialog);
  }
}

function readOrderPaymentMethodOption(): HTMLOptionElement | undefined {
  const select = document.getElementById('kw-order-payment-method');
  if (!(select instanceof HTMLSelectElement)) return undefined;
  return select.selectedOptions[0];
}

function syncOrderPaymentQrButton(): void {
  const btn = document.getElementById('kw-order-payment-qr-btn');
  if (!btn) return;
  const opt = readOrderPaymentMethodOption();
  btn.hidden = !isSafeQrImageUrl(opt?.getAttribute('data-qr-url'));
}

function readOrderPaymentQrSelection(): { url: string; label: string } | null {
  const opt = readOrderPaymentMethodOption();
  const url = opt ? opt.getAttribute('data-qr-url') : null;
  if (!url || !isSafeQrImageUrl(url)) return null;
  return { url, label: readOptionTextLabel(opt) };
}

function readOptionTextLabel(opt: HTMLOptionElement | undefined): string {
  return opt ? (opt.textContent ?? '').trim() : '';
}

function openOrderPaymentQrDialog(): void {
  const selection = readOrderPaymentQrSelection();
  const dialog = document.getElementById('kw-order-payment-qr-dialog');
  if (!selection || !(dialog instanceof HTMLDialogElement)) return;
  const img = document.getElementById('kw-order-payment-qr-img');
  if (img instanceof HTMLImageElement) {
    img.src = selection.url;
    img.alt = `${selection.label} QR Code`;
  }
  const title = document.getElementById('kw-order-payment-qr-title');
  if (title) title.textContent = `${selection.label} QR Code`;
  openModalDialog(dialog);
}

function resolveTriggerDialog(btn: Element, attr: string, defaultId: string): HTMLDialogElement | null {
  const id = attrValue(btn, attr) || defaultId;
  const dialog = document.getElementById(id);
  return dialog instanceof HTMLDialogElement ? dialog : null;
}

function applyDialogPostUrl(dialog: HTMLDialogElement, btn: Element): void {
  const postUrl = btn.getAttribute('data-post-url');
  if (!isSafeRefreshUrl(postUrl, '/api/')) return;
  const form = dialog.querySelector('form');
  if (!form) return;
  form.setAttribute('hx-post', postUrl);
  htmx.process?.(form);
}

function openSsCreateDialog(btn: Element): void {
  const dialog = resolveTriggerDialog(btn, 'data-open-ss-create-dialog', 'kw-ss-create-dialog');
  if (!dialog) return;
  clearDialogFields(
    dialog,
    'input[type="text"], input[type="date"], input[type="time"], input:not([type]), textarea',
  );
  setCheckboxChecked(dialog, 'input[name="weOweEnabled"][type="checkbox"]', false);
  setInputValue(dialog, 'input[name="weOweEnabled"]:not([type="checkbox"])', 'false');
  clearDialogErrorSlots(dialog);
  setDialogIdempotencyKey(dialog);
  applyDialogPostUrl(dialog, btn);
  openModalDialog(dialog);
}

function populateSsEditFields(dialog: HTMLDialogElement, btn: Element): void {
  setInputValue(dialog, 'input[name="locationName"]', readFirstAttr(btn, ['data-location-name', 'data-location']));
  setInputValue(dialog, 'input[name="address"]', attrValue(btn, 'data-address'));
  setInputValue(dialog, 'input[name="date"]', attrValue(btn, 'data-date'));
  setInputValue(dialog, 'input[name="startTime"]', readFirstAttr(btn, ['data-start-time', 'data-start']));
  setInputValue(dialog, 'input[name="endTime"]', readFirstAttr(btn, ['data-end-time', 'data-end']));
  setInputValue(dialog, 'select[name="splitMethod"]', attrValue(btn, 'data-split-method'));
  setInputValue(
    dialog,
    'input[name="expectedVersion"]',
    readFirstAttr(btn, ['data-expected-version', 'data-version']),
  );
}

function applyEditOriginalWindow(dialog: HTMLDialogElement, btn: Element): void {
  const originalStart = attrValue(btn, 'data-original-start-at');
  const originalEnd = attrValue(btn, 'data-original-end-at');
  dialog.dataset.originalStartAt = originalStart;
  dialog.dataset.originalEndAt = originalEnd;
  setInputValue(dialog, 'input[name="originalStartAt"]', originalStart);
  setInputValue(dialog, 'input[name="originalEndAt"]', originalEnd);
  setInputValue(dialog, 'input[name="preserveOriginalWindow"]', '1');
}

function openSsEditDialog(btn: Element): void {
  const dialog = resolveTriggerDialog(btn, 'data-open-ss-edit-dialog', 'kw-ss-edit-dialog');
  if (!dialog) return;
  populateSsEditFields(dialog, btn);
  applyEditOriginalWindow(dialog, btn);
  clearDialogErrorSlots(dialog);
  setDialogIdempotencyKey(dialog);
  applyDialogPostUrl(dialog, btn);
  openModalDialog(dialog);
}

function openSsCancelDialog(btn: Element): void {
  const dialog = resolveTriggerDialog(btn, 'data-open-ss-cancel-dialog', 'kw-ss-cancel-dialog');
  if (!dialog) return;
  setSlotText(dialog, '[data-ss-cancel-title], [data-event-title]', readFirstAttr(btn, ['data-event-title', 'data-title']));
  setInputValue(
    dialog,
    'input[name="expectedVersion"]',
    readFirstAttr(btn, ['data-expected-version', 'data-version']),
  );
  clearDialogFields(dialog, 'textarea[name="reason"], input[name="reason"]');
  clearDialogErrorSlots(dialog);
  setDialogIdempotencyKey(dialog);
  applyDialogPostUrl(dialog, btn);
  openModalDialog(dialog);
}

function openSsSlotDialog(btn: Element): void {
  const dialog = resolveTriggerDialog(btn, 'data-open-ss-slot-dialog', 'kw-ss-slot-dialog');
  if (!dialog) return;
  setInputValue(dialog, 'input[name="startTime"]', readFirstAttr(btn, ['data-start-time', 'data-start']));
  setInputValue(dialog, 'input[name="endTime"]', readFirstAttr(btn, ['data-end-time', 'data-end']));
  setInputValue(dialog, 'input[name="capacity"]', attrValue(btn, 'data-capacity') || '2');
  setInputValue(dialog, 'input[name="slotId"]', attrValue(btn, 'data-slot-id'));
  setInputValue(
    dialog,
    'input[name="expectedVersion"]',
    readFirstAttr(btn, ['data-expected-version', 'data-version']),
  );
  clearDialogFields(dialog, 'input[name="label"]');
  clearDialogErrorSlots(dialog);
  setDialogIdempotencyKey(dialog);
  applyDialogPostUrl(dialog, btn);
  openModalDialog(dialog);
}

function applyBulkSlotDataset(target: HTMLElement, btn: Element): void {
  const startTime = btn.getAttribute('data-start-time');
  const endTime = btn.getAttribute('data-end-time');
  const existingCount = btn.getAttribute('data-existing-count');
  const existingWindows = btn.getAttribute('data-existing-windows');
  if (startTime !== null) target.dataset.startTime = startTime;
  if (endTime !== null) target.dataset.endTime = endTime;
  if (existingCount !== null) target.dataset.existingCount = existingCount;
  if (existingWindows !== null) target.dataset.existingWindows = existingWindows;
}

function applyBulkDialogContext(dialog: HTMLDialogElement, btn: Element): void {
  const scope = dialog.querySelector<HTMLElement>('[x-data]') ?? dialog;
  applyBulkSlotDataset(scope, btn);
  applyBulkSlotDataset(dialog, btn);
  setInputValue(dialog, 'input[name="startTime"]', attrValue(btn, 'data-start-time'));
  setInputValue(dialog, 'input[name="endTime"]', attrValue(btn, 'data-end-time'));
  setInputValue(
    dialog,
    'input[name="expectedVersion"]',
    readFirstAttr(btn, ['data-expected-version', 'data-version']),
  );
  setInputValue(dialog, 'input[name="existingCount"]', attrValue(btn, 'data-existing-count'));
}

function openGenerateSlotsDialog(btn: Element): void {
  const dialog = resolveTriggerDialog(btn, 'data-open-generate-slots-dialog', 'kw-generate-slots-dialog');
  if (!dialog) return;
  applyBulkDialogContext(dialog, btn);
  dialog.dispatchEvent(
    new CustomEvent('kw:init-bulk-slots', {
      bubbles: true,
      detail: {
        startTime: attrValue(btn, 'data-start-time'),
        endTime: attrValue(btn, 'data-end-time'),
        existingCount: attrValue(btn, 'data-existing-count'),
        existingWindows: attrValue(btn, 'data-existing-windows'),
      },
    }),
  );
  clearDialogErrorSlots(dialog);
  setDialogIdempotencyKey(dialog);
  applyDialogPostUrl(dialog, btn);
  openModalDialog(dialog);
}

function loadAndOpenPrintSheets(dialog: HTMLDialogElement, printUrl: string | null): void {
  openModalDialog(dialog);
  if (!isSafeRefreshUrl(printUrl, '/api/ui/')) return;
  const body = document.getElementById('kw-print-sheets-body');
  if (!body) return;
  void Promise.resolve(htmx.ajax('get', printUrl, { target: body, source: dialog, swap: 'innerHTML' })).catch(() => {});
}

function openPrintSheetsFromTrigger(btn: Element): void {
  const dialog = resolveTriggerDialog(btn, 'data-open-print-sheets-dialog', 'kw-print-sheets-dialog');
  if (!dialog) return;
  const printUrl = attrValue(btn, 'data-print-url') || attrValue(dialog, 'data-print-url');
  loadAndOpenPrintSheets(dialog, printUrl);
}

function readPrintEventUrl(evt: Event): string | null {
  const detail = (evt as CustomEvent<{ printUrl?: unknown } | undefined>).detail;
  if (detail && typeof detail.printUrl === 'string') return detail.printUrl;
  return null;
}

function handleOpenPrintSheetsEvent(evt: Event): void {
  const dialog = document.getElementById('kw-print-sheets-dialog');
  if (!(dialog instanceof HTMLDialogElement)) return;
  const printUrl = readPrintEventUrl(evt) ?? attrValue(dialog, 'data-print-url');
  loadAndOpenPrintSheets(dialog, printUrl);
}

function clearPreserveWindowOnTimeEdit(target: Element): void {
  const dialog = target.closest('#kw-ss-edit-dialog');
  if (!dialog) return;
  if (!target.matches('input[name="date"], input[name="startTime"], input[name="endTime"]')) return;
  setInputValue(dialog, 'input[name="preserveOriginalWindow"]', '0');
}

function parseMinutesValue(input: HTMLInputElement): number {
  const value = Number(input.value);
  return Number.isFinite(value) ? value : 0;
}

function syncWorkMinutesTotal(form: Element): void {
  let total = 0;
  for (const input of form.querySelectorAll<HTMLInputElement>('[data-work-minutes-input]')) {
    total += parseMinutesValue(input);
  }
  const slot = form.querySelector('[data-work-total-minutes]') ?? document.querySelector('[data-work-total-minutes]');
  if (slot) slot.textContent = `Total Confirmed Minutes: ${total}`;
}

function handleWorkMinutesInput(target: Element): void {
  const form = target.closest('[data-work-minutes-form]');
  if (!form) return;
  syncWorkMinutesTotal(form);
}

function isFailedStatus(detail: HtmxAfterRequestDetail | undefined): boolean {
  return (detail?.xhr?.status ?? 0) >= 400;
}

function handleAdminCatalogDeleteAfterRequest(evt: Event): void {
  const target = evt.target instanceof Element ? evt.target.closest('[data-admin-catalog-delete]') : null;
  if (!target) return;
  const detail = (evt as CustomEvent<HtmxAfterRequestDetail>).detail;
  if (isRequestSuccessful(detail)) {
    reloadAdminCatalogsAfterDelete(target);
  } else if (isFailedStatus(detail)) {
    closeCatalogDeleteDialog(target);
  }
}

function handlePublicOrderAfterRequest(evt: Event): void {
  const form =
    evt.target instanceof Element ? evt.target.closest<HTMLFormElement>('form[data-public-order-form]') : null;
  if (form) delete form.dataset.noEmailConfirmed;
}

function isSafeRefreshUrl(rawUrl: string | null, prefix: string): rawUrl is string {
  if (!rawUrl) return false;
  const pathname = resolveSameOriginPathname(rawUrl);
  return Boolean(pathname && isSafeRedirect(rawUrl) && rawUrl.startsWith(prefix) && pathname.startsWith(prefix));
}

function reloadAdminSharesPanel(btn: Element): void {
  const refreshUrl = btn.getAttribute('data-refresh-url');
  const panel = document.getElementById('kw-user-data-tab-panel');
  if (!isSafeRefreshUrl(refreshUrl, '/api/ui/admin/') || !panel || !panel.contains(btn)) return;
  htmx.trigger?.(panel, 'htmx:abort');
  void htmx.ajax('get', refreshUrl, { target: panel, source: panel, swap: 'innerHTML' });
}

function handleAdminShareRevokeAfterRequest(evt: Event): void {
  const btn = evt.target instanceof Element ? evt.target.closest('[data-admin-share-revoke]') : null;
  if (!btn || !isRequestSuccessful((evt as CustomEvent<HtmxAfterRequestDetail>).detail)) return;
  reloadAdminSharesPanel(btn);
  showToast('Access revoked', 'success');
}

function handleAfterRequest(evt: Event): void {
  handlePublicOrderAfterRequest(evt);
  handleAdminCatalogDeleteAfterRequest(evt);
  handleAdminShareRevokeAfterRequest(evt);
  handleAcceptInviteSettled(evt);
  handleDialogFormAfterRequest(evt);
}

function handleAdminUsersRefresh(): void {
  const form = document.getElementById('kw-admin-user-search-form');
  if (form instanceof HTMLFormElement) htmx.trigger(form, 'submit');
}

function setTransferError(message: string | null): void {
  const slot = document.getElementById('kw-transfer-error');
  if (!slot) return;
  clearEl(slot);
  if (message) slot.appendChild(createCallout('error', message));
}

function syncTransferButtons(): void {
  const confirm = document.querySelector<HTMLButtonElement>('[data-admin-transfer-confirm]');
  if (confirm) confirm.disabled = adminTransferState.inFlight || adminTransferState.newOwnerId.length === 0;
  const search = document.querySelector<HTMLButtonElement>('[data-admin-transfer-search]');
  if (search) search.disabled = adminTransferState.inFlight;
}

function updateTransferTargetSummary(btn: Element): void {
  const target = document.getElementById('kw-transfer-target');
  if (!target) return;
  const sellerName = btn.getAttribute('data-seller-name') ?? '';
  const profileId = adminTransferState.profileId;
  target.textContent = sellerName ? `${sellerName} (${profileId})` : profileId;
}

function resolveTransferDialog(btn: Element): HTMLDialogElement | null {
  const id = btn.getAttribute('data-dialog-open') || 'kw-transfer-dialog';
  const node = document.getElementById(id);
  return node instanceof HTMLDialogElement ? node : null;
}

function clearTransferEmailInput(): void {
  const input = document.getElementById('kw-new-owner-email') as HTMLInputElement | null;
  if (!input) return;
  input.value = '';
  input.closest('.kw-field--floating')?.classList.remove('kw-field--filled');
}

function isTransferDialogActive(dialog: HTMLDialogElement | null): boolean {
  return Boolean(dialog && dialog === adminTransferState.dialog && dialog.isConnected);
}

function handleTransferDialogClose(): void {
  adminTransferState.dialog = null;
}

function isCurrentTransferSearch(seq: number, dialog: HTMLDialogElement | null): boolean {
  return seq === transferSearchSeq && isTransferDialogActive(dialog);
}

function isCurrentTransferConfirm(seq: number, dialog: HTMLDialogElement | null): boolean {
  return seq === transferConfirmSeq && isTransferDialogActive(dialog);
}

function resetAdminTransferState(): void {
  transferSearchSeq += 1;
  transferConfirmSeq += 1;
  adminTransferState.dialog?.removeEventListener('close', handleTransferDialogClose);
  adminTransferState.profileId = '';
  adminTransferState.accountId = '';
  adminTransferState.newOwnerId = '';
  adminTransferState.inFlight = false;
  adminTransferState.dialog = null;
  syncTransferButtons();
}

function handleAdminTransferOpen(btn: Element): void {
  resetAdminTransferState();
  adminTransferState.profileId = btn.getAttribute('data-profile-id') ?? '';
  adminTransferState.accountId = btn.getAttribute('data-account-id') ?? '';
  adminTransferState.dialog = resolveTransferDialog(btn);
  adminTransferState.dialog?.addEventListener('close', handleTransferDialogClose, { once: true });
  clearTransferEmailInput();
  updateTransferTargetSummary(btn);
  const results = document.getElementById('kw-transfer-results');
  if (results) clearEl(results);
  setTransferError(null);
  syncTransferButtons();
}

function buildTransferCandidateLabel(user: AdminSearchCandidate): HTMLLabelElement {
  const radio = el('input', {
    className: 'kw-radio',
    attrs: { type: 'radio', name: 'newOwnerAccountId', value: user.accountId },
  });
  radio.addEventListener('change', () => {
    adminTransferState.newOwnerId = user.accountId;
    syncTransferButtons();
  });
  return el('label', {
    className: 'kw-check-label',
    children: [radio, el('span', { className: 'kw-body2', text: user.email || user.accountId })],
  });
}

function renderTransferCandidates(container: HTMLElement, users: AdminSearchCandidate[]): void {
  clearEl(container);
  adminTransferState.newOwnerId = '';
  syncTransferButtons();
  const filtered = users.filter((user) => user.accountId !== adminTransferState.accountId);
  if (filtered.length === 0) {
    container.appendChild(createCallout('info', 'No matching users found.'));
    return;
  }
  for (const user of filtered) {
    container.appendChild(buildTransferCandidateLabel(user));
  }
}

function readTransferErrorMessage(err: unknown, fallback: string): string {
  return err instanceof Error ? err.message : fallback;
}

async function fetchTransferCandidates(query: string): Promise<AdminSearchCandidate[]> {
  const res = await authenticatedFetch(`/api/v1/admin/users/search?q=${encodeURIComponent(query)}`);
  if (!res.ok) throw new Error(`Search failed (${res.status})`);
  const users = (await res.json()) as AdminSearchCandidate[];
  return Array.isArray(users) ? users : [];
}

async function runTransferSearch(results: HTMLElement, query: string, dialog: HTMLDialogElement | null): Promise<void> {
  if (!isTransferDialogActive(dialog)) return;
  setTransferError(null);
  const seq = ++transferSearchSeq;
  try {
    const users = await fetchTransferCandidates(query);
    if (isCurrentTransferSearch(seq, dialog)) renderTransferCandidates(results, users);
  } catch (err: unknown) {
    if (isCurrentTransferSearch(seq, dialog)) setTransferError(readTransferErrorMessage(err, 'Search failed'));
  }
}

function readTransferQuery(): string {
  const input = document.getElementById('kw-new-owner-email') as HTMLInputElement | null;
  return input ? input.value.trim() : '';
}

function rejectShortTransferQuery(results: HTMLElement | null): void {
  transferSearchSeq += 1;
  if (results) clearEl(results);
  setTransferError('Enter at least 3 characters to search.');
}

async function handleAdminTransferSearch(): Promise<void> {
  if (adminTransferState.inFlight) return;
  const dialog = adminTransferState.dialog;
  const results = document.getElementById('kw-transfer-results');
  const query = readTransferQuery();
  adminTransferState.newOwnerId = '';
  syncTransferButtons();
  if (!results || query.length < 3) {
    rejectShortTransferQuery(results);
    return;
  }
  await runTransferSearch(results, query, dialog);
}

function reloadAdminProfilesPanel(accountId: string): void {
  const panel = document.getElementById('kw-user-data-tab-panel');
  if (!panel || !accountId) return;
  void htmx.ajax('get', `/api/ui/admin/users/${encodeURIComponent(accountId)}/tab/profiles?counts=1`, {
    target: panel,
    source: panel,
    swap: 'innerHTML',
  });
}

async function postTransferOwnership(profileId: string, newOwnerId: string): Promise<void> {
  const res = await authenticatedFetch(`/api/v1/profiles/${encodeURIComponent(profileId)}/transfer`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ newOwnerAccountId: newOwnerId }),
  });
  if (!res.ok) throw new Error(`Transfer failed (${res.status})`);
}

function finishTransferSuccess(seq: number, accountId: string, dialog: HTMLDialogElement | null): void {
  if (!isCurrentTransferConfirm(seq, dialog)) return;
  if (dialog) closeModalDialog(dialog);
  showToast('Profile ownership transferred', 'success');
  reloadAdminProfilesPanel(accountId);
}

function canStartTransferConfirm(): boolean {
  return (
    !adminTransferState.inFlight &&
    isTransferDialogActive(adminTransferState.dialog) &&
    Boolean(adminTransferState.profileId && adminTransferState.newOwnerId)
  );
}

async function handleAdminTransferConfirm(): Promise<void> {
  if (!canStartTransferConfirm()) return;
  const { profileId, accountId, newOwnerId, dialog } = adminTransferState;
  const seq = ++transferConfirmSeq;
  adminTransferState.inFlight = true;
  syncTransferButtons();
  setTransferError(null);
  try {
    await postTransferOwnership(profileId, newOwnerId);
    finishTransferSuccess(seq, accountId, dialog);
  } catch (err: unknown) {
    if (isCurrentTransferConfirm(seq, dialog)) setTransferError(readTransferErrorMessage(err, 'Transfer failed'));
  } finally {
    if (seq === transferConfirmSeq) {
      adminTransferState.inFlight = false;
      syncTransferButtons();
    }
  }
}

function clearPendingRedirect(): void {
  if (redirectTimer !== null) {
    window.clearTimeout(redirectTimer);
    redirectTimer = null;
  }
}

const REDIRECT_HOST_SELECTOR = '[data-redirect-to], [data-auto-redirect]';

function findRedirectHost(root: Element | null | undefined): Element | null {
  if (!root) return null;
  return root.matches(REDIRECT_HOST_SELECTOR) ? root : root.querySelector(REDIRECT_HOST_SELECTOR);
}

function startRedirectTimer(dest: string, delay: number): void {
  clearPendingRedirect();
  redirectPath = window.location.pathname;
  redirectTimer = window.setTimeout(() => {
    redirectTimer = null;
    if (window.location.pathname === redirectPath) navigate(dest, true);
  }, delay);
}

function redirectDelayFor(host: Element, isAutoRedirect: boolean): number {
  if (isAutoRedirect) return 2000;
  return parseIntAttr(host.getAttribute('data-redirect-after-ms')) ?? 0;
}

function scheduleRedirectIfPresent(root: Element | null | undefined): void {
  const host = findRedirectHost(root);
  if (!host) return;
  const autoDest = host.getAttribute('data-auto-redirect');
  const dest = getSafeRedirect(autoDest ?? host.getAttribute('data-redirect-to'), '');
  if (!dest || !resolveSameOriginPathname(dest)) return;
  startRedirectTimer(dest, redirectDelayFor(host, autoDest !== null));
}

function handleCopyClick(btn: Element): void {
  const value = btn.getAttribute('data-copy-value');
  if (!value || !navigator.clipboard?.writeText) return;
  void navigator.clipboard.writeText(value).catch(() => {});
}

function safeRootRelativeAttr(node: Element, attr: string): string | null {
  const raw = node.getAttribute(attr);
  if (!raw || !isRootRelativePath(raw)) return null;
  return resolveSameOriginPathname(raw);
}

function handleCopyPathClick(btn: Element): void {
  const safePath = safeRootRelativeAttr(btn, 'data-copy-path');
  const clipboard = navigator.clipboard;
  if (safePath === null || !clipboard?.writeText) return;
  void clipboard.writeText(`${window.location.origin}${safePath}`).catch(() => {});
}

function hydrateOriginPaths(root: ParentNode): void {
  for (const node of root.querySelectorAll('[data-origin-path]')) {
    const safePath = safeRootRelativeAttr(node, 'data-origin-path');
    if (safePath !== null) node.textContent = `${window.location.origin}${safePath}`;
  }
}

function detectBrowserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'America/Denver';
  } catch {
    return 'America/Denver';
  }
}

const AUTO_TIMEZONE_SELECTOR = '[name="timezone"][data-auto-timezone]';

function isAutoTimezoneField(target: Element | null): target is HTMLInputElement | HTMLSelectElement {
  return (
    (target instanceof HTMLInputElement || target instanceof HTMLSelectElement) &&
    target.matches(AUTO_TIMEZONE_SELECTOR)
  );
}

function selectTimezoneOption(select: HTMLSelectElement, timezone: string): void {
  let option = Array.from(select.options).find((opt) => opt.value === timezone);
  if (!option) {
    option = new Option(timezone, timezone);
    select.appendChild(option);
  }
  option.selected = true;
}

function applyAutoTimezoneIn(root: ParentNode): void {
  const field = root.querySelector(AUTO_TIMEZONE_SELECTOR);
  if (!isAutoTimezoneField(field) || field.dataset.tzTouched === '1') return;
  const timezone = detectBrowserTimezone();
  if (field instanceof HTMLSelectElement) {
    selectTimezoneOption(field, timezone);
    return;
  }
  field.value = timezone;
}

function markTimezoneTouched(target: Element): void {
  if (isAutoTimezoneField(target)) target.dataset.tzTouched = '1';
}

function runDialogOpenEnhancements(root: ParentNode): void {
  applyAutoTimezoneIn(root);
  hydrateOriginPaths(root);
}

function handleDialogOpenTrigger(btn: Element): void {
  const dialogId = btn.getAttribute('data-dialog-open');
  const dialog = dialogId ? document.getElementById(dialogId) : null;
  runDialogOpenEnhancements(dialog ?? document);
}

function readDialogIdFromEvent(evt: Event): string {
  const detail = (evt as CustomEvent<{ dialogId?: unknown } | undefined>).detail;
  if (!detail || typeof detail.dialogId !== 'string') return '';
  return detail.dialogId;
}

function handleDialogOpenedEvent(evt: Event): void {
  if (evt.target instanceof Element) {
    runDialogOpenEnhancements(evt.target.closest('dialog') ?? evt.target);
    return;
  }
  const dialogId = readDialogIdFromEvent(evt);
  runDialogOpenEnhancements((dialogId && document.getElementById(dialogId)) || document);
}

async function postShowReadOnlyPreference(nextValue: boolean): Promise<boolean> {
  try {
    const res = await authenticatedFetch('/api/ui/account/preferences', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        showReadOnlyProfilesPresent: 'true',
        showReadOnlyProfiles: String(nextValue),
      }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

function reloadScoutsProfiles(nextValue: boolean): void {
  const target = document.getElementById('kw-scouts-page');
  if (!target) return;
  htmx.trigger?.(target, 'htmx:abort');
  void Promise.resolve(
    htmx.ajax('get', `/api/ui/profiles?showReadOnlyProfiles=${String(nextValue)}`, {
      target,
      source: target,
      swap: 'outerHTML',
    }),
  ).catch(() => {});
}

function revertFailedReadOnlyToggle(nextValue: boolean): void {
  const switchEl = document.getElementById('show-read-only-switch');
  if (switchEl instanceof HTMLInputElement) {
    switchEl.checked = pendingReadOnlyValue ?? lastCommittedReadOnlyValue ?? !nextValue;
  }
  showToast('Could not save profile visibility preference', 'error');
}

async function applyShowReadOnlyToggle(nextValue: boolean, gen: number): Promise<boolean> {
  const saved = await postShowReadOnlyPreference(nextValue);
  if (gen !== readOnlyQueueGeneration) return false;
  if (!saved) {
    revertFailedReadOnlyToggle(nextValue);
    return false;
  }
  lastCommittedReadOnlyValue = nextValue;
  return true;
}

function maybeReloadAfterDrain(gen: number, reloadNeeded: boolean): void {
  if (gen !== readOnlyQueueGeneration || !reloadNeeded || lastCommittedReadOnlyValue === null) return;
  reloadScoutsProfiles(lastCommittedReadOnlyValue);
}

async function drainShowReadOnlyQueue(): Promise<void> {
  const gen = readOnlyQueueGeneration;
  let reloadNeeded = false;
  readOnlyToggleInFlight = true;
  try {
    while (gen === readOnlyQueueGeneration && pendingReadOnlyValue !== null) {
      const nextValue = pendingReadOnlyValue;
      pendingReadOnlyValue = null;
      if (await applyShowReadOnlyToggle(nextValue, gen)) {
        reloadNeeded = true;
      }
    }
    maybeReloadAfterDrain(gen, reloadNeeded);
  } finally {
    if (gen === readOnlyQueueGeneration) {
      readOnlyToggleInFlight = false;
      lastCommittedReadOnlyValue = null;
    }
  }
}

function handleShowReadOnlyChange(input: HTMLInputElement): void {
  if (lastCommittedReadOnlyValue === null) {
    lastCommittedReadOnlyValue = !input.checked;
  }
  pendingReadOnlyValue = input.checked;
  if (!readOnlyToggleInFlight) {
    void drainShowReadOnlyQueue();
  }
}

function handleFormSubmit(evt: Event): void {
  if (!(evt.target instanceof Element)) return;
  clearFormIdemRotated(evt.target);
  if (evt.target.closest('[data-admin-transfer-search-form]')) {
    evt.preventDefault();
    void handleAdminTransferSearch();
    return;
  }
  if (isInviteRedeemActive() && evt.target.closest('form[data-accept-invite-form]')) {
    evt.preventDefault();
    evt.stopPropagation();
  }
}

const CLICK_HANDLERS: readonly [string, (el: Element) => void][] = [
  ['.kw-accordion-trigger[aria-controls]', (node) => toggleAccordion(node as HTMLElement)],
  ['[data-add-line-item]', () => addOrderLineItem()],
  ['[data-remove-line-item]', removeOrderLineItem],
  ['[data-add-product-row]', addCatalogProductRow],
  ['[data-remove-product-row]', removeCatalogProductRow],
  ['[data-ss-add-slot]', handleAddSlot],
  ['[data-ss-remove-slot]', handleRemoveSlot],
  ['[data-testid="no-email-continue"]', handleNoEmailContinue],
  [
    '[data-testid="no-email-go-back"]',
    () => {
      pendingNoEmailIssue = null;
    },
  ],
  ['[data-admin-transfer-open]', handleAdminTransferOpen],
  ['[data-admin-transfer-confirm]', () => void handleAdminTransferConfirm()],
  ['[data-copy-value]', handleCopyClick],
  ['[data-copy-path]', handleCopyPathClick],
  ['[data-dialog-open]', handleDialogOpenTrigger],
  ['[data-open-stock-dialog]', openStockDialogFromTrigger],
  ['[data-open-custody-issue-dialog]', openCustodyIssueDialog],
  ['[data-open-fulfill-dialog]', openFulfillDialog],
  ['[data-open-reverse-dialog]', openReverseDialog],
  ['[data-open-order-payment-qr]', openOrderPaymentQrDialog],
  ['[data-open-ss-create-dialog]', openSsCreateDialog],
  ['[data-open-ss-edit-dialog]', openSsEditDialog],
  ['[data-open-ss-cancel-dialog]', openSsCancelDialog],
  ['[data-open-ss-slot-dialog]', openSsSlotDialog],
  ['[data-open-generate-slots-dialog]', openGenerateSlotsDialog],
  ['[data-open-print-sheets-dialog]', openPrintSheetsFromTrigger],
];

function handleFormClick(evt: MouseEvent): void {
  const target = evt.target instanceof Element ? evt.target : null;
  if (!target) return;
  for (const [selector, handler] of CLICK_HANDLERS) {
    const matched = target.closest(selector);
    if (matched) {
      handler(matched);
      return;
    }
  }
}

function syncFormByScope(target: Element): void {
  if (target.closest('#kw-create-campaign-page form')) syncCreateCampaignSubmit();
  if (target.closest('#kw-campaign-settings-page form')) enableCampaignSettingsSubmit(target);
  if (target.closest('#kw-public-settings-section form')) syncPublicSettingsEnable();
}

function syncOrderEditorIfLineItemField(target: Element): void {
  if (target.matches('select[name="productId"], input[name="quantity"]') && target.closest('#kw-order-editor-page')) {
    recalcOrderEditor();
  }
}

function syncPublicFormIfQty(target: Element): void {
  const publicForm = target.closest('form[data-public-order-form]');
  if (publicForm && target.matches('input[name^="qty_"]')) recalcPublicOrderTotal(publicForm);
}

function rotateJoinIdempotencyKey(target: Element): void {
  if (!target.matches('select[name="profileId"], input[name="joinCode"]')) return;
  const form = target.closest('form[data-join-submit-form]');
  if (form instanceof HTMLFormElement) rotateFormIdempotencyKey(form);
}

function handleNavSelectChange(select: HTMLSelectElement): void {
  if (!select.matches('select[data-nav-select]') || !select.value) return;
  navigate(select.value);
}

function handleNavCheckboxChange(input: HTMLInputElement): void {
  if (!input.matches('input[type="checkbox"][data-nav-checked][data-nav-unchecked]')) return;
  const dest = input.checked ? input.getAttribute('data-nav-checked') : input.getAttribute('data-nav-unchecked');
  if (dest) navigate(dest);
}

function handleChangeEvent(target: Element): void {
  if (target instanceof HTMLSelectElement) {
    handleCustodyProductChange(target);
    if (target.id === 'kw-order-payment-method') syncOrderPaymentQrButton();
    handleNavSelectChange(target);
    return;
  }
  if (target instanceof HTMLInputElement) {
    handleNavCheckboxChange(target);
    handleTypedChange(target);
  }
}

const ROTATE_IDEMPOTENCY_FORM_SELECTOR = '#kw-create-unit-dialog form, form[data-rotate-idempotency-on-edit]';

function rotateFormIdempotencyKeyOnce(target: Element): void {
  const form = target.closest<HTMLFormElement>(ROTATE_IDEMPOTENCY_FORM_SELECTOR);
  if (!form || target.getAttribute('name') === 'idempotencyKey') return;
  if (form.dataset.idemRotated === '1') return;
  rotateFormIdempotencyKey(form);
  form.dataset.idemRotated = '1';
}

function clearFormIdemRotated(target: Element): void {
  const form = target.closest<HTMLFormElement>(ROTATE_IDEMPOTENCY_FORM_SELECTOR);
  if (form) delete form.dataset.idemRotated;
}

function clearAllFormIdemRotated(): void {
  for (const form of document.querySelectorAll<HTMLFormElement>(ROTATE_IDEMPOTENCY_FORM_SELECTOR)) {
    delete form.dataset.idemRotated;
  }
}

function handleFormReset(evt: Event): void {
  if (evt.target instanceof Element) clearFormIdemRotated(evt.target);
}

function handleFormInputOrChange(evt: Event): void {
  const target = evt.target instanceof Element ? evt.target : null;
  if (!target) return;
  syncFormByScope(target);
  syncOrderEditorIfLineItemField(target);
  syncPublicFormIfQty(target);
  rotateFormIdempotencyKeyOnce(target);
  rotateJoinIdempotencyKey(target);
  markTimezoneTouched(target);
  clearPreserveWindowOnTimeEdit(target);
  handleWorkMinutesInput(target);
  if (evt.type === 'change') handleChangeEvent(target);
}

function handleTypedChange(input: HTMLInputElement): void {
  if (input.type === 'radio' && input.name === 'paymentMethod' && input.checked) {
    renderSelectedPaymentQr(input);
    return;
  }
  if (input.id === 'show-read-only-switch') {
    void handleShowReadOnlyChange(input);
  }
}

function isSubmitMinUnsatisfied(form: HTMLFormElement | null): boolean {
  const minInput = form?.querySelector<HTMLInputElement>('input[data-enable-submit-min]');
  const rawMin = minInput?.getAttribute('data-enable-submit-min');
  if (!minInput || !rawMin) return false;
  return minInput.value.trim().length < Number(rawMin);
}

function setFormLockAttr(form: HTMLFormElement, locked: boolean): void {
  if (locked) {
    form.dataset.submitLocked = '1';
  } else {
    delete form.dataset.submitLocked;
  }
}

function syncInviteFormButtons(form: HTMLFormElement, locked: boolean): void {
  setFormLockAttr(form, locked);
  const disabled = locked || isSubmitMinUnsatisfied(form);
  for (const btn of form.querySelectorAll<HTMLButtonElement>('button[type="submit"]')) {
    btn.disabled = disabled;
  }
}

function setAcceptInviteSubmitDisabled(locked: boolean): void {
  for (const form of document.querySelectorAll<HTMLFormElement>('form[data-accept-invite-form]')) {
    syncInviteFormButtons(form, locked);
  }
}

function clearAcceptInviteResult(): void {
  const slot = document.getElementById('kw-accept-invite-result');
  if (slot) clearEl(slot);
}

function resetInviteRedeemState(): void {
  inviteRedeemGen += 1;
  inviteRedeemInFlight = false;
  activeInviteForm = null;
  setAcceptInviteSubmitDisabled(false);
}

function isInviteRedeemActive(): boolean {
  if (!inviteRedeemInFlight) return false;
  if (activeInviteForm && !activeInviteForm.isConnected) {
    resetInviteRedeemState();
    return false;
  }
  return true;
}

function unlockInviteRedeemIfCurrent(gen: number): void {
  if (gen !== inviteRedeemGen) return;
  inviteRedeemInFlight = false;
  activeInviteForm = null;
  setAcceptInviteSubmitDisabled(false);
}

function beginInviteRedeem(form: HTMLFormElement): void {
  inviteRedeemGen += 1;
  inviteRedeemInFlight = true;
  activeInviteForm = form;
  setAcceptInviteSubmitDisabled(true);
  clearAcceptInviteResult();
}

function extractSwapSource(detail: HtmxBeforeSwapDetail | undefined): Element | null {
  if (!detail) return null;
  return detail.requestConfig?.elt ?? detail.elt ?? null;
}

function resolveAcceptInviteFormFromElement(source: Element | null): HTMLFormElement | null {
  const matched = source ? source.closest('form[data-accept-invite-form]') : null;
  return matched instanceof HTMLFormElement ? matched : null;
}

function isPendingAuthRetryResponse(detail: HtmxBeforeSwapDetail | undefined): boolean {
  return detail?.xhr?.status === 401 && !isRetryRequest(detail);
}

function resolveInviteForm(detail: HtmxBeforeSwapDetail | undefined): HTMLFormElement | null {
  return resolveAcceptInviteFormFromElement(extractSwapSource(detail));
}

function handleAcceptInviteBeforeRequest(evt: Event): void {
  const detail = (evt as CustomEvent<HtmxBeforeSwapDetail | undefined>).detail;
  const form = resolveInviteForm(detail);
  if (!form || isRetryRequest(detail)) return;
  if (isInviteRedeemActive()) {
    evt.preventDefault();
    return;
  }
  beginInviteRedeem(form);
}

function unlockAfterTargetRetry(target: Element | null, gen: number): void {
  if (!target) {
    unlockInviteRedeemIfCurrent(gen);
    return;
  }
  void awaitPendingTargetRetry(target).finally(() => {
    unlockInviteRedeemIfCurrent(gen);
  });
}

function isActiveInviteSettlement(detail: HtmxBeforeSwapDetail | undefined): boolean {
  if (isStaleAuthXhr(detail?.xhr)) return false;
  return resolveInviteForm(detail) === activeInviteForm;
}

function handleAcceptInviteSettled(evt: Event): void {
  if (!isInviteRedeemActive()) return;
  const detail = (evt as CustomEvent<HtmxBeforeSwapDetail | undefined>).detail;
  if (!isActiveInviteSettlement(detail)) return;
  const gen = inviteRedeemGen;
  if (isPendingAuthRetryResponse(detail)) {
    unlockAfterTargetRetry(document.getElementById('kw-accept-invite-result'), gen);
    return;
  }
  unlockInviteRedeemIfCurrent(gen);
}

function isEventInsideElement(evt: Event, container: Element): boolean {
  return evt.target instanceof Node && container.contains(evt.target);
}

interface UnitDetailRefreshPlan {
  source: Element;
  target: HTMLElement;
  url: string;
}

function pickUnitDetailRefreshUrl(root: Element, panel: HTMLElement | null): string | null {
  const rawUrl = root.getAttribute('data-refresh-url') ?? panel?.getAttribute('data-refresh-url') ?? null;
  return isSafeRefreshUrl(rawUrl, '/api/ui/units/') ? rawUrl : null;
}

function resolveUnitDetailRefreshRoot(main: HTMLElement): UnitDetailRefreshPlan | null {
  const root = main.querySelector('#kw-unit-detail-root');
  if (!root) return null;
  const panel = root.querySelector<HTMLElement>('#kw-unit-tab-panel');
  const url = pickUnitDetailRefreshUrl(root, panel);
  if (!url) return null;
  if (url.includes('/tab/') && panel) return { source: panel, target: panel, url };
  return { source: root, target: main, url };
}

function notifyUnitRefreshError(seq: number, aborted: boolean): void {
  if (seq === getCurrentRenderSeq() && !aborted) {
    showToast('Request failed due to a network error. Please try again.', 'error');
  }
}

async function runUnitDetailRefresh(refresh: UnitDetailRefreshPlan): Promise<void> {
  const seq = getCurrentRenderSeq();
  htmx.trigger?.(refresh.source, 'htmx:abort');
  let aborted = false;
  const onSendAbort = (abortEvt: Event): void => {
    if (abortEvt.target === refresh.source) aborted = true;
  };
  refresh.source.addEventListener('htmx:sendAbort', onSendAbort);
  seedTargetRenderSeq(refresh.target, seq);
  try {
    await htmx.ajax('get', refresh.url, { target: refresh.target, source: refresh.source, swap: 'innerHTML' });
    await awaitPendingTargetRetry(refresh.target);
  } catch {
    notifyUnitRefreshError(seq, aborted);
  } finally {
    refresh.source.removeEventListener('htmx:sendAbort', onSendAbort);
  }
}

function handleUnitDetailRefresh(evt: Event): void {
  const main = document.getElementById(MAIN_CONTENT_ID);
  if (!main || !isEventInsideElement(evt, main)) return;
  const refresh = resolveUnitDetailRefreshRoot(main);
  if (!refresh) return;
  void runUnitDetailRefresh(refresh);
}

function handleAfterSwap(evt: Event): void {
  syncCreateCampaignSubmit();
  syncPublicSettingsEnable();
  syncAllSlotEditors(document);
  hydrateOriginPaths(document);
  syncOrderPaymentQrButton();
  const detail = (evt as CustomEvent<HtmxAfterSwapDetail>).detail;
  scheduleRedirectIfPresent(detail?.target ?? document.body);
}

function resetReadOnlyQueueState(): void {
  readOnlyQueueGeneration += 1;
  readOnlyToggleInFlight = false;
  pendingReadOnlyValue = null;
  lastCommittedReadOnlyValue = null;
}

function handleAuthCleared(): void {
  clearPendingRedirect();
  pendingNoEmailIssue = null;
  resetAdminTransferState();
  resetReadOnlyQueueState();
  resetInviteRedeemState();
  clearAllFormIdemRotated();
}

export function installFormInteractions(): () => void {
  document.addEventListener('click', handleFormClick);
  document.addEventListener('submit', handleFormSubmit, true);
  document.addEventListener('reset', handleFormReset);
  document.addEventListener('input', handleFormInputOrChange);
  document.addEventListener('change', handleFormInputOrChange);
  document.addEventListener('kw:admin-users-refresh', handleAdminUsersRefresh);
  document.addEventListener('kw:unit-detail-refresh', handleUnitDetailRefresh);
  document.addEventListener('kw:auth-cleared', handleAuthCleared);
  document.addEventListener('kw:dialog-opened', handleDialogOpenedEvent);
  window.addEventListener('kw:open-print-sheets', handleOpenPrintSheetsEvent);
  window.addEventListener('popstate', clearPendingRedirect);
  document.body.addEventListener('htmx:confirm', handlePublicOrderConfirm);
  document.body.addEventListener('htmx:beforeRequest', handleAcceptInviteBeforeRequest);
  document.body.addEventListener('htmx:afterRequest', handleAfterRequest);
  document.body.addEventListener('htmx:sendError', handleAcceptInviteSettled);
  document.body.addEventListener('htmx:sendAbort', handleAcceptInviteSettled);
  document.body.addEventListener('htmx:timeout', handleAcceptInviteSettled);
  document.body.addEventListener('htmx:afterSwap', handleAfterSwap);
  syncCreateCampaignSubmit();
  syncPublicSettingsEnable();
  syncAllSlotEditors(document);
  syncOrderPaymentQrButton();
  return () => {
    handleAuthCleared();
    document.removeEventListener('click', handleFormClick);
    document.removeEventListener('submit', handleFormSubmit, true);
    document.removeEventListener('reset', handleFormReset);
    document.removeEventListener('input', handleFormInputOrChange);
    document.removeEventListener('change', handleFormInputOrChange);
    document.removeEventListener('kw:admin-users-refresh', handleAdminUsersRefresh);
    document.removeEventListener('kw:unit-detail-refresh', handleUnitDetailRefresh);
    document.removeEventListener('kw:auth-cleared', handleAuthCleared);
    document.removeEventListener('kw:dialog-opened', handleDialogOpenedEvent);
    window.removeEventListener('kw:open-print-sheets', handleOpenPrintSheetsEvent);
    window.removeEventListener('popstate', clearPendingRedirect);
    document.body.removeEventListener('htmx:confirm', handlePublicOrderConfirm);
    document.body.removeEventListener('htmx:beforeRequest', handleAcceptInviteBeforeRequest);
    document.body.removeEventListener('htmx:afterRequest', handleAfterRequest);
    document.body.removeEventListener('htmx:sendError', handleAcceptInviteSettled);
    document.body.removeEventListener('htmx:sendAbort', handleAcceptInviteSettled);
    document.body.removeEventListener('htmx:timeout', handleAcceptInviteSettled);
    document.body.removeEventListener('htmx:afterSwap', handleAfterSwap);
  };
}
