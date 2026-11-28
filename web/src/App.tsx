import React from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import { useAuth } from '@/contexts/AuthContext';
import { AppShell } from '@/components/layout/AppShell';
import { LoginPage } from '@/pages/LoginPage';
import { OverviewPage } from '@/pages/monitor/OverviewPage';
import { TracesPage } from '@/pages/monitor/TracesPage';
import { AlertsPage } from '@/pages/monitor/AlertsPage';
import { SeaPage } from '@/pages/memory/SeaPage';
import { EpisodesPage } from '@/pages/memory/EpisodesPage';
import { StickersPage } from '@/pages/memory/StickersPage';
import { PersonaPage } from '@/pages/memory/PersonaPage';
import { ModelsPage } from '@/pages/config/ModelsPage';
import { RuntimePage } from '@/pages/config/RuntimePage';
import { PerceptionPage } from '@/pages/config/PerceptionPage';
import { AlertChannelsPage } from '@/pages/config/AlertChannelsPage';
import { UpdatesPage } from '@/pages/system/UpdatesPage';
import { BackupsPage } from '@/pages/system/BackupsPage';
import { PluginsPage } from '@/pages/system/PluginsPage';
import { SecurityPage } from '@/pages/system/SecurityPage';

function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { user, checking } = useAuth();
  if (checking) {
    return (
      <div className="flex min-h-screen items-center justify-center text-xs text-[var(--text-muted)]">
        正在验证管理员会话...
      </div>
    );
  }
  if (!user) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

export function App() {
  const { user } = useAuth();
  return (
    <Routes>
      <Route
        path="/login"
        element={user ? <Navigate to="/monitor/overview" replace /> : <LoginPage />}
      />
      <Route
        element={
          <ProtectedRoute>
            <AppShell />
          </ProtectedRoute>
        }
      >
        <Route path="/" element={<Navigate to="/monitor/overview" replace />} />
        <Route path="/monitor" element={<Navigate to="/monitor/overview" replace />} />
        <Route path="/monitor/overview" element={<OverviewPage />} />
        <Route path="/monitor/traces" element={<TracesPage />} />
        <Route path="/monitor/alerts" element={<AlertsPage />} />

        <Route path="/memory" element={<Navigate to="/memory/sea" replace />} />
        <Route path="/memory/sea" element={<SeaPage />} />
        <Route path="/memory/episodes" element={<EpisodesPage />} />
        <Route path="/memory/stickers" element={<StickersPage />} />
        <Route path="/memory/persona" element={<PersonaPage />} />

        <Route path="/config" element={<Navigate to="/config/models" replace />} />
        <Route path="/config/models" element={<ModelsPage />} />
        <Route path="/config/runtime" element={<RuntimePage />} />
        <Route path="/config/perception" element={<PerceptionPage />} />
        <Route path="/config/alert-channels" element={<AlertChannelsPage />} />

        <Route path="/system" element={<Navigate to="/system/updates" replace />} />
        <Route path="/system/updates" element={<UpdatesPage />} />
        <Route path="/system/backups" element={<BackupsPage />} />
        <Route path="/system/plugins" element={<PluginsPage />} />
        <Route path="/system/security" element={<SecurityPage />} />

        <Route path="*" element={<Navigate to="/monitor/overview" replace />} />
      </Route>
    </Routes>
  );
}
