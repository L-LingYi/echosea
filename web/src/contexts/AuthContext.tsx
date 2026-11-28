import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { apiFetch, registerUnauthorizedHandler } from '@/lib/api';

export interface AdminSession {
  username: string;
  totp_enabled: boolean;
  last_login_at: string | null;
}

interface AuthContextValue {
  user: AdminSession | null;
  checking: boolean;
  refreshUser: () => Promise<AdminSession | null>;
  logout: () => Promise<void>;
  setUser: React.Dispatch<React.SetStateAction<AdminSession | null>>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AdminSession | null>(null);
  const [checking, setChecking] = useState(true);

  const refreshUser = useCallback(async () => {
    try {
      const me = await apiFetch<AdminSession>('/api/auth/me');
      setUser(me);
      return me;
    } catch {
      setUser(null);
      return null;
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    registerUnauthorizedHandler(() => {
      setUser(null);
    });
    refreshUser();
  }, [refreshUser]);

  const logout = useCallback(async () => {
    await apiFetch('/api/auth/logout', { method: 'POST' }).catch(() => {});
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider value={{ user, checking, refreshUser, logout, setUser }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
