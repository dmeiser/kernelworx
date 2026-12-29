/**
 * Client-neutral GraphQL error utilities.
 *
 * Shared by the authenticated Apollo client (`apollo.ts`) and the public
 * API-key client (`publicApollo.ts`) so both map server error codes to
 * user-facing messages the same way.
 */

/**
 * Error code extensions attached by the backend (see `ErrorCode` in
 * `src/utils/errors.py`; `extensions.code` and `extensions.errorType` are
 * the legacy/AppSync JS-resolver spellings).
 */
export interface GraphQLErrorExtensions {
  errorCode?: string;
  code?: string;
  errorType?: string;
  [key: string]: unknown;
}

/**
 * AppSync's own auth layer emits mixed-case errorTypes ("Unauthorized",
 * "UnauthorizedException"), unlike the backend's uppercase ErrorCode
 * vocabulary (`src/utils/errors.py`). Canonicalize exactly those two
 * spellings so auth errors get auth treatment (isAuthError, sign-in
 * guidance) no matter which layer emitted them. The match is exact: a
 * blanket case-fold would silently fold custom codes that differ only in
 * case into the canonical vocabulary and misclassify them.
 */
const APPSYNC_AUTH_ERROR_TYPES: ReadonlySet<string> = new Set(['Unauthorized', 'UnauthorizedException']);

/**
 * Canonicalize an error code against the backend vocabulary. Only the known
 * AppSync auth spellings are rewritten; every other code passes through
 * untouched (including UNKNOWN and the uppercase canonical forms).
 */
export function normalizeErrorCode(errorCode: string): string;
export function normalizeErrorCode(errorCode: string | undefined): string | undefined;
export function normalizeErrorCode(errorCode: string | undefined): string | undefined {
  if (errorCode !== undefined && APPSYNC_AUTH_ERROR_TYPES.has(errorCode)) {
    return 'UNAUTHORIZED';
  }
  return errorCode;
}

/**
 * Wording that betrays the stack rather than the user's problem: SDK
 * exception names, service endpoints, throttling verdicts. Even a code whose
 * message we preserve can carry one of these if a fault was re-wrapped as
 * that code. Named "buyer" for its SEC-11 origin (public checkout); the same
 * check guards preserved resolver messages on the authenticated global toast.
 */
const INFRASTRUCTURE_MESSAGE_PATTERN =
  /dynamodb|conditionalcheck|resourceinuse|throttl|accessdenied|amazonaws|\.amazon\.|internal server error|an error occurred \(|cannot deserialize|unmarshalling|stack trace|traceback/i;

/** Whether a server message is safe to show a user verbatim. */
export function isBuyerFacingMessage(message: string): boolean {
  const trimmed = message.trim();
  if (!trimmed || trimmed.length > 500) return false;
  return !INFRASTRUCTURE_MESSAGE_PATTERN.test(trimmed);
}

/**
 * Codes whose server message is a sentence our resolvers wrote on purpose, so
 * the mapping keeps it instead of flattening it to boilerplate:
 * - INVALID_INPUT carries field-level validation wording (the same rationale
 *   as the public checkout's preserved messages).
 * - CONFLICT names the state conflict the operation hit.
 * ConflictException (the #433 optimistic-lock conflict) is deliberately NOT
 * here: it keeps its existing pass-through behavior. The message is preserved
 * only when it is a non-empty, infrastructure-free sentence
 * (isBuyerFacingMessage); otherwise the curated fallback below shows.
 */
const PRESERVED_MESSAGE_FALLBACKS: Record<string, string> = {
  INVALID_INPUT: 'Invalid input provided.',
  CONFLICT: 'The operation conflicts with the current state. Please refresh and try again.',
};

/**
 * Map GraphQL error codes to user-friendly messages.
 */
export function mapErrorCodeToMessage(errorCode: string | undefined, defaultMessage: string): string {
  if (!errorCode) return defaultMessage;

  // Canonicalize AppSync's mixed-case auth spellings so the auth guidance
  // below matches errors from AppSync's own auth layer, not just the backend's.
  const code = normalizeErrorCode(errorCode);

  const errorMessages: Record<string, string> = {
    // Authorization errors
    FORBIDDEN: 'You do not have permission to perform this action.',
    UNAUTHORIZED: 'Please sign in to continue.',

    // Validation errors
    VALIDATION_ERROR: 'Please check your input and try again.',

    // Not found errors
    NOT_FOUND: 'The requested resource was not found.',
    PROFILE_NOT_FOUND: 'Profile not found.',
    CAMPAIGN_NOT_FOUND: 'Campaign not found.',
    ORDER_NOT_FOUND: 'Order not found.',

    // Conflict errors
    ALREADY_EXISTS: 'This item already exists.',
    DUPLICATE_ENTRY: 'A duplicate entry was detected.',
    RESOURCE_BUSY: 'This operation could not be completed right now. Please try again.',

    // Invite/sharing errors
    INVITE_EXPIRED: 'This invite code has expired.',
    INVITE_NOT_FOUND: 'Invalid invite code.',
    ALREADY_SHARED: 'This profile is already shared with this user.',

    // Campaign/order errors
    PUBLIC_ORDER_LIMIT_EXCEEDED: 'This campaign has reached its public order limit.',
    CAMPAIGN_LOCKED: 'This campaign is locked and cannot be modified.',
    ORDER_ALREADY_DELETED: 'This order has already been deleted.',

    // Generic errors
    INTERNAL_ERROR: 'An internal error occurred. Please try again.',
    SERVICE_UNAVAILABLE: 'Service temporarily unavailable. Please try again later.',
  };

  const curated = errorMessages[code];
  if (curated) return curated;

  const fallback = PRESERVED_MESSAGE_FALLBACKS[code];
  if (fallback !== undefined) {
    return isBuyerFacingMessage(defaultMessage) ? defaultMessage.trim() : fallback;
  }

  return defaultMessage;
}
