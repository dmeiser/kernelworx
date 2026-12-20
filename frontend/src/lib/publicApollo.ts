import {
  ApolloClient,
  InMemoryCache,
  createHttpLink,
  ApolloLink,
  type DefaultContext,
  type ErrorLike,
} from '@apollo/client';
import { ErrorLink } from '@apollo/client/link/error';
import { CombinedGraphQLErrors } from '@apollo/client/errors';
import { setContext } from '@apollo/client/link/context';
import type { GraphQLFormattedError } from 'graphql';
import { extractErrorCode } from './errorCodes';
import type { GraphQLErrorExtensions } from './errorCodes';

export { mapErrorCodeToMessage } from './errorCodes';

const httpLink = createHttpLink({
  uri: import.meta.env.VITE_APPSYNC_ENDPOINT ?? '/graphql',
});

const apiKeyLink = setContext(async (_prevContext: DefaultContext) => {
  const apiKey = import.meta.env.VITE_APPSYNC_API_KEY;
  if (!apiKey) {
    throw new Error('VITE_APPSYNC_API_KEY is not defined');
  }
  return {
    headers: {
      ..._prevContext.headers,
      'x-api-key': apiKey,
    },
  };
});

interface GraphQLErrorWithExtensions extends GraphQLFormattedError {
  extensions?: GraphQLErrorExtensions;
}

const processGraphQLError = (err: GraphQLFormattedError): void => {
  const typedErr = err as GraphQLErrorWithExtensions;
  const { message, locations, path, extensions } = typedErr;
  const errorCode = extractErrorCode(extensions);

  if (import.meta.env.DEV) {
    console.error(`[GraphQL error]: Message: ${message}, Code: ${errorCode}, Location: ${locations}, Path: ${path}`);
  }
};

const processNetworkError = (networkError: ErrorLike): void => {
  if (import.meta.env.DEV) {
    console.error(`[Network/Error]: ${networkError.message}`);
  }
};

export const handlePublicApolloError = ({ error }: ErrorLink.ErrorHandlerOptions) => {
  if (CombinedGraphQLErrors.is(error)) {
    error.errors.forEach((err) => processGraphQLError(err));
  } else {
    processNetworkError(error as ErrorLike);
  }
};

const errorLink = new ErrorLink(handlePublicApolloError);

export const publicApolloClient = new ApolloClient({
  link: ApolloLink.from([errorLink, apiKeyLink, httpLink]),
  cache: new InMemoryCache({
    typePolicies: {
      Query: {
        fields: {},
      },
    },
  }),
  defaultOptions: {
    watchQuery: {
      fetchPolicy: 'cache-first',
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
