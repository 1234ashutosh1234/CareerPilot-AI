import { useQuery } from '@tanstack/react-query';
import { Card } from '../../components/ui/Card';
import { apiClient } from '../../lib/api';
import { ProfileEditor } from './ProfileEditor';

export function ProfilePage() {
  const profileQuery = useQuery({
    queryKey: ['profile'],
    queryFn: apiClient.getProfile,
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
      <ProfileEditor profile={profileQuery.data} />
    </div>
  );
}
