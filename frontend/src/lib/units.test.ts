import { describe, expect, it } from 'vitest';
import { GraphQLError } from 'graphql';
import { isOversizedWriteError, isStaleVersionError } from './units';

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
    expect(isStaleVersionError(carried)).toBe(true);
  });

  it('falls back to the sentence the deployed resolver sends', () => {
    const sentence = new GraphQLError(
      'This request is too large for one atomic write. Split it into smaller independent requests.',
      { extensions: { code: 'CONFLICT' } },
    );
    expect(isOversizedWriteError(sentence)).toBe(true);
  });

  it('leaves a version conflict as a version conflict', () => {
    const stale = new GraphQLError('version condition failed', { extensions: { code: 'CONFLICT' } });
    expect(isOversizedWriteError(stale)).toBe(false);
    expect(isStaleVersionError(stale)).toBe(true);
  });

  it('answers an error that carries a code and no sentence at all', () => {
    expect(isOversizedWriteError({ extensions: { code: 'CONFLICT' } })).toBe(false);
  });
});
