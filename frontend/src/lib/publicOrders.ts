import { toUrlId } from './ids';

const RECEIPT_PATH_PATTERN = /^\/r\/[^#/]+\/[^#/]+\/[^#/]+$/;

function httpsReceiptPath(candidate: string): string | null {
  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    return null;
  }
  if (parsed.protocol !== 'https:' || parsed.host !== window.location.host) {
    return null;
  }
  return parsed.pathname;
}

function receiptPathOf(candidate: string): string | null {
  if (candidate.startsWith('https://')) {
    return httpsReceiptPath(candidate);
  }
  return candidate.startsWith('//') || !candidate.startsWith('/') ? null : candidate;
}

export function resolveReceiptUrl(url: string | null | undefined): string | null {
  if (typeof url !== 'string') return null;
  const path = receiptPathOf(url.trim());
  return path !== null && RECEIPT_PATH_PATTERN.test(path) ? path : null;
}

export function buildSharePath(campaignId: string, token: string): string {
  return `/o/${toUrlId(campaignId)}/${token}`;
}
