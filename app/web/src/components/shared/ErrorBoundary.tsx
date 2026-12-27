import { Component, type ErrorInfo, type ReactNode } from 'react';
import { lt } from '@/lib/i18n';

/**
 * Reliability 2026-12-20: before this boundary, ONE screen's render crash
 * (e.g. an undefined STATUS_CHIP entry) unmounted the WHOLE React tree —
 * the user saw a blank page with no recovery but a manual reload. The
 * boundary contains the crash to the routed content: the app shell stays
 * interactive and the user gets an honest German message + a reload
 * action. An uncaught crash also leaves breadcrumbs in the console for
 * support.
 */
interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // Breadcrumb for support/ops — keep on the console, never sent to a
    // third party from the client.
    console.error('[Certus] render crash contained by ErrorBoundary:', error, info.componentStack);
  }

  private reset = (): void => {
    this.setState({ error: null });
  };

  private reload = (): void => {
    window.location.reload();
  };

  render(): ReactNode {
    if (this.state.error) {
      return (
        <div
          role="alert"
          className="flex min-h-[60vh] flex-col items-center justify-center gap-4 p-8 text-center"
        >
          <h2 className="text-lg font-semibold text-ink-1">
            {lt('Dieser Bildschirm konnte nicht geladen werden', 'This screen could not be loaded')}
          </h2>
          <p className="max-w-md text-sm text-ink-2">
            {lt(
              'Ein unerwarteter Fehler ist aufgetreten. Ihre Daten sind gespeichert; die übrige Anwendung funktioniert weiterhin. Versuchen Sie es erneut oder laden Sie die Seite neu.',
              'Something went wrong. Your data is saved and the rest of the app still works. Try again or reload the page.',
            )}
          </p>
          <div className="flex gap-3">
            <button
              type="button"
              onClick={this.reset}
              className="rounded-md border border-border-1 px-4 py-2 text-sm font-medium text-ink-1 hover:bg-surface-2"
            >
              {lt('Erneut versuchen', 'Try again')}
            </button>
            <button
              type="button"
              onClick={this.reload}
              className="rounded-md bg-brand-1 px-4 py-2 text-sm font-medium text-white hover:opacity-90"
            >
              {lt('Seite neu laden', 'Reload page')}
            </button>
          </div>
          <details className="max-w-lg text-left">
            <summary className="cursor-pointer text-xs text-ink-3">
              {lt('Technische Details', 'Technical details')}
            </summary>
            <pre className="mt-2 overflow-x-auto rounded bg-surface-2 p-3 text-xs text-ink-3">
              {String(this.state.error?.message ?? this.state.error)}
            </pre>
          </details>
        </div>
      );
    }
    return this.props.children;
  }
}
