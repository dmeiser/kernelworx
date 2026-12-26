import { vi, describe, test, expect, beforeEach } from 'vitest';

// Regression tests for kernelworx issue #706: private catalog authorization
// bypass (IDOR) and deletion DoS via createCampaign and updateCampaign. The
// fix enforces the same visibility rule as getCatalog (#509): a catalog may
// only be referenced when it is public, ADMIN_MANAGED, or owned by the caller.
//
// The updateCatalog pipeline (get_catalog_for_update + update_catalog_fn) is
// covered below: step 1 splits the read from the write so a stranger's write
// is denied before any mutation runs, and step 2 owns the productId
// reconciliation contract (preserve / mint / reject-unknown).

const errors: Array<{ msg: string; type?: string }> = vi.hoisted(() => []);

vi.mock('@aws-appsync/utils', () => {
  return {
    util: {
      autoId: () => 'TESTID',
      time: { nowISO8601: () => '2025-01-01T00:00:00.000Z' },
      dynamodb: { toMapValues: (v: any) => v },
      error: (msg: string, type?: string) => {
        throw new Error(`${type || 'ERROR'}: ${msg}`);
      }
    }
  };
});

import * as verifyUpdateCatalogAccess from '../../../tofu/application/appsync/js-resolvers/verify_update_catalog_access_fn.js';
import * as getCatalogForUpdate from '../../../tofu/application/appsync/js-resolvers/get_catalog_for_update_fn.js';
import * as updateCatalogFn from '../../../tofu/application/appsync/js-resolvers/update_catalog_fn.js';
import * as updateCatalogPipeline from '../../../tofu/application/appsync/js-resolvers/update_catalog_pipeline_resolver.js';

const CALLER_SUB = 'caller-uuid-1';
const CALLER_ACCOUNT = 'ACCOUNT#caller-uuid-1';
const OTHER_ACCOUNT = 'ACCOUNT#victim-uuid-2';

function privateCatalog(overrides: Record<string, unknown> = {}) {
  return {
    catalogId: 'CATALOG#abc',
    catalogName: 'Private Catalog',
    catalogType: 'USER_CREATED',
    isPublic: false,
    ownerAccountId: OTHER_ACCOUNT,
    isDeleted: false,
    ...overrides
  };
}

function publicCatalog(overrides: Record<string, unknown> = {}) {
  return privateCatalog({ isPublic: true, ...overrides });
}

function adminCatalog(overrides: Record<string, unknown> = {}) {
  return privateCatalog({ catalogType: 'ADMIN_MANAGED', ...overrides });
}

function ownCatalog(overrides: Record<string, unknown> = {}) {
  return privateCatalog({ ownerAccountId: CALLER_ACCOUNT, ...overrides });
}

// ─── verify_update_catalog_access_fn (updateCampaign) ────────────────────────

describe('verify_update_catalog_access_fn: #706 updateCampaign catalog validation', () => {
  test('request fetches the catalog when input.catalogId is present', () => {
    const ctx = {
      args: { input: { catalogId: 'CATALOG#xyz' } },
      identity: { sub: CALLER_SUB }
    } as any;
    const req: any = verifyUpdateCatalogAccess.request(ctx);
    expect(req.operation).toBe('GetItem');
    expect(req.key.catalogId).toBe('CATALOG#xyz');
  });

  test('request is NOOP when catalogId is absent', () => {
    const ctx = {
      args: { input: { campaignName: 'New Name' } },
      identity: { sub: CALLER_SUB }
    } as any;
    const req: any = verifyUpdateCatalogAccess.request(ctx);
    expect(req.key.catalogId).toBe('NOOP');
  });

  test('response rejects a private catalog not owned by the caller (IDOR)', () => {
    const ctx = {
      args: { input: { catalogId: 'CATALOG#xyz' } },
      identity: { sub: CALLER_SUB },
      result: privateCatalog({ catalogId: 'CATALOG#xyz' })
    } as any;
    expect(() => verifyUpdateCatalogAccess.response(ctx)).toThrow('NOT_FOUND');
  });

  test('response accepts a catalog owned by the caller', () => {
    const ctx = {
      args: { input: { catalogId: 'CATALOG#xyz' } },
      identity: { sub: CALLER_SUB },
      result: ownCatalog({ catalogId: 'CATALOG#xyz' })
    } as any;
    const result = verifyUpdateCatalogAccess.response(ctx);
    expect(result.catalogId).toBe('CATALOG#xyz');
  });

  test('response accepts a public catalog', () => {
    const ctx = {
      args: { input: { catalogId: 'CATALOG#xyz' } },
      identity: { sub: CALLER_SUB },
      result: publicCatalog({ catalogId: 'CATALOG#xyz' })
    } as any;
    const result = verifyUpdateCatalogAccess.response(ctx);
    expect(result.catalogId).toBe('CATALOG#xyz');
  });

  test('response accepts an ADMIN_MANAGED catalog', () => {
    const ctx = {
      args: { input: { catalogId: 'CATALOG#xyz' } },
      identity: { sub: CALLER_SUB },
      result: adminCatalog({ catalogId: 'CATALOG#xyz' })
    } as any;
    const result = verifyUpdateCatalogAccess.response(ctx);
    expect(result.catalogId).toBe('CATALOG#xyz');
  });

  test('response rejects a soft-deleted catalog', () => {
    const ctx = {
      args: { input: { catalogId: 'CATALOG#xyz' } },
      identity: { sub: CALLER_SUB },
      result: ownCatalog({ catalogId: 'CATALOG#xyz', isDeleted: true })
    } as any;
    expect(() => verifyUpdateCatalogAccess.response(ctx)).toThrow('NOT_FOUND');
  });

  test('response returns null when catalogId is absent (NOOP path)', () => {
    const ctx = {
      args: { input: { campaignName: 'New Name' } },
      identity: { sub: CALLER_SUB },
      result: null
    } as any;
    expect(verifyUpdateCatalogAccess.response(ctx)).toBeNull();
  });

  test('response rejects a missing catalog (not found in DynamoDB)', () => {
    const ctx = {
      args: { input: { catalogId: 'CATALOG#xyz' } },
      identity: { sub: CALLER_SUB },
      result: null
    } as any;
    expect(() => verifyUpdateCatalogAccess.response(ctx)).toThrow('NOT_FOUND');
  });
});

// ─── updateCatalog pipeline: step 1 read + ownership (get_catalog_for_update_fn) ──

describe('get_catalog_for_update_fn: updateCatalog step 1 read + ownership', () => {
  function step1Ctx(result: unknown, error?: { message: string; type?: string }) {
    return {
      args: { catalogId: 'CATALOG#xyz', input: { catalogName: 'Renamed', products: [] } },
      identity: { sub: CALLER_SUB },
      result,
      error,
      stash: {}
    } as any;
  }

  test('request fetches the catalog by the top-level catalogId argument', () => {
    const req: any = getCatalogForUpdate.request(step1Ctx(null));
    expect(req.operation).toBe('GetItem');
    expect(req.key.catalogId).toBe('CATALOG#xyz');
  });

  test('response rejects a missing catalog with NOT_FOUND', () => {
    expect(() => getCatalogForUpdate.response(step1Ctx(null))).toThrow('NOT_FOUND');
  });

  test('response rejects a soft-deleted catalog with NOT_FOUND', () => {
    const ctx = step1Ctx(ownCatalog({ catalogId: 'CATALOG#xyz', isDeleted: true }));
    expect(() => getCatalogForUpdate.response(ctx)).toThrow('NOT_FOUND');
  });

  test('response rejects a private catalog owned by someone else', () => {
    const ctx = step1Ctx(privateCatalog({ catalogId: 'CATALOG#xyz' }));
    expect(() => getCatalogForUpdate.response(ctx)).toThrow('UNAUTHORIZED');
  });

  test('response rejects a stranger write even to a PUBLIC catalog', () => {
    // updateCatalog is an ownership-based write, not a reference: the
    // #706 visibility rule (public / ADMIN_MANAGED / owned) does not apply
    // here — rewriting another account's catalog must never be allowed.
    const ctx = step1Ctx(publicCatalog({ catalogId: 'CATALOG#xyz' }));
    expect(() => getCatalogForUpdate.response(ctx)).toThrow('UNAUTHORIZED');
  });

  test('response accepts the owner and stashes the catalog for step 2', () => {
    const item = ownCatalog({ catalogId: 'CATALOG#xyz' });
    const ctx = step1Ctx(item);
    const result = getCatalogForUpdate.response(ctx);
    expect(result).toBe(item);
    expect(ctx.stash.existingCatalog).toBe(item);
  });

  test('response rethrows a datastore error (fail closed)', () => {
    // An outage must surface as the datastore error, never read as
    // "not authorized" or "not found".
    const ctx = step1Ctx(null, { message: 'Throttled', type: 'ThrottlingException' });
    expect(() => getCatalogForUpdate.response(ctx)).toThrow('ThrottlingException');
  });
});

// ─── updateCatalog pipeline: step 2 validation + productId reconciliation ──

describe('update_catalog_fn: updateCatalog step 2 validation + productId reconciliation', () => {
  const STASHED_PRODUCTS = [
    { productId: 'PRODUCT#keep', productName: 'Keep Corn', priceCents: 100, sortOrder: 1 }
  ];

  function step2Ctx(input: Record<string, unknown>, existing?: Record<string, unknown>) {
    return {
      args: { catalogId: 'CATALOG#abc', input },
      identity: { sub: CALLER_SUB },
      stash: { existingCatalog: existing ?? ownCatalog({ catalogId: 'CATALOG#abc', products: STASHED_PRODUCTS }) }
    } as any;
  }

  test('request rejects a missing or empty catalogName with INVALID_INPUT', () => {
    const missing = step2Ctx({ isPublic: false, products: [{ productName: 'A', priceCents: 100, sortOrder: 1 }] });
    expect(() => updateCatalogFn.request(missing)).toThrow('INVALID_INPUT');
    const blank = step2Ctx({
      catalogName: '   ',
      isPublic: false,
      products: [{ productName: 'A', priceCents: 100, sortOrder: 1 }]
    });
    expect(() => updateCatalogFn.request(blank)).toThrow('INVALID_INPUT');
  });

  test('request rejects an empty products array with INVALID_INPUT', () => {
    const ctx = step2Ctx({ catalogName: 'Renamed', isPublic: false, products: [] });
    expect(() => updateCatalogFn.request(ctx)).toThrow('INVALID_INPUT');
  });

  test('request rejects a product without a name with INVALID_INPUT', () => {
    const ctx = step2Ctx({ catalogName: 'Renamed', isPublic: false, products: [{ priceCents: 100, sortOrder: 1 }] });
    expect(() => updateCatalogFn.request(ctx)).toThrow('INVALID_INPUT');
  });

  test('request rejects a non-integer priceCents with INVALID_INPUT', () => {
    const ctx = step2Ctx({
      catalogName: 'Renamed',
      isPublic: false,
      products: [{ productName: 'A', priceCents: 1.5, sortOrder: 1 }]
    });
    expect(() => updateCatalogFn.request(ctx)).toThrow('INVALID_INPUT');
  });

  test('request preserves a carried productId that names a stashed product', () => {
    const req: any = updateCatalogFn.request(
      step2Ctx({
        catalogName: 'Renamed',
        isPublic: false,
        products: [{ productId: 'PRODUCT#keep', productName: 'Keep Corn', priceCents: 200, sortOrder: 1 }]
      })
    );
    expect(req.update.expressionValues[':products'][0].productId).toBe('PRODUCT#keep');
  });

  test('request mints a fresh productId when one is omitted', () => {
    const req: any = updateCatalogFn.request(
      step2Ctx({
        catalogName: 'Renamed',
        isPublic: false,
        products: [{ productName: 'New Corn', priceCents: 100, sortOrder: 1 }]
      })
    );
    expect(req.update.expressionValues[':products'][0].productId).toBe('PRODUCT#TESTID');
  });

  test('request rejects an unknown productId with INVALID_INPUT', () => {
    const ctx = step2Ctx({
      catalogName: 'Renamed',
      isPublic: false,
      products: [
        { productId: 'PRODUCT#ghost', productName: 'Ghost Corn', priceCents: 100, sortOrder: 1 }
      ]
    });
    expect(() => updateCatalogFn.request(ctx)).toThrow('INVALID_INPUT');
  });

  test('request rejects a duplicate carried productId with INVALID_INPUT', () => {
    const ctx = step2Ctx({
      catalogName: 'Renamed',
      isPublic: false,
      products: [
        { productId: 'PRODUCT#keep', productName: 'A', priceCents: 100, sortOrder: 1 },
        { productId: 'PRODUCT#keep', productName: 'B', priceCents: 200, sortOrder: 2 }
      ]
    });
    expect(() => updateCatalogFn.request(ctx)).toThrow('INVALID_INPUT');
  });

  test('request carries a product description only when present', () => {
    const req: any = updateCatalogFn.request(
      step2Ctx({
        catalogName: 'Renamed',
        isPublic: false,
        products: [
          { productName: 'With Desc', priceCents: 100, sortOrder: 1, description: 'Sweet corn' },
          { productName: 'No Desc', priceCents: 200, sortOrder: 2 }
        ]
      })
    );
    const products = req.update.expressionValues[':products'];
    expect(products[0].description).toBe('Sweet corn');
    expect(products[1]).not.toHaveProperty('description');
  });

  test('request conditions the write on owner and not-deleted', () => {
    const req: any = updateCatalogFn.request(
      step2Ctx({
        catalogName: 'Renamed',
        isPublic: false,
        products: [{ productName: 'A', priceCents: 100, sortOrder: 1 }]
      })
    );
    expect(req.operation).toBe('UpdateItem');
    expect(req.key.catalogId).toBe('CATALOG#abc');
    expect(req.condition.expression).toContain('ownerAccountId = :owner');
    expect(req.condition.expression).toContain('isDeleted');
    expect(req.condition.expressionValues[':owner']).toBe(CALLER_ACCOUNT);
  });

  test('response maps a condition failure to FORBIDDEN', () => {
    // The catalog changed between step 1 and step 2 (owner or isDeleted).
    const ctx = {
      error: { message: 'the conditional request failed', type: 'DynamoDB:ConditionalCheckFailedException' }
    } as any;
    expect(() => updateCatalogFn.response(ctx)).toThrow('FORBIDDEN');
  });

  test('response rethrows any other write error verbatim', () => {
    const ctx = { error: { message: 'boom', type: 'ServiceError' } } as any;
    expect(() => updateCatalogFn.response(ctx)).toThrow('ServiceError');
  });

  test('response passes the write result through', () => {
    const ctx = { result: { catalogId: 'CATALOG#abc', catalogName: 'Renamed' } } as any;
    expect(updateCatalogFn.response(ctx)).toEqual({ catalogId: 'CATALOG#abc', catalogName: 'Renamed' });
  });
});

// ─── updateCatalog pipeline root (update_catalog_pipeline_resolver) ──────────

describe('update_catalog_pipeline_resolver: updateCatalog pipeline root', () => {
  test('request is an empty passthrough', () => {
    const ctx = { args: { catalogId: 'CATALOG#abc' }, identity: { sub: CALLER_SUB } } as any;
    expect(updateCatalogPipeline.request(ctx)).toEqual({});
  });

  test('response rethrows a step error', () => {
    const ctx = { error: { message: 'Catalog not found', type: 'NOT_FOUND' }, prev: { result: null } } as any;
    expect(() => updateCatalogPipeline.response(ctx)).toThrow('NOT_FOUND');
  });

  test('response returns the write step result', () => {
    const ctx = { prev: { result: { catalogId: 'CATALOG#abc' } } } as any;
    expect(updateCatalogPipeline.response(ctx)).toEqual({ catalogId: 'CATALOG#abc' });
  });
});
