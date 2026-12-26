import { describe, expect, it } from 'vitest';
import { GraphQLError } from 'graphql';
import { CombinedGraphQLErrors } from '@apollo/client/errors';
import {
  describeWriteFailure,
  isDuplicateUnitError,
  isIdentityComplete,
  isIdentitySettled,
  isOversizedWriteError,
  isPaymentMethodTakenError,
  isStaleVersionError,
} from './units';

describe('telling the two CONFLICTs apart', () => {
  it('reads the oversized-write subcode where the server carries it', () => {
    const carried = {
      graphQLErrors: [
        {
          message: 'the write budget was exceeded',
          extensions: { code: 'CONFLICT', details: { subcode: 'OPERATION_TOO_LARGE' } },
        },
      ],
    };
    expect(isOversizedWriteError(carried)).toBe(true);
    expect(isStaleVersionError(carried)).toBe(false);
  });

  it('reads AppSync errorInfo subcodes on Apollo v4 errors without relying on message text', () => {
    const oversized = {
      errors: [
        {
          message: 'budget exceeded',
          errorInfo: {
            errorCode: 'CONFLICT',
            details: { subcode: 'OPERATION_TOO_LARGE' },
          },
        },
      ],
    };
    expect(isOversizedWriteError(oversized)).toBe(true);
    expect(isStaleVersionError(oversized)).toBe(false);

    const duplicateUnit = {
      errors: [
        {
          message: 'cannot create',
          errorInfo: {
            errorCode: 'INVALID_INPUT',
            details: { subcode: 'DUPLICATE_UNIT_METADATA' },
          },
        },
      ],
    };
    expect(isDuplicateUnitError(duplicateUnit)).toBe(true);

    const takenMethod = {
      errors: [
        {
          message: 'cannot create',
          errorInfo: {
            errorCode: 'CONFLICT',
            details: { subcode: 'PAYMENT_METHOD_LIMIT_REACHED' },
          },
        },
      ],
    };
    expect(isPaymentMethodTakenError(takenMethod)).toBe(true);
    expect(isStaleVersionError(takenMethod)).toBe(false);
  });

  it('reads subcodes from the deployed AppSync wire shape (extensions.errorInfo)', () => {
    const wire = new CombinedGraphQLErrors({
      data: null,
      errors: [
        {
          message:
            '3 allocated product(s) and this event\'s participant set would need 95 actions to finalize, over the 90 a single transaction allows.',
          locations: [],
          path: ['finalizeShowAndSell'],
          extensions: {
            errorType: 'CONFLICT',
            errorInfo: {
              errorCode: 'CONFLICT',
              details: { subcode: 'OPERATION_TOO_LARGE', plannedActions: 95, internalHint: 'table-name' },
            },
          },
        },
      ],
    });
    expect(isOversizedWriteError(wire)).toBe(true);
    expect(isStaleVersionError(wire)).toBe(false);
  });

  it('falls back to the sentence the deployed resolver sends', () => {
    const sentence = new GraphQLError(
      'This request is too large for one atomic write. Split it into smaller independent requests.',
      { extensions: { code: 'CONFLICT' } },
    );
    expect(isOversizedWriteError(sentence)).toBe(true);
  });

  it('matches stale-version conflicts only on authorized stale-version subcodes', () => {
    for (const subcode of ['VERSION_MISMATCH', 'STALE_SALE_REVISION', 'WE_OWE_VERSION_STALE']) {
      const stale = new GraphQLError('version condition failed', {
        extensions: { code: 'CONFLICT', details: { subcode } },
      });
      expect(isOversizedWriteError(stale)).toBe(false);
      expect(isStaleVersionError(stale)).toBe(true);
    }
    const bare = new GraphQLError('business rule refused', { extensions: { code: 'CONFLICT' } });
    expect(isStaleVersionError(bare)).toBe(false);
    const domain = new GraphQLError('stock insufficient', {
      extensions: { code: 'CONFLICT', details: { subcode: 'INSUFFICIENT_STOCK' } },
    });
    expect(isStaleVersionError(domain)).toBe(false);
    const mismatched = new GraphQLError('wrong code', {
      extensions: { code: 'INVALID_INPUT', details: { subcode: 'VERSION_MISMATCH' } },
    });
    expect(isStaleVersionError(mismatched)).toBe(false);
  });

  it('reads the code and subcode from carrier extensions when the GraphQL error list is empty or bare', () => {
    expect(
      isStaleVersionError({
        graphQLErrors: [],
        extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
      }),
    ).toBe(true);
    expect(
      isStaleVersionError({
        graphQLErrors: [{ message: 'version condition failed' }],
        extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
      }),
    ).toBe(true);
  });

  it('finds a subcode in a later details slot when an earlier slot has none', () => {
    const split = {
      errors: [
        {
          message: 'budget exceeded',
          errorInfo: { errorCode: 'CONFLICT', details: { plannedActions: 95 } },
          extensions: { details: { subcode: 'OPERATION_TOO_LARGE' } },
        },
      ],
    };
    expect(isOversizedWriteError(split)).toBe(true);
    expect(isStaleVersionError(split)).toBe(false);
  });

  it('ignores subcodes that are not authorized for the carried code', () => {
    const mismatched = {
      errors: [
        {
          message: 'cannot create',
          errorInfo: {
            errorCode: 'CONFLICT',
            details: { subcode: 'DUPLICATE_UNIT_METADATA' },
          },
        },
      ],
    };
    expect(isDuplicateUnitError(mismatched)).toBe(false);

    const unknownSubcode = {
      errors: [
        {
          message: 'budget exceeded',
          errorInfo: {
            errorCode: 'CONFLICT',
            details: { subcode: 'INTERNAL_DIAGNOSTIC' },
          },
        },
      ],
    };
    expect(isOversizedWriteError(unknownSubcode)).toBe(false);
  });

  it('reads the sentence fallback from the nested GraphQL message', () => {
    const nested = {
      graphQLErrors: [
        {
          message: 'This request is too large for one atomic write. Split it into smaller independent requests.',
          extensions: { code: 'CONFLICT' },
        },
      ],
    };
    expect(isOversizedWriteError(nested)).toBe(true);
    expect(isStaleVersionError(nested)).toBe(false);
  });

  it('pairs code and subcode per candidate instead of synthesizing across candidates', () => {
    const splitCarrier = {
      graphQLErrors: [{ message: 'conflict', extensions: { code: 'CONFLICT' } }],
      extensions: { errorCode: 'INVALID_INPUT', details: { subcode: 'DUPLICATE_UNIT_METADATA' } },
    };
    expect(isDuplicateUnitError(splitCarrier)).toBe(true);

    const synthesized = {
      graphQLErrors: [{ message: 'conflict', extensions: { code: 'CONFLICT' } }],
      extensions: { errorCode: 'INVALID_INPUT', details: { subcode: 'OPERATION_TOO_LARGE' } },
    };
    expect(isOversizedWriteError(synthesized)).toBe(false);
  });

  it('does not let an empty-string subcode shadow a later real one', () => {
    const shadowed = {
      errors: [
        {
          message: 'budget exceeded',
          errorInfo: { errorCode: 'CONFLICT', details: { subcode: '' } },
          extensions: { details: { subcode: 'OPERATION_TOO_LARGE' } },
        },
      ],
    };
    expect(isOversizedWriteError(shadowed)).toBe(true);
    expect(isStaleVersionError(shadowed)).toBe(false);
  });

  it('authorizes subcodes per details slot instead of merging first-wins', () => {
    const shadowed = {
      errors: [
        {
          message: 'budget exceeded',
          errorInfo: { errorCode: 'CONFLICT', details: { subcode: 'INTERNAL_DIAGNOSTIC' } },
          extensions: { details: { subcode: 'OPERATION_TOO_LARGE' } },
        },
      ],
    };
    expect(isOversizedWriteError(shadowed)).toBe(true);
    expect(isStaleVersionError(shadowed)).toBe(false);
  });

  it('finds an authorized pair on a later GraphQL error entry', () => {
    const multi = {
      graphQLErrors: [
        { message: 'generic failure', extensions: { code: 'CONFLICT' } },
        {
          message: 'budget exceeded',
          extensions: { code: 'CONFLICT', details: { subcode: 'OPERATION_TOO_LARGE' } },
        },
      ],
    };
    expect(isOversizedWriteError(multi)).toBe(true);
    expect(isStaleVersionError(multi)).toBe(false);
  });

  it('reads the sentence fallback from a bare carrier message', () => {
    const bare = {
      message: 'This request is too large for one atomic write. Split it into smaller independent requests.',
      extensions: { code: 'CONFLICT' },
    };
    expect(isOversizedWriteError(bare)).toBe(true);
    expect(isStaleVersionError(bare)).toBe(false);
  });

  it('does not classify a coherent carrier pair as both duplicate and stale', () => {
    const splitCarrierCodes = {
      graphQLErrors: [{ message: 'conflict', extensions: { code: 'CONFLICT' } }],
      extensions: { errorCode: 'INVALID_INPUT', details: { subcode: 'DUPLICATE_UNIT_METADATA' } },
    };
    expect(isDuplicateUnitError(splitCarrierCodes)).toBe(true);
    expect(isStaleVersionError(splitCarrierCodes)).toBe(false);
  });

  it('answers an error that carries a code and no sentence at all', () => {
    expect(isOversizedWriteError({ extensions: { code: 'CONFLICT' } })).toBe(false);
  });

  it('extracts nested Apollo v4 GraphQL messages in describeWriteFailure', () => {
    const withoutTopLevel = {
      errors: [{ message: 'Nested failure detail', extensions: { code: 'SOMETHING_NEW' } }],
    };
    expect(describeWriteFailure(withoutTopLevel, 'fallback', {}, [])).toBe('Nested failure detail');

    const withDifferentWrapper = {
      message: 'Response not successful',
      errors: [{ message: 'Nested failure detail', extensions: { code: 'SOMETHING_NEW' } }],
    };
    expect(describeWriteFailure(withDifferentWrapper, 'fallback', {}, [])).toBe('Nested failure detail');
  });
});

describe('identity settled/complete matrix', () => {
  const settled = { loading: false, data: {} };
  it('is unsettled while loading without data, settled with cached data', () => {
    expect(isIdentitySettled({ loading: true }, settled)).toBe(false);
    expect(isIdentitySettled({ loading: true, data: {} }, settled)).toBe(true);
    expect(isIdentitySettled(settled, settled)).toBe(true);
  });
  it('is incomplete only on error without data', () => {
    expect(isIdentityComplete({ loading: false, error: new Error('x') }, settled)).toBe(false);
    expect(isIdentityComplete({ loading: false, error: new Error('x'), data: {} }, settled)).toBe(true);
    expect(isIdentityComplete(settled, { loading: false, error: new Error('x'), data: {} })).toBe(true);
    expect(isIdentityComplete(settled, settled)).toBe(true);
  });
});
