import { Component, type ErrorInfo, type ReactNode } from 'react';

interface Props {
  label?: string;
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

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('UI error boundary caught:', error, info.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    const { label = '界面' } = this.props;
    return (
      <div className="empty" role="alert">
        <p>{label}出现异常：{this.state.error.message || '未知错误'}</p>
        <p style={{ marginTop: 10 }}>
          <button
            type="button"
            className="button"
            onClick={() => this.setState({ error: null })}
          >
            重试
          </button>{' '}
          <button
            type="button"
            className="button"
            onClick={() => window.location.reload()}
          >
            重新加载页面
          </button>
        </p>
      </div>
    );
  }
}
