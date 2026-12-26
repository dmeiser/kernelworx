export interface GraphQLErrorEvent {
  errorCode: string;
  message: string;
  operation: string;
  reloadRequired?: boolean;
}

export const STALE_CLIENT_MESSAGE = 'The app has been updated. Please reload the page to continue.';
export const FIELD_UNDEFINED_ERROR_CODE = 'FieldUndefined';

const FIELD_UNDEFINED_PATTERN =
  /Validation error of type FieldUndefined:\s*Field\s+'[^']+'\s+in\s+type\s+'[^']+'\s+is\s+undefined/i;

export function isSchemaValidationError(message: string | undefined, errorCode?: string | undefined): boolean {
  if (errorCode === FIELD_UNDEFINED_ERROR_CODE) return true;
  return typeof message === 'string' && FIELD_UNDEFINED_PATTERN.test(message);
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
