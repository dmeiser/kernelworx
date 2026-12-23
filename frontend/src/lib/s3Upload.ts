export const S3_FETCH_OPTIONS: Readonly<RequestInit> = Object.freeze({
  credentials: 'omit',
  cache: 'no-store',
  referrerPolicy: 'no-referrer',
});

export function assertHttpsUrl(rawUrl: string, errorMessage = 'Storage URL must use HTTPS.'): void {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new Error(errorMessage);
  }
  if (parsed.protocol !== 'https:') {
    throw new Error(errorMessage);
  }
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function decodeFieldsInput(fields: string | Record<string, unknown>): unknown {
  if (typeof fields !== 'string') {
    return fields;
  }
  try {
    return JSON.parse(fields);
  } catch {
    throw new Error('Upload fields must be valid JSON.');
  }
}

function parseUploadFields(fields: string | Record<string, unknown>): [string, string][] {
  const parsed = decodeFieldsInput(fields);
  if (!isPlainObject(parsed)) {
    throw new Error('Upload fields must be a plain object with string values.');
  }
  const entries: [string, string][] = [];
  for (const [key, value] of Object.entries(parsed)) {
    if (typeof value !== 'string') {
      throw new Error('Upload fields must be a plain object with string values.');
    }
    entries.push([key, value]);
  }
  return entries;
}

export async function uploadToS3(
  uploadUrl: string,
  fields: string | Record<string, unknown>,
  file: File,
  errorMessage = 'Failed to upload file to S3',
): Promise<void> {
  assertHttpsUrl(uploadUrl, 'Upload URL must use HTTPS.');
  const fieldEntries = parseUploadFields(fields);
  const formData = new FormData();
  for (const [key, value] of fieldEntries) {
    formData.append(key, value);
  }
  formData.append('file', file);

  const response = await fetch(uploadUrl, {
    method: 'POST',
    body: formData,
    ...S3_FETCH_OPTIONS,
  });
  if (!response.ok) {
    throw new Error(errorMessage);
  }
}
