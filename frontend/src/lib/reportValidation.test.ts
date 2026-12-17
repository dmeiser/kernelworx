/**
 * Dataset validation tests (checklist §7.1.2).
 *
 * The five named cases are the ones a complete walk can still get wrong: the
 * current-version race, the wrong finalization, the broken chain, the missing
 * child page, and the cross-scope row. Each is asserted as a refusal with a
 * name on it, because a report that cannot be proven whole has to say so rather
 * than print a total nobody can reconcile.
 */

import { describe, it, expect } from 'vitest';
import {
  ReportValidationError,
  collectVersions,
  custodyBalanceSource,
  inventoryAllocationSource,
  inventoryBalanceSource,
  mergeVersionPictures,
  obligationSource,
  validateFinalizationDataset,
  validateReportDataset,
  type FinalizationChildren,
  type FinalizationRecord,
  type SnapshotCollection,
} from './reportValidation';

interface InventoryRow {
  unitCampaignId: string;
  productId: string;
  version: number;
}

interface OrderLineRow {
  orderId: string;
  lineItemId: string | null;
  unitId: string | null;
  unitCampaignId: string;
  campaignId: string;
  profileId: string;
  showAndSellId: string;
}

const inventory = (productId: string, version: number): InventoryRow => ({
  unitCampaignId: 'uc-fall',
  productId,
  version,
});

const line = (
  orderId: string,
  campaignId: string,
  profileId = 'prof-devon',
  unitId: string | null = 'unit-1',
): OrderLineRow => ({
  orderId,
  lineItemId: `${orderId}-l1`,
  unitId,
  unitCampaignId: 'uc-fall',
  campaignId,
  profileId,
  showAndSellId: 'ss-1',
});

const inventorySource = {
  sourceId: (r: InventoryRow) => `balance:${r.productId}`,
  version: (r: InventoryRow) => r.version,
};

function refusalOf(run: () => unknown): ReportValidationError {
  try {
    run();
  } catch (error) {
    if (error instanceof ReportValidationError) return error;
    throw error;
  }
  throw new Error('the validation was expected to refuse, and it did not');
}

describe('validateReportDataset proves the scope', () => {
  it('returns the rows, the pages, and the scope they were proven to answer for', () => {
    const rows = [line('o-1', 'camp-devon'), line('o-2', 'camp-emery')];

    const validated = validateReportDataset({ rows, pages: 2 }, { scope: { unitCampaignId: 'uc-fall' } });

    expect(validated.rows).toEqual(rows);
    expect(validated.pages).toBe(2);
    expect(validated.scope).toEqual({ unitCampaignId: 'uc-fall' });
    expect(validated.versions).toEqual({});
  });

  it('refuses a row that belongs to another Unit Campaign', () => {
    const rows = [line('o-1', 'camp-devon'), { ...line('o-2', 'camp-devon'), unitCampaignId: 'uc-spring' }];

    const failure = refusalOf(() =>
      validateReportDataset({ rows, pages: 1 }, { scope: { unitCampaignId: 'uc-fall' } }),
    );

    expect(failure.failure).toBe('cross-scope');
    expect(failure.subject).toBe('unitCampaignId=uc-spring');
  });

  it('refuses a row that names no value for a key the report is scoped by', () => {
    // The scope filter is what makes the answer this report's. A row that answers
    // nothing for a bound key is not proven inside it, and a report built from such
    // rows cannot say which of its own rows it is guessing about.
    const rows = [line('o-1', 'camp-devon'), { ...line('o-2', 'camp-devon'), unitCampaignId: null }];

    const failure = refusalOf(() =>
      validateReportDataset({ rows, pages: 1 }, { scope: { unitCampaignId: 'uc-fall' } }),
    );

    expect(failure.failure).toBe('cross-scope');
    expect(failure.subject).toBe('unitCampaignId=missing');
  });

  it('lets a row name no value for a key the read itself is addressed by', () => {
    // A Order line written before the sale-origin capture (API-FIX-05) names no Unit
    // Campaign. The read that answered it was addressed by that campaign, so the line is
    // inside the scope by construction — and a report that refused it would refuse exactly
    // the legacy rows the reporting stage exists to keep answering.
    const rows = [line('o-1', 'camp-devon'), { ...line('o-2', 'camp-devon'), unitCampaignId: null }];

    const validated = validateReportDataset(
      { rows, pages: 1 },
      { scope: { unitCampaignId: 'uc-fall' }, scopeMayBeUnset: ['unitCampaignId'] },
    );

    expect(validated.rows).toHaveLength(2);
  });

  it('still refuses a row naming a different value for a key that may be unset', () => {
    // The permission is about a row naming nothing, never about a row naming someone
    // else's campaign: that is the case the scope guard exists to catch.
    const rows = [{ ...line('o-1', 'camp-devon'), unitCampaignId: 'uc-spring' }];

    const failure = refusalOf(() =>
      validateReportDataset(
        { rows, pages: 1 },
        { scope: { unitCampaignId: 'uc-fall' }, scopeMayBeUnset: ['unitCampaignId'] },
      ),
    );

    expect(failure.failure).toBe('cross-scope');
    expect(failure.subject).toBe('unitCampaignId=uc-spring');
  });

  it('binds every scope the caller names — Unit, Campaign, Profile, and event', () => {
    const scope = { unitId: 'unit-1', campaignId: 'camp-devon', profileId: 'prof-devon', showAndSellId: 'ss-1' };
    expect(() => validateReportDataset({ rows: [line('o-1', 'camp-devon')], pages: 1 }, { scope })).not.toThrow();

    for (const [field, value] of [
      ['unitId', 'unit-2'],
      ['campaignId', 'camp-emery'],
      ['profileId', 'prof-riley'],
    ] as const) {
      const row = { ...line('o-1', 'camp-devon'), [field]: value };
      const failure = refusalOf(() => validateReportDataset({ rows: [row], pages: 1 }, { scope }));
      expect(failure.failure).toBe('cross-scope');
      expect(failure.subject).toBe(`${field}=${value}`);
    }
  });

  it('names the key it refused on when a row leaves it out', () => {
    for (const field of ['unitId', 'campaignId', 'profileId', 'showAndSellId'] as const) {
      const row = { ...line('o-1', 'camp-devon'), [field]: null };
      const scope = { unitId: 'unit-1', campaignId: 'camp-devon', profileId: 'prof-devon', showAndSellId: 'ss-1' };
      const failure = refusalOf(() => validateReportDataset({ rows: [row], pages: 1 }, { scope }));
      expect(failure.failure).toBe('cross-scope');
      expect(failure.subject).toBe(`${field}=missing`);
    }
  });

  it('proves nothing about scope it was not asked about', () => {
    const rows = [line('o-1', 'camp-devon'), line('o-2', 'camp-emery')];

    expect(validateReportDataset({ rows, pages: 1 }).rows).toHaveLength(2);
  });
});

describe('validateReportDataset proves one version picture', () => {
  it('reports the versions the dataset was assembled from', () => {
    const rows = [inventory('prod-a', 3), inventory('prod-b', 1)];

    const validated = validateReportDataset({ rows, pages: 1 }, { versions: inventorySource });

    expect(validated.versions).toEqual({ 'balance:prod-a': 3, 'balance:prod-b': 1 });
  });

  it('refuses the current-version race: one record read at two versions', () => {
    // Page one arrived before a write, page two after it.
    const rows = [inventory('prod-a', 3), inventory('prod-a', 4)];

    const failure = refusalOf(() => validateReportDataset({ rows, pages: 2 }, { versions: inventorySource }));

    expect(failure.failure).toBe('version-conflict');
    expect(failure.subject).toBe('balance:prod-a');
    expect(failure.message).toContain('two pictures');
  });

  it('refuses a record that moved while the report was being read', () => {
    const rows = [inventory('prod-a', 3), inventory('prod-b', 7)];

    const failure = refusalOf(() =>
      validateReportDataset(
        { rows, pages: 1 },
        { versions: inventorySource, startedWith: { 'balance:prod-a': 3, 'balance:prod-b': 6 } },
      ),
    );

    expect(failure.failure).toBe('version-mismatch');
    expect(failure.subject).toBe('balance:prod-b');
    expect(failure.message).toContain('Reload');
  });

  it('accepts the versions the screen started with, and a record it never held', () => {
    const rows = [inventory('prod-a', 3)];

    expect(() =>
      validateReportDataset(
        { rows, pages: 1 },
        { versions: inventorySource, startedWith: { 'balance:prod-a': 3, 'balance:gone': 9 } },
      ),
    ).not.toThrow();
  });

  it('carries the version rule for custody, allocation, and obligation rows too', () => {
    const source = {
      sourceId: (r: { weOweId: string }) => `obligation:${r.weOweId}`,
      version: (r: { version: number }) => r.version,
    };
    const rows = [
      { weOweId: 'wo-1', version: 2 },
      { weOweId: 'wo-1', version: 2 },
    ];

    expect(collectVersions(rows, source)).toEqual({ 'obligation:wo-1': 2 });
    expect(
      refusalOf(() =>
        collectVersions(
          [
            { weOweId: 'wo-1', version: 2 },
            { weOweId: 'wo-1', version: 3 },
          ],
          source,
        ),
      ).failure,
    ).toBe('version-conflict');
  });
});

describe('the current-state version sources', () => {
  it('keys a balance, an allocation, a custody row, and an obligation by the key the write path uses', () => {
    expect(inventoryBalanceSource.sourceId({ unitCampaignId: 'uc-1', productId: 'p-1', version: 2 })).toBe(
      'balance:uc-1:p-1',
    );
    expect(
      inventoryAllocationSource.sourceId({
        unitCampaignId: 'uc-1',
        productId: 'p-1',
        showAndSellId: 'ss-1',
        version: 1,
      }),
    ).toBe('allocation:uc-1:p-1:ss-1');
    expect(
      custodyBalanceSource.sourceId({ unitCampaignId: 'uc-1', productId: 'p-1', profileId: 'prof-1', version: 4 }),
    ).toBe('custody:uc-1:p-1:prof-1');
    expect(obligationSource.sourceId({ weOweId: 'wo-1', version: 3 })).toBe('obligation:wo-1');
  });

  it('refuses a record that moved between the reads one report is assembled from', () => {
    const balances = collectVersions(
      [{ unitCampaignId: 'uc-1', productId: 'p-1', version: 2 }],
      inventoryBalanceSource,
    );
    const custody = collectVersions(
      [{ unitCampaignId: 'uc-1', productId: 'p-1', profileId: 'prof-1', version: 5 }],
      custodyBalanceSource,
    );

    expect(mergeVersionPictures([balances, custody])).toEqual({ 'balance:uc-1:p-1': 2, 'custody:uc-1:p-1:prof-1': 5 });

    const twiceRead = collectVersions([{ weOweId: 'wo-1', version: 3 }], obligationSource);
    const moved = collectVersions([{ weOweId: 'wo-1', version: 4 }], obligationSource);
    const failure = refusalOf(() => mergeVersionPictures([twiceRead, moved]));

    expect(failure.failure).toBe('version-conflict');
    expect(failure.subject).toBe('obligation:wo-1');
  });

  it('keys custody by the custody row itself, not by the campaign printed beside it', () => {
    // One Scout's stock of one product in one Unit Campaign is one record. Two rows
    // naming it under different Scout Campaigns are one record read twice, and one
    // row's version cannot vouch for the other's quantity.
    const first = { unitCampaignId: 'uc-1', productId: 'p-1', profileId: 'prof-1', version: 4 };
    const sameRecord = { unitCampaignId: 'uc-1', productId: 'p-1', profileId: 'prof-1', version: 5 };

    expect(() => collectVersions([first, sameRecord], custodyBalanceSource)).toThrow(ReportValidationError);
    expect(refusalOf(() => collectVersions([first, sameRecord], custodyBalanceSource)).subject).toBe(
      'custody:uc-1:p-1:prof-1',
    );
  });

  it('catches one allocation read at two versions inside a single walk', () => {
    const first = { unitCampaignId: 'uc-1', productId: 'p-1', showAndSellId: 'ss-1', version: 3 };
    const moved = { unitCampaignId: 'uc-1', productId: 'p-1', showAndSellId: 'ss-1', version: 4 };

    expect(collectVersions([first], inventoryAllocationSource)).toEqual({ 'allocation:uc-1:p-1:ss-1': 3 });
    expect(refusalOf(() => collectVersions([first, moved], inventoryAllocationSource)).failure).toBe(
      'version-conflict',
    );
  });
});

describe('validateFinalizationDataset proves one historical version', () => {
  const finalization: FinalizationRecord = {
    finalizationId: 'fin-3',
    versionNumber: 3,
    showAndSellId: 'ss-1',
    previousFinalizationId: 'fin-2',
  };
  const previous: FinalizationRecord = {
    finalizationId: 'fin-2',
    versionNumber: 2,
    showAndSellId: 'ss-1',
    previousFinalizationId: 'fin-1',
  };
  const first: FinalizationRecord = {
    finalizationId: 'fin-1',
    versionNumber: 1,
    showAndSellId: 'ss-1',
    previousFinalizationId: null,
  };
  const chain = [finalization, previous, first];

  function children(overrides: Partial<FinalizationChildren> = {}): FinalizationChildren {
    const at = (id: string): SnapshotCollection => ({
      rows: [{ finalizationId: id }],
      pages: 1,
      limit: 50,
      complete: true,
    });
    return {
      sales: at('fin-3'),
      work: at('fin-3'),
      returns: at('fin-3'),
      credits: at('fin-3'),
      ...overrides,
    };
  }

  it('accepts a version whose four collections all belong to it', () => {
    const versions = validateFinalizationDataset({
      finalizationId: 'fin-3',
      showAndSellId: 'ss-1',
      finalization,
      chain,
      children: children(),
    });

    expect(versions).toEqual({ 'finalization:fin-3': 3, 'finalization:fin-2': 2, 'finalization:fin-1': 1 });
  });

  it('refuses a dataset assembled from a different version than the report names', () => {
    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization: { ...finalization, finalizationId: 'fin-2' },
        children: children(),
      }),
    );

    expect(failure.failure).toBe('wrong-finalization');
    expect(failure.subject).toBe('fin-2');
  });

  it('refuses one collection row that came from another version', () => {
    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization,
        chain,
        children: children({ credits: { rows: [{ finalizationId: 'fin-2' }], pages: 1, limit: 50, complete: true } }),
      }),
    );

    expect(failure.failure).toBe('wrong-finalization');
    expect(failure.subject).toBe('fin-2');
  });

  it('refuses a chain that names a version the report never read', () => {
    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization,
        chain: [finalization],
        children: children(),
      }),
    );

    expect(failure.failure).toBe('broken-chain');
    expect(failure.subject).toBe('fin-2');
  });

  it('refuses a chain head that disagrees with the detail read about the version number', () => {
    // The chain walks cleanly on its own; only the detail read answers a different
    // version number for the same id. The picture would then be published from a
    // version the chain no longer holds, which no amount of consistent history fixes.
    const detail: FinalizationRecord = { ...finalization, versionNumber: 5 };
    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        showAndSellId: 'ss-1',
        finalization: detail,
        chain,
        children: children(),
      }),
    );

    expect(failure.failure).toBe('wrong-finalization');
    expect(failure.subject).toBe('fin-3');
  });

  it('refuses a chain head that disagrees with the detail read about what it replaced', () => {
    const detail: FinalizationRecord = { ...finalization, previousFinalizationId: 'fin-9' };
    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        showAndSellId: 'ss-1',
        finalization: detail,
        chain,
        children: children(),
      }),
    );

    expect(failure.failure).toBe('wrong-finalization');
    expect(failure.subject).toBe('fin-3');
  });

  it('refuses a discovery list that names one version twice at two version numbers', () => {
    // A map over the chain would keep the last copy, so the walk would follow version 1
    // while the detail comparison inspected version 2, and the returned picture would say
    // version 1 for a report assembled from a version 2 detail.
    const duplicate: FinalizationRecord = { ...finalization, versionNumber: 1, previousFinalizationId: null };

    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization,
        chain: [finalization, duplicate, previous, first],
        children: children(),
      }),
    );

    expect(failure.failure).toBe('broken-chain');
    expect(failure.subject).toBe('fin-3');
  });

  it('accepts one version named twice by two reads that agree about it', () => {
    const versions = validateFinalizationDataset({
      finalizationId: 'fin-3',
      finalization,
      chain: [finalization, { ...finalization }, previous, first],
      children: children(),
    });

    expect(versions).toEqual({ 'finalization:fin-3': 3, 'finalization:fin-2': 2, 'finalization:fin-1': 1 });
  });

  it('reports the versions the walk actually traversed, not the rows it was handed', () => {
    const versions = validateFinalizationDataset({
      finalizationId: 'fin-3',
      finalization,
      chain: [first, previous, finalization],
      children: children(),
    });

    expect(Object.keys(versions)).toEqual(['finalization:fin-3', 'finalization:fin-2', 'finalization:fin-1']);
  });

  it('refuses a summary copy followed by a detail-shaped copy of the same version in another event', () => {
    // The discovery summary states no event and the detail read does, so the copy that
    // carries the disagreement can be the one a map-over-id would throw away. The older
    // version arrives as a bare summary first and as a detail-shaped copy naming ss-2
    // second: the event evidence of both copies is checked, not only the retained one.
    const summary: FinalizationRecord = { finalizationId: 'fin-2', versionNumber: 2, previousFinalizationId: 'fin-1' };
    const foreignDetail: FinalizationRecord = { ...summary, showAndSellId: 'ss-2' };

    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        showAndSellId: 'ss-1',
        finalization,
        chain: [finalization, summary, foreignDetail, first],
        children: children(),
      }),
    );

    expect(failure.failure).toBe('cross-scope');
    expect(failure.subject).toBe('showAndSellId=ss-2');
  });

  it('refuses two copies of one version that name different events, even unscoped', () => {
    const summary: FinalizationRecord = {
      finalizationId: 'fin-2',
      versionNumber: 2,
      showAndSellId: 'ss-1',
      previousFinalizationId: 'fin-1',
    };
    const foreign: FinalizationRecord = { ...summary, showAndSellId: 'ss-2' };

    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization,
        chain: [finalization, summary, foreign, first],
        children: children(),
      }),
    );

    expect(failure.failure).toBe('cross-scope');
    expect(failure.subject).toBe('showAndSellId=ss-2');
  });

  it('refuses a summary plus two detail copies of one version naming different events, in either order', () => {
    // The report names no event here, so nothing above the index can catch this. The bare
    // summary is indexed first and survives, and each detail copy is compared to that
    // survivor -- which states no event -- so the two details are never compared to each
    // other. Both orders have to refuse.
    const summary: FinalizationRecord = { finalizationId: 'fin-2', versionNumber: 2, previousFinalizationId: 'fin-1' };
    const firstDetail: FinalizationRecord = { ...summary, showAndSellId: 'ss-1' };
    const foreignDetail: FinalizationRecord = { ...summary, showAndSellId: 'ss-2' };

    for (const copies of [
      [firstDetail, foreignDetail],
      [foreignDetail, firstDetail],
    ] as const) {
      const failure = refusalOf(() =>
        validateFinalizationDataset({
          finalizationId: 'fin-3',
          finalization,
          chain: [finalization, summary, copies[0], copies[1], first],
          children: children(),
        }),
      );

      expect(failure.failure).toBe('cross-scope');
      expect(failure.subject).toBe(`showAndSellId=${copies[1].showAndSellId}`);
    }
  });

  it('accepts a summary plus two detail copies that agree on the event', () => {
    const summary: FinalizationRecord = { finalizationId: 'fin-2', versionNumber: 2, previousFinalizationId: 'fin-1' };
    const detail: FinalizationRecord = { ...summary, showAndSellId: 'ss-1' };

    const versions = validateFinalizationDataset({
      finalizationId: 'fin-3',
      finalization,
      chain: [finalization, summary, detail, { ...detail }, first],
      children: children(),
    });

    expect(versions).toEqual({ 'finalization:fin-3': 3, 'finalization:fin-2': 2, 'finalization:fin-1': 1 });
  });

  it('refuses a chain that does not contain the version the report names', () => {
    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization,
        chain: [previous, first],
        children: children(),
      }),
    );

    expect(failure.failure).toBe('broken-chain');
    expect(failure.subject).toBe('fin-3');
  });

  it('refuses a chain that skips a version', () => {
    const third: FinalizationRecord = { finalizationId: 'fin-3', versionNumber: 3, previousFinalizationId: 'fin-1' };

    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization: third,
        chain: [third, first],
        children: children(),
      }),
    );

    expect(failure.failure).toBe('broken-chain');
    expect(failure.subject).toBe('fin-1');
  });

  it('refuses a chain that stops short of the first approval', () => {
    const truncated = [finalization, previous];

    const failure = refusalOf(() =>
      validateFinalizationDataset({ finalizationId: 'fin-3', finalization, chain: truncated, children: children() }),
    );

    expect(failure.failure).toBe('broken-chain');
    expect(failure.subject).toBe('fin-1');
  });

  it('refuses a chain that ends at a version that is not the first approval', () => {
    // A chain that stops somewhere in the middle still walks, still links, and still
    // leaves the report describing half the event's history.
    const stopped: FinalizationRecord = {
      finalizationId: 'fin-2',
      versionNumber: 2,
      showAndSellId: 'ss-1',
      previousFinalizationId: null,
    };

    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization,
        chain: [finalization, stopped],
        children: children(),
      }),
    );

    expect(failure.failure).toBe('broken-chain');
    expect(failure.subject).toBe('fin-2');
  });

  it('refuses a chain that loops back on itself', () => {
    const a: FinalizationRecord = { finalizationId: 'fin-3', versionNumber: 3, previousFinalizationId: 'fin-2' };
    const b: FinalizationRecord = { finalizationId: 'fin-2', versionNumber: 2, previousFinalizationId: 'fin-3' };

    const failure = refusalOf(() =>
      validateFinalizationDataset({ finalizationId: 'fin-3', finalization: a, chain: [a, b], children: children() }),
    );

    expect(failure.failure).toBe('broken-chain');
    expect(failure.subject).toBe('fin-3');
  });

  it('refuses a report that names a chain with no versions in it', () => {
    const failure = refusalOf(() =>
      validateFinalizationDataset({ finalizationId: 'fin-3', finalization, chain: [], children: children() }),
    );

    expect(failure.failure).toBe('missing-finalization');
  });

  it('refuses a first approval whose record claims it replaced something', () => {
    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-1',
        finalization: { finalizationId: 'fin-1', versionNumber: 1, previousFinalizationId: 'fin-0' },
        children: children(),
      }),
    );

    expect(failure.failure).toBe('broken-chain');
    expect(failure.subject).toBe('fin-0');
  });

  it('refuses each missing child page by name', () => {
    for (const name of ['sales', 'work', 'returns', 'credits'] as const) {
      const missing = children();
      delete missing[name];
      const failure = refusalOf(() =>
        validateFinalizationDataset({ finalizationId: 'fin-3', finalization, chain, children: missing }),
      );
      expect(failure.failure).toBe('missing-child');
      expect(failure.subject).toBe(name);
    }
  });

  it('refuses a child collection that answered rows without ever finishing a page', () => {
    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization,
        chain,
        children: children({ sales: { rows: [{ finalizationId: 'fin-3' }], pages: 0, limit: 50, complete: true } }),
      }),
    );

    expect(failure.failure).toBe('missing-child');
    expect(failure.subject).toBe('sales');
  });

  it('accepts a version that froze no rows in a collection, once the page was read', () => {
    const versions = validateFinalizationDataset({
      finalizationId: 'fin-3',
      finalization,
      chain,
      children: children({ returns: { rows: [], pages: 1, limit: 50, complete: true } }),
    });

    expect(versions['finalization:fin-3']).toBe(3);
  });

  it('refuses a child collection the loader stopped short of finishing', () => {
    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization,
        chain,
        children: children({
          work: { rows: [{ finalizationId: 'fin-3' }], pages: 1, limit: 50, complete: false } as never,
        }),
      }),
    );

    expect(failure.failure).toBe('missing-child');
    expect(failure.subject).toBe('work');
  });

  it('refuses a chain version that belongs to another event', () => {
    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        showAndSellId: 'ss-1',
        finalization,
        chain: [finalization, { ...previous, showAndSellId: 'ss-2' }, first],
        children: children(),
      }),
    );

    expect(failure.failure).toBe('cross-scope');
    expect(failure.subject).toBe('showAndSellId=ss-2');
  });

  it('refuses a discovery chain whose head contradicts the finalization detail', () => {
    // The discovery summary names the version and its predecessor without an event; the
    // detail names the event. A summary that walked version 1 against a detail read at
    // version 2 proves the chain's history, not this report's.
    const detail: FinalizationRecord = {
      finalizationId: 'fin-3',
      versionNumber: 2,
      showAndSellId: 'ss-1',
      previousFinalizationId: 'fin-2',
    };
    const summaryHead: FinalizationRecord = {
      finalizationId: 'fin-3',
      versionNumber: 1,
      previousFinalizationId: null,
    };

    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        finalization: detail,
        chain: [summaryHead, previous, first],
        children: children(),
      }),
    );

    expect(failure.failure).toBe('wrong-finalization');
    expect(failure.subject).toBe('fin-3');
  });

  it('refuses a detail read that belongs to another event than the report names', () => {
    // The detail is checked in its own right, whether or not the chain walk ever sees it:
    // a summary chain carries no event to disagree with.
    const detail: FinalizationRecord = { ...finalization, showAndSellId: 'ss-2' };

    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        showAndSellId: 'ss-1',
        finalization: detail,
        chain,
        children: children(),
      }),
    );

    expect(failure.failure).toBe('cross-scope');
    expect(failure.subject).toBe('showAndSellId=ss-2');
  });

  it('refuses a version that belongs to another event', () => {
    const head: FinalizationRecord = { ...finalization, showAndSellId: 'ss-2' };

    const failure = refusalOf(() =>
      validateFinalizationDataset({
        finalizationId: 'fin-3',
        showAndSellId: 'ss-1',
        finalization: head,
        chain: [head, previous, first],
        children: children(),
      }),
    );

    expect(failure.failure).toBe('cross-scope');
    expect(failure.subject).toBe('showAndSellId=ss-2');
  });
});
