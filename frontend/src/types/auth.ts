export interface Account {
  accountId: string;
  email: string;
  givenName?: string;
  familyName?: string;
  city?: string;
  state?: string;
  unitType?: string;
  unitNumber?: number | null;
  isAdmin: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface AuthContextValue {
  account: Account | null;

  loading: boolean;

  isAuthenticated: boolean;

  isAdmin: boolean;

  login: () => Promise<void>;

  loginWithPassword: (email: string, password: string) => Promise<{ isSignedIn: boolean }>;

  logout: () => Promise<void>;

  refreshSession: () => Promise<void>;
}
