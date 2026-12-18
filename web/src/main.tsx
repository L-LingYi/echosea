import { Component, StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { App } from "./App";

// Old tabs can request a stale chunk after a deployment.
class ConsoleBoundary extends Component<{ children: ReactNode }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div role="alert" className="flex min-h-[100dvh] flex-col items-center justify-center gap-4 p-6">
        <h1 className="text-xl font-semibold">控制台未能正常显示</h1>
        <p className="text-sm">请检查网络后重新加载。未保存的修改可能会丢失。</p>
        <button className="rounded-full bg-blue-600 px-6 py-3 text-white" onClick={() => location.reload()}>
          重新加载
        </button>
      </div>
    );
  }
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ConsoleBoundary>
      <App />
    </ConsoleBoundary>
  </StrictMode>
);
