import { fetchAuthSession, fetchMFAPreference } from 'aws-amplify/auth';

export const PASSKEY_MFA_ENABLE_FAILED_MESSAGE =
  'Passkey was registered, but passkey sign-in could not be enabled. Sign in with your other methods; contact support if passkey sign-in does not work.';

const MAX_COGNITO_MESSAGE_LENGTH = 200;

const MFA_SETTING_FIELDS: Record<'SMS' | 'TOTP' | 'EMAIL', string> = {
  TOTP: 'SoftwareTokenMfaSettings',
  EMAIL: 'EmailMfaSettings',
  SMS: 'SmsMfaSettings',
};

export function passkeyMfaFailureMessage(error: unknown): string {
  const detail = error instanceof Error ? error.message : typeof error === 'string' ? error : '';
  const trimmed =
    detail.length > MAX_COGNITO_MESSAGE_LENGTH ? `${detail.slice(0, MAX_COGNITO_MESSAGE_LENGTH - 1)}…` : detail;
  return trimmed ? `${PASSKEY_MFA_ENABLE_FAILED_MESSAGE} ${trimmed}` : PASSKEY_MFA_ENABLE_FAILED_MESSAGE;
}

export function getCognitoIdpEndpoint(): string {
  const userPoolId = import.meta.env.VITE_COGNITO_USER_POOL_ID;
  if (!userPoolId || !userPoolId.includes('_')) {
    throw new Error('Cognito user pool id is not configured');
  }
  const region = userPoolId.split('_')[0];
  return `https://cognito-idp.${region}.amazonaws.com/`;
}

// Cognito rejects WebAuthn-only SetUserMFAPreference calls; re-send enabled methods with Enabled: true.
function buildMfaPreferenceBody(
  accessToken: string,
  enabled: ('SMS' | 'TOTP' | 'EMAIL')[] | undefined,
): Record<string, unknown> {
  const body: Record<string, unknown> = { AccessToken: accessToken };
  for (const mfaType of enabled ?? []) {
    body[MFA_SETTING_FIELDS[mfaType]] = { Enabled: true };
  }
  body.WebAuthnMfaSettings = { Enabled: true };
  return body;
}

export async function enablePasskeyMfa(): Promise<void> {
  const { tokens } = await fetchAuthSession();
  const accessToken = tokens?.accessToken;
  if (!accessToken) {
    throw new Error('No signed-in access token; cannot enable passkey MFA');
  }
  const { enabled } = await fetchMFAPreference();
  const body = buildMfaPreferenceBody(accessToken.toString(), enabled);
  // aws-amplify 6.x updateMFAPreference omits WebAuthnMfaSettings, so call SetUserMFAPreference via fetch.
  const response = await fetch(getCognitoIdpEndpoint(), {
    method: 'POST',
    headers: {
      'content-type': 'application/x-amz-json-1.1',
      'x-amz-target': 'AWSCognitoIdentityProviderService.SetUserMFAPreference',
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw new Error(await extractCognitoErrorMessage(response));
  }
}

export async function extractCognitoErrorMessage(response: Response): Promise<string> {
  const fallback = `Cognito error (HTTP ${response.status})`;
  try {
    const body = (await response.json()) as { message?: string };
    return body.message ?? fallback;
  } catch {
    return fallback;
  }
}
