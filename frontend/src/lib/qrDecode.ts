import jsQR from 'jsqr';

export const QR_DECODE_MAX_DIMENSION = 2048;

export const QR_DECODE_TARGET_DIMENSION = 640;

const ALLOWED_LINK_SCHEMES = new Set(['https', 'mailto']);

export function sanitizeQrLink(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const schemeMatch = /^([a-z][a-z0-9+.-]*):/i.exec(trimmed);
  if (!schemeMatch) return null;
  return ALLOWED_LINK_SCHEMES.has(schemeMatch[1].toLowerCase()) ? trimmed : null;
}

function naturalDimensionsWithinBound(element: HTMLImageElement): { width: number; height: number } | null {
  const width = element.naturalWidth;
  const height = element.naturalHeight;
  if (!width || !height) return null;
  if (width > QR_DECODE_MAX_DIMENSION || height > QR_DECODE_MAX_DIMENSION) return null;
  return { width, height };
}

export function decodeDimensions(width: number, height: number): { width: number; height: number } {
  const longEdge = Math.max(width, height);
  if (longEdge <= QR_DECODE_TARGET_DIMENSION) return { width, height };
  const scale = QR_DECODE_TARGET_DIMENSION / longEdge;
  return {
    width: Math.max(1, Math.round(width * scale)),
    height: Math.max(1, Math.round(height * scale)),
  };
}

/** Decode the image pixels at the scaled size; the canvas read can throw on a tainted canvas. */
function decodePixels(
  context: CanvasRenderingContext2D,
  element: HTMLImageElement,
  width: number,
  height: number,
): string | null {
  try {
    context.drawImage(element, 0, 0, width, height);
    const imageData = context.getImageData(0, 0, width, height);
    const decoded = jsQR(imageData.data, width, height);
    return sanitizeQrLink(decoded?.data);
  } catch {
    // Tainted canvas (missing crossOrigin) or a canvas read failure: no link.
    return null;
  }
}

export function decodeQrLink(element: HTMLImageElement | null): string | null {
  if (!element) return null;
  const natural = naturalDimensionsWithinBound(element);
  if (!natural) return null;
  const { width, height } = decodeDimensions(natural.width, natural.height);

  const canvas = element.ownerDocument.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext('2d');
  if (!context) return null;

  return decodePixels(context, element, width, height);
}
