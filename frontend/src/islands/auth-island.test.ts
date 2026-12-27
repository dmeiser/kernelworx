import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as amplifyAuth from 'aws-amplify/auth';
import QRCode from 'qrcode';
import * as mfaStatus from '../lib/mfaStatus';
import * as passkeyMfa from '../lib/passkeyMfa';
import * as router from '../shell/router';
import { KwAuthForm, KwMfaDialog, KwPasskeyManager, KwSecuritySettings, registerAuthIslands } from './auth-island';

vi.mock('htmx.org', () => ({
  default: { ajax: vi.fn().mockResolvedValue(undefined), config: {} },
}));

vi.mock('aws-amplify/auth', () => ({
  signIn: vi.fn(),
  confirmSignIn: vi.fn(),
  signInWithRedirect: vi.fn(),
  signUp: vi.fn(),
  confirmSignUp: vi.fn(),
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
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    window.history.replaceState({}, '', '/login');
    registerAuthIslands();
    vi.spyOn(router, 'navigate').mockImplementation(() => {});
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValue(false);
    vi.spyOn(passkeyMfa, 'enablePasskeyMfa').mockResolvedValue(undefined);
    vi.mocked(amplifyAuth.listWebAuthnCredentials).mockResolvedValue({ credentials: [] } as never);
    vi.mocked(amplifyAuth.setUpTOTP).mockResolvedValue({
      sharedSecret: 'SECRET123',
      getSetupUri: () => new URL('otpauth://totp/KernelWorx:test@example.com?secret=SECRET123'),
    } as never);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('registers all auth custom elements idempotently', () => {
    registerAuthIslands();
    expect(customElements.get('kw-auth-form')).toBe(KwAuthForm);
    expect(customElements.get('kw-mfa-dialog')).toBe(KwMfaDialog);
    expect(customElements.get('kw-passkey-manager')).toBe(KwPasskeyManager);
    expect(customElements.get('kw-security-settings')).toBe(KwSecuritySettings);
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

    (formEl.querySelector('button[type="button"]') as HTMLButtonElement).click();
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

  it('opens kw-mfa-dialog, renders QR, and verifies TOTP setup', async () => {
    const dialog = document.createElement('kw-mfa-dialog') as KwMfaDialog;
    document.body.appendChild(dialog);
    dialog.open();

    await vi.waitFor(() => expect(QRCode.toDataURL).toHaveBeenCalled());
    expect(dialog.textContent).toContain('SECRET123');

    (dialog.querySelector('#kw-mfa-setup-code') as HTMLInputElement).value = '111222';
    vi.mocked(amplifyAuth.verifyTOTPSetup).mockResolvedValueOnce(undefined);
    vi.mocked(amplifyAuth.updateMFAPreference).mockResolvedValueOnce(undefined);
    dialog.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(dialog.textContent).toContain('MFA enabled'));

    dialog.open();
    dialog.querySelector('dialog')!.dispatchEvent(new Event('close'));
    dialog.close();
    expect(dialog.querySelector('dialog')!.hasAttribute('open')).toBe(false);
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
    await vi.waitFor(() =>
      expect(amplifyAuth.deleteWebAuthnCredential).toHaveBeenCalledWith({ credentialId: 'cred-1' }),
    );
  });

  it('handles disabled MFA toggle in security settings', async () => {
    vi.spyOn(mfaStatus, 'getMfaEnabledFromCognito').mockResolvedValueOnce(true);
    const settings = document.createElement('kw-security-settings');
    document.body.appendChild(settings);
    await vi.waitFor(() => expect(settings.textContent).toContain('Disable MFA'));

    const disableBtn = Array.from(settings.querySelectorAll('button')).find(
      (b) => b.textContent === 'Disable MFA',
    ) as HTMLButtonElement;
    vi.mocked(amplifyAuth.updateMFAPreference).mockResolvedValueOnce(undefined);
    disableBtn.click();
    await vi.waitFor(() => expect(amplifyAuth.updateMFAPreference).toHaveBeenCalledWith({ totp: 'DISABLED' }));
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
    vi.mocked(amplifyAuth.updateMFAPreference).mockRejectedValueOnce(new Error('disable fail'));
    const sec2 = document.createElement('kw-security-settings');
    document.body.appendChild(sec2);
    await vi.waitFor(() => expect(sec2.textContent).toContain('Disable MFA'));
    findButton(sec2, 'Disable MFA', true).click();
    await vi.waitFor(() => expect(sec2.textContent).toContain('disable fail'));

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
});
