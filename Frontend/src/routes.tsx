import { lazy, Suspense, type ReactNode } from "react";
import { createBrowserRouter, Navigate, Outlet } from "react-router";
import { FullScreenLoader, PublicAuthRoute, RequireAuth } from "./auth/guards";

// The dashboard and each auth screen load on demand.
const Dashboard = lazy(() => import("./App"));
const LoginPage = lazy(() => import("./auth/pages/LoginPage"));
const SignUpPage = lazy(() => import("./auth/pages/SignUpPage"));
const VerifyEmailPage = lazy(() => import("./auth/pages/VerifyEmailPage"));
const OnboardingPage = lazy(() => import("./auth/pages/OnboardingPage"));
const ForgotPasswordPage = lazy(() => import("./auth/pages/ForgotPasswordPage"));
const ResetPasswordPage = lazy(() => import("./auth/pages/ResetPasswordPage"));
const AuthCallbackPage = lazy(() => import("./auth/pages/AuthCallbackPage"));
const SetupPage = lazy(() => import("./setup/SetupPage"));
const LocalAccessPage = lazy(() => import("./setup/LocalAccessPage"));

function Page({ children }: { children: ReactNode }) {
  return <Suspense fallback={<FullScreenLoader />}>{children}</Suspense>;
}

function Root() {
  return <Outlet />;
}

export const router = createBrowserRouter([
  {
    path: "/",
    Component: Root,
    children: [
      { index: true, element: <RequireAuth><Page><Dashboard /></Page></RequireAuth> },
      // First-run setup: providers → Supabase → account / system prompt.
      { path: "setup", element: <Page><SetupPage /></Page> },
      // Local mode (no accounts): pair this browser with the local access token.
      { path: "local-access", element: <Page><LocalAccessPage /></Page> },
      { path: "onboarding", element: <RequireAuth allowOnboarding><Page><OnboardingPage /></Page></RequireAuth> },
      { path: "login", element: <PublicAuthRoute><Page><LoginPage /></Page></PublicAuthRoute> },
      { path: "signup", element: <PublicAuthRoute><Page><SignUpPage /></Page></PublicAuthRoute> },
      { path: "verify-email", element: <PublicAuthRoute><Page><VerifyEmailPage /></Page></PublicAuthRoute> },
      { path: "forgot-password", element: <PublicAuthRoute><Page><ForgotPasswordPage /></Page></PublicAuthRoute> },
      { path: "reset-password", element: <PublicAuthRoute><Page><ResetPasswordPage /></Page></PublicAuthRoute> },
      { path: "auth/callback", element: <PublicAuthRoute><Page><AuthCallbackPage /></Page></PublicAuthRoute> },
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
]);
