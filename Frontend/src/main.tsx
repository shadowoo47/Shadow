import React from "react";
import ReactDOM from "react-dom/client";
import { RouterProvider } from "react-router";
import { AuthProvider } from "./auth/AuthProvider";
import { router } from "./routes";
import { SetupProvider } from "./setup/SetupProvider";
import "./index.css";

/** Last-resort boundary: a friendly recovery screen, never a raw error. */
class ErrorBoundary extends React.Component<{ children: React.ReactNode }, { hasError: boolean }> {
  state = { hasError: false };

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch(error: Error, errorInfo: React.ErrorInfo) {
    if (import.meta.env.DEV) console.error("Shadow render error:", error, errorInfo);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="auth-backdrop flex h-[100dvh] w-full flex-col items-center justify-center gap-4 px-6 text-center" role="alert">
          <p className="font-mono text-[11px] uppercase tracking-[0.3em] text-[var(--shadow-cyan)]">Shadow</p>
          <h1 className="text-[20px] font-semibold text-[var(--shadow-text)]">Something went wrong</h1>
          <p className="max-w-md text-[13.5px] leading-relaxed text-[var(--shadow-muted)]">
            The interface hit an unexpected problem. Reloading usually fixes it.
          </p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="mt-2 h-11 cursor-pointer rounded-xl bg-[var(--shadow-cyan)] px-6 text-[14px] font-semibold text-[#05070c] hover:bg-[#6ae9ff]"
          >
            Reload Shadow
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

// Unhandled promise rejections must never surface as raw errors.
window.addEventListener("unhandledrejection", (event) => {
  if (import.meta.env.DEV) console.warn("Unhandled promise rejection:", event.reason);
  event.preventDefault();
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ErrorBoundary>
      {/* Setup status first: it decides how (and whether) anyone signs in. */}
      <SetupProvider>
        <AuthProvider>
          <RouterProvider router={router} />
        </AuthProvider>
      </SetupProvider>
    </ErrorBoundary>
  </React.StrictMode>,
);
