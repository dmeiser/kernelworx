import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { CampaignCatalogTable } from '../src/components/CampaignCatalogTable';

describe('CampaignCatalogTable', () => {
  it('formats dollar prices with thousands separators', () => {
    render(
      <CampaignCatalogTable
        catalog={{
          catalogId: 'CATALOG#1',
          catalogName: 'Fall Popcorn',
          products: [
            {
              productId: 'PROD#bulk',
              productName: 'Bulk Tin Case',
              description: 'Large order',
              price: 1234.56,
              sortOrder: 1,
            },
          ],
        }}
      />,
    );

    const row = screen.getByTestId('catalog-product-PROD#bulk');
    expect(within(row).getByText('$1,234.56')).toBeInTheDocument();
  });
});
