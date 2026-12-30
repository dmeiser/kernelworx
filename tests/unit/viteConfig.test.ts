import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import viteConfig, { normalizeApiProxyTarget } from '../../frontend/vite.config';

const frontendDir = path.resolve(import.meta.dirname, '../../frontend');

describe('frontend/vite.config', () => {
  const originalEndpoint = process.env.VITE_API_ENDPOINT;
  const tempEnvFiles: string[] = [];

  afterEach(() => {
    if (originalEndpoint === undefined) delete process.env.VITE_API_ENDPOINT;
    else process.env.VITE_API_ENDPOINT = originalEndpoint;
    for (const file of tempEnvFiles.splice(0)) {
      fs.rmSync(file, { force: true });
    }
  });

  it('normalizes trailing slashes and /api suffix without mangling other stages', () => {
    expect(normalizeApiProxyTarget('')).toBe('http://localhost:8000');
    expect(normalizeApiProxyTarget('/relative')).toBe('/relative');
    expect(normalizeApiProxyTarget('https://example.com/api///')).toBe('https://example.com');
    expect(normalizeApiProxyTarget('https://example.com/v1/')).toBe('https://example.com/v1');
    expect(normalizeApiProxyTarget('https://example.com/v1/api')).toBe('https://example.com/v1');
  });

  it('loads VITE_API_ENDPOINT from mode env file when process.env is unset', () => {
    delete process.env.VITE_API_ENDPOINT;
    const mode = 'vitest-proxy-check';
    const envFile = path.join(frontendDir, `.env.${mode}`);
    fs.writeFileSync(envFile, 'VITE_API_ENDPOINT=https://env.example.com/api///\n', 'utf8');
    tempEnvFiles.push(envFile);

    const config = (viteConfig as (env: { mode: string; command: string }) => Record<string, unknown>)({
      mode,
      command: 'serve',
    });
    const server = config.server as { proxy: Record<string, { target: string; changeOrigin: boolean }> };
    const preview = config.preview as { proxy: Record<string, { target: string; changeOrigin: boolean }> };
    expect(server.proxy['/api']).toMatchObject({ target: 'https://env.example.com', changeOrigin: true });
    expect(preview.proxy['/api']).toMatchObject({ target: 'https://env.example.com', changeOrigin: true });
  });

  it('prefers process.env.VITE_API_ENDPOINT over mode env files', () => {
    process.env.VITE_API_ENDPOINT = 'https://proc.example.com/v1///';
    const mode = 'vitest-proxy-override';
    const envFile = path.join(frontendDir, `.env.${mode}`);
    fs.writeFileSync(envFile, 'VITE_API_ENDPOINT=https://env.example.com/api\n', 'utf8');
    tempEnvFiles.push(envFile);

    const config = (viteConfig as (env: { mode: string; command: string }) => Record<string, unknown>)({
      mode,
      command: 'serve',
    });
    const server = config.server as { proxy: Record<string, { target: string; changeOrigin: boolean }> };
    expect(server.proxy['/api']).toMatchObject({ target: 'https://proc.example.com/v1', changeOrigin: true });
  });
});
