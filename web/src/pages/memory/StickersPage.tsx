import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Download, Edit3, Plus, Search, Smile, Sparkles, Trash2, Upload } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch, apiFetchWithTotal } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input, NativeSelect, Textarea } from '@/components/ui/FormControls';
import { ConfirmAlertDialog, Dialog, SlideOverSheet } from '@/components/ui/Overlays';
import { STATUS_LABELS, cn, safeExternalUrl } from '@/lib/utils';

interface StickerItem {
  id: number;
  phash: string;
  source_url: string;
  emotion_tags: string[];
  context_hint: string;
  appearance_count: number;
  positive_reactions: number;
  status: 'pending' | 'approved' | 'rejected';
}

interface PresetItem {
  id?: string;
  preset_id?: string;
  name: string;
  description: string;
  repo_url?: string;
  format_hint?: string;
}

export function StickersPage() {
  const qc = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<string>('');
  const [q, setQ] = useState('');
  const [offset, setOffset] = useState(0);
  const limit = 24;

  const [editing, setEditing] = useState<StickerItem | null>(null);
  const [editTags, setEditTags] = useState('');
  const [editHint, setEditHint] = useState('');
  const [editStatus, setEditStatus] = useState<'pending' | 'approved' | 'rejected'>('approved');

  const [importOpen, setImportOpen] = useState(false);
  const [importText, setImportText] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [presetLimit, setPresetLimit] = useState('80');
  const [presetsOpen, setPresetsOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<StickerItem | null>(null);

  const params = useMemo(() => {
    const sp = new URLSearchParams();
    sp.set('limit', String(limit));
    sp.set('offset', String(offset));
    if (statusFilter) sp.set('status', statusFilter);
    if (q.trim()) sp.set('q', q.trim());
    return sp.toString();
  }, [limit, offset, statusFilter, q]);

  const listQ = useQuery({
    queryKey: ['stickers', params],
    queryFn: () => apiFetchWithTotal<StickerItem[]>(`/api/stickers?${params}`),
  });

  const presetsQ = useQuery({
    queryKey: ['sticker-presets'],
    queryFn: () => apiFetch<PresetItem[]>('/api/stickers/presets'),
    enabled: presetsOpen,
  });

  const patchM = useMutation({
    mutationFn: ({ id, body }: { id: number; body: Record<string, unknown> }) =>
      apiFetch(`/api/stickers/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
    onSuccess: () => {
      toast.success('表情包信息已更新');
      setEditing(null);
      qc.invalidateQueries({ queryKey: ['stickers'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '保存失败'),
  });

  const autoTagM = useMutation({
    mutationFn: (id: number) =>
      apiFetch<{ emotion_tags: string[] }>(`/api/stickers/${id}/auto-tag`, { method: 'POST', body: '{}' }),
    onSuccess: r => {
      toast.success(`AI 理解打标完成：${(r.emotion_tags || []).join(' / ')}`);
      qc.invalidateQueries({ queryKey: ['stickers'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '打标失败'),
  });

  const delM = useMutation({
    mutationFn: (id: number) => apiFetch(`/api/stickers/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      toast.success('已删除该表情包');
      setDeleteTarget(null);
      qc.invalidateQueries({ queryKey: ['stickers'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '删除失败'),
  });

  const importUrlM = useMutation({
    mutationFn: () => {
      const items = importText
        .split('\n')
        .map(l => l.trim())
        .filter(Boolean)
        .map(l => {
          const [url, tags, hint] = l.split('|');
          return {
            source_url: (url || '').trim(),
            emotion_tags: (tags || 'fun').split(',').map(x => x.trim()).filter(Boolean),
            context_hint: (hint || '').trim(),
          };
        });
      return apiFetch<{ imported_count: number }>('/api/stickers/import', {
        method: 'POST',
        body: JSON.stringify({ items }),
      });
    },
    onSuccess: r => {
      toast.success(`已批量导入 ${r.imported_count} 张表情包`);
      setImportOpen(false);
      setImportText('');
      qc.invalidateQueries({ queryKey: ['stickers'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '导入失败'),
  });

  const uploadDatasetM = useMutation({
    mutationFn: async () => {
      if (!uploadFile) throw new Error('请先选择 JSON / JSONL 文件');
      const content = await uploadFile.text();
      return apiFetch<{ imported_count: number; skipped_duplicates: number }>('/api/stickers/presets/upload', {
        method: 'POST',
        body: JSON.stringify({ filename: uploadFile.name, content, limit: parseInt(presetLimit, 10) || 80 }),
      });
    },
    onSuccess: r => {
      toast.success(`文件导入完成：新增 ${r.imported_count} 张，跳过重复 ${r.skipped_duplicates} 张`);
      setUploadFile(null);
      qc.invalidateQueries({ queryKey: ['stickers'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '上传导入失败'),
  });

  const importPresetM = useMutation({
    mutationFn: (presetId: string) =>
      apiFetch<{ imported_count: number }>('/api/stickers/presets/import', {
        method: 'POST',
        body: JSON.stringify({ preset_id: presetId, limit: parseInt(presetLimit, 10) || 80 }),
      }),
    onSuccess: r => {
      toast.success(`预设库拉取完成：导入 ${r.imported_count} 张`);
      setPresetsOpen(false);
      qc.invalidateQueries({ queryKey: ['stickers'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '预设拉取失败'),
  });

  const openEdit = (s: StickerItem) => {
    setEditing(s);
    setEditTags((s.emotion_tags || []).join(', '));
    setEditHint(s.context_hint || '');
    setEditStatus(s.status);
  };

  const total = listQ.data?.total || 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
            表情包图库与审核
          </h1>
          <p className="text-xs text-[var(--text-muted)]">
            按状态筛选、搜索标签与语境、手工编辑或一键 AI 理解打标，并支持社区预设表情库导入
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" onClick={() => setPresetsOpen(true)}>
            <Download className="h-3.5 w-3.5" />
            开源预设图库
          </Button>
          <Button size="sm" onClick={() => setImportOpen(true)}>
            <Plus className="h-3.5 w-3.5" />
            批量导入 / 上传
          </Button>
        </div>
      </div>

      {/* Filter Bar */}
      <SectionCard
        title={`图库资产（共 ${total} 张）`}
        isLoading={listQ.isLoading}
        isError={listQ.isError}
        error={listQ.error}
        onRetry={() => listQ.refetch()}
        actions={
          <div className="flex items-center gap-2">
            <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>上一页</Button>
            <Button size="sm" variant="outline" disabled={offset + limit >= total} onClick={() => setOffset(offset + limit)}>下一页</Button>
          </div>
        }
      >
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap gap-1 rounded-xl border border-[var(--border-subtle)] p-1">
            {[
              ['', '全部'],
              ['pending', '待审'],
              ['approved', '已启用'],
              ['rejected', '已拒绝'],
            ].map(([val, lbl]) => (
              <button
                key={val}
                type="button"
                onClick={() => { setStatusFilter(val); setOffset(0); }}
                className={cn(
                  'rounded-lg px-3 py-1 text-xs font-medium cursor-pointer transition-colors',
                  statusFilter === val
                    ? 'bg-[var(--accent)] text-white'
                    : 'text-[var(--text-secondary)] hover:bg-black/5 dark:hover:bg-white/5',
                )}
              >
                {lbl}
              </button>
            ))}
          </div>
          <div className="relative w-full sm:w-64">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
            <Input
              value={q}
              onChange={e => { setQ(e.target.value); setOffset(0); }}
              placeholder="搜情绪标签或使用语境..."
              className="pl-8"
            />
          </div>
        </div>

        {!listQ.data?.items?.length ? (
          <EmptyState icon={<Smile className="h-6 w-6" />} title="暂无匹配的表情包资产" />
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {listQ.data.items.map(s => {
              const stVar = s.status === 'approved' ? 'ok' : s.status === 'rejected' ? 'err' : 'warn';
              return (
                <div key={s.id} className="data-guardrail flex flex-col overflow-hidden rounded-xl border border-[var(--border-subtle)]">
                  <div className="flex h-36 items-center justify-center bg-black/5 dark:bg-white/5 p-2">
                    <img
                      src={`/api/stickers/${s.id}/image`}
                      alt="sticker"
                      loading="lazy"
                      className="max-h-full max-w-full rounded object-contain"
                      onError={e => {
                        const fallback = safeExternalUrl(s.source_url);
                        if (fallback && e.currentTarget.dataset.fb !== '1') {
                          e.currentTarget.dataset.fb = '1';
                          e.currentTarget.src = fallback;
                        } else {
                          e.currentTarget.style.display = 'none';
                        }
                      }}
                    />
                  </div>
                  <div className="flex flex-1 flex-col gap-2 p-3 text-xs">
                    <div className="flex items-center justify-between">
                      <Badge variant={stVar}>{STATUS_LABELS[s.status] || s.status}</Badge>
                      <span className="font-mono text-[11px] text-[var(--text-muted)]">
                        出现 {s.appearance_count} · 赞 {s.positive_reactions}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {(s.emotion_tags || []).length
                        ? s.emotion_tags.map(t => <Badge key={t} variant="info">{t}</Badge>)
                        : <Badge variant="warn">未打标</Badge>}
                    </div>
                    <p className="line-clamp-2 text-[var(--text-secondary)]">
                      {s.context_hint || '暂无语境说明'}
                    </p>
                    <div className="mt-auto flex flex-wrap gap-1.5 border-t border-[var(--border-subtle)] pt-2">
                      <Button
                        size="sm"
                        variant="secondary"
                        loading={autoTagM.isPending && autoTagM.variables === s.id}
                        onClick={() => autoTagM.mutate(s.id)}
                      >
                        <Sparkles className="h-3 w-3" />
                        AI 打标
                      </Button>
                      <Button size="sm" variant="outline" onClick={() => openEdit(s)}>
                        <Edit3 className="h-3 w-3" />
                        改标
                      </Button>
                      {s.status !== 'approved' && (
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={() => patchM.mutate({ id: s.id, body: { status: 'approved' } })}
                        >
                          <Check className="h-3 w-3" />
                        </Button>
                      )}
                      <Button size="sm" variant="danger" onClick={() => setDeleteTarget(s)}>
                        <Trash2 className="h-3 w-3" />
                      </Button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </SectionCard>

      {/* Edit Sticker Sheet */}
      <SlideOverSheet
        open={Boolean(editing)}
        onOpenChange={v => { if (!v) setEditing(null); }}
        title={`编辑表情包 #${editing?.id || ''}`}
      >
        {editing && (
          <div className="space-y-4">
            <Field label="审核状态">
              <NativeSelect value={editStatus} onChange={e => setEditStatus(e.target.value as StickerItem['status'])}>
                <option value="approved">已启用 (approved)</option>
                <option value="pending">待审核 (pending)</option>
                <option value="rejected">已拒绝 (rejected)</option>
              </NativeSelect>
            </Field>
            <Field label="情绪标签（逗号分隔）">
              <Input value={editTags} onChange={e => setEditTags(e.target.value)} placeholder="开心, 贴贴, 偷笑" />
            </Field>
            <Field label="适用语境提示">
              <Textarea rows={3} value={editHint} onChange={e => setEditHint(e.target.value)} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setEditing(null)}>取消</Button>
              <Button
                loading={patchM.isPending}
                onClick={() =>
                  patchM.mutate({
                    id: editing.id,
                    body: {
                      status: editStatus,
                      emotion_tags: editTags.split(/[,，]/).map(x => x.trim()).filter(Boolean),
                      context_hint: editHint.trim(),
                    },
                  })
                }
              >
                保存修改
              </Button>
            </div>
          </div>
        )}
      </SlideOverSheet>

      {/* Import / Upload Dialog */}
      <Dialog open={importOpen} onOpenChange={setImportOpen} title="批量导入表情包" description="支持粘贴 URL 列表或直接上传本地 JSON / JSONL 数据集">
        <div className="space-y-5">
          <div className="space-y-2">
            <Field label="文本批量导入（每行一条：URL | 标签1,标签2 | 语境说明）">
              <Textarea rows={4} value={importText} onChange={e => setImportText(e.target.value)} placeholder="https://example.com/a.gif | 开心,偷笑 | 群友讲笑话时用" />
            </Field>
            <Button size="sm" loading={importUrlM.isPending} onClick={() => importUrlM.mutate()}>
              导入文本列表
            </Button>
          </div>
          <div className="border-t border-[var(--border-subtle)] pt-4 space-y-2">
            <div className="text-xs font-semibold text-[var(--text-primary)]">或上传本地 JSON / JSONL 文件</div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="file"
                accept=".json,.jsonl"
                onChange={e => setUploadFile(e.target.files?.[0] || null)}
                className="text-xs text-[var(--text-secondary)]"
              />
              <div className="w-24">
                <Input type="number" value={presetLimit} onChange={e => setPresetLimit(e.target.value)} title="上限张数" />
              </div>
              <Button size="sm" variant="secondary" loading={uploadDatasetM.isPending} onClick={() => uploadDatasetM.mutate()}>
                <Upload className="h-3.5 w-3.5" />
                上传并解析
              </Button>
            </div>
          </div>
        </div>
      </Dialog>

      {/* Presets Sheet */}
      <SlideOverSheet open={presetsOpen} onOpenChange={setPresetsOpen} title="开源表情包预设库" description="一键拉取或前往仓库下载">
        <div className="space-y-3">
          <Field label="单次拉取上限">
            <Input type="number" value={presetLimit} onChange={e => setPresetLimit(e.target.value)} />
          </Field>
          {presetsQ.isLoading && <div className="text-xs text-[var(--text-muted)]">正在加载预设列表...</div>}
          {(presetsQ.data || []).map((p, idx) => {
            const pid = p.id || p.preset_id;
            const href = safeExternalUrl(p.repo_url);
            return (
              <div key={pid || idx} className="data-guardrail rounded-xl border border-[var(--border-subtle)] p-3.5 space-y-2 text-xs">
                <div className="font-semibold text-sm text-[var(--text-primary)]">{p.name}</div>
                <p className="text-[var(--text-secondary)]">{p.description}</p>
                {p.format_hint && <div className="text-[11px] text-[var(--text-muted)]">{p.format_hint}</div>}
                <div className="flex flex-wrap gap-2 pt-1">
                  {pid && (
                    <Button size="sm" loading={importPresetM.isPending} onClick={() => importPresetM.mutate(pid)}>
                      一键拉取导入
                    </Button>
                  )}
                  {href && (
                    <a href={href} target="_blank" rel="noopener noreferrer" className="no-underline">
                      <Button size="sm" variant="outline">前往仓库 ↗</Button>
                    </a>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </SlideOverSheet>

      <ConfirmAlertDialog
        open={Boolean(deleteTarget)}
        onOpenChange={v => { if (!v) setDeleteTarget(null); }}
        title="确认删除该表情包？"
        description={`将永久删除表情包 #${deleteTarget?.id || ''} 及其本地缓存文件。`}
        confirmLabel="确认删除"
        isPending={delM.isPending}
        onConfirm={() => { if (deleteTarget) delM.mutate(deleteTarget.id); }}
      />
    </div>
  );
}
