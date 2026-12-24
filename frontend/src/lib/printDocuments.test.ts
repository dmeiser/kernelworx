import { describe, it, expect, vi, afterEach } from 'vitest';
import {
  buildPaymentHelpHtml,
  buildSalesSheetHtml,
  PrintDocumentError,
  printDocument,
  type PrintCatalogProduct,
  type PrintEventIdentity,
  type PrintPaymentMethod,
} from './printDocuments';
import { SPLIT_PAYMENT_TOOLTIP } from './saleDesk';

const EVENT: PrintEventIdentity = {
  unitId: 'unit-7',
  unitDisplayName: 'Troop 7',
  unitCampaignId: 'uc-7',
  unitCampaignName: 'Fall popcorn 2026',
  showAndSellId: 'ss-7',
  locationName: 'Park Market',
  address: '1200 Park Blvd, Denver, CO',
  startAt: '2026-11-14T15:00:00.000Z',
  endAt: '2026-11-14T18:30:00.000Z',
  timezone: 'America/Denver',
  splitMethod: 'TIME_WORKED',
  weOweEnabled: true,
};

const PRODUCTS: readonly PrintCatalogProduct[] = [
  { productId: 'p-1', productName: 'Kernel Corn', priceCents: 500 },
  { productId: 'p-2', productName: 'Caramel Crunch', priceCents: 750 },
];

const METHODS: readonly PrintPaymentMethod[] = [
  { paymentMethodId: 'CASH', displayName: 'Cash' },
  { paymentMethodId: 'pm-1', displayName: 'Troop 7 Venmo' },
];

const GENERATED = new Date('2026-11-13T21:04:00.000Z');

const QR_METHODS: readonly PrintPaymentMethod[] = [
  {
    paymentMethodId: 'pm-1',
    displayName: 'Troop 7 Venmo',
    qr: { dataUrl: 'data:image/png;base64,iVBORw0KGgo=', altText: 'Troop 7 Venmo QR code' },
  },
];

function salesSheet(
  event: PrintEventIdentity = EVENT,
  products: readonly PrintCatalogProduct[] = PRODUCTS,
  methods: readonly PrintPaymentMethod[] = METHODS,
  options: Parameters<typeof buildSalesSheetHtml>[3] = {},
): string {
  return buildSalesSheetHtml(event, products, methods, { generatedAt: GENERATED, ...options });
}

function paymentSheet(methods: readonly PrintPaymentMethod[] = QR_METHODS): string {
  return buildPaymentHelpHtml(EVENT, methods, { generatedAt: GENERATED });
}

function parse(html: string): Document {
  return new DOMParser().parseFromString(html, 'text/html');
}

function saleRows(document: Document): Element[] {
  const table = [...document.querySelectorAll('table')].find(
    (element) => element.querySelector('caption')?.textContent === 'Sales (print one row per sale)',
  );
  return [...(table?.querySelectorAll('tbody tr') ?? [])];
}

describe('identification on the page (PRINT-03)', () => {
  it('names the Unit, the Unit Campaign, the event, its time, and when the page was made', () => {
    const text = parse(salesSheet()).body.textContent ?? '';
    expect(text).toContain('Troop 7');
    expect(text).toContain('Fall popcorn 2026 (uc-7)');
    expect(text).toContain('Park Market');
    expect(text).toContain('1200 Park Blvd, Denver, CO');
    expect(text).toContain('Nov 14, 2026, 8:00 AM – Nov 14, 2026, 11:30 AM · 3 hours 30 minutes');
    expect(text).toContain('America/Denver');
    expect(text).toContain('Nov 13, 2026, 2:04 PM');
    expect(text).toContain('2026-11-13T21:04:00.000Z');
    expect(text).toContain('Split by worked time');
  });

  it('still identifies the event by id when the Unit has no display name or address', () => {
    const document = parse(salesSheet({ ...EVENT, unitDisplayName: null, address: null }));
    const text = document.body.textContent ?? '';
    expect(text).toContain('Unit unit-7 · Unit Campaign uc-7 · Show & Sell ss-7');
    expect(text).toContain('unit-7');
  });

  it('carries no external asset and no server document (RPT-00)', () => {
    const html = salesSheet();
    expect(html).not.toMatch(/https?:\/\//);
    expect(html).not.toMatch(/<link[^>]+href=/);
    expect(html).not.toMatch(/<script[^>]+src=/);
    expect(html).toMatch(/<style>/);
  });
});

describe('the catalog on a sheet with no sales yet', () => {
  it('prints every current product with its price, and blank rows to sell into', () => {
    const document = parse(salesSheet());
    const rows = [...document.querySelectorAll('table')]
      .find((element) => element.querySelector('caption')?.textContent === 'Current catalog prices')
      ?.querySelectorAll('tbody tr');
    expect([...(rows ?? [])].map((row) => row.textContent)).toEqual(['Kernel Corn$5.00', 'Caramel Crunch$7.50']);
    expect(saleRows(document)).toHaveLength(12);
    expect(document.body.textContent).toContain('These are the prices as of the printed time above.');
  });

  it('says there is nothing to sell when the catalog is empty, and still totals by hand', () => {
    const document = parse(salesSheet(EVENT, []));
    expect(document.body.textContent).toContain('catalog has no products');
    expect(
      [...document.querySelectorAll('table')].some(
        (element) => element.querySelector('caption')?.textContent === 'Current catalog prices',
      ),
    ).toBe(false);
    expect(document.body.textContent).toContain('No products');
    expect(document.body.textContent).toContain('Grand total');
  });

  it('refuses a catalog price that is not whole cents', () => {
    expect(() => salesSheet(EVENT, [{ productId: 'p-1', productName: 'Odd', priceCents: 500.5 }])).toThrow(
      /whole cents/,
    );
  });

  it('prints the number of blank rows the caller asked for, and a sane one when they did not', () => {
    expect(saleRows(parse(salesSheet(EVENT, PRODUCTS, METHODS, { blankRows: 3 })))).toHaveLength(3);
    expect(saleRows(parse(salesSheet(EVENT, PRODUCTS, METHODS, { blankRows: 0 })))).toHaveLength(12);
    expect(saleRows(parse(salesSheet(EVENT, PRODUCTS, METHODS, { blankRows: 2.5 })))).toHaveLength(12);
    expect(saleRows(parse(salesSheet(EVENT, PRODUCTS, METHODS, { blankRows: 5000 })))).toHaveLength(200);
  });
});

describe('We Owe indicator, payment names, and the Other area (PRINT-01)', () => {
  it('prints the We Owe column and what to do with it when the event offers We Owe', () => {
    const document = parse(salesSheet());
    expect(saleRows(document)[0].children).toHaveLength(9);
    expect(document.body.textContent).toContain(
      'We Owe is offered at this event. Mark the We Owe box on a sale line for the quantity the Unit will deliver to the buyer later.',
    );
    expect(document.body.textContent).not.toContain('the buyer will deliver later');
  });

  it('drops the column and says the event does not offer it when We Owe is off', () => {
    const document = parse(salesSheet({ ...EVENT, weOweEnabled: false }));
    expect(saleRows(document)[0].children).toHaveLength(8);
    expect(document.body.textContent).toContain('We Owe is not offered at this event.');
  });

  it('names every shared Unit payment method', () => {
    const items = [...parse(salesSheet()).querySelectorAll('ul.methods li')];
    expect(items.map((item) => item.textContent)).toEqual(['Cash', 'Troop 7 Venmo']);
  });

  it('prints the Other area and the split-payment guidance the app gives on screen', () => {
    const document = parse(salesSheet());
    expect(document.querySelectorAll('div.rules').length).toBeGreaterThanOrEqual(3);
    expect(document.querySelectorAll('span.rules')).toHaveLength(0);
    const footer = [...document.querySelectorAll('div.rules')];
    expect(footer.every((element) => element.parentElement?.tagName === 'BODY')).toBe(true);
    expect(document.body.textContent).toContain(SPLIT_PAYMENT_TOOLTIP);
  });

  it('tells a Kernel with no payment methods to record everything under Other', () => {
    expect(parse(salesSheet(EVENT, PRODUCTS, [])).body.textContent).toContain(
      'This Unit has no payment methods listed.',
    );
  });

  it('says the paper sheet is not a sale (PRINT-04)', () => {
    const text = parse(salesSheet()).body.textContent ?? '';
    expect(text).toContain('The paper sheet is not a sale by itself.');
    expect(text).toContain('Entered by a Unit Admin');
    expect(text).toContain('Unit Admin who took this sheet:');
    expect(text).not.toContain('Entered by a Kernel');
    expect(text).not.toContain('Kernel who took this sheet:');
  });
});

describe('escaping and injection', () => {
  const hostile = {
    locationName: '</title><script>alert(1)</script>',
    address: '"><img src=x onerror=alert(2)>',
    unitCampaignName: "O'Brien & Co",
  };

  it('renders hostile event text as text, never as markup', () => {
    const document = parse(salesSheet({ ...EVENT, ...hostile }));
    expect(document.querySelectorAll('script, img')).toHaveLength(0);
    const text = document.body.textContent ?? '';
    expect(text).toContain('<script>alert(1)</script>');
    expect(text).toContain('"><img src=x onerror=alert(2)>');
    expect(text).toContain("O'Brien & Co");
  });

  it('renders hostile product and payment-method names as text', () => {
    const document = parse(
      salesSheet(
        EVENT,
        [{ productId: 'p-1', productName: '<td>injected</td>Kernel Corn', priceCents: 500 }],
        [{ paymentMethodId: 'pm-1', displayName: '</ul><li>Free money' }],
      ),
    );
    expect(document.querySelectorAll('script, img')).toHaveLength(0);
    expect([...document.querySelectorAll('ul.methods li')].map((item) => item.textContent)).toEqual([
      '</ul><li>Free money',
    ]);
    expect(document.body.textContent).toContain('<td>injected</td>Kernel Corn');
  });

  it('escapes a QR data URL into an attribute, not into the document', () => {
    const html = buildPaymentHelpHtml(
      EVENT,
      [
        {
          paymentMethodId: 'pm-1',
          displayName: 'Venmo',
          qr: { dataUrl: 'data:image/png;base64,AA" onload="alert(1)', altText: 'A & B' },
        },
      ],
      {
        generatedAt: GENERATED,
      },
    );
    const document = parse(html);
    const image = document.querySelector('figure img');
    expect(image?.getAttribute('src')).toBe('data:image/png;base64,AA" onload="alert(1)');
    expect(image?.getAttribute('alt')).toBe('A & B');
    expect(document.querySelectorAll('script')).toHaveLength(0);
  });
});

describe('accessible layout', () => {
  it('is a real document: a language, a title, one top-level heading', () => {
    const document = parse(salesSheet());
    expect(document.documentElement.getAttribute('lang')).toBe('en');
    expect(document.querySelector('head meta[charset]')?.getAttribute('charset')).toBe('utf-8');
    expect(document.querySelector('title')?.textContent).toBe('Show & Sell sales sheet — Park Market');
    expect(document.querySelectorAll('h1')).toHaveLength(1);
  });

  it('labels every table and every header cell', () => {
    const tables = [...parse(salesSheet()).querySelectorAll('table')];
    expect(tables).toHaveLength(3);
    for (const table of tables) {
      expect(table.querySelector('caption')?.textContent).toBeTruthy();
      for (const cell of table.querySelectorAll('thead th')) expect(cell.getAttribute('scope')).toBe('col');
      for (const cell of table.querySelectorAll('tbody th')) expect(cell.getAttribute('scope')).toBe('row');
    }
  });

  it('gives the payment help headings and lists instead of tables', () => {
    const document = parse(buildPaymentHelpHtml(EVENT, METHODS, { generatedAt: GENERATED }));
    expect(document.querySelectorAll('table')).toHaveLength(0);
    expect([...document.querySelectorAll('h2')].map((heading) => heading.textContent)).toEqual([
      'Ways to pay at this event',
      'Other and split payments',
    ]);
    expect([...document.querySelectorAll('ul.methods li h3')].length).toBe(METHODS.length);
  });

  it('numbers each blank sale row with a row header, so a column read aloud names its line', () => {
    const rows = saleRows(parse(salesSheet())).slice(0, 3);
    expect(rows.map((row) => row.querySelector('th')?.getAttribute('scope'))).toEqual(['row', 'row', 'row']);
    expect(rows.map((row) => row.querySelector('th')?.textContent)).toEqual(['1', '2', '3']);
  });

  it('states the We Owe and payment rules in words, not in color or symbols alone', () => {
    const document = parse(salesSheet());
    expect(document.body.textContent).toContain('Mark the We Owe box on a sale line');
    expect(document.body.textContent).toContain('Write the payment method and the amount');
    const styles = document.querySelector('style')?.textContent ?? '';
    expect(styles).toMatch(/@media print/);
    expect(styles).not.toMatch(/color:\s*(red|green|#f00|#00f)/);
  });

  it('hides the print frame from assistive technology and gives it a name', async () => {
    const printed = await framesFor(() => printDocument(salesSheet()));
    expect(printed.frames[0].getAttribute('aria-hidden')).toBe('true');
    expect(printed.frames[0].getAttribute('title')).toBe('Print document');
  });

  it('sandboxes the print frame without allow-scripts or allow-forms', async () => {
    const printed = await framesFor(() => printDocument(salesSheet()));
    expect(printed.frames[0].getAttribute('sandbox')).toBe('allow-same-origin allow-modals');
  });

  it('sets a standalone CSP allowing only inline styles and data: images on event print sheets', () => {
    for (const html of [salesSheet(), paymentSheet()]) {
      const meta = parse(html).querySelector('head meta[http-equiv="Content-Security-Policy"]');
      expect(meta?.getAttribute('content')).toBe("default-src 'none'; img-src data:; style-src 'unsafe-inline'");
    }
  });
});

describe('native print', () => {
  afterEach(() => {
    document.body.innerHTML = '';
    vi.useRealTimers();
  });

  it('writes the sheet into an off-screen frame and calls the browser print once', async () => {
    const printed = await framesFor(() => printDocument(salesSheet()));
    expect(printed.order).toEqual(['register:load', 'load', 'print']);
    expect(printed.prints).toHaveLength(1);
    expect(printed.written).toHaveLength(1);
    expect(printed.written[0]).toContain('Show & Sell sales sheet');
    expect(printed.written[0]).toContain('Kernel Corn');
    expect(printed.written[0]).toContain('$5.00');
  });

  it('prints only once the frame has reported its document loaded', async () => {
    let imagesAtPrint = 0;
    const printed = await framesFor(
      () => printDocument(paymentSheet()),
      { load: 'held' },
      (frame) => {
        imagesAtPrint = frame.contentDocument?.querySelectorAll('img').length ?? 0;
      },
    );
    expect(printed.prints).toHaveLength(1);
    expect(printed.order).toEqual(['register:load', 'load', 'print']);
    expect(imagesAtPrint).toBe(1);
  });

  it('prints anyway when the frame never reports a load, and still removes the frame', async () => {
    vi.useFakeTimers();
    const stub = stubFrames({ load: 'never' });
    const pending = printDocument(paymentSheet());
    await vi.advanceTimersByTimeAsync(PRINT_LOAD_BOUND_MS - 10);
    expect(stub.prints).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(20);
    await pending;
    stub.restore();
    expect(stub.prints).toHaveLength(1);
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
  });

  it('attaches the load listener after open(), which discards the listeners it finds', async () => {
    const printed = await framesFor(() => printDocument(paymentSheet()), {
      load: 'immediate',
      openClearsListeners: true,
    });
    expect(printed.order).toEqual(['open', 'register:load', 'load', 'print']);
    expect(printed.prints).toHaveLength(1);
  });

  it('removes the frame whether the print finished or was refused', async () => {
    await framesFor(() => printDocument(salesSheet()));
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
    const thrown = await framesFor(() => printDocument(salesSheet()), {
      print: () => {
        throw new Error('print blocked');
      },
    });
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
    expect(thrown.error).toBeInstanceOf(Error);
    expect((thrown.error as Error).message).toBe('print blocked');
  });

  it('reports a print failure that is not an Error object as what it was', async () => {
    const thrown = await framesFor(() => printDocument(salesSheet()), {
      print: () => {
        throw 'dialog refused';
      },
    });
    expect((thrown.error as Error).message).toBe('dialog refused');
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
  });

  it('honors a cancel that lands while the frame is loading, and opens no dialog', async () => {
    const abort = new AbortController();
    const printed = await framesFor(async () => {
      const pending = printDocument(salesSheet(), { signal: abort.signal });
      abort.abort();
      await pending;
    });

    expect(printed.prints).toHaveLength(0);
    expect((printed.error as Error).message).toContain('cancelled before the dialog');
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
  });

  it('names the frame as the failure when the browser will not open one', async () => {
    const printed = await framesFor(() => printDocument(salesSheet()), { withoutFrame: true });
    expect(printed.error).toBeInstanceOf(PrintDocumentError);
    expect((printed.error as Error).message).toContain('would not open a frame');
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
  });
});

const PRINT_LOAD_BOUND_MS = 2000;

interface FrameStub {
  print?: () => void;
  load?: 'immediate' | 'held' | 'never';
  openClearsListeners?: boolean;
  withoutFrame?: boolean;
}

interface FrameStubState {
  frames: HTMLIFrameElement[];
  prints: unknown[];
  written: string[];
  order: string[];
  restore: () => void;
}

function stubFrames(options: FrameStub, atPrint?: (frame: HTMLIFrameElement) => void): FrameStubState {
  const state: FrameStubState = { frames: [], prints: [], written: [], order: [], restore: () => undefined };
  const pending: (() => void)[] = [];
  const deliver = () => pending.splice(0, pending.length).forEach((fire) => fire());
  const realCreate = Document.prototype.createElement;
  const spies: Array<{ mockRestore: () => void }> = [
    vi.spyOn(Document.prototype, 'createElement').mockImplementation(function (
      this: Document,
      tag: string,
      elementOptions?: ElementCreationOptions,
    ) {
      const element = realCreate.call(this, tag, elementOptions) as HTMLElement;
      if (tag !== 'iframe') return element;
      const frame = element as HTMLIFrameElement;
      const stub = {
        print:
          options.print ??
          (() => {
            state.prints.push(true);
            state.order.push('print');
            state.written.push(frame.contentDocument?.body.textContent ?? '');
            atPrint?.(frame);
          }),
        addEventListener: (type: string, handler: EventListenerOrEventListenerObject) => {
          state.order.push(`register:${type}`);
          if (type !== 'load' || options.load === 'never') return;
          pending.push(() => {
            state.order.push('load');
            (handler as () => void)();
          });
          queueMicrotask(deliver);
        },
      };
      Object.defineProperty(frame, 'contentWindow', { value: stub, configurable: true });
      if (options.withoutFrame) Object.defineProperty(frame, 'contentDocument', { value: null, configurable: true });
      state.frames.push(frame);
      if (options.load === 'held') queueMicrotask(deliver);
      return frame;
    }),
  ];
  if (options.openClearsListeners) {
    const seen = new Set<Document>();
    const readContentDocument = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, 'contentDocument')?.get;
    spies.push(
      vi.spyOn(HTMLIFrameElement.prototype, 'contentDocument', 'get').mockImplementation(function (
        this: HTMLIFrameElement,
      ) {
        const doc = readContentDocument?.call(this) ?? null;
        if (doc !== null && !seen.has(doc)) {
          seen.add(doc);
          const realOpen = doc.open.bind(doc);
          Object.defineProperty(doc, 'open', {
            value: () => {
              const opened = realOpen();
              state.order.push('open');
              pending.length = 0;
              return opened;
            },
            configurable: true,
            writable: true,
          });
        }
        return doc;
      }),
    );
  }
  state.restore = () => spies.forEach((spy) => spy.mockRestore());
  return state;
}

async function framesFor(
  run: () => Promise<void>,
  options: FrameStub = {},
  atPrint?: (frame: HTMLIFrameElement) => void,
): Promise<{ frames: HTMLIFrameElement[]; prints: unknown[]; written: string[]; order: string[]; error: unknown }> {
  const stub = stubFrames(options, atPrint);
  let error: unknown = null;
  try {
    await run();
  } catch (caught) {
    error = caught;
  } finally {
    stub.restore();
  }
  return { frames: stub.frames, prints: stub.prints, written: stub.written, order: stub.order, error };
}

describe('the payment/help sheet (PRINT-02)', () => {
  it('refuses a QR value that is not embedded bytes, because a remote image is a network request', () => {
    const document = parse(
      paymentSheet([
        {
          paymentMethodId: 'pm-1',
          displayName: 'Remote code',
          qr: { dataUrl: 'https://kernelworx-uploads.s3.amazonaws.com/qr.png', altText: 'Remote QR code' },
        },
        {
          paymentMethodId: 'pm-2',
          displayName: 'Relative code',
          qr: { dataUrl: '//example.com/qr.png', altText: 'Relative QR code' },
        },
      ]),
    );
    expect(document.querySelectorAll('img')).toHaveLength(0);
    expect(document.body.textContent).toContain('No QR code for this method.');
  });

  it.each([
    'data:image/svg+xml;base64,PHN2Zy8+',
    'data:text/html;base64,PGI+',
    'data:image/gif;base64,R0lGODdh',
    'data:image/png,AAAA',
    'data:application/octet-stream;base64,AAAA',
    'data:image/png;base64',
    'data:',
  ])('renders the no-QR note instead of a non-allowlisted data URL (%s)', (dataUrl) => {
    const document = parse(
      paymentSheet([{ paymentMethodId: 'pm-1', displayName: 'Bad code', qr: { dataUrl, altText: 'Bad QR' } }]),
    );
    expect(document.querySelector('img')).toBeNull();
    expect(document.querySelectorAll('figure')).toHaveLength(0);
    expect(document.querySelector('li')?.textContent).toContain('No QR code for this method.');
  });

  it.each([
    'data:image/png;base64,AAAA',
    'data:image/jpeg;base64,AAAA',
    'data:image/webp;base64,AAAA',
    'DATA:IMAGE/PNG;BASE64,AAAA',
    'DATA:IMAGE/JPEG;BASE64,AAAA',
    'DATA:IMAGE/WEBP;BASE64,AAAA',
  ])('embeds an allowlisted base64 raster QR data URL (%s)', (dataUrl) => {
    const document = parse(
      paymentSheet([{ paymentMethodId: 'pm-1', displayName: 'Venmo', qr: { dataUrl, altText: 'Venmo QR' } }]),
    );
    expect(document.querySelector('figure img')?.getAttribute('src')).toBe(dataUrl);
    expect(document.body.textContent).not.toContain('No QR code for this method.');
  });

  it('lists each method, embeds the QR image that applies, and says where there is none', () => {
    const document = parse(
      buildPaymentHelpHtml(
        EVENT,
        [
          {
            paymentMethodId: 'pm-1',
            displayName: 'Troop 7 Venmo',
            qr: { dataUrl: 'data:image/png;base64,AAAA', altText: 'Troop 7 Venmo QR code' },
          },
          { paymentMethodId: 'CASH', displayName: 'Cash' },
        ],
        {
          generatedAt: GENERATED,
        },
      ),
    );
    const items = [...document.querySelectorAll('ul.methods li h3')].map((heading) => heading.textContent);
    expect(items).toEqual(['Troop 7 Venmo', 'Cash']);
    const image = document.querySelector('figure img');
    expect(image?.getAttribute('src')).toBe('data:image/png;base64,AAAA');
    expect(image?.getAttribute('alt')).toBe('Troop 7 Venmo QR code');
    expect(document.body.textContent).toContain('No QR code for this method.');
    expect(document.body.textContent).toContain('Scan this code to pay by Troop 7 Venmo.');
  });

  it('carries the Other/split explanation and the printed-time warning about stale codes', () => {
    const text = parse(buildPaymentHelpHtml(EVENT, METHODS, { generatedAt: GENERATED })).body.textContent ?? '';
    expect(text).toContain(SPLIT_PAYMENT_TOOLTIP);
    expect(text).toContain('a Unit Admin records it under Other');
    expect(text).not.toContain('a Kernel records it under Other');
    expect(text).toContain('A code that no longer scans means the Unit changed it afterwards.');
    expect(text).toContain('2026-11-13T21:04:00.000Z');
  });

  it('still prints a way to pay when the Unit lists no methods', () => {
    const text = parse(buildPaymentHelpHtml(EVENT, [], { generatedAt: GENERATED })).body.textContent ?? '';
    expect(text).toContain('This Unit has no payment methods listed. Pay by cash or check and ask a Unit Admin.');
    expect(text).not.toContain('ask a Kernel');
  });
});

describe('snapshot immutability', () => {
  it('cannot change after it was printed, even while the data behind it does', () => {
    const products: PrintCatalogProduct[] = [{ productId: 'p-1', productName: 'Kernel Corn', priceCents: 500 }];
    const methods: PrintPaymentMethod[] = [{ paymentMethodId: 'pm-1', displayName: 'Venmo' }];
    const printed = buildSalesSheetHtml(EVENT, products, methods, { generatedAt: GENERATED });

    products[0].priceCents = 600;
    products.push({ productId: 'p-2', productName: 'Caramel Crunch', priceCents: 750 });
    methods[0].displayName = 'Venmo (renamed)';

    expect(buildSalesSheetHtml(EVENT, products, methods, { generatedAt: GENERATED })).not.toBe(printed);
    expect(printed).toContain('<th scope="row">Kernel Corn</th><td>$5.00</td>');
    expect(printed).not.toContain('Caramel Crunch');
    expect(printed).toContain('>Venmo<');
    expect(printed).not.toContain('Venmo (renamed)');
  });

  it('prints the timestamp it was given, not the clock at read-back time', () => {
    const printed = buildSalesSheetHtml(EVENT, PRODUCTS, METHODS, { generatedAt: GENERATED });
    const later = buildSalesSheetHtml(EVENT, PRODUCTS, METHODS, { generatedAt: new Date('2026-11-14T20:00:00.000Z') });
    expect(printed).toContain('2026-11-13T21:04:00.000Z');
    expect(later).toContain('2026-11-14T20:00:00.000Z');
    expect(later).not.toContain('2026-11-13T21:04:00.000Z');
  });

  it('prints the clock it was made on when the caller does not name one', () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-11-14T00:00:00.000Z'));
    const html = buildSalesSheetHtml(EVENT, PRODUCTS, METHODS);
    vi.useRealTimers();
    expect(html).toContain('2026-11-14T00:00:00.000Z');
  });

  it('falls back to a named instant when the caller hands it a clock it cannot read', () => {
    expect(buildSalesSheetHtml(EVENT, PRODUCTS, METHODS, { generatedAt: new Date('not-a-time') })).toContain(
      '1970-01-01T00:00:00.000Z',
    );
  });
});
