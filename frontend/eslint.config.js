import js from '@eslint/js'
import globals from 'globals'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  globalIgnores(['dist', 'coverage']),
  {
    files: ['**/*.ts'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
    ],
    languageOptions: {
      ecmaVersion: 2020,
      globals: globals.browser,
      parserOptions: {
        project: ['./tsconfig.app.json', './tsconfig.node.json', './tsconfig.test.json'],
      },
    },
    rules: {
      // Cyclomatic complexity limit - Grade A equivalent (radon: 1-5)
      'complexity': ['error', { max: 5 }],
      // Maximum depth of nested blocks
      'max-depth': ['error', { max: 3 }],
      // Allow any in test files (mocking requires flexibility)
      '@typescript-eslint/no-explicit-any': ['error', { ignoreRestArgs: true }],
      // Type-aware rules for promise handling
      '@typescript-eslint/no-floating-promises': 'error',
      '@typescript-eslint/no-misused-promises': 'error',
    },
  },
  // Relaxed rules for test files
  {
    files: ['**/*.test.ts', '**/tests/**/*.ts'],
    rules: {
      '@typescript-eslint/no-explicit-any': 'off',
      '@typescript-eslint/no-unused-vars': [
        'error',
        {
          argsIgnorePattern: '^_',
          varsIgnorePattern: '^_',
          caughtErrorsIgnorePattern: '^_',
          ignoreRestSiblings: true,
        },
      ],
    },
  },
  // Node-specific config files
  {
    files: ['vite.config.ts', '**/*.config.{ts,js}'],
    languageOptions: {
      globals: globals.node,
    },
  },
])
