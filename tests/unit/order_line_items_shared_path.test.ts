import { vi, describe, test, expect, beforeEach } from 'vitest';

const calls = vi.hoisted(() => [] as Array<{ lineItems: any; catalog: any }>);

vi.mock('@aws-appsync/utils', () => {
  return {
    util: {
      autoId: () => 'TESTID',
      time: {
        nowISO8601: () => '2025-01-01T00:00:00.000Z',
        parseISO8601ToEpochMilliSeconds: (s: string) => {
          const iso = !s.endsWith('Z') && !s.includes('+') && s.lastIndexOf('-') <= 10 ? `${s}Z` : s;
          const ms = Date.parse(iso);
          return Number.isNaN(ms) ? null : ms;
        },
        epochMilliSecondsToISO8601: (ms: number) => new Date(ms).toISOString()
      },
      dynamodb: { toMapValues: (v: any) => v },
      error: (msg: string, type?: string) => {
        throw new Error(`${type}: ${msg}`);
      }
    }
  };
});

vi.mock(
  '../../tofu/application/appsync/js-resolvers/lib/line_items.js',
  async (importOriginal) => {
    const actual = await importOriginal<typeof import('../../tofu/application/appsync/js-resolvers/lib/line_items.js')>();
    return {
      ...actual,
      enrichLineItems: (lineItems: any, catalog: any) => {
        calls.push({ lineItems, catalog });
        return {
          enrichedLineItems: [
            {
              productId: 'FROM_SHARED_HELPER',
              productName: 'Stub product',
              quantity: 7,
              pricePerUnit: 1.11,
              subtotal: 7.77
            }
          ],
          totalAmountCents: 777
        };
      }
    };
  }
);

import * as createOrderFn from '../../tofu/application/appsync/js-resolvers/create_order_fn.js';
import * as updateOrderFn from '../../tofu/application/appsync/js-resolvers/update_order_fn.js';

const CATALOG = {
  products: [
    { productId: 'PROD#1', productName: 'Popcorn', price: 9.99 },
    { productId: 'PROD#2', productName: 'Caramel', price: 0.07 }
  ]
};

const LINE_ITEMS = [
  { productId: 'PROD#1', quantity: 2 },
  { productId: 'PROD#2', quantity: 3 }
];

beforeEach(() => {
  calls.length = 0;
});

describe('create_order_fn line-item enrichment', () => {
  test('derives lineItems and totalAmount from the shared helper', () => {
    const ctx: any = {
      args: {
        input: {
          profileId: 'PROFILE#p1',
          campaignId: 'CAMPAIGN#c1',
          customerName: 'Alice',
          orderDate: '2025-01-01T00:00:00.000Z',
          lineItems: LINE_ITEMS
        }
      },
      stash: { campaign: { profileId: 'PROFILE#p1' }, catalog: CATALOG }
    };

    const req: any = createOrderFn.request(ctx);

    expect(calls).toHaveLength(1);
    expect(calls[0].lineItems).toBe(LINE_ITEMS);
    expect(calls[0].catalog).toBe(CATALOG);
    expect(req.transactItems[0].attributeValues.lineItems).toEqual([
      {
        productId: 'FROM_SHARED_HELPER',
        productName: 'Stub product',
        quantity: 7,
        pricePerUnit: 1.11,
        subtotal: 7.77
      }
    ]);
    expect(req.transactItems[0].attributeValues.totalAmount).toBe(7.77);
  });
});

describe('update_order_fn line-item enrichment', () => {
  test('derives lineItems and totalAmount from the shared helper', () => {
    const ctx: any = {
      args: { input: { lineItems: LINE_ITEMS } },
      stash: {
        order: { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#o1' },
        catalog: CATALOG
      }
    };

    const req: any = updateOrderFn.request(ctx);

    expect(calls).toHaveLength(1);
    expect(calls[0].lineItems).toBe(LINE_ITEMS);
    expect(calls[0].catalog).toBe(CATALOG);
    expect(req.update.expressionValues[':lineItems']).toEqual([
      {
        productId: 'FROM_SHARED_HELPER',
        productName: 'Stub product',
        quantity: 7,
        pricePerUnit: 1.11,
        subtotal: 7.77
      }
    ]);
    expect(req.update.expressionValues[':totalAmount']).toBe(7.77);
  });
});
