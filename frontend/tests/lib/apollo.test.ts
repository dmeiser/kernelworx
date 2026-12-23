import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { apolloClient, mapErrorCodeToMessage, getAuthContext, handleApolloError } from '../../src/lib/apollo';
import { fetchAuthSession } from 'aws-amplify/auth';
import { CombinedGraphQLErrors, CombinedProtocolErrors, ServerError } from '@apollo/client/errors';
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

    it('suppresses the graphql-error toast when the operation opts out via context', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);
      const error = new CombinedGraphQLErrors({
        errors: [{ message: 'Forbidden', path: ['paymentMethodsForProfile'], extensions: { errorCode: 'FORBIDDEN' } }],
      });

      handleApolloError({
        error,
        operation: { operationName: 'GetPaymentMethodsForProfile', getContext: () => ({ suppressErrorToast: true }) },
      } as any);

      expect(handler).not.toHaveBeenCalled();
      window.removeEventListener('graphql-error', handler as any);
    });

    it('still dispatches graphql-error for non-FORBIDDEN failures when the operation sets suppressErrorToast', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);
      const error = new CombinedGraphQLErrors({
        errors: [{ message: 'Service unavailable', path: ['paymentMethodsForProfile'], extensions: { code: 'INTERNAL_SERVER_ERROR' } }],
      });

      handleApolloError({
        error,
        operation: { operationName: 'GetPaymentMethodsForProfile', getContext: () => ({ suppressErrorToast: true }) },
      } as any);

      expect(handler).toHaveBeenCalledTimes(1);
      expect((handler.mock.calls[0] as any)[0].detail).toMatchObject({ errorCode: 'INTERNAL_SERVER_ERROR' });
      window.removeEventListener('graphql-error', handler as any);
    });

    it('suppresses the toast for the AppSync FORBIDDEN shape with top-level errorType and errorInfo (no extensions)', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);
      const error = new CombinedGraphQLErrors({
        errors: [{ message: 'Unauthorized access to profile', path: ['paymentMethodsForProfile'], errorType: 'FORBIDDEN', errorInfo: { errorCode: 'FORBIDDEN' } } as any],
      });

      handleApolloError({
        error,
        operation: { operationName: 'GetPaymentMethodsForProfile', getContext: () => ({ suppressErrorToast: true }) },
      } as any);

      expect(handler).not.toHaveBeenCalled();
      window.removeEventListener('graphql-error', handler as any);
    });

    it('suppresses the toast for errorType-only FORBIDDEN when opted out, and dispatches it when not opted out', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);
      const error = new CombinedGraphQLErrors({
        errors: [{ message: 'Unauthorized access to profile', path: ['paymentMethodsForProfile'], errorType: 'FORBIDDEN' } as any],
      });

      handleApolloError({
        error,
        operation: { operationName: 'GetPaymentMethodsForProfile', getContext: () => ({ suppressErrorToast: true }) },
      } as any);
      expect(handler).not.toHaveBeenCalled();

      handleApolloError({
        error,
        operation: { operationName: 'GetPaymentMethodsForProfile', getContext: () => undefined },
      } as any);
      expect(handler).toHaveBeenCalledTimes(1);
      expect((handler.mock.calls[0] as any)[0].detail).toMatchObject({
        errorCode: 'FORBIDDEN',
        message: 'You do not have permission to perform this action.',
      });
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

    it('flags AppSync FieldUndefined schema-validation errors for reload without swallowing them', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      try {
        const validationMessage =
          "Validation error of type FieldUndefined: Field 'getUnitReport' in type 'Query' is undefined @ 'getUnitReport'";
        const error = new CombinedGraphQLErrors({
          errors: [{ message: validationMessage, locations: [{ line: 1, column: 3 }] }],
        });

        handleApolloError({
          error,
          operation: { operationName: 'GetUnitReport' },
        } as any);

        expect(handler).toHaveBeenCalledTimes(1);
        const ev = (handler.mock.calls[0] as any)[0];
        expect(ev.detail).toEqual({
          errorCode: undefined,
          message: validationMessage,
          operation: 'GetUnitReport',
          reloadRequired: true,
        });
      } finally {
        window.removeEventListener('graphql-error', handler as any);
      }
    });

    it('flags AppSync FieldUndefined errors even when extensions carry VALIDATION_ERROR', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      try {
        const validationMessage =
          "Validation error of type FieldUndefined: Field 'getUnitReport' in type 'Query' is undefined";
        const error = new CombinedGraphQLErrors({
          errors: [{ message: validationMessage, extensions: { errorCode: 'VALIDATION_ERROR' } }],
        });

        handleApolloError({
          error,
          operation: { operationName: 'GetUnitReport' },
        } as any);

        expect(handler).toHaveBeenCalledTimes(1);
        const ev = (handler.mock.calls[0] as any)[0];
        expect(ev.detail).toEqual({
          errorCode: 'VALIDATION_ERROR',
          message: validationMessage,
          operation: 'GetUnitReport',
          reloadRequired: true,
        });
      } finally {
        window.removeEventListener('graphql-error', handler as any);
      }
    });

    it('does not flag ordinary VALIDATION_ERROR responses for reload', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      try {
        const error = new CombinedGraphQLErrors({
          errors: [{ message: 'Field email is invalid', extensions: { errorCode: 'VALIDATION_ERROR' } }],
        });

        handleApolloError({
          error,
          operation: { operationName: 'UpdateProfile' },
        } as any);

        expect(handler).toHaveBeenCalledTimes(1);
        const ev = (handler.mock.calls[0] as any)[0];
        expect(ev.detail).toEqual({
          errorCode: 'VALIDATION_ERROR',
          message: 'Please check your input and try again.',
          operation: 'UpdateProfile',
        });
        expect(ev.detail.reloadRequired).toBeUndefined();
      } finally {
        window.removeEventListener('graphql-error', handler as any);
      }
    });

    it('flags structured FieldUndefined errors via errorType even without the message regex', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      try {
        const error = new CombinedGraphQLErrors({
          errors: [{ message: 'Unknown field requested', errorType: 'FieldUndefined' } as any],
        });

        handleApolloError({
          error,
          operation: { operationName: 'GetUnitReport' },
        } as any);

        expect(handler).toHaveBeenCalledTimes(1);
        expect((handler.mock.calls[0] as any)[0].detail).toEqual({
          errorCode: 'FieldUndefined',
          message: 'Unknown field requested',
          operation: 'GetUnitReport',
          reloadRequired: true,
        });
      } finally {
        window.removeEventListener('graphql-error', handler as any);
      }
    });

    it('flags HTTP 400 ServerError payloads containing AppSync FieldUndefined errors instead of NETWORK_ERROR', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      try {
        const validationMessage =
          "Validation error of type FieldUndefined: Field 'getUnitReport' in type 'Query' is undefined @ 'getUnitReport'";
        const bodyText = JSON.stringify({ errors: [{ message: validationMessage }] });
        const error = new ServerError('Response not successful: Received status code 400', {
          response: new Response(bodyText, { status: 400, headers: { 'content-type': 'application/json' } }),
          bodyText,
        });

        handleApolloError({
          error,
          operation: { operationName: 'GetUnitReport' },
        } as any);

        expect(handler).toHaveBeenCalledTimes(1);
        expect((handler.mock.calls[0] as any)[0].detail).toEqual({
          errorCode: undefined,
          message: validationMessage,
          operation: 'GetUnitReport',
          reloadRequired: true,
        });
      } finally {
        window.removeEventListener('graphql-error', handler as any);
      }
    });

    it('flags HTTP 400 ServerError payloads with structured errorType FieldUndefined', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      try {
        const bodyText = JSON.stringify({
          errors: [{ message: 'Schema field removed', errorType: 'FieldUndefined' }],
        });
        const error = new ServerError('Response not successful: Received status code 400', {
          response: new Response(bodyText, { status: 400, headers: { 'content-type': 'application/json' } }),
          bodyText,
        });

        handleApolloError({
          error,
          operation: { operationName: 'GetUnitReport' },
        } as any);

        expect(handler).toHaveBeenCalledTimes(1);
        expect((handler.mock.calls[0] as any)[0].detail).toEqual({
          errorCode: 'FieldUndefined',
          message: 'Schema field removed',
          operation: 'GetUnitReport',
          reloadRequired: true,
        });
      } finally {
        window.removeEventListener('graphql-error', handler as any);
      }
    });

    it('flags CombinedProtocolErrors containing FieldUndefined errors instead of NETWORK_ERROR', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      try {
        const validationMessage =
          "Validation error of type FieldUndefined: Field 'getUnitReport' in type 'Query' is undefined";
        const error = new CombinedProtocolErrors([{ message: validationMessage }]);

        handleApolloError({
          error,
          operation: { operationName: 'GetUnitReport' },
        } as any);

        expect(handler).toHaveBeenCalledTimes(1);
        expect((handler.mock.calls[0] as any)[0].detail).toEqual({
          errorCode: undefined,
          message: validationMessage,
          operation: 'GetUnitReport',
          reloadRequired: true,
        });
      } finally {
        window.removeEventListener('graphql-error', handler as any);
      }
    });

    it('falls back to NETWORK_ERROR for ServerError and CombinedProtocolErrors without FieldUndefined', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      try {
        const cases = [
          new ServerError('Response not successful: Received status code 400', {
            response: new Response('{}', { status: 400 }),
            bodyText: JSON.stringify({ errors: [{ message: 'Bad request' }, null] }),
          }),
          new ServerError('Response not successful: Received status code 502', {
            response: new Response('<html>bad gateway</html>', { status: 502 }),
            bodyText: '<html>bad gateway</html>',
          }),
          new ServerError('Response not successful: Received status code 400', {
            response: new Response('null', { status: 400 }),
            bodyText: 'null',
          }),
          new CombinedProtocolErrors([{ message: 'Transport error' }]),
        ];

        for (const error of cases) {
          handleApolloError({
            error,
            operation: { operationName: 'FetchStuff' },
          } as any);
        }

        expect(handler).toHaveBeenCalledTimes(cases.length);
        for (const call of handler.mock.calls) {
          expect((call as any)[0].detail).toMatchObject({
            errorCode: 'NETWORK_ERROR',
            operation: 'FetchStuff',
          });
          expect((call as any)[0].detail.reloadRequired).toBeUndefined();
        }
      } finally {
        window.removeEventListener('graphql-error', handler as any);
      }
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

    it('ignores AbortError without dispatching graphql-error', () => {
      const handler = vi.fn();
      window.addEventListener('graphql-error', handler as any);

      try {
        handleApolloError({
          error: new DOMException('The operation was aborted.', 'AbortError'),
          operation: { operationName: 'FetchStuff' },
        } as any);

        expect(handler).not.toHaveBeenCalled();
        expect(console.error).not.toHaveBeenCalled();
      } finally {
        window.removeEventListener('graphql-error', handler as any);
      }
    });

    it('ignores errors for operations whose fetchOptions.signal is already aborted', () => {
      const handler = vi.fn();
      const controller = new AbortController();
      controller.abort(new Error('filter changed'));
      window.addEventListener('graphql-error', handler as any);

      try {
        handleApolloError({
          error: new Error('filter changed'),
          operation: {
            operationName: 'FetchStuff',
            getContext: () => ({ fetchOptions: { signal: controller.signal } }),
          },
        } as any);

        expect(handler).not.toHaveBeenCalled();
        expect(console.error).not.toHaveBeenCalled();
      } finally {
        window.removeEventListener('graphql-error', handler as any);
      }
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
