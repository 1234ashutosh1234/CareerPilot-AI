import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Plus, Save, Trash2 } from 'lucide-react';
import { useEffect, useId, useState, type FormEvent } from 'react';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { Input } from '../../components/ui/Input';
import { ApiError, apiClient } from '../../lib/api';
import type {
  AchievementItem,
  CandidateProfile,
  CandidateProfileUpdate,
  CertificationItem,
  EducationItem,
  ExperienceItem,
  LeadershipItem,
  ProjectItem,
} from '../../types/api';

interface ProfileEditorProps {
  profile: CandidateProfile;
  leadership?: LeadershipItem[];
  leadershipSourceFilename?: string | null;
  leadershipSourceVersion?: number | null;
}

interface KeyedItem<T> {
  _key: string;
  data: T;
}

let clientKeyCounter = 0;

function nextClientKey(): string {
  clientKeyCounter += 1;
  return `profile-item-${clientKeyCounter}`;
}

function toKeyedList<T>(items: T[] | null | undefined): KeyedItem<T>[] {
  return (items ?? []).map((data) => ({ _key: nextClientKey(), data }));
}

function splitCommaList(value: string): string[] {
  return value
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
}

function cleanBullets(bullets: string[]): string[] {
  return bullets.map((item) => item.trim()).filter(Boolean);
}

interface ExperienceSectionProps {
  title: string;
  subtitle: string;
  emptyText: string;
  addButtonLabel: string;
  defaultIsInternship: boolean;
  items: KeyedItem<ExperienceItem>[];
  onAdd: () => void;
  onRemove: (key: string) => void;
  onUpdate: (key: string, patch: Partial<ExperienceItem>) => void;
}

function ExperienceSection({
  title,
  subtitle,
  emptyText,
  addButtonLabel,
  items,
  onAdd,
  onRemove,
  onUpdate,
}: ExperienceSectionProps) {
  const baseId = useId();
  return (
    <Card
      title={title}
      subtitle={subtitle}
      action={
        <Button type="button" variant="secondary" onClick={onAdd}>
          <Plus className="h-4 w-4" />
          {addButtonLabel}
        </Button>
      }
    >
      <div className="space-y-4">
        {items.length === 0 && <p className="text-sm text-slate-400">{emptyText}</p>}
        {items.map((entry) => {
          const exp = entry.data;
          const bulletsId = `${baseId}-${entry._key}-bullets`;
          const internId = `${baseId}-${entry._key}-intern`;
          return (
            <div
              key={entry._key}
              className="space-y-3 rounded-lg border border-slate-800 bg-slate-950/60 p-4"
            >
              <div className="flex items-center justify-between">
                <Badge tone="accent">{exp.is_internship ? 'Internship' : 'Full-Time / Role'}</Badge>
                <button
                  type="button"
                  onClick={() => onRemove(entry._key)}
                  className="text-slate-400 hover:text-rose-400"
                  aria-label={`Remove ${exp.is_internship ? 'internship' : 'experience'} entry`}
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <Input
                  label="Role"
                  value={exp.role ?? ''}
                  onChange={(e) => onUpdate(entry._key, { role: e.target.value || null })}
                />
                <Input
                  label="Company"
                  value={exp.company}
                  onChange={(e) => onUpdate(entry._key, { company: e.target.value })}
                />
                <Input
                  label="Work Location"
                  value={exp.location ?? ''}
                  onChange={(e) => onUpdate(entry._key, { location: e.target.value || null })}
                />
                <Input
                  label="Start Date"
                  value={exp.start_date ?? ''}
                  placeholder="2023-06"
                  onChange={(e) => onUpdate(entry._key, { start_date: e.target.value || null })}
                />
                <Input
                  label="End Date"
                  value={exp.end_date ?? ''}
                  placeholder="Present"
                  onChange={(e) => onUpdate(entry._key, { end_date: e.target.value || null })}
                />
                <div className="flex items-end pb-2">
                  <label
                    htmlFor={internId}
                    className="inline-flex cursor-pointer items-center gap-2 text-sm text-slate-200"
                  >
                    <input
                      id={internId}
                      type="checkbox"
                      checked={exp.is_internship}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        const nextEmploymentType = checked
                          ? 'internship'
                          : exp.employment_type && exp.employment_type !== 'internship'
                            ? exp.employment_type
                            : 'full_time';
                        onUpdate(entry._key, {
                          is_internship: checked,
                          employment_type: nextEmploymentType,
                        });
                      }}
                      className="h-4 w-4 rounded border-slate-700 bg-slate-950 text-indigo-500 focus:ring-indigo-400"
                    />
                    Internship role
                  </label>
                </div>
              </div>
              <div>
                <label htmlFor={bulletsId} className="mb-1.5 block text-sm font-medium text-slate-200">
                  Bullets (one per line)
                </label>
                <textarea
                  id={bulletsId}
                  rows={3}
                  value={exp.bullets.join('\n')}
                  onChange={(e) => onUpdate(entry._key, { bullets: e.target.value.split('\n') })}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950/80 px-3.5 py-2 text-sm text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

export function ProfileEditor({
  profile,
  leadership = [],
  leadershipSourceFilename = null,
  leadershipSourceVersion = null,
}: ProfileEditorProps) {
  const queryClient = useQueryClient();
  const fieldIdPrefix = useId();

  const [fullName, setFullName] = useState(profile.full_name ?? '');
  const [headline, setHeadline] = useState(profile.headline ?? '');
  const [email, setEmail] = useState(profile.contact_details?.email ?? '');
  const [phone, setPhone] = useState(profile.contact_details?.phone ?? '');
  const [location, setLocation] = useState(
    profile.location ?? profile.contact_details?.location ?? '',
  );
  const [linkedin, setLinkedin] = useState(profile.contact_details?.linkedin ?? '');
  const [github, setGithub] = useState(profile.contact_details?.github ?? '');
  const [portfolio, setPortfolio] = useState(profile.contact_details?.portfolio ?? '');
  const [remotePreference, setRemotePreference] = useState(profile.remote_preference ?? 'hybrid');
  const [workAuthorization, setWorkAuthorization] = useState(profile.work_authorization ?? '');
  const [targetRolesText, setTargetRolesText] = useState((profile.target_roles ?? []).join(', '));
  const [desiredSalaryMin, setDesiredSalaryMin] = useState(
    profile.desired_salary_min !== null && profile.desired_salary_min !== undefined
      ? String(profile.desired_salary_min)
      : '',
  );
  const [desiredSalaryCurrency, setDesiredSalaryCurrency] = useState(
    profile.desired_salary_currency ?? 'USD',
  );
  const [graduationYear, setGraduationYear] = useState(
    profile.graduation_year ? String(profile.graduation_year) : '',
  );
  const [cgpa, setCgpa] = useState(profile.cgpa ?? '');
  const [summary, setSummary] = useState(profile.summary ?? '');

  const [languagesText, setLanguagesText] = useState(profile.programming_languages.join(', '));
  const [frameworksText, setFrameworksText] = useState(profile.frameworks.join(', '));
  const [databasesText, setDatabasesText] = useState(profile.databases.join(', '));
  const [aiMlText, setAiMlText] = useState(profile.ai_ml_skills.join(', '));
  const [skillProvenance, setSkillProvenance] = useState<Record<string, Record<string, string>>>(
    () => profile.skill_provenance ?? {},
  );

  const [education, setEducation] = useState<KeyedItem<EducationItem>[]>(() =>
    toKeyedList(profile.education),
  );
  const [experience, setExperience] = useState<KeyedItem<ExperienceItem>[]>(() =>
    toKeyedList(profile.experience),
  );
  const [internships, setInternships] = useState<KeyedItem<ExperienceItem>[]>(() =>
    toKeyedList(profile.internship_experience),
  );
  const [projects, setProjects] = useState<KeyedItem<ProjectItem>[]>(() =>
    toKeyedList(profile.projects),
  );
  const [certifications, setCertifications] = useState<KeyedItem<CertificationItem>[]>(() =>
    toKeyedList(profile.certifications),
  );
  const [achievements, setAchievements] = useState<KeyedItem<AchievementItem>[]>(() =>
    toKeyedList(profile.achievements),
  );

  const [savedBanner, setSavedBanner] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  useEffect(() => {
    setFullName(profile.full_name ?? '');
    setHeadline(profile.headline ?? '');
    setEmail(profile.contact_details?.email ?? '');
    setPhone(profile.contact_details?.phone ?? '');
    setLocation(profile.location ?? profile.contact_details?.location ?? '');
    setLinkedin(profile.contact_details?.linkedin ?? '');
    setGithub(profile.contact_details?.github ?? '');
    setPortfolio(profile.contact_details?.portfolio ?? '');
    setRemotePreference(profile.remote_preference ?? 'hybrid');
    setWorkAuthorization(profile.work_authorization ?? '');
    setTargetRolesText((profile.target_roles ?? []).join(', '));
    setDesiredSalaryMin(
      profile.desired_salary_min !== null && profile.desired_salary_min !== undefined
        ? String(profile.desired_salary_min)
        : '',
    );
    setDesiredSalaryCurrency(profile.desired_salary_currency ?? 'USD');
    setGraduationYear(profile.graduation_year ? String(profile.graduation_year) : '');
    setCgpa(profile.cgpa ?? '');
    setSummary(profile.summary ?? '');
    setLanguagesText((profile.programming_languages ?? []).join(', '));
    setFrameworksText((profile.frameworks ?? []).join(', '));
    setDatabasesText((profile.databases ?? []).join(', '));
    setAiMlText((profile.ai_ml_skills ?? []).join(', '));
    setSkillProvenance(profile.skill_provenance ?? {});
    setEducation(toKeyedList(profile.education));
    setExperience(toKeyedList(profile.experience));
    setInternships(toKeyedList(profile.internship_experience));
    setProjects(toKeyedList(profile.projects));
    setCertifications(toKeyedList(profile.certifications));
    setAchievements(toKeyedList(profile.achievements));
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

  function updateKeyedItem<T extends object>(
    setter: React.Dispatch<React.SetStateAction<KeyedItem<T>[]>>,
    key: string,
    patch: Partial<T>,
  ) {
    setter((prev) =>
      prev.map((entry) => {
        if (entry._key !== key) return entry;
        const rec = entry.data as Record<string, unknown>;
        const hasResumeProvenance =
          rec.sync_source === 'manual_override' ||
          rec.sync_source === 'resume' ||
          Boolean(
            rec.origin_key || rec.source_resume_id || rec.evidence_text || rec.source_section,
          );
        return {
          ...entry,
          data: {
            ...entry.data,
            ...patch,
            sync_source: hasResumeProvenance ? 'manual_override' : 'manual',
          },
        };
      }),
    );
  }

  function confirmCategorySkill(category: string, skill: string) {
    const low = skill.trim().toLowerCase();
    if (!low) return;
    setSkillProvenance((prev) => ({
      ...prev,
      [category]: {
        ...(prev[category] ?? {}),
        [low]: 'user_confirmed',
      },
    }));
  }

  function handleSave(e: FormEvent) {
    e.preventDefault();
    setSavedBanner(null);
    setErrorBanner(null);

    const parsedYear = graduationYear.trim() ? Number(graduationYear.trim()) : null;
    const parsedSalary = desiredSalaryMin.trim() ? Number(desiredSalaryMin.trim()) : null;
    const sanitizeExperience = (list: KeyedItem<ExperienceItem>[]): ExperienceItem[] =>
      list.map(({ data }) => {
        const syncedEmploymentType = data.is_internship
          ? 'internship'
          : data.employment_type === 'internship'
            ? 'full_time'
            : data.employment_type;
        return {
          ...data,
          employment_type: syncedEmploymentType,
          bullets: cleanBullets(data.bullets),
        };
      });

    saveMutation.mutate({
      full_name: fullName.trim() || null,
      headline: headline.trim() || null,
      location: location.trim() || null,
      remote_preference: remotePreference.trim() || 'hybrid',
      work_authorization: workAuthorization.trim() || null,
      target_roles: splitCommaList(targetRolesText),
      desired_salary_min:
        parsedSalary !== null && Number.isFinite(parsedSalary) && parsedSalary >= 0
          ? Math.trunc(parsedSalary)
          : null,
      desired_salary_currency: (desiredSalaryCurrency.trim() || 'USD').toUpperCase().slice(0, 10),
      summary: summary.trim() || null,
      graduation_year: parsedYear && !Number.isNaN(parsedYear) ? parsedYear : null,
      cgpa: cgpa.trim() || null,
      contact_details: {
        email: email.trim() || null,
        phone: phone.trim() || null,
        location: location.trim() || null,
        linkedin: linkedin.trim() || null,
        github: github.trim() || null,
        portfolio: portfolio.trim() || null,
      },
      programming_languages: splitCommaList(languagesText),
      frameworks: splitCommaList(frameworksText),
      databases: splitCommaList(databasesText),
      ai_ml_skills: splitCommaList(aiMlText),
      skill_provenance: skillProvenance,
      education: education.map(({ data }) => data),
      experience: sanitizeExperience(experience),
      internship_experience: sanitizeExperience(internships),
      projects: projects.map(({ data }) => ({
        ...data,
        bullets: cleanBullets(data.bullets),
      })),
      certifications: certifications.map(({ data }) => data),
      achievements: achievements.map(({ data }) => data),
    });
  }

  const remotePrefId = `${fieldIdPrefix}-remote-preference`;
  const summaryId = `${fieldIdPrefix}-summary`;

  return (
    <div className="space-y-6">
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
            label="Headline"
            value={headline}
            onChange={(e) => setHeadline(e.target.value)}
            placeholder="Backend & AI Systems Engineer"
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
          <Input
            label="Portfolio / Website"
            value={portfolio}
            onChange={(e) => setPortfolio(e.target.value)}
            placeholder="https://priya.dev"
          />
          <div className="space-y-1.5">
            <label htmlFor={remotePrefId} className="block text-sm font-medium text-slate-200">
              Remote Preference
            </label>
            <select
              id={remotePrefId}
              value={remotePreference}
              onChange={(e) => setRemotePreference(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950/80 px-3.5 py-2 text-sm text-slate-100 focus:border-indigo-400 focus:outline-none focus:ring-1 focus:ring-indigo-400"
            >
              <option value="hybrid">Hybrid</option>
              <option value="remote">Remote</option>
              <option value="onsite">Onsite</option>
            </select>
          </div>
          <Input
            label="Work Authorization"
            value={workAuthorization}
            onChange={(e) => setWorkAuthorization(e.target.value)}
            placeholder="US Citizen / India / Visa details"
          />
          <Input
            label="Target Roles (comma-separated)"
            value={targetRolesText}
            onChange={(e) => setTargetRolesText(e.target.value)}
            placeholder="Backend Engineer, ML Engineer"
          />
          <Input
            label="Minimum Desired Salary"
            type="number"
            min={0}
            value={desiredSalaryMin}
            onChange={(e) => setDesiredSalaryMin(e.target.value)}
            placeholder="120000"
          />
          <Input
            label="Salary Currency"
            value={desiredSalaryCurrency}
            onChange={(e) => setDesiredSalaryCurrency(e.target.value)}
            placeholder="USD"
            maxLength={10}
          />
        </div>

        <div className="mt-4">
          <label htmlFor={summaryId} className="mb-1.5 block text-sm font-medium text-slate-200">
            Summary
          </label>
          <textarea
            id={summaryId}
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
        {(
          [
            ['programming_languages', languagesText],
            ['frameworks', frameworksText],
            ['databases', databasesText],
            ['ai_ml_skills', aiMlText],
          ] as const
        ).some(([cat]) => Object.values(skillProvenance[cat] ?? {}).includes('resume')) && (
          <div className="mt-4 space-y-2 border-t border-slate-800 pt-3">
            <p className="text-xs text-slate-400">
              Confirm resume-extracted skills you want preserved across future resume uploads:
            </p>
            <div className="flex flex-wrap gap-2">
              {(
                [
                  ['programming_languages', languagesText],
                  ['frameworks', frameworksText],
                  ['databases', databasesText],
                  ['ai_ml_skills', aiMlText],
                ] as const
              ).flatMap(([cat, rawText]) =>
                splitCommaList(rawText)
                  .filter((skill) => {
                    const state = skillProvenance[cat]?.[skill.toLowerCase()];
                    return state === 'resume' || state === 'user_confirmed';
                  })
                  .map((skill) => {
                    const state = skillProvenance[cat]?.[skill.toLowerCase()];
                    const isConfirmed = state === 'user_confirmed';
                    return (
                      <button
                        key={`${cat}-${skill.toLowerCase()}`}
                        type="button"
                        onClick={() => confirmCategorySkill(cat, skill)}
                        className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs ${
                          isConfirmed
                            ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                            : 'border-slate-700 bg-slate-900 text-slate-200 hover:border-indigo-400'
                        }`}
                      >
                        <span>{skill}</span>{' '}
                        <span className="text-[10px] opacity-80">
                          {isConfirmed ? 'Confirmed' : 'Confirm'}
                        </span>
                      </button>
                    );
                  }),
              )}
            </div>
          </div>
        )}
      </Card>

      <Card
        title="Education Editor"
        subtitle="Institutions, degrees, fields of study, graduation years, and CGPA"
        action={
          <Button
            type="button"
            variant="secondary"
            onClick={() =>
              setEducation((prev) => [
                ...prev,
                {
                  _key: nextClientKey(),
                  data: {
                    institution: '',
                    university: null,
                    degree: '',
                    field_of_study: null,
                    graduation_year: null,
                    cgpa: null,
                    location: null,
                  },
                },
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
          {education.map((entry, idx) => {
            const edu = entry.data;
            return (
              <div
                key={entry._key}
                className="space-y-3 rounded-lg border border-slate-800 bg-slate-950/60 p-4"
              >
                <div className="flex items-center justify-between">
                  <Badge tone="neutral">Education #{idx + 1}</Badge>
                  <button
                    type="button"
                    onClick={() => setEducation((prev) => prev.filter((item) => item._key !== entry._key))}
                    className="text-slate-400 hover:text-rose-400"
                    aria-label="Remove education entry"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  <Input
                    label="Institution"
                    value={edu.institution}
                    onChange={(e) =>
                      updateKeyedItem(setEducation, entry._key, { institution: e.target.value })
                    }
                  />
                  <Input
                    label="University"
                    value={edu.university ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setEducation, entry._key, {
                        university: e.target.value || null,
                      })
                    }
                  />
                  <Input
                    label="Degree"
                    value={edu.degree ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setEducation, entry._key, { degree: e.target.value || null })
                    }
                  />
                  <Input
                    label="Field of Study"
                    value={edu.field_of_study ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setEducation, entry._key, {
                        field_of_study: e.target.value || null,
                      })
                    }
                  />
                  <Input
                    label="Graduation Year"
                    type="number"
                    value={edu.graduation_year ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setEducation, entry._key, {
                        graduation_year: e.target.value ? Number(e.target.value) : null,
                      })
                    }
                  />
                  <Input
                    label="CGPA"
                    value={edu.cgpa ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setEducation, entry._key, { cgpa: e.target.value || null })
                    }
                  />
                  <Input
                    label="Campus Location"
                    value={edu.location ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setEducation, entry._key, {
                        location: e.target.value || null,
                      })
                    }
                  />
                </div>
              </div>
            );
          })}
        </div>
      </Card>

      <ExperienceSection
        title="Full-Time Experience Editor"
        subtitle="Full-time and professional work history with verified bullets"
        emptyText="No full-time work experience added yet."
        addButtonLabel="Add Work Experience"
        defaultIsInternship={false}
        items={experience}
        onAdd={() =>
          setExperience((prev) => [
            ...prev,
            {
              _key: nextClientKey(),
              data: {
                company: '',
                role: '',
                start_date: null,
                end_date: null,
                location: null,
                is_internship: false,
                employment_type: 'full_time',
                bullets: [],
              },
            },
          ])
        }
        onRemove={(key) => setExperience((prev) => prev.filter((item) => item._key !== key))}
        onUpdate={(key, patch) => updateKeyedItem(setExperience, key, patch)}
      />

      <ExperienceSection
        title="Internships Editor"
        subtitle="Internship experience with dates, locations, and verified bullets"
        emptyText="No internship experience extracted yet."
        addButtonLabel="Add Internship"
        defaultIsInternship
        items={internships}
        onAdd={() =>
          setInternships((prev) => [
            ...prev,
            {
              _key: nextClientKey(),
              data: {
                company: '',
                role: '',
                start_date: null,
                end_date: null,
                location: null,
                is_internship: true,
                employment_type: 'internship',
                bullets: [],
              },
            },
          ])
        }
        onRemove={(key) => setInternships((prev) => prev.filter((item) => item._key !== key))}
        onUpdate={(key, patch) => updateKeyedItem(setInternships, key, patch)}
      />

      <Card
        title="Projects Editor"
        subtitle="Technical projects, repositories, technologies, and highlights"
        action={
          <Button
            type="button"
            variant="secondary"
            onClick={() =>
              setProjects((prev) => [
                ...prev,
                {
                  _key: nextClientKey(),
                  data: {
                    name: '',
                    description: null,
                    technologies: [],
                    link: null,
                    dates: null,
                    bullets: [],
                  },
                },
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
          {projects.map((entry, idx) => {
            const proj = entry.data;
            const projBulletsId = `${fieldIdPrefix}-${entry._key}-proj-bullets`;
            return (
              <div
                key={entry._key}
                className="space-y-3 rounded-lg border border-slate-800 bg-slate-950/60 p-4"
              >
                <div className="flex items-center justify-between">
                  <Badge tone="neutral">Project #{idx + 1}</Badge>
                  <button
                    type="button"
                    onClick={() => setProjects((prev) => prev.filter((item) => item._key !== entry._key))}
                    className="text-slate-400 hover:text-rose-400"
                    aria-label="Remove project"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  <Input
                    label="Project Name"
                    value={proj.name}
                    onChange={(e) => updateKeyedItem(setProjects, entry._key, { name: e.target.value })}
                  />
                  <Input
                    label="Technologies (comma-separated)"
                    value={proj.technologies.join(', ')}
                    onChange={(e) =>
                      updateKeyedItem(setProjects, entry._key, {
                        technologies: splitCommaList(e.target.value),
                      })
                    }
                  />
                  <Input
                    label="Project Link"
                    value={proj.link ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setProjects, entry._key, { link: e.target.value || null })
                    }
                    placeholder="https://github.com/..."
                  />
                  <Input
                    label="Project Dates"
                    value={proj.dates ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setProjects, entry._key, { dates: e.target.value || null })
                    }
                    placeholder="Jan 2025 – Mar 2025"
                  />
                </div>
                <Input
                  label="Description"
                  value={proj.description ?? ''}
                  onChange={(e) =>
                    updateKeyedItem(setProjects, entry._key, {
                      description: e.target.value || null,
                    })
                  }
                />
                <div>
                  <label
                    htmlFor={projBulletsId}
                    className="mb-1.5 block text-sm font-medium text-slate-200"
                  >
                    Project Bullets (one per line)
                  </label>
                  <textarea
                    id={projBulletsId}
                    rows={3}
                    value={proj.bullets.join('\n')}
                    onChange={(e) =>
                      updateKeyedItem(setProjects, entry._key, {
                        bullets: e.target.value.split('\n'),
                      })
                    }
                    className="w-full rounded-lg border border-slate-700 bg-slate-950/80 px-3.5 py-2 text-sm text-slate-100 focus:border-indigo-400 focus:outline-none"
                  />
                </div>
              </div>
            );
          })}
        </div>
      </Card>

      <Card
        title="Certifications Editor"
        subtitle="Professional certifications, issuing organizations, and years"
        action={
          <Button
            type="button"
            variant="secondary"
            onClick={() =>
              setCertifications((prev) => [
                ...prev,
                {
                  _key: nextClientKey(),
                  data: { name: '', issuer: null, year: null },
                },
              ])
            }
          >
            <Plus className="h-4 w-4" />
            Add Certification
          </Button>
        }
      >
        <div className="space-y-4">
          {certifications.length === 0 && (
            <p className="text-sm text-slate-400">No certifications added yet.</p>
          )}
          {certifications.map((entry, idx) => {
            const cert = entry.data;
            return (
              <div
                key={entry._key}
                className="space-y-3 rounded-lg border border-slate-800 bg-slate-950/60 p-4"
              >
                <div className="flex items-center justify-between">
                  <Badge tone="neutral">Certification #{idx + 1}</Badge>
                  <button
                    type="button"
                    onClick={() =>
                      setCertifications((prev) => prev.filter((item) => item._key !== entry._key))
                    }
                    className="text-slate-400 hover:text-rose-400"
                    aria-label="Remove certification"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
                <div className="grid gap-3 sm:grid-cols-3">
                  <Input
                    label="Certification Name"
                    value={cert.name}
                    onChange={(e) =>
                      updateKeyedItem(setCertifications, entry._key, { name: e.target.value })
                    }
                  />
                  <Input
                    label="Issuer"
                    value={cert.issuer ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setCertifications, entry._key, {
                        issuer: e.target.value || null,
                      })
                    }
                  />
                  <Input
                    label="Year"
                    value={cert.year ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setCertifications, entry._key, {
                        year: e.target.value || null,
                      })
                    }
                  />
                </div>
              </div>
            );
          })}
        </div>
      </Card>

      <Card
        title="Achievements Editor"
        subtitle="Awards, publications, hackathon wins, and notable accomplishments"
        action={
          <Button
            type="button"
            variant="secondary"
            onClick={() =>
              setAchievements((prev) => [
                ...prev,
                {
                  _key: nextClientKey(),
                  data: { title: '', description: null },
                },
              ])
            }
          >
            <Plus className="h-4 w-4" />
            Add Achievement
          </Button>
        }
      >
        <div className="space-y-4">
          {achievements.length === 0 && (
            <p className="text-sm text-slate-400">No achievements added yet.</p>
          )}
          {achievements.map((entry, idx) => {
            const ach = entry.data;
            return (
              <div
                key={entry._key}
                className="space-y-3 rounded-lg border border-slate-800 bg-slate-950/60 p-4"
              >
                <div className="flex items-center justify-between">
                  <Badge tone="neutral">Achievement #{idx + 1}</Badge>
                  <button
                    type="button"
                    onClick={() =>
                      setAchievements((prev) => prev.filter((item) => item._key !== entry._key))
                    }
                    className="text-slate-400 hover:text-rose-400"
                    aria-label="Remove achievement"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Input
                    label="Achievement Title"
                    value={ach.title}
                    onChange={(e) =>
                      updateKeyedItem(setAchievements, entry._key, { title: e.target.value })
                    }
                  />
                  <Input
                    label="Achievement Description"
                    value={ach.description ?? ''}
                    onChange={(e) =>
                      updateKeyedItem(setAchievements, entry._key, {
                        description: e.target.value || null,
                      })
                    }
                  />
                </div>
              </div>
            );
          })}
        </div>
      </Card>

      <div className="flex justify-end">
        <Button type="submit" isLoading={saveMutation.isPending}>
          <Save className="h-4 w-4" />
          Save profile
        </Button>
      </div>
    </form>

    {leadership.length > 0 && (
      <Card
        title="Leadership & Positions of Responsibility"
        subtitle={
          leadershipSourceVersion
            ? `Read-only snapshot from ${leadershipSourceFilename ?? 'uploaded resume'} (v${leadershipSourceVersion}). Stored per resume version in Resume.parsed_data, not as an independent CandidateProfile field — Save profile above does not modify these entries.`
            : 'Read-only snapshot stored per resume version in Resume.parsed_data, not as an independent CandidateProfile database field — Save profile above does not modify these entries.'
        }
        action={
          <Badge tone="neutral">
            {leadershipSourceVersion ? `Read-Only · Resume v${leadershipSourceVersion}` : 'Read-Only · Resume Snapshot'}
          </Badge>
        }
      >
        <div className="space-y-3">
          {leadership.map((item, idx) => (
            <div
              key={`${item.role}-${item.organization ?? 'org'}-${item.dates ?? idx}`}
              className="rounded-lg border border-slate-800 bg-slate-950/60 p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Badge tone="accent">Leadership #{idx + 1}</Badge>
                  <span className="text-sm font-semibold text-white">{item.role}</span>
                </div>
                {item.dates && <span className="text-xs text-slate-400">{item.dates}</span>}
              </div>
              {item.organization && (
                <p className="mt-1 text-sm text-slate-300">{item.organization}</p>
              )}
              {item.description && (
                <p className="mt-1 text-xs text-slate-400">{item.description}</p>
              )}
              {item.bullets.length > 0 && (
                <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-300">
                  {item.bullets.map((bullet, bIdx) => (
                    <li key={`${item.role}-${bullet.slice(0, 32)}-${bIdx}`}>{bullet}</li>
                  ))}
                </ul>
              )}
            </div>
          ))}
        </div>
      </Card>
    )}
    </div>
  );
}
