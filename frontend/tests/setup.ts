
import React from 'react';
import { expect, afterEach, vi } from 'vitest';
import '@testing-library/jest-dom';
import { cleanup } from '@testing-library/react';
import * as matchers from '@testing-library/jest-dom/matchers';
import { ApolloClient } from '@apollo/client';

globalThis.React = React;

// Apollo devtools schedules an uncancelled setTimeout under jsdom.
(ApolloClient.prototype as unknown as { connectToDevTools: () => void }).connectToDevTools = () => {};

expect.extend(matchers);

afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  vi.useRealTimers();
  vi.clearAllTimers();
  
  const apolloClient = (globalThis as { apolloClient?: { clearStore: () => Promise<void> } }).apolloClient;
  if (apolloClient) {
    try {
      await apolloClient.clearStore();
    } catch (_e) {
      // intentionally ignored
    }
  }
  
  await new Promise((resolve) => setTimeout(resolve, 0));
});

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

// Polyfill: jsdom 27 lacks Blob.prototype.arrayBuffer().
const blobPrototype = Blob.prototype as unknown as { arrayBuffer?: () => Promise<ArrayBuffer> };
if (typeof blobPrototype.arrayBuffer !== 'function') {
  Object.defineProperty(Blob.prototype, 'arrayBuffer', {
    configurable: true,
    writable: true,
    value: function readAsArrayBuffer(this: Blob): Promise<ArrayBuffer> {
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result as ArrayBuffer);
        reader.onerror = () => reject(reader.error);
        reader.readAsArrayBuffer(this);
      });
    },
  });
}
