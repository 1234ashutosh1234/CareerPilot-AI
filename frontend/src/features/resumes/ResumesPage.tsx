import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileText,
  Search,
  Trash2,
  UploadCloud,
} from 'lucide-react';
import { useRef, useState, type DragEvent } from 'react';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { ApiError, apiClient, uploadResumeWithProgress } from '../../lib/api';
import { ProfileEditor } from '../profile/ProfileEditor';

type UploadPhase = 'idle' | 'uploading' | 'processing' | 'completed' | 'error';

export function ResumesPage() {
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [dragActive, setDragActive] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadPhase, setUploadPhase] = useState<UploadPhase>('idle');
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [selectedResumeId, setSelectedResumeId] = useState<string | null>(null);
  const [replaceTargetId, setReplaceTargetId] = useState<string | null>(null);
  const [ragQuery, setRagQuery] = useState('');

  const resumesQuery = useQuery({
    queryKey: ['resumes'],
    queryFn: apiClient.listResumes,
  });

  const activeResumeId =
    selectedResumeId ?? resumesQuery.data?.find((r) => r.is_current)?.id ?? resumesQuery.data?.[0]?.id;

  const detailQuery = useQuery({
    queryKey: ['resume-detail', activeResumeId],
    queryFn: () => apiClient.getResume(activeResumeId!),
    enabled: Boolean(activeResumeId),
  });

  const profileQuery = useQuery({
    queryKey: ['profile'],
    queryFn: apiClient.getProfile,
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => apiClient.deleteResume(id),
    onSuccess: (_res, deletedId) => {
      if (selectedResumeId === deletedId) {
        setSelectedResumeId(null);
      }
      void queryClient.invalidateQueries({ queryKey: ['resumes'] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard-summary'] });
    },
  });

  const searchMutation = useMutation({
    mutationFn: (query: string) =>
      apiClient.searchResumes({ query, top_k: 5, resume_id: activeResumeId ?? undefined }),
  });

  async function processFile(file: File) {
    setUploadPhase('uploading');
    setUploadProgress(0);
    setUploadMessage(`Uploading ${file.name}...`);

    try {
      const detail = await uploadResumeWithProgress(file, {
        replaceResumeId: replaceTargetId ?? undefined,
        onProgress: (pct) => {
          setUploadProgress(pct);
          if (pct >= 100) {
            setUploadPhase('processing');
            setUploadMessage('Extracting structured profile and indexing pgvector chunks...');
          }
        },
      });
      setUploadPhase('completed');
      setUploadProgress(100);
      setUploadMessage(
        `Processed v${detail.version_number} (${detail.chunks.length} RAG chunks indexed).`,
      );
      setSelectedResumeId(detail.id);
      setReplaceTargetId(null);
      void queryClient.invalidateQueries({ queryKey: ['resumes'] });
      void queryClient.invalidateQueries({ queryKey: ['profile'] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard-summary'] });
      queryClient.setQueryData(['resume-detail', detail.id], detail);
    } catch (err) {
      setUploadPhase('error');
      setUploadProgress(0);
      setUploadMessage(
        err instanceof ApiError ? err.message : 'Failed to upload or parse resume',
      );
    }
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragActive(false);
    const file = e.dataTransfer.files?.[0];
    if (file) {
      void processFile(file);
    }
  }

  async function handleDownload(id: string, filename: string) {
    const blob = await apiClient.downloadResumeBlob(id);
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">
            Resume Intelligence &amp; Vault
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Upload PDF or DOCX resumes to extract verified career evidence, track versions, and
            index semantic RAG chunks.
          </p>
        </div>
        {replaceTargetId && (
          <Badge tone="warning">
            Uploading replacement for selected version
            <button
              type="button"
              className="ml-1 underline"
              onClick={() => setReplaceTargetId(null)}
            >
              Cancel
            </button>
          </Badge>
        )}
      </div>

      {/* Drag & Drop Upload Zone */}
      <Card>
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={handleDrop}
          className={`flex flex-col items-center justify-center rounded-xl border-2 border-dashed p-8 text-center transition-colors ${
            dragActive
              ? 'border-indigo-400 bg-indigo-500/10'
              : 'border-slate-700 bg-slate-950/60 hover:border-slate-600'
          }`}
        >
          <UploadCloud className="mb-3 h-10 w-10 text-indigo-400" />
          <p className="text-sm font-medium text-slate-100">
            Drag and drop your resume here, or browse from disk
          </p>
          <p className="mt-1 text-xs text-slate-400">
            Supports text-based PDF and DOCX up to 10 MB. Stored privately per user.
          </p>

          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) {
                void processFile(file);
              }
              e.target.value = '';
            }}
          />

          <Button
            type="button"
            variant="secondary"
            className="mt-4"
            onClick={() => fileInputRef.current?.click()}
            isLoading={uploadPhase === 'uploading' || uploadPhase === 'processing'}
          >
            Select PDF or DOCX
          </Button>
        </div>

        {uploadPhase !== 'idle' && (
          <div className="mt-4 space-y-2">
            {(uploadPhase === 'uploading' || uploadPhase === 'processing') && (
              <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                <div
                  className="h-full bg-indigo-500 transition-all duration-200"
                  style={{ width: `${uploadProgress}%` }}
                />
              </div>
            )}

            <div
              className={`flex items-start gap-2.5 rounded-lg border px-3.5 py-2.5 text-sm ${
                uploadPhase === 'error'
                  ? 'border-rose-500/40 bg-rose-500/10 text-rose-300'
                  : uploadPhase === 'completed'
                    ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                    : 'border-indigo-500/40 bg-indigo-500/10 text-indigo-200'
              }`}
            >
              {uploadPhase === 'error' ? (
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              ) : (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              )}
              <span>{uploadMessage}</span>
            </div>
          </div>
        )}
      </Card>

      {/* Version History + Extracted Preview */}
      <div className="grid gap-6 lg:grid-cols-3">
        <Card
          title="Version History"
          subtitle="Switch versions, download privately, or upload replacements"
        >
          <div className="space-y-2.5">
            {resumesQuery.data && resumesQuery.data.length > 0 ? (
              resumesQuery.data.map((item) => {
                const selected = item.id === activeResumeId;
                return (
                  <div
                    key={item.id}
                    className={`rounded-lg border p-3 transition-colors ${
                      selected
                        ? 'border-indigo-500/60 bg-indigo-500/10'
                        : 'border-slate-800 bg-slate-950/60'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => setSelectedResumeId(item.id)}
                        className="text-left"
                      >
                        <p className="flex items-center gap-2 text-sm font-medium text-white">
                          <FileText className="h-4 w-4 text-indigo-400" />
                          {item.original_filename}
                        </p>
                        <p className="mt-1 text-xs text-slate-400">
                          v{item.version_number} · {Math.max(1, Math.round(item.file_size_bytes / 1024))} KB
                        </p>
                      </button>

                      <Badge tone={item.is_current ? 'success' : 'neutral'}>
                        {item.is_current ? 'Current' : `v${item.version_number}`}
                      </Badge>
                    </div>

                    <div className="mt-3 flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setReplaceTargetId(item.id);
                          fileInputRef.current?.click();
                        }}
                        className="text-xs text-indigo-300 hover:underline"
                      >
                        Replace
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDownload(item.id, item.original_filename)}
                        className="inline-flex items-center gap-1 text-xs text-slate-300 hover:text-white"
                      >
                        <Download className="h-3 w-3" />
                        Download
                      </button>
                      <button
                        type="button"
                        onClick={() => deleteMutation.mutate(item.id)}
                        className="inline-flex items-center gap-1 text-xs text-rose-400 hover:text-rose-300"
                      >
                        <Trash2 className="h-3 w-3" />
                        Delete
                      </button>
                    </div>
                  </div>
                );
              })
            ) : (
              <p className="text-sm text-slate-400">No resumes uploaded yet.</p>
            )}
          </div>
        </Card>

        <Card
          title="Extracted Preview & RAG Citations"
          subtitle={
            detailQuery.data
              ? `Version ${detailQuery.data.version_number} · Provider: ${
                  detailQuery.data.parsed_data?.extraction_provider ?? 'heuristic'
                }`
              : 'Select or upload a resume to inspect extracted fields'
          }
          className="lg:col-span-2"
        >
          {detailQuery.data?.parsed_data ? (
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-3">
                <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                  <p className="text-xs text-slate-400">Candidate Name</p>
                  <p className="mt-1 text-sm font-semibold text-white">
                    {detailQuery.data.parsed_data.candidate_name ?? 'Not detected'}
                  </p>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                  <p className="text-xs text-slate-400">Graduation Year</p>
                  <p className="mt-1 text-sm font-semibold text-white">
                    {detailQuery.data.parsed_data.graduation_year ?? '—'}
                  </p>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                  <p className="text-xs text-slate-400">CGPA</p>
                  <p className="mt-1 text-sm font-semibold text-white">
                    {detailQuery.data.parsed_data.cgpa ?? '—'}
                  </p>
                </div>
              </div>

              {(detailQuery.data.parsed_data.leadership?.length ?? 0) > 0 && (
                <div>
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
                      Leadership &amp; Positions of Responsibility (
                      {detailQuery.data.parsed_data.leadership?.length ?? 0})
                    </p>
                    <span className="text-[11px] text-slate-500">
                      Stored in Resume v{detailQuery.data.version_number} parsed_data (read-only)
                    </span>
                  </div>
                  <div className="space-y-2">
                    {detailQuery.data.parsed_data.leadership?.map((item, idx) => (
                      <div
                        key={`${item.role}-${item.organization ?? 'org'}-${item.dates ?? idx}`}
                        className="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-semibold text-white">{item.role}</span>
                          {item.dates && <span className="text-slate-400">{item.dates}</span>}
                        </div>
                        {item.organization && (
                          <p className="mt-0.5 text-slate-300">{item.organization}</p>
                        )}
                        {item.description && (
                          <p className="mt-1 text-slate-400">{item.description}</p>
                        )}
                        {item.bullets.length > 0 && (
                          <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-slate-300">
                            {item.bullets.map((bullet, bIdx) => (
                              <li key={`${item.role}-${bullet.slice(0, 32)}-${bIdx}`}>{bullet}</li>
                            ))}
                          </ul>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <p className="mb-2 text-xs font-medium uppercase tracking-wider text-slate-400">
                  Indexed RAG Chunks ({detailQuery.data.chunks.length})
                </p>
                <div className="max-h-48 space-y-2 overflow-y-auto pr-1">
                  {detailQuery.data.chunks.map((chunk) => (
                    <div
                      key={chunk.id}
                      className="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-xs"
                    >
                      <div className="mb-1 flex items-center justify-between">
                        <Badge tone="accent">{chunk.section_name}</Badge>
                        <span className="text-slate-500">
                          v{chunk.resume_version} · chunk #{chunk.chunk_index}
                        </span>
                      </div>
                      <p className="line-clamp-3 whitespace-pre-wrap text-slate-300">
                        {chunk.content}
                      </p>
                    </div>
                  ))}
                </div>
              </div>

              <div className="border-t border-slate-800 pt-3">
                <p className="mb-2 text-xs font-medium text-slate-300">
                  Test Semantic Retrieval (pgvector / Sentence Transformers)
                </p>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={ragQuery}
                    onChange={(e) => setRagQuery(e.target.value)}
                    placeholder="e.g. FastAPI RAG pgvector internship"
                    className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-slate-100 focus:border-indigo-400 focus:outline-none"
                  />
                  <Button
                    type="button"
                    variant="secondary"
                    isLoading={searchMutation.isPending}
                    onClick={() => {
                      if (ragQuery.trim().length >= 2) {
                        searchMutation.mutate(ragQuery.trim());
                      }
                    }}
                  >
                    <Search className="h-4 w-4" />
                    Search
                  </Button>
                </div>

                {searchMutation.data && (
                  <div className="mt-3 space-y-2">
                    {searchMutation.data.results.map((hit) => (
                      <div
                        key={hit.chunk_id}
                        className="rounded-lg border border-indigo-500/30 bg-indigo-500/5 p-2.5 text-xs"
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-medium text-indigo-300">
                            Section: {hit.section_name} (v{hit.resume_version})
                          </span>
                          <span className="font-mono text-slate-400">
                            score: {hit.similarity_score}
                          </span>
                        </div>
                        <p className="mt-1 whitespace-pre-wrap text-slate-300">{hit.content}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ) : (
            <p className="text-sm text-slate-400">
              Upload a resume above to inspect extracted JSON fields and indexed vector chunks.
            </p>
          )}
        </Card>
      </div>

      {/* Editable Candidate Profile Synced from Resume */}
      {profileQuery.data && (
        <ProfileEditor
          profile={profileQuery.data}
          leadership={detailQuery.data?.parsed_data?.leadership}
          leadershipSourceFilename={detailQuery.data?.original_filename}
          leadershipSourceVersion={detailQuery.data?.version_number}
        />
      )}
    </div>
  );
}
