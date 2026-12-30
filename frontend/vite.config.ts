/// <reference types="vitest" />
import { defineConfig } from 'vitest/config'
import fs from 'fs'
import { execSync } from 'child_process'

const readGitOutput = (cmd: string): string => {
  try {
    return execSync(cmd).toString().trim()
  } catch {
    return 'unknown'
  }
}

const getBuildInfo = () => ({
  gitCommit: process.env.VITE_GIT_COMMIT || readGitOutput('git rev-parse --short HEAD'),
  gitBranch: process.env.VITE_GIT_BRANCH || readGitOutput('git rev-parse --abbrev-ref HEAD'),
})

const buildInfo = getBuildInfo()

// eslint-disable-next-line complexity -- Config branching for optional local certs
const resolveHttpsConfig = () => {
  const localKeyPath = '.cert/key-local.pem'
  const localCertPath = '.cert/cert-local.pem'
  const fallbackKeyPath = '.cert/key.pem'
  const fallbackCertPath = '.cert/cert.pem'

  const keyPath = fs.existsSync(localKeyPath)
    ? localKeyPath
    : (fs.existsSync(fallbackKeyPath) ? fallbackKeyPath : null)
  const certPath = fs.existsSync(localCertPath)
    ? localCertPath
    : (fs.existsSync(fallbackCertPath) ? fallbackCertPath : null)

  if (!keyPath || !certPath) {
    return undefined
  }

  return {
    key: fs.readFileSync(keyPath),
    cert: fs.readFileSync(certPath),
  }
}

const httpsConfig = resolveHttpsConfig()

// https://vite.dev/config/
export default defineConfig({
  define: {
    __BUILD_TIME__: JSON.stringify(process.env.VITE_BUILD_TIME || new Date().toISOString()),
    __GIT_COMMIT__: JSON.stringify(process.env.VITE_GIT_COMMIT || buildInfo.gitCommit),
    __GIT_BRANCH__: JSON.stringify(process.env.VITE_GIT_BRANCH || buildInfo.gitBranch),
    __APP_VERSION__: JSON.stringify(process.env.npm_package_version || '0.0.0'),
  },
  server: {
    host: '0.0.0.0', // Listen on all interfaces
    port: 5173,
    strictPort: true,
    https: httpsConfig,
    hmr: {
      host: 'local.dev.appworx.app',
      protocol: 'wss',
      port: 5173,
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: './tests/setup.ts',
    exclude: ['**/node_modules/**', '**/dist/**', '**/tests/e2e/**'],
    // Ensure tests timeout rather than hang
    testTimeout: 20000,
    hookTimeout: 20000,
    teardownTimeout: 20000,
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html'],
      exclude: [
        'node_modules/',
        'tests/',
        '**/*.d.ts',
        '**/*.config.*',
        '**/mockData',
        'dist/',
      ],
      // Coverage thresholds for the HTMX shell and islands suite. Local runs
      // may report slightly higher numbers because v8 ignore comments are
      // handled more leniently; CI uses a stricter v8 build. Do not lower these
      // thresholds without explicit approval.
      thresholds: {
        lines: 99,
        functions: 97,
        branches: 96,
        statements: 97,
      },
    },
  },
})
