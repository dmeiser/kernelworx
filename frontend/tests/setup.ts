/**
 * Vitest test setup file
 *
 * This file runs before all tests and sets up global test utilities.
 */

import { afterEach, vi } from 'vitest';

// Cleanup after each test
afterEach(async () => {
  document.body.innerHTML = '';
  vi.restoreAllMocks();
  vi.clearAllMocks();
  vi.useRealTimers();
  vi.clearAllTimers();

  // Clear any pending microtasks and force event loop drain
  await new Promise((resolve) => setTimeout(resolve, 0));
});

// Mock window.matchMedia for responsive components
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {}, // deprecated
    removeListener: () => {}, // deprecated
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => true,
  }),
});
