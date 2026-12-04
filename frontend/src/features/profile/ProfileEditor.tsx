import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Plus, Save, Trash2 } from 'lucide-react';
import { useEffect, useState, type FormEvent } from 'react';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { Input } from '../../components/ui/Input';
import { ApiError, apiClient } from '../../lib/api';
import type {
  CandidateProfile,
  CandidateProfileUpdate,
  EducationItem,
  ExperienceItem,
  ProjectItem,
} from '../../types/api';

interface ProfileEditorProps {
  profile: CandidateProfile;
}

function splitCommaList(value: string): string[] {
  return value
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
}

export function ProfileEditor({ profile }: ProfileEditorProps) {
  const queryClient = useQueryClient();

  const [fullName, setFullName] = useState(profile.full_name ?? '');
  const [email, setEmail] = useState(profile.contact_details?.email ?? '');
  const [phone, setPhone] = useState(profile.contact_details?.phone ?? '');
  const [location, setLocation] = useState(
    profile.location ?? profile.contact_details?.location ?? '',
  );
  const [linkedin, setLinkedin] = useState(profile.contact_details?.linkedin ?? '');
  const [github, setGithub] = useState(profile.contact_details?.github ?? '');
  const [graduationYear, setGraduationYear] = useState(
    profile.graduation_year ? String(profile.graduation_year) : '',
  );
  const [cgpa, setCgpa] = useState(profile.cgpa ?? '');
  const [summary, setSummary] = useState(profile.summary ?? '');

  const [languagesText, setLanguagesText] = useState(profile.programming_languages.join(', '));
  const [frameworksText, setFrameworksText] = useState(profile.frameworks.join(', '));
  const [databasesText, setDatabasesText] = useState(profile.databases.join(', '));
  const [aiMlText, setAiMlText] = useState(profile.ai_ml_skills.join(', '));

  const [education, setEducation] = useState<EducationItem[]>(profile.education ?? []);
  const [internships, setInternships] = useState<ExperienceItem[]>(
    profile.internship_experience ?? [],
  );
  const [projects, setProjects] = useState<ProjectItem[]>(profile.projects ?? []);

  const [savedBanner, setSavedBanner] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  useEffect(() => {
    setFullName(profile.full_name ?? '');
    setEmail(profile.contact_details?.email ?? '');
    setPhone(profile.contact_details?.phone ?? '');
    setLocation(profile.location ?? profile.contact_details?.location ?? '');
    setLinkedin(profile.contact_details?.linkedin ?? '');
    setGithub(profile.contact_details?.github ?? '');
    setGraduationYear(profile.graduation_year ? String(profile.graduation_year) : '');
    setCgpa(profile.cgpa ?? '');
    setSummary(profile.summary ?? '');
    setLanguagesText((profile.programming_languages ?? []).join(', '));
    setFrameworksText((profile.frameworks ?? []).join(', '));
    setDatabasesText((profile.databases ?? []).join(', '));
    setAiMlText((profile.ai_ml_skills ?? []).join(', '));
    setEducation(profile.education ?? []);
    setInternships(profile.internship_experience ?? []);
    setProjects(profile.projects ?? []);
  }, [profile]);

  const saveMutation = useMutation({
    mutationFn: (payload: CandidateProfileUpdate) => apiClient.updateProfile(payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(['profile'], updated);
      void queryClient.invalidateQueries({ queryKey: ['dashboard-summary'] });
      setErrorBanner(null);
      setSavedBanner('Profile saved to PostgreSQL.');
    },
    onError: (err) => {
      setSavedBanner(null);
      setErrorBanner(err instanceof ApiError ? err.message : 'Failed to save profile');
    },
  });

  function handleSave(e: FormEvent) {
    e.preventDefault();
    setSavedBanner(null);
    setErrorBanner(null);

    const parsedYear = graduationYear.trim() ? Number(graduationYear.trim()) : null;
    saveMutation.mutate({
      full_name: fullName.trim() || null,
      location: location.trim() || null,
      summary: summary.trim() || null,
      graduation_year: parsedYear && !Number.isNaN(parsedYear) ? parsedYear : null,
      cgpa: cgpa.trim() || null,
      contact_details: {
        email: email.trim() || null,
        phone: phone.trim() || null,
        location: location.trim() || null,
        linkedin: linkedin.trim() || null,
        github: github.trim() || null,
        portfolio: profile.contact_details?.portfolio ?? null,
      },
      programming_languages: splitCommaList(languagesText),
      frameworks: splitCommaList(frameworksText),
      databases: splitCommaList(databasesText),
      ai_ml_skills: splitCommaList(aiMlText),
      education,
      internship_experience: internships,
      projects,
    });
  }

  return (
    <form onSubmit={handleSave} className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-white">Structured Candidate Profile</h2>
          <p className="text-sm text-slate-400">
            Verify or correct extracted information. Every change persists directly to PostgreSQL.
          </p>
        </div>
        <Button type="submit" isLoading={saveMutation.isPending}>
          <Save className="h-4 w-4" />
          Save profile
        </Button>
      </div>

      {savedBanner && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 py-2.5 text-sm text-emerald-300">
          {savedBanner}
        </div>
      )}
      {errorBanner && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-sm text-rose-300">
          {errorBanner}
        </div>
      )}

      <Card title="Basic & Contact Details" subtitle="Extracted identity and contact endpoints">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Input
            label="Candidate Name"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            placeholder="Priya Sharma"
          />
          <Input
            label="Contact Email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="priya@example.com"
          />
          <Input
            label="Phone"
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
            placeholder="+1-415-555-0199"
          />
          <Input
            label="Location"
            value={location}
            onChange={(e) => setLocation(e.target.value)}
            placeholder="Bengaluru / San Francisco"
          />
          <Input
            label="Graduation Year"
            type="number"
            value={graduationYear}
            onChange={(e) => setGraduationYear(e.target.value)}
            placeholder="2025"
          />
          <Input
            label="CGPA / GPA"
            value={cgpa}
            onChange={(e) => setCgpa(e.target.value)}
            placeholder="9.1/10"
          />
          <Input
            label="LinkedIn"
            value={linkedin}
            onChange={(e) => setLinkedin(e.target.value)}
            placeholder="linkedin.com/in/username"
          />
          <Input
            label="GitHub"
            value={github}
            onChange={(e) => setGithub(e.target.value)}
            placeholder="github.com/username"
          />
        </div>
        <div className="mt-4">
          <label className="mb-1.5 block text-sm font-medium text-slate-200">Summary</label>
          <textarea
            rows={3}
            value={summary}
            onChange={(e) => setSummary(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950/80 px-3.5 py-2 text-sm text-slate-100 focus:border-indigo-400 focus:outline-none"
            placeholder="Brief professional summary extracted from your resume..."
          />
        </div>
      </Card>

      <Card title="Skills Editor" subtitle="Comma-separated skills grouped by domain">
        <div className="grid gap-4 sm:grid-cols-2">
          <Input
            label="Programming Languages"
            value={languagesText}
            onChange={(e) => setLanguagesText(e.target.value)}
            placeholder="Python, TypeScript, SQL"
          />
          <Input
            label="Frameworks & Libraries"
            value={frameworksText}
            onChange={(e) => setFrameworksText(e.target.value)}
            placeholder="FastAPI, React, LangGraph"
          />
          <Input
            label="Databases & Storage"
            value={databasesText}
            onChange={(e) => setDatabasesText(e.target.value)}
            placeholder="PostgreSQL, pgvector, Redis"
          />
          <Input
            label="AI / ML Skills"
            value={aiMlText}
            onChange={(e) => setAiMlText(e.target.value)}
            placeholder="RAG, Sentence Transformers, LLMs"
          />
        </div>
      </Card>

      <Card
        title="Education Editor"
        subtitle="Institutions, degrees, graduation years, and CGPA"
        action={
          <Button
            type="button"
            variant="secondary"
            onClick={() =>
              setEducation((prev) => [
                ...prev,
                { institution: '', degree: '', field_of_study: null, graduation_year: null, cgpa: null },
              ])
            }
          >
            <Plus className="h-4 w-4" />
            Add Education
          </Button>
        }
      >
        <div className="space-y-4">
          {education.length === 0 && (
            <p className="text-sm text-slate-400">No education entries extracted yet.</p>
          )}
          {education.map((edu, idx) => (
            <div
              key={idx}
              className="rounded-lg border border-slate-800 bg-slate-950/60 p-4 space-y-3"
            >
              <div className="flex items-center justify-between">
                <Badge tone="neutral">Education #{idx + 1}</Badge>
                <button
                  type="button"
                  onClick={() => setEducation((prev) => prev.filter((_, i) => i !== idx))}
                  className="text-slate-400 hover:text-rose-400"
                  aria-label="Remove education entry"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <Input
                  label="Institution"
                  value={edu.institution}
                  onChange={(e) =>
                    setEducation((prev) =>
                      prev.map((item, i) =>
                        i === idx ? { ...item, institution: e.target.value } : item,
                      ),
                    )
                  }
                />
                <Input
                  label="Degree"
                  value={edu.degree ?? ''}
                  onChange={(e) =>
                    setEducation((prev) =>
                      prev.map((item, i) =>
                        i === idx ? { ...item, degree: e.target.value || null } : item,
                      ),
                    )
                  }
                />
                <Input
                  label="Graduation Year"
                  type="number"
                  value={edu.graduation_year ?? ''}
                  onChange={(e) =>
                    setEducation((prev) =>
                      prev.map((item, i) =>
                        i === idx
                          ? {
                              ...item,
                              graduation_year: e.target.value ? Number(e.target.value) : null,
                            }
                          : item,
                      ),
                    )
                  }
                />
                <Input
                  label="CGPA"
                  value={edu.cgpa ?? ''}
                  onChange={(e) =>
                    setEducation((prev) =>
                      prev.map((item, i) =>
                        i === idx ? { ...item, cgpa: e.target.value || null } : item,
                      ),
                    )
                  }
                />
              </div>
            </div>
          ))}
        </div>
      </Card>

      <Card
        title="Experience & Internships Editor"
        subtitle="Internship and professional experience with source bullets"
        action={
          <Button
            type="button"
            variant="secondary"
            onClick={() =>
              setInternships((prev) => [
                ...prev,
                {
                  company: '',
                  role: '',
                  start_date: null,
                  end_date: null,
                  location: null,
                  is_internship: true,
                  bullets: [],
                },
              ])
            }
          >
            <Plus className="h-4 w-4" />
            Add Experience
          </Button>
        }
      >
        <div className="space-y-4">
          {internships.length === 0 && (
            <p className="text-sm text-slate-400">No internship or work experience extracted yet.</p>
          )}
          {internships.map((exp, idx) => (
            <div
              key={idx}
              className="rounded-lg border border-slate-800 bg-slate-950/60 p-4 space-y-3"
            >
              <div className="flex items-center justify-between">
                <Badge tone="accent">{exp.is_internship ? 'Internship' : 'Experience'}</Badge>
                <button
                  type="button"
                  onClick={() => setInternships((prev) => prev.filter((_, i) => i !== idx))}
                  className="text-slate-400 hover:text-rose-400"
                  aria-label="Remove experience entry"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <Input
                  label="Role"
                  value={exp.role ?? ''}
                  onChange={(e) =>
                    setInternships((prev) =>
                      prev.map((item, i) =>
                        i === idx ? { ...item, role: e.target.value || null } : item,
                      ),
                    )
                  }
                />
                <Input
                  label="Company"
                  value={exp.company}
                  onChange={(e) =>
                    setInternships((prev) =>
                      prev.map((item, i) =>
                        i === idx ? { ...item, company: e.target.value } : item,
                      ),
                    )
                  }
                />
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-slate-200">
                  Bullets (one per line)
                </label>
                <textarea
                  rows={3}
                  value={exp.bullets.join('\n')}
                  onChange={(e) =>
                    setInternships((prev) =>
                      prev.map((item, i) =>
                        i === idx
                          ? {
                              ...item,
                              bullets: e.target.value
                                .split('\n')
                                .map((b) => b.trim())
                                .filter(Boolean),
                            }
                          : item,
                      ),
                    )
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950/80 px-3.5 py-2 text-sm text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
              </div>
            </div>
          ))}
        </div>
      </Card>

      <Card
        title="Projects Editor"
        subtitle="Technical projects and technologies used"
        action={
          <Button
            type="button"
            variant="secondary"
            onClick={() =>
              setProjects((prev) => [
                ...prev,
                { name: '', description: null, technologies: [], link: null, bullets: [] },
              ])
            }
          >
            <Plus className="h-4 w-4" />
            Add Project
          </Button>
        }
      >
        <div className="space-y-4">
          {projects.length === 0 && (
            <p className="text-sm text-slate-400">No projects extracted yet.</p>
          )}
          {projects.map((proj, idx) => (
            <div
              key={idx}
              className="rounded-lg border border-slate-800 bg-slate-950/60 p-4 space-y-3"
            >
              <div className="flex items-center justify-between">
                <Badge tone="neutral">Project #{idx + 1}</Badge>
                <button
                  type="button"
                  onClick={() => setProjects((prev) => prev.filter((_, i) => i !== idx))}
                  className="text-slate-400 hover:text-rose-400"
                  aria-label="Remove project"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <Input
                  label="Project Name"
                  value={proj.name}
                  onChange={(e) =>
                    setProjects((prev) =>
                      prev.map((item, i) => (i === idx ? { ...item, name: e.target.value } : item)),
                    )
                  }
                />
                <Input
                  label="Technologies (comma-separated)"
                  value={proj.technologies.join(', ')}
                  onChange={(e) =>
                    setProjects((prev) =>
                      prev.map((item, i) =>
                        i === idx ? { ...item, technologies: splitCommaList(e.target.value) } : item,
                      ),
                    )
                  }
                />
              </div>
              <Input
                label="Description"
                value={proj.description ?? ''}
                onChange={(e) =>
                  setProjects((prev) =>
                    prev.map((item, i) =>
                      i === idx ? { ...item, description: e.target.value || null } : item,
                    ),
                  )
                }
              />
            </div>
          ))}
        </div>
      </Card>

      <div className="flex justify-end">
        <Button type="submit" isLoading={saveMutation.isPending}>
          <Save className="h-4 w-4" />
          Save profile
        </Button>
      </div>
    </form>
  );
}
