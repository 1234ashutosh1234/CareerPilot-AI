import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { AuthProvider, useAuth } from './features/auth/AuthContext';
import { ProfileEditor } from './features/profile/ProfileEditor';
import { ResumesPage } from './features/resumes/ResumesPage';
import { apiClient, tokenStorage, uploadResumeWithProgress } from './lib/api';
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
    tokenStorage.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('renders login page for unauthenticated visitors', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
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

    render(<App />);
    expect(await screen.findByText('CareerPilot AI')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /sign in/i })).toBeInTheDocument();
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

  it('deduplicates concurrent 401 refreshes and updates stored tokens', async () => {
    tokenStorage.setTokens({
      access_token: 'expired-access',
      refresh_token: 'refresh-1',
      token_type: 'bearer',
      expires_in: 1800,
    });

    let refreshCount = 0;
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const headers = new Headers(init?.headers);
      const auth = headers.get('Authorization');

      if (url.endsWith('/api/v1/auth/refresh')) {
        refreshCount += 1;
        return Promise.resolve(
          new Response(
            JSON.stringify({
              access_token: 'fresh-access',
              refresh_token: 'refresh-2',
              token_type: 'bearer',
              expires_in: 1800,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (auth !== 'Bearer fresh-access') {
        return Promise.resolve(new Response(JSON.stringify({ error: { message: 'Expired' } }), { status: 401 }));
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
    expect(tokenStorage.getAccessToken()).toBe('fresh-access');
    expect(tokenStorage.getRefreshToken()).toBe('refresh-2');
  });

  it('refreshes 401 responses on resume download and XHR upload', async () => {
    tokenStorage.setTokens({
      access_token: 'expired-access',
      refresh_token: 'refresh-1',
      token_type: 'bearer',
      expires_in: 1800,
    });

    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const headers = new Headers(init?.headers);
      if (url.endsWith('/api/v1/auth/refresh')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              access_token: 'fresh-access',
              refresh_token: 'refresh-2',
              token_type: 'bearer',
              expires_in: 1800,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.endsWith('/api/v1/resumes/res-1/download')) {
        if (headers.get('Authorization') === 'Bearer fresh-access') {
          return Promise.resolve(new Response('pdf-binary', { status: 200 }));
        }
        return Promise.resolve(new Response('{}', { status: 401 }));
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const blob = await apiClient.downloadResumeBlob('res-1');
    expect(blob.size).toBeGreaterThan(0);
    expect(tokenStorage.getRefreshToken()).toBe('refresh-2');

    // Now simulate an expired access token for uploadResumeWithProgress XHR retry
    tokenStorage.setTokens({
      access_token: 'expired-access-2',
      refresh_token: 'refresh-2',
      token_type: 'bearer',
      expires_in: 1800,
    });

    const uploadCalls: string[] = [];
    class MockXMLHttpRequest {
      status = 0;
      responseText = '';
      upload: { onprogress: ((e: ProgressEvent) => void) | null } = { onprogress: null };
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      private authHeader = '';

      open() {}
      setRequestHeader(name: string, value: string) {
        if (name === 'Authorization') {
          this.authHeader = value;
        }
      }
      send() {
        uploadCalls.push(this.authHeader);
        if (this.authHeader === 'Bearer fresh-access') {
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
          this.responseText = JSON.stringify({ error: { code: 'AUTHENTICATION_ERROR', message: 'Expired' } });
        }
        this.onload?.();
      }
    }

    vi.stubGlobal('XMLHttpRequest', MockXMLHttpRequest);
    const uploaded = await uploadResumeWithProgress(
      new File(['%PDF-1.4'], 'cv.pdf', { type: 'application/pdf' }),
    );
    expect(uploaded.id).toBe('res-2');
    expect(uploadCalls).toEqual(['Bearer expired-access-2', 'Bearer fresh-access']);
  });

  it('revokes server session via POST /api/v1/auth/logout when logging out', async () => {
    tokenStorage.setTokens({
      access_token: 'active-access',
      refresh_token: 'active-refresh',
      token_type: 'bearer',
      expires_in: 1800,
    });

    const logoutCalls: Array<{ url: string; body: string | null; auth: string | null }> = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const headers = new Headers(init?.headers);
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
        logoutCalls.push({
          url,
          body: typeof init?.body === 'string' ? init.body : null,
          auth: headers.get('Authorization'),
        });
        return Promise.resolve(new Response(JSON.stringify({ message: 'Logged out successfully' }), { status: 200 }));
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    function LogoutHarness() {
      const { user, logout } = useAuth();
      return (
        <div>
          <span>{user ? user.email : 'signed-out'}</span>
          <button type="button" onClick={logout}>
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
    fireEvent.click(screen.getByRole('button', { name: 'Trigger Logout' }));

    await waitFor(() => {
      expect(screen.getByText('signed-out')).toBeInTheDocument();
      expect(logoutCalls).toHaveLength(1);
    });
    expect(logoutCalls[0].auth).toBe('Bearer active-access');
    expect(logoutCalls[0].body).toBe(JSON.stringify({ refresh_token: 'active-refresh' }));
    expect(tokenStorage.getAccessToken()).toBeNull();
    expect(tokenStorage.getRefreshToken()).toBeNull();
  });
});
