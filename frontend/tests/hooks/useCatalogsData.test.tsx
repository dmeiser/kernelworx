import { describe, it, expect } from 'vitest';
import { renderHook } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import React from 'react';
import { useCatalogsData } from '../../src/hooks/useCatalogsData';
import { LIST_MANAGED_CATALOGS, LIST_MY_CATALOGS } from '../../src/lib/graphql';

describe('useCatalogsData', () => {
  it('initializes filter data from the catalog queries', () => {
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <MockedProvider
        mocks={[
          { request: { query: LIST_MANAGED_CATALOGS }, result: { data: { listManagedCatalogs: [] } } },
          { request: { query: LIST_MY_CATALOGS }, result: { data: { listMyCatalogs: [] } } },
        ]}
      >
        {children}
      </MockedProvider>
    );
    const { result } = renderHook(() => useCatalogsData(), { wrapper });
    expect(result.current.filteredPublicCatalogs).toEqual([]);
    expect(result.current.filteredMyCatalogs).toEqual([]);
  });
});
