import { afterEach, describe, expect, it, vi } from 'vitest';
import { uploadToS3 } from './s3Upload';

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
});
