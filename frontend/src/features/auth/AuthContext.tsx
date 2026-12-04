import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { QueryClientContext } from '@tanstack/react-query';
import {
  AUTH_BROADCAST_CHANNEL_NAME,
  AUTH_SESSION_EPOCH_KEY,
  apiClient,
  broadcastAuthEvent,
  bumpAuthEpoch,
  clearAuthEpoch,
  clearLegacyTokenStorage,
  getAuthTabId,
  type AuthSyncMessage,
} from '../../lib/api';
import type { UserResponse } from '../../types/api';

interface AuthContextValue {
  user: UserResponse | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, fullName: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useContext(QueryClientContext);
  const [user, setUser] = useState<UserResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);

  const clearLocalAuthState = useCallback(
    (clearStorageEpoch = true) => {
      clearLegacyTokenStorage();
      if (clearStorageEpoch) {
        clearAuthEpoch();
      }
      queryClient?.clear();
      setUser(null);
    },
    [queryClient],
  );

  const hydrateSession = useCallback(async () => {
    clearLegacyTokenStorage();
    try {
      const currentUser = await apiClient.getMe();
      if (!currentUser || typeof currentUser.id !== 'string' || !currentUser.email) {
        clearLocalAuthState();
        return;
      }
      setUser(currentUser);
    } catch {
      clearLocalAuthState();
    } finally {
      setIsLoading(false);
    }
  }, [clearLocalAuthState]);

  useEffect(() => {
    void hydrateSession();
  }, [hydrateSession]);

  useEffect(() => {
    const currentTabId = getAuthTabId();
    let channel: BroadcastChannel | null = null;

    if (typeof BroadcastChannel !== 'undefined') {
      try {
        channel = new BroadcastChannel(AUTH_BROADCAST_CHANNEL_NAME);
        channel.onmessage = (event: MessageEvent<AuthSyncMessage>) => {
          const message = event.data;
          if (!message || message.sourceTabId === currentTabId) {
            return;
          }
          if (message.type === 'LOGOUT') {
            clearLocalAuthState(false);
            return;
          }
          if (message.type === 'LOGIN') {
            void hydrateSession();
          }
        };
      } catch {
        channel = null;
      }
    }

    const handleStorage = (event: StorageEvent) => {
      if (event.key !== null && event.key !== AUTH_SESSION_EPOCH_KEY) {
        return;
      }
      if (!event.newValue) {
        clearLocalAuthState(false);
        return;
      }
      if (!event.oldValue && event.newValue) {
        void hydrateSession();
      }
    };

    window.addEventListener('storage', handleStorage);
    return () => {
      window.removeEventListener('storage', handleStorage);
      channel?.close();
    };
  }, [clearLocalAuthState, hydrateSession]);

  const login = useCallback(async (email: string, password: string) => {
    clearLegacyTokenStorage();
    const session = await apiClient.login({ email, password });
    const epoch = bumpAuthEpoch();
    setUser(session.user);
    broadcastAuthEvent({ type: 'LOGIN', epoch });
  }, []);

  const register = useCallback(
    async (email: string, password: string, fullName: string) => {
      await apiClient.register({ email, password, full_name: fullName });
      await login(email, password);
    },
    [login],
  );

  const logout = useCallback(() => {
    const requestLogout = apiClient.logout();
    clearLocalAuthState();
    broadcastAuthEvent({ type: 'LOGOUT' });
    void requestLogout.catch(() => {
      // Local session state is already cleared; ignore network errors during revocation.
    });
  }, [clearLocalAuthState]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isLoading,
      isAuthenticated: Boolean(user),
      login,
      register,
      logout,
    }),
    [user, isLoading, login, register, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside an AuthProvider');
  }
  return ctx;
}
