import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as amplifyAuth from 'aws-amplify/auth';
import QRCode from 'qrcode';
import * as authUtils from '../lib/authUtils';
import * as mfaStatus from '../lib/mfaStatus';
import * as passkeyMfa from '../lib/passkeyMfa';
import * as bridge from '../shell/htmxBridge';
import * as router from '../shell/router';
import {
  KwAuthForm,
  KwChangeEmailDialog,
  KwMfaDialog,
  KwPasskeyManager,
  KwSecuritySettings,
  registerAuthIslands,
} from './auth-island';

vi.mock('htmx.org', () => ({
  default: { ajax: vi.fn().mockResolvedValue(undefined), config: {} },
}));

vi.mock('aws-amplify/auth', () => ({
  autoSignIn: vi.fn(),
  signIn: vi.fn(),
  confirmSignIn: vi.fn(),
  signInWithRedirect: vi.fn(),
  signUp: vi.fn(),
  confirmSignUp: vi.fn(),
  confirmUserAttribute: vi.fn(),
  updateUserAttribute: vi.fn(),
  resetPassword: vi.fn(),
  confirmResetPassword: vi.fn(),
  setUpTOTP: vi.fn(),
  verifyTOTPSetup: vi.fn(),
  updateMFAPreference: vi.fn(),
  updatePassword: vi.fn(),
  associateWebAuthnCredential: vi.fn(),
  listWebAuthnCredentials: vi.fn(),
  deleteWebAuthnCredential: vi.fn(),
}));

vi.mock('qrcode', () => ({
  default: { toDataURL: vi.fn().mockResolvedValue('data:image/png;base64,QR') },
}));

function submitForm(root: Element): void {
  const form = root.querySelector('form');
  if (!form) throw new Error('Expected form');
  form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
}

function findButton(root: Element, label: string, exact = false): HTMLButtonElement {
  const btn = Array.from(root.querySelectorAll('button')).find((b) =>
    exact ? b.textContent === label : Boolean(b.textContent?.includes(label)),
  );
  if (!btn) throw new Error(`Button not found: ${label}`);
  return btn;
}

describe('islands/auth-island', () => {
  const origShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal');
  const origClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close');

  const restoreDialogProto = (name: 'showModal' | 'close', descriptor: PropertyDescriptor | undefined): void => {
    if (descriptor) {
      Object.defineProperty(HTMLDialogElement.prototype, name, descriptor);
    } else {
      delete (HTMLDialogElement.prototype as unknown as Record<string, unknown>)[name];
    }
  };

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    window.history.replaceState({}, '', '/login');
    registerAuthIslands();
    vi.spyOn(router, 'navigate').mockImplementation(() => {});
    vi.spyOn(authUtils, 'checkIsFederatedSession').mockResolvedValue(false);
    vi.spyOn(authUtils, 'attemptSignOut').mockResolvedValue(undefined);
    vi.spyOn(authUtils, 'handleSignOutAndRedirect').mockResolvedValue(undefined);
    vi.spyOn(bridge, 'refreshIdToken').mockResolvedValue('id-token-1');
    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValue(new Response(null, { status: 200 }));
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValue(false);
    vi.spyOn(passkeyMfa, 'enablePasskeyMfa').mockResolvedValue(undefined);
    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockResolvedValue({ credentials: [] } as never);
    vi.mocked(amplifyAuth.setUpTOTP).mockResolvedValue({
      sharedSecret: 'SECRET123',
      getSetupUri: () => new URL('otpauth://totp/KernelWorx:test@example.com?secret=SECRET123'),
    } as never);
  });

  afterEach(() => {
    restoreDialogProto('showModal', origShowModal);
    restoreDialogProto('close', origClose);
    document.body.innerHTML = '';
    sessionStorage.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('registers all auth custom elements idempotently', () => {
    registerAuthIslands();
    expect(customElements.get('kw-auth-form')).toBe(KwAuthForm);
    expect(customElements.get('kw-mfa-dialog')).toBe(KwMfaDialog);
    expect(customElements.get('kw-passkey-manager')).toBe(KwPasskeyManager);
    expect(customElements.get('kw-security-settings')).toBe(KwSecuritySettings);
    expect(customElements.get('kw-change-email-dialog')).toBe(KwChangeEmailDialog);
  });

  it('renders heading wordmark and button links on auth forms', () => {
    const login = document.createElement('kw-auth-form');
    login.setAttribute('data-mode', 'login');
    document.body.appendChild(login);
    expect(login.querySelector('h5')?.textContent).toBe('KernelWorx');
    expect(login.querySelector('h1.kw-auth-title')?.textContent).toBe('Welcome Back');
    expect(login.querySelector('button.kw-link-btn[data-nav="/forgot-password"]')).not.toBeNull();
    expect(login.querySelector('button.kw-link-btn[data-nav="/signup"]')).not.toBeNull();
    expect(login.querySelector('a')).toBeNull();

    const signup = document.createElement('kw-auth-form');
    signup.setAttribute('data-mode', 'signup');
    document.body.appendChild(signup);
    expect(signup.querySelector('button.kw-link-btn[data-nav="/login"]')).not.toBeNull();
    expect(signup.querySelector('#kw-signup-first-name')).not.toBeNull();
    expect(signup.querySelector('#kw-signup-last-name')).not.toBeNull();
    expect(signup.querySelector('#kw-signup-city')).not.toBeNull();
    expect(signup.querySelector('#kw-signup-state')).not.toBeNull();
    const unitTypeSelect = signup.querySelector('#kw-signup-unit-type') as HTMLSelectElement;
    expect(unitTypeSelect).not.toBeNull();
    const unitTypeWrapper = unitTypeSelect.closest('.kw-field') as HTMLElement;
    expect(unitTypeWrapper.classList.contains('kw-field--filled')).toBe(false);
    unitTypeSelect.value = 'Pack';
    unitTypeSelect.dispatchEvent(new Event('change'));
    expect(unitTypeWrapper.classList.contains('kw-field--filled')).toBe(true);
    unitTypeSelect.value = '';
    unitTypeSelect.dispatchEvent(new Event('change'));
    expect(unitTypeWrapper.classList.contains('kw-field--filled')).toBe(false);
    expect(signup.querySelector('#kw-signup-unit-number')).not.toBeNull();
    expect(login.querySelectorAll('.kw-required-asterisk').length).toBe(2);

    const forgot = document.createElement('kw-auth-form');
    forgot.setAttribute('data-mode', 'forgot-password');
    document.body.appendChild(forgot);
    expect(forgot.querySelector('button.kw-link-btn[data-nav="/login"]')).not.toBeNull();
  });

  it('handles login success, TOTP challenge, passkey login, and Google redirect', async () => {
    const formEl = document.createElement('kw-auth-form');
    formEl.setAttribute('data-mode', 'login');
    document.body.appendChild(formEl);

    const email = formEl.querySelector('input[type="email"]') as HTMLInputElement;
    const pw = formEl.querySelector('input[type="password"]') as HTMLInputElement;
    email.value = 'parent@example.com';
    pw.value = 'ValidPass123456!';

    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: true,
      nextStep: { signInStep: 'DONE' },
    } as never);
    formEl.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalledWith('/home', true));

    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'CONFIRM_SIGN_IN_WITH_TOTP_CODE' },
    } as never);
    formEl.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(formEl.querySelector('input[autocomplete="one-time-code"]')).not.toBeNull());

    const codeInput = formEl.querySelector('input[autocomplete="one-time-code"]') as HTMLInputElement;
    codeInput.value = '123456';
    vi.mocked(amplifyAuth.confirmSignIn).mockResolvedValueOnce({ isSignedIn: true } as never);
    formEl.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(amplifyAuth.confirmSignIn).toHaveBeenCalledWith({ challengeResponse: '123456' }));
    const backBtn = formEl.querySelector('button[type="button"]') as HTMLButtonElement;
    await vi.waitFor(() => expect(backBtn.disabled).toBe(false));
    backBtn.click();
    const passkeyBtn = Array.from(formEl.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Passkey'),
    ) as HTMLButtonElement;
    const googleBtn = Array.from(formEl.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Google'),
    ) as HTMLButtonElement;

    passkeyBtn.click();
    await vi.waitFor(() => expect(formEl.textContent).toContain('Please enter your email address'));

    (formEl.querySelector('input[type="email"]') as HTMLInputElement).value = 'parent@example.com';
    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'CONTINUE_SIGN_IN_WITH_FIRST_FACTOR_SELECTION' },
    } as never);
    vi.mocked(amplifyAuth.confirmSignIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'CONFIRM_SIGN_IN_WITH_PASSWORD' },
    } as never);
    passkeyBtn.click();
    await vi.waitFor(() => expect(formEl.textContent).toContain('No passkey found'));

    window.history.replaceState({}, '', '/login?redirect=/scouts');
    googleBtn.click();
    await vi.waitFor(() => expect(amplifyAuth.signInWithRedirect).toHaveBeenCalledWith({ provider: 'Google' }));
  });

  it('handles signup validation, registration, and email verification', async () => {
    const formEl = document.createElement('kw-auth-form');
    formEl.setAttribute('data-mode', 'signup');
    document.body.appendChild(formEl);

    formEl.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(formEl.querySelector('[role="alert"]')?.textContent).toContain('required'));

    const email = formEl.querySelector('#kw-signup-email') as HTMLInputElement;
    const pw = formEl.querySelector('#kw-signup-password') as HTMLInputElement;
    const confirm = formEl.querySelector('#kw-signup-confirm') as HTMLInputElement;
    const age = formEl.querySelector('#kw-signup-age') as HTMLInputElement;
    email.value = 'new@example.com';
    pw.value = 'ValidPassword123!';
    confirm.value = 'ValidPassword123!';
    age.checked = true;

    vi.mocked(amplifyAuth.signUp).mockResolvedValueOnce({
      isSignUpComplete: false,
      nextStep: { signUpStep: 'CONFIRM_SIGN_UP' },
    } as never);
    formEl.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(formEl.textContent).toContain('check your email'));

    const code = formEl.querySelector('#kw-verify-code') as HTMLInputElement;
    code.value = '654321';
    vi.mocked(amplifyAuth.confirmSignUp).mockResolvedValueOnce({ isSignUpComplete: true } as never);
    vi.mocked(amplifyAuth.autoSignIn).mockRejectedValueOnce(new Error('manual login'));
    formEl.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalledWith('/login', true));
  });

  it('handles forgot-password request and confirmation', async () => {
    const formEl = document.createElement('kw-auth-form');
    formEl.setAttribute('data-mode', 'forgot-password');
    document.body.appendChild(formEl);

    const email = formEl.querySelector('#kw-forgot-email') as HTMLInputElement;
    email.value = 'user@example.com';
    vi.mocked(amplifyAuth.resetPassword).mockRejectedValueOnce(new Error('UserNotFoundException'));
    formEl.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(formEl.querySelector('[data-testid="new-password"]')).not.toBeNull());

    (formEl.querySelector('#kw-reset-code') as HTMLInputElement).value = '123456';
    (formEl.querySelector('[data-testid="new-password"]') as HTMLInputElement).value = 'StrongPassword123!';
    (formEl.querySelector('[data-testid="confirm-password"]') as HTMLInputElement).value = 'StrongPassword123!';
    vi.mocked(amplifyAuth.confirmResetPassword).mockResolvedValueOnce(undefined);
    formEl.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalledWith('/login', true));
  });

  it('opens kw-mfa-dialog, renders QR, verifies TOTP setup, wipes secret on close, and guards double-open', async () => {
    const dialog = document.createElement('kw-mfa-dialog') as KwMfaDialog;
    document.body.appendChild(dialog);
    dialog.open();

    await vi.waitFor(() => expect(QRCode.toDataURL).toHaveBeenCalled());
    expect(dialog.textContent).toContain('SECRET123');
    // Calling open() again while open must be a no-op.
    const totpCalls = vi.mocked(amplifyAuth.setUpTOTP).mock.calls.length;
    dialog.open();
    expect(vi.mocked(amplifyAuth.setUpTOTP).mock.calls.length).toBe(totpCalls);

    (dialog.querySelector('#kw-mfa-setup-code') as HTMLInputElement).value = '111222';
    vi.mocked(amplifyAuth.verifyTOTPSetup).mockResolvedValueOnce(undefined);
    vi.mocked(amplifyAuth.updateMFAPreference).mockResolvedValueOnce(undefined);
    dialog.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(authUtils.handleSignOutAndRedirect).toHaveBeenCalledTimes(1));
    expect(dialog.querySelector('dialog')!.hasAttribute('open')).toBe(false);
    expect(dialog.textContent).not.toContain('SECRET123');
    expect(dialog.querySelector('img')).toBeNull();
    expect(document.body.textContent).toContain('MFA enabled');

    dialog.open();
    await vi.waitFor(() => expect(dialog.textContent).toContain('SECRET123'));
    dialog.querySelector('dialog')!.dispatchEvent(new Event('close'));
    expect(dialog.textContent).not.toContain('SECRET123');
    dialog.close();
    expect(dialog.querySelector('dialog')!.hasAttribute('open')).toBe(false);

    // Closing while setUpTOTP is in flight must not write secret into DOM.
    let resolveTotp!: (value: unknown) => void;
    vi.mocked(amplifyAuth.setUpTOTP).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveTotp = resolve;
      }) as never,
    );
    dialog.open();
    await vi.waitFor(() => expect(typeof resolveTotp).toBe('function'));
    dialog.wipeSensitiveContent();
    dialog.close();
    resolveTotp({
      sharedSecret: 'LATE_SECRET',
      getSetupUri: () => new URL('otpauth://totp/KernelWorx:test@example.com?secret=LATE_SECRET'),
    });
    await Promise.resolve();
    expect(dialog.textContent).not.toContain('LATE_SECRET');
  });

  it('manages passkeys and security settings', async () => {
    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockResolvedValue({
      credentials: [{ credentialId: 'cred-1', friendlyCredentialName: 'Laptop' }],
    } as never);
    const settings = document.createElement('kw-security-settings');
    document.body.appendChild(settings);

    await vi.waitFor(() => expect(settings.textContent).toContain('Laptop'));
    expect(settings.textContent).toContain('Change Password');

    const oldPw = settings.querySelector('#kw-old-pw') as HTMLInputElement;
    const newPw = settings.querySelector('#kw-sec-new-pw') as HTMLInputElement;
    const confirmPw = settings.querySelector('#kw-sec-confirm-pw') as HTMLInputElement;
    oldPw.value = 'OldPassword12345!';
    newPw.value = 'NewPassword12345!';
    confirmPw.value = 'NewPassword12345!';
    vi.mocked(amplifyAuth.updatePassword).mockResolvedValueOnce(undefined);
    settings.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(settings.textContent).toContain('Password updated successfully'));

    const addBtn = Array.from(settings.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Register'),
    ) as HTMLButtonElement;
    vi.mocked(amplifyAuth.associateWebAuthnCredential).mockResolvedValueOnce(undefined);
    addBtn.click();
    await vi.waitFor(() => expect(passkeyMfa.enablePasskeyMfa).toHaveBeenCalled());

    const deleteBtn = Array.from(settings.querySelectorAll('button')).find(
      (b) => b.textContent === 'Delete',
    ) as HTMLButtonElement;
    vi.mocked(amplifyAuth.deleteWebAuthnCredential).mockResolvedValueOnce(undefined);
    deleteBtn.click();
    const confirmDel = Array.from(settings.querySelectorAll('dialog button')).find(
      (b) => b.textContent === 'Delete',
    ) as HTMLButtonElement;
    confirmDel.click();
    await vi.waitFor(() =>
      expect(amplifyAuth.deleteWebAuthnCredential).toHaveBeenCalledWith({ credentialId: 'cred-1' }),
    );
  });

  it('handles disabled MFA toggle in security settings with password re-auth', async () => {
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValueOnce(true);
    const settings = document.createElement('kw-security-settings');
    document.body.appendChild(settings);
    await vi.waitFor(() => expect(settings.textContent).toContain('Disable MFA'));

    const disableBtn = Array.from(settings.querySelectorAll('button')).find(
      (b) => b.textContent === 'Disable MFA',
    ) as HTMLButtonElement;
    vi.mocked(amplifyAuth.updatePassword).mockResolvedValueOnce(undefined);
    vi.mocked(amplifyAuth.updateMFAPreference).mockResolvedValueOnce(undefined);
    disableBtn.click();
    await vi.waitFor(() => expect(settings.querySelector('#kw-disable-mfa-pw')).not.toBeNull());
    const pwInput = settings.querySelector('#kw-disable-mfa-pw') as HTMLInputElement;
    pwInput.value = 'CurrentPass123!';
    pwInput.dispatchEvent(new Event('input'));
    submitForm(settings.querySelector('dialog')!);
    await vi.waitFor(() => {
      expect(amplifyAuth.updatePassword).toHaveBeenCalledWith({
        oldPassword: 'CurrentPass123!',
        newPassword: 'CurrentPass123!',
      });
      expect(amplifyAuth.updateMFAPreference).toHaveBeenCalledWith({ totp: 'DISABLED' });
    });
  });

  it('covers login error and TOTP failure branches', async () => {
    const login = document.createElement('kw-auth-form');
    document.body.appendChild(login);
    (login.querySelector('input[type="email"]') as HTMLInputElement).value = 'a@b.com';
    (login.querySelector('input[type="password"]') as HTMLInputElement).value = 'pw';

    vi.mocked(amplifyAuth.signIn).mockRejectedValueOnce({ message: 'Bad credentials' });
    submitForm(login);
    await vi.waitFor(() => expect(login.textContent).toContain('Bad credentials'));

    vi.mocked(amplifyAuth.signIn).mockRejectedValueOnce('plain');
    submitForm(login);
    await vi.waitFor(() => expect(login.textContent).toContain('Login failed'));

    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'UNKNOWN_STEP' },
    } as never);
    submitForm(login);
    await vi.waitFor(() => expect(login.textContent).toContain('UNKNOWN_STEP'));

    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'CONFIRM_SIGN_IN_WITH_TOTP_CODE' },
    } as never);
    submitForm(login);
    await vi.waitFor(() => expect(login.querySelector('input[autocomplete="one-time-code"]')).not.toBeNull());
    (login.querySelector('input[autocomplete="one-time-code"]') as HTMLInputElement).value = '000000';
    vi.mocked(amplifyAuth.confirmSignIn).mockResolvedValueOnce({ isSignedIn: false } as never);
    submitForm(login);
    await vi.waitFor(() => expect(login.textContent).toContain('MFA verification failed'));
    vi.mocked(amplifyAuth.confirmSignIn).mockRejectedValueOnce(new Error('Wrong code'));
    submitForm(login);
    await vi.waitFor(() => expect(login.textContent).toContain('Wrong code'));
  });

  it('covers signup validation and error branches', async () => {
    const signup = document.createElement('kw-auth-form');
    signup.setAttribute('data-mode', 'signup');
    document.body.appendChild(signup);
    (signup.querySelector('#kw-signup-email') as HTMLInputElement).value = 'bad-email';
    (signup.querySelector('#kw-signup-password') as HTMLInputElement).value = 'short';
    (signup.querySelector('#kw-signup-confirm') as HTMLInputElement).value = 'diff';
    submitForm(signup);
    await vi.waitFor(() => expect(signup.textContent).toContain('valid email'));

    (signup.querySelector('#kw-signup-email') as HTMLInputElement).value = 'ok@example.com';
    submitForm(signup);
    await vi.waitFor(() => expect(signup.textContent).toContain('15 characters'));

    (signup.querySelector('#kw-signup-password') as HTMLInputElement).value = 'ValidPassword123!';
    submitForm(signup);
    await vi.waitFor(() => expect(signup.textContent).toContain('do not match'));

    (signup.querySelector('#kw-signup-confirm') as HTMLInputElement).value = 'ValidPassword123!';
    submitForm(signup);
    await vi.waitFor(() => expect(signup.textContent).toContain('13 years'));

    (signup.querySelector('#kw-signup-age') as HTMLInputElement).checked = true;
    vi.mocked(amplifyAuth.signUp).mockResolvedValueOnce({
      isSignUpComplete: true,
      nextStep: { signUpStep: 'DONE' },
    } as never);
    submitForm(signup);
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalledWith('/login', true));

    vi.mocked(amplifyAuth.signUp).mockRejectedValueOnce(new Error('Exists'));
    submitForm(signup);
    await vi.waitFor(() => expect(signup.textContent).toContain('Exists'));
  });

  it('covers forgot-password validation and error branches', async () => {
    const forgot = document.createElement('kw-auth-form');
    forgot.setAttribute('data-mode', 'forgot-password');
    document.body.appendChild(forgot);
    (forgot.querySelector('#kw-forgot-email') as HTMLInputElement).value = 'no-at';
    submitForm(forgot);
    await vi.waitFor(() => expect(forgot.textContent).toContain('valid email'));

    (forgot.querySelector('#kw-forgot-email') as HTMLInputElement).value = 'ok@example.com';
    submitForm(forgot);
    await vi.waitFor(() => expect(forgot.querySelector('[data-testid="new-password"]')).not.toBeNull());
    (forgot.querySelector('#kw-reset-code') as HTMLInputElement).value = '12';
    submitForm(forgot);
    await vi.waitFor(() => expect(forgot.textContent).toContain('6 digits'));
    (forgot.querySelector('#kw-reset-code') as HTMLInputElement).value = '123456';
    (forgot.querySelector('[data-testid="new-password"]') as HTMLInputElement).value = 'weak';
    (forgot.querySelector('[data-testid="confirm-password"]') as HTMLInputElement).value = 'weak';
    submitForm(forgot);
    await vi.waitFor(() => expect(forgot.textContent).toContain('15 characters'));
    (forgot.querySelector('[data-testid="new-password"]') as HTMLInputElement).value = 'StrongPassword123!';
    (forgot.querySelector('[data-testid="confirm-password"]') as HTMLInputElement).value = 'Mismatch12345678!';
    submitForm(forgot);
    await vi.waitFor(() => expect(forgot.textContent).toContain('do not match'));
    (forgot.querySelector('[data-testid="confirm-password"]') as HTMLInputElement).value = 'StrongPassword123!';
    vi.mocked(amplifyAuth.confirmResetPassword).mockRejectedValueOnce(new Error('Expired'));
    submitForm(forgot);
    await vi.waitFor(() => expect(forgot.textContent).toContain('Expired'));
  });

  it('covers MFA dialog already-enabled and security settings failures', async () => {
    const mfaDialog = document.createElement('kw-mfa-dialog') as KwMfaDialog;
    document.body.appendChild(mfaDialog);
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValueOnce(true);
    mfaDialog.open();
    await vi.waitFor(() => expect(mfaDialog.textContent).toContain('already enabled'));
    (mfaDialog.querySelector('button[aria-label="Close"]') as HTMLButtonElement).click();

    const showModal = vi.fn();
    const close = vi.fn();
    HTMLDialogElement.prototype.showModal = showModal;
    HTMLDialogElement.prototype.close = close;
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockRejectedValueOnce(new Error('boom'));
    mfaDialog.open();
    await vi.waitFor(() => expect(mfaDialog.textContent).toContain('boom'));
    mfaDialog.close();
    expect(showModal).toHaveBeenCalled();
    expect(close).toHaveBeenCalled();

    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockRejectedValueOnce(new Error('list fail'));
    const pk = document.createElement('kw-passkey-manager');
    document.body.appendChild(pk);
    await vi.waitFor(() => expect(pk.textContent).toContain('list fail'));

    const settings = document.createElement('kw-security-settings');
    document.body.appendChild(settings);
    await vi.waitFor(() => expect(settings.textContent).toContain('Set Up MFA'));
    (settings.querySelector('#kw-old-pw') as HTMLInputElement).value = 'old';
    (settings.querySelector('#kw-sec-new-pw') as HTMLInputElement).value = 'weak';
    (settings.querySelector('#kw-sec-confirm-pw') as HTMLInputElement).value = 'weak';
    submitForm(settings);
    await vi.waitFor(() => expect(settings.textContent).toContain('15 characters'));
    (settings.querySelector('#kw-sec-new-pw') as HTMLInputElement).value = 'StrongPassword123!';
    (settings.querySelector('#kw-sec-confirm-pw') as HTMLInputElement).value = 'MismatchPassword123!';
    submitForm(settings);
    await vi.waitFor(() => expect(settings.textContent).toContain('Passwords do not match'));
    (settings.querySelector('#kw-sec-confirm-pw') as HTMLInputElement).value = 'StrongPassword123!';
    vi.mocked(amplifyAuth.updatePassword).mockRejectedValueOnce(new Error('bad old pw'));
    submitForm(settings);
    await vi.waitFor(() => expect(settings.textContent).toContain('bad old pw'));
    findButton(settings, 'Set Up MFA', true).click();
    expect(document.querySelector('kw-mfa-dialog')).not.toBeNull();
  });

  it('covers passkey login, Google login, and signup confirm failures', async () => {
    const login = document.createElement('kw-auth-form');
    document.body.appendChild(login);
    (login.querySelector('input[type="email"]') as HTMLInputElement).value = 'a@b.com';
    const passkeyBtn = findButton(login, 'Passkey');
    const googleBtn = findButton(login, 'Google');

    vi.mocked(amplifyAuth.signIn).mockRejectedValueOnce(new Error('No authenticator'));
    passkeyBtn.click();
    await vi.waitFor(() => expect(login.textContent).toContain('No authenticator'));

    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'CONTINUE_SIGN_IN_WITH_FIRST_FACTOR_SELECTION' },
    } as never);
    vi.mocked(amplifyAuth.confirmSignIn).mockRejectedValueOnce(new Error('WebAuthn aborted'));
    passkeyBtn.click();
    await vi.waitFor(() => expect(login.textContent).toContain('WebAuthn aborted'));

    vi.mocked(amplifyAuth.signInWithRedirect).mockRejectedValueOnce(new Error('oauth down'));
    googleBtn.click();
    await vi.waitFor(() => expect(login.textContent).toContain('Google login failed'));

    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({ isSignedIn: false } as never);
    submitForm(login);
    await vi.waitFor(() => expect(login.textContent).toContain('Authentication failed'));

    vi.mocked(amplifyAuth.signIn).mockRejectedValueOnce({ message: '' });
    submitForm(login);
    await vi.waitFor(() => expect(login.textContent).toContain('Login failed'));

    const signup = document.createElement('kw-auth-form');
    signup.setAttribute('data-mode', 'signup');
    document.body.appendChild(signup);
    (signup.querySelector('#kw-signup-email') as HTMLInputElement).value = 'v@example.com';
    (signup.querySelector('#kw-signup-password') as HTMLInputElement).value = 'ValidPassword123!';
    (signup.querySelector('#kw-signup-confirm') as HTMLInputElement).value = 'ValidPassword123!';
    (signup.querySelector('#kw-signup-age') as HTMLInputElement).checked = true;
    vi.mocked(amplifyAuth.signUp).mockResolvedValueOnce({
      isSignUpComplete: false,
      nextStep: { signUpStep: 'CONFIRM_SIGN_UP' },
    } as never);
    submitForm(signup);
    await vi.waitFor(() => expect(signup.querySelector('#kw-verify-code')).not.toBeNull());
    (signup.querySelector('#kw-verify-code') as HTMLInputElement).value = '000000';
    vi.mocked(amplifyAuth.confirmSignUp).mockRejectedValueOnce(new Error('Code mismatch'));
    submitForm(signup);
    await vi.waitFor(() => expect(signup.textContent).toContain('Code mismatch'));
  });

  it('covers MFA verify failure, passkey error paths, and detached dialog guards', async () => {
    vi.mocked(amplifyAuth.verifyTOTPSetup).mockRejectedValueOnce(new Error('Bad TOTP'));
    const mfaDialog = document.createElement('kw-mfa-dialog') as KwMfaDialog;
    document.body.appendChild(mfaDialog);
    mfaDialog.open();
    await vi.waitFor(() => expect(mfaDialog.querySelector('#kw-mfa-setup-code')).not.toBeNull());
    (mfaDialog.querySelector('#kw-mfa-setup-code') as HTMLInputElement).value = '123456';
    submitForm(mfaDialog);
    await vi.waitFor(() => expect(mfaDialog.textContent).toContain('Bad TOTP'));

    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockResolvedValueOnce({
      credentials: [{ credentialId: 'c-2' }],
    } as never);
    const pk = document.createElement('kw-passkey-manager');
    document.body.appendChild(pk);
    await vi.waitFor(() => expect(pk.textContent).toContain('c-2'));
    vi.mocked(amplifyAuth.deleteWebAuthnCredential).mockRejectedValueOnce(new Error('del fail'));
    (pk.querySelector('button') as HTMLButtonElement).click();
    const cancelPk = Array.from(pk.querySelectorAll('dialog button')).find(
      (b) => b.textContent === 'Cancel',
    ) as HTMLButtonElement;
    cancelPk.click();
    (pk.querySelector('button') as HTMLButtonElement).click();
    (
      Array.from(pk.querySelectorAll('dialog button')).find((b) => b.textContent === 'Delete') as HTMLButtonElement
    ).click();
    await vi.waitFor(() => expect(pk.textContent).toContain('del fail'));

    const addBtn = findButton(pk, 'Register');
    vi.mocked(amplifyAuth.associateWebAuthnCredential).mockRejectedValueOnce(new Error('reg fail'));
    addBtn.click();
    await vi.waitFor(() => expect(pk.textContent).toContain('reg fail'));

    vi.mocked(amplifyAuth.associateWebAuthnCredential).mockResolvedValueOnce(undefined);
    vi.spyOn(passkeyMfa, 'enablePasskeyMfa').mockRejectedValueOnce(new Error('mfa pref fail'));
    addBtn.click();
    await vi.waitFor(() => expect(pk.textContent).toContain('mfa pref fail'));

    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockRejectedValueOnce(new Error('net'));
    const sec1 = document.createElement('kw-security-settings');
    document.body.appendChild(sec1);
    await vi.waitFor(() => expect(sec1.textContent).toContain('Set Up MFA'));
    document.querySelectorAll('kw-mfa-dialog').forEach((node) => node.remove());
    findButton(sec1, 'Set Up MFA', true).click();
    expect(document.querySelector('kw-mfa-dialog')).not.toBeNull();

    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValueOnce(true);
    vi.mocked(amplifyAuth.updatePassword).mockResolvedValueOnce(undefined);
    vi.mocked(amplifyAuth.updateMFAPreference).mockRejectedValueOnce(new Error('disable fail'));
    const sec2 = document.createElement('kw-security-settings');
    document.body.appendChild(sec2);
    await vi.waitFor(() => expect(sec2.textContent).toContain('Disable MFA'));
    findButton(sec2, 'Disable MFA', true).click();
    await vi.waitFor(() => expect(sec2.querySelector('#kw-disable-mfa-pw')).not.toBeNull());
    (sec2.querySelector('#kw-disable-mfa-pw') as HTMLInputElement).value = 'CurrentPass123!';
    submitForm(sec2.querySelector('dialog')!);
    await vi.waitFor(() => expect(sec2.textContent).toContain('disable fail'));
    findButton(sec2.querySelector('dialog')!, 'Cancel', true).click();
    sec2.remove();

    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValueOnce(true);
    vi.spyOn(authUtils, 'checkIsFederatedSession').mockResolvedValueOnce(true);
    const secFed = document.createElement('kw-security-settings');
    document.body.appendChild(secFed);
    await vi.waitFor(() => expect(secFed.textContent).toContain('Disable MFA'));
    findButton(secFed, 'Disable MFA', true).click();
    await vi.waitFor(() => expect(secFed.textContent).toContain('Changing MFA requires a password sign-in.'));
    findButton(secFed, 'Sign Out', true).click();
    expect(authUtils.handleSignOutAndRedirect).toHaveBeenCalledTimes(1);

    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValueOnce(false);
    vi.spyOn(authUtils, 'checkIsFederatedSession').mockResolvedValueOnce(true);
    const mfaFed = document.createElement('kw-mfa-dialog') as KwMfaDialog;
    document.body.appendChild(mfaFed);
    mfaFed.open();
    await vi.waitFor(() => expect(mfaFed.textContent).toContain('Changing MFA requires a password sign-in.'));

    const detachedDialog = document.createElement('kw-mfa-dialog') as KwMfaDialog;
    detachedDialog.open();
    detachedDialog.close();
    document.body.appendChild(detachedDialog);
    detachedDialog.connectedCallback();

    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockResolvedValueOnce({ credentials: [{}] } as never);
    const emptyPk = document.createElement('kw-passkey-manager');
    document.body.appendChild(emptyPk);
    await vi.waitFor(() => expect(emptyPk.textContent).toContain('Passkey'));
    (emptyPk.querySelector('button') as HTMLButtonElement).click();
  });

  it('handles WEBAUTHN/SMS login steps, signup optional profile hydration, and kw-change-email-dialog', async () => {
    const login = document.createElement('kw-auth-form');
    document.body.appendChild(login);
    (login.querySelector('input[type="email"]') as HTMLInputElement).value = 'a@b.com';
    (login.querySelector('input[type="password"]') as HTMLInputElement).value = 'pw';

    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'CONTINUE_SIGN_IN_WITH_WEBAUTHN' },
    } as never);
    submitForm(login);
    await vi.waitFor(() => expect(login.textContent).toContain('security key'));

    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'CONFIRM_SIGN_IN_WITH_SMS_CODE' },
    } as never);
    submitForm(login);
    await vi.waitFor(() => expect(login.querySelector('input[autocomplete="one-time-code"]')).not.toBeNull());

    const signup = document.createElement('kw-auth-form');
    signup.setAttribute('data-mode', 'signup');
    document.body.appendChild(signup);
    (signup.querySelector('#kw-signup-email') as HTMLInputElement).value = 'opt@example.com';
    (signup.querySelector('#kw-signup-first-name') as HTMLInputElement).value = 'Alex';
    (signup.querySelector('#kw-signup-unit-type') as HTMLSelectElement).value = 'Pack';
    (signup.querySelector('#kw-signup-unit-number') as HTMLInputElement).value = '42';
    (signup.querySelector('#kw-signup-password') as HTMLInputElement).value = 'ValidPassword123!';
    (signup.querySelector('#kw-signup-confirm') as HTMLInputElement).value = 'ValidPassword123!';
    (signup.querySelector('#kw-signup-age') as HTMLInputElement).checked = true;
    vi.mocked(amplifyAuth.signUp).mockResolvedValueOnce({
      isSignUpComplete: false,
      nextStep: { signUpStep: 'CONFIRM_SIGN_UP' },
    } as never);
    submitForm(signup);
    await vi.waitFor(() => expect(signup.querySelector('#kw-verify-code')).not.toBeNull());
    (signup.querySelector('#kw-verify-code') as HTMLInputElement).value = '123456';
    vi.mocked(amplifyAuth.confirmSignUp).mockResolvedValueOnce({ isSignUpComplete: true } as never);
    vi.mocked(amplifyAuth.autoSignIn).mockResolvedValueOnce({ isSignedIn: true } as never);
    submitForm(signup);
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalledWith('/home', true));
    expect(bridge.refreshIdToken).toHaveBeenCalledWith(true);
    expect(bridge.authenticatedFetch).toHaveBeenCalledWith(
      '/api/v1/account/profile',
      expect.objectContaining({ method: 'PATCH' }),
    );
    expect(vi.mocked(bridge.refreshIdToken).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(bridge.authenticatedFetch).mock.invocationCallOrder[0],
    );

    const wrap = document.createElement('dialog');
    const changeEmail = document.createElement('kw-change-email-dialog');
    changeEmail.setAttribute('data-current-email', 'old@example.com');
    wrap.appendChild(changeEmail);
    document.body.appendChild(wrap);
    (changeEmail.querySelector('#kw-new-email') as HTMLInputElement).value = 'bad';
    submitForm(changeEmail);
    await vi.waitFor(() => expect(changeEmail.textContent).toContain('valid email'));
    (changeEmail.querySelector('#kw-new-email') as HTMLInputElement).value = 'old@example.com';
    submitForm(changeEmail);
    await vi.waitFor(() => expect(changeEmail.textContent).toContain('different from current'));
    (changeEmail.querySelector('#kw-new-email') as HTMLInputElement).value = 'new@example.com';
    vi.mocked(amplifyAuth.updateUserAttribute).mockResolvedValueOnce({
      nextStep: { updateAttributeStep: 'DONE' },
    } as never);
    submitForm(changeEmail);
    await vi.waitFor(() => expect(changeEmail.textContent).toContain('Unexpected response'));
    vi.mocked(amplifyAuth.updateUserAttribute).mockResolvedValueOnce({
      nextStep: { updateAttributeStep: 'CONFIRM_ATTRIBUTE_WITH_CODE' },
    } as never);
    submitForm(changeEmail);
    await vi.waitFor(() => expect(changeEmail.querySelector('#kw-email-verify-code')).not.toBeNull());
    (changeEmail.querySelector('#kw-email-verify-code') as HTMLInputElement).value = '12';
    submitForm(changeEmail);
    await vi.waitFor(() => expect(changeEmail.textContent).toContain('6-digit'));
    (changeEmail.querySelector('#kw-email-verify-code') as HTMLInputElement).value = '123456';
    vi.mocked(amplifyAuth.confirmUserAttribute).mockRejectedValueOnce(new Error('bad code'));
    submitForm(changeEmail);
    await vi.waitFor(() => expect(changeEmail.textContent).toContain('bad code'));
    vi.mocked(amplifyAuth.confirmUserAttribute).mockResolvedValueOnce(undefined);
    submitForm(changeEmail);
    await vi.waitFor(() => expect(authUtils.handleSignOutAndRedirect).toHaveBeenCalledTimes(1));
    expect(document.body.textContent).toContain('Email verified!');
    wrap.remove();

    const bareEmailWrap = document.createElement('dialog');
    const bareCloseSpy = vi.fn();
    bareEmailWrap.close = bareCloseSpy;
    const bareEmail = document.createElement('kw-change-email-dialog');
    bareEmailWrap.appendChild(bareEmail);
    document.body.appendChild(bareEmailWrap);
    bareEmailWrap.setAttribute('open', '');
    findButton(bareEmail, 'Cancel').click();
    expect(bareCloseSpy).toHaveBeenCalledTimes(1);

    (bareEmail.querySelector('#kw-new-email') as HTMLInputElement).value = 'x@example.com';
    vi.mocked(amplifyAuth.updateUserAttribute).mockRejectedValueOnce(new Error('attr fail'));
    submitForm(bareEmail);
    await vi.waitFor(() => expect(bareEmail.textContent).toContain('attr fail'));

    vi.mocked(amplifyAuth.updateUserAttribute).mockResolvedValueOnce({
      nextStep: { updateAttributeStep: 'CONFIRM_ATTRIBUTE_WITH_CODE' },
    } as never);
    submitForm(bareEmail);
    await vi.waitFor(() => expect(bareEmail.querySelector('#kw-email-verify-code')).not.toBeNull());
    findButton(bareEmail, 'Cancel').click();
    expect(bareEmail.querySelector('#kw-new-email')).not.toBeNull();
    bareEmailWrap.remove();

    signup.remove();
    vi.mocked(router.navigate).mockClear();
    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(null, { status: 500 }));
    const signupErr = document.createElement('kw-auth-form');
    signupErr.setAttribute('data-mode', 'signup');
    document.body.appendChild(signupErr);
    (signupErr.querySelector('#kw-signup-email') as HTMLInputElement).value = 'err@example.com';
    (signupErr.querySelector('#kw-signup-first-name') as HTMLInputElement).value = 'Pat';
    (signupErr.querySelector('#kw-signup-password') as HTMLInputElement).value = 'ValidPassword123!';
    (signupErr.querySelector('#kw-signup-confirm') as HTMLInputElement).value = 'ValidPassword123!';
    (signupErr.querySelector('#kw-signup-age') as HTMLInputElement).checked = true;
    vi.mocked(amplifyAuth.signUp).mockResolvedValueOnce({
      isSignUpComplete: false,
      nextStep: { signUpStep: 'CONFIRM_SIGN_UP' },
    } as never);
    submitForm(signupErr);
    await vi.waitFor(() => expect(signupErr.querySelector('#kw-verify-code')).not.toBeNull());
    (signupErr.querySelector('#kw-verify-code') as HTMLInputElement).value = '123456';
    vi.mocked(amplifyAuth.confirmSignUp).mockResolvedValueOnce({ isSignUpComplete: true } as never);
    vi.mocked(amplifyAuth.autoSignIn).mockResolvedValueOnce({ isSignedIn: true } as never);
    submitForm(signupErr);
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalledWith('/home', true));
    expect(document.body.textContent).toContain('optional profile details could not be saved');

    login.remove();
    const loginEmailStep = document.createElement('kw-auth-form');
    document.body.appendChild(loginEmailStep);
    (loginEmailStep.querySelector('input[type="email"]') as HTMLInputElement).value = 'a@b.com';
    (loginEmailStep.querySelector('input[type="password"]') as HTMLInputElement).value = 'pw';
    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'CONFIRM_SIGN_IN_WITH_EMAIL_CODE' },
    } as never);
    submitForm(loginEmailStep);
    await vi.waitFor(() => expect(loginEmailStep.querySelector('input[autocomplete="one-time-code"]')).not.toBeNull());
    loginEmailStep.remove();

    signupErr.remove();
    const blankOpt = document.createElement('kw-auth-form');
    blankOpt.setAttribute('data-mode', 'signup');
    document.body.appendChild(blankOpt);
    (blankOpt.querySelector('#kw-signup-email') as HTMLInputElement).value = 'blank@example.com';
    (blankOpt.querySelector('#kw-signup-password') as HTMLInputElement).value = 'ValidPassword123!';
    (blankOpt.querySelector('#kw-signup-confirm') as HTMLInputElement).value = 'ValidPassword123!';
    (blankOpt.querySelector('#kw-signup-age') as HTMLInputElement).checked = true;
    vi.mocked(bridge.authenticatedFetch).mockClear();
    vi.mocked(amplifyAuth.signUp).mockResolvedValueOnce({
      isSignUpComplete: false,
      nextStep: { signUpStep: 'CONFIRM_SIGN_UP' },
    } as never);
    submitForm(blankOpt);
    await vi.waitFor(() => expect(blankOpt.querySelector('#kw-verify-code')).not.toBeNull());
    (blankOpt.querySelector('#kw-verify-code') as HTMLInputElement).value = '123456';
    vi.mocked(amplifyAuth.confirmSignUp).mockResolvedValueOnce({ isSignUpComplete: true } as never);
    vi.mocked(amplifyAuth.autoSignIn).mockResolvedValueOnce({ isSignedIn: true } as never);
    submitForm(blankOpt);
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalledWith('/home', true));
    expect(bridge.authenticatedFetch).not.toHaveBeenCalled();

    const mfaSpy = vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValue(false);
    const secRefresh = document.createElement('kw-security-settings');
    document.body.appendChild(secRefresh);
    await vi.waitFor(() => expect(mfaSpy).toHaveBeenCalled());
    const callsBefore = mfaSpy.mock.calls.length;
    document.dispatchEvent(new CustomEvent('kw:mfa-updated'));
    await vi.waitFor(() => expect(mfaSpy.mock.calls.length).toBeGreaterThan(callsBefore));
    secRefresh.remove();
  });

  it('guards double-submit across auth forms and removes dynamic dialogs on cancel/close', async () => {
    let resolveSignIn!: (v: unknown) => void;
    vi.mocked(amplifyAuth.signIn).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveSignIn = resolve;
      }) as never,
    );
    const login = document.createElement('kw-auth-form');
    document.body.appendChild(login);
    (login.querySelector('input[type="email"]') as HTMLInputElement).value = 'a@b.com';
    (login.querySelector('input[type="password"]') as HTMLInputElement).value = 'pw';
    submitForm(login);
    submitForm(login);
    expect(amplifyAuth.signIn).toHaveBeenCalledTimes(1);
    expect((login.querySelector('button[type="submit"]') as HTMLButtonElement).disabled).toBe(true);
    resolveSignIn({ isSignedIn: true, nextStep: { signInStep: 'DONE' } });
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalledWith('/home', true));

    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockResolvedValueOnce({
      credentials: [{ credentialId: 'c-esc', friendlyCredentialName: 'Key' }],
    } as never);
    const pk = document.createElement('kw-passkey-manager');
    document.body.appendChild(pk);
    await vi.waitFor(() => expect(pk.textContent).toContain('Key'));
    findButton(pk, 'Delete', true).click();
    const dlg = pk.querySelector('dialog')!;
    dlg.dispatchEvent(new Event('cancel'));
    expect(dlg.isConnected).toBe(false);
  });

  it('cancels stale MFA dialog setup steps after close', async () => {
    const mfaDialog = document.createElement('kw-mfa-dialog') as KwMfaDialog;
    document.body.appendChild(mfaDialog);

    let resolveMfa!: (v: boolean) => void;
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockImplementationOnce(() => new Promise((r) => (resolveMfa = r)));
    mfaDialog.open();
    mfaDialog.close();
    resolveMfa(false);
    await Promise.resolve();
    expect(amplifyAuth.setUpTOTP).not.toHaveBeenCalled();

    let resolveFed!: (v: boolean) => void;
    vi.spyOn(authUtils, 'checkIsFederatedSession').mockImplementationOnce(() => new Promise((r) => (resolveFed = r)));
    mfaDialog.open();
    await vi.waitFor(() => expect(resolveFed).toBeDefined());
    mfaDialog.close();
    resolveFed(true);
    await Promise.resolve();
    expect(mfaDialog.textContent).not.toContain('Changing MFA requires');

    let resolveQr!: (v: string) => void;
    vi.mocked(QRCode.toDataURL).mockImplementationOnce(() => new Promise((r) => (resolveQr = r)) as never);
    mfaDialog.open();
    await vi.waitFor(() => expect(resolveQr).toBeDefined());
    mfaDialog.close();
    resolveQr('data:image/png;base64,LATE');
    await Promise.resolve();
    expect(mfaDialog.querySelector('#kw-mfa-setup-code')).toBeNull();

    let rejectMfa!: (e: Error) => void;
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockImplementationOnce(
      () => new Promise((_, rej) => (rejectMfa = rej)),
    );
    mfaDialog.open();
    mfaDialog.close();
    rejectMfa(new Error('late boom'));
    await Promise.resolve();
    expect(mfaDialog.textContent).not.toContain('late boom');
  });

  it('guards double-submit in MFA verify, passkey register/delete, and security settings', async () => {
    let resolveVerify!: (v: unknown) => void;
    vi.mocked(amplifyAuth.verifyTOTPSetup).mockImplementationOnce(
      () => new Promise((r) => (resolveVerify = r)) as never,
    );
    vi.mocked(amplifyAuth.updateMFAPreference).mockResolvedValue(undefined);
    const mfaDialog = document.createElement('kw-mfa-dialog') as KwMfaDialog;
    document.body.appendChild(mfaDialog);
    mfaDialog.open();
    await vi.waitFor(() => expect(mfaDialog.querySelector('#kw-mfa-setup-code')).not.toBeNull());
    (mfaDialog.querySelector('#kw-mfa-setup-code') as HTMLInputElement).value = '123456';
    submitForm(mfaDialog);
    submitForm(mfaDialog);
    expect(amplifyAuth.verifyTOTPSetup).toHaveBeenCalledTimes(1);
    resolveVerify(undefined);
    await vi.waitFor(() => expect(authUtils.handleSignOutAndRedirect).toHaveBeenCalledTimes(1));

    let resolveReg!: (v: unknown) => void;
    vi.mocked(amplifyAuth.associateWebAuthnCredential).mockImplementationOnce(
      () => new Promise((r) => (resolveReg = r)) as never,
    );
    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockResolvedValue({
      credentials: [{ credentialId: 'c-dup', friendlyCredentialName: 'Key' }],
    } as never);
    const pk = document.createElement('kw-passkey-manager');
    document.body.appendChild(pk);
    await vi.waitFor(() => expect(pk.textContent).toContain('Key'));
    findButton(pk, 'Register').click();
    findButton(pk, 'Register').click();
    expect(amplifyAuth.associateWebAuthnCredential).toHaveBeenCalledTimes(1);
    resolveReg(undefined);
    await vi.waitFor(() => expect(pk.textContent).toContain('registered and enabled'));

    let resolveDel!: (v: unknown) => void;
    vi.mocked(amplifyAuth.deleteWebAuthnCredential).mockImplementationOnce(
      () => new Promise((r) => (resolveDel = r)) as never,
    );
    findButton(pk, 'Delete', true).click();
    const delBtn = findButton(pk.querySelector('dialog')!, 'Delete', true);
    delBtn.click();
    delBtn.disabled = false;
    delBtn.click();
    expect(amplifyAuth.deleteWebAuthnCredential).toHaveBeenCalledTimes(1);
    resolveDel(undefined);
    await vi.waitFor(() => expect(amplifyAuth.listWebAuthnCredentials).toHaveBeenCalled());
  });

  it('guards double-submit in password change, disable MFA, and change email dialogs', async () => {
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValue(true);
    let resolvePw!: (v: unknown) => void;
    vi.mocked(amplifyAuth.updatePassword).mockImplementationOnce(() => new Promise((r) => (resolvePw = r)) as never);
    const sec = document.createElement('kw-security-settings');
    document.body.appendChild(sec);
    await vi.waitFor(() => expect(sec.textContent).toContain('Disable MFA'));
    (sec.querySelector('#kw-old-pw') as HTMLInputElement).value = 'old';
    (sec.querySelector('#kw-sec-new-pw') as HTMLInputElement).value = 'StrongPassword123!';
    (sec.querySelector('#kw-sec-confirm-pw') as HTMLInputElement).value = 'StrongPassword123!';
    submitForm(sec);
    submitForm(sec);
    expect(amplifyAuth.updatePassword).toHaveBeenCalledTimes(1);
    resolvePw(undefined);
    await vi.waitFor(() => expect(sec.textContent).toContain('Password updated successfully'));

    let resolveDisable!: (v: unknown) => void;
    vi.mocked(amplifyAuth.updatePassword).mockImplementationOnce(
      () => new Promise((r) => (resolveDisable = r)) as never,
    );
    findButton(sec, 'Disable MFA', true).click();
    await vi.waitFor(() => expect(sec.querySelector('#kw-disable-mfa-pw')).not.toBeNull());
    (sec.querySelector('#kw-disable-mfa-pw') as HTMLInputElement).value = 'CurrentPass123!';
    const disableDlg = sec.querySelector('dialog')!;
    submitForm(disableDlg);
    submitForm(disableDlg);
    expect(amplifyAuth.updatePassword).toHaveBeenCalledTimes(2);
    resolveDisable(undefined);
    await vi.waitFor(() => expect(amplifyAuth.updateMFAPreference).toHaveBeenCalledWith({ totp: 'DISABLED' }));

    let resolveUpdate!: (v: unknown) => void;
    vi.mocked(amplifyAuth.updateUserAttribute).mockImplementationOnce(
      () => new Promise((r) => (resolveUpdate = r)) as never,
    );
    const emailEl = document.createElement('kw-change-email-dialog');
    emailEl.setAttribute('data-current-email', 'old@example.com');
    document.body.appendChild(emailEl);
    (emailEl.querySelector('#kw-new-email') as HTMLInputElement).value = 'new@example.com';
    submitForm(emailEl);
    submitForm(emailEl);
    expect(amplifyAuth.updateUserAttribute).toHaveBeenCalledTimes(1);
    resolveUpdate({ nextStep: { updateAttributeStep: 'CONFIRM_ATTRIBUTE_WITH_CODE' } });
    await vi.waitFor(() => expect(emailEl.querySelector('#kw-email-verify-code')).not.toBeNull());

    let resolveConfirm!: (v: unknown) => void;
    vi.mocked(amplifyAuth.confirmUserAttribute).mockImplementationOnce(
      () => new Promise((r) => (resolveConfirm = r)) as never,
    );
    (emailEl.querySelector('#kw-email-verify-code') as HTMLInputElement).value = '123456';
    submitForm(emailEl);
    submitForm(emailEl);
    expect(amplifyAuth.confirmUserAttribute).toHaveBeenCalledTimes(1);
    resolveConfirm(undefined);
    await vi.waitFor(() => expect(authUtils.handleSignOutAndRedirect).toHaveBeenCalled());
    findButton(emailEl, 'Cancel', true).click();
  });

  it('guards stale TOTP back-nav, closed MFA setup verify, busy passkey delete, and concurrent disable MFA', async () => {
    let rejectTotp!: (err: Error) => void;
    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'CONFIRM_SIGN_IN_WITH_TOTP_CODE' },
    } as never);
    vi.mocked(amplifyAuth.confirmSignIn).mockImplementationOnce(
      () => new Promise((_r, rej) => (rejectTotp = rej)) as never,
    );
    const authForm = document.createElement('kw-auth-form');
    document.body.appendChild(authForm);
    (authForm.querySelector('#kw-login-email') as HTMLInputElement).value = 'a@b.com';
    (authForm.querySelector('#kw-login-password') as HTMLInputElement).value = 'pw';
    submitForm(authForm);
    await vi.waitFor(() => expect(authForm.querySelector('#kw-mfa-code')).not.toBeNull());
    (authForm.querySelector('#kw-mfa-code') as HTMLInputElement).value = '123456';
    submitForm(authForm);
    expect(findButton(authForm, 'Back to Login', true).disabled).toBe(true);
    rejectTotp(new Error('late totp error'));
    await vi.waitFor(() => expect(authForm.textContent).toContain('late totp error'));
    expect(findButton(authForm, 'Back to Login', true).disabled).toBe(false);

    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValue(false);
    vi.mocked(amplifyAuth.setUpTOTP).mockResolvedValueOnce({
      sharedSecret: 'SECRET',
      getSetupUri: () => new URL('otpauth://totp/KernelWorx?secret=SECRET'),
    } as never);
    let rejectVerify!: (err: Error) => void;
    vi.mocked(amplifyAuth.verifyTOTPSetup).mockImplementationOnce(
      () => new Promise((_r, rej) => (rejectVerify = rej)) as never,
    );
    const mfaDlg = document.createElement('kw-mfa-dialog') as HTMLElement & { open: () => void; close: () => void };
    document.body.appendChild(mfaDlg);
    mfaDlg.open();
    await vi.waitFor(() => expect(mfaDlg.querySelector('#kw-mfa-setup-code')).not.toBeNull());
    (mfaDlg.querySelector('#kw-mfa-setup-code') as HTMLInputElement).value = '654321';
    submitForm(mfaDlg);
    mfaDlg.close();
    rejectVerify(new Error('stale setup error'));
    await Promise.resolve();
    expect(mfaDlg.textContent).not.toContain('stale setup error');

    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockResolvedValue({
      credentials: [{ credentialId: 'pk-1', friendlyCredentialName: 'Key 1' }],
    } as never);
    let resolveDel!: () => void;
    vi.mocked(amplifyAuth.deleteWebAuthnCredential).mockImplementationOnce(
      () => new Promise<void>((r) => (resolveDel = r)),
    );
    const pk = document.createElement('kw-passkey-manager');
    document.body.appendChild(pk);
    await vi.waitFor(() => expect(pk.textContent).toContain('Key 1'));
    findButton(pk, 'Delete', true).click();
    const pkDlg = pk.querySelector('dialog')!;
    findButton(pkDlg, 'Delete', true).click();
    expect(findButton(pk, 'Register', true).disabled).toBe(true);
    resolveDel();
    await vi.waitFor(() => expect(findButton(pk, 'Register', true).disabled).toBe(false));
  });

  it('keeps disable MFA submit disabled on error if password was cleared mid-flight', async () => {
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValue(true);
    let rejectDisable!: (err: Error) => void;
    vi.mocked(amplifyAuth.updatePassword).mockImplementationOnce(
      () => new Promise((_r, rej) => (rejectDisable = rej)) as never,
    );
    const sec = document.createElement('kw-security-settings');
    document.body.appendChild(sec);
    await vi.waitFor(() => expect(sec.textContent).toContain('Disable MFA'));
    findButton(sec, 'Disable MFA', true).click();
    await vi.waitFor(() => expect(sec.querySelector('#kw-disable-mfa-pw')).not.toBeNull());
    const pwInput = sec.querySelector('#kw-disable-mfa-pw') as HTMLInputElement;
    pwInput.value = 'CurrentPass123!';
    pwInput.dispatchEvent(new Event('input'));
    const dlg = sec.querySelector('dialog')!;
    submitForm(dlg);
    pwInput.value = '';
    pwInput.dispatchEvent(new Event('input'));
    rejectDisable(new Error('wrong pw'));
    await vi.waitFor(() => expect(dlg.textContent).toContain('wrong pw'));
    expect(findButton(dlg, 'Disable', true).disabled).toBe(true);
  });

  it('ignores stale TOTP resolve and reject after switching back to login', async () => {
    vi.mocked(router.navigate).mockClear();
    let resolveTotp!: (v: unknown) => void;
    let rejectTotp!: (err: Error) => void;
    vi.mocked(amplifyAuth.signIn)
      .mockResolvedValueOnce({ isSignedIn: false, nextStep: { signInStep: 'CONFIRM_SIGN_IN_WITH_TOTP_CODE' } } as never)
      .mockResolvedValueOnce({
        isSignedIn: false,
        nextStep: { signInStep: 'CONFIRM_SIGN_IN_WITH_TOTP_CODE' },
      } as never);
    vi.mocked(amplifyAuth.confirmSignIn)
      .mockImplementationOnce(() => new Promise((r) => (resolveTotp = r)) as never)
      .mockImplementationOnce(() => new Promise((_r, rej) => (rejectTotp = rej)) as never);
    const formEl = document.createElement('kw-auth-form') as HTMLElement & { connectedCallback: () => void };
    document.body.appendChild(formEl);
    (formEl.querySelector('#kw-login-email') as HTMLInputElement).value = 'a@b.com';
    (formEl.querySelector('#kw-login-password') as HTMLInputElement).value = 'pw';
    submitForm(formEl);
    await vi.waitFor(() => expect(formEl.querySelector('#kw-mfa-code')).not.toBeNull());
    (formEl.querySelector('#kw-mfa-code') as HTMLInputElement).value = '111111';
    submitForm(formEl);
    formEl.connectedCallback();
    resolveTotp({ isSignedIn: true });
    await Promise.resolve();
    expect(router.navigate).not.toHaveBeenCalled();

    (formEl.querySelector('#kw-login-email') as HTMLInputElement).value = 'a@b.com';
    (formEl.querySelector('#kw-login-password') as HTMLInputElement).value = 'pw';
    submitForm(formEl);
    await vi.waitFor(() => expect(formEl.querySelector('#kw-mfa-code')).not.toBeNull());
    (formEl.querySelector('#kw-mfa-code') as HTMLInputElement).value = '222222';
    submitForm(formEl);
    formEl.connectedCallback();
    rejectTotp(new Error('stale totp'));
    await Promise.resolve();
    expect(formEl.textContent).not.toContain('stale totp');
  });

  it('ignores stale MFA setup completions after dialog close', async () => {
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValue(false);
    vi.mocked(amplifyAuth.setUpTOTP).mockResolvedValue({
      sharedSecret: 'SECRET',
      getSetupUri: () => new URL('otpauth://totp/KernelWorx?secret=SECRET'),
    } as never);
    let resolveVerify!: (v: unknown) => void;
    let resolvePref!: (v: unknown) => void;
    vi.mocked(amplifyAuth.verifyTOTPSetup)
      .mockImplementationOnce(() => new Promise((r) => (resolveVerify = r)) as never)
      .mockResolvedValueOnce(undefined as never);
    vi.mocked(amplifyAuth.updateMFAPreference).mockImplementationOnce(
      () => new Promise((r) => (resolvePref = r)) as never,
    );
    vi.mocked(authUtils.handleSignOutAndRedirect).mockClear();

    const dlg = document.createElement('kw-mfa-dialog') as HTMLElement & { open: () => void; close: () => void };
    document.body.appendChild(dlg);
    dlg.open();
    await vi.waitFor(() => expect(dlg.querySelector('#kw-mfa-setup-code')).not.toBeNull());
    (dlg.querySelector('#kw-mfa-setup-code') as HTMLInputElement).value = '111111';
    submitForm(dlg);
    dlg.close();
    resolveVerify(undefined);
    await Promise.resolve();
    expect(amplifyAuth.updateMFAPreference).not.toHaveBeenCalled();

    dlg.open();
    await vi.waitFor(() => expect(dlg.querySelector('#kw-mfa-setup-code')).not.toBeNull());
    (dlg.querySelector('#kw-mfa-setup-code') as HTMLInputElement).value = '222222';
    submitForm(dlg);
    await vi.waitFor(() => expect(amplifyAuth.updateMFAPreference).toHaveBeenCalledTimes(1));
    dlg.close();
    resolvePref(undefined);
    await vi.waitFor(() => expect(authUtils.handleSignOutAndRedirect).toHaveBeenCalledTimes(1));
  });

  it('ignores TOTP resolve after disconnect and blocks concurrent password change with disable MFA', async () => {
    vi.mocked(router.navigate).mockClear();
    let resolveTotp!: (v: unknown) => void;
    vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
      isSignedIn: false,
      nextStep: { signInStep: 'CONFIRM_SIGN_IN_WITH_TOTP_CODE' },
    } as never);
    vi.mocked(amplifyAuth.confirmSignIn).mockImplementationOnce(() => new Promise((r) => (resolveTotp = r)) as never);
    const formEl = document.createElement('kw-auth-form');
    document.body.appendChild(formEl);
    (formEl.querySelector('#kw-login-email') as HTMLInputElement).value = 'a@b.com';
    (formEl.querySelector('#kw-login-password') as HTMLInputElement).value = 'pw';
    submitForm(formEl);
    await vi.waitFor(() => expect(formEl.querySelector('#kw-mfa-code')).not.toBeNull());
    (formEl.querySelector('#kw-mfa-code') as HTMLInputElement).value = '333333';
    submitForm(formEl);
    formEl.remove();
    resolveTotp({ isSignedIn: true });
    await Promise.resolve();
    expect(router.navigate).not.toHaveBeenCalled();

    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValue(true);
    let resolvePw!: (v: unknown) => void;
    vi.mocked(amplifyAuth.updatePassword)
      .mockClear()
      .mockImplementationOnce(() => new Promise((r) => (resolvePw = r)) as never);
    const sec = document.createElement('kw-security-settings');
    document.body.appendChild(sec);
    await vi.waitFor(() => expect(sec.textContent).toContain('Disable MFA'));
    (sec.querySelector('#kw-old-pw') as HTMLInputElement).value = 'OldPass1234567!';
    (sec.querySelector('#kw-sec-new-pw') as HTMLInputElement).value = 'StrongPassword123!';
    (sec.querySelector('#kw-sec-confirm-pw') as HTMLInputElement).value = 'StrongPassword123!';
    submitForm(sec);
    findButton(sec, 'Disable MFA', true).click();
    await vi.waitFor(() => expect(sec.querySelector('#kw-disable-mfa-pw')).not.toBeNull());
    (sec.querySelector('#kw-disable-mfa-pw') as HTMLInputElement).value = 'OldPass1234567!';
    const dlg = sec.querySelector('dialog')!;
    submitForm(dlg);
    expect(amplifyAuth.updatePassword).toHaveBeenCalledTimes(1);
    expect(dlg.textContent).toContain('Another password operation is already in progress');
    resolvePw(undefined);
    await vi.waitFor(() => expect(sec.textContent).toContain('Password updated successfully'));
  });

  it('guards passkey confirm delete and register re-entry while busy', async () => {
    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockResolvedValue({
      credentials: [{ credentialId: 'pk-1', friendlyCredentialName: 'Key 1' }],
    } as never);
    let resolveDel!: () => void;
    vi.mocked(amplifyAuth.deleteWebAuthnCredential).mockImplementationOnce(
      () => new Promise<void>((r) => (resolveDel = r)),
    );
    vi.mocked(amplifyAuth.associateWebAuthnCredential).mockClear();
    const pk = document.createElement('kw-passkey-manager');
    document.body.appendChild(pk);
    await vi.waitFor(() => expect(pk.textContent).toContain('Key 1'));
    findButton(pk, 'Delete', true).click();
    const dlg1 = pk.querySelectorAll('dialog')[0];
    findButton(pk, 'Delete', true).click();
    const dlg2 = pk.querySelectorAll('dialog')[1];
    findButton(dlg1, 'Delete', true).click();
    findButton(dlg2, 'Delete', true).click();
    const regBtn = findButton(pk, 'Register', true);
    regBtn.disabled = false;
    regBtn.click();
    expect(amplifyAuth.deleteWebAuthnCredential).toHaveBeenCalledTimes(1);
    expect(amplifyAuth.associateWebAuthnCredential).not.toHaveBeenCalled();
    resolveDel();
    await vi.waitFor(() => expect(findButton(pk, 'Register', true).disabled).toBe(false));
  });

  it('bails out of all stale/disconnected KwAuthForm submit flows after awaits (PRIN-2)', async () => {
    const createDeferred = <T>() => {
      let resolve!: (v: T) => void;
      let reject!: (e: Error) => void;
      const promise = new Promise<T>((res, rej) => {
        resolve = res;
        reject = rej;
      });
      return { promise, resolve, reject };
    };

    const runDetached = async (
      mode: string,
      setup: (el: HTMLElement) => void,
      trigger: (el: HTMLElement) => void,
      settle: () => void,
    ) => {
      vi.mocked(router.navigate).mockClear();
      const el = document.createElement('kw-auth-form');
      el.setAttribute('data-mode', mode);
      document.body.appendChild(el);
      setup(el);
      trigger(el);
      el.remove();
      settle();
      await Promise.resolve();
      await Promise.resolve();
      expect(router.navigate).not.toHaveBeenCalled();
    };

    const fillLogin = (el: HTMLElement) => {
      (el.querySelector('#kw-login-email') as HTMLInputElement).value = 'a@b.com';
      (el.querySelector('#kw-login-password') as HTMLInputElement).value = 'ValidPassword123!';
    };
    const fillSignup = (el: HTMLElement) => {
      (el.querySelector('#kw-signup-email') as HTMLInputElement).value = 's@b.com';
      (el.querySelector('#kw-signup-password') as HTMLInputElement).value = 'ValidPassword123!';
      (el.querySelector('#kw-signup-confirm') as HTMLInputElement).value = 'ValidPassword123!';
      (el.querySelector('#kw-signup-age') as HTMLInputElement).checked = true;
    };

    const dLoginOk = createDeferred<any>();
    vi.mocked(amplifyAuth.signIn).mockReturnValueOnce(dLoginOk.promise);
    await runDetached('login', fillLogin, submitForm, () => dLoginOk.resolve({ isSignedIn: true }));

    const dLoginErr = createDeferred<any>();
    vi.mocked(amplifyAuth.signIn).mockReturnValueOnce(dLoginErr.promise);
    await runDetached('login', fillLogin, submitForm, () => dLoginErr.reject(new Error('late login')));

    const dPasskeyOk = createDeferred<any>();
    vi.mocked(amplifyAuth.signIn).mockReturnValueOnce(dPasskeyOk.promise);
    await runDetached(
      'login',
      fillLogin,
      (el) => findButton(el, 'Passkey').click(),
      () => dPasskeyOk.resolve({ isSignedIn: true }),
    );

    const dPasskeyErr = createDeferred<any>();
    vi.mocked(amplifyAuth.signIn).mockReturnValueOnce(dPasskeyErr.promise);
    await runDetached(
      'login',
      fillLogin,
      (el) => findButton(el, 'Passkey').click(),
      () => dPasskeyErr.reject(new Error('late pk')),
    );

    const runWebAuthnDetached = async (settle: () => void) => {
      vi.mocked(router.navigate).mockClear();
      vi.mocked(amplifyAuth.confirmSignIn).mockClear();
      vi.mocked(amplifyAuth.signIn).mockResolvedValueOnce({
        isSignedIn: false,
        nextStep: { signInStep: 'CONTINUE_SIGN_IN_WITH_FIRST_FACTOR_SELECTION' },
      } as never);
      const el = document.createElement('kw-auth-form');
      el.setAttribute('data-mode', 'login');
      document.body.appendChild(el);
      fillLogin(el);
      findButton(el, 'Passkey').click();
      await vi.waitFor(() => expect(amplifyAuth.confirmSignIn).toHaveBeenCalledTimes(1));
      el.remove();
      settle();
      await Promise.resolve();
      await Promise.resolve();
      expect(router.navigate).not.toHaveBeenCalled();
    };

    const dWebAuthnOk = createDeferred<any>();
    vi.mocked(amplifyAuth.confirmSignIn).mockReturnValueOnce(dWebAuthnOk.promise);
    await runWebAuthnDetached(() => dWebAuthnOk.resolve({ isSignedIn: true }));

    const dWebAuthnErr = createDeferred<any>();
    vi.mocked(amplifyAuth.confirmSignIn).mockReturnValueOnce(dWebAuthnErr.promise);
    await runWebAuthnDetached(() => dWebAuthnErr.reject(new Error('late wa')));

    const dGoogleOk = createDeferred<void>();
    vi.mocked(amplifyAuth.signInWithRedirect).mockReturnValueOnce(dGoogleOk.promise);
    await runDetached(
      'login',
      fillLogin,
      (el) => findButton(el, 'Google').click(),
      () => dGoogleOk.resolve(),
    );

    const dGoogleErr = createDeferred<void>();
    vi.mocked(amplifyAuth.signInWithRedirect).mockReturnValueOnce(dGoogleErr.promise);
    await runDetached(
      'login',
      fillLogin,
      (el) => findButton(el, 'Google').click(),
      () => dGoogleErr.reject(new Error('late g')),
    );

    const dSignupOk = createDeferred<any>();
    vi.mocked(amplifyAuth.signUp).mockReturnValueOnce(dSignupOk.promise);
    await runDetached('signup', fillSignup, submitForm, () => dSignupOk.resolve({ nextStep: { signUpStep: 'DONE' } }));

    const dSignupErr = createDeferred<any>();
    vi.mocked(amplifyAuth.signUp).mockReturnValueOnce(dSignupErr.promise);
    await runDetached('signup', fillSignup, submitForm, () => dSignupErr.reject(new Error('late su')));

    const verifySetup = async () => {
      const el = document.createElement('kw-auth-form');
      el.setAttribute('data-mode', 'signup');
      document.body.appendChild(el);
      fillSignup(el);
      vi.mocked(amplifyAuth.signUp).mockResolvedValueOnce({ nextStep: { signUpStep: 'CONFIRM_SIGN_UP' } } as never);
      submitForm(el);
      await vi.waitFor(() => expect(el.querySelector('#kw-verify-code')).not.toBeNull());
      (el.querySelector('#kw-verify-code') as HTMLInputElement).value = '123456';
      return el;
    };

    vi.mocked(router.navigate).mockClear();
    const dConfOk = createDeferred<any>();
    vi.mocked(amplifyAuth.confirmSignUp).mockReturnValueOnce(dConfOk.promise);
    const v1 = await verifySetup();
    submitForm(v1);
    v1.remove();
    dConfOk.resolve({ isSignUpComplete: true });
    await Promise.resolve();
    expect(router.navigate).not.toHaveBeenCalled();

    const dConfErr = createDeferred<any>();
    vi.mocked(amplifyAuth.confirmSignUp).mockReturnValueOnce(dConfErr.promise);
    const v2 = await verifySetup();
    submitForm(v2);
    v2.remove();
    dConfErr.reject(new Error('late conf'));
    await Promise.resolve();

    const dAutoOk = createDeferred<any>();
    vi.mocked(amplifyAuth.confirmSignUp).mockResolvedValueOnce({ isSignUpComplete: true } as never);
    vi.mocked(amplifyAuth.autoSignIn).mockReturnValueOnce(dAutoOk.promise);
    const v3 = await verifySetup();
    submitForm(v3);
    await vi.waitFor(() => expect(amplifyAuth.autoSignIn).toHaveBeenCalled());
    v3.remove();
    dAutoOk.resolve({ isSignedIn: true });
    await Promise.resolve();
    expect(router.navigate).not.toHaveBeenCalled();

    const dAutoErr = createDeferred<any>();
    vi.mocked(amplifyAuth.confirmSignUp).mockResolvedValueOnce({ isSignUpComplete: true } as never);
    vi.mocked(amplifyAuth.autoSignIn).mockReturnValueOnce(dAutoErr.promise);
    const v4 = await verifySetup();
    submitForm(v4);
    await vi.waitFor(() => expect(amplifyAuth.autoSignIn).toHaveBeenCalled());
    v4.remove();
    dAutoErr.reject(new Error('late auto'));
    await Promise.resolve();
    expect(router.navigate).not.toHaveBeenCalled();

    const dRefresh = createDeferred<string | null>();
    vi.mocked(amplifyAuth.confirmSignUp).mockResolvedValueOnce({ isSignUpComplete: true } as never);
    vi.mocked(amplifyAuth.autoSignIn).mockResolvedValueOnce({ isSignedIn: true } as never);
    vi.spyOn(bridge, 'refreshIdToken').mockReturnValueOnce(dRefresh.promise);
    vi.mocked(bridge.authenticatedFetch).mockClear();
    const vRefresh = await verifySetup();
    submitForm(vRefresh);
    await vi.waitFor(() => expect(bridge.refreshIdToken).toHaveBeenCalledWith(true));
    vRefresh.remove();
    dRefresh.resolve('fresh-tok');
    await Promise.resolve();
    expect(bridge.authenticatedFetch).not.toHaveBeenCalled();
    expect(router.navigate).not.toHaveBeenCalled();

    const dProfile = createDeferred<Response>();
    vi.mocked(amplifyAuth.confirmSignUp).mockResolvedValueOnce({ isSignUpComplete: true } as never);
    vi.mocked(amplifyAuth.autoSignIn).mockResolvedValueOnce({ isSignedIn: true } as never);
    vi.spyOn(bridge, 'authenticatedFetch').mockReturnValueOnce(dProfile.promise);
    const v5 = document.createElement('kw-auth-form');
    v5.setAttribute('data-mode', 'signup');
    document.body.appendChild(v5);
    fillSignup(v5);
    (v5.querySelector('#kw-signup-first-name') as HTMLInputElement).value = 'Ada';
    vi.mocked(amplifyAuth.signUp).mockResolvedValueOnce({ nextStep: { signUpStep: 'CONFIRM_SIGN_UP' } } as never);
    submitForm(v5);
    await vi.waitFor(() => expect(v5.querySelector('#kw-verify-code')).not.toBeNull());
    (v5.querySelector('#kw-verify-code') as HTMLInputElement).value = '123456';
    submitForm(v5);
    await vi.waitFor(() => expect(bridge.authenticatedFetch).toHaveBeenCalled());
    v5.remove();
    dProfile.resolve(new Response(null, { status: 200 }));
    await Promise.resolve();
    expect(router.navigate).not.toHaveBeenCalled();

    const dResetReq = createDeferred<any>();
    vi.mocked(amplifyAuth.resetPassword).mockReturnValueOnce(dResetReq.promise);
    await runDetached(
      'forgot-password',
      (el) => {
        (el.querySelector('#kw-forgot-email') as HTMLInputElement).value = 'u@example.com';
      },
      submitForm,
      () => dResetReq.resolve({}),
    );

    const forgotSetup = async () => {
      const el = document.createElement('kw-auth-form');
      el.setAttribute('data-mode', 'forgot-password');
      document.body.appendChild(el);
      (el.querySelector('#kw-forgot-email') as HTMLInputElement).value = 'u@example.com';
      vi.mocked(amplifyAuth.resetPassword).mockResolvedValueOnce({} as never);
      submitForm(el);
      await vi.waitFor(() => expect(el.querySelector('#kw-reset-code')).not.toBeNull());
      (el.querySelector('#kw-reset-code') as HTMLInputElement).value = '123456';
      (el.querySelector('[data-testid="new-password"]') as HTMLInputElement).value = 'StrongPassword123!';
      (el.querySelector('[data-testid="confirm-password"]') as HTMLInputElement).value = 'StrongPassword123!';
      return el;
    };

    const dResetOk = createDeferred<void>();
    vi.mocked(amplifyAuth.confirmResetPassword).mockReturnValueOnce(dResetOk.promise);
    const r1 = await forgotSetup();
    submitForm(r1);
    r1.remove();
    dResetOk.resolve();
    await Promise.resolve();
    expect(router.navigate).not.toHaveBeenCalled();

    const dResetErr = createDeferred<void>();
    vi.mocked(amplifyAuth.confirmResetPassword).mockReturnValueOnce(dResetErr.promise);
    const r2 = await forgotSetup();
    submitForm(r2);
    r2.remove();
    dResetErr.reject(new Error('late reset'));
    await Promise.resolve();
  });

  it('wipes MFA dialog and restores drawer on disconnect, emits kw:mfa-updated on passkey changes, and handles change-email dialog lifecycle', async () => {
    const drawer = document.createElement('div');
    drawer.className = 'kw-drawer';
    drawer.setAttribute('aria-hidden', 'true');
    drawer.setAttribute('data-kw-modal-aria-hidden', 'false');
    const mfaDlg = document.createElement('kw-mfa-dialog') as KwMfaDialog;
    document.body.append(drawer, mfaDlg);
    mfaDlg.open();
    await vi.waitFor(() => expect(mfaDlg.textContent).toContain('SECRET123'));
    mfaDlg.remove();
    expect(mfaDlg.textContent).not.toContain('SECRET123');
    expect(drawer.getAttribute('aria-hidden')).toBe('false');

    const mfaUpdatedSpy = vi.fn();
    document.addEventListener('kw:mfa-updated', mfaUpdatedSpy);
    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockResolvedValue({
      credentials: [{ credentialId: 'pk-evt', friendlyCredentialName: 'Key' }],
    } as never);
    vi.mocked(amplifyAuth.associateWebAuthnCredential).mockResolvedValueOnce(undefined);
    vi.mocked(amplifyAuth.deleteWebAuthnCredential).mockResolvedValueOnce(undefined);
    const pk = document.createElement('kw-passkey-manager');
    document.body.appendChild(pk);
    await vi.waitFor(() => expect(pk.textContent).toContain('Key'));
    findButton(pk, 'Register').click();
    await vi.waitFor(() => expect(mfaUpdatedSpy).toHaveBeenCalledTimes(1));
    findButton(pk, 'Delete', true).click();
    findButton(pk.querySelector('dialog')!, 'Delete', true).click();
    await vi.waitFor(() => expect(mfaUpdatedSpy).toHaveBeenCalledTimes(2));
    document.removeEventListener('kw:mfa-updated', mfaUpdatedSpy);

    const signup = document.createElement('kw-auth-form');
    signup.setAttribute('data-mode', 'signup');
    document.body.appendChild(signup);
    const unitSelect = signup.querySelector('#kw-signup-unit-type') as HTMLSelectElement;
    unitSelect.options[0].textContent = 'Select unit';
    unitSelect.dispatchEvent(new Event('change'));
    expect(unitSelect.closest('.kw-field')?.classList.contains('kw-field--filled')).toBe(true);

    const dialog = document.createElement('dialog');
    const changeEmail = document.createElement('kw-change-email-dialog');
    changeEmail.setAttribute('data-current-email', 'old@example.com');
    dialog.appendChild(changeEmail);
    document.body.appendChild(dialog);
    let resolveReq!: (v: any) => void;
    vi.mocked(amplifyAuth.updateUserAttribute).mockImplementationOnce(
      () => new Promise((resolve) => (resolveReq = resolve)) as never,
    );
    (changeEmail.querySelector('#kw-new-email') as HTMLInputElement).value = 'new@example.com';
    submitForm(changeEmail);
    const reqCancel = Array.from(changeEmail.querySelectorAll('button')).find((b) => b.textContent === 'Cancel')!;
    expect(reqCancel.disabled).toBe(true);
    const busyCancel = new Event('cancel', { cancelable: true });
    dialog.dispatchEvent(busyCancel);
    expect(busyCancel.defaultPrevented).toBe(true);
    reqCancel.click();
    expect(changeEmail.querySelector('#kw-new-email')).not.toBeNull();
    dialog.dispatchEvent(new Event('close'));
    resolveReq({ nextStep: { updateAttributeStep: 'CONFIRM_ATTRIBUTE_WITH_CODE' } });
    await Promise.resolve();
    expect(changeEmail.querySelector('#kw-email-verify-code')).toBeNull();

    let resolveReqOk!: (v: any) => void;
    vi.mocked(amplifyAuth.updateUserAttribute).mockImplementationOnce(
      () => new Promise((resolve) => (resolveReqOk = resolve)) as never,
    );
    (changeEmail.querySelector('#kw-new-email') as HTMLInputElement).value = 'new@example.com';
    submitForm(changeEmail);
    resolveReqOk({ nextStep: { updateAttributeStep: 'CONFIRM_ATTRIBUTE_WITH_CODE' } });
    await vi.waitFor(() => expect(changeEmail.querySelector('#kw-email-verify-code')).not.toBeNull());

    let resolveConfirm!: () => void;
    vi.mocked(amplifyAuth.confirmUserAttribute).mockImplementationOnce(
      () => new Promise<void>((resolve) => (resolveConfirm = resolve)) as never,
    );
    vi.mocked(authUtils.handleSignOutAndRedirect).mockClear();
    (changeEmail.querySelector('#kw-email-verify-code') as HTMLInputElement).value = '123456';
    submitForm(changeEmail);
    const verifyCancel = Array.from(changeEmail.querySelectorAll('button')).find((b) => b.textContent === 'Cancel')!;
    expect(verifyCancel.disabled).toBe(true);
    verifyCancel.click();
    expect(changeEmail.querySelector('#kw-email-verify-code')).not.toBeNull();
    dialog.dispatchEvent(new Event('close'));
    resolveConfirm();
    await Promise.resolve();
    expect(authUtils.handleSignOutAndRedirect).not.toHaveBeenCalled();

    const idleCancel = new Event('cancel', { cancelable: true });
    dialog.dispatchEvent(idleCancel);
    expect(idleCancel.defaultPrevented).toBe(false);
    dialog.dispatchEvent(new Event('close'));
    expect(changeEmail.querySelector('#kw-new-email')).not.toBeNull();
    changeEmail.remove();
    dialog.dispatchEvent(new Event('close'));
  });

  it('ignores stale concurrent loadMfaStatus resolutions in KwSecuritySettings', async () => {
    let resolveSlow!: (v: boolean) => void;
    let resolveFast!: (v: boolean) => void;
    vi.mocked(mfaStatus.getMfaEnabledFromCognito)
      .mockImplementationOnce(() => new Promise<boolean>((r) => (resolveSlow = r)))
      .mockImplementationOnce(() => new Promise<boolean>((r) => (resolveFast = r)));
    const sec = document.createElement('kw-security-settings');
    document.body.appendChild(sec);
    document.dispatchEvent(new CustomEvent('kw:mfa-updated'));
    await vi.waitFor(() => expect(typeof resolveFast).toBe('function'));
    resolveFast(true);
    await vi.waitFor(() => expect(sec.textContent).toContain('MFA is currently enabled'));
    resolveSlow(false);
    await Promise.resolve();
    expect(sec.textContent).toContain('MFA is currently enabled');
    expect(sec.textContent).not.toContain('Set Up MFA');
    expect(
      Array.from(sec.querySelectorAll('button')).filter((b) => b.textContent?.includes('Disable MFA')),
    ).toHaveLength(1);
    sec.remove();
  });
});
