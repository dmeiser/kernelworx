import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { apolloClient, mapErrorCodeToMessage, getAuthContext, handleApolloError } from '../../src/lib/apollo';
import { fetchAuthSession } from 'aws-amplify/auth';
import { CombinedGraphQLErrors } from '@apollo/client/errors';
import { ApolloClient, gql, InMemoryCache } from '@apollo/client';
import { MockLink } from '@apollo/client/testing';

vi.mock('aws-amplify/auth', async () => ({
  fetchAuthSession: vi.fn(),
}));

describe('lib/apollo', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  describe('mapErrorCodeToMessage', () => {
    it('returns mapped message for known error code', () => {
      const msg = mapErrorCodeToMessage('FORBIDDEN', 'default');
      expect(msg).toBe('You do not have permission to perform this action.');
    });

    it('returns default message when error code is undefined', () => {
      const msg = mapErrorCodeToMessage(undefined, 'default message');
      expect(msg).toBe('default message');
    });

    it('returns default when unknown code', () => {
      const msg = mapErrorCodeToMessage('UNKNOWN_CODE', 'fallback');
      expect(msg).toBe('fallback');
    });

    it('preserves exact "MFA required" message regardless of error code', () => {
      expect(mapErrorCodeToMessage('FORBIDDEN', 'MFA required')).toBe('MFA required');
      expect(mapErrorCodeToMessage(undefined, 'MFA required')).toBe('MFA required');
    });

    it('maps RESOURCE_BUSY to a generic message instead of the server text', () => {
      // The server's RESOURCE_BUSY message is an internal detail; the operator
      // must never see the table name, key counts, or underlying SDK error.
      const serverMessage = 'DynamoDB BatchGetItem failed to return 7 keys after retries';
      const msg = mapErrorCodeToMessage('RESOURCE_BUSY', serverMessage);

      expect(msg).not.toBe(serverMessage);
      expect(msg).not.toContain('BatchGetItem');
      expect(msg).not.toContain('keys');
      expect(msg).toBe('This operation could not be completed right now. Please try again.');
    });
  });

  describe('getAuthContext', () => {
    it('adds Authorization header when token present', async () => {
      (fetchAuthSession as any).mockResolvedValue({ tokens: { idToken: { toString: () => 'jwt-token' } } });

      const result = await getAuthContext(null as any, { headers: { 'x-test': 'ok' } } as any);
      expect(result).toHaveProperty('headers');
      expect(result.headers).toMatchObject({ 'x-test': 'ok', Authorization: 'Bearer jwt-token' });
    });

    it('throws when token is missing', async () => {
      (fetchAuthSession as any).mockResolvedValue({ tokens: {} });

      await expect(getAuthContext(null as any, { headers: {} } as any)).rejects.toThrow(
        'No valid auth token available',
      );
    });
  });

  describe('handleApolloError', () => {
    let originalConsole: any;

    beforeEach(() => {
      originalConsole = console.error;
      console.error = vi.fn();
    });

    afterEach(() => {
      console.error = originalConsole;
    });

    it('dispatches graphql-error event for GraphQL errors with mapped message', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      const graphQLErrors = [
        {
          message: 'Not allowed',
          locations: [{ line: 1, column: 2 }],
          path: ['some', 'path'],
          extensions: { errorCode: 'FORBIDDEN' },
        },
      ];

      // Create a CombinedGraphQLErrors object like Apollo v4 does
      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'MyOp' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      expect(ev.detail).toMatchObject({ errorCode: 'FORBIDDEN', operation: 'MyOp' });
      expect(ev.detail.message).toContain('You do not have permission');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('dispatches graphql-error event for AppSync JS resolver error with extensions.errorType FORBIDDEN', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      const graphQLErrors = [
        {
          message: 'Forbidden: Only profile owner can create invites',
          locations: [{ line: 1, column: 2 }],
          path: ['createProfileInvite'],
          extensions: { errorType: 'FORBIDDEN' },
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'CreateProfileInvite' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      expect(ev.detail).toMatchObject({ errorCode: 'FORBIDDEN', operation: 'CreateProfileInvite' });
      expect(ev.detail.message).toBe('You do not have permission to perform this action.');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('dispatches graphql-error with the code from a top-level errorInfo.errorCode (Lambda passthrough/unit resolver)', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      // AppSync's util.error(message, type, data, errorInfo) returns the 4th
      // argument as a TOP-LEVEL errorInfo field on the error -- the shape the
      // Lambda passthrough/unit resolvers emit. It is NOT inside extensions, so
      // a reader that only looks at extensions reports "unknown" for every one
      // of these real backend errors.
      const graphQLErrors = [
        {
          message: 'Only the profile owner can create invites',
          locations: [{ line: 1, column: 2 }],
          path: ['createProfileInvite'],
          errorInfo: { errorCode: 'FORBIDDEN' },
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'CreateProfileInvite' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      expect(ev.detail).toMatchObject({ errorCode: 'FORBIDDEN', operation: 'CreateProfileInvite' });
      expect(ev.detail.message).toBe('You do not have permission to perform this action.');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('dispatches graphql-error with the code from a top-level errorType (util.error type / AppSync auth)', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      // util.error(message, type) puts the type at the top level, and AppSync's
      // own auth layer puts "Unauthorized" there too -- neither is in extensions.
      const graphQLErrors = [
        {
          message: 'Unauthorized access',
          locations: [{ line: 1, column: 2 }],
          path: ['getProfile'],
          errorType: 'UNAUTHORIZED',
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'GetProfile' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      expect(ev.detail).toMatchObject({ errorCode: 'UNAUTHORIZED', operation: 'GetProfile' });
      expect(ev.detail.message).toBe('Please sign in to continue.');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('prefers a top-level errorInfo.errorCode over legacy extensions when both are present', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      const graphQLErrors = [
        {
          message: 'conflict',
          locations: [{ line: 1, column: 1 }],
          path: ['updateOrder'],
          errorInfo: { errorCode: 'CONFLICT' },
          extensions: { errorCode: 'NOT_FOUND' },
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'UpdateOrder' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      // The structured top-level code wins; extensions is defense in depth only.
      expect(ev.detail.errorCode).toBe('CONFLICT');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('falls back to the resolver message for an unmapped top-level errorInfo.errorCode', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      const graphQLErrors = [
        {
          message: 'resolver said no',
          locations: [{ line: 1, column: 1 }],
          path: ['someOp'],
          errorInfo: { errorCode: 'SOME_UNKNOWN_CODE' },
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'SomeOp' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      expect(ev.detail.errorCode).toBe('SOME_UNKNOWN_CODE');
      // Friendly mapping only rewrites codes the shared vocabulary knows; an
      // unmapped code keeps the resolver's own message.
      expect(ev.detail.message).toBe('resolver said no');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('dispatches graphql-error with sign-in guidance for an AppSync auth-layer "Unauthorized" errorType (ARCH-1)', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      // AppSync's own auth layer emits mixed-case "Unauthorized" as a
      // top-level errorType — neither the backend's uppercase vocabulary nor
      // inside extensions. The global toast must canonicalize it and show the
      // sign-in guidance, not the raw server text.
      const graphQLErrors = [
        {
          message: 'Unauthorized',
          locations: [{ line: 1, column: 2 }],
          path: ['getProfile'],
          errorType: 'Unauthorized',
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'GetProfile' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      expect(ev.detail).toMatchObject({ errorCode: 'UNAUTHORIZED', operation: 'GetProfile' });
      expect(ev.detail.message).toBe('Please sign in to continue.');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('dispatches graphql-error preserving the resolver INVALID_INPUT message', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      // Field-level resolver wording is written on purpose; the global toast
      // must not flatten it to the generic boilerplate.
      const graphQLErrors = [
        {
          message: 'ZIP code must be 5 or 9 digits',
          locations: [{ line: 1, column: 2 }],
          path: ['createOrder'],
          errorType: 'INVALID_INPUT',
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'CreateOrder' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      expect(ev.detail).toMatchObject({ errorCode: 'INVALID_INPUT', operation: 'CreateOrder' });
      expect(ev.detail.message).toBe('ZIP code must be 5 or 9 digits');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('dispatches graphql-error preserving a safe resolver CONFLICT message', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      const graphQLErrors = [
        {
          message: 'This profile cannot be deleted while shares exist',
          locations: [{ line: 1, column: 2 }],
          path: ['deleteProfile'],
          errorInfo: { errorCode: 'CONFLICT' },
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'DeleteProfile' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      expect(ev.detail.errorCode).toBe('CONFLICT');
      expect(ev.detail.message).toBe('This profile cannot be deleted while shares exist');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('keeps the optimistic-lock ConflictException message pass-through', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      // The #433 optimistic-lock conflict is in neither the curated nor the
      // preserved set: its existing pass-through behavior is unchanged.
      const graphQLErrors = [
        {
          message: 'concurrent update; retry',
          locations: [{ line: 1, column: 2 }],
          path: ['updatePaymentMethod'],
          errorType: 'ConflictException',
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'UpdatePaymentMethod' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      expect(ev.detail.errorCode).toBe('ConflictException');
      expect(ev.detail.message).toBe('concurrent update; retry');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('dispatches mfa-required for the real AppSync errorInfo shape without relying on the message', () => {
      const mfaHandler = vi.fn();
      window.addEventListener('mfa-required', mfaHandler as any);

      // #451 keys the MFA UI off the MFA_REQUIRED code, not the wording; the
      // code is read with the all-shape reader, so a changed message no longer
      // hides the MFA prompt.
      const graphQLErrors = [
        {
          message: 'You must finish MFA setup before continuing',
          locations: [{ line: 1, column: 1 }],
          path: ['adminDeleteUser'],
          errorInfo: { errorCode: 'MFA_REQUIRED' },
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'AdminDeleteUser' },
      } as any);

      expect(mfaHandler).toHaveBeenCalledTimes(1);
      const ev = (mfaHandler.mock.calls[0] as any)[0];
      expect(ev.detail).toMatchObject({ errorCode: 'MFA_REQUIRED', message: 'MFA required', operation: 'AdminDeleteUser' });

      window.removeEventListener('mfa-required', mfaHandler as any);
    });

    it('dispatches mfa-required event when GraphQL error message is "MFA required"', () => {
      const mfaHandler = vi.fn();
      window.addEventListener('mfa-required', mfaHandler as any);

      const graphQLErrors = [
        {
          message: 'MFA required',
          locations: [{ line: 1, column: 1 }],
          path: ['adminDeleteUser'],
          extensions: { errorCode: 'FORBIDDEN' },
        },
      ];

      const error = new CombinedGraphQLErrors({
        errors: graphQLErrors,
      });

      handleApolloError({
        error,
        operation: { operationName: 'AdminDeleteUser' },
      } as any);

      expect(mfaHandler).toHaveBeenCalledTimes(1);
      const ev = (mfaHandler.mock.calls[0] as any)[0];
      expect(ev.detail).toMatchObject({ message: 'MFA required', operation: 'AdminDeleteUser' });

      window.removeEventListener('mfa-required', mfaHandler as any);
    });

    it('dispatches mfa-required event when network error message is "MFA required"', () => {
      const mfaHandler = vi.fn();
      window.addEventListener('mfa-required', mfaHandler as any);

      const error = new Error('MFA required');

      handleApolloError({
        error,
        operation: { operationName: 'AdminOperation' },
      } as any);

      expect(mfaHandler).toHaveBeenCalledTimes(1);
      const ev = (mfaHandler.mock.calls[0] as any)[0];
      expect(ev.detail).toMatchObject({ message: 'MFA required', operation: 'AdminOperation' });

      window.removeEventListener('mfa-required', mfaHandler as any);
    });

    it('dispatches network error event for generic errors', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      const error = new Error('Network down');

      handleApolloError({
        error,
        operation: { operationName: 'FetchStuff' },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      const ev = (handler.mock.calls[0] as any)[0];
      expect(ev.detail).toMatchObject({ errorCode: 'NETWORK_ERROR', operation: 'FetchStuff' });
      expect(ev.detail.message).toContain('Network error');

      window.removeEventListener('graphql-error', handler as any);
    });

    it('suppresses console.error in production mode for both GraphQL and network errors', () => {
      const devOrig = import.meta.env.DEV;
      try {
        (import.meta.env as any).DEV = false;

        const gqlError = new CombinedGraphQLErrors({
          errors: [
            {
              message: 'Forbidden action',
              locations: [{ line: 1, column: 1 }],
              path: ['test'],
              extensions: { errorCode: 'FORBIDDEN' },
            },
          ],
        });

        handleApolloError({
          error: gqlError,
          operation: { operationName: 'TestOp' },
        } as any);

        expect(console.error).not.toHaveBeenCalled();

        handleApolloError({
          error: new Error('Network timeout'),
          operation: { operationName: 'TestOp' },
        } as any);

        expect(console.error).not.toHaveBeenCalled();
      } finally {
        (import.meta.env as any).DEV = devOrig;
      }
    });

    it('logs formatted error fields in DEV mode', () => {
      const devOrig = import.meta.env.DEV;
      try {
        (import.meta.env as any).DEV = true;

        const gqlError = new CombinedGraphQLErrors({
          errors: [
            {
              message: 'Unauthorized access',
              locations: [{ line: 2, column: 3 }],
              path: ['user', 'profile'],
              extensions: { errorCode: 'UNAUTHORIZED' },
            },
          ],
        });

        handleApolloError({
          error: gqlError,
          operation: { operationName: 'GetProfile' },
        } as any);

        expect(console.error).toHaveBeenCalledWith(
          expect.stringContaining('[GraphQL error]: Message: Unauthorized access, Code: UNAUTHORIZED'),
        );
      } finally {
        (import.meta.env as any).DEV = devOrig;
      }
    });
  });

  describe('apolloClient defaultOptions behavior', () => {
    it('mutations reject when the server returns GraphQL errors', async () => {
      const mutation = gql`
        mutation Fail {
          fail
        }
      `;
      const link = new MockLink([
        {
          request: { query: mutation },
          result: {
            errors: [{ message: 'Mutation failed', extensions: { errorCode: 'INTERNAL_ERROR' } }],
          },
        },
      ]);
      const client = new ApolloClient({
        link,
        cache: new InMemoryCache(),
        defaultOptions: apolloClient.defaultOptions,
      });

      await expect(client.mutate({ mutation })).rejects.toThrow('Mutation failed');
    });

    it('queries still resolve with data when the server returns GraphQL errors', async () => {
      const query = gql`
        query Partial {
          partial
        }
      `;
      const link = new MockLink([
        {
          request: { query },
          result: {
            data: { partial: 'some data' },
            errors: [{ message: 'Field error', extensions: { errorCode: 'INTERNAL_ERROR' } }],
          },
        },
      ]);
      const client = new ApolloClient({
        link,
        cache: new InMemoryCache(),
        defaultOptions: apolloClient.defaultOptions,
      });

      const result = await client.query({ query });
      expect(result.data).toEqual({ partial: 'some data' });
    });
  });
});
