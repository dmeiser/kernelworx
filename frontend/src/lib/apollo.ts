import {
  ApolloClient,
  InMemoryCache,
  createHttpLink,
  ApolloLink,
  type DefaultContext,
  type Operation,
  type ErrorLike,
} from '@apollo/client';
import { setContext } from '@apollo/client/link/context';
import { ErrorLink } from '@apollo/client/link/error';
import { CombinedGraphQLErrors, CombinedProtocolErrors, ServerError } from '@apollo/client/errors';
import type { GraphQLFormattedError } from 'graphql';
import { fetchAuthSession } from 'aws-amplify/auth';
import { isMfaRequiredError, MFA_REQUIRED_ERROR_CODE } from './mfaErrors';
import { mapErrorCodeToMessage as mapSharedErrorCodeToMessage } from './errorCodes';
import { getErrorCode } from './api-utils';
import { isSchemaValidationError } from './graphql-error-handler';
import type { GraphQLErrorExtensions } from './errorCodes';

const httpLink = createHttpLink({
  uri: import.meta.env.VITE_APPSYNC_ENDPOINT ?? '/graphql',
});

type AuthHeadersContext = DefaultContext & { headers?: Record<string, string> };

export const getAuthContext = async (_operation: Operation, prevContext: AuthHeadersContext) => {
  const session = await fetchAuthSession();
  const token = session.tokens?.idToken?.toString();

  if (!token) {
    throw new Error('No valid auth token available');
  }

  return {
    headers: {
      ...prevContext.headers,
      Authorization: `Bearer ${token}`,
    },
  };
};

const authLink = setContext(
  getAuthContext as (
    request: unknown,
    previousContext: Record<string, unknown>,
  ) => Promise<{ headers: Record<string, string> }>,
);

interface GraphQLErrorWithExtensions extends GraphQLFormattedError {
  extensions?: GraphQLErrorExtensions;
}

const dispatchMfaRequiredEvent = (operationName: string | undefined): void => {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(
      new CustomEvent('mfa-required', {
        detail: {
          errorCode: MFA_REQUIRED_ERROR_CODE,
          message: 'MFA required',
          operation: operationName,
        },
      }),
    );
  }
};

const dispatchGraphQLErrorEvent = (
  errorCode: string | undefined,
  message: string,
  operationName: string | undefined,
  reloadRequired?: boolean,
): void => {
  if (typeof window !== 'undefined') {
    const detail = reloadRequired
      ? { errorCode, message, operation: operationName, reloadRequired: true }
      : { errorCode, message, operation: operationName };
    window.dispatchEvent(new CustomEvent('graphql-error', { detail }));
  }
};

const shouldSuppressErrorToast = (operation: Operation, errorCode: string | undefined): boolean =>
  operation.getContext?.()?.suppressErrorToast === true && errorCode === 'FORBIDDEN';

const resolveGraphQLErrorToast = (
  errorCode: string | undefined,
  message: string,
): { message: string; reloadRequired: boolean } =>
  isSchemaValidationError(message, errorCode)
    ? { message, reloadRequired: true }
    : { message: mapErrorCodeToMessage(errorCode, message), reloadRequired: false };

const processGraphQLError = (err: GraphQLFormattedError, operation: Operation): void => {
  const typedErr = err as GraphQLErrorWithExtensions;
  const { message, locations, path } = typedErr;
  // Use the same getErrorCode reader as SaleDialog's isForbiddenError so toast
  // suppression and the free-text fallback agree across AppSync error shapes.
  const errorCode = getErrorCode({ errors: [typedErr] });
  const operationName = operation.operationName;

  if (import.meta.env.DEV) {
    console.error(`[GraphQL error]: Message: ${message}, Code: ${errorCode}, Location: ${locations}, Path: ${path}`);
  }

  if (isMfaRequiredError(typedErr)) {
    dispatchMfaRequiredEvent(operationName);
  }

  // Only an expected FORBIDDEN refusal on an opt-out read skips the toast; logging,
  // MFA handling, and network/5xx errors still run.
  if (shouldSuppressErrorToast(operation, errorCode)) return;

  const toast = resolveGraphQLErrorToast(errorCode, message);
  dispatchGraphQLErrorEvent(errorCode, toast.message, operationName, toast.reloadRequired);
};

const processNetworkError = (networkError: ErrorLike, operationName: string | undefined): void => {
  if (import.meta.env.DEV) {
    console.error(`[Network/Error]: ${networkError.message}`);
  }

  if (isMfaRequiredError(networkError)) {
    dispatchMfaRequiredEvent(operationName);
  }

  dispatchGraphQLErrorEvent(
    'NETWORK_ERROR',
    'Network error. Please check your connection and try again.',
    operationName,
  );
};

const operationAbortSignal = (operation: Operation): AbortSignal | undefined => {
  if (typeof operation.getContext !== 'function') return undefined;
  const fetchOptions = operation.getContext()?.fetchOptions as { signal?: AbortSignal } | undefined;
  return fetchOptions ? fetchOptions.signal : undefined;
};

const isAbortError = (error: unknown): boolean =>
  typeof error === 'object' && error !== null && (error as { name?: unknown }).name === 'AbortError';

const isAbortedOperation = (operation: Operation, error: unknown): boolean => {
  const signal = operationAbortSignal(operation);
  return (signal !== undefined && signal.aborted) || isAbortError(error);
};

const isErrorPayload = (value: unknown): value is { errors: ReadonlyArray<GraphQLFormattedError> } =>
  typeof value === 'object' && value !== null && Array.isArray((value as { errors?: unknown }).errors);

const parseServerErrorBodyErrors = (bodyText: string): ReadonlyArray<GraphQLFormattedError> => {
  try {
    const parsed: unknown = JSON.parse(bodyText);
    return isErrorPayload(parsed) ? parsed.errors : [];
  } catch {
    return [];
  }
};

const extractNonGraphQLErrorItems = (error: unknown): ReadonlyArray<GraphQLFormattedError> => {
  if (CombinedProtocolErrors.is(error)) return error.errors;
  if (ServerError.is(error)) return parseServerErrorBodyErrors(error.bodyText);
  return [];
};

const isEmbeddedSchemaValidationError = (err: unknown): err is GraphQLErrorWithExtensions => {
  if (typeof err !== 'object' || err === null) return false;
  const typedErr = err as GraphQLErrorWithExtensions;
  return isSchemaValidationError(typedErr.message, getErrorCode({ errors: [typedErr] }));
};

export const handleApolloError = ({ operation, error }: ErrorLink.ErrorHandlerOptions) => {
  if (isAbortedOperation(operation, error)) return;
  if (CombinedGraphQLErrors.is(error)) {
    error.errors.forEach((err) => processGraphQLError(err, operation));
    return;
  }
  const schemaErrors = extractNonGraphQLErrorItems(error).filter(isEmbeddedSchemaValidationError);
  if (schemaErrors.length > 0) {
    schemaErrors.forEach((err) => processGraphQLError(err, operation));
    return;
  }
  processNetworkError(error as ErrorLike, operation.operationName);
};

const errorLink = new ErrorLink(handleApolloError);

export function mapErrorCodeToMessage(errorCode: string | undefined, defaultMessage: string): string {
  if (defaultMessage === 'MFA required') return 'MFA required';
  if (errorCode === MFA_REQUIRED_ERROR_CODE) return 'MFA required';
  return mapSharedErrorCodeToMessage(errorCode, defaultMessage);
}

export const apolloClient = new ApolloClient({
  link: ApolloLink.from([errorLink, authLink, httpLink]),
  cache: new InMemoryCache({
    typePolicies: {
      Query: {
        fields: {
          listMyProfiles: {
            /* v8 ignore next 3 -- Apollo internal merge callback */
            merge(_existing, incoming) {
              return incoming;
            },
          },
          listMyShares: {
            /* v8 ignore next 3 -- Apollo internal merge callback */
            merge(_existing, incoming) {
              return incoming;
            },
          },
          listCampaignsByProfile: {
            /* v8 ignore next 3 -- Apollo internal merge callback */
            merge(_existing, incoming) {
              return incoming;
            },
          },
          listOrdersByCampaign: {
            /* v8 ignore next 3 -- Apollo internal merge callback */
            merge(_existing, incoming) {
              return incoming;
            },
          },
        },
      },
    },
  }),
  defaultOptions: {
    watchQuery: {
      fetchPolicy: 'cache-and-network',
      errorPolicy: 'all',
    },
    query: {
      fetchPolicy: 'cache-first',
      errorPolicy: 'all',
    },
    mutate: {
      errorPolicy: 'none',
    },
  } as unknown as NonNullable<ConstructorParameters<typeof ApolloClient>[0]['defaultOptions']>,
});
