import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

import { AuthContext, type AuthContextValue } from '@/context/useAuth';
import {
  authApi,
  getStoredTokens,
  notificationsApi,
  registerSessionExpiredHandler,
  setStoredTokens,
  subscriptionsApi,
} from '@/lib/api';
import { hasRoleAtLeast } from '@/lib/format';
import type { User } from '@/types/api';

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [authLoading, setAuthLoading] = useState<boolean>(() => Boolean(getStoredTokens()));
  const [unreadCount, setUnreadCount] = useState<number>(0);
  const [subscribedDistrictIds, setSubscribedDistrictIds] = useState<number[]>([]);

  const clearSessionState = useCallback(() => {
    setStoredTokens(null);
    setUser(null);
    setUnreadCount(0);
    setSubscribedDistrictIds([]);
  }, []);

  const refreshUnreadCount = useCallback(async () => {
    if (!getStoredTokens()) {
      setUnreadCount(0);
      return;
    }
    try {
      const res = await notificationsApi.unreadCount();
      setUnreadCount(res.unread_count);
    } catch {
      // Non-fatal badge failure
    }
  }, []);

  const refreshSubscriptions = useCallback(async () => {
    if (!getStoredTokens()) {
      setSubscribedDistrictIds([]);
      return;
    }
    try {
      const res = await subscriptionsApi.list();
      setSubscribedDistrictIds(res.items.map((item) => item.district_id));
    } catch {
      // Non-fatal sidebar state failure
    }
  }, []);

  const refreshUser = useCallback(async () => {
    const tokens = getStoredTokens();
    if (!tokens) {
      clearSessionState();
      setAuthLoading(false);
      return;
    }
    try {
      const me = await authApi.me();
      setUser(me);
      await Promise.all([refreshUnreadCount(), refreshSubscriptions()]);
    } catch {
      clearSessionState();
    } finally {
      setAuthLoading(false);
    }
  }, [clearSessionState, refreshSubscriptions, refreshUnreadCount]);

  useEffect(() => {
    registerSessionExpiredHandler(clearSessionState);
    void refreshUser();
    return () => registerSessionExpiredHandler(null);
  }, [clearSessionState, refreshUser]);

  const login = useCallback(
    async (email: string, password: string): Promise<User> => {
      const data = await authApi.login(email, password);
      setStoredTokens({
        access_token: data.access_token,
        refresh_token: data.refresh_token,
      });
      setUser(data.user);
      void Promise.all([refreshUnreadCount(), refreshSubscriptions()]);
      return data.user;
    },
    [refreshSubscriptions, refreshUnreadCount]
  );

  const register = useCallback(
    async (payload: {
      full_name: string;
      email: string;
      password: string;
      preferred_district_id?: number | null;
      bio?: string | null;
    }): Promise<User> => {
      const data = await authApi.register(payload);
      setStoredTokens({
        access_token: data.access_token,
        refresh_token: data.refresh_token,
      });
      setUser(data.user);
      void Promise.all([refreshUnreadCount(), refreshSubscriptions()]);
      return data.user;
    },
    [refreshSubscriptions, refreshUnreadCount]
  );

  const logout = useCallback(async () => {
    const tokens = getStoredTokens();
    try {
      if (tokens?.refresh_token) {
        await authApi.logout(tokens.refresh_token);
      }
    } catch {
      // Clear client session even if server token was already expired/revoked
    } finally {
      clearSessionState();
    }
  }, [clearSessionState]);

  const toggleDistrictSubscription = useCallback(
    async (districtId: number): Promise<boolean> => {
      const currentlySubscribed = subscribedDistrictIds.includes(districtId);
      const res = currentlySubscribed
        ? await subscriptionsApi.unsubscribe(districtId)
        : await subscriptionsApi.subscribe(districtId);
      setSubscribedDistrictIds((prev) =>
        res.is_subscribed
          ? Array.from(new Set([...prev, districtId]))
          : prev.filter((id) => id !== districtId)
      );
      return res.is_subscribed;
    },
    [subscribedDistrictIds]
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      authLoading,
      unreadCount,
      subscribedDistrictIds,
      isVolunteerPlus: hasRoleAtLeast(user?.role, ['volunteer', 'editor', 'admin', 'super_admin']),
      isEditorPlus: hasRoleAtLeast(user?.role, ['editor', 'admin', 'super_admin']),
      isAdminPlus: hasRoleAtLeast(user?.role, ['admin', 'super_admin']),
      isSuperAdmin: hasRoleAtLeast(user?.role, ['super_admin']),
      login,
      register,
      logout,
      refreshUser,
      refreshUnreadCount,
      setUnreadCount,
      refreshSubscriptions,
      toggleDistrictSubscription,
    }),
    [
      user,
      authLoading,
      unreadCount,
      subscribedDistrictIds,
      login,
      register,
      logout,
      refreshUser,
      refreshUnreadCount,
      refreshSubscriptions,
      toggleDistrictSubscription,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
