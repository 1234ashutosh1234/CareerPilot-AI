import { useQuery } from '@tanstack/react-query';
import { LogOut, Menu } from 'lucide-react';
import { useState } from 'react';
import { Outlet } from 'react-router-dom';
import { useAuth } from '../../features/auth/AuthContext';
import { apiClient } from '../../lib/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Sidebar } from './Sidebar';

export function AppLayout() {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const { user, logout, isLoggingOut, logoutError, clearLogoutError } = useAuth();

  const healthQuery = useQuery({
    queryKey: ['health'],
    queryFn: apiClient.getHealth,
    refetchInterval: 30_000,
  });

  const apiHealthy = healthQuery.data?.status === 'ok';

  return (
    <div className="flex min-h-screen bg-slate-950 text-slate-100">
      <Sidebar open={sidebarOpen} onClose={() => setSidebarOpen(false)} />

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-16 items-center justify-between border-b border-slate-800 bg-slate-950/90 px-4 backdrop-blur sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              className="rounded-lg p-2 text-slate-300 hover:bg-slate-800 hover:text-white lg:hidden"
              aria-label="Open navigation menu"
            >
              <Menu className="h-5 w-5" />
            </button>

            <Badge tone={healthQuery.isError ? 'danger' : apiHealthy ? 'success' : 'warning'}>
              <span
                className={`h-2 w-2 rounded-full ${
                  healthQuery.isError
                    ? 'bg-rose-400'
                    : apiHealthy
                      ? 'bg-emerald-400'
                      : 'bg-amber-400'
                }`}
              />
              {healthQuery.isLoading
                ? 'Checking API...'
                : healthQuery.isError
                  ? 'API Offline'
                  : apiHealthy
                    ? 'API + DB Connected'
                    : 'API Degraded'}
            </Badge>
          </div>

          <div className="flex items-center gap-3">
            {user && (
              <div className="hidden text-right sm:block">
                <p className="text-sm font-medium text-slate-100">{user.full_name}</p>
                <p className="text-xs text-slate-400">{user.email}</p>
              </div>
            )}
            <Button
              variant="ghost"
              onClick={() => void logout()}
              isLoading={isLoggingOut}
              title="Sign out"
            >
              <LogOut className="h-4 w-4" />
              <span className="hidden sm:inline">Sign out</span>
            </Button>
          </div>
        </header>

        {logoutError && (
          <div
            role="alert"
            className="mx-4 mt-4 flex items-center justify-between gap-3 rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-sm text-rose-300 sm:mx-6"
          >
            <span>{logoutError}</span>
            <button
              type="button"
              onClick={clearLogoutError}
              className="text-xs font-medium text-rose-200 underline hover:text-white"
            >
              Dismiss
            </button>
          </div>
        )}

        <main className="flex-1 p-4 sm:p-6 lg:p-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
