import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  Compass,
  FileText,
  Kanban,
  MailCheck,
  ShieldCheck,
} from 'lucide-react';
import { Badge } from '../../components/ui/Badge';
import { Card } from '../../components/ui/Card';
import { apiClient } from '../../lib/api';

export function DashboardPage() {
  const summaryQuery = useQuery({
    queryKey: ['dashboard-summary'],
    queryFn: apiClient.getDashboardSummary,
  });

  const healthQuery = useQuery({
    queryKey: ['health'],
    queryFn: apiClient.getHealth,
  });

  const summary = summaryQuery.data;

  const stats = [
    {
      label: 'Uploaded Resumes',
      value: summary?.resumes_count ?? 0,
      icon: FileText,
      phase: 'Phase 2',
    },
    {
      label: 'Job Matches',
      value: summary?.job_matches_count ?? 0,
      icon: Compass,
      phase: 'Phase 3',
    },
    {
      label: 'Tracked Applications',
      value: summary?.applications_count ?? 0,
      icon: Kanban,
      phase: 'Phase 5',
    },
    {
      label: 'Pending Outreach Approvals',
      value: summary?.pending_drafts_count ?? 0,
      icon: MailCheck,
      phase: 'Phase 5',
    },
  ];

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">
            Welcome{summary?.user.full_name ? `, ${summary.user.full_name}` : ''}
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Phase 1 foundation is active. Backend API, PostgreSQL schema, and JWT auth are live.
          </p>
        </div>

        <Badge tone={summary?.profile_completed ? 'success' : 'accent'}>
          <ShieldCheck className="h-3.5 w-3.5" />
          {summary?.profile_completed ? 'Profile Verified' : 'Foundation Ready'}
        </Badge>
      </div>

      {summaryQuery.isError && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
          Failed to load dashboard metrics from the backend API.
        </div>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {stats.map((stat) => {
          const Icon = stat.icon;
          return (
            <Card key={stat.label}>
              <div className="flex items-start justify-between">
                <div>
                  <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
                    {stat.label}
                  </p>
                  <p className="mt-2 text-3xl font-bold text-white">
                    {summaryQuery.isLoading ? '—' : stat.value}
                  </p>
                </div>
                <div className="rounded-lg bg-indigo-500/15 p-2.5 text-indigo-400">
                  <Icon className="h-5 w-5" />
                </div>
              </div>
              <p className="mt-3 text-xs text-slate-500">Interactive module unlocks in {stat.phase}</p>
            </Card>
          );
        })}
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card
          title="System Health & Connectivity"
          subtitle="Live status from FastAPI /api/v1/health"
        >
          <dl className="space-y-3 text-sm">
            <div className="flex items-center justify-between border-b border-slate-800 pb-2">
              <dt className="text-slate-400">Service</dt>
              <dd className="font-medium text-slate-100">
                {healthQuery.data?.service ?? 'CareerPilot AI'}
              </dd>
            </div>
            <div className="flex items-center justify-between border-b border-slate-800 pb-2">
              <dt className="text-slate-400">Environment</dt>
              <dd className="font-mono text-xs text-slate-200">
                {healthQuery.data?.environment ?? '—'}
              </dd>
            </div>
            <div className="flex items-center justify-between">
              <dt className="text-slate-400">PostgreSQL Database</dt>
              <dd>
                <Badge
                  tone={healthQuery.data?.database === 'connected' ? 'success' : 'danger'}
                >
                  {healthQuery.data?.database ?? 'checking'}
                </Badge>
              </dd>
            </div>
          </dl>
        </Card>

        <Card
          title="Recent Account Activity"
          subtitle="Persisted audit events from PostgreSQL"
        >
          {summary?.recent_activity && summary.recent_activity.length > 0 ? (
            <ul className="space-y-3">
              {summary.recent_activity.map((event) => (
                <li
                  key={event.id}
                  className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-sm"
                >
                  <span className="flex items-center gap-2.5 font-medium text-slate-200">
                    <Activity className="h-4 w-4 text-indigo-400" />
                    {event.action}
                  </span>
                  <span className="text-xs text-slate-400">
                    {new Date(event.created_at).toLocaleString()}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-slate-400">No recorded events yet.</p>
          )}
        </Card>
      </div>
    </div>
  );
}
