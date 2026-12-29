/**
 * Tests for API client utilities.
 */
import { describe, it, expect } from 'vitest';
import type { GraphQLFormattedError } from 'graphql';
import { CombinedGraphQLErrors } from '@apollo/client/errors';
import type { ApolloLikeError } from './api-utils';
import {
  ok,
  err,
  getErrorMessage,
  isApolloLikeError,
  getErrorCode,
  isAuthError,
  isForbiddenError,
  isNotFoundError,
  isValidationError,
  formatDate,
  formatCurrency,
  formatPhoneNumber,
  parseNumber,
  parseInt,
} from './api-utils';

/**
 * The error Apollo Client v4 actually throws at runtime: `CombinedGraphQLErrors`
 * carries the GraphQL error list as `.errors`, not the v3 `.graphQLErrors`.
 * The code-under-test must recognize this shape or every error-code decision
 * degrades to "unknown" in the real app (the public receipt page then shows a
 * transient load failure for a dead link instead of the unavailable screen).
 */
function createV4GraphQLError(extensions: Record<string, unknown>): CombinedGraphQLErrors {
  return new CombinedGraphQLErrors({
    data: null,
    errors: [{ message: 'server says no', locations: [], path: ['field'], extensions }],
  });
}

/**
 * The shape AppSync ACTUALLY returns for resolver-emitted errors (asserted
 * against the live stack by tests/integration/resolvers/publicOrders):
 * `util.error(message, type)` puts `errorType` on the error's top level, and
 * the Lambda passthrough/unit resolvers' 4th util.error argument comes back as
 * a top-level `errorInfo` object — neither lands in `extensions`.
 */
function createV4AppSyncError(fields: {
  message: string;
  errorType?: string;
  errorInfo?: { errorCode?: string };
  extensions?: Record<string, unknown>;
}): CombinedGraphQLErrors {
  return new CombinedGraphQLErrors({
    data: null,
    errors: [{ locations: [], path: ['field'], ...fields }],
  });
}

// Helper to create mock Apollo errors
function createApolloError(
  message: string,
  graphQLErrors: ReadonlyArray<GraphQLFormattedError> = [],
  networkError: Error | null = null,
): ApolloLikeError {
  return {
    message,
    graphQLErrors,
    networkError,
    name: 'ApolloError',
  } as ApolloLikeError;
}

describe('Result type utilities', () => {
  describe('ok', () => {
    it('should create a success result', () => {
      const result = ok('test data');
      expect(result.ok).toBe(true);
      if (result.ok) {
        expect(result.data).toBe('test data');
      }
    });

    it('should work with objects', () => {
      const data = { id: 1, name: 'test' };
      const result = ok(data);
      expect(result.ok).toBe(true);
      if (result.ok) {
        expect(result.data).toEqual(data);
      }
    });
  });

  describe('err', () => {
    it('should create an error result', () => {
      const result = err('error message');
      expect(result.ok).toBe(false);
      if (!result.ok) {
        expect(result.error).toBe('error message');
      }
    });

    it('should work with custom error types', () => {
      const result = err({ code: 'NOT_FOUND', message: 'Item not found' });
      expect(result.ok).toBe(false);
      if (!result.ok) {
        expect(result.error).toEqual({ code: 'NOT_FOUND', message: 'Item not found' });
      }
    });
  });
});

describe('isApolloLikeError', () => {
  it('should return true for valid Apollo errors', () => {
    const error = createApolloError('Test error');
    expect(isApolloLikeError(error)).toBe(true);
  });

  it('should return false for null', () => {
    expect(isApolloLikeError(null)).toBe(false);
  });

  it('should return false for undefined', () => {
    expect(isApolloLikeError(undefined)).toBe(false);
  });

  it('should return false for plain Error', () => {
    expect(isApolloLikeError(new Error('test'))).toBe(false);
  });

  it('should return false for string', () => {
    expect(isApolloLikeError('error string')).toBe(false);
  });

  it('should return false for object without graphQLErrors array', () => {
    expect(isApolloLikeError({ graphQLErrors: 'not an array' })).toBe(false);
  });

  it('should return true for Apollo Client v4 CombinedGraphQLErrors', () => {
    expect(isApolloLikeError(createV4GraphQLError({ errorCode: 'NOT_FOUND' }))).toBe(true);
  });
});

describe('getErrorMessage', () => {
  it('should return GraphQL error message', () => {
    const error = createApolloError('Apollo error', [
      {
        message: 'Profile not found',
        locations: [],
        path: ['getProfile'],
        extensions: {},
      },
    ]);
    expect(getErrorMessage(error)).toBe('Profile not found');
  });

  it('should return network error message for network errors', () => {
    const error = createApolloError('Network error occurred', [], new Error('Network failed'));
    expect(getErrorMessage(error)).toBe('Network error. Please check your connection and try again.');
  });

  it('should handle Network request failed message', () => {
    const error = createApolloError('Network request failed');
    expect(getErrorMessage(error)).toBe('Network error. Please check your connection and try again.');
  });

  it('should return error.message for Apollo errors without GraphQL errors', () => {
    const error = createApolloError('Generic Apollo error');
    expect(getErrorMessage(error)).toBe('Generic Apollo error');
  });

  it('should return message from standard Error', () => {
    const error = new Error('Standard error message');
    expect(getErrorMessage(error)).toBe('Standard error message');
  });

  it('should return string error directly', () => {
    expect(getErrorMessage('String error')).toBe('String error');
  });

  it('should return default message for null', () => {
    expect(getErrorMessage(null)).toBe('An error occurred');
  });

  it('should return default message for undefined', () => {
    expect(getErrorMessage(undefined)).toBe('An error occurred');
  });

  it('should use custom default message', () => {
    expect(getErrorMessage(null, 'Custom default')).toBe('Custom default');
  });

  it('should return default for unknown object types', () => {
    expect(getErrorMessage({ foo: 'bar' })).toBe('An error occurred');
  });

  it('should return default for empty GraphQL errors array', () => {
    const error = createApolloError('Fallback message', []);
    expect(getErrorMessage(error)).toBe('Fallback message');
  });
});

describe('getErrorCode', () => {
  it('should extract errorCode from extensions', () => {
    const error = createApolloError('Error', [
      {
        message: 'Not found',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'NOT_FOUND' },
      },
    ]);
    expect(getErrorCode(error)).toBe('NOT_FOUND');
  });

  it('should extract code from extensions as fallback', () => {
    const error = createApolloError('Error', [
      {
        message: 'Unauthorized',
        locations: [],
        path: ['mutation'],
        extensions: { code: 'UNAUTHORIZED' },
      },
    ]);
    expect(getErrorCode(error)).toBe('UNAUTHORIZED');
  });

  it('should extract errorType from extensions as fallback (#329)', () => {
    const error = createApolloError('Error', [
      {
        message: 'Name is required',
        locations: [],
        path: ['mutation'],
        extensions: { errorType: 'INVALID_INPUT' },
      },
    ]);
    expect(getErrorCode(error)).toBe('INVALID_INPUT');
  });

  it('should prefer errorCode over code and errorType (#329)', () => {
    const error = createApolloError('Error', [
      {
        message: 'Error',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'NOT_FOUND', code: 'CODE', errorType: 'NotFound' },
      },
    ]);
    expect(getErrorCode(error)).toBe('NOT_FOUND');
  });

  it('should handle non-string errorType', () => {
    const error = createApolloError('Error', [
      {
        message: 'Error',
        locations: [],
        path: ['query'],
        extensions: { errorType: 123 },
      },
    ]);
    expect(getErrorCode(error)).toBeUndefined();
  });

  it('should feed errorType into typed matchers (#329)', () => {
    const validationError = createApolloError('Error', [
      {
        message: 'Name is required',
        locations: [],
        path: ['mutation'],
        extensions: { errorType: 'INVALID_INPUT' },
      },
    ]);
    expect(isValidationError(validationError)).toBe(true);

    const notFoundError = createApolloError('Error', [
      {
        message: 'Not found',
        locations: [],
        path: ['query'],
        extensions: { errorType: 'NOT_FOUND' },
      },
    ]);
    expect(isNotFoundError(notFoundError)).toBe(true);

    const forbiddenError = createApolloError('Error', [
      {
        message: 'Forbidden',
        locations: [],
        path: ['query'],
        extensions: { errorType: 'FORBIDDEN' },
      },
    ]);
    expect(isForbiddenError(forbiddenError)).toBe(true);
  });

  it('should return undefined for non-Apollo errors', () => {
    expect(getErrorCode(new Error('test'))).toBeUndefined();
  });

  it('should return undefined for null', () => {
    expect(getErrorCode(null)).toBeUndefined();
  });

  it('should return undefined when no GraphQL errors', () => {
    const error = createApolloError('Error');
    expect(getErrorCode(error)).toBeUndefined();
  });

  it('should return undefined when extensions has no error code', () => {
    const error = createApolloError('Error', [
      {
        message: 'Error',
        locations: [],
        path: ['query'],
        extensions: { otherField: 'value' },
      },
    ]);
    expect(getErrorCode(error)).toBeUndefined();
  });

  it('should handle non-string errorCode', () => {
    const error = createApolloError('Error', [
      {
        message: 'Error',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 123 },
      },
    ]);
    expect(getErrorCode(error)).toBeUndefined();
  });

  it('should handle non-string code', () => {
    const error = createApolloError('Error', [
      {
        message: 'Error',
        locations: [],
        path: ['query'],
        extensions: { code: { nested: true } },
      },
    ]);
    expect(getErrorCode(error)).toBeUndefined();
  });
});

describe('isAuthError', () => {
  it('should return true for UNAUTHORIZED code', () => {
    const error = createApolloError('Unauthorized', [
      {
        message: 'Unauthorized',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'UNAUTHORIZED' },
      },
    ]);
    expect(isAuthError(error)).toBe(true);
  });

  it('should return true for UNAUTHENTICATED code', () => {
    const error = createApolloError('Unauthenticated', [
      {
        message: 'Unauthenticated',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'UNAUTHENTICATED' },
      },
    ]);
    expect(isAuthError(error)).toBe(true);
  });

  it('should return false for other errors', () => {
    const error = createApolloError('Error', [
      {
        message: 'Error',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'NOT_FOUND' },
      },
    ]);
    expect(isAuthError(error)).toBe(false);

    const forbiddenResolverError = createApolloError('Forbidden', [
      {
        message: 'Forbidden: Only profile owner can create invites',
        locations: [],
        path: ['createProfileInvite'],
        extensions: { errorType: 'FORBIDDEN' },
      },
    ]);
    expect(isAuthError(forbiddenResolverError)).toBe(false);
  });

  it('should recognize the AppSync auth-layer mixed-case errorTypes (ARCH-1)', () => {
    // AppSync's own auth layer emits "Unauthorized" / "UnauthorizedException"
    // as a top-level errorType — not the backend's uppercase vocabulary. The
    // all-shape read canonicalizes them, so isAuthError fires (sign-in
    // redirect) instead of degrading to "unknown".
    const unauthorized = createV4AppSyncError({ message: 'Unauthorized', errorType: 'Unauthorized' });
    expect(getErrorCode(unauthorized)).toBe('UNAUTHORIZED');
    expect(isAuthError(unauthorized)).toBe(true);

    const exception = createV4AppSyncError({
      message: 'UnauthorizedException',
      errorType: 'UnauthorizedException',
    });
    expect(getErrorCode(exception)).toBe('UNAUTHORIZED');
    expect(isAuthError(exception)).toBe(true);
  });

  it('should not misclassify other mixed-case codes as auth (ARCH-1)', () => {
    // Exact spellings only: a blanket case-fold would fold custom codes that
    // differ only in case, and UNKNOWN must keep its semantics.
    const forbiddenMixed = createV4AppSyncError({ message: 'Forbidden', errorType: 'Forbidden' });
    expect(getErrorCode(forbiddenMixed)).toBe('Forbidden');
    expect(isAuthError(forbiddenMixed)).toBe(false);
    expect(isForbiddenError(forbiddenMixed)).toBe(false);

    const unknown = createV4AppSyncError({ message: 'bad request', errorType: 'UNKNOWN' });
    expect(getErrorCode(unknown)).toBe('UNKNOWN');
    expect(isAuthError(unknown)).toBe(false);

    const lowercase = createV4AppSyncError({ message: 'bad', errorType: 'unauthorized' });
    expect(getErrorCode(lowercase)).toBe('unauthorized');
    expect(isAuthError(lowercase)).toBe(false);
  });

  it('should canonicalize the mixed-case spelling when it arrives via legacy extensions', () => {
    const error = createApolloError('Unauthorized', [
      {
        message: 'Unauthorized',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'UnauthorizedException' },
      },
    ]);
    expect(getErrorCode(error)).toBe('UNAUTHORIZED');
    expect(isAuthError(error)).toBe(true);
  });
});

describe('isForbiddenError', () => {
  it('should return true for FORBIDDEN code', () => {
    const error = createApolloError('Forbidden', [
      {
        message: 'Forbidden',
        locations: [],
        path: ['mutation'],
        extensions: { errorCode: 'FORBIDDEN' },
      },
    ]);
    expect(isForbiddenError(error)).toBe(true);

    const forbiddenResolverError = createApolloError('Forbidden', [
      {
        message: 'Forbidden: Only profile owner can create invites',
        locations: [],
        path: ['createProfileInvite'],
        extensions: { errorType: 'FORBIDDEN' },
      },
    ]);
    expect(isForbiddenError(forbiddenResolverError)).toBe(true);
  });

  it('should return false for other errors', () => {
    const error = createApolloError('Error', [
      {
        message: 'Error',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'UNAUTHORIZED' },
      },
    ]);
    expect(isForbiddenError(error)).toBe(false);
  });
});

describe('isNotFoundError', () => {
  it('should recognize NOT_FOUND carried by an Apollo Client v4 CombinedGraphQLErrors', () => {
    const error = createV4GraphQLError({ errorCode: 'NOT_FOUND' });
    expect(getErrorCode(error)).toBe('NOT_FOUND');
    expect(isNotFoundError(error)).toBe(true);
  });

  it('should read the AppSync-native top-level errorType a JS resolver util.error emits', () => {
    // Real AppSync shape: util.error(message, type) -> top-level errorType,
    // no extensions at all. This is what a tampered public receipt token gets.
    const error = createV4AppSyncError({ message: 'Receipt not available', errorType: 'NOT_FOUND' });
    expect(getErrorCode(error)).toBe('NOT_FOUND');
    expect(isNotFoundError(error)).toBe(true);
    expect(getErrorMessage(error, 'fallback')).toBe('Receipt not available');
  });

  it('should read errorInfo.errorCode the Lambda passthrough/unit resolvers emit', () => {
    // util.error(message, code, null, { errorCode }) -> top-level errorInfo.
    const error = createV4AppSyncError({
      message: 'Receipt not available',
      errorType: 'NOT_FOUND',
      errorInfo: { errorCode: 'NOT_FOUND' },
    });
    expect(getErrorCode(error)).toBe('NOT_FOUND');
    expect(isNotFoundError(error)).toBe(true);
  });

  it('should prefer errorInfo.errorCode over the util.error type argument', () => {
    const error = createV4AppSyncError({
      message: 'Payment method is not available for this seller',
      errorType: 'INVALID_INPUT',
      errorInfo: { errorCode: 'PUBLIC_METHOD_UNAVAILABLE' },
    });
    expect(getErrorCode(error)).toBe('PUBLIC_METHOD_UNAVAILABLE');
  });

  it('should read the server message from a CombinedGraphQLErrors', () => {
    const error = new CombinedGraphQLErrors({
      data: null,
      errors: [{ message: 'Receipt not available', locations: [], path: ['publicGetOrderReceipt'], extensions: {} }],
    });
    expect(getErrorMessage(error, 'fallback')).toBe('Receipt not available');
  });

  it('should return true for NOT_FOUND code', () => {
    const error = createApolloError('Not found', [
      {
        message: 'Not found',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'NOT_FOUND' },
      },
    ]);
    expect(isNotFoundError(error)).toBe(true);
  });

  it('should return true for PROFILE_NOT_FOUND code', () => {
    const error = createApolloError('Profile not found', [
      {
        message: 'Profile not found',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'PROFILE_NOT_FOUND' },
      },
    ]);
    expect(isNotFoundError(error)).toBe(true);
  });

  it('should return true for CAMPAIGN_NOT_FOUND code', () => {
    const error = createApolloError('Campaign not found', [
      {
        message: 'Campaign not found',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'CAMPAIGN_NOT_FOUND' },
      },
    ]);
    expect(isNotFoundError(error)).toBe(true);
  });

  it('should return true for ORDER_NOT_FOUND code', () => {
    const error = createApolloError('Order not found', [
      {
        message: 'Order not found',
        locations: [],
        path: ['query'],
        extensions: { errorCode: 'ORDER_NOT_FOUND' },
      },
    ]);
    expect(isNotFoundError(error)).toBe(true);
  });

  it('should return false for other errors', () => {
    expect(isNotFoundError(new Error('test'))).toBe(false);
  });
});

describe('isValidationError', () => {
  it('should return true for VALIDATION_ERROR code', () => {
    const error = createApolloError('Validation failed', [
      {
        message: 'Validation failed',
        locations: [],
        path: ['mutation'],
        extensions: { errorCode: 'VALIDATION_ERROR' },
      },
    ]);
    expect(isValidationError(error)).toBe(true);
  });

  it('should return true for INVALID_INPUT code', () => {
    const error = createApolloError('Invalid input', [
      {
        message: 'Invalid input',
        locations: [],
        path: ['mutation'],
        extensions: { errorCode: 'INVALID_INPUT' },
      },
    ]);
    expect(isValidationError(error)).toBe(true);
  });

  it('should return false for other errors', () => {
    expect(isValidationError(new Error('test'))).toBe(false);
  });
});

describe('formatDate', () => {
  it('should format date in short format by default', () => {
    // Use a date with time to avoid timezone issues
    const result = formatDate('2025-01-15T12:00:00Z');
    // Just check it contains a valid formatted date pattern
    expect(result).toMatch(/\w+ \d+, 2025/);
  });

  it('should format date in long format', () => {
    const result = formatDate('2025-01-15T12:00:00Z', 'long');
    // Check for long format pattern
    expect(result).toMatch(/\w+, \w+ \d+, 2025/);
  });

  it('should format date in ISO format', () => {
    const result = formatDate('2025-01-15T10:30:00Z', 'iso');
    expect(result).toBe('2025-01-15');
  });

  it('should return empty string for null', () => {
    expect(formatDate(null)).toBe('');
  });

  it('should return empty string for undefined', () => {
    expect(formatDate(undefined)).toBe('');
  });

  it('should return empty string for empty string', () => {
    expect(formatDate('')).toBe('');
  });

  it('should return empty string for invalid date', () => {
    expect(formatDate('not-a-date')).toBe('');
  });
});

describe('formatCurrency', () => {
  it('should format currency with default USD', () => {
    expect(formatCurrency(99.99)).toBe('$99.99');
  });

  it('should format whole numbers with cents', () => {
    expect(formatCurrency(100)).toBe('$100.00');
  });

  it('should format large numbers with commas', () => {
    expect(formatCurrency(1234567.89)).toBe('$1,234,567.89');
  });

  it('should return $0.00 for null', () => {
    expect(formatCurrency(null)).toBe('$0.00');
  });

  it('should return $0.00 for undefined', () => {
    expect(formatCurrency(undefined)).toBe('$0.00');
  });

  it('should format zero correctly', () => {
    expect(formatCurrency(0)).toBe('$0.00');
  });

  it('should format negative numbers', () => {
    expect(formatCurrency(-50.5)).toBe('-$50.50');
  });
});

describe('formatPhoneNumber', () => {
  it('should format a 10-digit US number', () => {
    expect(formatPhoneNumber('5551234567')).toBe('(555) 123-4567');
  });

  it('should format an 11-digit US number starting with 1', () => {
    expect(formatPhoneNumber('15551234567')).toBe('(555) 123-4567');
  });

  it('should leave unrecognized numbers unchanged', () => {
    expect(formatPhoneNumber('12345')).toBe('12345');
  });

  it('should return em-dash for empty/undefined input', () => {
    expect(formatPhoneNumber('')).toBe('—');
    expect(formatPhoneNumber(undefined)).toBe('—');
  });
});

describe('parseNumber', () => {
  it('should return number directly', () => {
    expect(parseNumber(42)).toBe(42);
  });

  it('should parse string to number', () => {
    expect(parseNumber('123.45')).toBe(123.45);
  });

  it('should return default for null', () => {
    expect(parseNumber(null)).toBe(0);
  });

  it('should return default for undefined', () => {
    expect(parseNumber(undefined)).toBe(0);
  });

  it('should return default for non-numeric string', () => {
    expect(parseNumber('abc')).toBe(0);
  });

  it('should use custom default value', () => {
    expect(parseNumber(null, -1)).toBe(-1);
  });

  it('should return default for NaN', () => {
    expect(parseNumber(NaN)).toBe(0);
  });

  it('should handle object input', () => {
    expect(parseNumber({ value: 10 })).toBe(0);
  });
});

describe('parseInt', () => {
  it('should return integer directly', () => {
    expect(parseInt(42)).toBe(42);
  });

  it('should floor floating point numbers', () => {
    expect(parseInt(42.9)).toBe(42);
  });

  it('should parse string to integer', () => {
    expect(parseInt('123')).toBe(123);
  });

  it('should parse string with decimal to integer', () => {
    expect(parseInt('123.99')).toBe(123);
  });

  it('should return default for null', () => {
    expect(parseInt(null)).toBe(0);
  });

  it('should return default for undefined', () => {
    expect(parseInt(undefined)).toBe(0);
  });

  it('should return default for non-numeric string', () => {
    expect(parseInt('abc')).toBe(0);
  });

  it('should use custom default value', () => {
    expect(parseInt(null, -1)).toBe(-1);
  });

  it('should return default for NaN', () => {
    expect(parseInt(NaN)).toBe(0);
  });
});
