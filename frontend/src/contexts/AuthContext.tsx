import React, { createContext, useContext, useEffect, useState, useCallback, useMemo, useRef } from 'react';
import { fetchAuthSession, signInWithRedirect, signIn, signOut, getCurrentUser } from 'aws-amplify/auth';
import { Hub } from 'aws-amplify/utils';
import { apolloClient } from '../lib/apollo';
import { getCognitoDomain } from '../lib/cognitoDomain';
import { GET_MY_ACCOUNT } from '../lib/graphql';
import { getSafeRedirect } from '../lib/redirect';
import type { Account, AuthContextValue } from '../types/auth';
import type { AuthSession } from 'aws-amplify/auth';

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

interface AuthProviderProps {
  children: React.ReactNode;
}

const hasValidSession = (session: AuthSession): boolean => {
  return session.tokens?.idToken !== undefined;
};

const getAdminStatusFromSession = (session: AuthSession): boolean => {
  const groups = (session.tokens?.idToken?.payload['cognito:groups'] as string[]) || [];
  return groups.includes('ADMIN');
};

const mergeAccountWithAdminStatus = (accountData: Account, isAdmin: boolean): Account => ({
  ...accountData,
  isAdmin,
});

const handleOAuthRedirect = () => {
  const savedRedirect = sessionStorage.getItem('oauth_redirect');
  sessionStorage.removeItem('oauth_redirect');
  const safeRedirect = getSafeRedirect(savedRedirect, '/home');
  window.location.href = safeRedirect;
};

interface AuthEventHandlers {
  onSignedOut: () => void;
  onTokenRefreshFailure: () => void;
}

const handleSignInWithRedirect = (checkAuthSession: () => Promise<void>) => {
  checkAuthSession()
    .then(handleOAuthRedirect)
    .catch(() => {});
};

const handleSignInFailure = (setLoading: (loading: boolean) => void) => {
  setLoading(false);
};

const handleTokenRefresh = (checkAuthSession: () => Promise<void>) => {
  void checkAuthSession();
};

const handleSignedIn = (checkAuthSession: () => Promise<void>) => {
  void checkAuthSession();
};

const handleTokenRefreshFailure = (handlers: AuthEventHandlers) => {
  handlers.onTokenRefreshFailure();
};

const createAuthEventHandler = (
  checkAuthSession: () => Promise<void>,
  setLoading: (loading: boolean) => void,
  handlers: AuthEventHandlers,
) => {
  const eventHandlers: Record<string, () => void> = {
    signedIn: () => handleSignedIn(checkAuthSession),
    signInWithRedirect: () => handleSignInWithRedirect(checkAuthSession),
    signInWithRedirect_failure: () => handleSignInFailure(setLoading),
    signedOut: () => handlers.onSignedOut(),
    tokenRefresh: () => handleTokenRefresh(checkAuthSession),
    tokenRefresh_failure: () => handleTokenRefreshFailure(handlers),
  };

  return (eventName: string) => {
    const handler = eventHandlers[eventName];
    if (handler) handler();
  };
};

export const AuthProvider: React.FC<AuthProviderProps> = ({ children }) => {
  const [account, setAccount] = useState<Account | null>(null);
  const [loading, setLoading] = useState(true);
  const [hasValidTokens, setHasValidTokens] = useState(false);

  const fetchAccountData = useCallback(async (): Promise<Account | null> => {
    try {
      const { data, error } = await apolloClient.query<{ getMyAccount: Account }>({
        query: GET_MY_ACCOUNT,
        fetchPolicy: 'network-only',
      });
      if (error) throw error;
      return data?.getMyAccount ?? null;
    } catch {
      return null;
    }
  }, []);

  const runCheckAuthSession = useCallback(async () => {
    try {
      const session = await fetchAuthSession();

      if (!hasValidSession(session)) {
        setHasValidTokens(false);
        setAccount(null);
        return;
      }

      setHasValidTokens(true);
      await getCurrentUser();
      const accountData = await fetchAccountData();

      if (accountData) {
        const isAdminFromToken = getAdminStatusFromSession(session);
        setAccount(mergeAccountWithAdminStatus(accountData, isAdminFromToken));
      } else {
        setAccount(null);
      }
    } catch {
      setHasValidTokens(false);
      setAccount(null);
    } finally {
      setLoading(false);
    }
  }, [fetchAccountData]);

  const inflightCheckRef = useRef<Promise<void> | null>(null);
  const checkAuthSession = useCallback(() => {
    if (inflightCheckRef.current) {
      return inflightCheckRef.current;
    }
    const promise = runCheckAuthSession().finally(() => {
      inflightCheckRef.current = null;
    });
    inflightCheckRef.current = promise;
    return promise;
  }, [runCheckAuthSession]);

  useEffect(() => {
    checkAuthSession().catch(() => {
      setHasValidTokens(false);
      setLoading(false);
    });

    const handleEvent = createAuthEventHandler(checkAuthSession, setLoading, {
      onSignedOut: () => {
        setAccount(null);
        setHasValidTokens(false);
        setLoading(false);
        void apolloClient.clearStore().catch(() => {});
      },
      onTokenRefreshFailure: () => {
        setAccount(null);
        setHasValidTokens(false);
        void apolloClient.clearStore().catch(() => {});
      },
    });

    const unsubscribe = Hub.listen('auth', ({ payload }) => {
      handleEvent(payload.event);
    });

    return unsubscribe;
  }, [checkAuthSession]);

  const login = useCallback(async () => {
    await signInWithRedirect();
  }, []);

  const loginWithPassword = useCallback(
    async (email: string, password: string) => {
      const result = await signIn({ username: email, password });

      if (result.isSignedIn) {
        await checkAuthSession();
      }
      return result;
    },
    [checkAuthSession],
  );

  const logout = useCallback(async () => {
    try {
      setAccount(null);
      setHasValidTokens(false);
      await signOut({ global: true });
    } catch {
      setAccount(null);
      const domain = getCognitoDomain();
      const clientId = import.meta.env.VITE_COGNITO_USER_POOL_CLIENT_ID;
      const rawLogoutUri =
        import.meta.env.VITE_OAUTH_REDIRECT_SIGNOUT || (typeof window !== 'undefined' ? window.location.origin : '');
      const logoutUri = encodeURIComponent(rawLogoutUri);
      window.location.href = `https://${domain}/logout?client_id=${clientId}&logout_uri=${logoutUri}`;
    } finally {
      await apolloClient.clearStore().catch(() => {});
    }
  }, []);

  const refreshSession = useCallback(async () => {
    await checkAuthSession();
  }, [checkAuthSession]);

  const value: AuthContextValue = useMemo(
    () => ({
      account,
      loading,
      isAuthenticated: hasValidTokens,
      isAdmin: account?.isAdmin ?? false,
      login,
      loginWithPassword,
      logout,
      refreshSession,
    }),
    [account, loading, hasValidTokens, login, loginWithPassword, logout, refreshSession],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

// eslint-disable-next-line react-refresh/only-export-components
export const useAuth = (): AuthContextValue => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return context;
};
