import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './styles.css';

class ErrorBoundary extends React.Component<React.PropsWithChildren, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (this.state.failed) return <main className="p-10 text-slate-100">
      <h1 className="text-2xl font-semibold">Something went wrong</h1>
      <button className="mt-4 rounded bg-emerald-400 px-4 py-2 text-slate-950" onClick={() => window.location.reload()}>Reload application</button>
    </main>;
    return this.props.children;
  }
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><ErrorBoundary><App /></ErrorBoundary></React.StrictMode>,
);
