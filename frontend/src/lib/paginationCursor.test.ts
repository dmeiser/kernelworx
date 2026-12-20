import { describe, expect, it } from 'vitest';
import { claimNextCursor } from './paginationCursor';

describe('claimNextCursor', () => {
  it('accepts a non-empty unseen cursor and records it', () => {
    const seen = new Set<string>();

    expect(claimNextCursor('cursor-1', null, seen)).toEqual({ ok: true, cursor: 'cursor-1' });
    expect(seen.has('cursor-1')).toBe(true);
  });

  it('rejects null, undefined, empty, and non-string cursors as no-cursor', () => {
    const seen = new Set<string>();

    for (const invalid of [null, undefined, '', 42, {}]) {
      expect(claimNextCursor(invalid, 'cursor-1', seen)).toEqual({ ok: false, reason: 'no-cursor' });
    }
    expect(seen.size).toBe(0);
  });

  it('rejects immediate self-loops as stalled-cursor', () => {
    const seen = new Set<string>();

    expect(claimNextCursor('cursor-1', 'cursor-1', seen)).toEqual({ ok: false, reason: 'stalled-cursor' });
  });

  it('rejects multi-step cycles as stalled-cursor', () => {
    const seen = new Set<string>();

    expect(claimNextCursor('cursor-1', null, seen)).toEqual({ ok: true, cursor: 'cursor-1' });
    expect(claimNextCursor('cursor-2', 'cursor-1', seen)).toEqual({ ok: true, cursor: 'cursor-2' });
    expect(claimNextCursor('cursor-1', 'cursor-2', seen)).toEqual({ ok: false, reason: 'stalled-cursor' });
  });
});
