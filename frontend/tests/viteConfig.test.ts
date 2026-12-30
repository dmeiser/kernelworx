// @vitest-environment node
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import type { ConfigEnv } from 'vite';
import viteConfig, { buildViteConfig, normalizeApiProxyTarget } from '../vite.config';

describe('vite.config', () => {
  const originalEndpoint = process.env.VITE_API_ENDPOINT;
  const tempDirs: string[] = [];

  const createTempEnvDir = (mode: string, contents: string): string => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kw-vite-config-'));
    tempDirs.push(dir);
    fs.writeFileSync(path.join(dir, `.env.${mode}`), contents, 'utf8');
    return dir;
  };

  afterEach(() => {
    if (originalEndpoint === undefined) delete process.env.VITE_API_ENDPOINT;
    else process.env.VITE_API_ENDPOINT = originalEndpoint;
    for (const dir of tempDirs.splice(0)) {
      fs.rmSync(dir, { recursive: true, force: true });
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
    const envDir = createTempEnvDir(mode, 'VITE_API_ENDPOINT=https://env.example.com/api///\n');

    const config = buildViteConfig(mode, envDir);
    expect(config.server.proxy['/api']).toMatchObject({ target: 'https://env.example.com', changeOrigin: true });
    expect(config.preview.proxy['/api']).toMatchObject({ target: 'https://env.example.com', changeOrigin: true });
  });

  it('prefers process.env.VITE_API_ENDPOINT over mode env files and wires default export', () => {
    process.env.VITE_API_ENDPOINT = 'https://proc.example.com/v1///';
    const mode = 'vitest-proxy-override';
    const envDir = createTempEnvDir(mode, 'VITE_API_ENDPOINT=https://env.example.com/api\n');

    const config = buildViteConfig(mode, envDir);
    expect(config.server.proxy['/api']).toMatchObject({ target: 'https://proc.example.com/v1', changeOrigin: true });

    const defaultConfig = (viteConfig as (env: ConfigEnv) => ReturnType<typeof buildViteConfig>)({
      mode: 'development',
      command: 'serve',
    });
    expect(defaultConfig.server.proxy['/api']).toMatchObject({
      target: 'https://proc.example.com/v1',
      changeOrigin: true,
    });
  });
});
