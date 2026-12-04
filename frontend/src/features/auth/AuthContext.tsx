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
  AUTH_ACCESS_TOKEN_KEY,
  AUTH_BROADCAST_CHANNEL_NAME,
  AUTH_REFRESH_TOKEN_KEY,
  apiClient,
  broadcastAuthEvent,
  getAuthTabId,
  tokenStorage,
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

  const clearLocalAuthState = useCallback(() => {
    tokenStorage.clear();
    queryClient?.clear();
    setUser(null);
  }, [queryClient]);

  const hydrateSession = useCallback(async () => {
    const token = tokenStorage.getAccessToken();
    const refreshToken = tokenStorage.getRefreshToken();
    if (!token && !refreshToken) {
      setUser(null);
      setIsLoading(false);
      return;
    }
    try {
      const currentUser = await apiClient.getMe();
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
            clearLocalAuthState();
            return;
          }
          if (message.type === 'TOKEN_REFRESHED' || message.type === 'LOGIN') {
            tokenStorage.setTokens(message.tokens);
            if (message.type === 'LOGIN') {
              void hydrateSession();
            }
          }
        };
      } catch {
        channel = null;
      }
    }

    const handleStorage = (event: StorageEvent) => {
      if (
        event.key !== null &&
        event.key !== AUTH_ACCESS_TOKEN_KEY &&
        event.key !== AUTH_REFRESH_TOKEN_KEY
      ) {
        return;
      }
      const hasAnyToken =
        Boolean(tokenStorage.getAccessToken()) || Boolean(tokenStorage.getRefreshToken());
      if (!hasAnyToken) {
        queryClient?.clear();
        setUser(null);
        return;
      }
      if (event.newValue && !event.oldValue) {
        void hydrateSession();
      }
    };

    window.addEventListener('storage', handleStorage);
    return () => {
      window.removeEventListener('storage', handleStorage);
      channel?.close();
    };
  }, [clearLocalAuthState, hydrateSession, queryClient]);

  const login = useCallback(async (email: string, password: string) => {
    const tokens = await apiClient.login({ email, password });
    tokenStorage.setTokens(tokens);
    const currentUser = await apiClient.getMe();
    setUser(currentUser);
    broadcastAuthEvent({ type: 'LOGIN', tokens });
  }, []);

  const register = useCallback(
    async (email: string, password: string, fullName: string) => {
      await apiClient.register({ email, password, full_name: fullName });
      await login(email, password);
    },
    [login],
  );

  const logout = useCallback(() => {
    const refreshToken = tokenStorage.getRefreshToken();
    const accessToken = tokenStorage.getAccessToken();
    clearLocalAuthState();
    broadcastAuthEvent({ type: 'LOGOUT' });
    if (refreshToken || accessToken) {
      void apiClient.logout(refreshToken, accessToken).catch(() => {
        // Local session is already cleared; ignore network errors during server revocation.
      });
    }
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
