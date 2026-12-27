/**
 * Money helpers for the integer-cents money model.
 *
 * Every money field in the GraphQL schema (`priceCents`, `pricePerUnitCents`,
 * `subtotalCents`, `totalAmountCents`, `totalRevenueCents`) is an integer
 * number of cents. These helpers convert between that representation and
 * display/input strings without ever multiplying or dividing a float by 100:
 * formatting splits with integer division/modulo, and parsing matches the
 * decimal string with a regex and pads the fractional part, so `0.01`-scale
 * values cannot drift through IEEE-754 rounding.
 */

/**
 * Format integer cents as a USD display string.
 *
 * Null/undefined and non-finite numbers (`NaN`, `Infinity`, `-Infinity`)
 * render as `$0.00` (absent or non-finite money is zero money in every
 * surface that uses this). Negative cents render as `-$5.00`, matching
 * `Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })`
 * output for the equivalent dollar amount, including thousands separators
 * (`$1,234.56`).
 *
 * @param cents - Integer cents (GraphQL `Int` fields); null/undefined/non-finite -> `$0.00`
 * @returns Formatted currency string, e.g. `1250` -> `"$12.50"`
 */
export function formatCents(cents: number | null | undefined): string {
  if (cents === null || cents === undefined || !Number.isFinite(cents)) {
    return '$0.00';
  }
  const isNegative = cents < 0;
  const absoluteCents = Math.abs(cents);
  const dollars = Math.floor(absoluteCents / 100);
  const remainderCents = absoluteCents % 100;
  const dollarsWithCommas = new Intl.NumberFormat('en-US').format(dollars);
  const sign = isNegative ? '-' : '';
  return `${sign}$${dollarsWithCommas}.${String(remainderCents).padStart(2, '0')}`;
}

/**
 * Format integer cents as a plain dollar input value (no currency symbol,
 * no thousands separators), suitable for `<input type="text">` fields that
 * feed {@link parseDollarsToCents} back on save.
 *
 * Null/undefined and non-finite numbers (`NaN`, `Infinity`, `-Infinity`)
 * render as `0.00`; negative cents keep their sign (`-500` -> `"-5.00"`).
 *
 * @param cents - Integer cents (GraphQL `Int` fields); null/undefined/non-finite -> `"0.00"`
 * @returns Dollar input string, e.g. `1250` -> `"12.50"`
 */
export function centsToDollarInput(cents: number | null | undefined): string {
  if (cents === null || cents === undefined || !Number.isFinite(cents)) {
    return '0.00';
  }
  const isNegative = cents < 0;
  const absoluteCents = Math.abs(cents);
  const dollars = Math.floor(absoluteCents / 100);
  const remainderCents = absoluteCents % 100;
  const sign = isNegative ? '-' : '';
  return `${sign}${dollars}.${String(remainderCents).padStart(2, '0')}`;
}

/**
 * Exact decimal-string pattern: one or more digits, an optional fractional
 * part of at most two digits. Anchored, so no leading/trailing junk, no
 * sign, no scientific notation, no thousands separators.
 */
const DOLLARS_PATTERN = /^(\d+)(?:\.(\d{1,2}))?$/;

/**
 * Parse a user-typed dollar amount into integer cents.
 *
 * Accepts `"12"`, `"12.5"`, `"12.50"`, `"$12.50"`, and numeric `12` / `12.5`
 * (converted via `String(raw)`; non-finite numbers such as `NaN` or
 * `Infinity` stringify to values the pattern rejects). Surrounding whitespace
 * is trimmed.
 *
 * Rejects (returns `null`): negative values, more than two decimal places,
 * non-numeric text, the empty string, scientific notation (`"1e5"`), a bare
 * trailing dot (`"12."`), and a missing whole-number part (`".5"`).
 *
 * Parsing is string-regex based, never `Math.round(parseFloat(x) * 100)`, so
 * `"12.50"` is exactly 1250 cents regardless of float representation.
 *
 * @param raw - Dollar amount as a string or number
 * @returns Integer cents, or `null` when the input is not a valid amount
 */
export function parseDollarsToCents(raw: string | number): number | null {
  const text = String(raw).trim();
  const withoutCurrency = text.startsWith('$') ? text.slice(1) : text;
  const match = DOLLARS_PATTERN.exec(withoutCurrency);
  if (match === null) {
    return null;
  }
  const fraction = match[2] ?? '';
  return Number(`${match[1]}${fraction.padEnd(2, '0')}`);
}
