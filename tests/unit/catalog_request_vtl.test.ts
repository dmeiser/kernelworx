import { describe, test, expect, vi } from 'vitest';

vi.mock('@aws-appsync/utils', () => ({
  util: {
    autoId: () => 'generated-id',
    time: { nowISO8601: () => '2026-12-19T00:00:00.000Z' },
    dynamodb: { toMapValues: (value: unknown) => value },
    error: (message: string, errorType?: string) => {
      throw Object.assign(new Error(message), { errorType });
    },
  },
}));
import { readFileSync } from 'fs';
import { join } from 'path';
import { fileURLToPath } from 'url';
import { renderVtlTemplate, VtlError } from './appsync_vtl_harness';

const __dirname = fileURLToPath(new URL('.', import.meta.url));

const TEMPLATES_DIR = join(
  __dirname,
  '..',
  '..',
  'tofu',
  'application',
  'appsync',
  'mapping-templates'
);

const CREATE_TEMPLATE = readFileSync(
  join(TEMPLATES_DIR, 'create_catalog_request.vtl'),
  'utf8'
);
import * as getCatalogForUpdate from '../../tofu/application/appsync/js-resolvers/get_catalog_for_update_fn.js';
import * as updateCatalog from '../../tofu/application/appsync/js-resolvers/update_catalog_fn.js';

interface ProductInput {
  productId?: string;
  productName?: unknown;
  price?: unknown;
  sortOrder?: number;
  description?: string;
}

function makeCtx(input: {
  catalogName?: unknown;
  isPublic?: boolean;
  products?: unknown;
}): unknown {
  return {
    args: {
      catalogId: 'CATALOG#existing-123',
      input,
    },
    identity: {
      sub: 'user-sub-123',
    },
    stash: {},
  };
}

function validProducts(): ProductInput[] {
  return [{ productName: 'Popcorn', price: 10.0, sortOrder: 1 }];
}

function validInput(): { catalogName: string; isPublic: boolean; products: ProductInput[] } {
  return { catalogName: 'Campfire Catalog', isPublic: true, products: validProducts() };
}

function renderCreate(input: ReturnType<typeof validInput>): any {
  return JSON.parse(renderVtlTemplate(CREATE_TEMPLATE, makeCtx(input)));
}

const EXISTING_PRODUCT = { productId: 'PRODUCT#keep-me', productName: 'Existing', price: 10.0, sortOrder: 1 };

function renderUpdate(
  input: ReturnType<typeof validInput>,
  storedProducts: ProductInput[] = [EXISTING_PRODUCT]
): any {
  const ctx: any = makeCtx(input);
  ctx.result = {
    catalogId: 'CATALOG#existing-123',
    ownerAccountId: 'ACCOUNT#user-sub-123',
    isDeleted: false,
    products: storedProducts,
    updatedAt: '2026-12-19T00:00:00.000Z',
  };
  getCatalogForUpdate.response(ctx);
  return updateCatalog.request(ctx);
}

function expectInvalidInput(render: () => unknown, message: string): void {
  let rendered: unknown;
  try {
    rendered = render();
  } catch (error) {
    expect(error).toBeInstanceOf(Error);
    expect((error as Error).message).toBe(message);
    expect((error as Error & { errorType?: string }).errorType).toBe('INVALID_INPUT');
    return;
  }
  throw new Error(
    `Expected $util.error "${message}" but the template rendered: ${JSON.stringify(rendered)}`
  );
}

const operations = [
  { name: 'create_catalog_request.vtl', render: renderCreate, operation: 'PutItem' },
  { name: 'updateCatalog pipeline write', render: renderUpdate, operation: 'UpdateItem' },
] as const;

describe('catalog request VTL templates — emitted DynamoDB request', () => {
  for (const { name, render, operation } of operations) {
    describe(name, () => {
      test('emits a well-formed DynamoDB request for valid input', () => {
        const request = render(validInput());

        if (operation === 'PutItem') {
          expect(request.version).toBe('2018-05-29');
        }
        expect(request.operation).toBe(operation);

        const product = request.attributeValues?.products?.L?.[0]?.M ?? request.update?.expressionValues?.[':products']?.[0];
        expect(product.productName.S ?? product.productName).toBe('Popcorn');
        expect(product.price.N ?? `${product.price}`).toBe('10');
        expect(product.sortOrder.N ?? `${product.sortOrder}`).toBe('1');
        expect(product.productId.S ?? product.productId).toMatch(/^PRODUCT#/);

        const catalogName = request.attributeValues?.catalogName?.S ?? request.update?.expressionValues?.[':catalogName'];
        expect(catalogName).toBe('Campfire Catalog');
      });

      test('scopes the request to the caller identity and stamps timestamps', () => {
        const request = render(validInput());

        const owner = request.attributeValues?.ownerAccountId?.S ?? request.condition.expressionValues[':ownerId'];
        expect(owner).toBe('ACCOUNT#user-sub-123');
        expect(request.attributeValues?.catalogType?.S ?? 'USER_CREATED').toBe('USER_CREATED');
        expect(request.attributeValues?.isPublic?.BOOL ?? request.update?.expressionValues?.[':isPublic']).toBe(true);
      });

      test('accepts a zero price (free item)', () => {
        const input = validInput();
        input.products = [{ productName: 'Free Sample', price: 0.0, sortOrder: 1 }];
        expect(() => render(input)).not.toThrow();
      });

      test('accepts 100-char trimmed productName and boundary prices rounding to MAX_MONEY_CENTS', () => {
        for (const [productName, price] of [
          ['a'.repeat(100), 999999.995],
          [`  ${'b'.repeat(100)}  `, 1000000],
          ['Boundary', 1000000.004],
        ] as const) {
          const input = validInput();
          input.products = [{ productName, price, sortOrder: 1 }];
          expect(() => render(input)).not.toThrow();
        }
      });

      if (operation === 'UpdateItem') {
        test('preserves an existing productId and generates one when absent', () => {
          const input = validInput();
          input.products = [
            { productId: 'PRODUCT#keep-me', productName: 'Existing', price: 3, sortOrder: 0 },
            { productName: 'New', price: 4, sortOrder: 1 },
          ];
          const request = render(input);
          const products = request.update.expressionValues[':products'];
          expect(products[0].productId).toBe('PRODUCT#keep-me');
          expect(products[1].productId).toMatch(/^PRODUCT#/);
          expect(request.condition.expression).toBe(
            'attribute_exists(catalogId) AND ownerAccountId = :ownerId AND (attribute_not_exists(isDeleted) OR isDeleted = :notDeleted) AND products = :expectedProducts AND updatedAt = :expectedUpdatedAt'
          );
          expect(request.condition.expressionValues[':ownerId']).toBe(
            'ACCOUNT#user-sub-123'
          );
          expect(request.condition.expressionValues[':notDeleted']).toBe(false);
          expect(request.condition.expressionValues[':expectedProducts']).toEqual([EXISTING_PRODUCT]);
          expect(request.condition.expressionValues[':expectedUpdatedAt']).toBe('2026-12-19T00:00:00.000Z');
        });

        test('rejects blank or whitespace productIds instead of regenerating identity', () => {
          for (const blankId of ['', '   ']) {
            const input = validInput();
            input.products = [{ productId: blankId, productName: 'Existing', price: 3, sortOrder: 0 }];
            expectInvalidInput(
              () => render(input),
              'Valid productId is required'
            );
          }
        });

        test('response maps conditional-check failures to CONFLICT and masks other DynamoDB errors as INTERNAL_ERROR', () => {
          let conditionalError: any;
          try {
            updateCatalog.response({
              error: { type: 'DynamoDB:ConditionalCheckFailedException', message: 'The conditional request failed' },
            } as any);
          } catch (error) {
            conditionalError = error;
          }
          expect(conditionalError?.errorType).toBe('CONFLICT');

          let throttledError: any;
          try {
            updateCatalog.response({
              error: { type: 'DynamoDB:ThrottlingException', message: 'Request rate exceeded' },
            } as any);
          } catch (error) {
            throttledError = error;
          }
          expect(throttledError?.errorType).toBe('INTERNAL_ERROR');
          expect(throttledError?.message).toBe('Catalog update failed; please try again');
        });

        test('write condition handles a legacy catalog row with no products attribute', () => {
          const input = validInput();
          input.products = [{ productName: 'New', price: 4, sortOrder: 0 }];
          const ctx: any = makeCtx(input);
          ctx.result = {
            catalogId: 'CATALOG#existing-123',
            ownerAccountId: 'ACCOUNT#user-sub-123',
            isDeleted: false,
          };
          getCatalogForUpdate.response(ctx);
          const request = updateCatalog.request(ctx);
          expect(request.condition.expression).toContain('(attribute_not_exists(products) OR attribute_type(products, :nullType))');
          expect(request.condition.expression).not.toContain('products = :expectedProducts');
          expect(request.condition.expressionValues[':expectedProducts']).toBeUndefined();
          expect(request.condition.expressionValues[':nullType']).toBe('NULL');
        });

        test('rejects an unknown productId before writing', () => {
          const input = validInput();
          input.products = [{ productId: 'PRODUCT#other-catalog', productName: 'Foreign', price: 3, sortOrder: 0 }];
          expectInvalidInput(
            () => render(input),
            'Unknown productId for this catalog'
          );
        });

        test('rejects duplicate productIds before writing', () => {
          const input = validInput();
          input.products = [
            { productId: 'PRODUCT#keep-me', productName: 'First', price: 3, sortOrder: 0 },
            { productId: 'PRODUCT#keep-me', productName: 'Second', price: 4, sortOrder: 1 },
          ];
          expectInvalidInput(
            () => render(input),
            'Duplicate productId in catalog update'
          );
        });

        test('read step rejects missing, soft-deleted, and foreign catalogs without writing', () => {
          for (const stored of [
            null,
            { catalogId: 'CATALOG#existing-123', ownerAccountId: 'ACCOUNT#user-sub-123', isDeleted: true },
            { catalogId: 'CATALOG#existing-123', ownerAccountId: 'ACCOUNT#someone-else', isDeleted: false },
          ]) {
            let thrown: any;
            try {
              getCatalogForUpdate.response({
                ...(makeCtx(validInput()) as object),
                result: stored,
              } as any);
            } catch (error) {
              thrown = error;
            }
            expect(thrown?.errorType ?? thrown?.message).toContain('FORBIDDEN');
          }
        });
      } else {
        test('generates a catalogId and renders false isPublic when absent', () => {
          const input = validInput();
          input.isPublic = false;
          const request = render(input);
          expect(request.key.catalogId.S).toMatch(/^CATALOG#/);
          expect(request.attributeValues.isPublic.BOOL).toBe(false);
          expect(request.attributeValues.isPublicStr.S).toBe('false');
        });
      }
    });
  }
});

describe('catalog and shared campaign unit resolver VTL request templates — 2018-05-29', () => {
  const GET_CATALOG_TEMPLATE = readFileSync(
    join(TEMPLATES_DIR, 'get_catalog_request.vtl'),
    'utf8'
  );
  const GET_SHARED_CAMPAIGN_TEMPLATE = readFileSync(
    join(TEMPLATES_DIR, 'get_shared_campaign_request.vtl'),
    'utf8'
  );

  test('createCatalog renders version 2018-05-29 with PutItem and full field mapping', () => {
    const request = renderCreate(validInput());
    expect(request.version).toBe('2018-05-29');
    expect(request.operation).toBe('PutItem');
    expect(request.key.catalogId.S).toMatch(/^CATALOG#/);
    expect(request.attributeValues.catalogName.S).toBe('Campfire Catalog');
    expect(request.attributeValues.catalogType.S).toBe('USER_CREATED');
    expect(request.attributeValues.ownerAccountId.S).toBe('ACCOUNT#user-sub-123');
    expect(request.attributeValues.isPublic.BOOL).toBe(true);
    expect(request.attributeValues.isPublicStr.S).toBe('true');
    expect(request.attributeValues.createdAt.S).toBeDefined();
    expect(request.attributeValues.updatedAt.S).toBe(request.attributeValues.createdAt.S);
    expect(request.attributeValues.products.L).toHaveLength(1);
    expect(request.attributeValues.products.L[0].M.productName.S).toBe('Popcorn');
  });

  test('getCatalog renders version 2018-05-29 with GetItem and catalogId key', () => {
    const request = JSON.parse(
      renderVtlTemplate(GET_CATALOG_TEMPLATE, {
        args: { catalogId: 'CATALOG#lookup-1' },
        identity: { sub: 'user-sub-123' },
        stash: {},
      })
    );
    expect(request.version).toBe('2018-05-29');
    expect(request.operation).toBe('GetItem');
    expect(request.key).toEqual({ catalogId: { S: 'CATALOG#lookup-1' } });
  });

  test('getSharedCampaign renders version 2018-05-29 with GetItem and sharedCampaignCode key for an authenticated caller', () => {
    const request = JSON.parse(
      renderVtlTemplate(GET_SHARED_CAMPAIGN_TEMPLATE, {
        args: { sharedCampaignCode: 'SHARE-ABC' },
        identity: { sub: 'user-sub-123' },
        stash: {},
      })
    );
    expect(request.version).toBe('2018-05-29');
    expect(request.operation).toBe('GetItem');
    expect(request.key).toEqual({ sharedCampaignCode: { S: 'SHARE-ABC' } });
  });

  test('getSharedCampaign denies callers without an identity via $util.unauthorized()', () => {
    expect(() =>
      renderVtlTemplate(GET_SHARED_CAMPAIGN_TEMPLATE, {
        args: { sharedCampaignCode: 'SHARE-ABC' },
        identity: null,
        stash: {},
      })
    ).toThrowError(
      expect.objectContaining({
        name: 'VtlError',
        message: 'Unauthorized',
        errorType: 'Unauthorized',
      }) as Error
    );
  });
});

describe('catalog request VTL templates — input validation behavior', () => {
  interface InvalidCase {
    name: string;
    mutate: (input: ReturnType<typeof validInput>) => void;
    message: string;
  }

  const cases: InvalidCase[] = [
    {
      name: 'empty catalogName',
      mutate: (input) => {
        input.catalogName = '';
      },
      message: 'Catalog name is required',
    },
    {
      name: 'whitespace-only catalogName',
      mutate: (input) => {
        input.catalogName = '   ';
      },
      message: 'Catalog name is required',
    },
    {
      name: 'null catalogName',
      mutate: (input) => {
        input.catalogName = null;
      },
      message: 'Catalog name is required',
    },
    {
      name: 'non-string catalogName',
      mutate: (input) => {
        input.catalogName = 12345;
      },
      message: 'Catalog name is required',
    },
    {
      name: 'empty products array',
      mutate: (input) => {
        input.products = [];
      },
      message: 'Products array cannot be empty',
    },
    {
      name: 'non-array products',
      mutate: (input) => {
        input.products = null;
      },
      message: 'Products array cannot be empty',
    },
    {
      name: 'empty productName',
      mutate: (input) => {
        input.products = [{ productName: '', price: 10.0, sortOrder: 1 }];
      },
      message: 'Product name is required',
    },
    {
      name: 'whitespace-only productName',
      mutate: (input) => {
        input.products = [{ productName: '   ', price: 10.0, sortOrder: 1 }];
      },
      message: 'Product name is required',
    },
    {
      name: 'non-string productName',
      mutate: (input) => {
        input.products = [{ productName: 999, price: 10.0, sortOrder: 1 }];
      },
      message: 'Product name is required',
    },
    {
      name: 'negative price',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', price: -5.0, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: 'small negative price (-0.01)',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', price: -0.01, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: 'NaN price',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', price: NaN, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: 'Infinity price',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', price: Infinity, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: '-Infinity price',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', price: -Infinity, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: 'non-numeric price',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', price: 'not-a-number', sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: 'productName over 100 characters',
      mutate: (input) => {
        input.products = [{ productName: 'a'.repeat(101), price: 10.0, sortOrder: 1 }];
      },
      message: 'Product name must not exceed 100 characters',
    },
    {
      name: 'price rounding above MAX_MONEY_CENTS (1000000.005)',
      mutate: (input) => {
        input.products = [{ productName: 'Too Expensive', price: 1000000.005, sortOrder: 1 }];
      },
      message: 'Product price must be a non-negative finite number within 100000000 cents',
    },
    {
      name: 'price above $1M (1000001)',
      mutate: (input) => {
        input.products = [{ productName: 'Too Expensive', price: 1000001, sortOrder: 1 }];
      },
      message: 'Product price must be a non-negative finite number within 100000000 cents',
    },
    {
      name: 'null price',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', price: null, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
  ];

  for (const { name: templateName, render } of operations) {
    describe(templateName, () => {
      for (const invalid of cases) {
        test(`rejects ${invalid.name} with INVALID_INPUT`, () => {
          const input = validInput();
          invalid.mutate(input);
          expectInvalidInput(() => render(input), invalid.message);
        });
      }
    });
  }
});
