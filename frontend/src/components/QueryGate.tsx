import React, { type ReactNode } from 'react';

export interface GateQuery {
  loading: boolean;
  data?: unknown;
  error?: unknown;
}

interface QueryGateProps {
  query: GateQuery;
  loading: ReactNode;
  failure: ReactNode;
  children: ReactNode;
}

export const QueryGate: React.FC<QueryGateProps> = ({ query, loading, failure, children }) => {
  if (query.loading && !query.data) return <>{loading}</>;
  if (!query.data) return <>{failure}</>;
  return <>{children}</>;
};
