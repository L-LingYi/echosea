import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useForm } from 'react-hook-form';
import { z } from 'zod';
import { zodResolver } from '@hookform/resolvers/zod';
import * as Collapsible from '@radix-ui/react-collapsible';
import { ChevronDown, Cpu, Edit3, Plus, RefreshCw, Trash2, Zap } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch, ApiError } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input, NativeSelect, Textarea } from '@/components/ui/FormControls';
import { ConfirmAlertDialog, SlideOverSheet } from '@/components/ui/Overlays';
import { HEALTH_LABELS, PROTO_LABELS, ROLE_LABELS, SLOT_DESCRIPTIONS, SLOT_LABELS } from '@/lib/utils';

interface ProviderItem {
  id: number;
  slot: string;
  role: 'primary' | 'fallback';
  name: string;
  protocol: string;
  base_url: string;
  model_name: string;
  api_key_masked: string;
  extra_config: Record<string, unknown>;
  rate_limit_rpm: number;
  timeout_seconds: number;
  price_input_per_1m: number;
  price_output_per_1m: number;
  is_enabled: boolean;
  last_health_status: string;
  last_health_ms: number | null;
  cooldown_active?: boolean;
  cooldown_remaining_seconds?: number;
  cooldown_reason?: string;
  supported_languages?: string[];
  supported_language_labels?: string[];
  language_capability_source?: 'api' | 'provider_default' | 'manual' | string;
}

const LANG_SOURCE_LABELS: Record<string, string> = {
  api: 'API探测',
  provider_default: '默认推断',
  manual: '手动配置',
};

const QUICK_TTS_LANGUAGES: Array<{ code: string; label: string }> = [
  { code: 'zh-CN', label: '中文' },
  { code: 'en', label: '英语' },
  { code: 'yue', label: '粤语' },
  { code: 'ja', label: '日语' },
  { code: 'ko', label: '韩语' },
  { code: 'zh-sichuan', label: '四川话' },
  { code: 'zh-dongbei', label: '东北话' },
  { code: 'zh-shanghai', label: '上海话' },
  { code: 'nan', label: '闽南语' },
  { code: 'fr', label: '法语' },
];

interface DiscoveredModelItem {
  id: string;
  label?: string;
  resource_id?: string;
  base_url?: string;
  meta?: string;
}

const providerSchema = z.object({
  slot: z.string().min(1),
  role: z.enum(['primary', 'fallback']),
  protocol: z.string().min(1),
  name: z.string().min(1, '请填写服务商名称'),
  base_url: z.string().url('请输入有效 Base URL（含 http:// 或 https://）'),
  model_name: z.string().min(1, '请填写模型 ID'),
  api_key: z.string().optional(),
  tts_appid: z.string().optional(),
  tts_voice_type: z.string().optional(),
  tts_resource_id: z.string().optional(),
  tts_max_concurrency: z.coerce.number().int().min(1, '并发数至少为 1').max(10, '并发数最大为 10').optional(),
  tts_supported_languages: z.string().optional(),
  timeout_seconds: z.coerce.number().int().min(3).max(180),
  rate_limit_rpm: z.coerce.number().int().min(1).max(10000),
  extra_json: z.string().optional(),
});

type ProviderFormValues = z.infer<typeof providerSchema>;

export function ModelsPage() {
  const qc = useQueryClient();
  const [sheetOpen, setSheetOpen] = useState(false);
  const [editing, setEditing] = useState<ProviderItem | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ProviderItem | null>(null);
  const [probeMap, setProbeMap] = useState<
    Record<
      number,
      {
        ok: boolean;
        latency_ms?: number;
        error?: string;
        sample_reply?: string;
        supported_languages?: string[];
        supported_language_labels?: string[];
        language_capability_source?: string;
      }
    >
  >({});
  const [jsonOpen, setJsonOpen] = useState(false);
  const [submitErr, setSubmitErr] = useState<string | null>(null);
  const [discoveredModels, setDiscoveredModels] = useState<DiscoveredModelItem[]>([]);
  const [discoverMsg, setDiscoverMsg] = useState<string | null>(null);
  const [discoverErr, setDiscoverErr] = useState<string | null>(null);
  const [modelFilter, setModelFilter] = useState('');

  const query = useQuery({
    queryKey: ['providers'],
    queryFn: () => apiFetch<{ slots: string[]; items: ProviderItem[] }>('/api/providers'),
  });

  const form = useForm<ProviderFormValues>({
    resolver: zodResolver(providerSchema),
    defaultValues: {
      slot: 'main_brain',
      role: 'primary',
      protocol: 'openai_compatible',
      name: '',
      base_url: 'https://api.openai.com/v1',
      model_name: '',
      api_key: '',
      tts_appid: '',
      tts_voice_type: '',
      tts_resource_id: 'doubao-seed-tts-3.0',
      tts_max_concurrency: 1,
      tts_supported_languages: '',
      timeout_seconds: 30,
      rate_limit_rpm: 60,
      extra_json: '',
    },
  });

  const openCreate = (defaultSlot = 'main_brain') => {
    setEditing(null);
    setSubmitErr(null);
    setJsonOpen(false);
    setDiscoveredModels([]);
    setDiscoverMsg(null);
    setDiscoverErr(null);
    setModelFilter('');
    form.reset({
      slot: defaultSlot,
      role: 'primary',
      protocol:
        defaultSlot === 'tts'
          ? 'doubao_tts'
          : defaultSlot === 'web_search'
            ? 'deepseek_search'
            : defaultSlot === 'asr'
              ? 'whisper_asr'
              : 'openai_compatible',
      name: defaultSlot === 'web_search' ? 'DeepSeek 官方搜索' : '',
      base_url:
        defaultSlot === 'tts'
          ? 'https://voice.cn-beijing.volces.com/api/v3/text-to-speech'
          : defaultSlot === 'web_search'
            ? 'https://api.deepseek.com/v1/tools/search'
            : 'https://api.openai.com/v1',
      model_name:
        defaultSlot === 'tts'
          ? 'multi_female_tuanzi_v3_uranus_bigtts'
          : defaultSlot === 'web_search'
            ? 'deepseek-search'
            : '',
      api_key: '',
      tts_appid: '',
      tts_voice_type: '',
      tts_resource_id: 'doubao-seed-tts-3.0',
      tts_max_concurrency: 1,
      tts_supported_languages: '',
      timeout_seconds: defaultSlot === 'web_search' ? 10 : 30,
      rate_limit_rpm: 60,
      extra_json: '',
    });
    setSheetOpen(true);
  };

  const openEdit = (p: ProviderItem) => {
    setEditing(p);
    setSubmitErr(null);
    setDiscoveredModels([]);
    setDiscoverMsg(null);
    setDiscoverErr(null);
    setModelFilter('');
    const extra = { ...(p.extra_config || {}) };
    const appid = typeof extra.appid === 'string' ? extra.appid : '';
    const voice = typeof extra.voice_type === 'string' ? extra.voice_type : '';
    const explicitModelId = typeof extra.model_id === 'string' ? extra.model_id.trim() : '';
    const explicitResId =
      typeof extra.resource_id === 'string' && extra.resource_id.trim()
        ? extra.resource_id.trim()
        : typeof extra.cluster === 'string' && extra.cluster.trim()
          ? extra.cluster.trim()
          : '';
    const isTts3Url =
      p.base_url.toLowerCase().includes('volces.com') || p.base_url.includes('/api/v3/text-to-speech');
    const inferredResId =
      explicitModelId === 'doubao-seed-tts-3.0' || isTts3Url
        ? 'doubao-seed-tts-3.0'
        : explicitResId ||
          (p.model_name.startsWith('S_')
            ? 'seed-icl-2.0'
            : p.base_url.includes('/api/v1/tts')
              ? 'volcano_tts'
              : 'seed-tts-2.0');
    const rawConc = Number(extra.max_concurrency);
    const ttsMaxConc = Number.isInteger(rawConc) && rawConc >= 1 && rawConc <= 10 ? rawConc : 1;
    const rawLangSource = typeof extra.language_capability_source === 'string' ? extra.language_capability_source.trim().toLowerCase() : '';
    const rawLangs = Array.isArray(extra.supported_languages)
      ? extra.supported_languages.map(x => String(x || '').trim()).filter(Boolean)
      : typeof extra.supported_languages === 'string'
        ? extra.supported_languages.split(/[,，;；\s]+/).map(x => x.trim()).filter(Boolean)
        : [];
    const manualLangsText =
      rawLangs.length > 0 && rawLangSource !== 'api' && rawLangSource !== 'provider_default'
        ? rawLangs.join(', ')
        : '';
    delete extra.appid;
    delete extra.voice_type;
    delete extra.max_concurrency;
    if (p.slot === 'tts') {
      delete extra.model_id;
      delete extra.resource_id;
      delete extra.cluster;
      delete extra.supported_languages;
      delete extra.language_capability_source;
      delete extra.language_capability_updated_at;
    }
    const remJson = Object.keys(extra).length ? JSON.stringify(extra, null, 2) : '';
    setJsonOpen(Boolean(remJson));
    form.reset({
      slot: p.slot,
      role: p.role,
      protocol: p.protocol,
      name: p.name,
      base_url: p.base_url,
      model_name: p.model_name,
      api_key: '',
      tts_appid: appid,
      tts_voice_type: voice,
      tts_resource_id: inferredResId,
      tts_max_concurrency: ttsMaxConc,
      tts_supported_languages: manualLangsText,
      timeout_seconds: p.timeout_seconds,
      rate_limit_rpm: p.rate_limit_rpm,
      extra_json: remJson,
    });
    setSheetOpen(true);
  };

  const saveMutation = useMutation({
    mutationFn: async (values: ProviderFormValues) => {
      let extraObj: Record<string, unknown> = {};
      if (values.extra_json?.trim()) {
        extraObj = JSON.parse(values.extra_json);
      }
      if (values.tts_appid?.trim()) extraObj.appid = values.tts_appid.trim();
      if (values.tts_voice_type?.trim()) extraObj.voice_type = values.tts_voice_type.trim();
      if (values.slot === 'tts') {
        const resId = (values.tts_resource_id || '').trim() || 'doubao-seed-tts-3.0';
        extraObj.resource_id = resId;
        if (resId === 'doubao-seed-tts-3.0') {
          extraObj.model_id = 'doubao-seed-tts-3.0';
        } else {
          extraObj.cluster = resId;
        }
        const conc = Math.max(1, Math.min(10, Math.floor(Number(values.tts_max_concurrency) || 1)));
        extraObj.max_concurrency = conc;
        const manualTokens = (values.tts_supported_languages || '')
          .split(/[,，;；、\n]+/)
          .map(s => s.trim())
          .filter(Boolean);
        if (manualTokens.length > 0) {
          extraObj.supported_languages = manualTokens;
          extraObj.language_capability_source = 'manual';
        } else {
          // Preserve cached api/default metadata if user didn't set a manual override,
          // or clear a previous manual override so backend reverts to auto/default.
          const prevSrc = String(editing?.extra_config?.language_capability_source || '').toLowerCase();
          if (
            editing &&
            (prevSrc === 'api' || prevSrc === 'provider_default') &&
            Array.isArray(editing.extra_config?.supported_languages)
          ) {
            extraObj.supported_languages = editing.extra_config.supported_languages;
            extraObj.language_capability_source = prevSrc;
            if (editing.extra_config?.language_capability_updated_at) {
              extraObj.language_capability_updated_at = editing.extra_config.language_capability_updated_at;
            }
          } else {
            delete extraObj.supported_languages;
            delete extraObj.language_capability_source;
            delete extraObj.language_capability_updated_at;
          }
        }
      }

      const body: Record<string, unknown> = {
        slot: values.slot,
        role: values.role,
        protocol: values.protocol,
        name: values.name.trim(),
        base_url: values.base_url.trim(),
        model_name: values.model_name.trim(),
        timeout_seconds: values.timeout_seconds,
        rate_limit_rpm: values.rate_limit_rpm,
      };
      if (values.api_key?.trim()) body.api_key = values.api_key.trim();
      if (Object.keys(extraObj).length || editing) {
        body.extra_config = extraObj;
      }

      if (editing) {
        return apiFetch(`/api/providers/${editing.id}`, {
          method: 'PATCH',
          body: JSON.stringify(body),
        });
      }
      return apiFetch('/api/providers', {
        method: 'PUT',
        body: JSON.stringify({ ...body, api_key: values.api_key?.trim() || '' }),
      });
    },
    onSuccess: () => {
      toast.success(editing ? '模型配置已安全更新' : '模型路由已保存并热生效');
      setSheetOpen(false);
      qc.invalidateQueries({ queryKey: ['providers'] });
    },
    onError: err => {
      const msg = err instanceof ApiError ? err.detail : err instanceof SyntaxError ? '高级扩展 JSON 格式有误' : '保存失败';
      setSubmitErr(msg);
      toast.error(msg);
    },
  });

  const probeMutation = useMutation({
    mutationFn: (id: number) =>
      apiFetch<{
        ok: boolean;
        latency_ms?: number;
        error?: string;
        sample_reply?: string;
        supported_languages?: string[];
        supported_language_labels?: string[];
        language_capability_source?: string;
      }>(`/api/providers/${id}/test`, {
        method: 'POST',
      }),
    onSuccess: (res, id) => {
      setProbeMap(prev => ({ ...prev, [id]: res }));
      if (res.ok) toast.success(`测活成功 (${res.latency_ms}ms)`);
      else toast.error(`测活失败：${res.error || '未知错误'}`);
      qc.invalidateQueries({ queryKey: ['providers'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '测活请求异常'),
  });

  const resetCooldownMutation = useMutation({
    mutationFn: (id: number) => apiFetch(`/api/providers/${id}/reset-cooldown`, { method: 'POST' }),
    onSuccess: () => {
      toast.success('已解除冷却，下一次请求优先使用主路');
      qc.invalidateQueries({ queryKey: ['providers'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '操作失败'),
  });

  const discoverMutation = useMutation({
    mutationFn: async () => {
      const vals = form.getValues();
      let extraObj: Record<string, unknown> = {};
      if (vals.extra_json?.trim()) {
        try {
          extraObj = JSON.parse(vals.extra_json);
        } catch {
          extraObj = {};
        }
      }
      if (vals.slot === 'tts' && vals.tts_resource_id) {
        extraObj.resource_id = vals.tts_resource_id;
      }
      return apiFetch<{ ok: boolean; source: string; message: string; models: DiscoveredModelItem[] }>(
        '/api/providers/discover-models',
        {
          method: 'POST',
          body: JSON.stringify({
            slot: vals.slot,
            protocol: vals.protocol,
            base_url: vals.base_url.trim(),
            api_key: vals.api_key?.trim() || '',
            provider_id: editing?.id ?? null,
            extra_config: extraObj,
          }),
        },
      );
    },
    onSuccess: res => {
      if (res.ok) {
        setDiscoveredModels(res.models || []);
        setDiscoverMsg(res.message);
        setDiscoverErr(null);
      } else {
        setDiscoveredModels([]);
        setDiscoverMsg(null);
        setDiscoverErr(res.message || '拉取模型列表失败');
      }
    },
    onError: err => {
      setDiscoveredModels([]);
      setDiscoverMsg(null);
      setDiscoverErr(err instanceof Error ? err.message : '拉取模型列表失败');
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => apiFetch(`/api/providers/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      toast.success('已删除模型路由');
      setDeleteTarget(null);
      qc.invalidateQueries({ queryKey: ['providers'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '删除失败'),
  });

  const slots = query.data?.slots || ['main_brain', 'gatekeeper', 'reflection', 'embedding', 'tts', 'web_search', 'asr'];
  const items = query.data?.items || [];
  const watchSlot = form.watch('slot');

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
            模型路由控制中心
          </h1>
          <p className="text-xs text-[var(--text-muted)]">
            按 7 大能力槽位管理主/备路故障转移；单次测活结果独立展示，绝不污染生产统计
          </p>
        </div>
        <Button onClick={() => openCreate('main_brain')}>
          <Plus className="h-4 w-4" />
          新增模型槽位
        </Button>
      </div>

      <SectionCard
        title="7 槽位主备路由矩阵"
        isLoading={query.isLoading}
        isError={query.isError}
        error={query.error}
        onRetry={() => query.refetch()}
      >
        <div className="space-y-4">
          {slots.map(slot => {
            const slotItems = items.filter(x => x.slot === slot);
            return (
              <div
                key={slot}
                className="rounded-xl border border-[var(--border-subtle)] p-3.5 space-y-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <Cpu className="h-4 w-4 text-[var(--accent)]" />
                      <span className="text-sm font-semibold text-[var(--text-primary)]">
                        {SLOT_LABELS[slot] || slot}
                      </span>
                      <code className="text-[11px] text-[var(--text-muted)]">{slot}</code>
                    </div>
                    <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                      {SLOT_DESCRIPTIONS[slot] || ''}
                    </p>
                  </div>
                  <Button size="sm" variant="secondary" onClick={() => openCreate(slot)}>
                    <Plus className="h-3.5 w-3.5" />
                    配置此槽位
                  </Button>
                </div>

                {!slotItems.length ? (
                  <EmptyState title="尚未配置模型节点" hint="点击右上角「配置此槽位」添加主路或备路" />
                ) : (
                  <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                    {slotItems.map(p => {
                      const probe = probeMap[p.id];
                      const healthVariant = p.cooldown_active
                        ? 'warn'
                        : p.last_health_status === 'healthy'
                          ? 'ok'
                          : p.last_health_status === 'error'
                            ? 'err'
                            : 'neutral';
                      return (
                        <div
                          key={p.id}
                          className="data-guardrail flex flex-col gap-2.5 rounded-xl border border-[var(--border-subtle)] p-3.5"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <Badge variant={p.role === 'primary' ? 'accent' : 'neutral'}>
                              {ROLE_LABELS[p.role] || p.role}
                            </Badge>
                            <Badge variant={healthVariant}>
                              {p.cooldown_active
                                ? `冷却中 ${Math.max(1, Math.ceil((p.cooldown_remaining_seconds || 0) / 60))}m`
                                : `${HEALTH_LABELS[p.last_health_status] || p.last_health_status}${p.last_health_ms ? ` · ${p.last_health_ms}ms` : ''}`}
                            </Badge>
                          </div>

                          <div>
                            <div className="font-semibold text-sm text-[var(--text-primary)]">{p.name}</div>
                            <div className="font-mono text-xs text-[var(--text-muted)]">{p.model_name}</div>
                          </div>

                          <div className="break-all font-mono text-[11px] text-[var(--text-secondary)]">
                            {p.base_url}
                          </div>

                          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                            <Badge variant="info">{PROTO_LABELS[p.protocol] || p.protocol}</Badge>
                            {p.slot === 'tts' && (
                              <>
                                <Badge variant="accent">
                                  {String(
                                    p.extra_config?.model_id ||
                                      p.extra_config?.resource_id ||
                                      p.extra_config?.cluster ||
                                      (p.base_url.toLowerCase().includes('volces.com')
                                        ? 'doubao-seed-tts-3.0'
                                        : p.model_name.startsWith('S_')
                                          ? 'seed-icl-2.0'
                                          : 'seed-tts-2.0'),
                                  )}
                                </Badge>
                                <Badge variant="neutral">
                                  并发 {Number(p.extra_config?.max_concurrency) >= 2 ? Number(p.extra_config?.max_concurrency) : '1（串行）'}
                                </Badge>
                              </>
                            )}
                            <code className="rounded bg-black/5 dark:bg-white/8 px-1.5 py-0.5 text-[var(--text-muted)]">
                              {p.api_key_masked || '(空密钥)'}
                            </code>
                          </div>

                          {p.slot === 'tts' && (p.supported_languages?.length || p.supported_language_labels?.length) ? (
                            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                              <span className="text-[var(--text-muted)]">支持语种：</span>
                              {(p.supported_language_labels?.length
                                ? p.supported_language_labels
                                : p.supported_languages || []
                              ).map(lang => (
                                <Badge key={lang} variant="neutral">
                                  {lang}
                                </Badge>
                              ))}
                              {p.language_capability_source && (
                                <Badge variant={p.language_capability_source === 'manual' ? 'accent' : 'info'}>
                                  {LANG_SOURCE_LABELS[p.language_capability_source] || p.language_capability_source}
                                </Badge>
                              )}
                            </div>
                          ) : null}

                          {p.cooldown_active && (
                            <div className="rounded-lg border border-[var(--warn-border)] bg-[var(--warn-bg)] px-2.5 py-1.5 text-[11.5px] text-[var(--warn-fg)]">
                              自动切备路：{p.cooldown_reason || '触发熔断冷却保护'}
                            </div>
                          )}

                          {probe && (
                            <div
                              className={`rounded-lg border px-2.5 py-1.5 text-[11.5px] ${
                                probe.ok
                                  ? 'border-[var(--ok-border)] bg-[var(--ok-bg)] text-[var(--ok-fg)]'
                                  : 'border-[var(--err-border)] bg-[var(--err-bg)] text-[var(--err-fg)]'
                              }`}
                            >
                              {probe.ok
                                ? `测活通过 (${probe.latency_ms}ms)：${probe.sample_reply || 'OK'}${
                                    probe.supported_language_labels?.length
                                      ? ` · 支持语种：${probe.supported_language_labels.join(' / ')} (${
                                          LANG_SOURCE_LABELS[probe.language_capability_source || ''] ||
                                          probe.language_capability_source ||
                                          '默认'
                                        })`
                                      : ''
                                  }`
                                : `测活失败：${probe.error || '未知错误'}`}
                            </div>
                          )}

                          <div className="mt-auto flex flex-wrap gap-1.5 border-t border-[var(--border-subtle)] pt-2.5">
                            <Button size="sm" variant="outline" onClick={() => openEdit(p)}>
                              <Edit3 className="h-3.5 w-3.5" />
                              编辑
                            </Button>
                            <Button
                              size="sm"
                              variant="secondary"
                              loading={probeMutation.isPending && probeMutation.variables === p.id}
                              onClick={() => probeMutation.mutate(p.id)}
                            >
                              <Zap className="h-3.5 w-3.5" />
                              测活
                            </Button>
                            {p.cooldown_active && (
                              <Button
                                size="sm"
                                variant="primary"
                                loading={resetCooldownMutation.isPending && resetCooldownMutation.variables === p.id}
                                onClick={() => resetCooldownMutation.mutate(p.id)}
                              >
                                <RefreshCw className="h-3.5 w-3.5" />
                                恢复主路
                              </Button>
                            )}
                            <Button size="sm" variant="danger" onClick={() => setDeleteTarget(p)}>
                              <Trash2 className="h-3.5 w-3.5" />
                              删除
                            </Button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </SectionCard>

      {/* Edit / Add Sheet */}
      <SlideOverSheet
        open={sheetOpen}
        onOpenChange={setSheetOpen}
        title={editing ? `编辑模型节点：${editing.name}` : '新增 / 覆盖模型槽位'}
        description="API Key 使用 AES-256-GCM 加密存库；编辑时留空密钥将保持原密钥不变"
      >
        <form onSubmit={form.handleSubmit(v => { setSubmitErr(null); saveMutation.mutate(v); })} className="space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <Field label="能力槽位">
              <NativeSelect {...form.register('slot')} disabled={Boolean(editing)}>
                {slots.map(s => (
                  <option key={s} value={s}>{SLOT_LABELS[s] || s}</option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="主/备角色">
              <NativeSelect {...form.register('role')} disabled={Boolean(editing)}>
                <option value="primary">主路 (primary)</option>
                <option value="fallback">备路 (fallback)</option>
              </NativeSelect>
            </Field>
          </div>

          <Field label="接口协议">
            <NativeSelect {...form.register('protocol')}>
              <option value="openai_compatible">OpenAI 兼容</option>
              <option value="typesafe_systemone">TypeSafe AI System One (Jev)</option>
              <option value="doubao_tts">豆包 TTS</option>
              <option value="deepseek_search">DeepSeek 官方搜索 (/v1/tools/search)</option>
              <option value="tavily">Tavily / 搜索</option>
              <option value="whisper_asr">Whisper ASR</option>
            </NativeSelect>
          </Field>

          <Field label="显示名称" error={form.formState.errors.name?.message}>
            <Input {...form.register('name')} placeholder="如：DeepSeek 主脑" />
          </Field>

          <Field label="Base URL" error={form.formState.errors.base_url?.message}>
            <Input {...form.register('base_url')} placeholder="https://api.deepseek.com/v1" />
          </Field>

          <Field
            label={watchSlot === 'tts' ? '音色 / 模型 ID (model_name)' : '模型名称 (model_name)'}
            error={form.formState.errors.model_name?.message}
          >
            <div className="flex gap-2">
              <Input
                {...form.register('model_name')}
                placeholder={watchSlot === 'tts' ? 'zh_female_vv_uranus_bigtts' : 'deepseek-chat'}
                className="flex-1"
              />
              <Button
                type="button"
                size="sm"
                variant="secondary"
                loading={discoverMutation.isPending}
                onClick={() => discoverMutation.mutate()}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                拉取可用模型
              </Button>
            </div>
          </Field>

          {discoverErr && (
            <p className="text-xs text-[var(--err-fg)]">{discoverErr}</p>
          )}
          {discoverMsg && (
            <p className="text-xs text-[var(--text-muted)]">{discoverMsg}</p>
          )}
          {discoveredModels.length > 0 && (
            <div className="space-y-2 rounded-xl border border-[var(--border-subtle)] p-2.5">
              <Input
                value={modelFilter}
                onChange={e => setModelFilter(e.target.value)}
                placeholder="搜索筛选模型或音色..."
                className="h-8 text-xs"
              />
              <div className="max-h-52 space-y-1 overflow-y-auto pr-1">
                {discoveredModels
                  .filter(m => {
                    const q = modelFilter.trim().toLowerCase();
                    if (!q) return true;
                    return (
                      m.id.toLowerCase().includes(q) ||
                      (m.label || '').toLowerCase().includes(q) ||
                      (m.meta || '').toLowerCase().includes(q)
                    );
                  })
                  .map(m => (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => {
                        form.setValue('model_name', m.id, { shouldValidate: true });
                        if (watchSlot === 'tts') {
                          if (m.resource_id) {
                            form.setValue('tts_resource_id', m.resource_id);
                          }
                          if (m.base_url) {
                            form.setValue('base_url', m.base_url, { shouldValidate: true });
                          }
                        } else if (watchSlot === 'web_search') {
                          if (m.base_url) {
                            form.setValue('base_url', m.base_url, { shouldValidate: true });
                          }
                          if (m.meta && ['deepseek_search', 'tavily'].includes(m.meta)) {
                            form.setValue('protocol', m.meta);
                          }
                        }
                      }}
                      className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs hover:bg-black/5 dark:hover:bg-white/10 cursor-pointer transition-colors"
                    >
                      <div className="min-w-0">
                        <div className="truncate font-mono font-medium text-[var(--text-primary)]">{m.id}</div>
                        {m.label && m.label !== m.id && (
                          <div className="truncate text-[11px] text-[var(--text-muted)]">{m.label}</div>
                        )}
                      </div>
                      {(m.meta || m.resource_id) && (
                        <Badge variant="neutral">{m.meta || m.resource_id}</Badge>
                      )}
                    </button>
                  ))}
              </div>
            </div>
          )}

          <Field label="API Key / Token" hint={editing ? '留空表示保持当前已加密密钥' : undefined}>
            <Input type="password" {...form.register('api_key')} placeholder={editing ? '留空保持原密钥' : 'sk-...'} />
          </Field>

          <div className="grid grid-cols-2 gap-3">
            <Field label="超时时间 (秒)">
              <Input type="number" {...form.register('timeout_seconds')} />
            </Field>
            <Field label="限流 (RPM)">
              <Input type="number" {...form.register('rate_limit_rpm')} />
            </Field>
          </div>

          {watchSlot === 'tts' && (
            <div className="grid grid-cols-2 gap-3 rounded-xl border border-[var(--border-subtle)] p-3">
              <div className="col-span-2">
                <Field label="模型版本 (model_id / X-Api-Resource-Id)">
                  <NativeSelect {...form.register('tts_resource_id')}>
                    <option value="doubao-seed-tts-3.0">豆包语音合成 3.0（doubao-seed-tts-3.0，推荐，voice.cn-beijing.volces.com）</option>
                    <option value="seed-tts-2.0">豆包语音合成 2.0（seed-tts-2.0，openspeech.bytedance.com）</option>
                    <option value="seed-icl-2.0">豆包声音复刻 2.0（seed-icl-2.0，S_ 复刻音色）</option>
                    <option value="seed-tts-1.0">豆包语音合成 1.0（seed-tts-1.0）</option>
                    <option value="volcano_tts">经典 V1 接口（volcano_tts）</option>
                  </NativeSelect>
                </Field>
              </div>
              <Field label="豆包 AppID" hint="V3 单 API Key 模式可留空；V1 或旧版双 Key 填写">
                <Input {...form.register('tts_appid')} placeholder="火山引擎 AppID" />
              </Field>
              <Field label="备用音色 (voice_type)" hint="可留空，默认与上方音色/模型 ID 一致">
                <Input {...form.register('tts_voice_type')} placeholder="zh_female_vv_uranus_bigtts" />
              </Field>
              <div className="col-span-2">
                <Field
                  label="最大并发数 (max_concurrency)"
                  hint="默认 1（全局串行，避免火山引擎/复刻音色并发超限或浪费费用）；购买高并发套餐后可调至 2–10，保存后立即生效"
                  error={form.formState.errors.tts_max_concurrency?.message}
                >
                  <Input type="number" min={1} max={10} {...form.register('tts_max_concurrency')} />
                </Field>
              </div>
              <div className="col-span-2 space-y-2 border-t border-[var(--border-subtle)] pt-2.5">
                {editing?.slot === 'tts' && (
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
                    <span>当前生效语种：</span>
                    {(editing.supported_language_labels?.length
                      ? editing.supported_language_labels
                      : editing.supported_languages || ['中文(普通话)']
                    ).map(lang => (
                      <Badge key={lang} variant="neutral">
                        {lang}
                      </Badge>
                    ))}
                    {editing.language_capability_source && (
                      <Badge variant={editing.language_capability_source === 'manual' ? 'accent' : 'info'}>
                        {LANG_SOURCE_LABELS[editing.language_capability_source] || editing.language_capability_source}
                      </Badge>
                    )}
                  </div>
                )}
                <Field
                  label="支持语种手动覆写 (supported_languages)"
                  hint="逗号分隔语种代码或中文名（如 zh-CN, en, yue, ja）；留空则使用测活探测或协议保守默认。请求未支持语种时将自然文字回复「不会说」，不强行合成翻车语音。"
                >
                  <div className="flex gap-2">
                    <Input
                      {...form.register('tts_supported_languages')}
                      placeholder={
                        editing?.supported_languages?.length
                          ? `留空自动使用：${editing.supported_languages.join(', ')}`
                          : '留空使用探测/默认，如 zh-CN, en, yue'
                      }
                      className="flex-1"
                    />
                    {form.watch('tts_supported_languages')?.trim() && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => form.setValue('tts_supported_languages', '')}
                      >
                        恢复自动
                      </Button>
                    )}
                  </div>
                </Field>
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] text-[var(--text-muted)]">快捷增删：</span>
                  {QUICK_TTS_LANGUAGES.map(item => {
                    const curTokens = (form.watch('tts_supported_languages') || '')
                      .split(/[,，;；、\n]+/)
                      .map(s => s.trim())
                      .filter(Boolean);
                    const active = curTokens.some(t => t.toLowerCase() === item.code.toLowerCase() || t === item.label);
                    return (
                      <button
                        key={item.code}
                        type="button"
                        onClick={() => {
                          const baseTokens = curTokens.length
                            ? curTokens
                            : (editing?.supported_languages || ['zh-CN']);
                          const exists = baseTokens.some(
                            t => t.toLowerCase() === item.code.toLowerCase() || t === item.label,
                          );
                          const next = exists
                            ? baseTokens.filter(
                                t => t.toLowerCase() !== item.code.toLowerCase() && t !== item.label,
                              )
                            : [...baseTokens, item.code];
                          form.setValue('tts_supported_languages', next.join(', '));
                        }}
                        className={`rounded-md border px-2 py-0.5 text-[11px] transition-colors cursor-pointer ${
                          active
                            ? 'border-[var(--accent)] bg-[var(--accent)]/15 text-[var(--accent)] font-medium'
                            : 'border-[var(--border-subtle)] text-[var(--text-secondary)] hover:bg-black/5 dark:hover:bg-white/10'
                        }`}
                      >
                        {item.label} ({item.code})
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          )}

          <Collapsible.Root open={jsonOpen} onOpenChange={setJsonOpen}>
            <Collapsible.Trigger asChild>
              <button
                type="button"
                className="flex items-center gap-1.5 text-xs font-medium text-[var(--accent)] cursor-pointer"
              >
                <ChevronDown className={`h-3.5 w-3.5 transition-transform ${jsonOpen ? 'rotate-180' : ''}`} />
                高级扩展配置 (extra_config JSON)
              </button>
            </Collapsible.Trigger>
            <Collapsible.Content className="mt-2">
              <Field label="extra_config (可选 JSON)" hint='如 {"extra_headers": {...}, "extra_body": {...}}'>
                <Textarea rows={4} className="font-mono text-xs" {...form.register('extra_json')} />
              </Field>
            </Collapsible.Content>
          </Collapsible.Root>

          {submitErr && (
            <p role="alert" className="text-xs font-medium text-[var(--err-fg)]">
              {submitErr}
            </p>
          )}

          <div className="flex justify-end gap-2 border-t border-[var(--border-subtle)] pt-3">
            <Button variant="outline" onClick={() => setSheetOpen(false)}>取消</Button>
            <Button type="submit" loading={saveMutation.isPending}>保存并热生效</Button>
          </div>
        </form>
      </SlideOverSheet>

      <ConfirmAlertDialog
        open={Boolean(deleteTarget)}
        onOpenChange={v => { if (!v) setDeleteTarget(null); }}
        title="确认删除模型路由？"
        description={
          deleteTarget
            ? `即将删除「${deleteTarget.name}」(${SLOT_LABELS[deleteTarget.slot] || deleteTarget.slot} · ${ROLE_LABELS[deleteTarget.role]})，删除后该节点立即停用。`
            : ''
        }
        confirmLabel="确认删除"
        isPending={deleteMutation.isPending}
        onConfirm={() => {
          if (deleteTarget) deleteMutation.mutate(deleteTarget.id);
        }}
      />
    </div>
  );
}
