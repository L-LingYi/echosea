interface LoadErrorProps {
  retry: () => void;
  stale?: boolean;
}

export function LoadError({ retry, stale }: LoadErrorProps) {
  return (
    <div role="alert" className="surface-card flex items-center justify-between gap-3 rounded-inner px-4 py-2 text-sm">
      <span>{stale ? "刷新失败，暂时显示上次的数据" : "加载失败，请检查网络或服务状态"}</span>
      <button type="button" className="min-h-11 shrink-0 font-medium text-blue-600 dark:text-blue-400" onClick={retry}>
        重试
      </button>
    </div>
  );
}
