import { createContext, useContext } from 'react';

import type { User } from '@/types/api';

export interface AuthContextValue {
  user: User | null;
  authLoading: boolean;
  unreadCount: number;
  subscribedDistrictIds: number[];
  isVolunteerPlus: boolean;
  isEditorPlus: boolean;
  isAdminPlus: boolean;
  isSuperAdmin: boolean;
  login: (email: string, password: string) => Promise<User>;
  register: (payload: {
    full_name: string;
    email: string;
    password: string;
    preferred_district_id?: number | null;
    bio?: string | null;
  }) => Promise<User>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
  refreshUnreadCount: () => Promise<void>;
  setUnreadCount: (count: number) => void;
  refreshSubscriptions: () => Promise<void>;
  toggleDistrictSubscription: (districtId: number) => Promise<boolean>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}
