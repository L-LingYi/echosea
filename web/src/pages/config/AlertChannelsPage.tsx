import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import * as SwitchPrimitive from '@radix-ui/react-switch';
import { BellRing, Plus, Send, Trash2, Zap } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input, NativeSelect } from '@/components/ui/FormControls';
import { ConfirmAlertDialog, SlideOverSheet } from '@/components/ui/Overlays';
import { ALERT_TYPE_LABELS, formatLocalTime } from '@/lib/utils';

interface AlertChannelItem {
  id: number;
  channel_type: 'webhook' | 'smtp' | 'qq_admin';
  name: string;
  is_enabled: boolean;
  config_summary?: string;
  updated_at: string;
}

interface SingleTestResult {
  ok: boolean;
  channel_id: number;
  channel_type: string;
  latency_ms: number;
  error: string | null;
}

export function AlertChannelsPage() {
  const qc = useQueryClient();
  const [sheetOpen, setSheetOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<AlertChannelItem | null>(null);
  const [testResults, setTestResults] = useState<Record<number, SingleTestResult>>({});

  // Structured fields replacing old raw JSON input
  const [channelType, setChannelType] = useState<'webhook' | 'smtp' | 'qq_admin'>('webhook');
  const [name, setName] = useState('');
  const [webhookUrl, setWebhookUrl] = useState('');
  const [smtpHost, setSmtpHost] = useState('');
  const [smtpPort, setSmtpPort] = useState('465');
  const [smtpUser, setSmtpUser] = useState('');
  const [smtpPass, setSmtpPass] = useState('');
  const [smtpFrom, setSmtpFrom] = useState('');
  const [smtpTo, setSmtpTo] = useState('');
  const [smtpSsl, setSmtpSsl] = useState(true);
  const [adminQq, setAdminQq] = useState('');
  const [formErr, setFormErr] = useState<string | null>(null);

  const query = useQuery({
    queryKey: ['alert-channels'],
    queryFn: () => apiFetch<AlertChannelItem[]>('/api/alerts/channels'),
  });

  const createM = useMutation({
    mutationFn: () => {
      if (!name.trim()) throw new Error('请填写通道名称');
      let config: Record<string, unknown> = {};
      if (channelType === 'webhook') {
        if (!webhookUrl.trim().startsWith('http')) throw new Error('请填写有效 Webhook URL');
        config = { url: webhookUrl.trim() };
      } else if (channelType === 'smtp') {
        if (!smtpHost.trim() || !smtpTo.trim()) throw new Error('请填写 SMTP 主机与收件人邮箱');
        config = {
          host: smtpHost.trim(),
          port: parseInt(smtpPort, 10) || 465,
          username: smtpUser.trim(),
          password: smtpPass,
          from_addr: smtpFrom.trim() || smtpUser.trim(),
          to_addr: smtpTo.trim(),
          use_ssl: smtpSsl,
        };
      } else {
        const qqNum = parseInt(adminQq.trim(), 10);
        if (!qqNum || qqNum <= 0) throw new Error('请填写正确的管理员 QQ 号');
        config = { admin_qq: qqNum };
      }

      return apiFetch('/api/alerts/channels', {
        method: 'POST',
        body: JSON.stringify({
          channel_type: channelType,
          name: name.trim(),
          config,
          is_enabled: true,
        }),
      });
    },
    onSuccess: () => {
      toast.success('告警通道已加密保存');
      setSheetOpen(false);
      setName('');
      setWebhookUrl('');
      setSmtpPass('');
      setFormErr(null);
      qc.invalidateQueries({ queryKey: ['alert-channels'] });
    },
    onError: err => {
      const msg = err instanceof Error ? err.message : '保存失败';
      setFormErr(msg);
    },
  });

  const deleteM = useMutation({
    mutationFn: (id: number) => apiFetch(`/api/alerts/channels/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      toast.success('告警通道已删除');
      setDeleteTarget(null);
      qc.invalidateQueries({ queryKey: ['alert-channels'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '删除失败'),
  });

  const testSingleM = useMutation({
    mutationFn: (id: number) => apiFetch<SingleTestResult>(`/api/alerts/channels/${id}/test`, { method: 'POST' }),
    onSuccess: res => {
      setTestResults(prev => ({ ...prev, [res.channel_id]: res }));
      if (res.ok) toast.success(`通道测试成功 (${res.latency_ms}ms)`);
      else toast.error(`通道测试失败：${res.error || '请检查配置'}`);
    },
    onError: err => toast.error(err instanceof Error ? err.message : '测试请求失败'),
  });

  const testAllM = useMutation({
    mutationFn: () => apiFetch<{ delivered_channels: string[] }>('/api/alerts/test', { method: 'POST' }),
    onSuccess: res => toast.success(`全局测试告警已触发，成功投递 ${res.delivered_channels?.length || 0} 路`),
    onError: err => toast.error(err instanceof Error ? err.message : '测试失败'),
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
            告警通道配置
          </h1>
          <p className="text-xs text-[var(--text-muted)]">
            按通道类型全表单化录入（告别手写 JSON），支持单通道实时测试连通性与延迟反馈
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" loading={testAllM.isPending} onClick={() => testAllM.mutate()}>
            <Send className="h-3.5 w-3.5" />
            全部通道测试
          </Button>
          <Button onClick={() => { setFormErr(null); setSheetOpen(true); }}>
            <Plus className="h-4 w-4" />
            添加告警通道
          </Button>
        </div>
      </div>

      <SectionCard
        title="已配置通道"
        isLoading={query.isLoading}
        isError={query.isError}
        error={query.error}
        onRetry={() => query.refetch()}
      >
        {!query.data?.length ? (
          <EmptyState
            icon={<BellRing className="h-6 w-6" />}
            title="尚未配置任何告警通道"
            hint="建议至少配置一路飞书 Webhook、管理员 QQ 或 SMTP 邮箱以接收异常告警"
          />
        ) : (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {query.data.map(ch => {
              const res = testResults[ch.id];
              return (
                <div key={ch.id} className="data-guardrail rounded-xl border border-[var(--border-subtle)] p-4 space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <Badge variant="accent">{ALERT_TYPE_LABELS[ch.channel_type] || ch.channel_type}</Badge>
                        <Badge variant={ch.is_enabled ? 'ok' : 'warn'}>{ch.is_enabled ? '已启用' : '已停用'}</Badge>
                      </div>
                      <div className="mt-1.5 text-sm font-semibold text-[var(--text-primary)]">{ch.name}</div>
                      {ch.config_summary && (
                        <div className="mt-0.5 font-mono text-xs text-[var(--text-muted)]">
                          {ch.config_summary}
                        </div>
                      )}
                    </div>
                    <span className="font-mono text-[11px] text-[var(--text-muted)]">
                      {formatLocalTime(ch.updated_at)}
                    </span>
                  </div>

                  {res && (
                    <div
                      className={`rounded-lg border px-2.5 py-2 text-xs ${
                        res.ok
                          ? 'border-[var(--ok-border)] bg-[var(--ok-bg)] text-[var(--ok-fg)]'
                          : 'border-[var(--err-border)] bg-[var(--err-bg)] text-[var(--err-fg)]'
                      }`}
                    >
                      {res.ok
                        ? `单通道测试成功（耗时 ${res.latency_ms}ms）`
                        : `失败 (${res.latency_ms}ms)：${res.error || '未知错误'}`}
                    </div>
                  )}

                  <div className="flex flex-wrap gap-2 border-t border-[var(--border-subtle)] pt-2.5">
                    <Button
                      size="sm"
                      variant="secondary"
                      loading={testSingleM.isPending && testSingleM.variables === ch.id}
                      onClick={() => testSingleM.mutate(ch.id)}
                    >
                      <Zap className="h-3.5 w-3.5" />
                      单通道测试
                    </Button>
                    <Button size="sm" variant="danger" onClick={() => setDeleteTarget(ch)}>
                      <Trash2 className="h-3.5 w-3.5" />
                      删除通道
                    </Button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </SectionCard>

      <SlideOverSheet
        open={sheetOpen}
        onOpenChange={setSheetOpen}
        title="添加告警通知通道"
        description="凭据经 AES-256-GCM 加密保存，表单切换通道类型自动渲染对应结构化字段"
      >
        <div className="space-y-4">
          <Field label="通道类型">
            <NativeSelect
              value={channelType}
              onChange={e => setChannelType(e.target.value as 'webhook' | 'smtp' | 'qq_admin')}
            >
              <option value="webhook">Webhook（飞书 / 钉钉 / 企业微信）</option>
              <option value="smtp">SMTP 邮件通知</option>
              <option value="qq_admin">管理员 QQ 私聊直达</option>
            </NativeSelect>
          </Field>

          <Field label="通道别名">
            <Input value={name} onChange={e => setName(e.target.value)} placeholder="如：运维值班飞书群" />
          </Field>

          {channelType === 'webhook' && (
            <Field label="Webhook 回调地址" hint="支持飞书 / 钉钉机器人完整 Hook URL">
              <Input
                value={webhookUrl}
                onChange={e => setWebhookUrl(e.target.value)}
                placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..."
              />
            </Field>
          )}

          {channelType === 'smtp' && (
            <div className="space-y-3 rounded-xl border border-[var(--border-subtle)] p-3">
              <div className="grid grid-cols-3 gap-2">
                <div className="col-span-2">
                  <Field label="SMTP 服务器">
                    <Input value={smtpHost} onChange={e => setSmtpHost(e.target.value)} placeholder="smtp.qq.com" />
                  </Field>
                </div>
                <Field label="端口">
                  <Input value={smtpPort} onChange={e => setSmtpPort(e.target.value)} inputMode="numeric" />
                </Field>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <Field label="登录账号">
                  <Input value={smtpUser} onChange={e => setSmtpUser(e.target.value)} />
                </Field>
                <Field label="授权码 / 密码">
                  <Input type="password" value={smtpPass} onChange={e => setSmtpPass(e.target.value)} />
                </Field>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <Field label="发件人邮箱">
                  <Input value={smtpFrom} onChange={e => setSmtpFrom(e.target.value)} placeholder="默认同登录账号" />
                </Field>
                <Field label="收件人邮箱">
                  <Input value={smtpTo} onChange={e => setSmtpTo(e.target.value)} placeholder="ops@example.com" />
                </Field>
              </div>
              <label className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
                <span>启用 SSL/TLS 加密连接</span>
                <SwitchPrimitive.Root
                  checked={smtpSsl}
                  onCheckedChange={setSmtpSsl}
                  className="relative h-5 w-9 rounded-full bg-black/15 dark:bg-white/20 data-[state=checked]:bg-[var(--accent)] cursor-pointer"
                >
                  <SwitchPrimitive.Thumb className="block h-4 w-4 translate-x-0.5 rounded-full bg-white shadow transition-transform data-[state=checked]:translate-x-4" />
                </SwitchPrimitive.Root>
              </label>
            </div>
          )}

          {channelType === 'qq_admin' && (
            <Field label="接收告警的管理员 QQ 号" hint="通过 SnowLuma 网关直接私聊发送告警">
              <Input
                value={adminQq}
                onChange={e => setAdminQq(e.target.value)}
                inputMode="numeric"
                placeholder="如 123456789"
              />
            </Field>
          )}

          {formErr && (
            <p role="alert" className="text-xs font-medium text-[var(--err-fg)]">
              {formErr}
            </p>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={() => setSheetOpen(false)}>取消</Button>
            <Button loading={createM.isPending} onClick={() => { setFormErr(null); createM.mutate(); }}>
              加密保存通道
            </Button>
          </div>
        </div>
      </SlideOverSheet>

      <ConfirmAlertDialog
        open={Boolean(deleteTarget)}
        onOpenChange={v => { if (!v) setDeleteTarget(null); }}
        title="确认删除此告警通道？"
        description={
          deleteTarget
            ? `即将删除「${deleteTarget.name}」(${ALERT_TYPE_LABELS[deleteTarget.channel_type] || deleteTarget.channel_type})，删除后异常告警将不再推送至该目标。`
            : ''
        }
        confirmLabel="确认删除"
        isPending={deleteM.isPending}
        onConfirm={() => { if (deleteTarget) deleteM.mutate(deleteTarget.id); }}
      />
    </div>
  );
}
