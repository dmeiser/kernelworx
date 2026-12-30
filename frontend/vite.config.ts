/// <reference types="vitest" />
import { loadEnv } from 'vite';
import { defineConfig } from 'vitest/config';
import fs from 'fs';
import { execSync } from 'child_process';

const readGitOutput = (cmd: string): string => {
  try {
    return execSync(cmd).toString().trim();
  } catch {
    return 'unknown';
  }
};

const getBuildInfo = () => ({
  gitCommit: process.env.VITE_GIT_COMMIT || readGitOutput('git rev-parse --short HEAD'),
  gitBranch: process.env.VITE_GIT_BRANCH || readGitOutput('git rev-parse --abbrev-ref HEAD'),
});

const buildInfo = getBuildInfo();

const firstExistingPath = (paths: string[]): string | null => paths.find((p) => fs.existsSync(p)) ?? null;

const resolveHttpsConfig = () => {
  const keyPath = firstExistingPath(['.cert/key-local.pem', '.cert/key.pem']);
  const certPath = firstExistingPath(['.cert/cert-local.pem', '.cert/cert.pem']);

  if (!keyPath || !certPath) {
    return undefined;
  }

  return {
    key: fs.readFileSync(keyPath),
    cert: fs.readFileSync(certPath),
  };
};

export const normalizeApiProxyTarget = (raw = process.env.VITE_API_ENDPOINT): string => {
  if (!raw) return 'http://localhost:8000';
  if (!/^https?:\/\//.test(raw)) return raw;
  return raw.replace(/\/+$/, '').replace(/\/api$/, '');
};

const httpsConfig = resolveHttpsConfig();

const buildDefineConstants = () => ({
  __BUILD_TIME__: JSON.stringify(process.env.VITE_BUILD_TIME || new Date().toISOString()),
  __GIT_COMMIT__: JSON.stringify(process.env.VITE_GIT_COMMIT || buildInfo.gitCommit),
  __GIT_BRANCH__: JSON.stringify(process.env.VITE_GIT_BRANCH || buildInfo.gitBranch),
  __APP_VERSION__: JSON.stringify(process.env.npm_package_version || '0.0.0'),
});

export const buildViteConfig = (mode: string, envDir = import.meta.dirname) => {
  const env = loadEnv(mode, envDir, '');
  const apiProxy = {
    '/api': {
      target: normalizeApiProxyTarget(process.env.VITE_API_ENDPOINT || env.VITE_API_ENDPOINT),
      changeOrigin: true,
    },
  };

  return {
    define: buildDefineConstants(),
    server: {
      host: '0.0.0.0',
      port: 5173,
      strictPort: true,
      https: httpsConfig,
      proxy: apiProxy,
      hmr: {
        host: 'local.dev.appworx.app',
        protocol: 'wss',
        port: 5173,
      },
    },
    preview: {
      proxy: apiProxy,
    },
    test: {
      globals: true,
      environment: 'jsdom' as const,
      setupFiles: './tests/setup.ts',
      exclude: ['**/node_modules/**', '**/dist/**', '**/tests/e2e/**'],
      testTimeout: 20000,
      hookTimeout: 20000,
      teardownTimeout: 20000,
      coverage: {
        provider: 'v8' as const,
        reporter: ['text', 'json', 'html'],
        exclude: ['node_modules/', 'tests/', '**/*.d.ts', '**/*.config.*', '**/mockData', 'dist/'],
        thresholds: {
          lines: 99,
          functions: 97,
          branches: 96,
          statements: 97,
        },
      },
    },
  };
};

// https://vite.dev/config/
export default defineConfig(({ mode }) => buildViteConfig(mode));
