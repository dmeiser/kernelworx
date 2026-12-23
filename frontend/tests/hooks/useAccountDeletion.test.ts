
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { renderHook, act, waitFor } from '@testing-library/react';
import { useAccountDeletion } from '../../src/hooks/useAccountDeletion';
import { fetchAllMyProfiles } from '../../src/lib/myProfiles';

vi.mock('@apollo/client/react', () => ({
  useApolloClient: () => mockClient,
}));

vi.mock('../../src/lib/myProfiles', () => ({
  fetchAllMyProfiles: vi.fn(),
}));

const mockClient = {
  mutate: vi.fn(),
  query: vi.fn(),
};

vi.mocked(fetchAllMyProfiles);

const notFoundError = new Error('Profile not found');

function emptyUnitsPage() {
  return {
    data: {
      myUnits: {
        items: [],
        pageInfo: { hasNextPage: false, endCursor: null },
      },
    },
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  mockClient.query.mockResolvedValue(emptyUnitsPage());
});

function setup(options?: { onSuccess?: () => void }) {
  return renderHook(() => useAccountDeletion(options));
}

describe('useAccountDeletion — loadProfiles', () => {
  test('drops entries without a profileId and defaults a missing sellerName', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
      { profileId: null, sellerName: 'Ignored' },
      { profileId: 'PROFILE#b' },
    ] as never);

    const { result } = setup();
    let discovered: unknown;
    await act(async () => {
      discovered = await result.current.loadProfiles();
    });

    expect(discovered).toEqual([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex', status: 'pending' },
      { profileId: 'PROFILE#b', sellerName: 'Scout Profile', status: 'pending' },
    ]);
    expect(result.current.isDiscovered).toBe(true);
    expect(result.current.error).toBeNull();
  });

  test('falls back to a generic message when discovery rejects with a non-Error', async () => {
    vi.mocked(fetchAllMyProfiles).mockRejectedValue('network down');

    const { result } = setup();
    await act(async () => {
      await result.current.loadProfiles();
    });

    expect(result.current.error).toBe('Failed to load user profiles');
    expect(result.current.isDiscovered).toBe(false);
    expect(result.current.profiles).toEqual([]);
  });
});

describe('useAccountDeletion — profile deletion branches', () => {
  test('swallows not-found profile errors and completes the deletion', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.mutate.mockRejectedValueOnce(notFoundError).mockResolvedValue({ data: { deleteMyAccount: true } });
    const onSuccess = vi.fn();

    const { result } = setup({ onSuccess });
    await act(async () => {
      await result.current.startDeletion();
    });

    await waitFor(() => expect(result.current.step).toBe('completed'));
    expect(result.current.profiles[0].status).toBe('completed');
    expect(onSuccess).toHaveBeenCalled();
  });

  test('fails the step when mutate resolves with a result.error', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.mutate
      .mockResolvedValueOnce({ error: new Error('graphql failure') })
      .mockResolvedValueOnce({ data: { deleteMyAccount: true } });

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.profiles[0].status).toBe('failed');
    expect(result.current.profiles[0].error).toBe('graphql failure');
  });

  test('treats a rejected plain string as a non-not-found failure', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.mutate.mockRejectedValue('plain failure');

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.profiles[0].status).toBe('failed');
    expect(result.current.profiles[0].error).toBe('Failed to delete profile');
  });

  test('treats an object rejection without a message as a non-not-found failure', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.mutate.mockRejectedValue({ code: 'SomeException' });

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.profiles[0].status).toBe('failed');
    expect(result.current.profiles[0].error).toBe('Failed to delete profile');
  });
});

describe('useAccountDeletion — account finalization and discovery branches', () => {
  test('uses the generic message when account deletion rejects with a non-Error', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.mutate
      .mockResolvedValueOnce({ data: { deleteSellerProfile: true } })
      .mockRejectedValueOnce('account boom');

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.error).toBe('Failed to delete account');
  });

  test('startDeletion surfaces a generic message when discovery rejects with a non-Error', async () => {
    vi.mocked(fetchAllMyProfiles).mockRejectedValue('discover boom');

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.error).toBe('Failed to load user profiles');
  });
});

describe('useAccountDeletion — Unit final-admin preflight', () => {
  const unit = (unitId: string, adminCount: number) => ({
    unitId,
    unitType: 'Pack',
    unitNumber: 559,
    city: 'Ann Arbor',
    state: 'MI',
    displayName: `Pack ${unitId}`,
    adminCount,
  });

  test('refuses before deleting any profile when the caller is the sole Unit admin', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.query.mockResolvedValue({
      data: {
        myUnits: {
          items: [unit('UNIT#u1', 1), unit('UNIT#u2', 2)],
          pageInfo: { hasNextPage: false, endCursor: null },
        },
      },
    });

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.error).toContain('Pack UNIT#u1');
    expect(result.current.error).toContain('no further profiles were deleted');
    expect(result.current.error).not.toContain('UNIT#u2');
    expect(mockClient.mutate).not.toHaveBeenCalled();
    expect(result.current.profiles[0].status).toBe('pending');
  });

  test('pages through myUnits and proceeds when another admin exists on every Unit', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.query
      .mockResolvedValueOnce({
        data: {
          myUnits: {
            items: [unit('UNIT#u1', 2)],
            pageInfo: { hasNextPage: true, endCursor: 'cursor-1' },
          },
        },
      })
      .mockResolvedValueOnce({
        data: {
          myUnits: {
            items: [unit('UNIT#u2', 3)],
            pageInfo: { hasNextPage: false, endCursor: null },
          },
        },
      });
    mockClient.mutate
      .mockResolvedValueOnce({ data: { deleteSellerProfile: true } })
      .mockResolvedValueOnce({ data: { deleteMyAccount: true } });

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    await waitFor(() => expect(result.current.step).toBe('completed'));
    expect(mockClient.query).toHaveBeenCalledTimes(2);
    expect(mockClient.query).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ variables: { page: { limit: expect.any(Number), cursor: 'cursor-1' } } }),
    );
  });

  test('surfaces a preflight query rejection and deletes nothing', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.query.mockRejectedValue(new Error('Unit lookup unavailable'));

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.error).toContain('Failed to check Unit admin status');
    expect(mockClient.mutate).not.toHaveBeenCalled();
  });

  test('resumeDeletion re-runs the sole-admin preflight before deleting remaining profiles', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    const soleAdminPage = {
      data: {
        myUnits: {
          items: [unit('UNIT#u1', 1)],
          pageInfo: { hasNextPage: false, endCursor: null },
        },
      },
    };
    mockClient.query.mockResolvedValue(soleAdminPage);

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });
    expect(result.current.step).toBe('error');
    expect(mockClient.mutate).not.toHaveBeenCalled();

    // Still the last admin on resume: refuse again without deleting the profile.
    await act(async () => {
      await result.current.resumeDeletion();
    });
    expect(result.current.step).toBe('error');
    expect(mockClient.mutate).not.toHaveBeenCalled();
    expect(mockClient.query).toHaveBeenCalledTimes(2);

    // Once another admin is added, resume proceeds through the preflight.
    mockClient.query.mockResolvedValueOnce({
      data: {
        myUnits: {
          items: [unit('UNIT#u1', 2)],
          pageInfo: { hasNextPage: false, endCursor: null },
        },
      },
    });
    mockClient.mutate
      .mockResolvedValueOnce({ data: { deleteSellerProfile: true } })
      .mockResolvedValueOnce({ data: { deleteMyAccount: true } });
    await act(async () => {
      await result.current.resumeDeletion();
    });
    await waitFor(() => expect(result.current.step).toBe('completed'));
  });

  test('surfaces a preflight GraphQL error and a non-Error rejection message', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.query.mockResolvedValueOnce({ error: new Error('GraphQL denied') });

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });
    expect(result.current.error).toContain('Failed to check Unit admin status');

    mockClient.query.mockRejectedValueOnce('offline');
    await act(async () => {
      await result.current.startDeletion();
    });
    expect(result.current.error).toContain('Failed to check Unit admin status');
    expect(mockClient.mutate).not.toHaveBeenCalled();
  });

  test.each([
    ['missing myUnits payload', { data: {} }],
    [
      'missing pageInfo',
      { data: { myUnits: { items: [] } } },
    ],
    [
      'next page without a cursor',
      { data: { myUnits: { items: [], pageInfo: { hasNextPage: true, endCursor: null } } } },
    ],
    [
      'non-advancing cursor',
      { data: { myUnits: { items: [], pageInfo: { hasNextPage: true, endCursor: 'cursor-1' } } } },
    ],
    [
      'multi-step cursor cycle',
      { data: { myUnits: { items: [], pageInfo: { hasNextPage: true, endCursor: 'cursor-a' } } } },
    ],
  ])('fails closed on broken myUnits pagination: %s', async (label, response) => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    if (label === 'non-advancing cursor') {
      mockClient.query
        .mockResolvedValueOnce(response)
        .mockResolvedValueOnce({
          data: { myUnits: { items: [], pageInfo: { hasNextPage: true, endCursor: 'cursor-1' } } },
        });
    } else if (label === 'multi-step cursor cycle') {
      mockClient.query
        .mockResolvedValueOnce(response)
        .mockResolvedValueOnce({
          data: { myUnits: { items: [], pageInfo: { hasNextPage: true, endCursor: 'cursor-b' } } },
        })
        .mockResolvedValueOnce({
          data: { myUnits: { items: [], pageInfo: { hasNextPage: true, endCursor: 'cursor-a' } } },
        });
    } else {
      mockClient.query.mockResolvedValueOnce(response);
    }

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.error).toContain('Failed to check Unit admin status');
    expect(mockClient.mutate).not.toHaveBeenCalled();
  });

  test.each([
    ['missing adminCount', { unitId: 'UNIT#u1', unitType: 'Pack', unitNumber: '559' }],
    ['non-finite adminCount', { unitId: 'UNIT#u1', unitType: 'Pack', unitNumber: '559', adminCount: Number.NaN }],
  ])('fails closed on a Unit with %s', async (_label, brokenUnit) => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.query.mockResolvedValueOnce({
      data: {
        myUnits: {
          items: [brokenUnit],
          pageInfo: { hasNextPage: false, endCursor: null },
        },
      },
    });

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.error).toContain('without adminCount');
    expect(mockClient.mutate).not.toHaveBeenCalled();
  });

  test('deduplicates and caps sole-admin Unit names in the refusal message', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.query.mockResolvedValueOnce({
      data: {
        myUnits: {
          items: [
            unit('UNIT#u1', 1),
            unit('UNIT#u1', 1),
            unit('UNIT#u2', 1),
            unit('UNIT#u3', 1),
            unit('UNIT#u4', 1),
          ],
          pageInfo: { hasNextPage: false, endCursor: null },
        },
      },
    });

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.error).toContain('Pack UNIT#u1, Pack UNIT#u2, Pack UNIT#u3, and 1 more');
    expect(result.current.error).not.toContain('Pack UNIT#u4');
  });

  test('enters a busy step while the sole-admin preflight is in flight', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    let resolveUnits!: (value: unknown) => void;
    mockClient.query.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveUnits = resolve;
        }),
    );

    const { result } = setup();
    let pending!: Promise<void>;
    act(() => {
      pending = result.current.startDeletion();
    });
    await waitFor(() => expect(result.current.step).toBe('deleting-profiles'));
    expect(result.current.isProcessing).toBe(true);

    await act(async () => {
      resolveUnits({
        data: {
          myUnits: {
            items: [unit('UNIT#u1', 1)],
            pageInfo: { hasNextPage: false, endCursor: null },
          },
        },
      });
      await pending;
    });
    expect(result.current.step).toBe('error');
    expect(result.current.isProcessing).toBe(false);
    expect(mockClient.mutate).not.toHaveBeenCalled();
  });

  test('resume after all profiles complete enters a busy step during the preflight', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.query.mockResolvedValueOnce({
      data: {
        myUnits: {
          items: [unit('UNIT#u1', 2)],
          pageInfo: { hasNextPage: false, endCursor: null },
        },
      },
    });
    mockClient.mutate
      .mockResolvedValueOnce({ data: { deleteSellerProfile: true } })
      .mockRejectedValueOnce(new Error('account delete failed'));

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });
    expect(result.current.step).toBe('error');
    expect(result.current.profiles[0].status).toBe('completed');

    let resolveUnits!: (value: unknown) => void;
    mockClient.query.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveUnits = resolve;
        }),
    );
    mockClient.mutate.mockResolvedValue({ data: { deleteMyAccount: true } });

    let pending!: Promise<void>;
    act(() => {
      pending = result.current.resumeDeletion();
    });
    await waitFor(() => expect(result.current.step).toBe('deleting-profiles'));
    expect(result.current.isProcessing).toBe(true);

    await act(async () => {
      resolveUnits({
        data: {
          myUnits: {
            items: [unit('UNIT#u1', 2)],
            pageInfo: { hasNextPage: false, endCursor: null },
          },
        },
      });
      await pending;
    });
    await waitFor(() => expect(result.current.step).toBe('completed'));
  });

  test('reports already-found sole-admin units when a later myUnits page fails', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.query
      .mockResolvedValueOnce({
        data: {
          myUnits: {
            items: [unit('UNIT#blocker-1', 1)],
            pageInfo: { hasNextPage: true, endCursor: 'cursor-1' },
          },
        },
      })
      .mockRejectedValueOnce(new Error('network blip on page 2'));

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.accountDeleteFailed).toBe(false);
    expect(result.current.error).toContain('Pack UNIT#blocker-1');
    expect(mockClient.mutate).not.toHaveBeenCalled();
  });

  test('blocks the all-profiles-completed resume branch when a sole-admin unit is detected', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    mockClient.query.mockResolvedValueOnce({
      data: {
        myUnits: {
          items: [unit('UNIT#u1', 2)],
          pageInfo: { hasNextPage: false, endCursor: null },
        },
      },
    });
    mockClient.mutate
      .mockResolvedValueOnce({ data: { deleteSellerProfile: true } })
      .mockRejectedValueOnce(new Error('account delete failed'));

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });
    expect(result.current.step).toBe('error');
    expect(result.current.accountDeleteFailed).toBe(true);
    expect(result.current.profiles[0].status).toBe('completed');

    mockClient.mutate.mockClear();
    mockClient.query.mockResolvedValueOnce({
      data: {
        myUnits: {
          items: [unit('UNIT#u1', 1)],
          pageInfo: { hasNextPage: false, endCursor: null },
        },
      },
    });

    await act(async () => {
      await result.current.resumeDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.accountDeleteFailed).toBe(false);
    expect(result.current.error).toContain('last Unit admin');
    expect(mockClient.mutate).not.toHaveBeenCalled();
  });

  test('suppresses concurrent startDeletion/resumeDeletion and reset while in flight', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([
      { profileId: 'PROFILE#a', sellerName: 'Scout Alex' },
    ] as never);
    let resolveUnits!: (value: unknown) => void;
    mockClient.query.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveUnits = resolve;
        }),
    );

    const { result } = setup();
    let pending!: Promise<void>;
    act(() => {
      pending = result.current.startDeletion();
    });
    await waitFor(() => expect(result.current.step).toBe('deleting-profiles'));

    await act(async () => {
      await result.current.startDeletion();
      await result.current.resumeDeletion();
      result.current.reset();
    });
    expect(mockClient.query).toHaveBeenCalledTimes(1);
    expect(result.current.profiles).toHaveLength(1);

    await act(async () => {
      resolveUnits({
        data: {
          myUnits: {
            items: [unit('UNIT#u1', 1)],
            pageInfo: { hasNextPage: false, endCursor: null },
          },
        },
      });
      await pending;
    });
    expect(result.current.step).toBe('error');
  });

  test('sets accountDeleteFailed when DELETE_MY_ACCOUNT resolves with a GraphQL error', async () => {
    vi.mocked(fetchAllMyProfiles).mockResolvedValue([] as never);
    mockClient.query.mockResolvedValueOnce({
      data: {
        myUnits: {
          items: [],
          pageInfo: { hasNextPage: false, endCursor: null },
        },
      },
    });
    mockClient.mutate.mockResolvedValueOnce({ error: new Error('account delete denied') });

    const { result } = setup();
    await act(async () => {
      await result.current.startDeletion();
    });

    expect(result.current.step).toBe('error');
    expect(result.current.accountDeleteFailed).toBe(true);
    expect(result.current.error).toContain('account delete denied');
  });
});
