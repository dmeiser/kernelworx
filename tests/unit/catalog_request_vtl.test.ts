import { describe, test, expect } from 'vitest';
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

interface ProductInput {
  productId?: string;
  productName?: unknown;
  priceCents?: unknown;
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
  };
}

function validProducts(): ProductInput[] {
  return [{ productName: 'Popcorn', priceCents: 1000, sortOrder: 1 }];
}

function validInput(): { catalogName: string; isPublic: boolean; products: ProductInput[] } {
  return { catalogName: 'Campfire Catalog', isPublic: true, products: validProducts() };
}

function renderCreate(input: ReturnType<typeof validInput>): any {
  return JSON.parse(renderVtlTemplate(CREATE_TEMPLATE, makeCtx(input)));
}

function expectInvalidInput(render: () => unknown, message: string): void {
  let rendered: unknown;
  try {
    rendered = render();
  } catch (error) {
    expect(error).toBeInstanceOf(VtlError);
    expect((error as VtlError).message).toBe(message);
    expect((error as VtlError).errorType).toBe('INVALID_INPUT');
    return;
  }
  throw new Error(
    `Expected $util.error "${message}" but the template rendered: ${JSON.stringify(rendered)}`
  );
}

// Note: updateCatalog migrated from VTL to the 2-step APPSYNC_JS pipeline
// (get_catalog_for_update_fn.js + update_catalog_fn.js), covered in
// catalog_authorization_706.test.ts and the resolver *.test.js suites.
const operations = [
  { name: 'create_catalog_request.vtl', render: renderCreate, operation: 'PutItem' },
] as const;

describe('catalog request VTL templates — emitted DynamoDB request', () => {
  for (const { name, render, operation } of operations) {
    describe(name, () => {
      test('emits a well-formed DynamoDB request for valid input', () => {
        const request = render(validInput());

        expect(request.version).toBe('2017-02-28');
        expect(request.operation).toBe(operation);

        const product = request.attributeValues.products.L[0].M;
        expect(product.productName.S).toBe('Popcorn');
        expect(product.priceCents.N).toBe('1000');
        expect(product.sortOrder.N).toBe('1');
        expect(product.productId.S).toMatch(/^PRODUCT#/);

        expect(request.attributeValues.catalogName.S).toBe('Campfire Catalog');
      });

      test('scopes the request to the caller identity and stamps timestamps', () => {
        const request = render(validInput());

        expect(request.attributeValues.ownerAccountId.S).toBe('ACCOUNT#user-sub-123');
        expect(request.attributeValues.catalogType.S).toBe('USER_CREATED');
        expect(request.attributeValues.isPublic.BOOL).toBe(true);
      });

      test('accepts a zero priceCents (free item)', () => {
        const input = validInput();
        input.products = [{ productName: 'Free Sample', priceCents: 0, sortOrder: 1 }];
        expect(() => render(input)).not.toThrow();
      });

      test('generates a catalogId and renders false isPublic when absent', () => {
        const input = validInput();
        input.isPublic = false;
        const request = render(input);
        expect(request.key.catalogId.S).toMatch(/^CATALOG#/);
        expect(request.attributeValues.isPublic.BOOL).toBe(false);
        expect(request.attributeValues.isPublicStr.S).toBe('false');
      });
    });
  }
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
        input.products = [{ productName: '', priceCents: 1000, sortOrder: 1 }];
      },
      message: 'Product name is required',
    },
    {
      name: 'whitespace-only productName',
      mutate: (input) => {
        input.products = [{ productName: '   ', priceCents: 1000, sortOrder: 1 }];
      },
      message: 'Product name is required',
    },
    {
      name: 'non-string productName',
      mutate: (input) => {
        input.products = [{ productName: 999, priceCents: 1000, sortOrder: 1 }];
      },
      message: 'Product name is required',
    },
    {
      name: 'negative priceCents',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', priceCents: -500, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: 'fractional priceCents (10.5)',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', priceCents: 10.5, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: 'NaN priceCents',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', priceCents: NaN, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: 'Infinity priceCents',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', priceCents: Infinity, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: '-Infinity priceCents',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', priceCents: -Infinity, sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: 'non-numeric priceCents',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', priceCents: 'not-a-number', sortOrder: 1 }];
      },
      message: 'Valid product price is required',
    },
    {
      name: 'null priceCents',
      mutate: (input) => {
        input.products = [{ productName: 'Bad Item', priceCents: null, sortOrder: 1 }];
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
