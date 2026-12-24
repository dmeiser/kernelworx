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

const RESPONSE_TEMPLATE = readFileSync(
  join(TEMPLATES_DIR, 'get_catalog_response.vtl'),
  'utf8'
);

const CREATE_RESPONSE_TEMPLATE = readFileSync(
  join(TEMPLATES_DIR, 'create_catalog_response.vtl'),
  'utf8'
);

const SHARED_CAMPAIGN_RESPONSE_TEMPLATE = readFileSync(
  join(TEMPLATES_DIR, 'get_shared_campaign_response.vtl'),
  'utf8'
);

const OWNER_SUB = '11111111-2222-3333-4444-555555555555';
const OTHER_SUB = '99999999-8888-7777-6666-555555555555';
const OWNER_ACCOUNT_ID = `ACCOUNT#${OWNER_SUB}`;

interface CatalogItem {
  catalogId: string;
  catalogName: string;
  catalogType: string;
  ownerAccountId: string;
  isPublic: boolean;
  products: unknown[];
}

function catalog(overrides: Partial<CatalogItem> = {}): CatalogItem {
  return {
    catalogId: 'CATALOG#abc123',
    catalogName: 'Troop fundraiser',
    catalogType: 'USER_CREATED',
    ownerAccountId: OWNER_ACCOUNT_ID,
    isPublic: false,
    products: [],
    ...overrides,
  };
}

function makeCtx(opts: {
  sub: string;
  result?: CatalogItem | null;
  error?: { message: string; type: string };
}): unknown {
  return {
    identity: { sub: opts.sub },
    result: opts.result,
    ...(opts.error ? { error: opts.error } : {}),
  };
}

function render(ctx: unknown): string {
  return renderVtlTemplate(RESPONSE_TEMPLATE, ctx).trim();
}

describe('get_catalog_response.vtl (#509 ownership enforcement)', () => {
  test('returns the catalog when the caller is the owner of a private catalog', () => {
    const item = catalog();
    expect(render(makeCtx({ sub: OWNER_SUB, result: item }))).toBe(
      JSON.stringify(item)
    );
  });

  test('refuses (returns null) when a different authenticated caller reads a private catalog', () => {
    const item = catalog();
    expect(render(makeCtx({ sub: OTHER_SUB, result: item }))).toBe('null');
  });

  test('returns a public catalog to a non-owner caller', () => {
    const item = catalog({ isPublic: true, ownerAccountId: OWNER_ACCOUNT_ID });
    expect(render(makeCtx({ sub: OTHER_SUB, result: item }))).toBe(
      JSON.stringify(item)
    );
  });

  test('returns an ADMIN_MANAGED catalog to a non-owner caller even when not public', () => {
    const item = catalog({
      catalogType: 'ADMIN_MANAGED',
      isPublic: false,
      ownerAccountId: 'ACCOUNT#admin-sub',
    });
    expect(render(makeCtx({ sub: OTHER_SUB, result: item }))).toBe(
      JSON.stringify(item)
    );
  });

  test('returns null when the catalog does not exist', () => {
    expect(render(makeCtx({ sub: OTHER_SUB, result: null }))).toBe('null');
  });

  test('propagates a datastore error instead of evaluating authorization', () => {
    expect(() =>
      render(
        makeCtx({
          sub: OTHER_SUB,
          result: null,
          error: { message: 'DynamoDB unavailable', type: 'INTERNAL_ERROR' },
        })
      )
    ).toThrowError(
      expect.objectContaining({
        name: 'VtlError',
        message: 'DynamoDB unavailable',
        errorType: 'INTERNAL_ERROR',
      }) as Error
    );
  });

  test('VtlError carries the datastore error type', () => {
    try {
      render(
        makeCtx({
          sub: OTHER_SUB,
          result: null,
          error: { message: 'throttled', type: 'RESOURCE_BUSY' },
        })
      );
      expect.unreachable('expected render to throw');
    } catch (error) {
      expect(error).toBeInstanceOf(VtlError);
      expect((error as VtlError).errorType).toBe('RESOURCE_BUSY');
    }
  });

  test('returns null for an empty map result and for an undefined result', () => {
    expect(render(makeCtx({ sub: OTHER_SUB, result: {} as CatalogItem }))).toBe('null');
    expect(render(makeCtx({ sub: OWNER_SUB, result: undefined }))).toBe('null');
  });
});

describe('2018-05-29 response template behavior for catalog and shared campaign unit resolvers', () => {
  function runTemplate(source: string, ctx: Record<string, unknown>): string {
    return renderVtlTemplate(source, { identity: { sub: OWNER_SUB }, ...ctx }).trim();
  }

  function expectDataSourceError(
    source: string,
    result: unknown,
    error: { message: string; type: string }
  ): void {
    expect(() =>
      runTemplate(source, {
        result,
        error,
      })
    ).toThrowError(
      expect.objectContaining({
        name: 'VtlError',
        message: error.message,
        errorType: error.type,
      }) as Error
    );
  }

  describe('create_catalog_response.vtl', () => {
    const stored = catalog({ isPublic: true });

    test('returns the created catalog from a successful PutItem result', () => {
      expect(JSON.parse(runTemplate(CREATE_RESPONSE_TEMPLATE, { result: stored }))).toEqual(
        stored
      );
    });

    test('returns null without error when the data-source result is null', () => {
      expect(runTemplate(CREATE_RESPONSE_TEMPLATE, { result: null })).toBe('null');
    });

    test('re-raises data-source errors with original type and message and returns no partial catalog', () => {
      expectDataSourceError(CREATE_RESPONSE_TEMPLATE, stored, {
        message: 'Conditional check failed',
        type: 'DynamoDB:ConditionalCheckFailedException',
      });
      expectDataSourceError(CREATE_RESPONSE_TEMPLATE, null, {
        message: 'DynamoDB unavailable',
        type: 'INTERNAL_ERROR',
      });
    });
  });

  describe('get_catalog_response.vtl under 2018-05-29 null-result evaluation', () => {
    test('returns the catalog for owner, public, and admin-managed reads', () => {
      const privateItem = catalog({ isPublic: false });
      expect(
        JSON.parse(runTemplate(RESPONSE_TEMPLATE, { result: privateItem }))
      ).toEqual(privateItem);

      const publicItem = catalog({ isPublic: true });
      expect(
        JSON.parse(
          runTemplate(RESPONSE_TEMPLATE, {
            identity: { sub: OTHER_SUB },
            result: publicItem,
          })
        )
      ).toEqual(publicItem);

      const adminItem = catalog({ catalogType: 'ADMIN_MANAGED', isPublic: false });
      expect(
        JSON.parse(
          runTemplate(RESPONSE_TEMPLATE, {
            identity: { sub: OTHER_SUB },
            result: adminItem,
          })
        )
      ).toEqual(adminItem);
    });

    test('still hides a private catalog from a non-owner', () => {
      expect(
        runTemplate(RESPONSE_TEMPLATE, {
          identity: { sub: OTHER_SUB },
          result: catalog({ isPublic: false }),
        })
      ).toBe('null');
    });

    test('returns null for null, undefined, and empty-map results without throwing', () => {
      for (const result of [null, undefined, {}]) {
        expect(runTemplate(RESPONSE_TEMPLATE, { result })).toBe('null');
      }
    });

    test('re-raises data-source errors with original type and message', () => {
      expectDataSourceError(RESPONSE_TEMPLATE, null, {
        message: 'ProvisionedThroughputExceededException',
        type: 'DynamoDB:ProvisionedThroughputExceededException',
      });
      expectDataSourceError(RESPONSE_TEMPLATE, undefined, {
        message: 'Internal server error',
        type: 'DynamoDB:InternalServerError',
      });
    });
  });

  describe('get_shared_campaign_response.vtl under 2018-05-29 null-result evaluation', () => {
    function sharedCampaign(overrides: Record<string, unknown> = {}): Record<string, unknown> {
      return {
        sharedCampaignCode: 'SHARE-ABC',
        campaignName: 'Fall Popcorn',
        isActive: true,
        createdBy: `ACCOUNT#${OWNER_SUB}`,
        ...overrides,
      };
    }

    test('returns an active shared campaign with ACCOUNT# stripped from createdBy', () => {
      const rendered = JSON.parse(
        runTemplate(SHARED_CAMPAIGN_RESPONSE_TEMPLATE, { result: sharedCampaign() })
      );
      expect(rendered).toEqual({
        sharedCampaignCode: 'SHARE-ABC',
        campaignName: 'Fall Popcorn',
        isActive: true,
        createdBy: OWNER_SUB,
      });
    });

    test('leaves a createdBy value without ACCOUNT# prefix unchanged', () => {
      const rendered = JSON.parse(
        runTemplate(SHARED_CAMPAIGN_RESPONSE_TEMPLATE, {
          result: sharedCampaign({ createdBy: OWNER_SUB }),
        })
      );
      expect(rendered.createdBy).toBe(OWNER_SUB);
    });

    test('returns null for an inactive shared campaign', () => {
      expect(
        runTemplate(SHARED_CAMPAIGN_RESPONSE_TEMPLATE, {
          result: sharedCampaign({ isActive: false }),
        })
      ).toBe('null');
    });

    test('returns null for null, undefined, and empty-map results without throwing', () => {
      for (const result of [null, undefined, {}]) {
        expect(runTemplate(SHARED_CAMPAIGN_RESPONSE_TEMPLATE, { result })).toBe('null');
      }
    });

    test('re-raises data-source errors with original type and message', () => {
      expectDataSourceError(SHARED_CAMPAIGN_RESPONSE_TEMPLATE, null, {
        message: 'Validation Exception',
        type: 'DynamoDB:ValidationException',
      });
      expectDataSourceError(SHARED_CAMPAIGN_RESPONSE_TEMPLATE, sharedCampaign(), {
        message: 'Throttled',
        type: 'DynamoDB:ThrottlingException',
      });
    });
  });
});
