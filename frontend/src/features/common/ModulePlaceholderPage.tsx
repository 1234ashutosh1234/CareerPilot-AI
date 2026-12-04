import { Layers } from 'lucide-react';
import { Badge } from '../../components/ui/Badge';
import { Card } from '../../components/ui/Card';

interface ModulePlaceholderPageProps {
  title: string;
  phase: string;
  description: string;
}

export function ModulePlaceholderPage({
  title,
  phase,
  description,
}: ModulePlaceholderPageProps) {
  return (
    <div className="mx-auto max-w-4xl">
      <Card
        title={title}
        subtitle={`Scheduled for ${phase}`}
        action={<Badge tone="accent">{phase}</Badge>}
      >
        <div className="flex flex-col items-center py-10 text-center">
          <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-xl bg-slate-800 text-indigo-400">
            <Layers className="h-6 w-6" />
          </div>
          <p className="max-w-lg text-sm leading-relaxed text-slate-300">{description}</p>
        </div>
      </Card>
    </div>
  );
}
