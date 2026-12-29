import { describe, it, expect } from 'vitest';
import { mapErrorCodeToMessage, normalizeErrorCode, isBuyerFacingMessage } from '../../src/lib/errorCodes';

describe('lib/errorCodes', () => {
  describe('normalizeErrorCode', () => {
    it('canonicalizes the AppSync auth-layer mixed-case spellings (ARCH-1)', () => {
      expect(normalizeErrorCode('Unauthorized')).toBe('UNAUTHORIZED');
      expect(normalizeErrorCode('UnauthorizedException')).toBe('UNAUTHORIZED');
    });

    it('passes the canonical vocabulary and UNKNOWN through untouched', () => {
      expect(normalizeErrorCode('UNAUTHORIZED')).toBe('UNAUTHORIZED');
      expect(normalizeErrorCode('FORBIDDEN')).toBe('FORBIDDEN');
      expect(normalizeErrorCode('UNKNOWN')).toBe('UNKNOWN');
      expect(normalizeErrorCode(undefined)).toBeUndefined();
    });

    it('does not case-fold arbitrary codes', () => {
      // Exact spellings only: a blanket case-fold would fold custom codes that
      // differ only in case into the canonical vocabulary.
      expect(normalizeErrorCode('unauthorized')).toBe('unauthorized');
      expect(normalizeErrorCode('Forbidden')).toBe('Forbidden');
    });
  });

  // The predicate lives in errorCodes.ts (shared with the global toast mapping);
  // its dedicated cases moved here from tests/lib/api-utils.test.ts.
  describe('isBuyerFacingMessage', () => {
    it('accepts ordinary sentences the resolvers write', () => {
      expect(isBuyerFacingMessage('Address is missing required fields: city')).toBe(true);
    });

    it('rejects infrastructure wording', () => {
      for (const leaky of [
        'ResourceInUseException: table is being created',
        'ThrottlingException: rate exceeded',
        'AccessDeniedException: not authorized to perform',
        'An error occurred (InternalServerError) when calling the SendEmail operation',
        'cannot deserialize the request body',
        'Traceback (most recent call last):',
      ]) {
        expect(isBuyerFacingMessage(leaky)).toBe(false);
      }
    });

    it('rejects an empty or absurdly long message', () => {
      expect(isBuyerFacingMessage('   ')).toBe(false);
      expect(isBuyerFacingMessage('x'.repeat(501))).toBe(false);
    });
  });

  describe('mapErrorCodeToMessage', () => {
    it('returns the mapped message for known error codes', () => {
      expect(mapErrorCodeToMessage('FORBIDDEN', 'default')).toBe(
        'You do not have permission to perform this action.',
      );
      expect(mapErrorCodeToMessage('NOT_FOUND', 'default')).toBe(
        'The requested resource was not found.',
      );
      expect(mapErrorCodeToMessage('RESOURCE_BUSY', 'default')).toBe(
        'This operation could not be completed right now. Please try again.',
      );
    });

    it('returns the default message when the code is undefined or unknown', () => {
      expect(mapErrorCodeToMessage(undefined, 'default message')).toBe('default message');
      expect(mapErrorCodeToMessage('UNKNOWN_CODE', 'fallback')).toBe('fallback');
    });

    it('maps the AppSync auth-layer mixed-case errorTypes to sign-in guidance (ARCH-1)', () => {
      expect(mapErrorCodeToMessage('Unauthorized', 'Unauthorized')).toBe('Please sign in to continue.');
      expect(mapErrorCodeToMessage('UnauthorizedException', 'Unauthorized')).toBe('Please sign in to continue.');
    });

    it('preserves the resolver INVALID_INPUT wording instead of boilerplate', () => {
      expect(mapErrorCodeToMessage('INVALID_INPUT', 'ZIP code must be 5 or 9 digits')).toBe(
        'ZIP code must be 5 or 9 digits',
      );
    });

    it('falls back to boilerplate for an empty or infrastructure-leaking INVALID_INPUT message', () => {
      expect(mapErrorCodeToMessage('INVALID_INPUT', '')).toBe('Invalid input provided.');
      expect(mapErrorCodeToMessage('INVALID_INPUT', '   ')).toBe('Invalid input provided.');
      expect(
        mapErrorCodeToMessage('INVALID_INPUT', 'ConditionalCheckFailedException: DynamoDB PutItem failed'),
      ).toBe('Invalid input provided.');
    });

    it('preserves a safe resolver CONFLICT message (non-optimistic-lock conflict)', () => {
      expect(mapErrorCodeToMessage('CONFLICT', 'This profile cannot be deleted while shares exist')).toBe(
        'This profile cannot be deleted while shares exist',
      );
    });

    it('falls back to boilerplate for an empty or unsafe CONFLICT message', () => {
      expect(mapErrorCodeToMessage('CONFLICT', '')).toBe(
        'The operation conflicts with the current state. Please refresh and try again.',
      );
      expect(mapErrorCodeToMessage('CONFLICT', 'ThrottlingException: rate exceeded')).toBe(
        'The operation conflicts with the current state. Please refresh and try again.',
      );
    });

    it('retains the existing special behavior for optimistic-lock conflicts, auth, and rate limits', () => {
      // ConflictException (#433 optimistic lock) is in neither the curated nor
      // the preserved set: the resolver message passes through, unchanged.
      expect(mapErrorCodeToMessage('ConflictException', 'concurrent update; retry')).toBe('concurrent update; retry');
      // Auth and busy/rate-limit keep their curated wording; the server text
      // (which can carry table names and SDK faults) is never shown for them.
      expect(mapErrorCodeToMessage('UNAUTHORIZED', 'server text')).toBe('Please sign in to continue.');
      expect(mapErrorCodeToMessage('RESOURCE_BUSY', 'DynamoDB BatchGetItem failed')).toBe(
        'This operation could not be completed right now. Please try again.',
      );
    });
  });
});