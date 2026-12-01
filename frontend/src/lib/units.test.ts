/**
 * The error readers that decide which refusal a panel shows.
 *
 * Every versioned mutation answers `CONFLICT`, and the two reasons want opposite
 * answers: a stale version is answered by re-reading the row, an oversized write by
 * shrinking the request. The subcode is read where it exists and the server's sentence
 * is what works today, so both paths are pinned here rather than left to be inferred
 * from whatever a panel test happened to raise.
 */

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
    // A rejection with only an extension code has no message to match against. The
    // reader has to answer false rather than reach for a sentence that is not there.
    expect(isOversizedWriteError({ extensions: { code: 'CONFLICT' } })).toBe(false);
  });
});
