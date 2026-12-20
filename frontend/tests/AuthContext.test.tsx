
import React, { useState } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, renderHook } from '@testing-library/react';
import { act } from '@testing-library/react';
import { AuthProvider, useAuth } from '../src/contexts/AuthContext';
import * as amplifyAuth from 'aws-amplify/auth';
import * as amplifyUtils from 'aws-amplify/utils';
import { apolloClient } from '../src/lib/apollo';

vi.mock('../src/lib/apollo', () => ({
  apolloClient: {
    query: vi.fn().mockResolvedValue({
      data: {
        getMyAccount: {
          accountId: 'user-123',
          email: 'test@example.com',
          givenName: 'Test',
          familyName: 'User',
          isAdmin: false,
          createdAt: '2024-01-01T00:00:00Z',
          updatedAt: '2024-01-01T00:00:00Z',
        },
      },
    }),
    clearStore: vi.fn().mockResolvedValue(undefined),
  },
}));

vi.mock('aws-amplify/auth', () => ({
  fetchAuthSession: vi.fn(),
  signInWithRedirect: vi.fn(),
  signIn: vi.fn(),
  signOut: vi.fn(),
  getCurrentUser: vi.fn(),
}));

vi.mock('aws-amplify/utils', () => ({
  Hub: {
    listen: vi.fn(() => vi.fn()),
  },
}));

const createMockSession = (hasTokens: boolean = true, groups: string[] = []) => ({
  tokens: hasTokens
    ? {
        idToken: {
          toString: () => 'mock-token',
          payload: {
            'cognito:groups': groups,
          },
        },
      }
    : undefined,
});

const mockUser = {
  userId: 'user-123',
  username: 'testuser',
};

const mockWindowLocationHref = () => {
  const locationHrefSpy = vi.fn();
  const mockLocation = {
    ...window.location,
  };

  Object.defineProperty(mockLocation, 'href', {
    get: () => '',
    set: (value: string) => locationHrefSpy(value),
  });

  const locationSpy = vi.spyOn(window as any, 'location', 'get').mockReturnValue(mockLocation);

  return {
    locationHrefSpy,
    restore: () => locationSpy.mockRestore(),
  };
};

const TestComponent = () => {
  const { account, loading, isAuthenticated, isAdmin, login, logout, refreshSession } = useAuth();

  return (
    <div>
      <div data-testid="loading">{loading.toString()}</div>
      <div data-testid="isAuthenticated">{isAuthenticated.toString()}</div>
      <div data-testid="isAdmin">{isAdmin.toString()}</div>
      {account && (
        <>
          <div data-testid="accountId">{account.accountId}</div>
          <div data-testid="email">{account.email}</div>
        </>
      )}
      <button onClick={() => { void login(); }}>Login</button>
      <button onClick={() => { void logout(); }}>Logout</button>
      <button onClick={() => { void refreshSession(); }}>Refresh</button>
    </div>
  );
};

describe('AuthContext', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('throws error when useAuth is used outside AuthProvider', () => {
    const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    expect(() => {
      render(<TestComponent />);
    }).toThrow('useAuth must be used within AuthProvider');

    consoleErrorSpy.mockRestore();
  });

  it('initializes with loading state', () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: undefined } as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    expect(screen.getByTestId('loading')).toHaveTextContent('true');
  });

  it('sets account when user is authenticated', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
    vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('loading')).toHaveTextContent('false');
    });

    expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
    expect(screen.getByTestId('accountId')).toHaveTextContent('user-123');
    expect(screen.getByTestId('email')).toHaveTextContent('test@example.com');
  });

  it('sets account to null when no valid session exists', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: undefined } as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('loading')).toHaveTextContent('false');
    });

    expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('false');
    expect(screen.queryByTestId('accountId')).not.toBeInTheDocument();
  });

  it('handles auth session check failure', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockRejectedValue(new Error('Auth error'));

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('loading')).toHaveTextContent('false');
    });

    expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('false');
  });

  it('calls signInWithRedirect on login', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: undefined } as any);
    vi.mocked(amplifyAuth.signInWithRedirect).mockResolvedValue(undefined);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('loading')).toHaveTextContent('false');
    });

    const loginButton = screen.getByText('Login');
    loginButton.click();

    await waitFor(() => {
      expect(amplifyAuth.signInWithRedirect).toHaveBeenCalled();
    });
  });

  it('catches errors during login', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: undefined } as any);
    vi.mocked(amplifyAuth.signInWithRedirect).mockRejectedValue(new Error('Login failed'));

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthProvider,
    });

    await waitFor(() => {
      expect(result.current).toBeDefined();
    });

    let caughtError: Error | undefined;
    try {
      await act(async () => {
        await result.current.login();
      });
    } catch (error) {
      caughtError = error as Error;
    }

    expect(caughtError).toBeInstanceOf(Error);
  });

  it('calls signOut on logout and clears account', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
    vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);
    vi.mocked(amplifyAuth.signOut).mockResolvedValue(undefined);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
    });

    const logoutButton = screen.getByText('Logout');
    logoutButton.click();

    await waitFor(() => {
      expect(amplifyAuth.signOut).toHaveBeenCalled();
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('false');
      expect(apolloClient.clearStore).toHaveBeenCalled();
    });
  });

  it('handles logout failure with fallback redirect', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
    vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);
    vi.mocked(amplifyAuth.signOut).mockRejectedValue(new Error('Logout failed'));

    const { locationHrefSpy, restore } = mockWindowLocationHref();

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
    });

    const logoutButton = screen.getByText('Logout');

    logoutButton.click();

    await waitFor(() => {
      expect(locationHrefSpy).toHaveBeenCalled();
      expect(apolloClient.clearStore).toHaveBeenCalled();
    });
    const redirectUrl = locationHrefSpy.mock.calls[0][0];
    expect(redirectUrl).toContain('/logout?client_id=');
    expect(redirectUrl).toContain('&logout_uri=');

    restore();
  });

  it('listens for Hub auth events on mount', () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: undefined } as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    expect(amplifyUtils.Hub.listen).toHaveBeenCalledWith('auth', expect.any(Function));
  });

  it('handles signInWithRedirect Hub event', async () => {
    let hubCallback: any;
    vi.mocked(amplifyUtils.Hub.listen).mockImplementation((_channel, callback) => {
      hubCallback = callback;
      return vi.fn();
    });

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
    vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    hubCallback({ payload: { event: 'signInWithRedirect' } });

    await waitFor(() => {
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
    });
  });

  it('handles signedOut Hub event', async () => {
    let hubCallback: any;
    vi.mocked(amplifyUtils.Hub.listen).mockImplementation((_channel, callback) => {
      hubCallback = callback;
      return vi.fn();
    });

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
    vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
    });

    hubCallback({ payload: { event: 'signedOut' } });

    await waitFor(() => {
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('false');
      expect(screen.getByTestId('loading')).toHaveTextContent('false');
      expect(apolloClient.clearStore).toHaveBeenCalled();
    });
  });

  it('handles tokenRefresh Hub event', async () => {
    let hubCallback: any;
    vi.mocked(amplifyUtils.Hub.listen).mockImplementation((_channel, callback) => {
      hubCallback = callback;
      return vi.fn();
    });

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
    vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
    });

    vi.mocked(amplifyAuth.fetchAuthSession).mockClear();

    hubCallback({ payload: { event: 'tokenRefresh' } });

    await waitFor(() => {
      expect(amplifyAuth.fetchAuthSession).toHaveBeenCalled();
    });
  });

  it('handles signInWithRedirect_failure Hub event', async () => {
    let hubCallback: any;
    vi.mocked(amplifyUtils.Hub.listen).mockImplementation((_channel, callback) => {
      hubCallback = callback;
      return vi.fn();
    });

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: undefined } as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    act(() => {
      hubCallback({ payload: { event: 'signInWithRedirect_failure', data: { error: 'Auth failed' } } });
    });

    await waitFor(() => {
      expect(screen.getByTestId('loading')).toHaveTextContent('false');
    });
  });

  it('handles tokenRefresh_failure Hub event', async () => {
    let hubCallback: any;
    vi.mocked(amplifyUtils.Hub.listen).mockImplementation((_channel, callback) => {
      hubCallback = callback;
      return vi.fn();
    });

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
    vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
    });

    act(() => {
      hubCallback({ payload: { event: 'tokenRefresh_failure', data: { error: 'Token refresh failed' } } });
    });

    await waitFor(() => {
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('false');
      expect(apolloClient.clearStore).toHaveBeenCalled();
    });
  });

  it('unsubscribes from Hub events on unmount', () => {
    const unsubscribeMock = vi.fn();
    vi.mocked(amplifyUtils.Hub.listen).mockReturnValue(unsubscribeMock);
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: undefined } as any);

    const { unmount } = render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    unmount();

    expect(unsubscribeMock).toHaveBeenCalled();
  });

  it('exposes isAdmin flag from account', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
    vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('loading')).toHaveTextContent('false');
    });

    expect(screen.getByTestId('isAdmin')).toHaveTextContent('false');
  });

  it('handles token without cognito:groups claim', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({
      tokens: {
        idToken: {
          toString: () => 'mock-token',
          payload: {},
        },
      },
    } as any);
    vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('loading')).toHaveTextContent('false');
    });

    expect(screen.getByTestId('isAdmin')).toHaveTextContent('false');
  });

  it('handles unknown Hub auth events gracefully', async () => {
    let hubCallback: any;
    vi.mocked(amplifyUtils.Hub.listen).mockImplementation((_channel, callback) => {
      hubCallback = callback;
      return vi.fn();
    });

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
    vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

    render(
      <AuthProvider>
        <TestComponent />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
    });

    hubCallback({ payload: { event: 'unknownEvent' } });

    await waitFor(() => {
      expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
    });
  });

  describe('loginWithPassword', () => {
    it('successfully logs in and refreshes session when isSignedIn is true', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);
      vi.mocked(amplifyAuth.signIn).mockResolvedValue({ isSignedIn: true } as any);

      const { result } = renderHook(() => useAuth(), {
        wrapper: AuthProvider,
      });

      await waitFor(() => {
        expect(result.current.loading).toBe(false);
      });

      let loginResult: any;
      await act(async () => {
        loginResult = await result.current.loginWithPassword('test@example.com', 'password123');
      });

      expect(amplifyAuth.signIn).toHaveBeenCalledWith({ username: 'test@example.com', password: 'password123' });
      expect(loginResult.isSignedIn).toBe(true);
    });

    it('returns result with nextStep when MFA is required', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: undefined } as any);
      vi.mocked(amplifyAuth.signIn).mockResolvedValue({
        isSignedIn: false,
        nextStep: { signInStep: 'CONFIRM_SIGN_IN_WITH_TOTP_CODE' },
      } as any);

      const { result } = renderHook(() => useAuth(), {
        wrapper: AuthProvider,
      });

      await waitFor(() => {
        expect(result.current.loading).toBe(false);
      });

      let loginResult: any;
      await act(async () => {
        loginResult = await result.current.loginWithPassword('test@example.com', 'password123');
      });

      expect(loginResult.isSignedIn).toBe(false);
      expect(loginResult.nextStep.signInStep).toBe('CONFIRM_SIGN_IN_WITH_TOTP_CODE');
    });

    it('returns result without isSignedIn or nextStep', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: undefined } as any);
      vi.mocked(amplifyAuth.signIn).mockResolvedValue({
        isSignedIn: false,
        nextStep: undefined,
      } as any);

      const { result } = renderHook(() => useAuth(), {
        wrapper: AuthProvider,
      });

      await waitFor(() => {
        expect(result.current.loading).toBe(false);
      });

      let loginResult: any;
      await act(async () => {
        loginResult = await result.current.loginWithPassword('test@example.com', 'password123');
      });

      expect(loginResult.isSignedIn).toBe(false);
    });

    it('throws error on login failure', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: undefined } as any);
      vi.mocked(amplifyAuth.signIn).mockRejectedValue(new Error('Invalid credentials'));

      const { result } = renderHook(() => useAuth(), {
        wrapper: AuthProvider,
      });

      await waitFor(() => {
        expect(result.current.loading).toBe(false);
      });

      let caughtError: Error | undefined;
      await act(async () => {
        try {
          await result.current.loginWithPassword('test@example.com', 'wrongpassword');
        } catch (error) {
          caughtError = error as Error;
        }
      });

      expect(caughtError).toBeInstanceOf(Error);
      expect(caughtError?.message).toBe('Invalid credentials');
    });
  });

  describe('OAuth redirect handling', () => {
    it('redirects to saved URL on OAuth completion', async () => {
      sessionStorage.setItem('oauth_redirect', '/campaigns/123');

      const { locationHrefSpy, restore } = mockWindowLocationHref();

      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

      const hubListen = vi.mocked(amplifyUtils.Hub.listen);
      let capturedListener: any;
      hubListen.mockImplementation((_channel, listener) => {
        capturedListener = listener;
        return vi.fn();
      });

      render(
        <AuthProvider>
          <TestComponent />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('loading')).toHaveTextContent('false');
      });

      if (capturedListener) {
        await act(async () => {
          capturedListener({ payload: { event: 'signInWithRedirect' } });
        });
      }

      await waitFor(() => {
        expect(locationHrefSpy).toHaveBeenCalledWith('/campaigns/123');
      });

      expect(sessionStorage.getItem('oauth_redirect')).toBeNull();

      restore();
    });

    it('redirects to /home when no OAuth redirect is saved', async () => {
      sessionStorage.removeItem('oauth_redirect');

      const { locationHrefSpy, restore } = mockWindowLocationHref();

      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

      const hubListen = vi.mocked(amplifyUtils.Hub.listen);
      let capturedListener: any;
      hubListen.mockImplementation((_channel, listener) => {
        capturedListener = listener;
        return vi.fn();
      });

      render(
        <AuthProvider>
          <TestComponent />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('loading')).toHaveTextContent('false');
      });

      if (capturedListener) {
        await act(async () => {
          capturedListener({ payload: { event: 'signInWithRedirect' } });
        });
      }

      await waitFor(() => {
        expect(locationHrefSpy).toHaveBeenCalledWith('/home');
      });

      expect(sessionStorage.getItem('oauth_redirect')).toBeNull();

      restore();
    });
  });

  describe('refreshSession', () => {
    it('calls checkAuthSession to refresh account data', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

      render(
        <AuthProvider>
          <TestComponent />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('loading')).toHaveTextContent('false');
      });

      vi.mocked(amplifyAuth.fetchAuthSession).mockClear();

      const refreshButton = screen.getByText('Refresh');
      refreshButton.click();

      await waitFor(() => {
        expect(amplifyAuth.fetchAuthSession).toHaveBeenCalled();
      });
    });
  });

  describe('provider value memoization (#341)', () => {
    it('keeps context value reference-stable across unrelated provider re-renders', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

      const capturedValues: unknown[] = [];

      const Probe = React.memo(() => {
        const value = useAuth();
        capturedValues.push(value);
        return <div data-testid="probe">{value.loading.toString()}</div>;
      });

      const Wrapper = () => {
        const [tick, setTick] = useState(0);
        return (
          <div>
            <button data-testid="bump" onClick={() => setTick((t) => t + 1)}>
              {tick}
            </button>
            <AuthProvider>
              <Probe />
            </AuthProvider>
          </div>
        );
      };

      render(<Wrapper />);

      await waitFor(() => {
        expect(capturedValues.length).toBeGreaterThan(0);
      });

      await waitFor(() => {
        expect(screen.getByTestId('probe')).toHaveTextContent('false');
      });
      const settledCount = capturedValues.length;
      const settledValue = capturedValues[capturedValues.length - 1];

      for (let i = 0; i < 3; i++) {
        act(() => {
          screen.getByTestId('bump').click();
        });
      }

      expect(capturedValues.length).toBe(settledCount);
      expect(capturedValues[capturedValues.length - 1]).toBe(settledValue);
    });
  });

  describe('fetchAccountData error handling', () => {
    it('returns null when account fetch fails', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

      const { apolloClient } = await import('../src/lib/apollo');
      vi.mocked(apolloClient.query).mockRejectedValueOnce(new Error('Network error'));

      render(
        <AuthProvider>
          <TestComponent />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('loading')).toHaveTextContent('false');
      });

      expect(screen.queryByTestId('accountId')).not.toBeInTheDocument();
    });

    it('returns null when getMyAccount is null', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

      const { apolloClient } = await import('../src/lib/apollo');
      vi.mocked(apolloClient.query).mockResolvedValueOnce({ data: { getMyAccount: null } } as any);

      render(
        <AuthProvider>
          <TestComponent />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('loading')).toHaveTextContent('false');
      });

      expect(screen.queryByTestId('accountId')).not.toBeInTheDocument();
    });
  });

  describe('KW-ISSUE-708: Apollo cache cleared on logout and session expiration', () => {
    it('clears Apollo store when logout succeeds', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);
      vi.mocked(amplifyAuth.signOut).mockResolvedValue(undefined);

      const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true);
      });

      vi.mocked(apolloClient.clearStore).mockClear();

      await act(async () => {
        await result.current.logout();
      });

      expect(apolloClient.clearStore).toHaveBeenCalledTimes(1);
    });

    it('clears Apollo store when logout throws (fallback redirect path)', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);
      vi.mocked(amplifyAuth.signOut).mockRejectedValue(new Error('Sign out error'));
      const { restore } = mockWindowLocationHref();

      const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true);
      });

      vi.mocked(apolloClient.clearStore).mockClear();

      await act(async () => {
        await result.current.logout();
      });

      expect(apolloClient.clearStore).toHaveBeenCalledTimes(1);
      restore();
    });

    it('swallows errors when apolloClient.clearStore rejects during logout', async () => {
      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);
      vi.mocked(amplifyAuth.signOut).mockResolvedValue(undefined);
      vi.mocked(apolloClient.clearStore).mockRejectedValueOnce(new Error('Cache clear error'));

      const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true);
      });

      await expect(
        act(async () => {
          await result.current.logout();
        }),
      ).resolves.not.toThrow();

      expect(apolloClient.clearStore).toHaveBeenCalledTimes(1);
    });

    it('clears Apollo store when signedOut Hub event occurs', async () => {
      let hubCallback: any;
      vi.mocked(amplifyUtils.Hub.listen).mockImplementation((_channel, callback) => {
        hubCallback = callback;
        return vi.fn();
      });

      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

      render(
        <AuthProvider>
          <TestComponent />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
      });

      vi.mocked(apolloClient.clearStore).mockClear();

      act(() => {
        hubCallback({ payload: { event: 'signedOut' } });
      });

      await waitFor(() => {
        expect(apolloClient.clearStore).toHaveBeenCalledTimes(1);
      });
    });

    it('swallows errors when apolloClient.clearStore rejects on signedOut Hub event', async () => {
      let hubCallback: any;
      vi.mocked(amplifyUtils.Hub.listen).mockImplementation((_channel, callback) => {
        hubCallback = callback;
        return vi.fn();
      });

      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);
      vi.mocked(apolloClient.clearStore).mockRejectedValueOnce(new Error('Cache clear failure'));

      render(
        <AuthProvider>
          <TestComponent />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
      });

      vi.mocked(apolloClient.clearStore).mockClear();
      vi.mocked(apolloClient.clearStore).mockRejectedValueOnce(new Error('Cache clear failure'));

      act(() => {
        hubCallback({ payload: { event: 'signedOut' } });
      });

      await waitFor(() => {
        expect(apolloClient.clearStore).toHaveBeenCalledTimes(1);
        expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('false');
      });
    });

    it('clears Apollo store on tokenRefresh_failure Hub event', async () => {
      let hubCallback: any;
      vi.mocked(amplifyUtils.Hub.listen).mockImplementation((_channel, callback) => {
        hubCallback = callback;
        return vi.fn();
      });

      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

      render(
        <AuthProvider>
          <TestComponent />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
      });

      vi.mocked(apolloClient.clearStore).mockClear();

      act(() => {
        hubCallback({ payload: { event: 'tokenRefresh_failure', data: { error: 'Refresh failed' } } });
      });

      await waitFor(() => {
        expect(apolloClient.clearStore).toHaveBeenCalledTimes(1);
      });
    });

    it('swallows errors when apolloClient.clearStore rejects on tokenRefresh_failure Hub event', async () => {
      let hubCallback: any;
      vi.mocked(amplifyUtils.Hub.listen).mockImplementation((_channel, callback) => {
        hubCallback = callback;
        return vi.fn();
      });

      vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue(createMockSession(true) as any);
      vi.mocked(amplifyAuth.getCurrentUser).mockResolvedValue(mockUser as any);

      render(
        <AuthProvider>
          <TestComponent />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('true');
      });

      vi.mocked(apolloClient.clearStore).mockClear();
      vi.mocked(apolloClient.clearStore).mockRejectedValueOnce(new Error('Cache clear failure'));

      act(() => {
        hubCallback({ payload: { event: 'tokenRefresh_failure', data: { error: 'Refresh failed' } } });
      });

      await waitFor(() => {
        expect(apolloClient.clearStore).toHaveBeenCalledTimes(1);
        expect(screen.getByTestId('isAuthenticated')).toHaveTextContent('false');
      });
    });
  });
});
