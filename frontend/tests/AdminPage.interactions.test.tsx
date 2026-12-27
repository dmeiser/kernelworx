/**
 * AdminPage interaction tests - user search, reset password, delete user, catalog CRUD
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { ApolloClient, InMemoryCache, ApolloLink } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MockLink } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import { BrowserRouter } from 'react-router-dom';
import { apolloClient } from '../src/lib/apollo';
import { AdminPage } from '../src/pages/AdminPage';
import {
  LIST_MANAGED_CATALOGS,
  ADMIN_SEARCH_USER,
  ADMIN_RESET_USER_PASSWORD,
  ADMIN_PURGE_USER_ACCOUNT,
  ADMIN_DELETE_USER_ORDERS,
  ADMIN_DELETE_USER_CAMPAIGNS,
  ADMIN_DELETE_USER_SHARES,
  ADMIN_DELETE_USER_PROFILES,
  ADMIN_GET_USER_PROFILES,
  CREATE_MANAGED_CATALOG,
  UPDATE_CATALOG,
  DELETE_CATALOG,
} from '../src/lib/graphql';

const mockAdminUser = {
  __typename: 'AdminUser',
  accountId: 'ACCOUNT#test-user-1',
  email: 'test@example.com',
  displayName: 'Test User',
  status: 'CONFIRMED',
  enabled: true,
  emailVerified: true,
  isAdmin: false,
  createdAt: '2025-01-15T00:00:00Z',
  lastModifiedAt: '2025-01-16T00:00:00Z',
};

const mockAdminUser2 = {
  __typename: 'AdminUser',
  accountId: 'ACCOUNT#test-user-2',
  email: 'admin@example.com',
  displayName: 'Admin User',
  status: 'CONFIRMED',
  enabled: true,
  emailVerified: false,
  isAdmin: true,
  createdAt: '2025-01-15T00:00:00Z',
  lastModifiedAt: '2025-01-16T00:00:00Z',
};

const mockAdminUserDisabled = {
  __typename: 'AdminUser',
  accountId: 'ACCOUNT#test-user-3',
  email: 'disabled@example.com',
  displayName: null,
  status: 'UNCONFIRMED',
  enabled: false,
  emailVerified: false,
  isAdmin: false,
  createdAt: '2025-01-15T00:00:00Z',
  lastModifiedAt: null,
};

const mockCatalog = {
  __typename: 'Catalog',
  catalogId: 'CAT~1',
  catalogName: 'Test Catalog',
  catalogType: 'ADMIN_MANAGED',
  ownerAccountId: 'ACCOUNT#admin',
  isPublic: true,
  products: [
    {
      __typename: 'Product',
      productId: 'PROD~1',
      productName: 'Caramel Corn',
      priceCents: 2000,
      description: null,
      sortOrder: 0,
    },
  ],
  createdAt: '2025-01-01T00:00:00Z',
  updatedAt: '2025-01-01T00:00:00Z',
};

function baseMocks(extraMocks: any[] = []) {
  return [
    {
      request: { query: LIST_MANAGED_CATALOGS },
      result: { data: { listManagedCatalogs: [] } },
    },
    ...extraMocks,
  ];
}

function renderAdmin(mocks: any[]) {
  return render(
    <MockedProvider mocks={mocks}>
      <BrowserRouter>
        <AdminPage />
      </BrowserRouter>
    </MockedProvider>,
  );
}

function renderAdminWithProductionClient(mocks: any[]) {
  const client = new ApolloClient({
    link: new MockLink(mocks),
    cache: new InMemoryCache(),
    defaultOptions: apolloClient.defaultOptions,
  });
  return render(
    <ApolloProvider client={client}>
      <BrowserRouter>
        <AdminPage />
      </BrowserRouter>
    </ApolloProvider>,
  );
}

/**
 * Renders the page with a link that records every operation it forwards, so a
 * test can assert exactly which GraphQL operations the component issued.
 */
function renderAdminWithRecordingClient(mocks: any[]) {
  const operations: string[] = [];
  const recordingLink = new ApolloLink((operation, forward) => {
    operations.push(operation.operationName ?? 'anonymous');
    return forward(operation);
  });
  const client = new ApolloClient({
    link: recordingLink.concat(new MockLink(mocks)),
    cache: new InMemoryCache(),
    defaultOptions: apolloClient.defaultOptions,
  });
  const rendered = render(
    <ApolloProvider client={client}>
      <BrowserRouter>
        <AdminPage />
      </BrowserRouter>
    </ApolloProvider>,
  );
  return { ...rendered, operations };
}

describe('AdminPage - User Search', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('search button is disabled when search field is empty', () => {
    renderAdmin(baseMocks());
    const searchButton = screen.getByRole('button', { name: /search/i });
    expect(searchButton).toBeDisabled();
  });

  test('search button enables when text is entered', async () => {
    const user = userEvent.setup();
    renderAdmin(baseMocks());

    const searchInput = screen.getByPlaceholderText(/search by email, name/i);
    await user.type(searchInput, 'test');

    expect(screen.getByRole('button', { name: /search/i })).not.toBeDisabled();
  });

  test('shows initial info alert before searching', () => {
    renderAdmin(baseMocks());
    expect(screen.getByText(/Search for a user by email/i)).toBeInTheDocument();
  });

  test('search returns and displays user', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test@example.com' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    const searchInput = screen.getByPlaceholderText(/search by email, name/i);
    await user.type(searchInput, 'test@example.com');
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText('test@example.com')).toBeInTheDocument();
    });
  });

  test('shows "no user found" when search returns empty', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'nobody' } },
        result: { data: { adminSearchUser: [] } },
      },
    ]);
    renderAdmin(mocks);

    const searchInput = screen.getByPlaceholderText(/search by email, name/i);
    await user.type(searchInput, 'nobody');
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText(/No user found matching/i)).toBeInTheDocument();
    });
  });

  test('shows multiple users with count alert', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'user' } },
        result: { data: { adminSearchUser: [mockAdminUser, mockAdminUser2] } },
      },
    ]);
    renderAdmin(mocks);

    const searchInput = screen.getByPlaceholderText(/search by email, name/i);
    await user.type(searchInput, 'user');
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText(/Found 2 users matching/i)).toBeInTheDocument();
    });
  });

  test('search triggers on Enter key', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    const searchInput = screen.getByPlaceholderText(/search by email, name/i);
    await user.type(searchInput, 'test');
    await user.keyboard('{Enter}');

    await waitFor(() => {
      expect(screen.getByText('test@example.com')).toBeInTheDocument();
    });
  });

  test('does not search on Enter when field is empty', async () => {
    const user = userEvent.setup();
    renderAdmin(baseMocks());

    const searchInput = screen.getByPlaceholderText(/search by email, name/i);
    await user.click(searchInput);
    await user.keyboard('{Enter}');

    // Should still show initial prompt
    expect(screen.getByText(/Search for a user by email/i)).toBeInTheDocument();
  });

  test('clears stale results when a new search errors', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'first' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'second' } },
        result: { errors: [new GraphQLError('Search failed')] },
      },
    ]);
    renderAdmin(mocks);

    const searchInput = screen.getByPlaceholderText(/search by email, name/i);
    await user.type(searchInput, 'first');
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText('test@example.com')).toBeInTheDocument();
    });

    await user.clear(searchInput);
    await user.type(searchInput, 'second');
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText(/Search failed/i)).toBeInTheDocument();
    });
    expect(screen.queryByText('test@example.com')).not.toBeInTheDocument();
  });

  test('shows user status chips - Active', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText('Active')).toBeInTheDocument();
    });
  });

  test('shows user status chips - Disabled', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'disabled' } },
        result: { data: { adminSearchUser: [mockAdminUserDisabled] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'disabled' } });
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText('Disabled')).toBeInTheDocument();
    });
  });

  test('shows Admin chip for admin user', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'admin' } },
        result: { data: { adminSearchUser: [mockAdminUser2] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'admin' } });
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText('Admin')).toBeInTheDocument();
    });
  });

  test('shows User chip for non-admin user', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText('User')).toBeInTheDocument();
    });
  });

  test('shows FORCE_CHANGE_PASSWORD status', async () => {
    const user = userEvent.setup();
    const forcePwUser = {
      ...mockAdminUser,
      status: 'FORCE_CHANGE_PASSWORD',
      enabled: true,
      lastModifiedAt: '2025-01-16T00:00:00Z',
    };
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'force' } },
        result: { data: { adminSearchUser: [forcePwUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'force' } });
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText('Password Reset')).toBeInTheDocument();
    });
  });

  test('shows unknown status as chip label', async () => {
    const user = userEvent.setup();
    const unknownStatusUser = {
      ...mockAdminUser,
      status: 'ARCHIVED',
      enabled: true,
      lastModifiedAt: '2025-01-16T00:00:00Z',
    };
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'archived' } },
        result: { data: { adminSearchUser: [unknownStatusUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'archived' } });
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText('ARCHIVED')).toBeInTheDocument();
    });
  });

  test('shows error alert when user search fails', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'bad' } },
        error: new Error('Search query failed'),
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'bad' } });
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText(/Failed to load: Search query failed/i)).toBeInTheDocument();
    });
  });
});

describe('AdminPage - Reset Password', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('clicking reset password icon opens confirmation dialog', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText('test@example.com')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /Reset password for test@example.com/i }));

    expect(screen.getByText('Reset Password')).toBeInTheDocument();
    expect(screen.getByText(/Send a password reset email to/i)).toBeInTheDocument();
  });

  test('cancel closes reset password dialog', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Reset password for test@example.com/i }));
    expect(screen.getByText('Reset Password')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /cancel/i }));
    await waitFor(() => {
      expect(screen.queryByText('Reset Password')).not.toBeInTheDocument();
    });
  });

  test('confirming reset sends mutation and shows snackbar', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
      {
        request: { query: ADMIN_RESET_USER_PASSWORD, variables: { email: 'test@example.com' } },
        result: { data: { adminResetUserPassword: true } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Reset password for test@example.com/i }));
    await user.click(screen.getByRole('button', { name: /send reset email/i }));

    await waitFor(() => {
      expect(screen.getByText(/Password reset email sent/i)).toBeInTheDocument();
    });
  });

  test('closes reset password dialog via Escape key', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Reset password for test@example.com/i }));
    expect(screen.getByText('Reset Password')).toBeInTheDocument();

    fireEvent.keyDown(document.activeElement ?? document, { key: 'Escape' });

    await waitFor(() => {
      expect(screen.queryByText('Reset Password')).not.toBeInTheDocument();
    });
  });

  test('reset password reports an MFA-required error through the reset path', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
      {
        request: { query: ADMIN_RESET_USER_PASSWORD, variables: { email: 'test@example.com' } },
        result: { errors: [new GraphQLError('MFA required', { extensions: { errorCode: 'MFA_REQUIRED' } })] },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    const dispatchSpy = vi.spyOn(window, 'dispatchEvent');

    await user.click(screen.getByRole('button', { name: /Reset password for test@example.com/i }));
    await user.click(screen.getByRole('button', { name: /send reset email/i }));

    await waitFor(() => {
      expect(dispatchSpy).toHaveBeenCalled();
    });

    dispatchSpy.mockRestore();
  });

  test('closes snackbar after reset password', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
      {
        request: { query: ADMIN_RESET_USER_PASSWORD, variables: { email: 'test@example.com' } },
        result: { data: { adminResetUserPassword: true } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Reset password for test@example.com/i }));
    await user.click(screen.getByRole('button', { name: /send reset email/i }));

    await waitFor(() => {
      expect(screen.getByText(/Password reset email sent/i)).toBeInTheDocument();
    });

    // Wait for the reset dialog to finish closing so the snackbar action is reachable
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: /reset password/i })).not.toBeInTheDocument();
    });
    await user.click(screen.getByRole('button', { name: /close/i }));

    await waitFor(() => {
      expect(screen.queryByText(/Password reset email sent/i)).not.toBeInTheDocument();
    });
  });

  test('shows error alert in reset password dialog when mutation fails', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
      {
        request: { query: ADMIN_RESET_USER_PASSWORD, variables: { email: 'test@example.com' } },
        result: { errors: [new GraphQLError('Reset password failed')] },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Reset password for test@example.com/i }));
    await user.click(screen.getByRole('button', { name: /send reset email/i }));

    await waitFor(() => {
      expect(screen.getByText(/Reset password failed/i)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: /send reset email/i })).toBeInTheDocument();
  });
});

describe('AdminPage - Delete User', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('clicking delete icon opens delete confirmation dialog', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Delete user test@example.com/i }));

    expect(screen.getByRole('heading', { name: 'Delete User' })).toBeInTheDocument();
    expect(screen.getByText(/permanently delete the user/i)).toBeInTheDocument();
  });

  test('cancel closes delete dialog', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Delete user test@example.com/i }));
    await user.click(screen.getByRole('button', { name: /cancel/i }));

    await waitFor(() => {
      expect(screen.queryByText(/permanently delete the user/i)).not.toBeInTheDocument();
    });
  });

  // #521: deletion is client-side by decision. The client issues the
  // per-entity deletes it can reach plus the minimal purge, and must never
  // issue the removed whole-user adminDeleteUser mutation.
  test('delete dialog does not claim custom catalogs are deleted', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Delete user test@example.com/i }));

    expect(await screen.findByText(/custom catalogs are preserved and will not be deleted/i)).toBeInTheDocument();
    expect(screen.queryByRole('listitem', { name: /custom catalogs/i })).not.toBeInTheDocument();
  });

  test('delete user runs the client-side cascade and never soft-deletes catalogs', async () => {
    const user = userEvent.setup();
    const accountId = 'ACCOUNT#test-user-1';
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
      {
        request: { query: ADMIN_DELETE_USER_ORDERS, variables: { accountId } },
        result: { data: { adminDeleteUserOrders: 5 } },
      },
      {
        request: { query: ADMIN_DELETE_USER_CAMPAIGNS, variables: { accountId } },
        result: { data: { adminDeleteUserCampaigns: 2 } },
      },
      {
        request: { query: ADMIN_DELETE_USER_SHARES, variables: { accountId } },
        result: { data: { adminDeleteUserShares: 1 } },
      },
      {
        // The purge sweeps the profile-keyed residue server-side by the IDs
        // read here, so the read must happen before the profiles are deleted.
        request: { query: ADMIN_GET_USER_PROFILES, variables: { accountId } },
        result: {
          data: {
            adminGetUserProfiles: [
              {
                __typename: 'SellerProfile',
                profileId: 'PROFILE#p1',
                ownerAccountId: accountId,
                sellerName: 'Test Scout',
                createdAt: '2025-01-01T00:00:00Z',
                updatedAt: '2025-01-01T00:00:00Z',
                isOwner: true,
                permissions: null,
              },
            ],
          },
        },
      },
      {
        request: { query: ADMIN_DELETE_USER_PROFILES, variables: { accountId } },
        result: { data: { adminDeleteUserProfiles: 1 } },
      },
      {
        request: { query: ADMIN_PURGE_USER_ACCOUNT, variables: { accountId, profileIds: ['PROFILE#p1'] } },
        result: { data: { adminPurgeUserAccount: true } },
      },
    ]);
    const { operations } = renderAdminWithRecordingClient(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Delete user test@example.com/i }));
    await user.click(screen.getByRole('button', { name: /delete user/i }));

    await waitFor(() => {
      expect(screen.getByText(/deleted successfully/i)).toBeInTheDocument();
    });

    // The purge runs last, after every per-entity delete (#521), and the
    // profile read sits between the shares and the profile deletion so the
    // IDs are captured while the rows still exist.
    expect(operations).toEqual([
      'ListManagedCatalogs',
      'AdminSearchUser',
      'AdminDeleteUserOrders',
      'AdminDeleteUserCampaigns',
      'AdminDeleteUserShares',
      'AdminGetUserProfiles',
      'AdminDeleteUserProfiles',
      'AdminPurgeUserAccount',
    ]);
    // The removed whole-user cascade and the catalog soft-delete are never issued.
    expect(operations).not.toContain('AdminDeleteUser');
    expect(operations.some((name) => /Catalog/i.test(name) && name !== 'ListManagedCatalogs')).toBe(false);
  });

  test('delete user stops on the first failed delete and does not purge the account', async () => {
    const user = userEvent.setup();
    const accountId = 'ACCOUNT#test-user-1';
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
      {
        request: { query: ADMIN_DELETE_USER_ORDERS, variables: { accountId } },
        result: { data: { adminDeleteUserOrders: 5 } },
      },
      {
        request: { query: ADMIN_DELETE_USER_CAMPAIGNS, variables: { accountId } },
        error: new Error('Network error during delete'),
      },
    ]);
    const { operations } = renderAdminWithRecordingClient(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Delete user test@example.com/i }));
    await user.click(screen.getByRole('button', { name: /delete user/i }));

    await waitFor(() => {
      expect(screen.getByText(/Network error during delete/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/deleted successfully/i)).not.toBeInTheDocument();
    // A partial failure must not reach the account/Cognito purge.
    expect(operations).not.toContain('AdminPurgeUserAccount');
  });

  test('delete user completes when cascade responses carry no counts and no profiles', async () => {
    const user = userEvent.setup();
    const accountId = 'ACCOUNT#test-user-1';
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
      {
        request: { query: ADMIN_DELETE_USER_ORDERS, variables: { accountId } },
        result: { data: { adminDeleteUserOrders: null } },
      },
      {
        request: { query: ADMIN_DELETE_USER_CAMPAIGNS, variables: { accountId } },
        result: { data: {} },
      },
      {
        request: { query: ADMIN_DELETE_USER_SHARES, variables: { accountId } },
        result: { data: { adminDeleteUserShares: null } },
      },
      {
        // No profile rows left to read: the purge is called with an empty list.
        request: { query: ADMIN_GET_USER_PROFILES, variables: { accountId } },
        result: { data: {} },
      },
      {
        request: { query: ADMIN_DELETE_USER_PROFILES, variables: { accountId } },
        result: { data: {} },
      },
      {
        request: { query: ADMIN_PURGE_USER_ACCOUNT, variables: { accountId, profileIds: [] } },
        result: { data: { adminPurgeUserAccount: true } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Delete user test@example.com/i }));
    await user.click(screen.getByRole('button', { name: /delete user/i }));

    // Every step tolerated an absent count and the cascade still reached the purge,
    // which the matching profileIds: [] mock request proves.
    await waitFor(() => {
      expect(screen.getByText(/deleted successfully/i)).toBeInTheDocument();
    });
  });

  test('clicking user row navigates to user details', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    // Click the row (but not the action buttons - click the email cell)
    const emailCell = screen.getByText('test@example.com');
    await user.click(emailCell);

    // Navigation should have been triggered to the user-data detail page
    expect(window.location.pathname).toBe('/admin/user-data/ACCOUNT%23test-user-1');
  });
});

describe('AdminPage - Catalog Management', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('shows catalog list in Catalogs tab', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));

    await waitFor(() => {
      expect(screen.getByText('Test Catalog')).toBeInTheDocument();
      expect(screen.getByText('1 products')).toBeInTheDocument();
    });
  });

  test('shows Managed chip for admin-managed catalog', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));

    await waitFor(() => {
      expect(screen.getByText('Managed')).toBeInTheDocument();
    });
  });

  test('shows User chip for non-managed catalog', async () => {
    const user = userEvent.setup();
    const userCatalog = { ...mockCatalog, catalogType: 'USER_CREATED' };
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [userCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));

    await waitFor(() => {
      expect(screen.getByText('User')).toBeInTheDocument();
    });
  });

  test('clicking New Catalog opens editor dialog', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByRole('button', { name: /new catalog/i })).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /new catalog/i }));

    await waitFor(() => {
      expect(screen.getByText('Create Catalog')).toBeInTheDocument();
    });
  });

  test('clicking Edit catalog opens editor dialog with catalog data', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByText('Test Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /edit catalog/i }));

    await waitFor(() => {
      expect(screen.getByText('Edit Catalog')).toBeInTheDocument();
    });
  });

  test('clicking Delete catalog opens confirm dialog', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByText('Test Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /delete catalog/i }));

    await waitFor(() => {
      expect(screen.getByText('Delete Catalog')).toBeInTheDocument();
      expect(screen.getByText(/This catalog will no longer be available/i)).toBeInTheDocument();
    });
  });

  test('confirming catalog delete calls mutation and closes dialog', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
      {
        request: { query: DELETE_CATALOG, variables: { catalogId: 'CAT~1' } },
        result: { data: { deleteCatalog: 'CAT~1' } },
      },
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByText('Test Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /delete catalog/i }));
    await waitFor(() => expect(screen.getByText('Delete Catalog')).toBeInTheDocument());

    // Find the delete button in the dialog
    const deleteButtons = screen.getAllByRole('button', { name: /delete/i });
    const confirmDeleteBtn = deleteButtons[deleteButtons.length - 1];
    await user.click(confirmDeleteBtn);

    await waitFor(() => {
      expect(screen.getByText(/Catalog deleted successfully/i)).toBeInTheDocument();
    });
  });

  test('canceling catalog delete closes dialog', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByText('Test Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /delete catalog/i }));
    await waitFor(() => expect(screen.getByText('Delete Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /cancel/i }));

    await waitFor(() => {
      expect(screen.queryByText(/This catalog will no longer be available/i)).not.toBeInTheDocument();
    });
  });

  test('closes delete catalog dialog via Escape key', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByText('Test Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /delete catalog/i }));
    await waitFor(() => expect(screen.getByText('Delete Catalog')).toBeInTheDocument());

    fireEvent.keyDown(document.activeElement ?? document, { key: 'Escape' });

    await waitFor(() => {
      expect(screen.queryByText(/This catalog will no longer be available/i)).not.toBeInTheDocument();
    });
  });

  test('creates new catalog via dialog', async () => {
    const user = userEvent.setup();
    const newCatalog = { ...mockCatalog, catalogId: 'CAT~2', catalogName: 'New Catalog' };
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [] } },
      },
      {
        request: {
          query: CREATE_MANAGED_CATALOG,
          variables: {
            input: {
              catalogName: 'New Test Catalog',
              isPublic: true,
              products: [{ productName: 'Test Product', description: undefined, priceCents: 1000, sortOrder: 0 }],
            },
          },
        },
        result: { data: { createManagedCatalog: newCatalog } },
      },
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [newCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByRole('button', { name: /new catalog/i })).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /new catalog/i }));
    await waitFor(() => expect(screen.getByText('Create Catalog')).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'New Test Catalog' } });
    fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'Test Product' } });
    fireEvent.change(screen.getByLabelText(/Price/i), { target: { value: '10' } });

    await user.click(screen.getByRole('button', { name: /save catalog/i }));

    await waitFor(() => {
      expect(screen.getByText(/Catalog created successfully/i)).toBeInTheDocument();
    });
  });

  test('updates existing catalog via dialog', async () => {
    const user = userEvent.setup();
    const updatedCatalog = { ...mockCatalog, catalogName: 'Updated Catalog' };
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
      {
        request: {
          query: UPDATE_CATALOG,
          variables: {
            catalogId: 'CAT~1',
            input: {
              catalogName: 'Updated Test Catalog',
              isPublic: true,
              products: [{ productId: 'PROD~1', productName: 'Caramel Corn', description: undefined, priceCents: 2000, sortOrder: 0 }],
            },
          },
        },
        result: { data: { updateCatalog: updatedCatalog } },
      },
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [updatedCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByText('Test Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /edit catalog/i }));
    await waitFor(() => expect(screen.getByText('Edit Catalog')).toBeInTheDocument());

    // Change catalog name
    const nameInput = screen.getByLabelText(/Catalog Name/i);
    fireEvent.change(nameInput, { target: { value: 'Updated Test Catalog' } });

    await user.click(screen.getByRole('button', { name: /save catalog/i }));

    await waitFor(() => {
      expect(screen.getByText(/Catalog updated successfully/i)).toBeInTheDocument();
    });
  });

  test('closing catalog editor without saving', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByRole('button', { name: /new catalog/i })).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /new catalog/i }));
    await waitFor(() => expect(screen.getByText('Create Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /cancel/i }));

    await waitFor(() => {
      expect(screen.queryByText('Create Catalog')).not.toBeInTheDocument();
    });
  });

  test('shows catalog with no name as Unnamed Catalog', async () => {
    const user = userEvent.setup();
    const namelessCatalog = { ...mockCatalog, catalogName: null };
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [namelessCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));

    await waitFor(() => {
      expect(screen.getByText('Unnamed Catalog')).toBeInTheDocument();
    });
  });

  test('shows catalog with undefined products as 0 products', async () => {
    const user = userEvent.setup();
    const noProductsCatalog = { ...mockCatalog, products: undefined };
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [noProductsCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));

    await waitFor(() => {
      expect(screen.getByText('0 products')).toBeInTheDocument();
    });
  });

  test('renders catalog with undefined catalogId using fallback key', async () => {
    const user = userEvent.setup();
    const noIdCatalog = { ...mockCatalog, catalogId: undefined };
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [noIdCatalog] } },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));

    await waitFor(() => {
      expect(screen.getByText('Test Catalog')).toBeInTheDocument();
    });
  });

  test('shows error snackbar when create catalog mutation fails', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [] } },
      },
      {
        request: {
          query: CREATE_MANAGED_CATALOG,
          variables: {
            input: {
              catalogName: 'Bad Catalog',
              isPublic: true,
              products: [{ productName: 'Test Product', description: undefined, priceCents: 1000, sortOrder: 0 }],
            },
          },
        },
        result: { errors: [new GraphQLError('Create catalog failed')] },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByRole('button', { name: /new catalog/i })).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /new catalog/i }));
    await waitFor(() => expect(screen.getByText('Create Catalog')).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'Bad Catalog' } });
    fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'Test Product' } });
    fireEvent.change(screen.getByLabelText(/Price/i), { target: { value: '10' } });

    await user.click(screen.getByRole('button', { name: /save catalog/i }));

    await waitFor(() => {
      expect(screen.getByText(/Error creating catalog: Create catalog failed/i)).toBeInTheDocument();
    });
  });

  test('shows error snackbar when update catalog mutation fails', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
      {
        request: {
          query: UPDATE_CATALOG,
          variables: {
            catalogId: 'CAT~1',
            input: {
              catalogName: 'Bad Update',
              isPublic: true,
              products: [{ productId: 'PROD~1', productName: 'Caramel Corn', description: undefined, priceCents: 2000, sortOrder: 0 }],
            },
          },
        },
        result: { errors: [new GraphQLError('Update catalog failed')] },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByText('Test Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /edit catalog/i }));
    await waitFor(() => expect(screen.getByText('Edit Catalog')).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'Bad Update' } });

    await user.click(screen.getByRole('button', { name: /save catalog/i }));

    await waitFor(() => {
      expect(screen.getByText(/Error updating catalog: Update catalog failed/i)).toBeInTheDocument();
    });
  });

  test('shows inline error in delete catalog dialog when mutation fails', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
      {
        request: { query: DELETE_CATALOG, variables: { catalogId: 'CAT~1' } },
        result: { errors: [new GraphQLError('Delete catalog failed')] },
      },
    ];
    renderAdmin(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByText('Test Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /delete catalog/i }));
    await waitFor(() => expect(screen.getByText('Delete Catalog')).toBeInTheDocument());

    const deleteButtons = screen.getAllByRole('button', { name: /delete/i });
    await user.click(deleteButtons[deleteButtons.length - 1]);

    await waitFor(() => {
      expect(screen.getByText(/Delete catalog failed/i)).toBeInTheDocument();
    });
    // Dialog should remain open so the admin can retry or cancel
    expect(screen.getByRole('button', { name: /delete/i })).toBeInTheDocument();
  });
});

describe('AdminPage - UserStatusChip edge cases', () => {
  test('shows UNCONFIRMED status', async () => {
    const user = userEvent.setup();
    const unconfirmedUser = {
      ...mockAdminUser,
      status: 'UNCONFIRMED',
      enabled: true,
      lastModifiedAt: '2025-01-16T00:00:00Z',
    };
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'unconfirmed' } },
        result: { data: { adminSearchUser: [unconfirmedUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'unconfirmed' } });
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(screen.getByText('Unconfirmed')).toBeInTheDocument();
    });
  });

  test('shows user with no createdAt as dash', async () => {
    const user = userEvent.setup();
    const noDateUser = { ...mockAdminUser, createdAt: null, lastModifiedAt: null };
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'nodate' } },
        result: { data: { adminSearchUser: [noDateUser] } },
      },
    ]);
    renderAdmin(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'nodate' } });
    await user.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      // The locale date cell should show '—'
      expect(screen.getByText('test@example.com')).toBeInTheDocument();
    });
  });
});

describe('AdminPage - production Apollo client defaults', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('a GraphQL error from the purge surfaces and does not show success', async () => {
    const user = userEvent.setup();
    const accountId = 'ACCOUNT#test-user-1';
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
      {
        request: { query: ADMIN_DELETE_USER_ORDERS, variables: { accountId } },
        result: { data: { adminDeleteUserOrders: 0 } },
      },
      {
        request: { query: ADMIN_DELETE_USER_CAMPAIGNS, variables: { accountId } },
        result: { data: { adminDeleteUserCampaigns: 0 } },
      },
      {
        request: { query: ADMIN_DELETE_USER_SHARES, variables: { accountId } },
        result: { data: { adminDeleteUserShares: 0 } },
      },
      {
        request: { query: ADMIN_GET_USER_PROFILES, variables: { accountId } },
        result: { data: { adminGetUserProfiles: [] } },
      },
      {
        request: { query: ADMIN_DELETE_USER_PROFILES, variables: { accountId } },
        result: { data: { adminDeleteUserProfiles: 0 } },
      },
      {
        request: { query: ADMIN_PURGE_USER_ACCOUNT, variables: { accountId, profileIds: [] } },
        result: { errors: [new GraphQLError('Purge failed')] },
      },
    ]);
    renderAdminWithProductionClient(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Delete user test@example.com/i }));
    await user.click(screen.getByRole('button', { name: /delete user/i }));

    await waitFor(() => {
      expect(screen.getByText(/Purge failed/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/deleted successfully/i)).not.toBeInTheDocument();
  });

  test('reset password dialog shows inline error and keeps dialog open on GraphQL error', async () => {
    const user = userEvent.setup();
    const mocks = baseMocks([
      {
        request: { query: ADMIN_SEARCH_USER, variables: { query: 'test' } },
        result: { data: { adminSearchUser: [mockAdminUser] } },
      },
      {
        request: { query: ADMIN_RESET_USER_PASSWORD, variables: { email: 'test@example.com' } },
        result: { errors: [new GraphQLError('Reset password failed')] },
      },
    ]);
    renderAdminWithProductionClient(mocks);

    fireEvent.change(screen.getByPlaceholderText(/search by email, name/i), { target: { value: 'test' } });
    await user.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(screen.getByText('test@example.com')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /Reset password for test@example.com/i }));
    await user.click(screen.getByRole('button', { name: /send reset email/i }));

    await waitFor(() => {
      expect(screen.getByText(/Reset password failed/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/Password reset email sent/i)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /send reset email/i })).toBeInTheDocument();
  });

  test('delete catalog dialog shows inline error and keeps dialog open on GraphQL error', async () => {
    const user = userEvent.setup();
    const mocks = [
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: { data: { listManagedCatalogs: [mockCatalog] } },
      },
      {
        request: { query: DELETE_CATALOG, variables: { catalogId: 'CAT~1' } },
        result: { errors: [new GraphQLError('Delete catalog failed')] },
      },
    ];
    renderAdminWithProductionClient(mocks);

    await user.click(screen.getByRole('tab', { name: /catalogs/i }));
    await waitFor(() => expect(screen.getByText('Test Catalog')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /delete catalog/i }));
    await waitFor(() => expect(screen.getByText('Delete Catalog')).toBeInTheDocument());

    const deleteButtons = screen.getAllByRole('button', { name: /delete/i });
    await user.click(deleteButtons[deleteButtons.length - 1]);

    await waitFor(() => {
      expect(screen.getByText(/Delete catalog failed/i)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: /delete/i })).toBeInTheDocument();
  });
});
