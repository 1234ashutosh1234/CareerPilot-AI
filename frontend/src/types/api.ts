export interface ApiErrorDetail {
  field?: string;
  message: string;
  type?: string;
}

export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    request_id?: string | null;
    details?: ApiErrorDetail[];
  };
}

export interface HealthCheckResponse {
  status: 'ok' | 'degraded';
  service: string;
  environment: string;
  database: 'connected' | 'disconnected';
  timestamp: string;
}

export interface UserResponse {
  id: string;
  email: string;
  full_name: string;
  role: string;
  is_active: boolean;
  is_verified: boolean;
  created_at: string;
}

export interface AuthSessionResponse {
  authenticated: boolean;
  token_type: string;
  expires_in: number;
  user: UserResponse;
}

export interface ActivityItem {
  id: string;
  action: string;
  entity_type: string | null;
  created_at: string;
}

export interface DashboardSummaryResponse {
  user: UserResponse;
  profile_completed: boolean;
  resumes_count: number;
  job_matches_count: number;
  applications_count: number;
  pending_drafts_count: number;
  recent_activity: ActivityItem[];
}

export interface ContactDetails {
  email: string | null;
  phone: string | null;
  location: string | null;
  linkedin: string | null;
  github: string | null;
  portfolio: string | null;
}

export interface EducationItem {
  institution: string;
  university?: string | null;
  degree: string | null;
  field_of_study: string | null;
  graduation_year: number | null;
  cgpa: string | null;
  location?: string | null;
  evidence_text?: string | null;
  source_section?: string | null;
  origin_key?: string | null;
  source_resume_id?: string | null;
  source_resume_version?: number | null;
  sync_source?: string | null;
}

export interface ExperienceItem {
  company: string;
  role: string | null;
  start_date: string | null;
  end_date: string | null;
  location: string | null;
  is_internship: boolean;
  employment_type?: string | null;
  description?: string | null;
  bullets: string[];
  evidence_text?: string | null;
  source_section?: string | null;
  origin_key?: string | null;
  source_resume_id?: string | null;
  source_resume_version?: number | null;
  sync_source?: string | null;
}

export interface ProjectItem {
  name: string;
  description: string | null;
  technologies: string[];
  link: string | null;
  dates?: string | null;
  bullets: string[];
  evidence_text?: string | null;
  source_section?: string | null;
  origin_key?: string | null;
  source_resume_id?: string | null;
  source_resume_version?: number | null;
  sync_source?: string | null;
}

export interface CertificationItem {
  name: string;
  issuer: string | null;
  year: string | null;
  evidence_text?: string | null;
  source_section?: string | null;
  origin_key?: string | null;
  source_resume_id?: string | null;
  source_resume_version?: number | null;
  sync_source?: string | null;
}

export interface AchievementItem {
  title: string;
  description: string | null;
  evidence_text?: string | null;
  source_section?: string | null;
  origin_key?: string | null;
  source_resume_id?: string | null;
  source_resume_version?: number | null;
  sync_source?: string | null;
}

export interface LeadershipItem {
  role: string;
  organization: string | null;
  dates: string | null;
  description: string | null;
  bullets: string[];
  evidence_text?: string | null;
  source_section?: string | null;
}

export interface ExtractedResumeData {
  candidate_name: string | null;
  contact_details: ContactDetails;
  headline: string | null;
  summary: string | null;
  education: EducationItem[];
  graduation_year: number | null;
  cgpa: string | null;
  programming_languages: string[];
  frameworks: string[];
  databases: string[];
  ai_ml_skills: string[];
  internship_experience: ExperienceItem[];
  experience: ExperienceItem[];
  projects: ProjectItem[];
  certifications: CertificationItem[];
  achievements: AchievementItem[];
  leadership?: LeadershipItem[];
  extraction_provider: string;
  warnings: string[];
}

export interface ResumeChunkSummary {
  id: string;
  resume_id: string;
  resume_version: number;
  section_name: string;
  chunk_index: number;
  content: string;
  token_count: number;
  chunk_metadata: Record<string, unknown>;
}

export interface ResumeSummary {
  id: string;
  title: string;
  original_filename: string;
  mime_type: string;
  file_size_bytes: number;
  version_number: number;
  is_current: boolean;
  is_primary: boolean;
  parent_resume_id: string | null;
  parse_status: string;
  ocr_required: boolean;
  extraction_warnings: string[];
  created_at: string;
  updated_at: string;
}

export interface ResumeDetail extends ResumeSummary {
  parsed_data: ExtractedResumeData | null;
  chunks: ResumeChunkSummary[];
}

export interface CandidateProfile {
  id: string;
  user_id: string;
  full_name: string | null;
  contact_details: ContactDetails;
  headline: string | null;
  summary: string | null;
  location: string | null;
  remote_preference: string;
  work_authorization: string | null;
  graduation_year: number | null;
  cgpa: string | null;
  target_roles: string[];
  skills: string[];
  programming_languages: string[];
  frameworks: string[];
  databases: string[];
  ai_ml_skills: string[];
  skill_provenance?: Record<string, Record<string, string>>;
  experience: ExperienceItem[];
  internship_experience: ExperienceItem[];
  projects: ProjectItem[];
  education: EducationItem[];
  certifications: CertificationItem[];
  achievements: AchievementItem[];
  links: Record<string, unknown>;
  desired_salary_min: number | null;
  desired_salary_currency: string;
  updated_at: string;
}

export type CandidateProfileUpdate = Partial<
  Omit<CandidateProfile, 'id' | 'user_id' | 'updated_at'>
> & {
  confirmed_skills?: string[] | Record<string, string[]>;
};

export interface ResumeSearchHit {
  chunk_id: string;
  resume_id: string;
  resume_version: number;
  section_name: string;
  chunk_index: number;
  content: string;
  similarity_score: number;
  chunk_metadata: Record<string, unknown>;
}

export interface ResumeSearchResponse {
  query: string;
  results: ResumeSearchHit[];
}
