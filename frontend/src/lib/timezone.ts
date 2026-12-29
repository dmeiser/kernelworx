const IANA_TZ_RE = /^[A-Za-z0-9_+-]+(?:\/[A-Za-z0-9_+-]+)*$/;
const LOCAL_DATETIME_RE = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/;

export function pad2(value: number): string {
  return String(value).padStart(2, '0');
}

export function createZoneFormatter(timezone: string): Intl.DateTimeFormat | null {
  if (!IANA_TZ_RE.test(timezone)) return null;
  try {
    return new Intl.DateTimeFormat('en-US', {
      timeZone: timezone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      timeZoneName: 'short',
      hourCycle: 'h23',
    });
  } catch {
    return null;
  }
}

export function readDateParts(date: Date, formatter: Intl.DateTimeFormat): Record<string, string> {
  const parts: Record<string, string> = {};
  for (const part of formatter.formatToParts(date)) {
    parts[part.type] = part.value;
  }
  return parts;
}

export function formatZonedDateTime(date: Date, formatter: Intl.DateTimeFormat): string {
  const parts = readDateParts(date, formatter);
  return `${parts.year}${parts.month}${parts.day}T${parts.hour}${parts.minute}${parts.second}`;
}

export function getUtcOffsetMinutes(date: Date, formatter: Intl.DateTimeFormat): number {
  const parts = readDateParts(date, formatter);
  const zonedAsUtc = Date.UTC(
    Number(parts.year),
    Number(parts.month) - 1,
    Number(parts.day),
    Number(parts.hour),
    Number(parts.minute),
    Number(parts.second),
  );
  const roundedMs = Math.floor(date.getTime() / 1000) * 1000;
  return Math.round((zonedAsUtc - roundedMs) / 60000);
}

function toUtcLocalValue(date: Date): string {
  const y = String(date.getUTCFullYear()).padStart(4, '0');
  const mo = pad2(date.getUTCMonth() + 1);
  const d = pad2(date.getUTCDate());
  return `${y}-${mo}-${d}T${pad2(date.getUTCHours())}:${pad2(date.getUTCMinutes())}`;
}

export function toLocalInputValue(iso: string, timezone: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const formatter = createZoneFormatter(timezone);
  if (!formatter) return toUtcLocalValue(date);
  const parts = readDateParts(date, formatter);
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}

function parseValidatedLocalUtc(trimmed: string): number | null {
  const match = LOCAL_DATETIME_RE.exec(trimmed);
  if (!match) return null;
  const naiveUtc = Date.UTC(
    Number(match[1]),
    Number(match[2]) - 1,
    Number(match[3]),
    Number(match[4]),
    Number(match[5]),
    0,
  );
  // Comparing round-tripped UTC formatting rejects calendar rollovers and out-of-range fields.
  return toUtcLocalValue(new Date(naiveUtc)) === trimmed ? naiveUtc : null;
}

export function localInputToIso(localValue: string, timezone: string): string | null {
  const trimmed = localValue.trim();
  const naiveUtc = parseValidatedLocalUtc(trimmed);
  if (naiveUtc === null) return null;
  const formatter = createZoneFormatter(timezone);
  if (!formatter) return new Date(naiveUtc).toISOString();
  const firstGuess = naiveUtc - getUtcOffsetMinutes(new Date(naiveUtc), formatter) * 60_000;
  const resolved = naiveUtc - getUtcOffsetMinutes(new Date(firstGuess), formatter) * 60_000;
  const iso = new Date(resolved).toISOString();
  // Round-trip check rejects spring-forward DST gap times that shift when resolved.
  return toLocalInputValue(iso, timezone) === trimmed ? iso : null;
}
