import { useQuery } from '@tanstack/react-query';
import { Card } from '../../components/ui/Card';
import { apiClient } from '../../lib/api';
import { ProfileEditor } from './ProfileEditor';

export function ProfilePage() {
  const profileQuery = useQuery({
    queryKey: ['profile'],
    queryFn: apiClient.getProfile,
  });

  const resumesQuery = useQuery({
    queryKey: ['resumes'],
    queryFn: apiClient.listResumes,
    retry: false,
  });

  const currentResume =
    resumesQuery.data?.find((r) => r.is_current) ?? resumesQuery.data?.[0] ?? null;

  const resumeDetailQuery = useQuery({
    queryKey: ['resume-detail', currentResume?.id],
    queryFn: () => apiClient.getResume(currentResume!.id),
    enabled: Boolean(currentResume?.id),
    retry: false,
  });

  if (profileQuery.isLoading) {
    return (
      <div className="mx-auto max-w-5xl">
        <Card title="Candidate Profile">
          <p className="text-sm text-slate-400">Loading candidate profile...</p>
        </Card>
      </div>
    );
  }

  if (profileQuery.isError || !profileQuery.data) {
    return (
      <div className="mx-auto max-w-5xl">
        <Card title="Candidate Profile">
          <p className="text-sm text-rose-400">Unable to load candidate profile.</p>
        </Card>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-5xl">
      <ProfileEditor
        profile={profileQuery.data}
        leadership={resumeDetailQuery.data?.parsed_data?.leadership}
        leadershipSourceFilename={currentResume?.original_filename}
        leadershipSourceVersion={currentResume?.version_number}
      />
    </div>
  );
}
