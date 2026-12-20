/// <reference types="vitest" />
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import fs from 'fs'
import { execSync } from 'child_process'
import { fileURLToPath } from 'url'

const getBuildInfo = () => {
  try {
    const gitCommit = execSync('git rev-parse --short HEAD').toString().trim()
    const gitBranch = execSync('git rev-parse --abbrev-ref HEAD').toString().trim()
    return { gitCommit, gitBranch }
  } catch {
    return { gitCommit: 'unknown', gitBranch: 'unknown' }
  }
}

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

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@aws-appsync/utils': fileURLToPath(
        new URL(
          '../tofu/application/appsync/js-resolvers/__mocks__/@aws-appsync/utils.js',
          import.meta.url,
        ),
      ),
    },
  },
  optimizeDeps: {
    include: ['react-router', 'react-router-dom'],
  },
  define: {
    __BUILD_TIME__: JSON.stringify(new Date().toISOString()),
    __GIT_COMMIT__: JSON.stringify(buildInfo.gitCommit),
    __GIT_BRANCH__: JSON.stringify(buildInfo.gitBranch),
    __APP_VERSION__: JSON.stringify(process.env.npm_package_version || '0.0.0'),
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    https: httpsConfig,
    hmr: {
      host: 'local.dev.appworx.app',
      protocol: 'wss',
      port: 5173,
    },
  },
  ssr: {
    noExternal: ['react-router', 'react-router-dom'],
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: './tests/setup.ts',
    exclude: ['**/node_modules/**', '**/dist/**', '**/tests/e2e/**'],
    testTimeout: 20000,
    hookTimeout: 20000,
    teardownTimeout: 20000,
    deps: {
      optimizer: {
        web: {
          include: ['react-router', 'react-router-dom'],
        },
      },
    },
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
      // because v8 ignore comments are handled more leniently; CI uses a stricter
      // Known jsdom/MUI limitations prevent 100% coverage on some Select/Dialog flows.
      thresholds: {
        lines: 99,
        functions: 97,
        branches: 96,
        statements: 97,
      },
    },
  },
})
