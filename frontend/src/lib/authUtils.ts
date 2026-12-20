import { fetchAuthSession, signOut, type AuthSession } from 'aws-amplify/auth';

const isValidIdentityItem = (item: unknown): boolean => {
  if (typeof item !== 'object' || item === null) return false;
  const providerName = (item as { providerName?: unknown }).providerName;
  return typeof providerName === 'string' && providerName.trim().length > 0;
};

const parseIdentitiesJson = (raw: string): unknown => {
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
};

const normalizeIdentities = (raw: unknown): unknown => {
  if (typeof raw === 'string') {
    return parseIdentitiesJson(raw);
  }
  return raw;
};

export function isFederatedIdentitiesClaim(identities: unknown): boolean {
  if (!identities) return false;
  const normalized = normalizeIdentities(identities);
  if (!Array.isArray(normalized) || normalized.length === 0) return false;
  return normalized.some(isValidIdentityItem);
}

export function isFederatedTokenPayload(payload: unknown): boolean {
  if (typeof payload !== 'object' || payload === null) return false;
  const identities = (payload as { identities?: unknown }).identities;
  return isFederatedIdentitiesClaim(identities);
}

export function isFederatedSession(session: unknown): boolean {
  if (typeof session !== 'object' || session === null) return false;
  const s = session as AuthSession;
  const payload = s.tokens?.idToken?.payload;
  return isFederatedTokenPayload(payload);
}

export async function checkIsFederatedSession(): Promise<boolean> {
  try {
    const session = await fetchAuthSession();
    return isFederatedSession(session);
  } catch {
    return false;
  }
}

export async function attemptSignOut(): Promise<void> {
  try {
    await signOut({ global: true });
  } catch {
    try {
      await signOut();
    } catch {
      // intentionally ignored
    }
  }
}

export async function handleSignOutAndRedirect(): Promise<void> {
  await attemptSignOut();
  if (typeof window !== 'undefined') {
    window.location.href = '/login';
  }
}

export const PASSWORD_REGEX = /^(?=.*[A-Z])(?=.*[a-z])(?=.*\d)(?=.*[^A-Za-z0-9]).{15,}$/;
