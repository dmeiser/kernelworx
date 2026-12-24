export type NextCursorResult =
  | { ok: true; cursor: string }
  | { ok: false; reason: 'no-cursor' | 'stalled-cursor' };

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
