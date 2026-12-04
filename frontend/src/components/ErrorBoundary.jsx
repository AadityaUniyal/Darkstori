import React from 'react';

/**
 * Last-resort screen. Styled with the semantic Tailwind classes so it reads in
 * day and night mode even when the rest of the app has failed to render.
 */
export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  componentDidCatch(error, errorInfo) {
    console.error('ErrorBoundary caught an error', error, errorInfo);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div role="alert" className="flex min-h-screen items-center justify-center bg-background p-6 text-foreground">
          <div className="w-full max-w-lg border border-foreground bg-card shadow-label">
            <div className="border-b border-foreground px-6 py-4">
              <p className="eyebrow !text-coral-600 dark:!text-coral-400">Error</p>
              <h1 className="mt-1 font-sign text-5xl font-black uppercase leading-[0.9]">Something went wrong</h1>
            </div>
            <div className="px-6 py-5">
              <p className="text-sm leading-relaxed text-muted-foreground">
                The page hit an unexpected error. Nothing was applied or recorded by this error. Reload to try again.
              </p>
              {this.state.error?.message && (
                <p className="mt-4 border-l-2 border-coral-500 pl-3 font-mono text-[11px] text-muted-foreground">{String(this.state.error.message)}</p>
              )}
            </div>
            <div className="flex justify-end border-t border-dashed border-foreground/40 px-6 py-4">
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="inline-flex h-10 items-center border border-foreground bg-foreground px-4 text-[13px] font-semibold text-background shadow-label-sm transition-all duration-150 hover:-translate-x-px hover:-translate-y-px hover:shadow-label"
              >
                Reload Darkstori
              </button>
            </div>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
