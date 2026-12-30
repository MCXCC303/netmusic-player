import { Component, type ErrorInfo, type ReactNode } from 'react';
import { LogoMark } from './Logo';

interface ErrorBoundaryProps {
  children: ReactNode;
}

interface ErrorBoundaryState {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false, message: '' };

  static getDerivedStateFromError(error: unknown): ErrorBoundaryState {
    return {
      hasError: true,
      message: error instanceof Error ? error.message : String(error),
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // Keep the details in the console for debugging; the UI stays bilingual and calm.
    console.error('Midnight Pressing Room crash:', error, info);
  }

  render(): ReactNode {
    if (!this.state.hasError) return this.props.children;
    return (
      <div className="crash" role="alert">
        <div className="crash__card">
          <div className="crash__mark">
            <LogoMark size={56} />
          </div>
          <p className="crash__kicker">ERROR 500 · PRESS JAM</p>
          <h1 className="crash__title">Press jam! · 压片机卡住了！</h1>
          <p className="crash__body">
            The console hit an unexpected error. Reload to get the presses moving again.
            <br />
            控制台遇到意外错误，重新加载即可恢复运转。
          </p>
          {this.state.message ? (
            <pre className="crash__detail">{this.state.message}</pre>
          ) : null}
          <button type="button" className="btn btn--accent" onClick={() => window.location.reload()}>
            Reload console · 重新加载控制台
          </button>
        </div>
      </div>
    );
  }
}
