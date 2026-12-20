export interface GraphQLErrorEvent {
  errorCode: string;
  message: string;
  operation: string;
}

export function setupGraphQLErrorListener(onError: (error: GraphQLErrorEvent) => void): () => void {
  const handler = (event: Event) => {
    const customEvent = event as CustomEvent<GraphQLErrorEvent>;
    onError(customEvent.detail);
  };

  window.addEventListener('graphql-error', handler);

  return () => {
    window.removeEventListener('graphql-error', handler);
  };
}
