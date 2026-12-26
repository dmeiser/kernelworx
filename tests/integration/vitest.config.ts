import { defineConfig } from 'vitest/config';
import path from 'path';
import { fileURLToPath } from 'url';
import dotenv from 'dotenv';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

dotenv.config({ path: path.resolve(__dirname, '../../.env') });

export default defineConfig({
  test: {
    globals: true,
    environment: 'node',
    testTimeout: 240000,
    hookTimeout: 240000,
    setupFiles: [path.resolve(__dirname, 'setup.ts')],
    include: [path.resolve(__dirname, '**/*.integration.test.ts')],
    // Run tests sequentially to avoid GSI eventual consistency issues (Bug #21)
    fileParallelism: false,
    poolOptions: {
      threads: {
        singleThread: true,
      },
    },
    globalTeardown: path.resolve(__dirname, 'globalTeardown.ts'),
  },
});
