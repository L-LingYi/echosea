import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { apiFetch } from '@/lib/api';
import { Button } from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/FormControls';
import { SlideOverSheet } from '@/components/ui/Overlays';

export interface ProfileSection {
  relationship?: {
    preferred_address?: string;
    interaction_style?: string;
    boundaries?: string[];
  };
  stable_traits?: {
    interests?: string[];
    expertise?: string[];
    schedule_habits?: string[];
  };
  recent_states?: Array<{ text: string; created_at?: string; expires_at?: string }>;
  candidate_clues?: Array<{ value: string; count?: number }>;
  interests?: string[];
}

export interface IdentityRecord {
  qq_id: number;
  nickname: string;
  group_cards: Record<string, string>;
  known_names: string[];
  relationship_level: number;
  relationship_tier: string;
  relationship_tier_label: string;
  public_profile: ProfileSection;
  private_profile: ProfileSection;
  last_seen_at?: string;
}

const splitCsv = (val: string) => val.split(/[,，]/).map(x => x.trim()).filter(Boolean);
const joinCsv = (arr?: string[]) => (Array.isArray(arr) ? arr.join(', ') : '');

function buildStates(rawList: ProfileSection['recent_states'], texts: string[]) {
  const now = new Date();
  const exp = new Date(now.getTime() + 10 * 86400 * 1000).toISOString();
  const byText = new Map((rawList || []).map(s => [s.text, s]));
  return texts.map(t => byText.get(t) || { text: t, created_at: now.toISOString(), expires_at: exp });
}

export function IdentityProfileSheet({
  identity,
  open,
  onOpenChange,
}: {
  identity: IdentityRecord | null;
  open: boolean;
  onOpenChange: (v: boolean) => void;
}) {
  const qc = useQueryClient();
  const pub = identity?.public_profile || {};
  const priv = identity?.private_profile || {};

  const [nickname, setNickname] = useState(identity?.nickname || '');
  const [relLevel, setRelLevel] = useState(String(identity?.relationship_level || 0));

  const [pubAddr, setPubAddr] = useState(pub.relationship?.preferred_address || '');
  const [pubStyle, setPubStyle] = useState(pub.relationship?.interaction_style || '');
  const [pubBound, setPubBound] = useState(joinCsv(pub.relationship?.boundaries));
  const [pubInterests, setPubInterests] = useState(joinCsv(pub.stable_traits?.interests || pub.interests));
  const [pubExpertise, setPubExpertise] = useState(joinCsv(pub.stable_traits?.expertise));
  const [pubSchedule, setPubSchedule] = useState(joinCsv(pub.stable_traits?.schedule_habits));
  const [pubStates, setPubStates] = useState(joinCsv((pub.recent_states || []).map(s => s.text)));

  const [privAddr, setPrivAddr] = useState(priv.relationship?.preferred_address || '');
  const [privStyle, setPrivStyle] = useState(priv.relationship?.interaction_style || '');
  const [privBound, setPrivBound] = useState(joinCsv(priv.relationship?.boundaries));
  const [privInterests, setPrivInterests] = useState(joinCsv(priv.stable_traits?.interests || priv.interests));
  const [privExpertise, setPrivExpertise] = useState(joinCsv(priv.stable_traits?.expertise));
  const [privSchedule, setPrivSchedule] = useState(joinCsv(priv.stable_traits?.schedule_habits));
  const [privStates, setPrivStates] = useState(joinCsv((priv.recent_states || []).map(s => s.text)));

  const saveM = useMutation({
    mutationFn: () => {
      if (!identity) throw new Error('无目标身份');
      const publicProfile = {
        relationship: {
          preferred_address: pubAddr.trim(),
          interaction_style: pubStyle.trim(),
          boundaries: splitCsv(pubBound),
        },
        stable_traits: {
          interests: splitCsv(pubInterests),
          expertise: splitCsv(pubExpertise),
          schedule_habits: splitCsv(pubSchedule),
        },
        candidate_clues: pub.candidate_clues || [],
        recent_states: buildStates(pub.recent_states, splitCsv(pubStates)),
      };
      const privateProfile = {
        relationship: {
          preferred_address: privAddr.trim(),
          interaction_style: privStyle.trim(),
          boundaries: splitCsv(privBound),
        },
        stable_traits: {
          interests: splitCsv(privInterests),
          expertise: splitCsv(privExpertise),
          schedule_habits: splitCsv(privSchedule),
        },
        candidate_clues: priv.candidate_clues || [],
        recent_states: buildStates(priv.recent_states, splitCsv(privStates)),
      };
      return apiFetch(`/api/memory/identities/${identity.qq_id}`, {
        method: 'PATCH',
        body: JSON.stringify({
          nickname: nickname.trim(),
          relationship_level: parseInt(relLevel, 10) || 0,
          public_profile: publicProfile,
          private_profile: privateProfile,
        }),
      });
    },
    onSuccess: () => {
      toast.success(`已更新 QQ ${identity?.qq_id} 的四维画像`);
      onOpenChange(false);
      qc.invalidateQueries({ queryKey: ['memory-identities'] });
      qc.invalidateQueries({ queryKey: ['memory-graph'] });
    },
    onError: err => toast.error(err instanceof Error ? err.message : '更新画像失败'),
  });

  return (
    <SlideOverSheet
      open={open}
      onOpenChange={onOpenChange}
      title={`编辑四维画像 · QQ ${identity?.qq_id || ''}`}
      description="公开画像群聊可见，私聊画像严格半隔离，不会在群聊中泄露"
    >
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-3">
          <Field label="昵称">
            <Input value={nickname} onChange={e => setNickname(e.target.value)} />
          </Field>
          <Field label="熟度分 (0-100+)">
            <Input type="number" value={relLevel} onChange={e => setRelLevel(e.target.value)} />
          </Field>
        </div>

        <div className="rounded-xl border border-[var(--border-subtle)] p-3 space-y-2.5">
          <div className="text-xs font-semibold text-[var(--info-fg)]">群聊公开画像 (public_profile)</div>
          <div className="grid grid-cols-2 gap-2">
            <Field label="习惯称呼"><Input value={pubAddr} onChange={e => setPubAddr(e.target.value)} /></Field>
            <Field label="互动分寸"><Input value={pubStyle} onChange={e => setPubStyle(e.target.value)} /></Field>
          </div>
          <Field label="明确雷区（逗号分隔）"><Input value={pubBound} onChange={e => setPubBound(e.target.value)} /></Field>
          <Field label="稳定兴趣（逗号分隔）"><Input value={pubInterests} onChange={e => setPubInterests(e.target.value)} /></Field>
          <div className="grid grid-cols-2 gap-2">
            <Field label="擅长领域"><Input value={pubExpertise} onChange={e => setPubExpertise(e.target.value)} /></Field>
            <Field label="作息习惯"><Input value={pubSchedule} onChange={e => setPubSchedule(e.target.value)} /></Field>
          </div>
          <Field label="近期动态状态（逗号分隔）"><Input value={pubStates} onChange={e => setPubStates(e.target.value)} /></Field>
        </div>

        <div className="rounded-xl border border-[var(--err-border)] p-3 space-y-2.5">
          <div className="text-xs font-semibold text-[var(--err-fg)]">🔒 私聊半隔离画像 (private_profile)</div>
          <div className="grid grid-cols-2 gap-2">
            <Field label="私聊称呼"><Input value={privAddr} onChange={e => setPrivAddr(e.target.value)} /></Field>
            <Field label="私聊互动分寸"><Input value={privStyle} onChange={e => setPrivStyle(e.target.value)} /></Field>
          </div>
          <Field label="私聊雷区"><Input value={privBound} onChange={e => setPrivBound(e.target.value)} /></Field>
          <Field label="私聊兴趣"><Input value={privInterests} onChange={e => setPrivInterests(e.target.value)} /></Field>
          <div className="grid grid-cols-2 gap-2">
            <Field label="私聊擅长"><Input value={privExpertise} onChange={e => setPrivExpertise(e.target.value)} /></Field>
            <Field label="私聊作息"><Input value={privSchedule} onChange={e => setPrivSchedule(e.target.value)} /></Field>
          </div>
          <Field label="私聊近期状态"><Input value={privStates} onChange={e => setPrivStates(e.target.value)} /></Field>
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <Button variant="outline" onClick={() => onOpenChange(false)}>取消</Button>
          <Button loading={saveM.isPending} onClick={() => saveM.mutate()}>保存四维画像</Button>
        </div>
      </div>
    </SlideOverSheet>
  );
}
