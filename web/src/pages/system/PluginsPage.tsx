import { useMutation, useQuery } from '@tanstack/react-query';
import { Download, PlugZap, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';

interface PluginInfo {
  name: string;
  version: string;
  description: string;
  timeout_seconds: number;
}

export function PluginsPage() {
  const pluginsQ = useQuery({
    queryKey: ['ops-plugins'],
    queryFn: () => apiFetch<{ loaded_plugins: PluginInfo[] }>('/api/ops/plugins'),
  });

  const reflectionM = useMutation({
    mutationFn: () =>
      apiFetch<{ processed_messages: number; profiles_updated: number; stickers_approved?: number; stickers_rejected?: number }>(
        '/api/ops/reflection/run',
        { method: 'POST', body: '{}' },
      ),
    onSuccess: r => {
      const stk = r.stickers_approved || r.stickers_rejected
        ? `，自动审核表情包 通过 ${r.stickers_approved || 0} / 拒绝 ${r.stickers_rejected || 0}`
        : '';
      toast.success(`离线反思完成：处理 ${r.processed_messages} 条消息，更新画像 ${r.profiles_updated}${stk}`);
    },
    onError: err => toast.error(err instanceof Error ? err.message : '反思执行失败'),
  });

  const exportM = useMutation({
    mutationFn: async () => {
      const res = await fetch('/api/ops/diagnostics/bundle?download=1', { credentials: 'same-origin' });
      if (!res.ok) throw new Error('诊断包导出失败');
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'echosea_diagnostics_v2.1.0.json';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    },
    onSuccess: () => toast.success('已导出全脱敏系统诊断包 (echosea_diagnostics_v2.1.0.json)'),
    onError: err => toast.error(err instanceof Error ? err.message : '导出失败'),
  });

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
          插件生态与诊断工具
        </h1>
        <p className="text-xs text-[var(--text-muted)]">
          查看挂载的事件总线插件、手动触发夜间离线反思引擎，或一键导出零敏感信息的脱敏排障诊断包
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <SectionCard
          title="手动触发离线反思"
          description="对近期群聊与私聊消息进行画像提炼、黑话识别与待审表情包自动清理"
        >
          <Button loading={reflectionM.isPending} onClick={() => reflectionM.mutate()}>
            <Sparkles className="h-4 w-4" />
            立即执行反思周期
          </Button>
        </SectionCard>

        <SectionCard
          title="一键导出脱敏诊断包"
          description="自动剥离密钥、密码、QQ 隐私与原始聊天正文，仅保留延迟分布、槽位健康与统计指标"
        >
          <Button variant="secondary" loading={exportM.isPending} onClick={() => exportM.mutate()}>
            <Download className="h-4 w-4" />
            下载诊断包 JSON
          </Button>
        </SectionCard>
      </div>

      <SectionCard
        title="已加载插件 (PluginEventBus)"
        isLoading={pluginsQ.isLoading}
        isError={pluginsQ.isError}
        error={pluginsQ.error}
        onRetry={() => pluginsQ.refetch()}
      >
        {!pluginsQ.data?.loaded_plugins?.length ? (
          <EmptyState icon={<PlugZap className="h-6 w-6" />} title="暂无已加载插件" />
        ) : (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {pluginsQ.data.loaded_plugins.map(p => (
              <div key={p.name} className="data-guardrail rounded-xl border border-[var(--border-subtle)] p-4 space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-semibold text-[var(--text-primary)]">{p.name}</span>
                  <div className="flex items-center gap-1.5">
                    <Badge variant="info">v{p.version}</Badge>
                    <Badge variant="neutral">超时 {p.timeout_seconds}s</Badge>
                  </div>
                </div>
                <p className="text-xs text-[var(--text-secondary)]">{p.description}</p>
              </div>
            ))}
          </div>
        )}
      </SectionCard>
    </div>
  );
}
