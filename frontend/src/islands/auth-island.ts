import {
  associateWebAuthnCredential,
  autoSignIn,
  confirmResetPassword,
  confirmSignIn,
  confirmSignUp,
  confirmUserAttribute,
  deleteWebAuthnCredential,
  listWebAuthnCredentials,
  resetPassword,
  setUpTOTP,
  signIn,
  signInWithRedirect,
  signUp,
  updateMFAPreference,
  updatePassword,
  updateUserAttribute,
  verifyTOTPSetup,
  type AuthWebAuthnCredential,
} from 'aws-amplify/auth';
import QRCode from 'qrcode';
import { UNIT_TYPES } from '../constants/unitTypes';
import { checkIsFederatedSession, handleSignOutAndRedirect, PASSWORD_REGEX } from '../lib/authUtils';
import { getMfaEnabledFromCognito } from '../lib/mfaStatus';
import { enablePasskeyMfa, passkeyMfaFailureMessage } from '../lib/passkeyMfa';
import { getSafeRedirect } from '../lib/redirect';
import { clearEl, createCallout, createIcon, createWordmark, el } from '../shell/dom';
import { authenticatedFetch, refreshIdToken } from '../shell/htmxBridge';
import {
  closeModalDialog,
  isSelectFilled,
  navigate,
  openModalDialog,
  restoreModalDrawerIfNoOpenDialog,
  setModalDrawerHidden,
} from '../shell/router';
import { showToast } from '../shell/toast';

interface SignupOptionalFields {
  givenName: string;
  familyName: string;
  city: string;
  state: string;
  unitType: string;
  unitNumber: string;
}

function parsePositiveUnitNumber(raw: string): number | null {
  const num = Number.parseInt(raw, 10);
  return raw && Number.isFinite(num) && num > 0 ? num : null;
}

function buildOptionalProfilePayload(fields: SignupOptionalFields): Record<string, string | number> {
  const payload: Record<string, string | number> = {};
  const strKeys: (keyof Omit<SignupOptionalFields, 'unitNumber'>)[] = [
    'givenName',
    'familyName',
    'city',
    'state',
    'unitType',
  ];
  for (const key of strKeys) {
    if (fields[key]) payload[key] = fields[key];
  }
  const num = parsePositiveUnitNumber(fields.unitNumber);
  if (num !== null) payload.unitNumber = num;
  return payload;
}

async function saveSignupOptionalFields(fields: SignupOptionalFields | null): Promise<void> {
  if (!fields) return;
  const payload = buildOptionalProfilePayload(fields);
  if (Object.keys(payload).length === 0) return;
  try {
    const response = await authenticatedFetch('/api/v1/account/profile', {
      method: 'PATCH',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!response.ok) throw new Error(`Profile save failed (${response.status})`);
  } catch {
    showToast(
      'Account created, but some optional profile details could not be saved. You can add them in Settings.',
      'info',
    );
  }
}

function buildFederatedNotice(): HTMLDivElement {
  const signOutBtn = el('button', {
    className: 'kw-btn kw-btn--primary',
    text: 'Sign Out',
    attrs: { type: 'button' },
  });
  signOutBtn.addEventListener('click', () => {
    void handleSignOutAndRedirect();
  });
  return el('div', {
    className: 'kw-stack kw-stack--sm',
    children: [
      createCallout('warning', 'Administrator Security Policy: Changing MFA requires a password sign-in.'),
      el('p', {
        className: 'kw-body2 kw-text-muted',
        text: 'This account signs in through a social provider which cannot present MFA. Please sign out and sign in with your email and password.',
      }),
      el('div', { children: [signOutBtn] }),
    ],
  });
}

function setButtonsDisabled(root: ParentNode, selector: string, disabled: boolean): void {
  for (const btn of root.querySelectorAll<HTMLButtonElement>(selector)) {
    btn.disabled = disabled;
  }
}

function extractObjectMessage(err: unknown): string | undefined {
  if (typeof err !== 'object' || err === null) return undefined;
  const message = (err as { message?: unknown }).message;
  return typeof message === 'string' && message.length > 0 ? message : undefined;
}

function errorText(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message) return err.message;
  return extractObjectMessage(err) ?? fallback;
}

function readRedirectTarget(): string {
  const params = new URLSearchParams(window.location.search);
  return getSafeRedirect(params.get('redirect'), '/home');
}

function buildField(
  labelText: string,
  inputAttrs: Record<string, string | boolean | undefined>,
  helperText?: string,
): { wrapper: HTMLDivElement; input: HTMLInputElement } {
  const input = el('input', {
    className: 'kw-input',
    attrs: inputAttrs,
  });
  const id = typeof inputAttrs.id === 'string' ? inputAttrs.id : undefined;
  const labelChildren: (Node | string)[] = [labelText];
  if (inputAttrs.required) {
    labelChildren.push(el('span', { className: 'kw-required-asterisk', attrs: { 'aria-hidden': 'true' } }));
  }
  const wrapper = el('div', {
    className: 'kw-field kw-field--floating',
    children: [
      el('div', { className: 'kw-input-box', children: [input] }),
      el('label', { className: 'kw-label kw-label--floating', attrs: { for: id }, children: labelChildren }),
      helperText ? el('span', { className: 'kw-helper', text: helperText }) : null,
    ],
  });
  const syncFilled = () => {
    wrapper.classList.toggle('kw-field--filled', input.value.length > 0);
  };
  input.addEventListener('input', syncFilled);
  syncFilled();
  return { wrapper, input };
}

function buildSelectField(
  labelText: string,
  selectAttrs: Record<string, string | boolean | undefined>,
  options: readonly { value: string; label: string }[],
  helperText?: string,
): HTMLDivElement {
  const select = el('select', {
    className: 'kw-select',
    attrs: selectAttrs,
    children: options.map((opt) => el('option', { text: opt.label, attrs: { value: opt.value } })),
  });
  const id = typeof selectAttrs.id === 'string' ? selectAttrs.id : undefined;
  const wrapper = el('div', {
    className: 'kw-field kw-field--floating kw-auth-field--normal',
    children: [
      el('div', { className: 'kw-input-box', children: [select] }),
      el('label', { className: 'kw-label kw-label--floating', attrs: { for: id }, text: labelText }),
      helperText ? el('span', { className: 'kw-helper', text: helperText }) : null,
    ],
  });
  const syncSelectFilled = () => {
    wrapper.classList.toggle('kw-field--filled', isSelectFilled(select));
  };
  select.addEventListener('change', syncSelectFilled);
  syncSelectFilled();
  return wrapper;
}

function buildSignupNormalField(
  labelText: string,
  inputAttrs: Record<string, string | boolean | undefined>,
  helperText?: string,
): { wrapper: HTMLDivElement; input: HTMLInputElement } {
  const field = buildField(labelText, inputAttrs, helperText);
  field.wrapper.classList.add('kw-auth-field--normal');
  return field;
}

function renderAuthHeader(title: string, subtitle: string): HTMLDivElement {
  const logo = el('img', {
    className: 'kw-brand-logo',
    attrs: { src: '/kernelworx-logo.svg', alt: 'KernelWorx mark' },
  });
  return el('div', {
    className: 'kw-auth-header',
    children: [
      el('div', { className: 'kw-auth-brand', children: [logo, createWordmark('/', 'heading')] }),
      el('h1', { className: 'kw-auth-title', text: title }),
      el('p', { className: 'kw-body2', text: subtitle }),
    ],
  });
}

function validateSignupInput(email: string, password: string, confirm: string, ageChecked: boolean): string | null {
  const checks: [() => boolean, string][] = [
    [() => [email, password, confirm].every(Boolean), 'Email and password are required'],
    [() => email.includes('@'), 'Please enter a valid email address'],
    [
      () => PASSWORD_REGEX.test(password),
      'Password must be at least 15 characters and include uppercase, lowercase, number, and symbol',
    ],
    [() => password === confirm, 'Passwords do not match'],
    [() => ageChecked, 'You must be 13 years or older to create an account'],
  ];
  return checks.find(([valid]) => !valid())?.[1] ?? null;
}

function validateResetInput(code: string, password: string, confirm: string): string | null {
  if (!/^\d{6}$/.test(code.trim())) return 'Confirmation code must be 6 digits';
  if (!PASSWORD_REGEX.test(password)) {
    return 'Password must be at least 15 characters and include uppercase, lowercase, number, and symbol';
  }
  if (password !== confirm) return 'Passwords do not match';
  return null;
}

function setBanner(slot: HTMLElement, severity: 'error' | 'success' | 'info', message: string | null): void {
  clearEl(slot);
  if (message) {
    slot.appendChild(createCallout(severity, message));
  }
}

export class KwAuthForm extends HTMLElement {
  private mode = 'login';
  private alertSlot: HTMLDivElement = el('div');
  private pendingSignupFields: SignupOptionalFields | null = null;
  private isSubmitting = false;
  private submitEpoch = 0;

  private resetSubmitState(): void {
    this.submitEpoch += 1;
    this.isSubmitting = false;
  }

  private async runSubmit(task: (isCurrent: () => boolean) => Promise<void>): Promise<void> {
    if (this.isSubmitting) return;
    const epoch = this.submitEpoch;
    const isCurrent = () => epoch === this.submitEpoch && this.isConnected;
    this.isSubmitting = true;
    const selector = 'button[type="submit"], .kw-auth-passkey, .kw-auth-google, .kw-auth-back';
    setButtonsDisabled(this, selector, true);
    try {
      await task(isCurrent);
    } finally {
      if (isCurrent()) {
        this.isSubmitting = false;
        setButtonsDisabled(this, selector, false);
      }
    }
  }

  connectedCallback(): void {
    this.mode = this.getAttribute('data-mode') ?? 'login';
    this.renderMode();
  }

  private renderMode(): void {
    this.resetSubmitState();
    clearEl(this);
    this.alertSlot = el('div');
    if (this.mode === 'signup') {
      this.renderSignup();
      return;
    }
    if (this.mode === 'forgot-password') {
      this.renderForgotEmail();
      return;
    }
    this.renderLogin();
  }

  private renderLogin(): void {
    const emailField = buildField('Email', {
      id: 'kw-login-email',
      type: 'email',
      required: true,
      autocomplete: 'email',
    });
    const passwordField = buildField('Password', {
      id: 'kw-login-password',
      type: 'password',
      required: true,
      autocomplete: 'current-password',
    });
    const submitBtn = el('button', {
      className: 'kw-btn kw-btn--primary kw-btn--lg kw-btn--full kw-auth-submit',
      text: 'Sign In',
      attrs: { type: 'submit' },
    });
    const passkeyBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--lg kw-btn--full kw-auth-passkey',
      attrs: { type: 'button' },
      children: [createIcon('Fingerprint', 'kw-icon--sm'), 'Sign In with Passkey'],
    });
    const googleBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--lg kw-btn--full kw-auth-google',
      attrs: { type: 'button' },
      children: [createIcon('Google', 'kw-icon--sm'), 'Continue with Google'],
    });

    const form = el('form', {
      children: [
        el('div', { className: 'kw-auth-fields', children: [emailField.wrapper, passwordField.wrapper] }),
        el('div', {
          className: 'kw-auth-forgot',
          children: [
            el('button', {
              className: 'kw-link-btn',
              text: 'Forgot password?',
              attrs: { type: 'button', 'data-nav': '/forgot-password' },
            }),
          ],
        }),
        submitBtn,
        passkeyBtn,
      ],
    });

    form.addEventListener('submit', (event) => {
      event.preventDefault();
      void this.handleLoginSubmit(emailField.input.value.trim(), passwordField.input.value);
    });
    passkeyBtn.addEventListener('click', () => {
      void this.handlePasskeyLogin(emailField.input.value.trim());
    });
    googleBtn.addEventListener('click', () => {
      void this.handleGoogleLogin();
    });

    this.append(
      renderAuthHeader('Welcome Back', 'Sign in to your KernelWorx account'),
      this.alertSlot,
      form,
      el('div', {
        className: 'kw-auth-divider',
        children: [el('span', { className: 'kw-auth-divider__text', text: 'OR' })],
      }),
      googleBtn,
      el('p', {
        className: 'kw-body2 kw-auth-signup',
        children: [
          "Don't have an account?",
          ' ',
          el('button', {
            className: 'kw-link-btn',
            text: 'Sign up',
            attrs: { type: 'button', 'data-nav': '/signup' },
          }),
        ],
      }),
    );
  }

  private async handleLoginSubmit(email: string, password: string): Promise<void> {
    await this.runSubmit(async (isCurrent) => {
      setBanner(this.alertSlot, 'error', null);
      try {
        const result = await signIn({ username: email, password });
        if (!isCurrent()) return;
        await this.handleSignInResult(result.isSignedIn, result.nextStep?.signInStep, isCurrent);
      } catch (err: unknown) {
        if (!isCurrent()) return;
        setBanner(this.alertSlot, 'error', errorText(err, 'Login failed. Please check your credentials.'));
      }
    });
  }

  private showFallbackSignInStep(step?: string): void {
    if (step?.includes('WEBAUTHN')) {
      setBanner(this.alertSlot, 'info', 'Use your security key, fingerprint, or face recognition to sign in');
      return;
    }
    setBanner(this.alertSlot, 'error', step ? `Unexpected authentication step: ${step}` : 'Authentication failed.');
  }

  private async handleSignInStep(step: string | undefined, isCurrent: () => boolean): Promise<void> {
    const handlers: Record<string, () => Promise<void> | void> = {
      CONFIRM_SIGN_IN_WITH_TOTP_CODE: () => this.renderTotpChallenge(),
      CONFIRM_SIGN_IN_WITH_SMS_CODE: () => this.renderTotpChallenge(),
      CONFIRM_SIGN_IN_WITH_EMAIL_CODE: () => this.renderTotpChallenge(),
      CONTINUE_SIGN_IN_WITH_FIRST_FACTOR_SELECTION: () => this.selectWebAuthnFactor(isCurrent),
      CONFIRM_SIGN_IN_WITH_PASSWORD: () =>
        setBanner(
          this.alertSlot,
          'error',
          'No passkey found for this account. Please register a passkey first or use password login.',
        ),
    };
    const handler = step ? handlers[step] : undefined;
    if (handler) {
      await handler();
      return;
    }
    this.showFallbackSignInStep(step);
  }

  private async handleSignInResult(
    isSignedIn: boolean,
    step: string | undefined,
    isCurrent: () => boolean,
  ): Promise<void> {
    if (isSignedIn) {
      navigate(readRedirectTarget(), true);
      return;
    }
    await this.handleSignInStep(step, isCurrent);
  }

  private async selectWebAuthnFactor(isCurrent: () => boolean): Promise<void> {
    try {
      const result = await confirmSignIn({ challengeResponse: 'WEB_AUTHN' });
      if (!isCurrent()) return;
      await this.handleSignInResult(result.isSignedIn, result.nextStep?.signInStep, isCurrent);
    } catch (err: unknown) {
      if (!isCurrent()) return;
      setBanner(this.alertSlot, 'error', errorText(err, 'Passkey authentication failed.'));
    }
  }

  private async performPasskeySignIn(email: string, isCurrent: () => boolean): Promise<void> {
    try {
      const result = await signIn({ username: email, options: { authFlowType: 'USER_AUTH' } });
      if (!isCurrent()) return;
      await this.handleSignInResult(result.isSignedIn, result.nextStep?.signInStep, isCurrent);
    } catch (err: unknown) {
      if (!isCurrent()) return;
      setBanner(
        this.alertSlot,
        'error',
        errorText(err, 'Passkey authentication failed. Make sure you have a passkey registered.'),
      );
    }
  }

  private async handlePasskeyLogin(email: string): Promise<void> {
    await this.runSubmit(async (isCurrent) => {
      if (!email) {
        setBanner(this.alertSlot, 'error', 'Please enter your email address');
        return;
      }
      setBanner(this.alertSlot, 'error', null);
      await this.performPasskeySignIn(email, isCurrent);
    });
  }

  private async handleGoogleLogin(): Promise<void> {
    await this.runSubmit(async (isCurrent) => {
      try {
        const target = readRedirectTarget();
        sessionStorage.setItem('oauth_redirect', target);
        await signInWithRedirect({ provider: 'Google' });
      } catch {
        if (!isCurrent()) return;
        setBanner(this.alertSlot, 'error', 'Google login failed. Please try again.');
      }
    });
  }

  private renderTotpChallenge(): void {
    this.resetSubmitState();
    clearEl(this);
    this.alertSlot = el('div');
    const codeField = buildField('MFA Code', {
      id: 'kw-mfa-code',
      type: 'text',
      required: true,
      autocomplete: 'one-time-code',
      maxlength: '6',
      pattern: '[0-9]*',
    });
    const verifyBtn = el('button', {
      className: 'kw-btn kw-btn--primary kw-btn--lg kw-btn--full',
      text: 'Verify',
      attrs: { type: 'submit' },
    });
    const backBtn = el('button', {
      className: 'kw-btn kw-btn--text kw-btn--full kw-auth-back',
      text: 'Back to Login',
      attrs: { type: 'button' },
    });
    const form = el('form', {
      className: 'kw-stack',
      children: [codeField.wrapper, verifyBtn, backBtn],
    });
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      void this.handleTotpSubmit(codeField.input.value.trim());
    });
    backBtn.addEventListener('click', () => {
      this.renderMode();
    });
    this.append(
      renderAuthHeader('Welcome Back', 'Enter the 6-digit code from your authenticator app'),
      this.alertSlot,
      form,
    );
  }

  private async handleTotpSubmit(code: string): Promise<void> {
    await this.runSubmit(async (isCurrent) => {
      setBanner(this.alertSlot, 'error', null);
      try {
        const result = await confirmSignIn({ challengeResponse: code });
        if (!isCurrent()) return;
        if (result.isSignedIn) {
          navigate(readRedirectTarget(), true);
          return;
        }
        setBanner(this.alertSlot, 'error', 'MFA verification failed');
      } catch (err: unknown) {
        if (!isCurrent()) return;
        setBanner(this.alertSlot, 'error', errorText(err, 'Invalid MFA code'));
      }
    });
  }

  private renderSignup(): void {
    const emailField = buildSignupNormalField('Email Address', {
      id: 'kw-signup-email',
      type: 'email',
      required: true,
      autocomplete: 'email',
    });
    const firstNameField = buildSignupNormalField(
      'First Name',
      { id: 'kw-signup-first-name', type: 'text' },
      'Optional',
    );
    const lastNameField = buildSignupNormalField('Last Name', { id: 'kw-signup-last-name', type: 'text' }, 'Optional');
    const cityField = buildSignupNormalField('City', { id: 'kw-signup-city', type: 'text' }, 'Optional');
    const stateField = buildSignupNormalField(
      'State',
      { id: 'kw-signup-state', type: 'text', maxlength: '2' },
      'Optional (e.g., CA, TX, NY)',
    );
    const unitTypeField = buildSelectField(
      'Unit Type (Optional)',
      { id: 'kw-signup-unit-type' },
      [{ value: '', label: '' }, ...UNIT_TYPES.filter((opt) => opt.value !== '')],
      'Select the type of Scouting unit',
    );
    const unitNumberField = buildSignupNormalField(
      'Unit Number (Optional)',
      { id: 'kw-signup-unit-number', type: 'number', min: '1', step: '1' },
      'Optional (e.g., 123, 456)',
    );
    const passwordField = buildSignupNormalField(
      'Password',
      { id: 'kw-signup-password', type: 'password', required: true, autocomplete: 'new-password' },
      'Minimum 15 characters with uppercase, lowercase, numbers, and symbols',
    );
    const confirmField = buildSignupNormalField('Confirm Password', {
      id: 'kw-signup-confirm',
      type: 'password',
      required: true,
      autocomplete: 'new-password',
    });
    const ageInput = el('input', {
      className: 'kw-checkbox__input',
      attrs: { type: 'checkbox', required: true, id: 'kw-signup-age' },
    });
    const ageLabel = el('label', {
      className: 'kw-check-label kw-auth-age-label',
      attrs: { for: 'kw-signup-age' },
      children: [
        el('span', {
          className: 'kw-checkbox',
          children: [
            ageInput,
            createIcon('CheckBoxOutlineBlank', 'kw-checkbox__icon-off'),
            createIcon('CheckBox', 'kw-checkbox__icon-on'),
          ],
        }),
        el('span', {
          children: [
            'I confirm that I am 13 years of age or older',
            el('span', { className: 'kw-required-asterisk', attrs: { 'aria-hidden': 'true' } }),
          ],
        }),
      ],
    });
    const submitBtn = el('button', {
      className: 'kw-btn kw-btn--primary kw-btn--full kw-auth-signup-submit',
      text: 'Create Account',
      attrs: { type: 'submit' },
    });
    const form = el('form', {
      className: 'kw-auth-fields--compact',
      children: [
        emailField.wrapper,
        el('div', { className: 'kw-auth-field-row', children: [firstNameField.wrapper, lastNameField.wrapper] }),
        cityField.wrapper,
        stateField.wrapper,
        unitTypeField,
        unitNumberField.wrapper,
        passwordField.wrapper,
        confirmField.wrapper,
        ageLabel,
        submitBtn,
      ],
    });
    form.noValidate = true;
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const unitSelect = unitTypeField.querySelector('select');
      this.pendingSignupFields = {
        givenName: firstNameField.input.value.trim(),
        familyName: lastNameField.input.value.trim(),
        city: cityField.input.value.trim(),
        state: stateField.input.value.trim(),
        unitType: unitSelect ? unitSelect.value.trim() : '',
        unitNumber: unitNumberField.input.value.trim(),
      };
      void this.handleSignupSubmit(
        emailField.input.value.trim(),
        passwordField.input.value,
        confirmField.input.value,
        ageInput.checked,
      );
    });
    this.append(
      renderAuthHeader('Create Account', 'Join KernelWorx to manage your popcorn sales'),
      this.alertSlot,
      form,
      el('p', {
        className: 'kw-body2 kw-auth-signup--inline',
        children: [
          'Already have an account? ',
          el('button', {
            className: 'kw-link-btn',
            text: 'Sign In',
            attrs: { type: 'button', 'data-nav': '/login' },
          }),
        ],
      }),
    );
  }

  private async executeSignUp(email: string, password: string, isCurrent: () => boolean): Promise<void> {
    try {
      const result = await signUp({
        username: email,
        password,
        options: { userAttributes: { email }, autoSignIn: true },
      });
      if (!isCurrent()) return;
      if (result.nextStep.signUpStep === 'CONFIRM_SIGN_UP') {
        this.renderSignupVerify(email);
        return;
      }
      navigate('/login', true);
    } catch (err: unknown) {
      if (!isCurrent()) return;
      setBanner(this.alertSlot, 'error', errorText(err, 'Signup failed. Please try again'));
    }
  }

  private async handleSignupSubmit(
    email: string,
    password: string,
    confirm: string,
    ageChecked: boolean,
  ): Promise<void> {
    await this.runSubmit(async (isCurrent) => {
      const validationError = validateSignupInput(email, password, confirm, ageChecked);
      if (validationError) {
        setBanner(this.alertSlot, 'error', validationError);
        return;
      }
      setBanner(this.alertSlot, 'error', null);
      await this.executeSignUp(email, password, isCurrent);
    });
  }

  private renderSignupVerify(email: string): void {
    this.resetSubmitState();
    clearEl(this);
    this.alertSlot = el('div');
    setBanner(this.alertSlot, 'success', 'Please check your email for a verification code');
    const codeField = buildField('Verification Code', {
      id: 'kw-verify-code',
      type: 'text',
      required: true,
      autocomplete: 'one-time-code',
    });
    const verifyBtn = el('button', {
      className: 'kw-btn kw-btn--primary kw-btn--lg kw-btn--full',
      text: 'Verify Email',
      attrs: { type: 'submit' },
    });
    const form = el('form', {
      className: 'kw-stack',
      children: [codeField.wrapper, verifyBtn],
    });
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      void this.handleSignupConfirm(email, codeField.input.value.trim());
    });
    this.append(renderAuthHeader('Verify Email', `We've sent a verification code to ${email}.`), this.alertSlot, form);
  }

  private async saveOptionalAndEnterApp(isCurrent: () => boolean): Promise<void> {
    await refreshIdToken(true);
    if (!isCurrent()) return;
    await saveSignupOptionalFields(this.pendingSignupFields);
    if (!isCurrent()) return;
    this.pendingSignupFields = null;
    navigate('/home', true);
  }

  private async finishSignupAutoSignIn(isCurrent: () => boolean): Promise<void> {
    try {
      await autoSignIn();
      if (!isCurrent()) return;
      await this.saveOptionalAndEnterApp(isCurrent);
    } catch {
      if (!isCurrent()) return;
      setBanner(this.alertSlot, 'success', 'Email verified! Redirecting to sign in...');
      navigate('/login', true);
    }
  }

  private async handleSignupConfirm(email: string, code: string): Promise<void> {
    await this.runSubmit(async (isCurrent) => {
      try {
        await confirmSignUp({ username: email, confirmationCode: code });
        if (!isCurrent()) return;
        await this.finishSignupAutoSignIn(isCurrent);
      } catch (err: unknown) {
        if (!isCurrent()) return;
        setBanner(this.alertSlot, 'error', errorText(err, 'Verification failed. Please try again'));
      }
    });
  }

  private renderForgotEmail(): void {
    const emailField = buildField('Email', {
      id: 'kw-forgot-email',
      type: 'email',
      required: true,
      autocomplete: 'email',
    });
    const sendBtn = el('button', {
      className: 'kw-btn kw-btn--primary kw-btn--lg kw-btn--full kw-auth-submit',
      text: 'Send Reset Code',
      attrs: { type: 'submit' },
    });
    const form = el('form', {
      children: [
        el('div', { className: 'kw-auth-fields', children: [emailField.wrapper] }),
        sendBtn,
        el('p', {
          className: 'kw-body2 kw-auth-signup--inline',
          children: [
            'Remember your password?',
            ' ',
            el('button', {
              className: 'kw-link-btn',
              text: 'Sign In',
              attrs: { type: 'button', 'data-nav': '/login' },
            }),
          ],
        }),
      ],
    });
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      void this.handleResetRequest(emailField.input.value.trim());
    });
    this.append(renderAuthHeader('Reset Password', 'Enter your email to receive a reset code'), this.alertSlot, form);
  }

  private async handleResetRequest(email: string): Promise<void> {
    await this.runSubmit(async (isCurrent) => {
      if (!email || !email.includes('@')) {
        setBanner(this.alertSlot, 'error', 'Please enter a valid email address');
        return;
      }
      try {
        await resetPassword({ username: email });
      } catch {
        // Keep confirmation uniform to avoid account enumeration.
      }
      if (!isCurrent()) return;
      this.renderForgotConfirm(email);
    });
  }

  private renderForgotConfirm(email: string): void {
    this.resetSubmitState();
    clearEl(this);
    this.alertSlot = el('div');
    setBanner(this.alertSlot, 'success', `If an account exists for ${email}, a reset code has been sent.`);
    const codeField = buildField('Confirmation Code', {
      id: 'kw-reset-code',
      type: 'text',
      required: true,
      autocomplete: 'one-time-code',
      maxlength: '6',
    });
    const newPasswordField = buildField(
      'New Password',
      {
        id: 'kw-new-password',
        type: 'password',
        required: true,
        autocomplete: 'new-password',
        'data-testid': 'new-password',
      },
      'Minimum 15 characters with uppercase, lowercase, numbers, and symbols',
    );
    const confirmPasswordField = buildField('Confirm New Password', {
      id: 'kw-confirm-password',
      type: 'password',
      required: true,
      autocomplete: 'new-password',
      'data-testid': 'confirm-password',
    });
    const submitBtn = el('button', {
      className: 'kw-btn kw-btn--primary kw-btn--lg kw-btn--full',
      text: 'Reset Password',
      attrs: { type: 'submit' },
    });
    const form = el('form', {
      className: 'kw-stack',
      children: [codeField.wrapper, newPasswordField.wrapper, confirmPasswordField.wrapper, submitBtn],
    });
    form.noValidate = true;
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      void this.handleResetConfirm(
        email,
        codeField.input.value,
        newPasswordField.input.value,
        confirmPasswordField.input.value,
      );
    });
    this.append(
      renderAuthHeader('Reset Password', 'Enter the confirmation code and your new password'),
      this.alertSlot,
      form,
    );
  }

  private async executeResetConfirm(
    email: string,
    code: string,
    password: string,
    isCurrent: () => boolean,
  ): Promise<void> {
    try {
      await confirmResetPassword({ username: email, confirmationCode: code.trim(), newPassword: password });
      if (!isCurrent()) return;
      navigate('/login', true);
    } catch (err: unknown) {
      if (!isCurrent()) return;
      setBanner(this.alertSlot, 'error', errorText(err, 'Unable to reset password. Please try again.'));
    }
  }

  private async handleResetConfirm(email: string, code: string, password: string, confirm: string): Promise<void> {
    await this.runSubmit(async (isCurrent) => {
      const validationError = validateResetInput(code, password, confirm);
      if (validationError) {
        setBanner(this.alertSlot, 'error', validationError);
        return;
      }
      await this.executeResetConfirm(email, code, password, isCurrent);
    });
  }
}

export class KwMfaDialog extends HTMLElement {
  private dialog: HTMLDialogElement | null = null;
  private content: HTMLDivElement | null = null;
  private alertSlot: HTMLDivElement = el('div');
  private setupSeq = 0;
  private isSubmitting = false;

  connectedCallback(): void {
    if (this.dialog) return;
    const closeBtn = el('button', {
      className: 'kw-icon-btn kw-icon-btn--sm',
      attrs: { type: 'button', 'aria-label': 'Close' },
      children: [createIcon('Close', 'kw-icon--sm')],
    });
    closeBtn.addEventListener('click', () => this.close());
    this.content = el('div', { className: 'kw-dialog-content kw-stack' });
    this.dialog = el('dialog', {
      className: 'kw-dialog',
      children: [el('div', { className: 'kw-dialog-title', children: ['Set Up MFA', closeBtn] }), this.content],
    });
    this.dialog.dataset.kwCloseBound = '1';
    this.dialog.addEventListener('close', () => {
      this.wipeSensitiveContent();
      if (this.dialog) setModalDrawerHidden(this.dialog, false);
    });
    this.appendChild(this.dialog);
  }

  disconnectedCallback(): void {
    this.wipeSensitiveContent();
    restoreModalDrawerIfNoOpenDialog();
  }

  wipeSensitiveContent(): void {
    this.setupSeq += 1;
    this.isSubmitting = false;
    if (this.content) {
      for (const img of this.content.querySelectorAll('img')) {
        img.removeAttribute('src');
      }
      clearEl(this.content);
    }
    clearEl(this.alertSlot);
  }

  open(): void {
    if (!this.dialog || this.dialog.open) return;
    openModalDialog(this.dialog);
    void this.loadSetup(++this.setupSeq);
  }

  close(): void {
    this.wipeSensitiveContent();
    if (!this.dialog) return;
    closeModalDialog(this.dialog);
  }

  private isSetupCurrent(seq: number): boolean {
    return seq === this.setupSeq;
  }

  private async checkFederatedSession(seq: number): Promise<boolean> {
    const federated = await checkIsFederatedSession();
    if (!federated) return false;
    if (this.isSetupCurrent(seq) && this.content) {
      this.content.appendChild(buildFederatedNotice());
    }
    return true;
  }

  private async checkPreexistingMfa(seq: number): Promise<boolean> {
    const enabled = await getMfaEnabledFromCognito();
    if (!this.isSetupCurrent(seq)) return true;
    if (enabled) {
      setBanner(this.alertSlot, 'success', 'Multi-factor authentication is already enabled on your account.');
      return true;
    }
    return this.checkFederatedSession(seq);
  }

  private async resolveTotpSetup(seq: number): Promise<void> {
    if (await this.checkPreexistingMfa(seq)) return;
    const totp = await setUpTOTP();
    if (!this.isSetupCurrent(seq)) return;
    const dataUrl = await QRCode.toDataURL(totp.getSetupUri('KernelWorx').href);
    if (this.isSetupCurrent(seq)) this.renderSetupForm(dataUrl, totp.sharedSecret);
  }

  private async loadSetup(seq: number): Promise<void> {
    if (!this.content) return;
    clearEl(this.content);
    this.alertSlot = el('div');
    this.content.appendChild(this.alertSlot);
    try {
      await this.resolveTotpSetup(seq);
    } catch (err: unknown) {
      if (seq === this.setupSeq) {
        setBanner(this.alertSlot, 'error', errorText(err, 'Failed to initialize MFA setup'));
      }
    }
  }

  private renderSetupForm(qrDataUrl: string, secret: string): void {
    if (!this.content) return;
    const codeField = buildField('Verification Code', {
      id: 'kw-mfa-setup-code',
      type: 'text',
      required: true,
      maxlength: '6',
      autocomplete: 'one-time-code',
    });
    const verifyBtn = el('button', {
      className: 'kw-btn kw-btn--primary kw-btn--full',
      text: 'Verify & Enable MFA',
      attrs: { type: 'submit' },
    });
    const form = el('form', {
      className: 'kw-stack',
      children: [codeField.wrapper, verifyBtn],
    });
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      void this.verifySetup(codeField.input.value.trim(), form);
    });
    this.content.append(
      el('div', {
        className: 'kw-row kw-row--center',
        children: [el('img', { className: 'kw-qr-img', attrs: { src: qrDataUrl, alt: 'MFA QR Code' } })],
      }),
      el('div', { className: 'kw-paper--outlined kw-mono', text: secret }),
      form,
    );
  }

  private async commitTotpSetup(code: string, seq: number): Promise<void> {
    await verifyTOTPSetup({ code });
    if (!this.isSetupCurrent(seq)) return;
    await updateMFAPreference({ totp: 'PREFERRED' });
    this.close();
    await handleSignOutAndRedirect();
    showToast('MFA enabled — please sign in again.', 'success');
  }

  private async verifySetup(code: string, form: HTMLFormElement): Promise<void> {
    if (this.isSubmitting) return;
    const seq = this.setupSeq;
    this.isSubmitting = true;
    setButtonsDisabled(form, 'button[type="submit"]', true);
    try {
      await this.commitTotpSetup(code, seq);
    } catch (err: unknown) {
      if (this.isSetupCurrent(seq)) {
        setBanner(this.alertSlot, 'error', errorText(err, 'Invalid verification code'));
      }
    } finally {
      if (this.isSetupCurrent(seq)) {
        this.isSubmitting = false;
        setButtonsDisabled(form, 'button[type="submit"]', false);
      }
    }
  }
}

export class KwPasskeyManager extends HTMLElement {
  private listSlot: HTMLDivElement = el('div', { className: 'kw-stack kw-stack--sm' });
  private alertSlot: HTMLDivElement = el('div');
  private isSubmitting = false;

  connectedCallback(): void {
    clearEl(this);
    const registerBtn = el('button', {
      className: 'kw-btn kw-btn--primary',
      attrs: { type: 'button' },
      children: [createIcon('Add', 'kw-icon--sm'), 'Register'],
    });
    registerBtn.addEventListener('click', () => {
      void this.handleRegister();
    });
    const noteAlert = createCallout('info', [
      el('span', {
        className: 'kw-caption',
        children: [
          el('strong', { text: 'Note:' }),
          " Passkeys use your device's built-in security (Touch ID, Face ID, Windows Hello, etc.). You'll be prompted to authenticate with your device when registering.",
        ],
      }),
    ]);
    this.append(
      el('div', {
        className: 'kw-stack',
        children: [
          this.alertSlot,
          this.listSlot,
          el('div', {
            children: [
              el('h6', { className: 'kw-subtitle2 kw-settings-subhead', text: 'Register a New Passkey' }),
              el('div', { className: 'kw-row', children: [registerBtn] }),
            ],
          }),
          noteAlert,
        ],
      }),
    );
    void this.loadCredentials();
  }

  private async loadCredentials(): Promise<void> {
    clearEl(this.listSlot);
    try {
      const response = await listWebAuthnCredentials();
      if (response.credentials.length === 0) {
        return;
      }
      this.listSlot.appendChild(
        el('h6', { className: 'kw-subtitle2 kw-settings-subhead', text: 'Registered Passkeys' }),
      );
      for (const cred of response.credentials) {
        this.listSlot.appendChild(this.renderCredentialRow(cred));
      }
    } catch (err: unknown) {
      setBanner(this.alertSlot, 'error', errorText(err, 'Failed to load passkeys'));
    }
  }

  private confirmDeleteCredential(cred: AuthWebAuthnCredential): void {
    const credentialId = cred.credentialId;
    if (!credentialId) return;
    const label = cred.friendlyCredentialName || credentialId;
    const cancelBtn = el('button', { className: 'kw-btn kw-btn--text', text: 'Cancel', attrs: { type: 'button' } });
    const confirmBtn = el('button', {
      className: 'kw-btn kw-btn--secondary',
      text: 'Delete',
      attrs: { type: 'button' },
    });
    const dialog = el('dialog', {
      className: 'kw-dialog',
      attrs: { role: 'dialog', 'aria-modal': 'true' },
      children: [
        el('div', {
          className: 'kw-dialog-title',
          children: [el('h2', { className: 'kw-h6', text: 'Delete Passkey?' })],
        }),
        el('div', {
          className: 'kw-dialog-content',
          children: [el('p', { className: 'kw-body1', text: `Delete passkey "${label}"? This cannot be undone.` })],
        }),
        el('div', { className: 'kw-dialog-actions', children: [cancelBtn, confirmBtn] }),
      ],
    });
    cancelBtn.addEventListener('click', () => {
      closeModalDialog(dialog);
      dialog.remove();
    });
    confirmBtn.addEventListener('click', () => {
      if (this.isSubmitting) return;
      closeModalDialog(dialog);
      dialog.remove();
      void this.handleDelete(credentialId);
    });
    this.appendChild(dialog);
    openModalDialog(dialog, true);
  }

  private renderCredentialRow(cred: AuthWebAuthnCredential): HTMLDivElement {
    const deleteBtn = el('button', {
      className: 'kw-btn kw-btn--outlined-danger kw-btn--sm',
      text: 'Delete',
      attrs: { type: 'button' },
    });
    deleteBtn.addEventListener('click', () => this.confirmDeleteCredential(cred));
    return el('div', {
      className: 'kw-paper--outlined kw-row kw-row--between',
      children: [
        el('span', { className: 'kw-body2', text: cred.friendlyCredentialName || cred.credentialId || 'Passkey' }),
        deleteBtn,
      ],
    });
  }

  private setBusy(busy: boolean): void {
    this.isSubmitting = busy;
    setButtonsDisabled(this, 'button', busy);
  }

  private async handleRegister(): Promise<void> {
    if (this.isSubmitting) return;
    this.setBusy(true);
    setBanner(this.alertSlot, 'error', null);
    try {
      await associateWebAuthnCredential();
      await this.enablePasskeyPreference();
      await this.loadCredentials();
    } catch (err: unknown) {
      setBanner(this.alertSlot, 'error', errorText(err, 'Failed to register passkey.'));
    } finally {
      this.setBusy(false);
    }
  }

  private async enablePasskeyPreference(): Promise<void> {
    try {
      await enablePasskeyMfa();
      setBanner(this.alertSlot, 'success', 'Passkey registered and enabled.');
      document.dispatchEvent(new CustomEvent('kw:mfa-updated'));
    } catch (err: unknown) {
      setBanner(this.alertSlot, 'error', passkeyMfaFailureMessage(err));
    }
  }

  private async handleDelete(credentialId: string): Promise<void> {
    if (this.isSubmitting) return;
    this.setBusy(true);
    setBanner(this.alertSlot, 'error', null);
    try {
      await deleteWebAuthnCredential({ credentialId });
      await this.loadCredentials();
      document.dispatchEvent(new CustomEvent('kw:mfa-updated'));
    } catch (err: unknown) {
      setBanner(this.alertSlot, 'error', errorText(err, 'Failed to delete passkey'));
    } finally {
      this.setBusy(false);
    }
  }
}

export class KwSecuritySettings extends HTMLElement {
  private mfaSlot: HTMLDivElement = el('div', { className: 'kw-stack kw-stack--sm' });
  private passwordAlert: HTMLDivElement = el('div');
  private isSubmittingPassword = false;
  private isDisablingMfa = false;
  private mfaStatusSeq = 0;
  private onMfaUpdated = (): void => {
    void this.loadMfaStatus();
  };

  connectedCallback(): void {
    clearEl(this);
    document.addEventListener('kw:mfa-updated', this.onMfaUpdated);
    this.append(
      el('div', {
        className: 'kw-stack kw-stack--lg',
        children: [this.buildPasswordSection(), this.buildMfaSection(), this.buildPasskeySection()],
      }),
    );
    void this.loadMfaStatus();
  }

  disconnectedCallback(): void {
    this.mfaStatusSeq += 1;
    document.removeEventListener('kw:mfa-updated', this.onMfaUpdated);
  }

  private buildPasswordSection(): HTMLElement {
    const oldPw = buildField('Current Password', {
      id: 'kw-old-pw',
      type: 'password',
      required: true,
      autocomplete: 'current-password',
    });
    const newPw = buildField(
      'New Password',
      { id: 'kw-sec-new-pw', type: 'password', required: true, autocomplete: 'new-password' },
      'At least 15 characters with uppercase, lowercase, numbers, and symbols',
    );
    const confirmPw = buildField('Confirm New Password', {
      id: 'kw-sec-confirm-pw',
      type: 'password',
      required: true,
      autocomplete: 'new-password',
    });
    const submitBtn = el('button', {
      className: 'kw-btn kw-btn--primary',
      text: 'Change Password',
      attrs: { type: 'submit' },
    });
    const form = el('form', {
      className: 'kw-stack',
      children: [oldPw.wrapper, newPw.wrapper, confirmPw.wrapper, el('div', { children: [submitBtn] })],
    });
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      void this.handlePasswordChange(oldPw.input.value, newPw.input.value, confirmPw.input.value, form);
    });
    return el('section', {
      className: 'kw-paper kw-settings-section',
      children: [
        el('div', {
          className: 'kw-settings-section-head',
          children: [
            el('span', { className: 'kw-settings-section-icon', children: [createIcon('VpnKey')] }),
            el('h6', { className: 'kw-h6', text: 'Change Password' }),
          ],
        }),
        el('p', {
          className: 'kw-body2 kw-settings-section-desc',
          text: 'Update your password to keep your account secure. Use a strong password with at least 15 characters.',
        }),
        this.passwordAlert,
        form,
      ],
    });
  }

  private checkOtherPasswordOp(otherBusy: boolean, alertSlot: HTMLElement): boolean {
    if (!otherBusy) return true;
    setBanner(alertSlot, 'error', 'Another password operation is already in progress. Please wait.');
    return false;
  }

  private validatePasswordInputs(newPassword: string, confirmPassword: string): boolean {
    if (!PASSWORD_REGEX.test(newPassword)) {
      setBanner(
        this.passwordAlert,
        'error',
        'Password must be at least 15 characters and include uppercase, lowercase, number, and symbol',
      );
      return false;
    }
    if (newPassword !== confirmPassword) {
      setBanner(this.passwordAlert, 'error', 'Passwords do not match');
      return false;
    }
    return true;
  }

  private async handlePasswordChange(
    oldPassword: string,
    newPassword: string,
    confirmPassword: string,
    form: HTMLFormElement,
  ): Promise<void> {
    if (this.isSubmittingPassword || !this.checkOtherPasswordOp(this.isDisablingMfa, this.passwordAlert)) return;
    if (!this.validatePasswordInputs(newPassword, confirmPassword)) return;
    this.isSubmittingPassword = true;
    setButtonsDisabled(form, 'button[type="submit"]', true);
    try {
      await updatePassword({ oldPassword, newPassword });
      setBanner(this.passwordAlert, 'success', 'Password updated successfully.');
    } catch (err: unknown) {
      setBanner(this.passwordAlert, 'error', errorText(err, 'Failed to change password'));
    } finally {
      this.isSubmittingPassword = false;
      setButtonsDisabled(form, 'button[type="submit"]', false);
    }
  }

  private buildMfaSection(): HTMLElement {
    return el('section', {
      className: 'kw-paper kw-settings-section',
      children: [
        el('div', {
          className: 'kw-settings-section-head',
          children: [
            el('span', { className: 'kw-settings-section-icon', children: [createIcon('Security')] }),
            el('h6', { className: 'kw-h6', text: 'Multi-Factor Authentication (MFA)' }),
          ],
        }),
        el('p', {
          className: 'kw-body2 kw-settings-section-desc',
          text: 'Add an extra layer of security to your account with TOTP multi-factor authentication. Both an authenticator app and passkeys are supported together.',
        }),
        this.mfaSlot,
      ],
    });
  }

  private async loadMfaStatus(): Promise<void> {
    const seq = ++this.mfaStatusSeq;
    let enabled = false;
    try {
      enabled = await getMfaEnabledFromCognito();
    } catch {
      enabled = false;
    }
    if (seq !== this.mfaStatusSeq || !this.isConnected) return;
    clearEl(this.mfaSlot);
    if (enabled) {
      this.mfaSlot.appendChild(
        createCallout('success', [
          el('p', { className: 'kw-body2 kw-font-semibold', text: 'MFA is currently enabled' }),
          el('span', {
            className: 'kw-caption',
            text: 'Your account is protected with multi-factor authentication',
          }),
        ]),
      );
    }
    this.mfaSlot.appendChild(el('div', { children: [this.buildMfaActionButton(enabled)] }));
  }

  private buildMfaActionButton(enabled: boolean): HTMLButtonElement {
    const actionBtn = el('button', {
      className: enabled ? 'kw-btn kw-btn--outlined-danger kw-settings-mfa-btn' : 'kw-btn kw-btn--primary',
      attrs: { type: 'button' },
      children: [createIcon(enabled ? 'Delete' : 'QrCode2', 'kw-icon--sm'), enabled ? 'Disable MFA' : 'Set Up MFA'],
    });
    actionBtn.addEventListener('click', () => {
      if (enabled) {
        void this.disableMfa();
        return;
      }
      this.openSetupDialog();
    });
    return actionBtn;
  }

  private async disableMfa(): Promise<void> {
    if (await checkIsFederatedSession()) {
      clearEl(this.mfaSlot);
      this.mfaSlot.appendChild(buildFederatedNotice());
      return;
    }
    this.openDisableMfaDialog();
  }

  private openDisableMfaDialog(): void {
    const pwField = buildField('Current Password', {
      id: 'kw-disable-mfa-pw',
      type: 'password',
      required: true,
      autocomplete: 'current-password',
    });
    const alertSlot = el('div');
    const cancelBtn = el('button', { className: 'kw-btn kw-btn--text', text: 'Cancel', attrs: { type: 'button' } });
    const confirmBtn = el('button', {
      className: 'kw-btn kw-btn--secondary',
      text: 'Disable',
      attrs: { type: 'submit', disabled: true },
    });
    pwField.input.addEventListener('input', () => {
      confirmBtn.disabled = pwField.input.value.length === 0;
    });
    const form = el('form', {
      className: 'kw-stack',
      children: [
        el('div', {
          className: 'kw-dialog-content kw-stack',
          children: [
            alertSlot,
            el('p', {
              className: 'kw-body1',
              text: 'Are you sure you want to disable multi-factor authentication? Enter your password to confirm:',
            }),
            pwField.wrapper,
          ],
        }),
        el('div', { className: 'kw-dialog-actions', children: [cancelBtn, confirmBtn] }),
      ],
    });
    const dialog = el('dialog', {
      className: 'kw-dialog',
      attrs: { role: 'dialog', 'aria-modal': 'true' },
      children: [
        el('div', { className: 'kw-dialog-title', children: [el('h2', { className: 'kw-h6', text: 'Disable MFA?' })] }),
        form,
      ],
    });
    cancelBtn.addEventListener('click', () => {
      closeModalDialog(dialog);
      dialog.remove();
    });
    form.addEventListener('submit', (evt) => {
      evt.preventDefault();
      void this.confirmDisableMfa(pwField.input.value, dialog, alertSlot, form);
    });
    this.appendChild(dialog);
    openModalDialog(dialog, true);
  }

  private async confirmDisableMfa(
    password: string,
    dialog: HTMLDialogElement,
    alertSlot: HTMLElement,
    form: HTMLFormElement,
  ): Promise<void> {
    if (this.isDisablingMfa || !this.checkOtherPasswordOp(this.isSubmittingPassword, alertSlot)) return;
    this.isDisablingMfa = true;
    setButtonsDisabled(form, 'button[type="submit"]', true);
    try {
      await updatePassword({ oldPassword: password, newPassword: password });
      await updateMFAPreference({ totp: 'DISABLED' });
      closeModalDialog(dialog);
      dialog.remove();
      await this.loadMfaStatus();
    } catch (err: unknown) {
      setBanner(alertSlot, 'error', errorText(err, 'Failed to disable MFA'));
    } finally {
      this.isDisablingMfa = false;
      const pwInput = form.querySelector<HTMLInputElement>('#kw-disable-mfa-pw');
      setButtonsDisabled(form, 'button[type="submit"]', !pwInput || pwInput.value.length === 0);
    }
  }

  private openSetupDialog(): void {
    let dialog = document.querySelector('kw-mfa-dialog') as KwMfaDialog | null;
    if (!dialog) {
      dialog = document.createElement('kw-mfa-dialog') as KwMfaDialog;
      document.body.appendChild(dialog);
    }
    dialog.open();
  }

  private buildPasskeySection(): HTMLElement {
    return el('section', {
      className: 'kw-paper kw-settings-section',
      children: [
        el('div', {
          className: 'kw-settings-section-head',
          children: [
            el('span', { className: 'kw-settings-section-icon', children: [createIcon('Fingerprint')] }),
            el('h6', { className: 'kw-h6', text: 'Passkeys (Passwordless Login)' }),
          ],
        }),
        el('p', {
          className: 'kw-body2 kw-settings-section-desc',
          text: 'Passkeys let you sign in securely without a password - using your fingerprint, face, or device PIN. Both an authenticator app and passkeys are supported together.',
        }),
        createCallout(
          'info',
          'Both an authenticator app and passkeys are supported together. You can register passkeys for fast, secure sign-in alongside your authenticator app.',
        ),
        document.createElement('kw-passkey-manager'),
      ],
    });
  }
}

export class KwChangeEmailDialog extends HTMLElement {
  private currentEmail = '';
  private pendingEmail = '';
  private alertSlot: HTMLDivElement = el('div');
  private isSubmitting = false;
  private opEpoch = 0;
  private parentDialog: HTMLDialogElement | null = null;
  private onDialogClose = (): void => {
    this.opEpoch += 1;
    this.isSubmitting = false;
    this.pendingEmail = '';
    this.renderEmailEntry();
  };
  private onDialogCancel = (evt: Event): void => {
    if (this.isSubmitting) evt.preventDefault();
  };

  connectedCallback(): void {
    this.currentEmail = this.getAttribute('data-current-email') ?? '';
    this.detachDialogListeners();
    const parent = this.closest('dialog');
    this.parentDialog = parent instanceof HTMLDialogElement ? parent : null;
    this.attachDialogListeners();
    this.renderEmailEntry();
  }

  disconnectedCallback(): void {
    this.opEpoch += 1;
    this.isSubmitting = false;
    this.detachDialogListeners();
  }

  private isActiveOp(epoch: number): boolean {
    return epoch === this.opEpoch && this.isConnected;
  }

  private beginSubmit(form: HTMLFormElement): number {
    this.isSubmitting = true;
    setButtonsDisabled(form, 'button', true);
    return ++this.opEpoch;
  }

  private endSubmit(epoch: number, form: HTMLFormElement): void {
    if (epoch !== this.opEpoch) return;
    this.isSubmitting = false;
    setButtonsDisabled(form, 'button', false);
  }

  private attachDialogListeners(): void {
    this.parentDialog?.addEventListener('close', this.onDialogClose);
    this.parentDialog?.addEventListener('cancel', this.onDialogCancel);
  }

  private detachDialogListeners(): void {
    this.parentDialog?.removeEventListener('close', this.onDialogClose);
    this.parentDialog?.removeEventListener('cancel', this.onDialogCancel);
    this.parentDialog = null;
  }

  private closeParent(): void {
    if (this.isSubmitting) return;
    const dialog = this.closest('dialog');
    if (dialog instanceof HTMLDialogElement) closeModalDialog(dialog);
  }

  private renderEmailEntry(): void {
    clearEl(this);
    this.alertSlot = el('div');
    const emailField = buildField(
      'New Email Address',
      { id: 'kw-new-email', type: 'email', required: true, autocomplete: 'email' },
      this.currentEmail ? `Current email: ${this.currentEmail}` : undefined,
    );
    const cancelBtn = el('button', { className: 'kw-btn kw-btn--text', text: 'Cancel', attrs: { type: 'button' } });
    const sendBtn = el('button', { className: 'kw-btn kw-btn--primary', text: 'Send Code', attrs: { type: 'submit' } });
    cancelBtn.addEventListener('click', () => this.closeParent());
    const form = el('form', {
      children: [
        el('div', {
          className: 'kw-dialog-content kw-stack',
          children: [
            this.alertSlot,
            el('p', {
              className: 'kw-body2 kw-text-muted',
              text: "Enter your new email address. You'll receive a verification code at the new address.",
            }),
            emailField.wrapper,
          ],
        }),
        el('div', { className: 'kw-dialog-actions', children: [cancelBtn, sendBtn] }),
      ],
    });
    form.addEventListener('submit', (evt) => {
      evt.preventDefault();
      void this.handleRequest(emailField.input.value.trim(), form);
    });
    this.append(
      el('h2', {
        className: 'kw-dialog-title',
        text: 'Change Email Address',
        attrs: { id: 'kw-change-email-dialog-title' },
      }),
      form,
    );
  }

  private validateNewEmail(newEmail: string): string | null {
    if (!newEmail || !newEmail.includes('@')) return 'Please enter a valid email address';
    if (newEmail.toLowerCase() === this.currentEmail.toLowerCase()) {
      return 'New email must be different from current email';
    }
    return null;
  }

  private handleOpError(epoch: number, err: unknown, fallback: string): void {
    if (this.isActiveOp(epoch)) setBanner(this.alertSlot, 'error', errorText(err, fallback));
  }

  private applyRequestOutput(newEmail: string, step: string): void {
    if (step === 'CONFIRM_ATTRIBUTE_WITH_CODE') {
      this.pendingEmail = newEmail;
      this.renderVerifyStep();
      return;
    }
    setBanner(this.alertSlot, 'error', `Unexpected response: ${step}`);
  }

  private async handleRequest(newEmail: string, form: HTMLFormElement): Promise<void> {
    if (this.isSubmitting) return;
    const validationError = this.validateNewEmail(newEmail);
    if (validationError) {
      setBanner(this.alertSlot, 'error', validationError);
      return;
    }
    const epoch = this.beginSubmit(form);
    try {
      const output = await updateUserAttribute({ userAttribute: { attributeKey: 'email', value: newEmail } });
      if (!this.isActiveOp(epoch)) return;
      this.applyRequestOutput(newEmail, output.nextStep.updateAttributeStep);
    } catch (err: unknown) {
      this.handleOpError(epoch, err, 'Failed to request email update');
    } finally {
      this.endSubmit(epoch, form);
    }
  }

  private renderVerifyStep(): void {
    clearEl(this);
    this.alertSlot = el('div');
    const codeField = buildField(
      'Verification Code',
      { id: 'kw-email-verify-code', type: 'text', required: true, maxlength: '6', autocomplete: 'one-time-code' },
      'Enter the 6-digit code from your email',
    );
    const cancelBtn = el('button', { className: 'kw-btn kw-btn--text', text: 'Cancel', attrs: { type: 'button' } });
    const verifyBtn = el('button', {
      className: 'kw-btn kw-btn--primary',
      text: 'Verify & Update',
      attrs: { type: 'submit' },
    });
    cancelBtn.addEventListener('click', () => {
      if (this.isSubmitting) return;
      this.renderEmailEntry();
      this.closeParent();
    });
    const form = el('form', {
      children: [
        el('div', {
          className: 'kw-dialog-content kw-stack',
          children: [
            this.alertSlot,
            el('p', {
              className: 'kw-body2 kw-text-muted',
              text: `A verification code has been sent to ${this.pendingEmail}. Please enter the code below.`,
            }),
            codeField.wrapper,
          ],
        }),
        el('div', { className: 'kw-dialog-actions', children: [cancelBtn, verifyBtn] }),
      ],
    });
    form.addEventListener('submit', (evt) => {
      evt.preventDefault();
      void this.handleConfirm(codeField.input.value.trim(), form);
    });
    this.append(
      el('h2', {
        className: 'kw-dialog-title',
        text: 'Verify New Email',
        attrs: { id: 'kw-change-email-dialog-title' },
      }),
      form,
    );
  }

  private async handleConfirm(code: string, form: HTMLFormElement): Promise<void> {
    if (this.isSubmitting) return;
    if (!/^\d{6}$/.test(code)) {
      setBanner(this.alertSlot, 'error', 'Please enter the 6-digit verification code');
      return;
    }
    const epoch = this.beginSubmit(form);
    try {
      await confirmUserAttribute({ userAttributeKey: 'email', confirmationCode: code });
      if (!this.isActiveOp(epoch)) return;
      this.isSubmitting = false;
      this.closeParent();
      await handleSignOutAndRedirect();
      showToast('Email verified! Please sign back in with your new email address.', 'success');
    } catch (err: unknown) {
      this.handleOpError(epoch, err, 'Invalid verification code');
    } finally {
      this.endSubmit(epoch, form);
    }
  }
}

const AUTH_CUSTOM_ELEMENTS: readonly [string, CustomElementConstructor][] = [
  ['kw-auth-form', KwAuthForm],
  ['kw-mfa-dialog', KwMfaDialog],
  ['kw-passkey-manager', KwPasskeyManager],
  ['kw-security-settings', KwSecuritySettings],
  ['kw-change-email-dialog', KwChangeEmailDialog],
];

export function registerAuthIslands(): void {
  for (const [name, ctor] of AUTH_CUSTOM_ELEMENTS) {
    if (!customElements.get(name)) {
      customElements.define(name, ctor);
    }
  }
}
