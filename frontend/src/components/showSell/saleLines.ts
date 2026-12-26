import type { GqlGetUnitCampaignCatalogQuery, GqlShowAndSellSaleFieldsFragment } from '../../types/graphql-generated';

export type CatalogProduct = NonNullable<GqlGetUnitCampaignCatalogQuery['unitCampaignCatalog']>['products'][number];

export interface LineRowDraft {
  lineItemId: string | null;
  productId: string;
  immediateQty: string;
  weOweQty: string;
}

export const emptyLineRow = (): LineRowDraft => ({ lineItemId: null, productId: '', immediateQty: '', weOweQty: '' });

export function linesOf(sale: GqlShowAndSellSaleFieldsFragment): LineRowDraft[] {
  return sale.lineItems.map((line) => ({
    lineItemId: line.lineItemId,
    productId: line.productId,
    immediateQty: String(line.immediateQty),
    weOweQty: String(line.weOweQty),
  }));
}

export function lineProductOptions(
  products: readonly CatalogProduct[],
  rows: readonly LineRowDraft[],
): { productId: string; productName: string }[] {
  const options = products.map((product) => ({ productId: product.productId, productName: product.productName }));
  for (const row of rows) {
    if (row.productId !== '' && !options.some((option) => option.productId === row.productId)) {
      options.push({ productId: row.productId, productName: row.productId });
    }
  }
  return options;
}
