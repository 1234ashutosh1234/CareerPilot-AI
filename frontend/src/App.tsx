import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { AppLayout } from './components/layout/AppLayout';
import { AuthProvider } from './features/auth/AuthContext';
import { LoginPage } from './features/auth/LoginPage';
import { ProtectedRoute } from './features/auth/ProtectedRoute';
import { RegisterPage } from './features/auth/RegisterPage';
import { ModulePlaceholderPage } from './features/common/ModulePlaceholderPage';
import { DashboardPage } from './features/dashboard/DashboardPage';
import { ProfilePage } from './features/profile/ProfilePage';
import { ResumesPage } from './features/resumes/ResumesPage';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      retry: 1,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/register" element={<RegisterPage />} />

            <Route element={<ProtectedRoute />}>
              <Route element={<AppLayout />}>
                <Route path="/dashboard" element={<DashboardPage />} />
                <Route path="/profile" element={<ProfilePage />} />
                <Route path="/resumes" element={<ResumesPage />} />
                <Route
                  path="/jobs"
                  element={
                    <ModulePlaceholderPage
                      title="Job Discovery & Matches"
                      phase="Phase 3"
                      description="Browse normalized roles from ATS connectors and inspect explainable hybrid RAG match scorecards."
                    />
                  }
                />
                <Route
                  path="/tailor"
                  element={
                    <ModulePlaceholderPage
                      title="Resume Optimization Studio"
                      phase="Phase 4"
                      description="Tailor resume bullets grounded strictly in your verified career evidence with side-by-side diffs."
                    />
                  }
                />
                <Route
                  path="/outreach"
                  element={
                    <ModulePlaceholderPage
                      title="HR Outreach Approval Queue"
                      phase="Phase 5"
                      description="Review, edit, and explicitly approve personalized recruiter outreach drafts before sending."
                    />
                  }
                />
                <Route
                  path="/applications"
                  element={
                    <ModulePlaceholderPage
                      title="Application Assistant & Tracker"
                      phase="Phase 5"
                      description="Prepare grounded screening question answers and track every application from Saved to Offer."
                    />
                  }
                />
              </Route>
            </Route>

            <Route path="*" element={<Navigate to="/dashboard" replace />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>
  );
}

export default App;
