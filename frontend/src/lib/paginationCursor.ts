export type NextCursorResult =
  | { ok: true; cursor: string }
  | { ok: false; reason: 'no-cursor' | 'stalled-cursor' };

/**
 * Validate a continuation cursor and record it in `seenCursors`.
 *
 * Rejects missing, empty, or non-string cursors as `no-cursor`, and rejects
 * immediate self-loops or any previously visited cursor as `stalled-cursor`.
 */
export function claimNextCursor(
  endCursor: unknown,
  currentCursor: string | null,
  seenCursors: Set<string>,
): NextCursorResult {
  if (typeof endCursor !== 'string' || endCursor.length === 0) {
    return { ok: false, reason: 'no-cursor' };
  }
  if (endCursor === currentCursor || seenCursors.has(endCursor)) {
    return { ok: false, reason: 'stalled-cursor' };
  }
  seenCursors.add(endCursor);
  return { ok: true, cursor: endCursor };
}
