import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Edit3, Plus, RotateCcw, SlidersHorizontal } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input, NativeSelect } from '@/components/ui/FormControls';
import { ConfirmAlertDialog, Dialog } from '@/components/ui/Overlays';

interface ConfigRow {
  id: number;
  scope_type: 'global' | 'group' | 'user';
  scope_id: string;
  config_json: Record<string, unknown>;
}

const INTERNAL_SCOPES = new Set(['backup_target', 'auto_update', 'dashboard_latency']);

export function RuntimePage() {
  const qc = useQueryClient();
  const [modalOpen, setModalOpen] = useState(false);
  const [scopeType, setScopeType] = useState<'global' | 'group' | 'user'>('global');
  const [scopeId, setScopeId] = useState('default');
  const [softThreshold, setSoftThreshold] = useState('0.78');
  const [deleteTarget, setDeleteTarget] = useState<ConfigRow | null>(null);

  const query = useQuery({
    queryKey: ['persona-configs'],
    queryFn: () => apiFetch<ConfigRow[]>('/api/persona/configs'),
  });

  const saveMutation = useMutation({
    mutationFn: () => {
      const thr = parseFloat(softThreshold);
      if (Number.isNaN(thr) || thr < 0 || thr > 1) {
        throw new Error('软切入阈值必须在 0.0 到 1.0 之间');
      }
      return apiFetch('/api/persona/configs', {
        method: 'PUT',
        body: JSON.stringify({
          scope_type: scopeType,
          scope_id: scopeType === 'global' ? 'default' : scopeId.trim(),
          config_json: { soft_entry_threshold: thr },
        }),
      });
    },
    onSuccess: () => {
      toast.success('群聊策略参数已热生效');
      setModalOpen(false);
      qc.invalidateQueries({ queryKey: ['persona-configs'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '保存失败'),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => apiFetch(`/api/persona/configs/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      toast.success('已删除该覆盖配置，恢复继承全局默认');
      setDeleteTarget(null);
      qc.invalidateQueries({ queryKey: ['persona-configs'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '删除失败'),
  });

  const rows = (query.data || []).filter(r => !(r.scope_type === 'global' && INTERNAL_SCOPES.has(r.scope_id)));

  const openEdit = (r?: ConfigRow) => {
    if (r) {
      setScopeType(r.scope_type);
      setScopeId(r.scope_id);
      setSoftThreshold(String(r.config_json?.soft_entry_threshold ?? '0.78'));
    } else {
      setScopeType('group');
      setScopeId('');
      setSoftThreshold('0.78');
    }
    setModalOpen(true);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
            群聊运行策略配置
          </h1>
          <p className="text-xs text-[var(--text-muted)]">
            全局默认与按群/用户维度的降权软切入阈值配置；删除群覆盖即可一键恢复继承全局默认
          </p>
        </div>
        <Button onClick={() => openEdit()}>
          <Plus className="h-4 w-4" />
          新增群 / 用户覆盖
        </Button>
      </div>

      <SectionCard
        title="已生效的策略层级表"
        guardrail
        isLoading={query.isLoading}
        isError={query.isError}
        error={query.error}
        onRetry={() => query.refetch()}
      >
        {!rows.length ? (
          <EmptyState
            icon={<SlidersHorizontal className="h-6 w-6" />}
            title="当前全部使用内置默认阈值 (0.78)"
            action={<Button size="sm" onClick={() => openEdit()}>设置全局或单群阈值</Button>}
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--border-strong)] font-mono text-[11px] text-[var(--text-muted)]">
                  <th className="py-2 pr-4">作用域</th>
                  <th className="py-2 pr-4">目标 ID</th>
                  <th className="py-2 pr-4">软切入阈值</th>
                  <th className="py-2 pr-4">完整参数</th>
                  <th className="py-2 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {rows.map(r => (
                  <tr key={r.id}>
                    <td className="py-2.5 pr-4">
                      <Badge variant={r.scope_type === 'global' ? 'accent' : 'info'}>
                        {r.scope_type === 'global' ? '全局默认' : r.scope_type === 'group' ? '指定群聊' : '指定用户'}
                      </Badge>
                    </td>
                    <td className="py-2.5 pr-4 font-mono font-semibold text-[var(--text-primary)]">
                      {r.scope_id}
                    </td>
                    <td className="py-2.5 pr-4 font-mono">
                      {String(r.config_json?.soft_entry_threshold ?? '-')}
                    </td>
                    <td className="py-2.5 pr-4 font-mono text-[11px] text-[var(--text-muted)]">
                      {JSON.stringify(r.config_json)}
                    </td>
                    <td className="py-2.5 text-right">
                      <div className="inline-flex gap-1.5">
                        <Button size="sm" variant="outline" onClick={() => openEdit(r)}>
                          <Edit3 className="h-3.5 w-3.5" />
                          修改
                        </Button>
                        <Button size="sm" variant="danger" onClick={() => setDeleteTarget(r)}>
                          <RotateCcw className="h-3.5 w-3.5" />
                          恢复默认
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>

      <Dialog
        open={modalOpen}
        onOpenChange={setModalOpen}
        title="配置群聊运行参数"
        description="值越低代表越积极在群内主动接话（建议范围 0.65 – 0.85）"
      >
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Field label="作用范围">
              <NativeSelect value={scopeType} onChange={e => setScopeType(e.target.value as 'global' | 'group' | 'user')}>
                <option value="global">全局默认 (global)</option>
                <option value="group">指定群聊 (group)</option>
                <option value="user">指定用户 (user)</option>
              </NativeSelect>
            </Field>
            <Field label="目标 ID">
              <Input
                value={scopeType === 'global' ? 'default' : scopeId}
                disabled={scopeType === 'global'}
                onChange={e => setScopeId(e.target.value)}
                placeholder="群号或 QQ 号"
              />
            </Field>
          </div>
          <Field label="软切入阈值 (soft_entry_threshold)">
            <Input
              type="number"
              step="0.01"
              min="0"
              max="1"
              value={softThreshold}
              onChange={e => setSoftThreshold(e.target.value)}
            />
          </Field>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setModalOpen(false)}>取消</Button>
            <Button loading={saveMutation.isPending} onClick={() => saveMutation.mutate()}>保存并热生效</Button>
          </div>
        </div>
      </Dialog>

      <ConfirmAlertDialog
        open={Boolean(deleteTarget)}
        onOpenChange={v => { if (!v) setDeleteTarget(null); }}
        title="确认删除此策略配置？"
        description={
          deleteTarget
            ? `删除 ${deleteTarget.scope_type}:${deleteTarget.scope_id} 的覆盖配置后，将立即恢复继承上一层/系统默认参数。`
            : ''
        }
        confirmLabel="确认恢复默认"
        isPending={deleteMutation.isPending}
        onConfirm={() => { if (deleteTarget) deleteMutation.mutate(deleteTarget.id); }}
      />
    </div>
  );
}
