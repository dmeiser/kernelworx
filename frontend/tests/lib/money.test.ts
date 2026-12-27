import { describe, it, expect } from 'vitest';
import { formatCents, centsToDollarInput, parseDollarsToCents } from '../../src/lib/money';

describe('lib/money', () => {
  describe('formatCents', () => {
    it('formats positive cents as USD display strings', () => {
      expect(formatCents(1250)).toBe('$12.50');
      expect(formatCents(5)).toBe('$0.05');
      expect(formatCents(99)).toBe('$0.99');
      expect(formatCents(100)).toBe('$1.00');
      expect(formatCents(1200)).toBe('$12.00');
    });

    it('renders zero as $0.00', () => {
      expect(formatCents(0)).toBe('$0.00');
    });

    it('renders null and undefined as $0.00', () => {
      expect(formatCents(null)).toBe('$0.00');
      expect(formatCents(undefined)).toBe('$0.00');
    });

    it('renders non-finite inputs (NaN, Infinity, -Infinity) as $0.00', () => {
      expect(formatCents(NaN)).toBe('$0.00');
      expect(formatCents(Infinity)).toBe('$0.00');
      expect(formatCents(-Infinity)).toBe('$0.00');
    });

    it('formats negative cents with the sign before the currency symbol', () => {
      expect(formatCents(-500)).toBe('-$5.00');
      expect(formatCents(-1250)).toBe('-$12.50');
      expect(formatCents(-5)).toBe('-$0.05');
    });

    it('thousands-separates dollars, matching Intl.NumberFormat USD output', () => {
      expect(formatCents(123456)).toBe('$1,234.56');
      expect(formatCents(1000000)).toBe('$10,000.00');
      expect(formatCents(-123456)).toBe('-$1,234.56');
    });

    it('matches Intl.NumberFormat USD formatting for the equivalent dollars', () => {
      const intl = new Intl.NumberFormat('en-US', {
        style: 'currency',
        currency: 'USD',
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      });
      for (const cents of [0, 1, 5, 99, 100, 1250, 123456, 1000000, 987654321]) {
        expect(formatCents(cents)).toBe(intl.format(cents / 100));
      }
    });
  });

  describe('centsToDollarInput', () => {
    it('formats positive cents as plain dollar input values', () => {
      expect(centsToDollarInput(1250)).toBe('12.50');
      expect(centsToDollarInput(5)).toBe('0.05');
      expect(centsToDollarInput(99)).toBe('0.99');
      expect(centsToDollarInput(1200)).toBe('12.00');
    });

    it('renders zero as 0.00', () => {
      expect(centsToDollarInput(0)).toBe('0.00');
    });

    it('renders null and undefined as 0.00', () => {
      expect(centsToDollarInput(null)).toBe('0.00');
      expect(centsToDollarInput(undefined)).toBe('0.00');
    });

    it('renders non-finite inputs (NaN, Infinity, -Infinity) as 0.00', () => {
      expect(centsToDollarInput(NaN)).toBe('0.00');
      expect(centsToDollarInput(Infinity)).toBe('0.00');
      expect(centsToDollarInput(-Infinity)).toBe('0.00');
    });

    it('formats negative cents with a leading minus', () => {
      expect(centsToDollarInput(-500)).toBe('-5.00');
      expect(centsToDollarInput(-1250)).toBe('-12.50');
      expect(centsToDollarInput(-5)).toBe('-0.05');
    });

    it('omits thousands separators', () => {
      expect(centsToDollarInput(123456)).toBe('1234.56');
      expect(centsToDollarInput(-123456)).toBe('-1234.56');
    });
  });

  describe('parseDollarsToCents', () => {
    it('parses whole-dollar strings', () => {
      expect(parseDollarsToCents('12')).toBe(1200);
      expect(parseDollarsToCents('0')).toBe(0);
    });

    it('parses one- and two-decimal strings', () => {
      expect(parseDollarsToCents('12.5')).toBe(1250);
      expect(parseDollarsToCents('12.50')).toBe(1250);
      expect(parseDollarsToCents('12.05')).toBe(1205);
      expect(parseDollarsToCents('0.01')).toBe(1);
      expect(parseDollarsToCents('0.99')).toBe(99);
    });

    it('strips an optional leading $ and surrounding whitespace', () => {
      expect(parseDollarsToCents('$12.50')).toBe(1250);
      expect(parseDollarsToCents('$12')).toBe(1200);
      expect(parseDollarsToCents('  12.50  ')).toBe(1250);
      expect(parseDollarsToCents('\t12\n')).toBe(1200);
      expect(parseDollarsToCents('$0.00')).toBe(0);
    });

    it('accepts numeric input, converted safely via String', () => {
      expect(parseDollarsToCents(12)).toBe(1200);
      expect(parseDollarsToCents(12.5)).toBe(1250);
      expect(parseDollarsToCents(0)).toBe(0);
      expect(parseDollarsToCents(0.01)).toBe(1);
    });

    it('rejects negative values', () => {
      expect(parseDollarsToCents('-5')).toBeNull();
      expect(parseDollarsToCents('-5.00')).toBeNull();
      expect(parseDollarsToCents('$-5')).toBeNull();
      expect(parseDollarsToCents(-5)).toBeNull();
    });

    it('rejects more than two decimal places', () => {
      expect(parseDollarsToCents('12.500')).toBeNull();
      expect(parseDollarsToCents('12.505')).toBeNull();
      expect(parseDollarsToCents('0.123')).toBeNull();
    });

    it('rejects non-numeric and empty input', () => {
      expect(parseDollarsToCents('abc')).toBeNull();
      expect(parseDollarsToCents('')).toBeNull();
      expect(parseDollarsToCents('   ')).toBeNull();
      expect(parseDollarsToCents('12x')).toBeNull();
      expect(parseDollarsToCents('x12')).toBeNull();
      expect(parseDollarsToCents('$')).toBeNull();
      expect(parseDollarsToCents('$$5')).toBeNull();
    });

    it('rejects scientific notation', () => {
      expect(parseDollarsToCents('1e5')).toBeNull();
      expect(parseDollarsToCents('1E5')).toBeNull();
      expect(parseDollarsToCents('1.2e3')).toBeNull();
      expect(parseDollarsToCents(1e21)).toBeNull();
    });

    it('rejects malformed decimal shapes', () => {
      expect(parseDollarsToCents('12.')).toBeNull();
      expect(parseDollarsToCents('.5')).toBeNull();
      expect(parseDollarsToCents('.')).toBeNull();
      expect(parseDollarsToCents('+12')).toBeNull();
      expect(parseDollarsToCents('1 2')).toBeNull();
      expect(parseDollarsToCents('1,234.56')).toBeNull();
    });

    it('rejects non-finite numbers', () => {
      expect(parseDollarsToCents(NaN)).toBeNull();
      expect(parseDollarsToCents(Infinity)).toBeNull();
      expect(parseDollarsToCents(-Infinity)).toBeNull();
    });

    it('round-trips every cent value through centsToDollarInput exactly', () => {
      for (const cents of [0, 1, 5, 9, 10, 50, 99, 100, 1250, 1205, 123456, 1000000]) {
        expect(parseDollarsToCents(centsToDollarInput(cents))).toBe(cents);
      }
    });

    it('round-trips display values without thousands separators', () => {
      // formatCents adds commas at $1,000+, which parseDollarsToCents
      // (input-field parser) rejects; values under $1,000 round-trip.
      for (const cents of [0, 1, 5, 99, 100, 99999]) {
        expect(parseDollarsToCents(formatCents(cents))).toBe(cents);
      }
      expect(parseDollarsToCents('$1,234.56')).toBeNull();
    });

    it('never drifts through float multiplication', () => {
      // 19.99 * 3 === 59.970000000000006 in IEEE-754; Math.round of that
      // times 100 would give 5997 only by luck of rounding, but the regex
      // parser is exact by construction.
      expect(parseDollarsToCents('59.97')).toBe(5997);
      expect(parseDollarsToCents('0.07')).toBe(7);
      expect(parseDollarsToCents('8.99')).toBe(899);
    });
  });
});
