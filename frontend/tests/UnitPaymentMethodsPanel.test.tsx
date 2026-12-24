
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloClient, ApolloLink, InMemoryCache } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MockLink } from '@apollo/client/testing';
import { MockedProvider } from '@apollo/client/testing/react';
import { GraphQLError } from 'graphql';
import {
  CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
  CREATE_UNIT_PAYMENT_METHOD,
  DEACTIVATE_UNIT_PAYMENT_METHOD,
  DELETE_UNIT_PAYMENT_METHOD_QR_CODE,
  GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD,
  LIST_UNIT_PAYMENT_METHODS,
  REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
  UPDATE_UNIT_PAYMENT_METHOD,
} from '../src/lib/graphql';
import { UnitPaymentMethodsPanel } from '../src/components/UnitPaymentMethodsPanel';
import { unitFixture } from './helpers/unitFixtures';
import { clearAndType, typeInto } from './helpers/unitUi';
import type { GqlUnitPaymentMethod } from '../src/types/graphql-generated';

const UNIT_ID = 'UNIT#pack-3149';
const WISE = 'PM#wise';

const QR_KEY = 'payment-qr-codes/units/pack-3149/PM#wise/8f2a4c1e.png';
const SIGNED_URL = 'https://kernelworx-exports-ue1-dev.s3.amazonaws.com/payment-qr-codes/units/pack-3149?X-Amz-Signature=abc';
const SIGNED_URL_FRESH = 'https://kernelworx-exports-ue1-dev.s3.amazonaws.com/payment-qr-codes/units/pack-3149?X-Amz-Signature=def';
const EXPIRED_QR_COPY = 'The QR image link has expired. Close this dialog and open it again.';
const STALE_COPY = 'This payment method changed while you were working. The list has been reloaded — check it and try again.';
const RACE_SENTENCE = 'The resource changed underneath this request. Re-read and try again.';

const liveExpiresAt = () => new Date(Date.now() + 5 * 60_000).toISOString();

let keySequence = 0;

beforeEach(() => {
  keySequence = 0;
  vi.stubGlobal('crypto', {
    randomUUID: () => `test-idem-${++keySequence}`,
    subtle: { digest: async () => new Uint8Array(32).buffer },
  });
  globalThis.URL.createObjectURL = vi.fn(() => 'blob:mock-preview');
  globalThis.URL.revokeObjectURL = vi.fn();
});

function refused(code: string, message: string): GraphQLError {
  return new GraphQLError(message, { extensions: { code } });
}

function refused_by_the_api(code: string, message: string): { data: null; errors: { message: string; errorType: string; errorInfo: { errorCode: string } }[] } {
  return { data: null, errors: [{ message, errorType: code, errorInfo: { errorCode: code } }] };
}

function builtIn(paymentMethodId: string, displayName: string): GqlUnitPaymentMethod {
  return {
    __typename: 'UnitPaymentMethod',
    paymentMethodId,
    unitId: UNIT_ID,
    displayName,
    isActive: true,
    qrCodeS3Key: null,
    createdAt: null,
    version: 0,
  };
}

function customMethod(overrides: Record<string, unknown> = {}): GqlUnitPaymentMethod {
  return {
    __typename: 'UnitPaymentMethod',
    paymentMethodId: WISE,
    unitId: UNIT_ID,
    displayName: 'Wise',
    isActive: true,
    qrCodeS3Key: null,
    createdAt: '2026-02-01T15:00:00Z',
    version: 2,
    ...overrides,
  };
}

const builtIns = [builtIn('CASH', 'Cash'), builtIn('CHECK', 'Check'), builtIn('OTHER', 'Other')];

const listRequest = (includeInactive: boolean) => ({ query: LIST_UNIT_PAYMENT_METHODS, variables: { unitId: UNIT_ID, includeInactive } });

function listRead(methods: GqlUnitPaymentMethod[], includeInactive = false, maxUsageCount = 1) {
  return {
    request: listRequest(includeInactive),
    result: { data: { unitPaymentMethods: [...builtIns, ...methods] } },
    maxUsageCount,
  };
}

function renderPanel(mocks: unknown[]) {
  render(
    <MockedProvider mocks={mocks as never}>
      <UnitPaymentMethodsPanel unit={unitFixture()} />
    </MockedProvider>,
  );
}

function renderPanelWithCache(mocks: unknown[]): { operations: string[]; cache: InMemoryCache } {
  const operations: string[] = [];
  const recordingLink = new ApolloLink((operation, forward) => {
    operations.push(operation.operationName ?? 'anonymous');
    return forward(operation);
  });
  const cache = new InMemoryCache();
  const client = new ApolloClient({
    link: recordingLink.concat(new MockLink(mocks as never)),
    cache,
  });
  render(
    <ApolloProvider client={client}>
      <UnitPaymentMethodsPanel unit={unitFixture()} />
    </ApolloProvider>,
  );
  return { operations, cache };
}

function renderPanelRecording(mocks: unknown[]): string[] {
  return renderPanelWithCache(mocks).operations;
}

function renderPanelRecordingVariables(
  mocks: unknown[],
  record: (operationName: string | undefined, variables: Record<string, unknown>) => void,
) {
  const recording = new ApolloLink((operation, forward) => {
    record(operation.operationName, operation.variables as Record<string, unknown>);
    return forward(operation);
  });
  const client = new ApolloClient({ link: recording.concat(new MockLink(mocks as never)), cache: new InMemoryCache() });
  render(
    <ApolloProvider client={client}>
      <UnitPaymentMethodsPanel unit={unitFixture()} />
    </ApolloProvider>,
  );
}

async function rowControls(paymentMethodId: string) {
  const rename = await screen.findByTestId(`rename-${paymentMethodId}`);
  return {
    rename,
    qr: screen.getByTestId(`qr-${paymentMethodId}`),
    deactivate: screen.getByTestId(`deactivate-${paymentMethodId}`),
  };
}

const qrFile = () => new File([new ArrayBuffer(1024)], 'qr.png', { type: 'image/png' });

async function chooseAndUpload(user: ReturnType<typeof userEvent.setup>) {
  await user.upload(screen.getByLabelText('Select QR code image'), qrFile());
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Upload' }));
}

describe('UnitPaymentMethodsPanel', () => {
  it('lists the three built-ins and switches their controls off, with the reason on the row', async () => {
    renderPanel([listRead([])]);

    const cash = await rowControls('CASH');
    expect(cash.rename).toBeDisabled();
    expect(cash.qr).toBeDisabled();
    expect(cash.deactivate).toBeDisabled();
    expect(screen.getByTestId('computed-CASH')).toHaveTextContent('always available');
    expect(screen.getByText('Check')).toBeInTheDocument();
    expect(screen.getByText('Other')).toBeInTheDocument();
    expect(screen.getByTestId('qr-state-CASH')).toHaveTextContent('None');
  });

  it('offers rename, QR, and retire on a method the Unit created', async () => {
    renderPanel([listRead([customMethod()])]);

    const wise = await rowControls(WISE);
    expect(wise.rename).toBeEnabled();
    expect(wise.qr).toBeEnabled();
    expect(wise.deactivate).toBeEnabled();
    expect(wise.qr).toHaveTextContent('Upload QR');
    expect(screen.queryByTestId(`computed-${WISE}`)).not.toBeInTheDocument();
  });

  it('creates a method with the name typed, trimmed, and one intent per dialog', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([]),
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: { input: { unitId: UNIT_ID, displayName: 'Wise', idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        result: { data: { createUnitPaymentMethod: customMethod() } },
      },
      listRead([customMethod()], false, 2),
    ]);

    await user.click(await screen.findByTestId('create-payment-method'));
    await typeInto('method-name-field', ' Wise ', user);
    await user.click(screen.getByRole('button', { name: 'Add method' }));

    expect(await screen.findByTestId(`method-row-${WISE}`)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add method' })).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('a taken name is answered by the server’s sentence, and the dialog keeps the typing', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod()]),
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: { input: { unitId: UNIT_ID, displayName: 'wise', idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: refused('CONFLICT', 'This Unit already has a payment method with this name.'),
      },
    ]);

    await user.click(await screen.findByTestId('create-payment-method'));
    await typeInto('method-name-field', 'wise', user);
    await user.click(screen.getByRole('button', { name: 'Add method' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('This Unit already has a payment method with this name.');
    expect(alert).not.toHaveTextContent(STALE_COPY);
    expect(screen.getByTestId('method-name-field')).toBeInTheDocument();
  });

  it('ARCH-4: NameDialog replays the key on unchanged retry and mints a new key after an edit', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod()]),
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: { input: { unitId: UNIT_ID, displayName: 'wise', idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: refused('CONFLICT', 'This Unit already has a payment method with this name.'),
      },
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: { input: { unitId: UNIT_ID, displayName: 'wise', idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: refused('CONFLICT', 'This Unit already has a payment method with this name.'),
      },
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: { input: { unitId: UNIT_ID, displayName: 'Venmo', idempotency: { idempotencyKey: 'test-idem-2' } } },
        },
        result: { data: { createUnitPaymentMethod: customMethod({ paymentMethodId: 'PM#venmo', displayName: 'Venmo' }) } },
      },
      listRead([customMethod(), customMethod({ paymentMethodId: 'PM#venmo', displayName: 'Venmo' })], false, 2),
    ]);

    await user.click(await screen.findByTestId('create-payment-method'));
    await typeInto('method-name-field', 'wise', user);
    await user.click(screen.getByRole('button', { name: 'Add method' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('This Unit already has a payment method with this name.');

    await user.click(screen.getByRole('button', { name: 'Add method' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('This Unit already has a payment method with this name.');

    await clearAndType('method-name-field', 'Venmo', user);
    await user.click(screen.getByRole('button', { name: 'Add method' }));
    expect(await screen.findByTestId('method-row-PM#venmo')).toBeInTheDocument();
  });

  it('ARCH-4: renaming another method does not evict a pending create replay key', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ version: 2 })]),
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: { input: { unitId: UNIT_ID, displayName: 'Venmo', idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: new Error('network dropped'),
      },
      {
        request: {
          query: UPDATE_UNIT_PAYMENT_METHOD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              displayName: 'Wise Pay',
              version: { expectedVersion: 2 },
              idempotency: { idempotencyKey: 'test-idem-2' },
            },
          },
        },
        result: { data: { updateUnitPaymentMethod: customMethod({ displayName: 'Wise Pay', version: 3 }) } },
      },
      listRead([customMethod({ displayName: 'Wise Pay', version: 3 })]),
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: { input: { unitId: UNIT_ID, displayName: 'Venmo', idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        result: { data: { createUnitPaymentMethod: customMethod({ paymentMethodId: 'PM#venmo', displayName: 'Venmo' }) } },
      },
      listRead([customMethod({ displayName: 'Wise Pay', version: 3 }), customMethod({ paymentMethodId: 'PM#venmo', displayName: 'Venmo' })]),
    ]);

    await user.click(await screen.findByTestId('create-payment-method'));
    await typeInto('method-name-field', 'Venmo', user);
    await user.click(screen.getByRole('button', { name: 'Add method' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('network dropped');
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    await user.click(screen.getByTestId(`rename-${WISE}`));
    await clearAndType('method-name-field', 'Wise Pay', user);
    await user.click(screen.getByRole('button', { name: 'Save name' }));
    expect(await screen.findByText('Wise Pay')).toBeInTheDocument();

    await user.click(screen.getByTestId('create-payment-method'));
    await typeInto('method-name-field', 'Venmo', user);
    await user.click(screen.getByRole('button', { name: 'Add method' }));
    expect(await screen.findByTestId('method-row-PM#venmo')).toBeInTheDocument();
  });

  it('ARCH-4: retiring a method replays its key across reopening the confirm dialog', async () => {
    const user = userEvent.setup();
    const sent: string[] = [];
    renderPanelRecordingVariables(
      [
        listRead([customMethod({ version: 2 })]),
        {
          request: {
            query: DEACTIVATE_UNIT_PAYMENT_METHOD,
            variables: {
              input: {
                unitId: UNIT_ID,
                paymentMethodId: WISE,
                version: { expectedVersion: 2 },
                idempotency: { idempotencyKey: 'test-idem-1' },
              },
            },
          },
          error: new Error('network dropped'),
        },
        listRead([customMethod({ version: 2 })]),
        {
          request: {
            query: DEACTIVATE_UNIT_PAYMENT_METHOD,
            variables: {
              input: {
                unitId: UNIT_ID,
                paymentMethodId: WISE,
                version: { expectedVersion: 2 },
                idempotency: { idempotencyKey: 'test-idem-1' },
              },
            },
          },
          result: { data: { deactivateUnitPaymentMethod: customMethod({ isActive: false, version: 3 }) } },
        },
        listRead([]),
      ],
      (operationName, variables) => {
        if (operationName === 'DeactivateUnitPaymentMethod') {
          const input = variables.input as { idempotency: { idempotencyKey: string } };
          sent.push(input.idempotency.idempotencyKey);
        }
      },
    );

    await user.click(await screen.findByTestId(`deactivate-${WISE}`));
    await user.click(screen.getByRole('button', { name: 'Retire method' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('network dropped');
    await waitFor(() => expect(sent).toHaveLength(1));

    await user.click(screen.getByTestId(`deactivate-${WISE}`));
    await user.click(screen.getByRole('button', { name: 'Retire method' }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent).toEqual(['test-idem-1', 'test-idem-1']);
    expect(screen.queryByText(/No more mocked responses/)).not.toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId(`method-row-${WISE}`)).not.toBeInTheDocument());
  });

  it('ARCH-4: retrying a QR upload after a dropped confirmQr replays both keys, then resets after success', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    const confirmVars = (expectedVersion: number, idempotencyKey: string) => ({
      input: {
        unitId: UNIT_ID,
        paymentMethodId: WISE,
        s3Key: QR_KEY,
        version: { expectedVersion },
        idempotency: { idempotencyKey },
      },
    });
    renderPanel([
      listRead([customMethod({ version: 3 })]),
      uploadAsk(`{"key":"${QR_KEY}"}`, undefined, 'test-idem-1'),
      {
        request: { query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD, variables: confirmVars(3, 'test-idem-2') },
        error: new Error('network dropped'),
      },
      uploadAsk(`{"key":"${QR_KEY}"}`, undefined, 'test-idem-1'),
      {
        request: { query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD, variables: confirmVars(3, 'test-idem-2') },
        result: { data: { confirmUnitPaymentMethodQrUpload: customMethod({ qrCodeS3Key: QR_KEY, version: 3 }) } },
      },
      listRead([customMethod({ qrCodeS3Key: QR_KEY, version: 3 })]),
      uploadAsk(`{"key":"${QR_KEY}"}`, undefined, 'test-idem-3'),
      {
        request: { query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD, variables: confirmVars(3, 'test-idem-4') },
        result: { data: { confirmUnitPaymentMethodQrUpload: customMethod({ qrCodeS3Key: QR_KEY, version: 4 }) } },
      },
      listRead([customMethod({ qrCodeS3Key: QR_KEY, version: 4 })]),
    ]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('network dropped');

    await chooseAndUpload(user);
    await waitFor(() => expect(screen.getByTestId(`qr-state-${WISE}`)).toHaveTextContent('View QR'));

    await user.click(screen.getByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('ARCH-4: a failed S3 upload resets requestQrIntent so retry asks for a fresh upload target', async () => {
    const user = userEvent.setup();
    const fetchPost = vi
      .fn()
      .mockResolvedValueOnce({ ok: false })
      .mockResolvedValueOnce({ ok: true });
    vi.stubGlobal('fetch', fetchPost);
    renderPanel([
      listRead([customMethod({ version: 3 })]),
      uploadAsk(`{"key":"${QR_KEY}"}`, undefined, 'test-idem-1'),
      uploadAsk(`{"key":"${QR_KEY}"}`, undefined, 'test-idem-2'),
      {
        request: {
          query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              s3Key: QR_KEY,
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-3' },
            },
          },
        },
        result: { data: { confirmUnitPaymentMethodQrUpload: customMethod({ qrCodeS3Key: QR_KEY, version: 4 }) } },
      },
      listRead([customMethod({ qrCodeS3Key: QR_KEY, version: 4 })]),
    ]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The image could not be sent to storage.');

    await chooseAndUpload(user);
    await waitFor(() => expect(screen.getByTestId(`qr-state-${WISE}`)).toHaveTextContent('View QR'));
    expect(fetchPost).toHaveBeenCalledTimes(2);
  });

  it('ARCH-4: uploading a QR for a second method does not evict a pending QR upload replay key', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    const ALPHA = 'PM#alpha';
    const BETA = 'PM#beta';
    const ALPHA_QR_KEY = 'payment-qr-codes/units/pack-3149/PM#alpha/alpha.png';
    const BETA_QR_KEY = 'payment-qr-codes/units/pack-3149/PM#beta/beta.png';
    const alpha = customMethod({ paymentMethodId: ALPHA, displayName: 'AlphaPay', version: 3 });
    const beta = customMethod({ paymentMethodId: BETA, displayName: 'BetaPay', version: 3 });

    const askMock = (methodId: string, s3Key: string, key: string) => ({
      request: {
        query: REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
        variables: {
          input: {
            unitId: UNIT_ID,
            paymentMethodId: methodId,
            contentType: 'image/png',
            sha256: '0'.repeat(64),
            idempotency: { idempotencyKey: key },
          },
        },
      },
      result: {
        data: {
          requestUnitPaymentMethodQrUpload: {
            __typename: 'S3UploadInfo',
            uploadUrl: 'https://kernelworx-exports-ue1-dev.s3.amazonaws.com',
            fields: JSON.stringify({ key: s3Key }),
            s3Key,
          },
        },
      },
    });
    const confirmMock = (methodId: string, s3Key: string, key: string, error?: Error) => ({
      request: {
        query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
        variables: {
          input: {
            unitId: UNIT_ID,
            paymentMethodId: methodId,
            s3Key,
            version: { expectedVersion: 3 },
            idempotency: { idempotencyKey: key },
          },
        },
      },
      ...(error
        ? { error }
        : { result: { data: { confirmUnitPaymentMethodQrUpload: customMethod({ paymentMethodId: methodId, displayName: methodId, qrCodeS3Key: s3Key, version: 3 }) } } }),
    });

    const reqSent: Array<{ methodId: string; key: string }> = [];
    const confSent: Array<{ methodId: string; key: string }> = [];
    renderPanelRecordingVariables(
      [
        listRead([alpha, beta]),
        askMock(ALPHA, ALPHA_QR_KEY, 'test-idem-1'),
        confirmMock(ALPHA, ALPHA_QR_KEY, 'test-idem-2', new Error('alpha confirm dropped')),
        askMock(BETA, BETA_QR_KEY, 'test-idem-3'),
        confirmMock(BETA, BETA_QR_KEY, 'test-idem-4', new Error('beta confirm dropped')),
        askMock(ALPHA, ALPHA_QR_KEY, 'test-idem-1'),
        confirmMock(ALPHA, ALPHA_QR_KEY, 'test-idem-2'),
        listRead([customMethod({ ...alpha, qrCodeS3Key: ALPHA_QR_KEY }), beta]),
        askMock(BETA, BETA_QR_KEY, 'test-idem-3'),
        confirmMock(BETA, BETA_QR_KEY, 'test-idem-4'),
        listRead([customMethod({ ...alpha, qrCodeS3Key: ALPHA_QR_KEY }), customMethod({ ...beta, qrCodeS3Key: BETA_QR_KEY })]),
      ],
      (operationName, variables) => {
        const input = variables.input as { paymentMethodId: string; idempotency: { idempotencyKey: string } };
        if (operationName === 'RequestUnitPaymentMethodQrUpload') {
          reqSent.push({ methodId: input.paymentMethodId, key: input.idempotency.idempotencyKey });
        }
        if (operationName === 'ConfirmUnitPaymentMethodQrUpload') {
          confSent.push({ methodId: input.paymentMethodId, key: input.idempotency.idempotencyKey });
        }
      },
    );

    const closeDialog = async () => {
      await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }));
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    };

    await user.click(await screen.findByTestId(`qr-${ALPHA}`));
    await chooseAndUpload(user);
    expect(await within(await screen.findByRole('dialog')).findByRole('alert')).toHaveTextContent('alpha confirm dropped');
    await closeDialog();

    await user.click(screen.getByTestId(`qr-${BETA}`));
    await chooseAndUpload(user);
    expect(await within(await screen.findByRole('dialog')).findByRole('alert')).toHaveTextContent('beta confirm dropped');
    await closeDialog();

    await user.click(screen.getByTestId(`qr-${ALPHA}`));
    await chooseAndUpload(user);
    await waitFor(() => expect(reqSent).toHaveLength(3));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    await user.click(screen.getByTestId(`qr-${BETA}`));
    await chooseAndUpload(user);
    await waitFor(() => expect(reqSent).toHaveLength(4));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    expect(reqSent).toEqual([
      { methodId: ALPHA, key: 'test-idem-1' },
      { methodId: BETA, key: 'test-idem-3' },
      { methodId: ALPHA, key: 'test-idem-1' },
      { methodId: BETA, key: 'test-idem-3' },
    ]);
    expect(confSent).toEqual([
      { methodId: ALPHA, key: 'test-idem-2' },
      { methodId: BETA, key: 'test-idem-4' },
      { methodId: ALPHA, key: 'test-idem-2' },
      { methodId: BETA, key: 'test-idem-4' },
    ]);
    expect(await screen.findByTestId(`view-qr-${ALPHA}`)).toBeInTheDocument();
    expect(await screen.findByTestId(`view-qr-${BETA}`)).toBeInTheDocument();
    expect(document.querySelectorAll('.MuiAlert-standardError')).toHaveLength(0);
  });

  it('ARCH-4: retiring a second method does not evict a pending deactivate replay key', async () => {
    const user = userEvent.setup();
    const venmo = customMethod({ paymentMethodId: 'PM#venmo', displayName: 'Venmo', version: 2 });
    const sent: Array<{ methodId: string; key: string }> = [];
    renderPanelRecordingVariables(
      [
        listRead([customMethod({ version: 2 }), venmo]),
        {
          request: {
            query: DEACTIVATE_UNIT_PAYMENT_METHOD,
            variables: {
              input: {
                unitId: UNIT_ID,
                paymentMethodId: WISE,
                version: { expectedVersion: 2 },
                idempotency: { idempotencyKey: 'test-idem-1' },
              },
            },
          },
          error: new Error('network dropped'),
        },
        listRead([customMethod({ version: 2 }), venmo]),
        {
          request: {
            query: DEACTIVATE_UNIT_PAYMENT_METHOD,
            variables: {
              input: {
                unitId: UNIT_ID,
                paymentMethodId: 'PM#venmo',
                version: { expectedVersion: 2 },
                idempotency: { idempotencyKey: 'test-idem-2' },
              },
            },
          },
          result: { data: { deactivateUnitPaymentMethod: customMethod({ paymentMethodId: 'PM#venmo', displayName: 'Venmo', isActive: false, version: 3 }) } },
        },
        listRead([customMethod({ version: 2 })]),
        {
          request: {
            query: DEACTIVATE_UNIT_PAYMENT_METHOD,
            variables: {
              input: {
                unitId: UNIT_ID,
                paymentMethodId: WISE,
                version: { expectedVersion: 2 },
                idempotency: { idempotencyKey: 'test-idem-1' },
              },
            },
          },
          result: { data: { deactivateUnitPaymentMethod: customMethod({ isActive: false, version: 3 }) } },
        },
        listRead([]),
      ],
      (operationName, variables) => {
        if (operationName === 'DeactivateUnitPaymentMethod') {
          const input = variables.input as {
            paymentMethodId: string;
            idempotency: { idempotencyKey: string };
          };
          sent.push({ methodId: input.paymentMethodId, key: input.idempotency.idempotencyKey });
        }
      },
    );

    await user.click(await screen.findByTestId(`deactivate-${WISE}`));
    await user.click(screen.getByRole('button', { name: 'Retire method' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('network dropped');
    await waitFor(() => expect(sent).toHaveLength(1));

    await user.click(screen.getByTestId('deactivate-PM#venmo'));
    await user.click(screen.getByRole('button', { name: 'Retire method' }));
    await waitFor(() => expect(screen.queryByTestId('method-row-PM#venmo')).not.toBeInTheDocument());
    await waitFor(() => expect(sent).toHaveLength(2));

    await user.click(screen.getByTestId(`deactivate-${WISE}`));
    await user.click(screen.getByRole('button', { name: 'Retire method' }));
    await waitFor(() => expect(sent).toHaveLength(3));
    expect(sent).toEqual([
      { methodId: WISE, key: 'test-idem-1' },
      { methodId: 'PM#venmo', key: 'test-idem-2' },
      { methodId: WISE, key: 'test-idem-1' },
    ]);
    expect(screen.queryByText(/No more mocked responses/)).not.toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId(`method-row-${WISE}`)).not.toBeInTheDocument());
  });

  it('a reserved name is refused with the three names that are spoken for', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([]),
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: { input: { unitId: UNIT_ID, displayName: 'cash', idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: refused('INVALID_INPUT', 'Cash, Check, and Other are built-in payment methods; choose a different name.'),
      },
    ]);

    await user.click(await screen.findByTestId('create-payment-method'));
    await typeInto('method-name-field', '  cash  ', user);
    await user.click(screen.getByRole('button', { name: 'Add method' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Cash, Check, and Other are built-in payment methods');
    expect(screen.getByTestId('method-name-field')).toBeInTheDocument();
  });

  it('an empty name is stopped here, where it costs no write', async () => {
    const user = userEvent.setup();
    renderPanel([listRead([])]);

    await user.click(await screen.findByTestId('create-payment-method'));
    await typeInto('method-name-field', '   ', user);
    await user.click(screen.getByRole('button', { name: 'Add method' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('A method needs a name of 1 to 100 characters.');
    expect(screen.getByTestId('method-name-field')).toBeInTheDocument();
  });

  it('a rename against a stale version re-reads the list instead of writing again', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ version: 2 })]),
      {
        request: {
          query: UPDATE_UNIT_PAYMENT_METHOD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              displayName: 'Wise Pay',
              version: { expectedVersion: 2 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        error: new GraphQLError(RACE_SENTENCE, {
          extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
      listRead([customMethod({ displayName: 'Wise Pay', version: 4 })], false, 2),
    ]);

    await user.click(await screen.findByTestId(`rename-${WISE}`));
    await clearAndType('method-name-field', 'Wise Pay', user);
    await user.click(screen.getByRole('button', { name: 'Save name' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(STALE_COPY);
    expect(await screen.findByText('Wise Pay')).toBeInTheDocument();
  });

  it('retiring a method asks once, says what happens to history, and then drops it from the default read', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod()]),
      {
        request: {
          query: DEACTIVATE_UNIT_PAYMENT_METHOD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              version: { expectedVersion: 2 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { deactivateUnitPaymentMethod: customMethod({ isActive: false, version: 3 }) } },
      },
      listRead([], false, 2),
    ]);

    await user.click(await screen.findByTestId(`deactivate-${WISE}`));
    expect(await screen.findByTestId('pending-write-warning')).toHaveTextContent('It stops appearing for new sales.');
    await user.click(screen.getByRole('button', { name: 'Retire method' }));

    await waitFor(() => expect(screen.queryByTestId(`method-row-${WISE}`)).not.toBeInTheDocument());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('the deactivation race: a method retired in another window comes back CONFLICT and the list shows the truth', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ version: 2 })]),
      {
        request: {
          query: DEACTIVATE_UNIT_PAYMENT_METHOD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              version: { expectedVersion: 2 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        error: new GraphQLError(RACE_SENTENCE, {
          extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
      listRead([], false, 2),
    ]);

    await user.click(await screen.findByTestId(`deactivate-${WISE}`));
    await user.click(screen.getByRole('button', { name: 'Retire method' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(STALE_COPY);
    await waitFor(() => expect(screen.queryByTestId(`deactivate-${WISE}`)).not.toBeInTheDocument());
  });

  it('a retired method appears when history is asked for, with no second retire', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod()], false, 2),
      listRead([customMethod({ isActive: false, version: 3 })], true, 2),
    ]);

    await user.click(await screen.findByRole('switch', { name: 'Show retired methods' }));

    const row = await screen.findByTestId(`method-row-${WISE}`);
    expect(within(row).getByText('retired — sales already made still read this way')).toBeInTheDocument();
    expect(within(row).getByTestId(`deactivate-${WISE}`)).toBeDisabled();
    expect(screen.getAllByTestId(/^computed-/)).toHaveLength(3);
  });

  it('the QR image is asked for when it is opened, and the save control carries its file name', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        result: {
          data: {
            unitPaymentMethodQrDownloadUrl: {
              __typename: 'UnitPaymentMethodQrDownload',
              downloadUrl: SIGNED_URL,
              expiresAt: liveExpiresAt(),
            },
          },
        },
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));

    const dialog = await screen.findByRole('dialog');
    const image = await within(dialog).findByAltText('QR code for Wise');
    expect(image).toHaveAttribute('src', SIGNED_URL);
    expect(within(dialog).getByTestId('save-qr-file')).toHaveTextContent('Save image');
    expect(within(dialog).queryByTestId('qr-download-link')).not.toBeInTheDocument();
  });

  it('re-opening the QR preview bypasses Apollo cache and never stores presigned URLs', async () => {
    const user = userEvent.setup();
    const { operations, cache } = renderPanelWithCache([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        result: {
          data: {
            unitPaymentMethodQrDownloadUrl: {
              __typename: 'UnitPaymentMethodQrDownload',
              downloadUrl: SIGNED_URL,
              expiresAt: liveExpiresAt(),
            },
          },
        },
      },
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        result: {
          data: {
            unitPaymentMethodQrDownloadUrl: {
              __typename: 'UnitPaymentMethodQrDownload',
              downloadUrl: SIGNED_URL_FRESH,
              expiresAt: liveExpiresAt(),
            },
          },
        },
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));
    const firstDialog = await screen.findByRole('dialog');
    expect(await within(firstDialog).findByAltText('QR code for Wise')).toHaveAttribute('src', SIGNED_URL);

    await user.click(within(firstDialog).getByTestId('close-qr-preview'));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));
    const secondDialog = await screen.findByRole('dialog');
    expect(await within(secondDialog).findByAltText('QR code for Wise')).toHaveAttribute('src', SIGNED_URL_FRESH);

    expect(operations.filter((name) => name === 'UnitPaymentMethodQrDownloadUrl')).toHaveLength(2);
    const snapshot = JSON.stringify(cache.extract());
    expect(snapshot).not.toContain('X-Amz-Signature');
    expect(snapshot).not.toContain('unitPaymentMethodQrDownloadUrl');
  });

  it('rejects an expired QR download URL without displaying or offering to save it', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        result: {
          data: {
            unitPaymentMethodQrDownloadUrl: {
              __typename: 'UnitPaymentMethodQrDownload',
              downloadUrl: SIGNED_URL,
              expiresAt: new Date(Date.now() - 60_000).toISOString(),
            },
          },
        },
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(EXPIRED_QR_COPY);
    expect(within(dialog).queryByRole('img')).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId('save-qr-file')).not.toBeInTheDocument();
  });

  it('rejects a QR download URL with an unreadable expiry timestamp', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        result: {
          data: {
            unitPaymentMethodQrDownloadUrl: {
              __typename: 'UnitPaymentMethodQrDownload',
              downloadUrl: SIGNED_URL,
              expiresAt: 'not-a-timestamp',
            },
          },
        },
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(EXPIRED_QR_COPY);
    expect(within(dialog).queryByRole('img')).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId('save-qr-file')).not.toBeInTheDocument();
  });

  it('refuses to reuse a previewed QR download URL once it has expired before saving', async () => {
    const fetchSave = vi.fn();
    vi.stubGlobal('fetch', fetchSave);
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(new Date('2026-12-22T12:00:00Z'));
      const user = userEvent.setup();
      renderPanel([
        listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
        {
          request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
          result: {
            data: {
              unitPaymentMethodQrDownloadUrl: {
                __typename: 'UnitPaymentMethodQrDownload',
                downloadUrl: SIGNED_URL,
                expiresAt: '2026-12-22T12:05:00Z',
              },
            },
          },
        },
      ]);

      await user.click(await screen.findByTestId(`view-qr-${WISE}`));
      const dialog = await screen.findByRole('dialog');
      expect(await within(dialog).findByAltText('QR code for Wise')).toHaveAttribute('src', SIGNED_URL);

      vi.setSystemTime(new Date('2026-12-22T12:05:01Z'));
      await user.click(within(dialog).getByTestId('save-qr-file'));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(EXPIRED_QR_COPY);
      expect(fetchSave).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it('saving the QR image fetches the bytes and hands over a file, without leaving the screen', async () => {
    const user = userEvent.setup();
    const bytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47]);
    const fetchSave = vi.fn().mockResolvedValue({ ok: true, blob: async () => new Blob([bytes], { type: 'image/png' }) });
    vi.stubGlobal('fetch', fetchSave);

    const saved: { download: string; href: string }[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      saved.push({ download: this.download, href: this.href });
    });
    const objectUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:kernelworx/qr-file');
    const revoked = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
    const navigated = vi.spyOn(Storage.prototype, 'setItem');

    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        result: {
          data: {
            unitPaymentMethodQrDownloadUrl: {
              __typename: 'UnitPaymentMethodQrDownload',
              downloadUrl: SIGNED_URL,
              expiresAt: liveExpiresAt(),
            },
          },
        },
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));
    const dialog = await screen.findByRole('dialog');
    await user.click(await within(dialog).findByTestId('save-qr-file'));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(fetchSave).toHaveBeenCalledWith(SIGNED_URL, {
      credentials: 'omit',
      cache: 'no-store',
      referrerPolicy: 'no-referrer',
    });
    expect(saved[0]).toEqual({ download: '8f2a4c1e.png', href: 'blob:kernelworx/qr-file' });
    expect(objectUrl.mock.calls[0][0]).toBeInstanceOf(Blob);
    expect((objectUrl.mock.calls[0][0] as Blob).size).toBe(bytes.length);
    expect(revoked).toHaveBeenCalledWith('blob:kernelworx/qr-file');
    expect(navigated).not.toHaveBeenCalled();
    expect(window.location.href).toBe('http://localhost:3000/');
    expect(within(dialog).getByAltText('QR code for Wise')).toBeInTheDocument();
    expect(click.mock.calls).toHaveLength(1);
  });

  it('a QR image that cannot be saved says so without closing the dialog', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 403 }));

    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        result: {
          data: {
            unitPaymentMethodQrDownloadUrl: {
              __typename: 'UnitPaymentMethodQrDownload',
              downloadUrl: SIGNED_URL,
              expiresAt: liveExpiresAt(),
            },
          },
        },
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));
    const dialog = await screen.findByRole('dialog');
    await user.click(await within(dialog).findByTestId('save-qr-file'));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The image could not be saved: storage answered 403');
    expect(within(dialog).getByAltText('QR code for Wise')).toBeInTheDocument();
  });

  it('refuses to download a QR image from a non-HTTPS URL', async () => {
    const user = userEvent.setup();
    const fetchSave = vi.fn();
    vi.stubGlobal('fetch', fetchSave);
    const insecureUrl = 'http://kernelworx-exports-ue1-dev.s3.amazonaws.com/payment-qr-codes/qr.png';

    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        result: {
          data: {
            unitPaymentMethodQrDownloadUrl: {
              __typename: 'UnitPaymentMethodQrDownload',
              downloadUrl: insecureUrl,
              expiresAt: liveExpiresAt(),
            },
          },
        },
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));
    const dialog = await screen.findByRole('dialog');
    await user.click(await within(dialog).findByTestId('save-qr-file'));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'The image could not be saved: Download URL must use HTTPS.',
    );
    expect(fetchSave).not.toHaveBeenCalled();
  });

  it('a download the browser refuses still revokes the object URL holding the QR bytes', async () => {
    const user = userEvent.setup();
    const bytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47]);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, blob: async () => new Blob([bytes], { type: 'image/png' }) }));
    const objectUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:kernelworx/qr-blocked');
    const revoked = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('download refused');
    });

    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        result: {
          data: {
            unitPaymentMethodQrDownloadUrl: {
              __typename: 'UnitPaymentMethodQrDownload',
              downloadUrl: SIGNED_URL,
              expiresAt: liveExpiresAt(),
            },
          },
        },
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));
    const dialog = await screen.findByRole('dialog');
    await user.click(await within(dialog).findByTestId('save-qr-file'));

    expect(objectUrl).toHaveBeenCalled();
    await waitFor(() => expect(revoked).toHaveBeenCalledWith('blob:kernelworx/qr-blocked'));
    expect(document.querySelectorAll('a[download]')).toHaveLength(0);
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The image could not be saved: download refused');
    expect(within(dialog).getByAltText('QR code for Wise')).toBeInTheDocument();
    click.mockRestore();
    objectUrl.mockRestore();
    revoked.mockRestore();
  });

  it('a QR image that cannot be opened says so in the dialog, with no broken picture', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        error: refused('INTERNAL_ERROR', 'The QR object could not be read.'),
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The QR object could not be read.');
    expect(within(dialog).queryByRole('img')).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId('qr-download-link')).not.toBeInTheDocument();
  });

  it('uploads a QR image as ask, post, confirm, and the confirm names the key the ask returned', async () => {
    const user = userEvent.setup();
    const fetchPost = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('fetch', fetchPost);
    renderPanel([
      listRead([customMethod({ version: 3 })]),
      {
        request: {
          query: REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
          variables: {
            input: {
          unitId: UNIT_ID,
          paymentMethodId: WISE,
          contentType: 'image/png',
          sha256: '0'.repeat(64),
          idempotency: { idempotencyKey: 'test-idem-1' },
        },
          },
        },
        result: {
          data: {
            requestUnitPaymentMethodQrUpload: {
              __typename: 'S3UploadInfo',
              uploadUrl: 'https://kernelworx-exports-ue1-dev.s3.amazonaws.com',
              fields: `{"key":"${QR_KEY}","policy":"p","x-amz-signature":"s"}`,
              s3Key: QR_KEY,
            },
          },
        },
      },
      {
        request: {
          query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              s3Key: QR_KEY,
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-2' },
            },
          },
        },
        result: { data: { confirmUnitPaymentMethodQrUpload: customMethod({ qrCodeS3Key: QR_KEY, version: 4 }) } },
      },
      listRead([customMethod({ qrCodeS3Key: QR_KEY, version: 4 })], false, 2),
    ]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);

    expect(await screen.findByTestId(`view-qr-${WISE}`)).toBeInTheDocument();
    expect(screen.getByTestId(`qr-${WISE}`)).toHaveTextContent('Replace QR');
    expect(fetchPost.mock.calls[0][0]).toBe('https://kernelworx-exports-ue1-dev.s3.amazonaws.com');
    const init = fetchPost.mock.calls[0][1] as RequestInit;
    expect(init.credentials).toBe('omit');
    expect(init.cache).toBe('no-store');
    expect(init.referrerPolicy).toBe('no-referrer');
    const form = init.body as FormData;
    expect([...form.keys()].pop()).toBe('file');
    expect(form.get('key')).toBe(QR_KEY);
  });

  it('refuses a QR upload target with a non-HTTPS URL before calling fetch or confirm', async () => {
    const user = userEvent.setup();
    const fetchPost = vi.fn();
    vi.stubGlobal('fetch', fetchPost);
    renderPanel([
      listRead([customMethod({ version: 3 })]),
      uploadAsk(`{"key":"${QR_KEY}"}`, undefined, 'test-idem-1', 'http://kernelworx-exports-ue1-dev.s3.amazonaws.com'),
    ]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Upload URL must use HTTPS.');
    expect(fetchPost).not.toHaveBeenCalled();
  });

  it('refuses a QR upload target with non-string fields before calling fetch or confirm', async () => {
    const user = userEvent.setup();
    const fetchPost = vi.fn();
    vi.stubGlobal('fetch', fetchPost);
    renderPanel([listRead([customMethod({ version: 3 })]), uploadAsk(`{"key":"${QR_KEY}","bad":123}`)]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Upload fields must be a plain object with string values.',
    );
    expect(fetchPost).not.toHaveBeenCalled();
  });

  it('declares the SHA-256 of the bytes it posts, which is what the confirm step proves', async () => {
    const { webcrypto } = await import('node:crypto');
    keySequence = 0;
    vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}`, subtle: webcrypto.subtle });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    renderPanel([
      listRead([customMethod({ version: 3 })]),
      {
        request: {
          query: REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              contentType: 'image/png',
              sha256: '0f4636c78f65d3639ece5a064b5ae753e3408614a14fb18ab4d7540d2c248543',
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: {
          data: {
            requestUnitPaymentMethodQrUpload: {
              __typename: 'S3UploadInfo',
              uploadUrl: 'https://kernelworx-exports-ue1-dev.s3.amazonaws.com',
              fields: `{"key":"${QR_KEY}"}`,
              s3Key: QR_KEY,
            },
          },
        },
      },
      {
        request: {
          query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              s3Key: QR_KEY,
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-2' },
            },
          },
        },
        result: { data: { confirmUnitPaymentMethodQrUpload: customMethod({ qrCodeS3Key: QR_KEY, version: 4 }) } },
      },
      listRead([customMethod({ qrCodeS3Key: QR_KEY, version: 4 })], false, 2),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await user.upload(
      screen.getByLabelText('Select QR code image'),
      new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], 'qr.png', { type: 'image/png' }),
    );
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Upload' }));

    expect(await screen.findByTestId(`view-qr-${WISE}`)).toBeInTheDocument();
  });

  it('a QR the server turns down stays in the dialog that still holds the file', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    renderPanel([
      listRead([customMethod({ version: 3 })]),
      {
        request: {
          query: REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
          variables: {
            input: {
          unitId: UNIT_ID,
          paymentMethodId: WISE,
          contentType: 'image/png',
          sha256: '0'.repeat(64),
          idempotency: { idempotencyKey: 'test-idem-1' },
        },
          },
        },
        result: {
          data: {
            requestUnitPaymentMethodQrUpload: {
              __typename: 'S3UploadInfo',
              uploadUrl: 'https://kernelworx-exports-ue1-dev.s3.amazonaws.com',
              fields: `{"key":"${QR_KEY}"}`,
              s3Key: QR_KEY,
            },
          },
        },
      },
      {
        request: {
          query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              s3Key: QR_KEY,
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-2' },
            },
          },
        },
        error: refused('INVALID_INPUT', 'The image content does not match its declared type.'),
      },
    ]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The image content does not match its declared type.');
    expect(within(dialog).getByText('qr.png')).toBeInTheDocument();
    expect(screen.queryByTestId(`view-qr-${WISE}`)).not.toBeInTheDocument();
  });

  it('removing a QR image says what it does not touch, and the row reads None afterwards', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY, version: 4 })]),
      {
        request: {
          query: DELETE_UNIT_PAYMENT_METHOD_QR_CODE,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              version: { expectedVersion: 4 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { deleteUnitPaymentMethodQrCode: customMethod({ version: 5 }) } },
      },
      listRead([customMethod({ version: 5 })], false, 2),
    ]);

    await user.click(await screen.findByTestId(`remove-qr-${WISE}`));
    expect(await screen.findByTestId('pending-write-warning')).toHaveTextContent('The method itself and every sale made with it are untouched.');
    await user.click(screen.getByRole('button', { name: 'Remove QR image' }));

    await waitFor(() => expect(screen.queryByTestId(`view-qr-${WISE}`)).not.toBeInTheDocument());
    expect(screen.getByTestId(`qr-state-${WISE}`)).toHaveTextContent('None');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('a Unit the caller no longer administers and a Unit that is gone answer identically', async () => {
    renderPanel([{ request: listRequest(false), error: refused('NOT_FOUND', 'Unit not found') }]);

    expect(await screen.findByRole('alert')).toHaveTextContent("Could not load this Unit's payment methods.");
    expect(screen.queryByTestId('create-payment-method')).not.toBeInTheDocument();
  });

  it('the 50th active method is the last one offered, and the count says so', async () => {
    const full = Array.from({ length: 50 }, (_, index) => customMethod({ paymentMethodId: `PM#m-${index}`, displayName: `Method ${index}` }));
    renderPanel([listRead(full)]);

    expect(await screen.findByTestId('create-payment-method')).toBeDisabled();
    expect(screen.getByTestId('active-method-count')).toHaveTextContent('50 active custom methods');
  });

  it('an image the server has but cannot hand back is a refusal, not a broken picture', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        result: { data: { unitPaymentMethodQrDownloadUrl: null } },
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The QR image could not be opened.');
    expect(within(dialog).queryByRole('img')).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId('qr-download-link')).not.toBeInTheDocument();

    await user.click(within(dialog).getByTestId('close-qr-preview'));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('an image read answered by a row that moved says it changed, not that the picture is gone', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ qrCodeS3Key: QR_KEY })]),
      {
        request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT_ID, paymentMethodId: WISE } },
        error: new GraphQLError(RACE_SENTENCE, {
          extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
    ]);

    await user.click(await screen.findByTestId(`view-qr-${WISE}`));

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(STALE_COPY);
  });

  it('a storage POST that refuses the bytes never reaches the confirm', async () => {
    const user = userEvent.setup();
    const fetchPost = vi.fn().mockResolvedValue({ ok: false, status: 403 });
    vi.stubGlobal('fetch', fetchPost);
    renderPanel([listRead([customMethod({ version: 3 })]), uploadAsk(`{"key":"${QR_KEY}"}`)]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The image could not be sent to storage.');
    expect(within(dialog).getByText('qr.png')).toBeInTheDocument();
    expect(fetchPost).toHaveBeenCalledTimes(1);
  });

  it('an ask that answers without a target says so instead of posting nowhere', async () => {
    const user = userEvent.setup();
    const fetchPost = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('fetch', fetchPost);
    renderPanel([listRead([customMethod({ version: 3 })]), uploadAsk(`{"key":"${QR_KEY}"}`, null)]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The upload target could not be prepared.');
    expect(fetchPost).not.toHaveBeenCalled();
  });

  it('the pre-signed fields also arrive as an object, and post with the file last all the same', async () => {
    const user = userEvent.setup();
    const fetchPost = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('fetch', fetchPost);
    renderPanel([
      listRead([customMethod({ version: 3 })]),
      uploadAsk({ key: QR_KEY, policy: 'p', 'x-amz-signature': 's' }),
      {
        request: {
          query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              s3Key: QR_KEY,
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-2' },
            },
          },
        },
        result: { data: { confirmUnitPaymentMethodQrUpload: customMethod({ qrCodeS3Key: QR_KEY, version: 4 }) } },
      },
      listRead([customMethod({ qrCodeS3Key: QR_KEY, version: 4 })], false, 2),
    ]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);

    expect(await screen.findByTestId(`view-qr-${WISE}`)).toBeInTheDocument();
    const form = (fetchPost.mock.calls[0][1] as RequestInit).body as FormData;
    expect(form.get('key')).toBe(QR_KEY);
    expect(form.get('x-amz-signature')).toBe('s');
    expect([...form.keys()].pop()).toBe('file');
  });

  it('a confirm that finds a newer row says it changed, with the file still in the dialog', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    renderPanel([
      listRead([customMethod({ version: 3 })]),
      uploadAsk(`{"key":"${QR_KEY}"}`),
      {
        ...uploadConfirmRefused('CONFLICT', RACE_SENTENCE),
        error: new GraphQLError(RACE_SENTENCE, {
          extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
    ]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(STALE_COPY);
    expect(within(dialog).getByText('qr.png')).toBeInTheDocument();
    expect(screen.queryByTestId(`view-qr-${WISE}`)).not.toBeInTheDocument();
  });

  it('a write the server refuses stays on screen until the reader dismisses it', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ version: 2 })], false, 2),
      {
        request: {
          query: DEACTIVATE_UNIT_PAYMENT_METHOD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              version: { expectedVersion: 2 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        error: refused('FORBIDDEN', 'Only an admin of this Unit can change its payment methods.'),
      },
    ]);

    await user.click(await screen.findByTestId(`deactivate-${WISE}`));
    await user.click(screen.getByRole('button', { name: 'Retire method' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Only an admin of this Unit can change its payment methods.');

    await user.click(within(alert).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(screen.getByTestId(`deactivate-${WISE}`)).toBeEnabled();
  });

  it('closing the name dialog writes nothing, and its own complaint clears when dismissed', async () => {
    const user = userEvent.setup();
    renderPanel([listRead([])]);

    await user.click(await screen.findByTestId('create-payment-method'));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Add method' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('A method needs a name of 1 to 100 characters.');

    await user.click(within(within(dialog).getByRole('alert')).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument());

    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByTestId('method-name-field')).not.toBeInTheDocument());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('a second confirm click, Enter, or programmatic submit during a pending name save fires no duplicate write', async () => {
    const user = userEvent.setup();
    const operations = renderPanelRecording([
      listRead([]),
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: {
            input: { unitId: UNIT_ID, displayName: 'Wise', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { createUnitPaymentMethod: customMethod() } },
        delay: Infinity,
      },
    ]);

    await user.click(await screen.findByTestId('create-payment-method'));
    await typeInto('method-name-field', 'Wise', user);
    await user.click(screen.getByRole('button', { name: 'Add method' }));

    const working = await screen.findByRole('button', { name: /Working/i });
    expect(working).toBeDisabled();
    const form = screen.getByRole('dialog').querySelector('form');
    if (!form) throw new Error('Expected NameFormDialog to render inside a <form>');

    fireEvent.click(working);
    fireEvent.submit(form);
    await user.keyboard('{Enter}');

    expect(operations.filter((name) => name === 'CreateUnitPaymentMethod')).toHaveLength(1);
    expect(screen.getByRole('button', { name: /Working/i })).toBeDisabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('a second Enter, click, or programmatic submit during a pending rename fires no duplicate write', async () => {
    const user = userEvent.setup();
    const operations = renderPanelRecording([
      listRead([customMethod({ version: 2 })]),
      {
        request: {
          query: UPDATE_UNIT_PAYMENT_METHOD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              displayName: 'Wise Pay',
              version: { expectedVersion: 2 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { updateUnitPaymentMethod: customMethod({ displayName: 'Wise Pay', version: 3 }) } },
        delay: Infinity,
      },
    ]);

    await user.click(await screen.findByTestId(`rename-${WISE}`));
    await clearAndType('method-name-field', 'Wise Pay', user);
    await user.keyboard('{Enter}');

    const working = await screen.findByRole('button', { name: /Working/i });
    expect(working).toBeDisabled();
    const form = screen.getByRole('dialog').querySelector('form');
    if (!form) throw new Error('Expected NameFormDialog to render inside a <form>');

    fireEvent.click(working);
    fireEvent.submit(form);
    await user.keyboard('{Enter}');

    expect(operations.filter((name) => name === 'UpdateUnitPaymentMethod')).toHaveLength(1);
    expect(screen.getByRole('button', { name: /Working/i })).toBeDisabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('Enter in the name field saves the name through the pending guard, exactly as the dialog button does', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([]),
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: {
            input: { unitId: UNIT_ID, displayName: 'Wise', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { createUnitPaymentMethod: customMethod() } },
      },
      listRead([customMethod()], false, 2),
    ]);

    await user.click(await screen.findByTestId('create-payment-method'));
    await clearAndType('method-name-field', 'Wise', user);
    await user.keyboard('{Enter}');

    const row = await screen.findByTestId(`method-row-${WISE}`);
    expect(within(row).getByText('Wise')).toBeInTheDocument();
  });

  it('a refusal in the shape the deployed resolver sends is still read as a version race', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod({ version: 2 })]),
      {
        request: {
          query: DEACTIVATE_UNIT_PAYMENT_METHOD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              version: { expectedVersion: 2 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: {
          data: null,
          errors: [
            {
              message: RACE_SENTENCE,
              errorType: 'CONFLICT',
              errorInfo: { errorCode: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
            },
          ],
        },
      },
      listRead([customMethod({ version: 3, isActive: false })], false, 2),
    ]);

    await user.click(await screen.findByTestId(`deactivate-${WISE}`));
    await user.click(screen.getByRole('button', { name: 'Retire method' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(STALE_COPY);
    const row = await screen.findByTestId(`method-row-${WISE}`);
    expect(within(row).getByText('retired — sales already made still read this way')).toBeInTheDocument();
    expect(within(row).getByTestId(`deactivate-${WISE}`)).toBeDisabled();
  });

  it('a taken name in the deployed shape keeps its sentence and writes nothing again', async () => {
    const user = userEvent.setup();
    renderPanel([
      listRead([customMethod()]),
      {
        request: {
          query: CREATE_UNIT_PAYMENT_METHOD,
          variables: { input: { unitId: UNIT_ID, displayName: 'wise', idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        result: refused_by_the_api('CONFLICT', 'This Unit already has a payment method with this name.'),
      },
    ]);

    await user.click(await screen.findByTestId('create-payment-method'));
    await typeInto('method-name-field', 'wise', user);
    await user.click(screen.getByRole('button', { name: 'Add method' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('This Unit already has a payment method with this name.');
    expect(alert).not.toHaveTextContent(STALE_COPY);
    expect(screen.getByTestId('method-name-field')).toBeInTheDocument();
    expect(screen.getByTestId(`method-row-${WISE}`)).toBeInTheDocument();
  });

  it('a confirm the API refuses for a moved row is retried at the version the re-read answered', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    renderPanel([
      listRead([customMethod({ version: 3 })]),
      uploadAsk(`{"key":"${QR_KEY}"}`),
      {
        request: {
          query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              s3Key: QR_KEY,
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-2' },
            },
          },
        },
        result: {
          data: null,
          errors: [
            {
              message: RACE_SENTENCE,
              errorType: 'CONFLICT',
              errorInfo: { errorCode: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
            },
          ],
        },
      },
      listRead([customMethod({ version: 5 })]),
      uploadAsk(`{"key":"${QR_KEY}"}`, undefined, 'test-idem-3'),
      {
        request: {
          query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
          variables: {
            input: {
              unitId: UNIT_ID,
              paymentMethodId: WISE,
              s3Key: QR_KEY,
              version: { expectedVersion: 5 },
              idempotency: { idempotencyKey: 'test-idem-4' },
            },
          },
        },
        result: { data: { confirmUnitPaymentMethodQrUpload: customMethod({ qrCodeS3Key: QR_KEY, version: 6 }) } },
      },
      listRead([customMethod({ qrCodeS3Key: QR_KEY, version: 6 })], false, 3),
    ]);

    await user.click(await screen.findByTestId(`qr-${WISE}`));
    await chooseAndUpload(user);

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(STALE_COPY);
    expect(within(dialog).getByText('qr.png')).toBeInTheDocument();

    await chooseAndUpload(user);
    await waitFor(() => expect(screen.getByTestId(`qr-state-${WISE}`)).toHaveTextContent('View QR'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

function uploadAsk(
  fields: unknown,
  target: unknown = undefined,
  idempotencyKey = 'test-idem-1',
  uploadUrl = 'https://kernelworx-exports-ue1-dev.s3.amazonaws.com',
) {
  const info =
    target === null
      ? null
      : {
          __typename: 'S3UploadInfo',
          uploadUrl,
          fields,
          s3Key: QR_KEY,
        };
  return {
    request: {
      query: REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
      variables: {
        input: {
          unitId: UNIT_ID,
          paymentMethodId: WISE,
          contentType: 'image/png',
          sha256: '0'.repeat(64),
          idempotency: { idempotencyKey },
        },
      },
    },
    result: { data: { requestUnitPaymentMethodQrUpload: info } },
  };
}

function uploadConfirmRefused(code: string, message: string, expectedVersion = 3, idempotencyKey = 'test-idem-2') {
  return {
    request: {
      query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
      variables: {
        input: {
          unitId: UNIT_ID,
          paymentMethodId: WISE,
          s3Key: QR_KEY,
          version: { expectedVersion },
          idempotency: { idempotencyKey },
        },
      },
    },
    error: refused(code, message),
  };
}
