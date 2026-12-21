import type { GraphQLFormattedError } from 'graphql';
import { extractErrorCode, type GraphQLErrorExtensions } from './errorCodes';

export interface ApolloLikeError extends Error {
  graphQLErrors?: ReadonlyArray<GraphQLFormattedError>;
  errors?: ReadonlyArray<GraphQLFormattedError>;
  networkError?: Error | null;
}

function graphqlErrorsOf(error: ApolloLikeError): ReadonlyArray<GraphQLFormattedError> {
  if (Array.isArray(error.errors) && error.errors.length > 0) {
    return error.errors;
  }
  return Array.isArray(error.graphQLErrors) ? error.graphQLErrors : [];
}

export type Result<T, E = string> = { ok: true; data: T } | { ok: false; error: E };

export function ok<T>(data: T): Result<T, never> {
  return { ok: true, data };
}

export function err<E>(error: E): Result<never, E> {
  return { ok: false, error };
}

// eslint-disable-next-line complexity
export function getErrorMessage(
  error: ApolloLikeError | Error | unknown,
  defaultMessage = 'An error occurred',
): string {
  if (!error) {
    return defaultMessage;
  }

  if (isApolloLikeError(error)) {
    const gqlErrors = graphqlErrorsOf(error);
    if (gqlErrors.length > 0) {
      return gqlErrors[0].message || defaultMessage;
    }

    if (error.networkError) {
      return 'Network error. Please check your connection and try again.';
    }

    if (error.message) {
      if (error.message.includes('Network request failed')) {
        return 'Network error. Please check your connection and try again.';
      }
      return error.message;
    }
  }

  if (error instanceof Error) {
    return error.message || defaultMessage;
  }

  if (typeof error === 'string') {
    return error;
  }

  return defaultMessage;
}

export function isApolloLikeError(error: unknown): error is ApolloLikeError {
  if (error === null || typeof error !== 'object') {
    return false;
  }
  const candidate = error as ApolloLikeError;
  return Array.isArray(candidate.errors) || Array.isArray(candidate.graphQLErrors);
}

interface StructuredGraphQLError extends GraphQLFormattedError {
  errorType?: unknown;
  errorInfo?: { errorCode?: unknown; details?: unknown } | null;
}

function isStructuredErrorCandidate(error: StructuredGraphQLError): boolean {
  return error.errorInfo !== undefined || error.extensions !== undefined || error.errorType !== undefined;
}

function firstStructuredError(error: unknown): StructuredGraphQLError | undefined {
  if (error === null || typeof error !== 'object') {
    return undefined;
  }
  if (isApolloLikeError(error)) {
    return graphqlErrorsOf(error)[0] as StructuredGraphQLError | undefined;
  }
  const candidate = error as StructuredGraphQLError;
  return isStructuredErrorCandidate(candidate) ? candidate : undefined;
}

function asRecord(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

function firstNonEmptyString(values: ReadonlyArray<unknown>): string | undefined {
  for (const value of values) {
    if (typeof value === 'string' && value !== '') {
      return value;
    }
  }
  return undefined;
}

function structuredErrorCode(firstError: StructuredGraphQLError): string | undefined {
  const extensions = asRecord(firstError.extensions);
  return firstNonEmptyString([
    asRecord(firstError.errorInfo)?.errorCode,
    asRecord(extensions?.errorInfo)?.errorCode,
    firstError.errorType,
  ]);
}

export function getErrorCode(error: ApolloLikeError | unknown): string | undefined {
  const firstError = firstStructuredError(error);
  if (!firstError) {
    return undefined;
  }
  return structuredErrorCode(firstError) ?? extractErrorCode(firstError.extensions as GraphQLErrorExtensions | undefined);
}

const AUTHORIZED_DETAIL_KEYS = ['subcode', 'plannedActions', 'maxActions', 'reduction'] as const;

function authorizedDetails(details: Record<string, unknown>): Record<string, unknown> | undefined {
  const safe: Record<string, unknown> = {};
  for (const key of AUTHORIZED_DETAIL_KEYS) {
    if (details[key] !== undefined) {
      safe[key] = details[key];
    }
  }
  return Object.keys(safe).length > 0 ? safe : undefined;
}

function firstRecord(values: ReadonlyArray<unknown>): Record<string, unknown> | undefined {
  for (const value of values) {
    const record = asRecord(value);
    if (record) {
      return record;
    }
  }
  return undefined;
}

function detailsFrom(info: unknown): Record<string, unknown> | undefined {
  const record = asRecord(info);
  return record ? asRecord(record.details) : undefined;
}

function rawErrorDetails(firstError: StructuredGraphQLError): Record<string, unknown> | undefined {
  const extensions = asRecord(firstError.extensions);
  return firstRecord([
    detailsFrom(firstError.errorInfo),
    detailsFrom(asRecord(extensions?.errorInfo)),
    extensions?.details,
  ]);
}

function getErrorDetails(error: ApolloLikeError | unknown): Record<string, unknown> | undefined {
  const firstError = firstStructuredError(error);
  if (!firstError) {
    return undefined;
  }
  const details = rawErrorDetails(firstError);
  return details ? authorizedDetails(details) : undefined;
}

export function getErrorSubcode(error: ApolloLikeError | unknown): string | undefined {
  const subcode = getErrorDetails(error)?.subcode;
  return typeof subcode === 'string' ? subcode : undefined;
}

export function isAuthError(error: ApolloLikeError | unknown): boolean {
  const code = getErrorCode(error);
  return code === 'UNAUTHORIZED' || code === 'UNAUTHENTICATED';
}

export function isForbiddenError(error: ApolloLikeError | unknown): boolean {
  const code = getErrorCode(error);
  return code === 'FORBIDDEN';
}

export function isNotFoundError(error: ApolloLikeError | unknown): boolean {
  const code = getErrorCode(error);
  return (
    code === 'NOT_FOUND' || code === 'PROFILE_NOT_FOUND' || code === 'CAMPAIGN_NOT_FOUND' || code === 'ORDER_NOT_FOUND'
  );
}

export function isValidationError(error: ApolloLikeError | unknown): boolean {
  const code = getErrorCode(error);
  return code === 'VALIDATION_ERROR' || code === 'INVALID_INPUT';
}

export const PUBLIC_CHECKOUT_GENERIC_ERROR = 'Something went wrong while placing your order. Please try again.';

export const PUBLIC_CHECKOUT_NETWORK_ERROR = 'We could not reach the server. Check your connection and try again.';

const PUBLIC_PRESERVED_MESSAGE_CODES = new Set(['INVALID_INPUT']);

const PUBLIC_CHECKOUT_ERROR_MESSAGES: Record<string, string> = {
  NOT_FOUND: 'This order link is no longer available.',
  CAMPAIGN_NOT_FOUND: 'This order link is no longer available.',
  ORDER_NOT_FOUND: 'This order link is no longer available.',
  FORBIDDEN: 'This order link is no longer available.',
  UNAUTHORIZED: 'This order link is no longer available.',
  UNAUTHENTICATED: 'This order link is no longer available.',
  PUBLIC_ORDER_LIMIT_EXCEEDED: 'This campaign has reached its public order limit.',
  RESOURCE_BUSY: 'The order could not be placed right now. Please try again.',
  CONFLICT: 'The order could not be placed right now. Please try again.',
  ConflictException: 'The order could not be placed right now. Please try again.',
  SERVICE_UNAVAILABLE: 'The service is temporarily unavailable. Please try again later.',
};

const INFRASTRUCTURE_MESSAGE_PATTERN =
  /dynamodb|conditionalcheck|resourceinuse|throttl|accessdenied|amazonaws|\.amazon\.|internal server error|an error occurred \(|cannot deserialize|unmarshalling|stack trace|traceback/i;

export function isBuyerFacingMessage(message: string): boolean {
  const trimmed = message.trim();
  if (!trimmed || trimmed.length > 500) return false;
  return !INFRASTRUCTURE_MESSAGE_PATTERN.test(trimmed);
}

function isNetworkFailure(error: unknown): boolean {
  if (isApolloLikeError(error) && error.networkError) return true;
  return error instanceof Error && /network request failed|failed to fetch/i.test(error.message);
}

function preserveServerMessage(code: string | undefined, message: string): boolean {
  return code !== undefined && PUBLIC_PRESERVED_MESSAGE_CODES.has(code) && isBuyerFacingMessage(message);
}

export function mapPublicSubmissionErrorMessage(error: unknown): string {
  if (isNetworkFailure(error)) return PUBLIC_CHECKOUT_NETWORK_ERROR;
  const code = getErrorCode(error);
  const message = getErrorMessage(error, '');
  if (preserveServerMessage(code, message)) return message.trim();
  return (code !== undefined ? PUBLIC_CHECKOUT_ERROR_MESSAGES[code] : undefined) ?? PUBLIC_CHECKOUT_GENERIC_ERROR;
}

// eslint-disable-next-line complexity
export function formatDate(dateString: string | null | undefined, format: 'short' | 'long' | 'iso' = 'short'): string {
  if (!dateString) {
    return '';
  }

  try {
    const date = new Date(dateString);
    if (isNaN(date.getTime())) {
      return '';
    }

    switch (format) {
      case 'iso':
        return date.toISOString().split('T')[0];
      case 'long':
        return date.toLocaleDateString('en-US', {
          weekday: 'long',
          year: 'numeric',
          month: 'long',
          day: 'numeric',
        });
      case 'short':
      default:
        return date.toLocaleDateString('en-US', {
          year: 'numeric',
          month: 'short',
          day: 'numeric',
        });
    }
  } catch {
    return '';
  }
}

const currencyFormatters = new Map<string, Intl.NumberFormat>();

function currencyFormatterFor(currency: string): Intl.NumberFormat {
  const existing = currencyFormatters.get(currency);
  if (existing) {
    return existing;
  }
  const formatter = new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  currencyFormatters.set(currency, formatter);
  return formatter;
}

export function formatCurrency(amount: number | null | undefined, currency = 'USD'): string {
  if (amount === null || amount === undefined) {
    return '$0.00';
  }

  return currencyFormatterFor(currency).format(amount);
}

export function formatPhoneNumber(phone: string | undefined): string {
  if (!phone) {
    return '—';
  }

  const digits = phone.replace(/\D/g, '');
  if (digits.length === 11 && digits.startsWith('1')) {
    return `(${digits.slice(1, 4)}) ${digits.slice(4, 7)}-${digits.slice(7, 11)}`;
  }
  if (digits.length === 10) {
    return `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6, 10)}`;
  }
  return phone;
}

// eslint-disable-next-line complexity
export function parseNumber(value: unknown, defaultValue = 0): number {
  if (typeof value === 'number' && !isNaN(value)) {
    return value;
  }

  if (typeof value === 'string') {
    const parsed = parseFloat(value);
    if (!isNaN(parsed)) {
      return parsed;
    }
  }

  return defaultValue;
}

// eslint-disable-next-line complexity
export function parseInt(value: unknown, defaultValue = 0): number {
  if (typeof value === 'number' && !isNaN(value)) {
    return Math.floor(value);
  }

  if (typeof value === 'string') {
    const parsed = Number.parseInt(value, 10);
    if (!isNaN(parsed)) {
      return parsed;
    }
  }

  return defaultValue;
}
