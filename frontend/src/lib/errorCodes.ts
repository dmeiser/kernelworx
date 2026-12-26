export interface GraphQLErrorExtensions {
  errorCode?: string;
  code?: string;
  errorType?: string;
  [key: string]: unknown;
}

export const extractErrorCode = (extensions: GraphQLErrorExtensions | undefined): string | undefined => {
  if (!extensions) {
    return undefined;
  }
  for (const key of ['errorCode', 'code', 'errorType'] as const) {
    const value = extensions[key];
    if (typeof value === 'string' && value !== '') {
      return value;
    }
  }
  return undefined;
};

export function mapErrorCodeToMessage(errorCode: string | undefined, defaultMessage: string): string {
  if (!errorCode) return defaultMessage;

  const errorMessages: Record<string, string> = {
    FORBIDDEN: 'You do not have permission to perform this action.',
    UNAUTHORIZED: 'Please sign in to continue.',

    VALIDATION_ERROR: 'Please check your input and try again.',
    INVALID_INPUT: 'Invalid input provided.',

    NOT_FOUND: 'The requested resource was not found.',
    PROFILE_NOT_FOUND: 'Profile not found.',
    CAMPAIGN_NOT_FOUND: 'Campaign not found.',
    ORDER_NOT_FOUND: 'Order not found.',

    ALREADY_EXISTS: 'This item already exists.',
    DUPLICATE_ENTRY: 'A duplicate entry was detected.',
    RESOURCE_BUSY: 'This operation could not be completed right now. Please try again.',
    CONFLICT: 'The operation conflicts with the current state. Please refresh and try again.',

    INVITE_EXPIRED: 'This invite code has expired.',
    INVITE_NOT_FOUND: 'Invalid invite code.',
    ALREADY_SHARED: 'This profile is already shared with this user.',

    PUBLIC_ORDER_LIMIT_EXCEEDED: 'This campaign has reached its public order limit.',
    RATE_LIMIT_EXCEEDED: 'Too many attempts. Please try again later.',
    CAMPAIGN_LOCKED: 'This campaign is locked and cannot be modified.',
    ORDER_ALREADY_DELETED: 'This order has already been deleted.',

    INTERNAL_ERROR: 'An internal error occurred. Please try again.',
    SERVICE_UNAVAILABLE: 'Service temporarily unavailable. Please try again later.',
  };

  return errorMessages[errorCode] || defaultMessage;
}
