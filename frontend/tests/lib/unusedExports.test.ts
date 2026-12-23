import { describe, expect, it } from 'vitest';
import * as finalization from '../../src/lib/finalization';
import * as saleDesk from '../../src/lib/saleDesk';
import * as showSell from '../../src/lib/showSell';

describe('removed unused Show & Sell library exports', () => {
  it('does not export finalizationIntent or refreshAfterFinalization from finalization', () => {
    expect('finalizationIntent' in finalization).toBe(false);
    expect('refreshAfterFinalization' in finalization).toBe(false);
  });

  it('does not export BUILTIN_METHOD_CODES or WE_OWE_STATUS_OPTIONS from saleDesk', () => {
    expect('BUILTIN_METHOD_CODES' in saleDesk).toBe(false);
    expect('WE_OWE_STATUS_OPTIONS' in saleDesk).toBe(false);
  });

  it('does not export SIGNUP_STATUS_LABELS from showSell', () => {
    expect('SIGNUP_STATUS_LABELS' in showSell).toBe(false);
  });
});
