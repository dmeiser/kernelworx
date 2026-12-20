export const dateToISO = (dateString: string): string => {
  if (!dateString || dateString.trim() === '') return '';
  return dateString.includes('T') ? dateString : `${dateString}T00:00:00.000Z`;
};

interface DateParts {
  year: number;
  month: number;
  day: number;
}

const parseDatePart = (dateString: string): DateParts | null => {
  const dateOnly = dateString.split('T')[0];
  const [year, month, day] = dateOnly.split('-').map(Number);
  const parsed = new Date(year, month - 1, day);

  if (
    Number.isNaN(parsed.getTime()) ||
    parsed.getFullYear() !== year ||
    parsed.getMonth() !== month - 1 ||
    parsed.getDate() !== day
  ) {
    return null;
  }

  return { year, month, day };
};

export const formatDisplayDate = (
  dateString: string | undefined | null,
  options?: Intl.DateTimeFormatOptions,
): string => {
  if (!dateString) return '';

  const parts = parseDatePart(dateString);
  if (!parts) return '';

  const date = new Date(parts.year, parts.month - 1, parts.day);
  return date.toLocaleDateString('en-US', options);
};
