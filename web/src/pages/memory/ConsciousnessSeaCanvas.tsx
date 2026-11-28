import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Pause, Play, RotateCcw, ZoomIn, ZoomOut } from 'lucide-react';
import { toast } from 'sonner';
import { apiFetch } from '@/lib/api';
import { Badge, SectionCard } from '@/components/ui/Primitives';
import { Button } from '@/components/ui/Button';
import { Input, NativeSelect } from '@/components/ui/FormControls';
import { cn } from '@/lib/utils';
import type { IdentityRecord } from './IdentityProfileSheet';

interface SeaNode {
  id: string;
  label: string;
  layer: string;
  size: number;
  summary: string;
  detail: Record<string, unknown>;
  x?: number;
  y?: number;
  z?: number;
}

interface SeaEdge {
  source: string;
  target: string;
  relation: string;
}

interface SeaGraphResponse {
  nodes: SeaNode[];
  edges: SeaEdge[];
  stats: Record<string, number>;
}

const LAYER_COLORS: Record<string, string> = {
  L5_self: '#38bdf8',
  group: '#60a5fa',
  L4_identity: '#34d399',
  L2_ambient: '#22d3ee',
  L3_public_episode: '#818cf8',
  L3_private_episode: '#fb7185',
  L4_slang: '#fb923c',
};

const LAYER_NAMES: Record<string, string> = {
  L5_self: 'L5 自我核心',
  group: '群聊记忆域',
  L4_identity: 'L4 熟人名片',
  L2_ambient: 'L2 边缘旁听',
  L3_public_episode: 'L3 群情景记忆',
  L3_private_episode: 'L3 私聊半隔离',
  L4_slang: 'L4 群黑话',
};

export default function ConsciousnessSeaCanvas({
  includeArchived,
  onEditIdentity,
  onForgetUser,
}: {
  includeArchived: boolean;
  onEditIdentity: (ident: IdentityRecord) => void;
  onForgetUser: (qqId: number) => void;
}) {
  const qc = useQueryClient();
  const canvasRef = useRef<HTMLCanvasElement>(null);

  const [mode3d, setMode3d] = useState(true);
  const [autoRotate, setAutoRotate] = useState(true);
  const [groupFilter, setGroupFilter] = useState('all');
  const [searchQ, setSearchQ] = useState('');
  const [selected, setSelected] = useState<SeaNode | null>(null);
  const [hovered, setHovered] = useState<SeaNode | null>(null);

  const camRef = useRef({
    yaw: 0.35,
    pitch: 0.28,
    distance: 560,
    goalYaw: 0.35,
    goalPitch: 0.28,
    goalDistance: 560,
    tick: 0,
    dragging: false,
    lastX: 0,
    lastY: 0,
    moved: false,
    hitTargets: [] as Array<{ node: SeaNode; sx: number; sy: number; r: number }>,
  });

  const graphQ = useQuery({
    queryKey: ['memory-graph', includeArchived],
    queryFn: () =>
      apiFetch<SeaGraphResponse>(`/api/memory/graph?include_archived=${includeArchived ? 'true' : 'false'}`),
  });

  const laidOut = useMemo(() => {
    const rawNodes = (graphQ.data?.nodes || []).map(n => ({ ...n }));
    const rawEdges = graphQ.data?.edges || [];
    const byId = Object.fromEntries(rawNodes.map(n => [n.id, n]));

    const core = byId.self_core;
    if (core) {
      core.x = 0;
      core.y = 0;
      core.z = 0;
    }

    const people = rawNodes.filter(n => n.layer === 'L4_identity');
    const groups = rawNodes.filter(n => n.layer === 'group');
    const golden = Math.PI * (3 - Math.sqrt(5));

    people.forEach((p, idx) => {
      const rel = Number(p.detail?.relationship_level || 0);
      const radius = Math.max(150, 275 - Math.min(100, rel * 1.1)) + (idx % 3) * 20;
      const theta = people.length <= 6 ? (idx / Math.max(1, people.length)) * Math.PI * 2 + 0.4 : idx * golden;
      p.x = Math.cos(theta) * radius;
      p.z = Math.sin(theta) * radius;
      p.y = Math.sin(idx * 1.6 + 0.4) * 65;
    });

    groups.forEach((g, idx) => {
      const theta = (idx / Math.max(1, groups.length)) * Math.PI * 2 + Math.PI / 4;
      g.x = Math.cos(theta) * 210;
      g.z = Math.sin(theta) * 210;
      g.y = idx % 2 === 0 ? -105 : 105;
    });

    rawNodes.forEach((n, idx) => {
      if (typeof n.x === 'number') return;
      const pKey = n.detail?.qq_id ? `qq_${n.detail.qq_id}` : null;
      const gKey = n.detail?.group_id ? `group_${n.detail.group_id}` : null;
      const parent = (pKey && byId[pKey]) || (gKey && byId[gKey]) || core;
      const ang = (idx * 2.1) % (Math.PI * 2);
      const r = 85 + (idx % 3) * 18;
      n.x = (parent?.x || 0) + Math.cos(ang) * r;
      n.z = (parent?.z || 0) + Math.sin(ang) * r;
      n.y = (parent?.y || 0) + (n.layer === 'L3_private_episode' ? -45 : (idx % 2 === 0 ? 32 : -32));
    });

    return { nodes: rawNodes, byId, edges: rawEdges };
  }, [graphQ.data]);

  useEffect(() => {
    if (!selected && laidOut.nodes.length) {
      setSelected(laidOut.nodes.find(n => n.layer === 'L4_identity') || laidOut.nodes[0]);
    }
  }, [laidOut.nodes, selected]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    let rafId = 0;
    const step = () => {
      const rect = canvas.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        if (canvas.width !== Math.round(rect.width * dpr) || canvas.height !== Math.round(rect.height * dpr)) {
          canvas.width = Math.round(rect.width * dpr);
          canvas.height = Math.round(rect.height * dpr);
        }
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        const W = rect.width;
        const H = rect.height;
        ctx.clearRect(0, 0, W, H);

        const cam = camRef.current;
        cam.tick += 0.016;
        if (autoRotate && mode3d && !cam.dragging) cam.goalYaw += 0.002;
        cam.yaw += (cam.goalYaw - cam.yaw) * 0.12;
        cam.pitch += (cam.goalPitch - cam.pitch) * 0.12;
        cam.distance += (cam.goalDistance - cam.distance) * 0.12;

        const cosY = Math.cos(cam.yaw);
        const sinY = Math.sin(cam.yaw);
        const cosP = Math.cos(cam.pitch);
        const sinP = Math.sin(cam.pitch);

        const project = (wx: number, wy: number, wz: number) => {
          const rx = wx * cosY - wz * sinY;
          const rz1 = wx * sinY + wz * cosY;
          const ry = wy * cosP - rz1 * sinP;
          const rz = wy * sinP + rz1 * cosP;
          const depth = cam.distance + rz;
          if (depth < 40) return null;
          const scale = 650 / depth;
          return { sx: W / 2 + rx * scale, sy: H / 2 + ry * scale, scale, depth };
        };

        const visNodes = laidOut.nodes.filter(n => {
          if (groupFilter === 'all') return true;
          if (n.id === 'self_core') return true;
          const gid = Number(groupFilter);
          if (n.layer === 'group') return Number(n.detail?.group_id) === gid;
          if (n.detail?.group_id) return Number(n.detail.group_id) === gid;
          const cards = (n.detail?.group_cards as Record<string, string>) || {};
          return Object.prototype.hasOwnProperty.call(cards, String(gid));
        });

        const projected = new Map<string, { sx: number; sy: number; scale: number; depth: number }>();
        const sorted: Array<{ node: SeaNode; proj: { sx: number; sy: number; scale: number; depth: number } }> = [];
        for (const n of visNodes) {
          const p = project(n.x || 0, n.y || 0, n.z || 0);
          if (!p) continue;
          projected.set(n.id, p);
          sorted.push({ node: n, proj: p });
        }
        sorted.sort((a, b) => b.proj.depth - a.proj.depth);

        // Edges
        for (const e of laidOut.edges) {
          const ps = projected.get(e.source);
          const pt = projected.get(e.target);
          if (!ps || !pt) continue;
          const isPriv = e.relation.includes('私密');
          ctx.save();
          ctx.strokeStyle = isPriv ? 'rgba(251,113,133,0.45)' : 'rgba(148,163,184,0.24)';
          if (isPriv) ctx.setLineDash([4, 4]);
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(ps.sx, ps.sy);
          ctx.lineTo(pt.sx, pt.sy);
          ctx.stroke();
          ctx.restore();
        }

        // Nodes
        const q = searchQ.trim().toLowerCase();
        const hits: Array<{ node: SeaNode; sx: number; sy: number; r: number }> = [];
        for (const { node: n, proj: p } of sorted) {
          const col = LAYER_COLORS[n.layer] || '#60a5fa';
          const isCore = n.id === 'self_core';
          const isSel = selected?.id === n.id;
          const isHov = hovered?.id === n.id;
          const isMatch = Boolean(
            q && (n.label.toLowerCase().includes(q) || n.summary.toLowerCase().includes(q) || String(n.detail?.qq_id || '').includes(q)),
          );
          const r = Math.max(3.5, (isCore ? 12 : n.layer === 'L4_identity' ? 7 : 5) * p.scale * (isHov ? 1.25 : 1));
          ctx.save();
          ctx.globalAlpha = q && !isMatch && !isCore ? 0.25 : 0.95;

          const grad = ctx.createRadialGradient(p.sx, p.sy, 0.5, p.sx, p.sy, r * 3);
          grad.addColorStop(0, col);
          grad.addColorStop(1, 'rgba(0,0,0,0)');
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.arc(p.sx, p.sy, r * 3, 0, Math.PI * 2);
          ctx.fill();

          ctx.fillStyle = col;
          ctx.beginPath();
          ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
          ctx.fill();

          if (isSel || isHov || isMatch) {
            ctx.strokeStyle = '#ffffff';
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(p.sx, p.sy, r + 4, 0, Math.PI * 2);
            ctx.stroke();
          }

          ctx.font = `${isCore || isSel ? '700' : '500'} 11px sans-serif`;
          ctx.textAlign = 'center';
          ctx.fillStyle = '#e2e8f0';
          ctx.fillText(n.label.slice(0, 14), p.sx, p.sy - r - 6);
          ctx.restore();
          hits.push({ node: n, sx: p.sx, sy: p.sy, r: Math.max(14, r + 8) });
        }
        cam.hitTargets = hits.reverse();
      }
      rafId = requestAnimationFrame(step);
    };
    step();
    return () => cancelAnimationFrame(rafId);
  }, [laidOut, autoRotate, mode3d, groupFilter, searchQ, selected, hovered]);

  const patchEpisodeM = useMutation({
    mutationFn: ({ id, patch }: { id: number; patch: Record<string, unknown> }) =>
      apiFetch(`/api/memory/episodes/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
    onSuccess: () => {
      toast.success('情景状态已更新');
      qc.invalidateQueries({ queryKey: ['memory-graph'] });
    },
  });

  const groupNodes = laidOut.nodes.filter(n => n.layer === 'group');

  return (
    <SectionCard
      title="3D 意识海交互星图"
      description="按需懒加载模块 · 拖拽旋转、滚轮缩放、点击星点在右侧检查关联记忆"
      isLoading={graphQ.isLoading}
      isError={graphQ.isError}
      error={graphQ.error}
      onRetry={() => graphQ.refetch()}
      actions={
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" variant="outline" onClick={() => { camRef.current.goalDistance = Math.max(240, camRef.current.goalDistance / 1.25); }}>
            <ZoomIn className="h-3.5 w-3.5" />
          </Button>
          <Button size="sm" variant="outline" onClick={() => { camRef.current.goalDistance = Math.min(1200, camRef.current.goalDistance * 1.25); }}>
            <ZoomOut className="h-3.5 w-3.5" />
          </Button>
          <Button size="sm" variant="outline" onClick={() => { setAutoRotate(r => !r); }}>
            {autoRotate ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            {autoRotate ? '暂停' : '自转'}
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              const next3d = !mode3d;
              setMode3d(next3d);
              if (!next3d) {
                camRef.current.goalYaw = 0;
                camRef.current.goalPitch = 0;
                setAutoRotate(false);
              }
            }}
          >
            {mode3d ? '3D' : '2D'}
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              camRef.current.goalYaw = 0.35;
              camRef.current.goalPitch = 0.28;
              camRef.current.goalDistance = 560;
              setMode3d(true);
              setAutoRotate(true);
            }}
          >
            <RotateCcw className="h-3.5 w-3.5" />
            重置
          </Button>
        </div>
      }
    >
      <div className="mb-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
        <Input
          value={searchQ}
          onChange={e => setSearchQ(e.target.value)}
          placeholder="在星图中高亮昵称、QQ 或关键词..."
        />
        <NativeSelect value={groupFilter} onChange={e => setGroupFilter(e.target.value)}>
          <option value="all">全部群域 ({groupNodes.length})</option>
          {groupNodes.map(g => (
            <option key={g.id} value={String(g.detail?.group_id || '')}>
              {g.label}
            </option>
          ))}
        </NativeSelect>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="relative h-[440px] lg:col-span-2 overflow-hidden rounded-xl bg-slate-950 border border-slate-800">
          <canvas
            ref={canvasRef}
            className="h-full w-full cursor-grab active:cursor-grabbing"
            onPointerDown={e => {
              camRef.current.dragging = true;
              camRef.current.moved = false;
              camRef.current.lastX = e.clientX;
              camRef.current.lastY = e.clientY;
            }}
            onPointerMove={e => {
              const rect = e.currentTarget.getBoundingClientRect();
              const x = e.clientX - rect.left;
              const y = e.clientY - rect.top;
              if (camRef.current.dragging) {
                const dx = e.clientX - camRef.current.lastX;
                const dy = e.clientY - camRef.current.lastY;
                if (Math.hypot(dx, dy) > 3) camRef.current.moved = true;
                camRef.current.goalYaw += dx * 0.008;
                camRef.current.goalPitch = Math.max(-1.2, Math.min(1.2, camRef.current.goalPitch + dy * 0.008));
                camRef.current.lastX = e.clientX;
                camRef.current.lastY = e.clientY;
                setAutoRotate(false);
                return;
              }
              const hit = camRef.current.hitTargets.find(t => Math.hypot(t.sx - x, t.sy - y) <= t.r);
              setHovered(hit?.node || null);
            }}
            onPointerUp={e => {
              const wasMoved = camRef.current.moved;
              camRef.current.dragging = false;
              if (!wasMoved) {
                const rect = e.currentTarget.getBoundingClientRect();
                const x = e.clientX - rect.left;
                const y = e.clientY - rect.top;
                const hit = camRef.current.hitTargets.find(t => Math.hypot(t.sx - x, t.sy - y) <= t.r);
                if (hit) setSelected(hit.node);
              }
            }}
            onWheel={e => {
              e.preventDefault();
              camRef.current.goalDistance = Math.max(240, Math.min(1200, camRef.current.goalDistance + e.deltaY * 0.5));
            }}
          />
          {hovered && (
            <div className="pointer-events-none absolute left-3 top-3 rounded-lg bg-slate-900/90 border border-slate-700 px-3 py-2 text-xs text-slate-100 shadow-lg max-w-xs">
              <div className="font-semibold">{hovered.label}</div>
              <div className="text-[11px] text-slate-300">{hovered.summary}</div>
            </div>
          )}
        </div>

        {/* Node Inspector */}
        <div className="data-guardrail rounded-xl border border-[var(--border-subtle)] p-4 space-y-3 overflow-y-auto max-h-[440px]">
          {!selected ? (
            <div className="text-xs text-[var(--text-muted)]">点击左侧任意星海节点查看详情</div>
          ) : (
            <>
              <Badge variant={selected.layer === 'L3_private_episode' ? 'err' : 'info'}>
                {LAYER_NAMES[selected.layer] || selected.layer}
              </Badge>
              <div className="text-sm font-bold text-[var(--text-primary)]">{selected.label}</div>
              <p className="text-xs text-[var(--text-secondary)]">{selected.summary}</p>
              {selected.layer === 'L4_identity' && Boolean(selected.detail?.qq_id) && (
                <div className="flex flex-wrap gap-2 pt-1">
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => onEditIdentity(selected.detail as unknown as IdentityRecord)}
                  >
                    编辑四维画像
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    onClick={() => onForgetUser(Number(selected.detail.qq_id))}
                  >
                    一键忘却
                  </Button>
                </div>
              )}
              {(selected.layer === 'L3_public_episode' || selected.layer === 'L3_private_episode') && Boolean(selected.detail?.id) && (
                <div className="space-y-2 pt-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] text-[var(--text-muted)]">情境隐私层级:</span>
                    {(['L0', 'L1', 'L2'] as const).map(tier => {
                      const active = String(selected.detail?.privacy_tier || 'L2') === tier;
                      return (
                        <Button
                          key={tier}
                          size="sm"
                          variant={active ? 'primary' : 'outline'}
                          onClick={() => {
                            patchEpisodeM.mutate({
                              id: Number(selected.detail.id),
                              patch: { privacy_tier: tier },
                            });
                            setSelected(prev => (prev ? { ...prev, detail: { ...prev.detail, privacy_tier: tier } } : prev));
                          }}
                        >
                          {tier}
                        </Button>
                      );
                    })}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() =>
                        patchEpisodeM.mutate({
                          id: Number(selected.detail.id),
                          patch: { is_archived: !selected.detail.is_archived },
                        })
                      }
                    >
                      {selected.detail.is_archived ? '取消归档' : '归档记忆'}
                    </Button>
                  </div>
                </div>
              )}
              <div className="border-t border-[var(--border-subtle)] pt-2.5 space-y-1">
                <div className="text-[11px] font-semibold text-[var(--text-muted)]">关联节点</div>
                {laidOut.edges
                  .filter(e => e.source === selected.id || e.target === selected.id)
                  .slice(0, 12)
                  .map((e, i) => {
                    const otherId = e.source === selected.id ? e.target : e.source;
                    const other = laidOut.byId[otherId];
                    if (!other) return null;
                    return (
                      <button
                        key={i}
                        type="button"
                        onClick={() => setSelected(other)}
                        className={cn(
                          'flex w-full items-center justify-between rounded px-2 py-1 text-left text-xs hover:bg-black/5 dark:hover:bg-white/5 cursor-pointer',
                        )}
                      >
                        <span className="truncate font-medium text-[var(--text-primary)]">{other.label}</span>
                        <span className="text-[11px] text-[var(--text-muted)]">{e.relation}</span>
                      </button>
                    );
                  })}
              </div>
            </>
          )}
        </div>
      </div>
    </SectionCard>
  );
}
