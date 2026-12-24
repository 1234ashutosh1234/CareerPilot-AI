import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { AuthProvider, useAuth } from './features/auth/AuthContext';
import { ProfileEditor } from './features/profile/ProfileEditor';
import { ProfilePage } from './features/profile/ProfilePage';
import { ResumesPage } from './features/resumes/ResumesPage';
import {
  AUTH_SESSION_EPOCH_KEY,
  apiClient,
  bumpAuthEpoch,
  clearAuthEpoch,
  configureRefreshLockForTests,
  getCsrfToken,
  uploadResumeWithProgress,
} from './lib/api';
import type { CandidateProfile } from './types/api';

const mockProfile: CandidateProfile = {
  id: '11111111-1111-1111-1111-111111111111',
  user_id: '22222222-2222-2222-2222-222222222222',
  full_name: 'Priya Sharma',
  contact_details: {
    email: 'priya@example.com',
    phone: null,
    location: null,
    linkedin: null,
    github: null,
    portfolio: null,
  },
  headline: null,
  summary: null,
  location: null,
  remote_preference: 'hybrid',
  work_authorization: null,
  graduation_year: 2025,
  cgpa: '9.1/10',
  target_roles: [],
  skills: ['Python', 'FastAPI'],
  programming_languages: ['Python'],
  frameworks: ['FastAPI'],
  databases: ['PostgreSQL'],
  ai_ml_skills: ['RAG'],
  experience: [],
  internship_experience: [
    {
      company: 'Acme Cloud',
      role: 'AI Engineering Intern',
      start_date: null,
      end_date: null,
      location: null,
      is_internship: true,
      bullets: ['Built RAG search pipeline'],
    },
  ],
  projects: [
    {
      name: 'CareerPilot Prototype',
      description: 'PDF resume parser',
      technologies: ['Python', 'React'],
      link: null,
      bullets: [],
    },
  ],
  education: [
    {
      institution: 'NIT',
      degree: 'B.Tech',
      field_of_study: 'CS',
      graduation_year: 2025,
      cgpa: '9.1/10',
    },
  ],
  certifications: [],
  achievements: [],
  links: {},
  desired_salary_min: null,
  desired_salary_currency: 'USD',
  updated_at: new Date().toISOString(),
};

describe('CareerPilot AI Frontend', () => {
  afterEach(() => {
    configureRefreshLockForTests();
    clearAuthEpoch();
    localStorage.clear();
    document.cookie = 'cp_csrf=; Path=/; Max-Age=0';
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('renders login page for unauthenticated visitors and purges legacy localStorage tokens', async () => {
    localStorage.setItem('careerpilot_access_token', 'legacy-jwt');
    localStorage.setItem('careerpilot_refresh_token', 'legacy-refresh-jwt');

    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      expect(init?.credentials).toBe('include');
      if (url.endsWith('/api/v1/auth/me')) {
        return Promise.resolve(
          new Response(JSON.stringify({ error: { message: 'Not authenticated' } }), { status: 401 }),
        );
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({
            status: 'ok',
            service: 'CareerPilot AI',
            environment: 'test',
            database: 'connected',
            timestamp: new Date().toISOString(),
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    });

    render(<App />);
    expect(await screen.findByText('CareerPilot AI')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /sign in/i })).toBeInTheDocument();
    expect(localStorage.getItem('careerpilot_access_token')).toBeNull();
    expect(localStorage.getItem('careerpilot_refresh_token')).toBeNull();
  });

  it('renders ProfileEditor and saves updated profile fields via PUT /api/v1/profile', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({ ...mockProfile, cgpa: '9.4/10' }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <ProfileEditor profile={mockProfile} />
      </QueryClientProvider>,
    );

    expect(screen.getByDisplayValue('Priya Sharma')).toBeInTheDocument();
    expect(screen.getAllByDisplayValue('9.1/10')).toHaveLength(2);
    expect(screen.getByDisplayValue('Python')).toBeInTheDocument();
    expect(screen.getByDisplayValue('Acme Cloud')).toBeInTheDocument();
    expect(screen.getByDisplayValue('CareerPilot Prototype')).toBeInTheDocument();

    const cgpaInput = screen.getByLabelText('CGPA / GPA');
    fireEvent.change(cgpaInput, { target: { value: '9.4/10' } });
    fireEvent.click(screen.getAllByRole('button', { name: /save profile/i })[0]);

    await waitFor(() => {
      expect(screen.getByText('Profile saved to PostgreSQL.')).toBeInTheDocument();
    });
    expect(fetchSpy).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/profile'),
      expect.objectContaining({ method: 'PUT' }),
    );
  });

  it('synchronizes employment_type when toggling Internship role without overwriting contract roles', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(mockProfile), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const profileWithContract = {
      ...mockProfile,
      experience: [
        {
          company: 'Contract Co',
          role: 'Platform Consultant',
          start_date: '2024-01',
          end_date: '2024-06',
          location: null,
          is_internship: false,
          employment_type: 'contract',
          bullets: ['Delivered migration scripts'],
        },
        {
          company: 'Legacy Corp',
          role: 'Software Engineer',
          start_date: '2023-01',
          end_date: '2023-12',
          location: null,
          is_internship: false,
          bullets: ['Built APIs'],
        },
      ],
      internship_experience: [
        {
          company: 'Intern Lab',
          role: 'Backend Intern',
          start_date: '2025-05',
          end_date: '2025-07',
          location: null,
          is_internship: true,
          employment_type: 'internship',
          bullets: ['Built worker queues'],
        },
      ],
    };

    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <ProfileEditor profile={profileWithContract} />
      </QueryClientProvider>,
    );

    const internCheckboxes = screen.getAllByLabelText('Internship role') as HTMLInputElement[];
    expect(internCheckboxes).toHaveLength(3);
    // Toggle second full-time entry (legacy entry without employment_type) to internship
    fireEvent.click(internCheckboxes[1]);
    // Uncheck existing internship entry
    fireEvent.click(internCheckboxes[2]);

    fireEvent.click(screen.getAllByRole('button', { name: /save profile/i })[0]);
    await waitFor(() => {
      expect(screen.getByText('Profile saved to PostgreSQL.')).toBeInTheDocument();
    });

    const putCall = fetchSpy.mock.calls.find((call) => String(call[0]).includes('/api/v1/profile'));
    expect(putCall).toBeDefined();
    const sentBody = JSON.parse(String(putCall?.[1]?.body));
    expect(sentBody.experience[0].employment_type).toBe('contract');
    expect(sentBody.experience[0].is_internship).toBe(false);
    expect(sentBody.experience[1].is_internship).toBe(true);
    expect(sentBody.experience[1].employment_type).toBe('internship');
    expect(sentBody.internship_experience[0].is_internship).toBe(false);
    expect(sentBody.internship_experience[0].employment_type).toBe('full_time');
  });

  it('displays Leadership separately in ProfileEditor without mixing into certifications or achievements', () => {
    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <ProfileEditor
          profile={mockProfile}
          leadership={[
            {
              role: 'Student Ambassador',
              organization: 'Technology Community',
              dates: '2024 - 2025',
              description: 'Led peer workshops',
              bullets: ['Organized 4 campus sessions'],
            },
          ]}
        />
      </QueryClientProvider>,
    );

    expect(screen.getByText('Leadership & Positions of Responsibility')).toBeInTheDocument();
    expect(screen.getByText('Student Ambassador')).toBeInTheDocument();
    expect(screen.getByText('Technology Community')).toBeInTheDocument();
    expect(screen.getByText('Organized 4 campus sessions')).toBeInTheDocument();
    expect(screen.getByText(/Read-Only · Resume Snapshot/i)).toBeInTheDocument();
    expect(screen.getByText(/Stored per resume version in Resume\.parsed_data/i)).toBeInTheDocument();
    // Leadership card sits outside the editable Save profile form boundary.
    const saveButton = screen.getAllByRole('button', { name: /save profile/i })[0];
    const formEl = saveButton.closest('form');
    expect(formEl).not.toBeNull();
    expect(formEl).not.toContainElement(screen.getByText('Leadership & Positions of Responsibility'));
    expect(screen.queryByDisplayValue('Student Ambassador')).not.toBeInTheDocument();
  });

  it('renders leadership snapshot on ProfilePage from active resume while handling legacy responses without leadership', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/v1/profile')) {
        return Promise.resolve(
          new Response(JSON.stringify(mockProfile), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      if (url.endsWith('/api/v1/resumes')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: 'res-lead-1',
                title: 'Current Resume',
                original_filename: 'candidate_v2.pdf',
                mime_type: 'application/pdf',
                file_size_bytes: 20480,
                version_number: 2,
                is_current: true,
                is_primary: true,
                parent_resume_id: null,
                parse_status: 'completed',
                ocr_required: false,
                extraction_warnings: [],
                created_at: new Date().toISOString(),
                updated_at: new Date().toISOString(),
              },
            ]),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.endsWith('/api/v1/resumes/res-lead-1')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'res-lead-1',
              title: 'Current Resume',
              original_filename: 'candidate_v2.pdf',
              mime_type: 'application/pdf',
              file_size_bytes: 20480,
              version_number: 2,
              is_current: true,
              is_primary: true,
              parent_resume_id: null,
              parse_status: 'completed',
              ocr_required: false,
              extraction_warnings: [],
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
              parsed_data: {
                candidate_name: 'Priya Sharma',
                contact_details: mockProfile.contact_details,
                headline: null,
                summary: null,
                education: mockProfile.education,
                graduation_year: 2025,
                cgpa: '9.1/10',
                programming_languages: ['Python'],
                frameworks: [],
                databases: [],
                ai_ml_skills: [],
                internship_experience: [],
                experience: [],
                projects: [],
                certifications: [],
                achievements: [],
                leadership: [
                  {
                    role: 'Training and Placement Coordinator',
                    organization: 'North Valley College',
                    dates: '2024 - 2025',
                    description: 'Campus placement coordination',
                    bullets: ['Coordinated campus recruitment drives.'],
                  },
                ],
                extraction_provider: 'heuristic',
                warnings: [],
              },
              chunks: [],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <ProfilePage />
      </QueryClientProvider>,
    );

    expect(await screen.findByText('Leadership & Positions of Responsibility')).toBeInTheDocument();
    expect(screen.getByText('Training and Placement Coordinator')).toBeInTheDocument();
    expect(screen.getByText('Coordinated campus recruitment drives.')).toBeInTheDocument();
    expect(screen.getByText('Read-Only · Resume v2')).toBeInTheDocument();
  });

  it('displays leadership role, organization, dates, description, and bullets in ResumesPage extracted preview', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/v1/resumes')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: 'res-lead-2',
                title: 'Resume v3',
                original_filename: 'resume_v3.pdf',
                mime_type: 'application/pdf',
                file_size_bytes: 18000,
                version_number: 3,
                is_current: true,
                is_primary: true,
                parent_resume_id: null,
                parse_status: 'completed',
                ocr_required: false,
                extraction_warnings: [],
                created_at: new Date().toISOString(),
                updated_at: new Date().toISOString(),
              },
            ]),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.endsWith('/api/v1/resumes/res-lead-2')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'res-lead-2',
              title: 'Resume v3',
              original_filename: 'resume_v3.pdf',
              mime_type: 'application/pdf',
              file_size_bytes: 18000,
              version_number: 3,
              is_current: true,
              is_primary: true,
              parent_resume_id: null,
              parse_status: 'completed',
              ocr_required: false,
              extraction_warnings: [],
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
              parsed_data: {
                candidate_name: 'Priya Sharma',
                contact_details: mockProfile.contact_details,
                headline: null,
                summary: null,
                education: mockProfile.education,
                graduation_year: 2025,
                cgpa: '9.1/10',
                programming_languages: ['Python'],
                frameworks: [],
                databases: [],
                ai_ml_skills: [],
                internship_experience: [],
                experience: [],
                projects: [],
                certifications: [],
                achievements: [],
                leadership: [
                  {
                    role: 'Technical Club President',
                    organization: 'Developer Guild',
                    dates: 'Aug 2024 - May 2025',
                    description: 'Mentored student builders',
                    bullets: ['Hosted 6 backend architecture workshops'],
                  },
                ],
                extraction_provider: 'heuristic',
                warnings: [],
              },
              chunks: [],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify(mockProfile), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    });

    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ResumesPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(
      await screen.findByText(/Leadership & Positions of Responsibility \(1\)/i),
    ).toBeInTheDocument();
    expect(screen.getAllByText('Technical Club President').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Developer Guild').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Aug 2024 - May 2025').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Mentored student builders').length).toBeGreaterThanOrEqual(1);
    expect(
      screen.getAllByText('Hosted 6 backend architecture workshops').length,
    ).toBeGreaterThanOrEqual(1);
  });

  it('renders ResumesPage dropzone, version history, and extracted preview', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/v1/resumes')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: 'res-1',
                title: 'Primary Resume',
                original_filename: 'priya_resume.pdf',
                mime_type: 'application/pdf',
                file_size_bytes: 24576,
                version_number: 1,
                is_current: true,
                is_primary: true,
                parent_resume_id: null,
                parse_status: 'completed',
                ocr_required: false,
                extraction_warnings: [],
                created_at: new Date().toISOString(),
                updated_at: new Date().toISOString(),
              },
            ]),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.endsWith('/api/v1/resumes/res-1')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'res-1',
              title: 'Primary Resume',
              original_filename: 'priya_resume.pdf',
              mime_type: 'application/pdf',
              file_size_bytes: 24576,
              version_number: 1,
              is_current: true,
              is_primary: true,
              parent_resume_id: null,
              parse_status: 'completed',
              ocr_required: false,
              extraction_warnings: [],
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
              parsed_data: {
                candidate_name: 'Priya Sharma',
                contact_details: mockProfile.contact_details,
                headline: null,
                summary: null,
                education: mockProfile.education,
                graduation_year: 2025,
                cgpa: '9.1/10',
                programming_languages: ['Python'],
                frameworks: ['FastAPI'],
                databases: ['PostgreSQL'],
                ai_ml_skills: ['RAG'],
                internship_experience: mockProfile.internship_experience,
                experience: [],
                projects: mockProfile.projects,
                certifications: [],
                achievements: [],
                extraction_provider: 'heuristic',
                warnings: [],
              },
              chunks: [
                {
                  id: 'chk-1',
                  resume_id: 'res-1',
                  resume_version: 1,
                  section_name: 'skills',
                  chunk_index: 0,
                  content: '[Technical Skills]\nPython, FastAPI, PostgreSQL, RAG',
                  token_count: 6,
                  chunk_metadata: {},
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify(mockProfile), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    });

    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ResumesPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText('priya_resume.pdf')).toBeInTheDocument();
    expect(await screen.findByText(/Indexed RAG Chunks \(1\)/)).toBeInTheDocument();
    expect(screen.getByText(/Drag and drop your resume here/i)).toBeInTheDocument();
  });

  it('deduplicates concurrent 401 refreshes with HttpOnly cookie credentials and CSRF', async () => {
    document.cookie = 'cp_csrf=csrf-token-1; Path=/';
    let sessionFresh = false;
    let refreshCount = 0;

    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const headers = new Headers(init?.headers);
      expect(init?.credentials).toBe('include');

      if (url.endsWith('/api/v1/auth/refresh')) {
        expect(headers.get('X-CSRF-Token')).toBe('csrf-token-1');
        refreshCount += 1;
        sessionFresh = true;
        document.cookie = 'cp_csrf=csrf-token-2; Path=/';
        return Promise.resolve(
          new Response(
            JSON.stringify({
              authenticated: true,
              token_type: 'cookie',
              expires_in: 1800,
              user: { id: 'u-1', email: 'priya@example.com', full_name: 'Priya Sharma' },
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (!sessionFresh) {
        return Promise.resolve(
          new Response(JSON.stringify({ error: { message: 'Expired' } }), { status: 401 }),
        );
      }
      if (url.endsWith('/api/v1/profile')) {
        return Promise.resolve(new Response(JSON.stringify(mockProfile), { status: 200 }));
      }
      if (url.endsWith('/api/v1/resumes')) {
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const [profile, resumes] = await Promise.all([apiClient.getProfile(), apiClient.listResumes()]);
    expect(profile.full_name).toBe('Priya Sharma');
    expect(resumes).toEqual([]);
    expect(refreshCount).toBe(1);
    expect(getCsrfToken()).toBe('csrf-token-2');
    expect(localStorage.getItem('careerpilot_access_token')).toBeNull();
    expect(localStorage.getItem('careerpilot_refresh_token')).toBeNull();
  });

  it('refreshes 401 responses on resume download and XHR upload with withCredentials and X-CSRF-Token', async () => {
    document.cookie = 'cp_csrf=csrf-dl-1; Path=/';
    let sessionState: 'expired' | 'fresh-1' | 'expired-2' | 'fresh-2' = 'expired';

    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const headers = new Headers(init?.headers);
      expect(init?.credentials).toBe('include');

      if (url.endsWith('/api/v1/auth/refresh')) {
        if (sessionState === 'expired') {
          expect(headers.get('X-CSRF-Token')).toBe('csrf-dl-1');
          sessionState = 'fresh-1';
          document.cookie = 'cp_csrf=csrf-ul-2; Path=/';
        } else {
          expect(headers.get('X-CSRF-Token')).toBe('csrf-ul-2');
          sessionState = 'fresh-2';
          document.cookie = 'cp_csrf=csrf-ul-3; Path=/';
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ authenticated: true, token_type: 'cookie', expires_in: 1800 }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.endsWith('/api/v1/resumes/res-1/download')) {
        if (sessionState === 'fresh-1') {
          return Promise.resolve(new Response('pdf-binary', { status: 200 }));
        }
        return Promise.resolve(new Response('{}', { status: 401 }));
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const blob = await apiClient.downloadResumeBlob('res-1');
    expect(blob.size).toBeGreaterThan(0);

    // Simulate expired access cookie for uploadResumeWithProgress XHR retry
    sessionState = 'expired-2';
    const uploadAttempts: Array<{ withCredentials: boolean; csrf: string | null }> = [];
    class MockXMLHttpRequest {
      status = 0;
      responseText = '';
      withCredentials = false;
      upload: { onprogress: ((e: ProgressEvent) => void) | null } = { onprogress: null };
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      private csrfHeader: string | null = null;

      open() {}
      setRequestHeader(name: string, value: string) {
        if (name === 'X-CSRF-Token') {
          this.csrfHeader = value;
        }
      }
      send() {
        uploadAttempts.push({ withCredentials: this.withCredentials, csrf: this.csrfHeader });
        if (sessionState === 'fresh-2' && this.withCredentials && this.csrfHeader === 'csrf-ul-3') {
          this.status = 201;
          this.responseText = JSON.stringify({
            id: 'res-2',
            title: 'Resume',
            original_filename: 'cv.pdf',
            mime_type: 'application/pdf',
            file_size_bytes: 100,
            version_number: 1,
            is_current: true,
            is_primary: true,
            parent_resume_id: null,
            parse_status: 'completed',
            ocr_required: false,
            extraction_warnings: [],
            created_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
            parsed_data: null,
            chunks: [],
          });
        } else {
          this.status = 401;
          this.responseText = JSON.stringify({
            error: { code: 'AUTHENTICATION_ERROR', message: 'Expired' },
          });
        }
        this.onload?.();
      }
    }

    vi.stubGlobal('XMLHttpRequest', MockXMLHttpRequest);
    const uploaded = await uploadResumeWithProgress(
      new File(['%PDF-1.4'], 'cv.pdf', { type: 'application/pdf' }),
    );
    expect(uploaded.id).toBe('res-2');
    expect(uploadAttempts).toEqual([
      { withCredentials: true, csrf: 'csrf-ul-2' },
      { withCredentials: true, csrf: 'csrf-ul-3' },
    ]);
  });

  it('attaches X-CSRF-Token from cp_csrf cookie on state-changing requests and revokes session on logout', async () => {
    document.cookie = 'cp_csrf=csrf-session-1; Path=/';
    bumpAuthEpoch();

    const logoutCalls: Array<{
      url: string;
      credentials: RequestCredentials | undefined;
      csrf: string | null;
      auth: string | null;
    }> = [];
    const broadcastedPayloads: unknown[] = [];

    class CapturingBroadcastChannel {
      name: string;
      onmessage: ((event: MessageEvent) => void) | null = null;
      constructor(name: string) {
        this.name = name;
      }
      postMessage(data: unknown) {
        broadcastedPayloads.push(data);
      }
      close() {}
    }
    vi.stubGlobal('BroadcastChannel', CapturingBroadcastChannel);

    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const headers = new Headers(init?.headers);
      expect(init?.credentials).toBe('include');

      if (url.endsWith('/api/v1/auth/me')) {
        expect(headers.has('X-CSRF-Token')).toBe(false);
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'u-1',
              email: 'ada@example.com',
              full_name: 'Ada Lovelace',
              role: 'candidate',
              is_active: true,
              is_verified: false,
              created_at: new Date().toISOString(),
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.endsWith('/api/v1/resumes/r-1') && init?.method === 'DELETE') {
        expect(headers.get('X-CSRF-Token')).toBe('csrf-session-1');
        return Promise.resolve(new Response(JSON.stringify({ message: 'Resume deleted' }), { status: 200 }));
      }
      if (url.endsWith('/api/v1/auth/logout')) {
        logoutCalls.push({
          url,
          credentials: init?.credentials,
          csrf: headers.get('X-CSRF-Token'),
          auth: headers.get('Authorization'),
        });
        document.cookie = 'cp_csrf=; Path=/; Max-Age=0';
        return Promise.resolve(
          new Response(JSON.stringify({ message: 'Logged out successfully' }), { status: 200 }),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    function LogoutHarness() {
      const { user, logout } = useAuth();
      return (
        <div>
          <span>{user ? user.email : 'signed-out'}</span>
          <button type="button" onClick={() => void logout()}>
            Trigger Logout
          </button>
        </div>
      );
    }

    render(
      <AuthProvider>
        <LogoutHarness />
      </AuthProvider>,
    );

    expect(await screen.findByText('ada@example.com')).toBeInTheDocument();
    await apiClient.deleteResume('r-1');

    fireEvent.click(screen.getByRole('button', { name: 'Trigger Logout' }));

    await waitFor(() => {
      expect(screen.getByText('signed-out')).toBeInTheDocument();
      expect(logoutCalls).toHaveLength(1);
    });
    expect(logoutCalls[0].credentials).toBe('include');
    expect(logoutCalls[0].csrf).toBe('csrf-session-1');
    expect(logoutCalls[0].auth).toBeNull();
    expect(localStorage.getItem(AUTH_SESSION_EPOCH_KEY)).toBeNull();
    expect(broadcastedPayloads).toContainEqual(expect.objectContaining({ type: 'LOGOUT' }));
    expect(broadcastedPayloads.some((p) => JSON.stringify(p).includes('access_token'))).toBe(false);
    expect(broadcastedPayloads.some((p) => JSON.stringify(p).includes('refresh_token'))).toBe(false);
  });

  it('coordinates simultaneous 401 refresh across two tabs using Web Locks without duplicate refresh calls or raw JWT broadcasts', async () => {
    document.cookie = 'cp_csrf=csrf-tab-1; Path=/';
    bumpAuthEpoch();
    let cookieSessionFresh = false;
    const broadcasted: Array<Record<string, unknown>> = [];

    class TrackingBroadcastChannel {
      onmessage: ((event: MessageEvent) => void) | null = null;
      postMessage(data: Record<string, unknown>) {
        broadcasted.push(data);
      }
      close() {}
    }
    vi.stubGlobal('BroadcastChannel', TrackingBroadcastChannel);

    let lockChain: Promise<unknown> = Promise.resolve();
    vi.stubGlobal('navigator', {
      ...navigator,
      locks: {
        request: async <T,>(_name: string, cb: () => Promise<T>): Promise<T> => {
          const prev = lockChain;
          let release!: () => void;
          lockChain = new Promise<void>((resolve) => {
            release = resolve;
          });
          await prev;
          try {
            return await cb();
          } finally {
            release();
          }
        },
      },
    });

    vi.resetModules();
    const tab1 = await import('./lib/api');
    vi.resetModules();
    const tab2 = await import('./lib/api');
    expect(tab1.getAuthTabId()).not.toBe(tab2.getAuthTabId());

    let refreshCount = 0;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const headers = new Headers(init?.headers);
      expect(init?.credentials).toBe('include');
      if (url.endsWith('/api/v1/auth/refresh')) {
        expect(headers.get('X-CSRF-Token')).toBe('csrf-tab-1');
        refreshCount += 1;
        await new Promise((r) => setTimeout(r, 20));
        cookieSessionFresh = true;
        document.cookie = 'cp_csrf=csrf-tab-2; Path=/';
        return new Response(
          JSON.stringify({ authenticated: true, token_type: 'cookie', expires_in: 1800 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (!cookieSessionFresh) {
        return new Response(JSON.stringify({ error: { message: 'Expired' } }), { status: 401 });
      }
      if (url.endsWith('/api/v1/profile')) {
        return new Response(JSON.stringify(mockProfile), { status: 200 });
      }
      if (url.endsWith('/api/v1/resumes')) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      return new Response('{}', { status: 404 });
    });

    const [profile, resumes] = await Promise.all([
      tab1.apiClient.getProfile(),
      tab2.apiClient.listResumes(),
    ]);

    expect(profile.full_name).toBe('Priya Sharma');
    expect(resumes).toEqual([]);
    expect(refreshCount).toBe(1);
    expect(broadcasted.length).toBeGreaterThanOrEqual(1);
    for (const msg of broadcasted) {
      expect(msg).not.toHaveProperty('tokens');
      expect(msg).not.toHaveProperty('access_token');
      expect(msg).not.toHaveProperty('refresh_token');
    }
  });

  it('falls back to localStorage lease lock across tabs when Web Locks API is unavailable', async () => {
    document.cookie = 'cp_csrf=csrf-fb-1; Path=/';
    bumpAuthEpoch();
    let cookieSessionFresh = false;

    vi.stubGlobal('navigator', {
      ...navigator,
      locks: undefined,
    });

    vi.resetModules();
    const tab1 = await import('./lib/api');
    vi.resetModules();
    const tab2 = await import('./lib/api');

    let refreshCount = 0;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      expect(init?.credentials).toBe('include');
      if (url.endsWith('/api/v1/auth/refresh')) {
        refreshCount += 1;
        await new Promise((r) => setTimeout(r, 25));
        cookieSessionFresh = true;
        document.cookie = 'cp_csrf=csrf-fb-2; Path=/';
        return new Response(
          JSON.stringify({ authenticated: true, token_type: 'cookie', expires_in: 1800 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (!cookieSessionFresh) {
        return new Response(JSON.stringify({ error: { message: 'Expired' } }), { status: 401 });
      }
      if (url.endsWith('/api/v1/profile')) {
        return new Response(JSON.stringify(mockProfile), { status: 200 });
      }
      if (url.endsWith('/api/v1/resumes')) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      return new Response('{}', { status: 404 });
    });

    const [profile, resumes] = await Promise.all([
      tab1.apiClient.getProfile(),
      tab2.apiClient.listResumes(),
    ]);

    expect(profile.full_name).toBe('Priya Sharma');
    expect(resumes).toEqual([]);
    expect(refreshCount).toBe(1);
    localStorage.clear();
  });

  it('synchronizes logout across tabs via BroadcastChannel and storage events', async () => {
    const channelsByName = new Map<string, Set<MockBroadcastChannel>>();
    class MockBroadcastChannel {
      name: string;
      onmessage: ((event: MessageEvent) => void) | null = null;

      constructor(name: string) {
        this.name = name;
        const set = channelsByName.get(name) ?? new Set<MockBroadcastChannel>();
        set.add(this);
        channelsByName.set(name, set);
      }

      postMessage(data: unknown) {
        for (const peer of channelsByName.get(this.name) ?? []) {
          if (peer !== this && peer.onmessage) {
            peer.onmessage(new MessageEvent('message', { data }));
          }
        }
      }

      close() {
        channelsByName.get(this.name)?.delete(this);
      }
    }

    vi.stubGlobal('BroadcastChannel', MockBroadcastChannel);
    document.cookie = 'cp_csrf=csrf-sync-1; Path=/';
    const initialEpoch = bumpAuthEpoch();

    let logoutPostCount = 0;
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/v1/auth/me')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'u-1',
              email: 'ada@example.com',
              full_name: 'Ada Lovelace',
              role: 'candidate',
              is_active: true,
              is_verified: false,
              created_at: new Date().toISOString(),
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.endsWith('/api/v1/auth/logout')) {
        logoutPostCount += 1;
        return Promise.resolve(new Response('{}', { status: 200 }));
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const queryClient = new QueryClient();
    queryClient.setQueryData(['profile'], mockProfile);

    function SessionViewer() {
      const { user } = useAuth();
      return <span>{user ? user.email : 'signed-out'}</span>;
    }

    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <SessionViewer />
        </AuthProvider>
      </QueryClientProvider>,
    );

    expect(await screen.findByText('ada@example.com')).toBeInTheDocument();

    // Simulate another tab broadcasting LOGOUT
    const remoteChannel = new MockBroadcastChannel('careerpilot_auth');
    act(() => {
      remoteChannel.postMessage({ type: 'LOGOUT', sourceTabId: 'remote-tab-123' });
    });

    await waitFor(() => {
      expect(screen.getByText('signed-out')).toBeInTheDocument();
    });
    expect(queryClient.getQueryData(['profile'])).toBeUndefined();
    expect(logoutPostCount).toBe(0);

    // Also ensure storage event clearing session epoch triggers sign-out cleanly
    clearAuthEpoch();
    act(() => {
      window.dispatchEvent(
        new StorageEvent('storage', {
          key: AUTH_SESSION_EPOCH_KEY,
          oldValue: initialEpoch,
          newValue: null,
        }),
      );
    });
    expect(screen.getByText('signed-out')).toBeInTheDocument();
  });

  it('edits all extended ProfileEditor fields without duplicate DOM IDs and preserves metadata on partial updates', async () => {
    const richProfile: CandidateProfile = {
      ...mockProfile,
      headline: 'Senior Backend Engineer',
      work_authorization: 'US Citizen',
      target_roles: ['Staff Backend Engineer'],
      desired_salary_min: 140000,
      desired_salary_currency: 'USD',
      contact_details: {
        ...mockProfile.contact_details,
        portfolio: 'https://priya.dev',
      },
      education: [
        {
          institution: 'NIT',
          degree: 'B.Tech',
          field_of_study: 'CS',
          graduation_year: 2025,
          cgpa: '9.1/10',
          location: 'Trichy',
          evidence_text: 'NIT B.Tech CS 9.1',
          source_section: 'education',
        },
        {
          institution: 'Stanford',
          degree: 'MS',
          field_of_study: 'AI',
          graduation_year: 2027,
          cgpa: '4.0/4.0',
          location: 'Palo Alto',
        },
      ],
      experience: [
        {
          company: 'Scale Systems',
          role: 'Backend Engineer',
          start_date: '2025-07',
          end_date: 'Present',
          location: 'Remote',
          is_internship: false,
          bullets: ['Designed distributed rate limiter'],
          evidence_text: 'Scale Systems Backend Engineer',
          source_section: 'experience',
        },
      ],
      certifications: [
        {
          name: 'AWS Solutions Architect',
          issuer: 'Amazon',
          year: '2025',
          evidence_text: 'AWS SA 2025',
          source_section: 'certifications',
        },
      ],
      achievements: [
        {
          title: 'ICPC Regionalist',
          description: 'Top 5% regional finish',
          evidence_text: 'ICPC Regionalist',
          source_section: 'achievements',
        },
      ],
      links: { scholar: 'https://scholar.example.com/priya' },
    };

    const capturedPayloads: Array<Record<string, unknown>> = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/v1/profile') && init?.method === 'PUT') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        capturedPayloads.push(body);
        return Promise.resolve(
          new Response(JSON.stringify({ ...richProfile, ...body }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <ProfileEditor profile={richProfile} />
      </QueryClientProvider>,
    );

    // Every DOM element id must be unique even across repeated Education & Experience rows
    const ids = Array.from(container.querySelectorAll('[id]')).map((el) => el.getAttribute('id'));
    expect(ids.length).toBeGreaterThan(15);
    expect(new Set(ids).size).toBe(ids.length);

    const getControlByLabel = (labelText: string) => {
      const labelEl = Array.from(container.querySelectorAll('label')).find(
        (el) => el.textContent?.trim() === labelText,
      );
      const forId = labelEl?.getAttribute('for');
      const control = forId
        ? container.querySelector(`[id="${forId}"]`)
        : labelEl?.querySelector('input,select,textarea');
      if (!control) throw new Error(`Missing control for label: ${labelText}`);
      return control as HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;
    };

    // Edit new scalar & career preference fields
    fireEvent.change(getControlByLabel('Headline'), {
      target: { value: 'Principal Distributed Systems Engineer' },
    });
    fireEvent.change(getControlByLabel('Portfolio / Website'), {
      target: { value: 'https://priya-systems.dev' },
    });
    fireEvent.change(getControlByLabel('Remote Preference'), {
      target: { value: 'remote' },
    });
    fireEvent.change(getControlByLabel('Target Roles (comma-separated)'), {
      target: { value: 'Principal Engineer, Staff Backend Engineer' },
    });
    fireEvent.change(getControlByLabel('Minimum Desired Salary'), {
      target: { value: '180000' },
    });
    fireEvent.change(getControlByLabel('Salary Currency'), {
      target: { value: 'eur' },
    });

    // Remove the FIRST education item (NIT) and ensure Stanford remains intact (stable keys)
    const removeEduButtons = container.querySelectorAll<HTMLButtonElement>(
      'button[aria-label="Remove education entry"]',
    );
    expect(removeEduButtons).toHaveLength(2);
    fireEvent.click(removeEduButtons[0]);
    expect(screen.queryByDisplayValue('NIT')).not.toBeInTheDocument();
    expect(screen.getByDisplayValue('Stanford')).toBeInTheDocument();

    // Add a new certification and fill it
    fireEvent.click(screen.getByText('Add Certification'));
    const certNameInputs = screen.getAllByLabelText('Certification Name');
    fireEvent.change(certNameInputs[1], { target: { value: 'CKA' } });

    // Edit project link and bullets
    fireEvent.change(getControlByLabel('Project Link'), {
      target: { value: 'https://github.com/priya/careerpilot' },
    });
    fireEvent.change(getControlByLabel('Project Bullets (one per line)'), {
      target: { value: 'Parsed PDF/DOCX cleanly\n\nIndexed chunks in pgvector' },
    });

    const saveButtons = container.querySelectorAll<HTMLButtonElement>('button[type="submit"]');
    expect(saveButtons.length).toBeGreaterThan(0);
    fireEvent.click(saveButtons[0]);

    expect(await screen.findByText('Profile saved to PostgreSQL.')).toBeInTheDocument();

    expect(capturedPayloads).toHaveLength(1);
    const saved = capturedPayloads[0];
    expect(saved.headline).toBe('Principal Distributed Systems Engineer');
    expect(saved.remote_preference).toBe('remote');
    expect(saved.work_authorization).toBe('US Citizen');
    expect(saved.target_roles).toEqual(['Principal Engineer', 'Staff Backend Engineer']);
    expect(saved.desired_salary_min).toBe(180000);
    expect(saved.desired_salary_currency).toBe('EUR');
    expect((saved.contact_details as Record<string, unknown>).portfolio).toBe(
      'https://priya-systems.dev',
    );
    expect(saved.links).toBeUndefined();
    expect((saved.education as Array<Record<string, unknown>>).map((e) => e.institution)).toEqual([
      'Stanford',
    ]);
    expect((saved.experience as Array<Record<string, unknown>>)[0]).toMatchObject({
      company: 'Scale Systems',
      is_internship: false,
      evidence_text: 'Scale Systems Backend Engineer',
      source_section: 'experience',
    });
    expect((saved.certifications as Array<Record<string, unknown>>)[0]).toMatchObject({
      name: 'AWS Solutions Architect',
      evidence_text: 'AWS SA 2025',
    });
    expect((saved.certifications as Array<Record<string, unknown>>)[1]).toMatchObject({
      name: 'CKA',
    });
    expect((saved.achievements as Array<Record<string, unknown>>)[0]).toMatchObject({
      title: 'ICPC Regionalist',
      evidence_text: 'ICPC Regionalist',
    });
    expect((saved.projects as Array<Record<string, unknown>>)[0]).toMatchObject({
      link: 'https://github.com/priya/careerpilot',
      bullets: ['Parsed PDF/DOCX cleanly', 'Indexed chunks in pgvector'],
    });
  });

  it('preserves authenticated state, shows error, and skips tab sync when logout returns 403 or fails on network', async () => {
    document.cookie = 'cp_csrf=csrf-logout-err; Path=/';
    const epoch = bumpAuthEpoch();
    const broadcastedPayloads: unknown[] = [];

    class CapturingBroadcastChannel {
      onmessage: ((event: MessageEvent) => void) | null = null;
      postMessage(data: unknown) {
        broadcastedPayloads.push(data);
      }
      close() {}
    }
    vi.stubGlobal('BroadcastChannel', CapturingBroadcastChannel);

    let logoutMode: '403' | 'network' | '401' = '403';
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/v1/auth/me')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'u-1',
              email: 'ada@example.com',
              full_name: 'Ada Lovelace',
              role: 'candidate',
              is_active: true,
              is_verified: false,
              created_at: new Date().toISOString(),
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.endsWith('/api/v1/auth/logout')) {
        if (logoutMode === '403') {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                error: { code: 'AUTHORIZATION_ERROR', message: 'Invalid or missing CSRF token' },
              }),
              { status: 403, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        if (logoutMode === 'network') {
          return Promise.reject(new TypeError('Failed to fetch'));
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ error: { code: 'AUTHENTICATION_ERROR', message: 'Expired' } }),
            { status: 401, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    function LogoutErrorHarness() {
      const { user, logout, logoutError } = useAuth();
      return (
        <div>
          <span>{user ? user.email : 'signed-out'}</span>
          {logoutError && <div role="alert">{logoutError}</div>}
          <button type="button" onClick={() => void logout()}>
            Sign Out
          </button>
        </div>
      );
    }

    const queryClient = new QueryClient();
    queryClient.setQueryData(['profile'], mockProfile);

    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <LogoutErrorHarness />
        </AuthProvider>
      </QueryClientProvider>,
    );

    expect(await screen.findByText('ada@example.com')).toBeInTheDocument();

    // 1. 403 CSRF rejection preserves auth state, cache, epoch, shows error, and does not sync tabs
    fireEvent.click(screen.getByRole('button', { name: 'Sign Out' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/CSRF|security/i);
    expect(screen.getByText('ada@example.com')).toBeInTheDocument();
    expect(localStorage.getItem(AUTH_SESSION_EPOCH_KEY)).toBe(epoch);
    expect(queryClient.getQueryData(['profile'])).toEqual(mockProfile);
    expect(broadcastedPayloads).toEqual([]);

    // 2. Network error preserves auth state, cache, epoch, shows error, and does not sync tabs
    logoutMode = 'network';
    fireEvent.click(screen.getByRole('button', { name: 'Sign Out' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/network error/i);
    expect(screen.getByText('ada@example.com')).toBeInTheDocument();
    expect(localStorage.getItem(AUTH_SESSION_EPOCH_KEY)).toBe(epoch);
    expect(queryClient.getQueryData(['profile'])).toEqual(mockProfile);
    expect(broadcastedPayloads).toEqual([]);

    // 3. Server 401 (confirmed invalid session + cookie cleanup) completes logout and syncs tabs
    logoutMode = '401';
    fireEvent.click(screen.getByRole('button', { name: 'Sign Out' }));
    await waitFor(() => {
      expect(screen.getByText('signed-out')).toBeInTheDocument();
    });
    expect(localStorage.getItem(AUTH_SESSION_EPOCH_KEY)).toBeNull();
    expect(broadcastedPayloads).toContainEqual(expect.objectContaining({ type: 'LOGOUT' }));
  });

  it('prevents duplicate refresh when one tab exceeds lock wait timeout and renews lock lease while refreshing', async () => {
    document.cookie = 'cp_csrf=csrf-slow-1; Path=/';
    bumpAuthEpoch();

    vi.stubGlobal('navigator', {
      ...navigator,
      locks: undefined,
    });

    vi.resetModules();
    const tab1 = await import('./lib/api');
    vi.resetModules();
    const tab2 = await import('./lib/api');

    // Configure tab1 with short lease (50ms) renewed by heartbeat while refresh runs 220ms,
    // and configure tab2 with waitTimeoutMs (110ms) shorter than tab1's 220ms refresh.
    tab1.configureRefreshLockForTests({ leaseMs: 50, waitTimeoutMs: 400, pollMs: 15, verifyDelayMs: 5 });
    tab2.configureRefreshLockForTests({ leaseMs: 50, waitTimeoutMs: 110, pollMs: 15, verifyDelayMs: 5 });

    let cookieSessionFresh = false;
    let refreshCount = 0;
    const broadcasted: unknown[] = [];

    class CapturingBroadcastChannel {
      onmessage: ((event: MessageEvent) => void) | null = null;
      postMessage(data: unknown) {
        broadcasted.push(data);
      }
      close() {}
    }
    vi.stubGlobal('BroadcastChannel', CapturingBroadcastChannel);

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      expect(init?.credentials).toBe('include');
      if (url.endsWith('/api/v1/auth/refresh')) {
        refreshCount += 1;
        await new Promise((r) => setTimeout(r, 220));
        cookieSessionFresh = true;
        document.cookie = 'cp_csrf=csrf-slow-2; Path=/';
        return new Response(
          JSON.stringify({ authenticated: true, token_type: 'cookie', expires_in: 1800 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (!cookieSessionFresh) {
        return new Response(JSON.stringify({ error: { message: 'Expired' } }), { status: 401 });
      }
      if (url.endsWith('/api/v1/profile')) {
        return new Response(JSON.stringify(mockProfile), { status: 200 });
      }
      if (url.endsWith('/api/v1/resumes')) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      return new Response('{}', { status: 404 });
    });

    const tab1Promise = tab1.apiClient.getProfile();
    await new Promise((r) => setTimeout(r, 15));
    const tab2Promise = tab2.apiClient.listResumes();

    const [tab1Result, tab2Result] = await Promise.allSettled([tab1Promise, tab2Promise]);

    // tab1's lease was renewed past 50ms -> tab1 succeeds; tab2 timed out at 110ms -> NEVER calls /auth/refresh
    expect(tab1Result.status).toBe('fulfilled');
    expect(tab2Result.status).toBe('rejected');
    expect(refreshCount).toBe(1);
    expect(broadcasted.some((msg) => (msg as { type?: string }).type === 'LOGOUT')).toBe(false);
    expect(localStorage.getItem('careerpilot.auth.refresh_lock')).toBeNull();

    // If a tab times out AFTER another tab updated the session epoch, it reuses the refreshed session
    localStorage.setItem(
      'careerpilot.auth.refresh_lock',
      JSON.stringify({ owner: 'other-tab-busy', expiresAt: Date.now() + 5000 }),
    );
    tab2.configureRefreshLockForTests({ leaseMs: 50, waitTimeoutMs: 25, pollMs: 10, verifyDelayMs: 5 });
    const preRequestEpoch = localStorage.getItem(AUTH_SESSION_EPOCH_KEY);
    // Simulate remote tab bumping epoch during tab2's request/wait window
    setTimeout(() => {
      tab1.bumpAuthEpoch();
    }, 10);
    const reused = await tab2.refreshAccessToken(preRequestEpoch);
    expect(reused).toBe(true);
    expect(refreshCount).toBe(1);

    tab1.configureRefreshLockForTests();
    tab2.configureRefreshLockForTests();
  });

  it('preserves resume sync_source on untouched rows and marks edited extracted rows as manual_override', async () => {
    let savedPayload: Record<string, unknown> | null = null;
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/v1/profile') && init?.method === 'PUT') {
        savedPayload = JSON.parse(String(init.body)) as Record<string, unknown>;
        return Promise.resolve(
          new Response(JSON.stringify({ ...mockProfile, ...savedPayload }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const extractedProfile: CandidateProfile = {
      ...mockProfile,
      experience: [
        {
          company: 'Acme Labs',
          role: 'Backend Engineer',
          start_date: '2024-01',
          end_date: '2024-12',
          location: 'Remote',
          is_internship: false,
          employment_type: 'full_time',
          description: null,
          bullets: ['Built APIs'],
          source_resume_id: 'resume-1',
          source_resume_version: 1,
          evidence_text: 'Backend Engineer, Acme Labs',
          source_section: 'EXPERIENCE',
          sync_source: 'resume',
        },
        {
          company: 'Beta Corp',
          role: 'Junior Developer',
          start_date: '2023-06',
          end_date: '2023-12',
          location: 'Remote',
          is_internship: false,
          employment_type: 'full_time',
          description: null,
          bullets: ['Wrote tests'],
          source_resume_id: 'resume-1',
          source_resume_version: 1,
          evidence_text: 'Junior Developer, Beta Corp',
          source_section: 'EXPERIENCE',
          sync_source: 'resume',
        },
      ],
    };

    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <ProfileEditor profile={extractedProfile} />
      </QueryClientProvider>,
    );

    const roleInput = screen.getByDisplayValue('Backend Engineer');
    fireEvent.change(roleInput, { target: { value: 'Senior Backend Engineer' } });
    fireEvent.click(screen.getAllByRole('button', { name: /save profile/i })[0]);

    await waitFor(() => {
      expect(screen.getByText('Profile saved to PostgreSQL.')).toBeInTheDocument();
    });

    expect(savedPayload).not.toBeNull();
    const savedExp = (savedPayload as unknown as { experience: Array<Record<string, unknown>> })
      .experience;
    expect(savedExp).toHaveLength(2);
    expect(savedExp[0].sync_source).toBe('manual_override');
    expect(savedExp[0].source_resume_id).toBe('resume-1');
    expect(savedExp[0].role).toBe('Senior Backend Engineer');
    expect(savedExp[1].sync_source).toBe('resume');
  });

  it('confirms individual resume skills in ProfileEditor without flipping untouched skills', async () => {
    let savedPayload: Record<string, unknown> | null = null;
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/v1/profile') && init?.method === 'PUT') {
        savedPayload = JSON.parse(String(init.body)) as Record<string, unknown>;
        return Promise.resolve(
          new Response(JSON.stringify({ ...mockProfile, ...savedPayload }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const profileWithSkillProv: CandidateProfile = {
      ...mockProfile,
      programming_languages: ['Python', 'Java'],
      skill_provenance: {
        programming_languages: { python: 'resume', java: 'resume' },
      },
    };

    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <ProfileEditor profile={profileWithSkillProv} />
      </QueryClientProvider>,
    );

    const pythonConfirmBtn = screen.getByRole('button', { name: /Python\s+Confirm/i });
    fireEvent.click(pythonConfirmBtn);
    fireEvent.click(screen.getAllByRole('button', { name: /save profile/i })[0]);

    await waitFor(() => {
      expect(screen.getByText('Profile saved to PostgreSQL.')).toBeInTheDocument();
    });

    const savedProv = (
      savedPayload as unknown as { skill_provenance: Record<string, Record<string, string>> }
    ).skill_provenance;
    expect(savedProv.programming_languages.python).toBe('user_confirmed');
    expect(savedProv.programming_languages.java).toBe('resume');
  });
});
