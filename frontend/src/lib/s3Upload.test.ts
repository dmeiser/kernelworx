import { afterEach, describe, expect, it, vi } from 'vitest';
import { assertHttpsUrl, S3_FETCH_OPTIONS, uploadToS3 } from './s3Upload';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('uploadToS3', () => {
  it('posts JSON-encoded fields with the file last', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('fetch', fetchMock);
    const file = new File(['qr'], 'qr.png', { type: 'image/png' });

    await uploadToS3('https://s3.example.com/upload', JSON.stringify({ key: 'qr/key.png', policy: 'abc' }), file);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('https://s3.example.com/upload');
    expect(init.method).toBe('POST');
    expect(init.credentials).toBe('omit');
    expect(init.cache).toBe('no-store');
    expect(init.referrerPolicy).toBe('no-referrer');
    const formData = init.body as FormData;
    expect(formData.get('key')).toBe('qr/key.png');
    expect(formData.get('policy')).toBe('abc');
    expect(formData.get('file')).toBe(file);
    expect([...formData.keys()].pop()).toBe('file');
  });

  it('posts object fields with the file last', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('fetch', fetchMock);
    const file = new File(['qr'], 'qr.png', { type: 'image/png' });

    await uploadToS3('https://s3.example.com/upload', { key: 'qr/key.png', 'x-amz-signature': 'sig' }, file);

    const formData = (fetchMock.mock.calls[0][1] as RequestInit).body as FormData;
    expect(formData.get('key')).toBe('qr/key.png');
    expect(formData.get('x-amz-signature')).toBe('sig');
    expect([...formData.keys()].pop()).toBe('file');
  });

  it('throws the default message when storage rejects the upload', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 403 }));
    const file = new File(['qr'], 'qr.png', { type: 'image/png' });

    await expect(uploadToS3('https://s3.example.com/upload', { key: 'k' }, file)).rejects.toThrow(
      'Failed to upload file to S3',
    );
  });

  it('throws the caller-supplied message when storage rejects the upload', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 403 }));
    const file = new File(['qr'], 'qr.png', { type: 'image/png' });

    await expect(
      uploadToS3('https://s3.example.com/upload', { key: 'k' }, file, 'The image could not be sent to storage.'),
    ).rejects.toThrow('The image could not be sent to storage.');
  });

  it('rejects non-HTTPS and malformed upload URLs before calling fetch', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const file = new File(['qr'], 'qr.png', { type: 'image/png' });

    for (const badUrl of ['http://s3.example.com/upload', 'javascript:alert(1)', 'data:text/plain,hi', '/relative', '']) {
      await expect(uploadToS3(badUrl, { key: 'k' }, file)).rejects.toThrow('Upload URL must use HTTPS.');
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('rejects invalid JSON, non-plain objects, and non-string field values before calling fetch', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const file = new File(['qr'], 'qr.png', { type: 'image/png' });

    await expect(uploadToS3('https://s3.example.com/upload', '{not-json', file)).rejects.toThrow(
      'Upload fields must be valid JSON.',
    );

    const invalidFields: unknown[] = [
      'null',
      '[]',
      '"text"',
      '123',
      '{"key":"k","bad":1}',
      '{"key":"k","bad":null}',
      '{"key":"k","bad":true}',
      '{"key":"k","bad":{}}',
      '{"key":"k","bad":[]}',
      null,
      ['a'],
      new Date(),
      { key: 'k', bad: 42 },
      { key: 'k', bad: undefined },
    ];
    for (const fields of invalidFields) {
      await expect(
        uploadToS3('https://s3.example.com/upload', fields as string | Record<string, unknown>, file),
      ).rejects.toThrow('Upload fields must be a plain object with string values.');
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('accepts null-prototype plain objects with string values', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('fetch', fetchMock);
    const file = new File(['qr'], 'qr.png', { type: 'image/png' });
    const fields = Object.create(null) as Record<string, unknown>;
    fields.key = 'qr/null-proto.png';

    await uploadToS3('https://s3.example.com/upload', fields, file);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init).toMatchObject(S3_FETCH_OPTIONS);
    expect((init.body as FormData).get('key')).toBe('qr/null-proto.png');
  });
});

describe('assertHttpsUrl', () => {
  it('accepts https URLs and rejects other schemes or malformed values', () => {
    expect(() => assertHttpsUrl('https://s3.example.com/path?sig=abc')).not.toThrow();
    expect(() => assertHttpsUrl('HTTPS://s3.example.com/path')).not.toThrow();
    expect(() => assertHttpsUrl('http://s3.example.com/path', 'Must be HTTPS')).toThrow('Must be HTTPS');
    expect(() => assertHttpsUrl('not a url', 'Must be HTTPS')).toThrow('Must be HTTPS');
  });
});
