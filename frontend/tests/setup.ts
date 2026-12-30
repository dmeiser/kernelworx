import { afterEach, vi } from 'vitest';

afterEach(async () => {
  if (typeof document !== 'undefined') {
    document.body.innerHTML = '';
  }
  vi.restoreAllMocks();
  vi.clearAllMocks();
  vi.useRealTimers();
  vi.clearAllTimers();

  await new Promise((resolve) => setTimeout(resolve, 0));
});

if (typeof window !== 'undefined') {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => true,
    }),
  });
}
