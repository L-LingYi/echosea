import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import * as Tabs from '@radix-ui/react-tabs';
import {
  Ban,
  Check,
  Edit3,
  Plus,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  UserCheck,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch } from '@/lib/api';
import { Badge, EmptyState, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Field, Input, NativeSelect, Textarea } from '@/components/ui/FormControls';
import { ConfirmAlertDialog, Dialog } from '@/components/ui/Overlays';
import { formatLocalTime } from '@/lib/utils';

interface ConfigRow {
  id: number;
  scope_type: 'global' | 'group' | 'user';
  scope_id: string;
  config_json: Record<string, unknown>;
}

interface SocialAutonomyCfg {
  enabled: boolean;
  base_cooldown_minutes: number;
  min_cooldown_minutes: number;
  max_cooldown_minutes: number;
  quiet_hours_start: string;
  quiet_hours_end: string;
  max_group_pings_per_hour: number;
  recall_tease_enabled: boolean;
  recall_tease_max_per_day: number;
  recall_tease_prob: number;
  poke_debounce_seconds: number;
  auto_approve_acquaintance_friend: boolean;
  auto_approve_admin_group_invite: boolean;
}

interface AccessControlResponse {
  group_mode: 'blacklist' | 'whitelist' | 'disabled';
  group_whitelist: number[];
  group_blacklist: number[];
  private_mode: 'blacklist' | 'whitelist' | 'disabled';
  private_whitelist: number[];
  private_blacklist: number[];
  exempt_admin_qq: boolean;
  action_blacklist: number[];
  admin_qq: number;
  social_autonomy: SocialAutonomyCfg;
  adapter_capabilities: Record<string, boolean>;
  capabilities_probed: boolean;
}

interface AuditLogRow {
  id: number;
  request_id: string | null;
  action_type: string;
  actor_qq: number | null;
  target_qq: number | null;
  group_id: number | null;
  decision_source: string;
  status: string;
  summary: string;
  created_at: string;
}

interface ApprovalRow {
  id: number;
  approval_code: string;
  event_type: string;
  requester_qq: number;
  requester_name: string;
  group_id: number | null;
  comment: string;
  status: string;
  expires_at: string;
  created_at: string;
}

const INTERNAL_SCOPES = new Set([
  'backup_target',
  'auto_update',
  'dashboard_latency',
  'access_control',
  'action_blacklist',
  'social_autonomy',
]);

function idsToText(arr?: number[]): string {
  return (arr || []).join('\n');
}

function parseIdText(raw: string): number[] {
  const seen = new Set<number>();
  const out: number[] = [];
  for (const tok of raw.split(/[\s,;，；|]+/)) {
    const clean = tok.trim();
    if (!clean) continue;
    const n = Number(clean);
    if (Number.isInteger(n) && n > 0 && !seen.has(n)) {
      seen.add(n);
      out.push(n);
    }
  }
  return out;
}

export function RuntimePage() {
  const qc = useQueryClient();
  const [modalOpen, setModalOpen] = useState(false);
  const [scopeType, setScopeType] = useState<'global' | 'group' | 'user'>('global');
  const [scopeId, setScopeId] = useState('default');
  const [softThreshold, setSoftThreshold] = useState('0.78');
  const [deleteTarget, setDeleteTarget] = useState<ConfigRow | null>(null);

  // ACL & Social Autonomy local form state
  const [groupMode, setGroupMode] = useState<'blacklist' | 'whitelist' | 'disabled'>('blacklist');
  const [groupWhiteText, setGroupWhiteText] = useState('');
  const [groupBlackText, setGroupBlackText] = useState('');
  const [privateMode, setPrivateMode] = useState<'blacklist' | 'whitelist' | 'disabled'>('blacklist');
  const [privateWhiteText, setPrivateWhiteText] = useState('');
  const [privateBlackText, setPrivateBlackText] = useState('');
  const [exemptAdmin, setExemptAdmin] = useState(true);
  const [actionBlackText, setActionBlackText] = useState('');

  const [autonomy, setAutonomy] = useState<SocialAutonomyCfg>({
    enabled: true,
    base_cooldown_minutes: 15,
    min_cooldown_minutes: 2,
    max_cooldown_minutes: 360,
    quiet_hours_start: '00:00',
    quiet_hours_end: '07:30',
    max_group_pings_per_hour: 4,
    recall_tease_enabled: true,
    recall_tease_max_per_day: 2,
    recall_tease_prob: 0.18,
    poke_debounce_seconds: 9,
    auto_approve_acquaintance_friend: true,
    auto_approve_admin_group_invite: true,
  });

  const query = useQuery({
    queryKey: ['persona-configs'],
    queryFn: () => apiFetch<ConfigRow[]>('/api/persona/configs'),
  });

  const aclQ = useQuery({
    queryKey: ['persona-access-control'],
    queryFn: () => apiFetch<AccessControlResponse>('/api/persona/access-control'),
  });

  const approvalsQ = useQuery({
    queryKey: ['persona-approvals'],
    queryFn: () => apiFetch<ApprovalRow[]>('/api/persona/approvals?limit=40'),
  });

  const auditQ = useQuery({
    queryKey: ['persona-action-audit'],
    queryFn: () => apiFetch<AuditLogRow[]>('/api/persona/action-audit?limit=60'),
  });

  useEffect(() => {
    if (!aclQ.data) return;
    setGroupMode(aclQ.data.group_mode);
    setGroupWhiteText(idsToText(aclQ.data.group_whitelist));
    setGroupBlackText(idsToText(aclQ.data.group_blacklist));
    setPrivateMode(aclQ.data.private_mode);
    setPrivateWhiteText(idsToText(aclQ.data.private_whitelist));
    setPrivateBlackText(idsToText(aclQ.data.private_blacklist));
    setExemptAdmin(Boolean(aclQ.data.exempt_admin_qq));
    setActionBlackText(idsToText(aclQ.data.action_blacklist));
    if (aclQ.data.social_autonomy) {
      setAutonomy(aclQ.data.social_autonomy);
    }
  }, [aclQ.data]);

  const saveAclM = useMutation({
    mutationFn: () =>
      apiFetch('/api/persona/access-control', {
        method: 'PUT',
        body: JSON.stringify({
          group_mode: groupMode,
          group_whitelist: parseIdText(groupWhiteText),
          group_blacklist: parseIdText(groupBlackText),
          private_mode: privateMode,
          private_whitelist: parseIdText(privateWhiteText),
          private_blacklist: parseIdText(privateBlackText),
          exempt_admin_qq: exemptAdmin,
          action_blacklist: parseIdText(actionBlackText),
          social_autonomy: autonomy,
        }),
      }),
    onSuccess: () => {
      toast.success('黑白名单与自主社交策略已保存并热生效');
      qc.invalidateQueries({ queryKey: ['persona-access-control'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '保存失败'),
  });

  const resolveApprovalM = useMutation({
    mutationFn: ({ id, action }: { id: number; action: 'approve' | 'reject' }) =>
      apiFetch(`/api/persona/approvals/${id}/resolve`, {
        method: 'POST',
        body: JSON.stringify({ action }),
      }),
    onSuccess: () => {
      toast.success('已执行管理员审批动作');
      qc.invalidateQueries({ queryKey: ['persona-approvals'] });
      qc.invalidateQueries({ queryKey: ['persona-action-audit'] });
      qc.invalidateQueries({ queryKey: ['persona-configs'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '审批失败'),
  });

  const toggleActionBlackM = useMutation({
    mutationFn: ({ qqId, inList }: { qqId: number; inList: boolean }) =>
      apiFetch(`/api/persona/action-blacklist/${qqId}`, { method: inList ? 'DELETE' : 'POST' }),
    onSuccess: () => {
      toast.success('动作黑名单已更新');
      qc.invalidateQueries({ queryKey: ['persona-access-control'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '操作失败'),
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
  const actionBlackSet = new Set(aclQ.data?.action_blacklist || []);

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
            群聊策略、黑白名单与社交自治
          </h1>
          <p className="text-xs text-[var(--text-muted)]">
            配置完全拦截版群聊/私聊黑白名单、弹性防骚扰边界、协议端能力自检与管理员待办审批
          </p>
        </div>
        <Button onClick={() => openEdit()}>
          <Plus className="h-4 w-4" />
          新增群 / 用户阈值覆盖
        </Button>
      </div>

      <Tabs.Root defaultValue="acl" className="space-y-4">
        <Tabs.List className="glass-panel inline-flex flex-wrap rounded-xl p-1 gap-1">
          {[
            ['acl', '黑白名单（完全拦截）'],
            ['autonomy', '自主社交与防骚扰'],
            ['audit', 'HITL 审批与审计账本'],
            ['thresholds', '软切入阈值覆盖'],
          ].map(([val, lbl]) => (
            <Tabs.Trigger
              key={val}
              value={val}
              className="rounded-lg px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] data-[state=active]:bg-[var(--accent)] data-[state=active]:text-white cursor-pointer transition-colors"
            >
              {lbl}
            </Tabs.Trigger>
          ))}
        </Tabs.List>

        {/* Tab 1: Complete-Intercept Group & Private ACL */}
        <Tabs.Content value="acl" className="space-y-4">
          <SectionCard
            title="入站完全拦截控制（群聊 & 私聊）"
            description="被拦截的群聊与私聊消息将在入站首层彻底丢弃：不写消息库、不触发图片视觉/语音识别，也不消耗任何大模型 Token。"
            isLoading={aclQ.isLoading}
            isError={aclQ.isError}
            error={aclQ.error}
            onRetry={() => aclQ.refetch()}
            actions={
              <Button size="sm" loading={saveAclM.isPending} onClick={() => saveAclM.mutate()}>
                <ShieldCheck className="h-3.5 w-3.5" />
                保存黑白名单
              </Button>
            }
          >
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
              <div className="rounded-xl border border-[var(--border-subtle)] p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold text-[var(--text-primary)]">群聊访问策略</span>
                  <Badge variant={groupMode === 'disabled' ? 'err' : groupMode === 'whitelist' ? 'ok' : 'info'}>
                    {groupMode === 'disabled' ? '全部拦截' : groupMode === 'whitelist' ? '仅白名单群' : '黑名单模式'}
                  </Badge>
                </div>
                <Field label="群聊模式">
                  <NativeSelect value={groupMode} onChange={e => setGroupMode(e.target.value as AccessControlResponse['group_mode'])}>
                    <option value="blacklist">黑名单拦截模式（默认放行，拒绝下方群黑名单）</option>
                    <option value="whitelist">白名单模式（仅响应下方群白名单，其余完全拦截）</option>
                    <option value="disabled">全面停用群聊（所有群消息完全拦截）</option>
                  </NativeSelect>
                </Field>
                <Field label="群白名单 ID 列表" hint="支持换行、逗号或空格批量粘贴多个 QQ 群号">
                  <Textarea
                    rows={3}
                    value={groupWhiteText}
                    onChange={e => setGroupWhiteText(e.target.value)}
                    placeholder="例如：100001&#10;100002"
                    className="font-mono text-xs"
                  />
                </Field>
                <Field label="群黑名单 ID 列表" hint="黑名单群内的所有消息与通知均不入库、不消耗记忆与模型">
                  <Textarea
                    rows={3}
                    value={groupBlackText}
                    onChange={e => setGroupBlackText(e.target.value)}
                    placeholder="例如：999001"
                    className="font-mono text-xs"
                  />
                </Field>
              </div>

              <div className="rounded-xl border border-[var(--border-subtle)] p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold text-[var(--text-primary)]">私聊访问策略</span>
                  <Badge variant={privateMode === 'disabled' ? 'err' : privateMode === 'whitelist' ? 'ok' : 'info'}>
                    {privateMode === 'disabled' ? '全部拦截' : privateMode === 'whitelist' ? '仅白名单 QQ' : '黑名单模式'}
                  </Badge>
                </div>
                <Field label="私聊模式">
                  <NativeSelect value={privateMode} onChange={e => setPrivateMode(e.target.value as AccessControlResponse['private_mode'])}>
                    <option value="blacklist">黑名单拦截模式（默认放行，拒绝下方私聊黑名单）</option>
                    <option value="whitelist">白名单模式（仅响应下方私聊白名单，其余完全拦截）</option>
                    <option value="disabled">全面停用私聊（除可选管理员免检外完全拦截）</option>
                  </NativeSelect>
                </Field>
                <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={exemptAdmin}
                    onChange={e => setExemptAdmin(e.target.checked)}
                    className="h-4 w-4 rounded accent-[var(--accent)]"
                  />
                  <span>
                    ADMIN_QQ 免拦截特权 {aclQ.data?.admin_qq ? `(QQ ${aclQ.data.admin_qq})` : ''}（保证主人随时可私聊审批）
                  </span>
                </label>
                <Field label="私聊白名单 QQ 列表">
                  <Textarea
                    rows={3}
                    value={privateWhiteText}
                    onChange={e => setPrivateWhiteText(e.target.value)}
                    placeholder="例如：12345678"
                    className="font-mono text-xs"
                  />
                </Field>
                <Field label="私聊黑名单 QQ 列表" hint="命中后私聊与群内均完全拦截（若需仅禁用跑腿动作，请使用右侧动作黑名单）">
                  <Textarea
                    rows={3}
                    value={privateBlackText}
                    onChange={e => setPrivateBlackText(e.target.value)}
                    placeholder="例如：87654321"
                    className="font-mono text-xs"
                  />
                </Field>
              </div>
            </div>
          </SectionCard>
        </Tabs.Content>

        {/* Tab 2: Autonomous Social & Elastic Anti-Harassment */}
        <Tabs.Content value="autonomy" className="space-y-4">
          <SectionCard
            title="协议端能力探针（CapabilityProbe）"
            description="连接 SnowLuma 时自动探测支持的扩展动作，不支持的动作不会注入模型 tools，彻底根治空口吹牛。"
          >
            <div className="flex flex-wrap gap-2">
              {Object.entries(aclQ.data?.adapter_capabilities || {}).map(([cap, ok]) => (
                <Badge key={cap} variant={ok ? 'ok' : 'neutral'}>
                  {cap}: {ok ? '已就绪' : '已关闭'}
                </Badge>
              ))}
            </div>
          </SectionCard>

          <SectionCard
            title="弹性防骚扰边界 & 自主自治参数"
            actions={
              <Button size="sm" loading={saveAclM.isPending} onClick={() => saveAclM.mutate()}>
                <Sparkles className="h-3.5 w-3.5" />
                保存自主策略
              </Button>
            }
          >
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 text-xs">
              <Field label="基准主动冷却（分钟）">
                <Input
                  type="number"
                  min={1}
                  max={120}
                  value={autonomy.base_cooldown_minutes}
                  onChange={e => setAutonomy(v => ({ ...v, base_cooldown_minutes: Number(e.target.value) || 15 }))}
                />
              </Field>
              <Field label="单群每小时跨群喊人上限">
                <Input
                  type="number"
                  min={1}
                  max={30}
                  value={autonomy.max_group_pings_per_hour}
                  onChange={e => setAutonomy(v => ({ ...v, max_group_pings_per_hour: Number(e.target.value) || 4 }))}
                />
              </Field>
              <Field label="连环戳一戳防抖窗口（秒）">
                <Input
                  type="number"
                  min={0}
                  max={30}
                  value={autonomy.poke_debounce_seconds}
                  onChange={e => setAutonomy(v => ({ ...v, poke_debounce_seconds: Number(e.target.value) || 0 }))}
                />
              </Field>
              <Field label="夜间保护起始 (HH:MM)">
                <Input
                  value={autonomy.quiet_hours_start}
                  onChange={e => setAutonomy(v => ({ ...v, quiet_hours_start: e.target.value }))}
                />
              </Field>
              <Field label="夜间保护结束 (HH:MM)">
                <Input
                  value={autonomy.quiet_hours_end}
                  onChange={e => setAutonomy(v => ({ ...v, quiet_hours_end: e.target.value }))}
                />
              </Field>
              <Field label="秒撤回轻调侃单群每日上限">
                <Input
                  type="number"
                  min={0}
                  max={10}
                  value={autonomy.recall_tease_max_per_day}
                  onChange={e => setAutonomy(v => ({ ...v, recall_tease_max_per_day: Number(e.target.value) || 0 }))}
                />
              </Field>
            </div>

            <div className="mt-4 grid grid-cols-1 gap-2.5 sm:grid-cols-2 text-xs text-[var(--text-secondary)]">
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={autonomy.enabled}
                  onChange={e => setAutonomy(v => ({ ...v, enabled: e.target.checked }))}
                  className="h-4 w-4 rounded accent-[var(--accent)]"
                />
                <span>启用主脑 QQ 社交工具（喊人 / 戳一戳 / 看群近况 / 贴表情）</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={autonomy.recall_tease_enabled}
                  onChange={e => setAutonomy(v => ({ ...v, recall_tease_enabled: e.target.checked }))}
                  className="h-4 w-4 rounded accent-[var(--accent)]"
                />
                <span>启用 30s 内熟人秒撤回低概率调侃（绝不复述撤回内容）</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={autonomy.auto_approve_acquaintance_friend}
                  onChange={e => setAutonomy(v => ({ ...v, auto_approve_acquaintance_friend: e.target.checked }))}
                  className="h-4 w-4 rounded accent-[var(--accent)]"
                />
                <span>同白名单群活跃熟人加好友自动通过</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={autonomy.auto_approve_admin_group_invite}
                  onChange={e => setAutonomy(v => ({ ...v, auto_approve_admin_group_invite: e.target.checked }))}
                  className="h-4 w-4 rounded accent-[var(--accent)]"
                />
                <span>管理员邀请进群自动同意（其他人一律请示管理员且新群默认静默）</span>
              </label>
            </div>

            <div className="mt-4">
              <Field
                label="动作黑名单 QQ（仅禁止代喊/跑腿与戳一戳反击，仍允许正常群聊）"
                hint="可在下方审计账本中一键将反复戏弄 Bot 的账号加入动作黑名单"
              >
                <Textarea
                  rows={2}
                  value={actionBlackText}
                  onChange={e => setActionBlackText(e.target.value)}
                  placeholder="输入要禁用跑腿动作的 QQ 号，逗号或换行分隔"
                  className="font-mono text-xs"
                />
              </Field>
            </div>
          </SectionCard>
        </Tabs.Content>

        {/* Tab 3: HITL Approvals & Action Audit Ledger */}
        <Tabs.Content value="audit" className="space-y-4">
          <SectionCard
            title="管理员待审批队列（HITL · 24h 超时自动挂起失效）"
            isLoading={approvalsQ.isLoading}
            isError={approvalsQ.isError}
            error={approvalsQ.error}
            onRetry={() => approvalsQ.refetch()}
          >
            {!approvalsQ.data?.length ? (
              <EmptyState icon={<UserCheck className="h-6 w-6" />} title="暂无待办审批记录" />
            ) : (
              <div className="space-y-2.5 text-xs">
                {approvalsQ.data.map(ap => (
                  <div key={ap.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] p-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={ap.status === 'pending' ? 'warn' : ap.status === 'approved' ? 'ok' : 'neutral'}>
                          #{ap.approval_code} · {ap.status}
                        </Badge>
                        <strong className="text-[var(--text-primary)]">{ap.event_type}</strong>
                        <span className="font-mono text-[var(--text-muted)]">
                          申请人 {ap.requester_name || ap.requester_qq} (QQ:{ap.requester_qq})
                          {ap.group_id ? ` · 群 ${ap.group_id}` : ''}
                        </span>
                      </div>
                      <p className="text-[var(--text-secondary)]">
                        {ap.comment || '(无验证备注)'} · 过期 {formatLocalTime(ap.expires_at)}
                      </p>
                    </div>
                    {ap.status === 'pending' && (
                      <div className="flex gap-1.5">
                        <Button
                          size="sm"
                          variant="secondary"
                          loading={resolveApprovalM.isPending}
                          onClick={() => resolveApprovalM.mutate({ id: ap.id, action: 'approve' })}
                        >
                          <Check className="h-3.5 w-3.5" />
                          同意
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          loading={resolveApprovalM.isPending}
                          onClick={() => resolveApprovalM.mutate({ id: ap.id, action: 'reject' })}
                        >
                          <X className="h-3.5 w-3.5" />
                          拒绝
                        </Button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </SectionCard>

          <SectionCard
            title="动作审计账本（action_audit_logs）"
            description="完整记录跨群喊人、戳一戳、看群记录、贴表情与加好友/加群决策来源与 OneBot 回执"
            isLoading={auditQ.isLoading}
            isError={auditQ.isError}
            error={auditQ.error}
            onRetry={() => auditQ.refetch()}
          >
            {!auditQ.data?.length ? (
              <EmptyState icon={<ShieldAlert className="h-6 w-6" />} title="暂无动作审计记录" />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-[var(--border-strong)] font-mono text-[11px] text-[var(--text-muted)]">
                      <th className="py-2 pr-3">时间</th>
                      <th className="py-2 pr-3">动作</th>
                      <th className="py-2 pr-3">发起 QQ</th>
                      <th className="py-2 pr-3">群 / 目标</th>
                      <th className="py-2 pr-3">决策与结果</th>
                      <th className="py-2 pr-3">摘要</th>
                      <th className="py-2 text-right">动作限制</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)]">
                    {auditQ.data.map(log => {
                      const inBlack = Boolean(log.actor_qq && actionBlackSet.has(log.actor_qq));
                      return (
                        <tr key={log.id}>
                          <td className="py-2 pr-3 font-mono text-[11px] text-[var(--text-muted)]">
                            {formatLocalTime(log.created_at)}
                          </td>
                          <td className="py-2 pr-3 font-mono font-semibold text-[var(--text-primary)]">
                            {log.action_type}
                          </td>
                          <td className="py-2 pr-3 font-mono">{log.actor_qq ?? '-'}</td>
                          <td className="py-2 pr-3 font-mono">
                            {log.group_id ? `群${log.group_id}` : '-'}{log.target_qq ? ` -> ${log.target_qq}` : ''}
                          </td>
                          <td className="py-2 pr-3">
                            <Badge variant={log.status === 'ok' || log.status === 'approved' ? 'ok' : log.decision_source === 'blocked' ? 'err' : 'warn'}>
                              {log.decision_source} · {log.status}
                            </Badge>
                          </td>
                          <td className="py-2 pr-3 text-[var(--text-secondary)]">{log.summary}</td>
                          <td className="py-2 text-right">
                            {log.actor_qq ? (
                              <Button
                                size="sm"
                                variant={inBlack ? 'outline' : 'danger'}
                                loading={toggleActionBlackM.isPending}
                                onClick={() => toggleActionBlackM.mutate({ qqId: log.actor_qq!, inList: inBlack })}
                              >
                                <Ban className="h-3.5 w-3.5" />
                                {inBlack ? '移出黑名单' : '禁跑腿'}
                              </Button>
                            ) : (
                              '-'
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </SectionCard>
        </Tabs.Content>

        {/* Tab 4: Original soft_entry_threshold overrides */}
        <Tabs.Content value="thresholds">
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
        </Tabs.Content>
      </Tabs.Root>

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
