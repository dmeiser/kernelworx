import { defineConfig } from 'vitest/config';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  test: {
    name: 'guards',
    root: __dirname,
    globals: true,
    environment: 'node',
    // The build-resolvers guard runs esbuild over every resolver file (~14-16s),
    // well past the 5000ms default; a raised ceiling keeps that one job from
    // timing out without slowing the fast guards.
    testTimeout: 30_000,
    include: [path.resolve(__dirname, 'tests/unit/**/*.test.ts')],
    exclude: [
      '**/node_modules/**',
      '**/dist/**',
      '**/tests/unit/conftest.py',
      '**/tests/unit/fixtures.py',
      '**/tests/unit/table_schemas.py',
    ],
  },
});
