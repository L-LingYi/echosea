import { useCallback, useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import { HeartHandshake, Loader2, RefreshCw, Search, X } from "lucide-react";
import { ApiError, fetchIdentities } from "../api/client";
import { PersonInspectorSheet } from "../components/PersonInspectorSheet";
import type { IdentityProfile } from "../types/console";

interface PeoplePageProps {
  token: string;
  onUnauthorized: () => void;
}

function extractQqNumber(person: IdentityProfile): string | null {
  const bindings = person.platform_bindings || {};
  for (const key of Object.keys(bindings)) {
    const match = key.match(/(?:qq|snowluma|onebot):(\d{5,12})$/i);
    if (match) return match[1];
  }
  const idMatch = person.canonical_id.match(/(\d{5,12})$/);
  return idMatch ? idMatch[1] : null;
}

function PersonAvatar({ person }: { person: IdentityProfile }) {
  const qq = useMemo(() => extractQqNumber(person), [person]);
  const [imgFailed, setImgFailed] = useState(false);
  const initial = (person.primary_alias || "?").trim().slice(0, 1);

  if (qq && !imgFailed) {
    return (
      <img
        src={`https://q1.qlogo.cn/g?b=qq&nk=${qq}&s=100`}
        alt={person.primary_alias}
        loading="lazy"
        onError={() => setImgFailed(true)}
        className="h-12 w-12 shrink-0 rounded-full object-cover ring-1 ring-black/[0.06] dark:ring-white/[0.1]"
      />
    );
  }

  return (
    <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-sky-400/25 via-indigo-400/20 to-amber-300/25 text-[17px] font-semibold text-zinc-800 ring-1 ring-black/[0.06] dark:text-zinc-100 dark:ring-white/[0.1]">
      {initial}
    </div>
  );
}

export function PeoplePage({ token, onUnauthorized }: PeoplePageProps) {
  const [people, setPeople] = useState<IdentityProfile[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<IdentityProfile | null>(null);

  const load = useCallback(
    async (silent = false) => {
      if (silent) setRefreshing(true);
      else setLoading(true);
      try {
        const items = await fetchIdentities(token);
        setPeople(items);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
        }
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [token, onUnauthorized]
  );

  useEffect(() => {
    void load(false);
  }, [load]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const sorted = [...people].sort((a, b) => b.intimacy - a.intimacy);
    if (!q) return sorted;
    return sorted.filter((p) => {
      const hay = [
        p.primary_alias,
        ...(p.nicknames || []),
        p.interaction_style || "",
        p.canonical_id,
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [people, query]);

  const handleUpdated = (updated: IdentityProfile) => {
    setPeople((prev) =>
      prev.map((p) => (p.canonical_id === updated.canonical_id ? updated : p))
    );
    setSelected(updated);
  };

  return (
    <div className="space-y-4">
      {/* Top Search Bar */}
      <div className="flex items-center gap-2">
        <div className="surface-card relative flex min-h-[46px] flex-1 items-center rounded-full px-4">
          <Search className="mr-2.5 h-4 w-4 shrink-0 text-zinc-400" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜称呼、外号或相处基调…"
            className="w-full bg-transparent text-[16px] text-zinc-900 outline-none placeholder:text-zinc-400 dark:text-zinc-50 dark:placeholder:text-zinc-500"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery("")}
              aria-label="清空搜索"
              className="ml-1 flex h-8 w-8 items-center justify-center rounded-full text-zinc-400 hover:bg-black/[0.05] dark:hover:bg-white/[0.08]"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        <button
          type="button"
          onClick={() => load(true)}
          aria-label="刷新熟人列表"
          className="surface-card flex h-[46px] w-[46px] shrink-0 items-center justify-center rounded-full text-zinc-600 transition active:scale-95 dark:text-zinc-300"
        >
          <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
        </button>
      </div>

      {/* People Card Grid */}
      {loading ? (
        <div className="surface-card flex items-center justify-center rounded-[24px] py-16 text-[14px] text-zinc-400">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          正在读取羁绊图谱…
        </div>
      ) : filtered.length === 0 ? (
        <div className="surface-card flex flex-col items-center justify-center rounded-[24px] px-6 py-16 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-black/[0.04] text-zinc-400 dark:bg-white/[0.07]">
            <HeartHandshake className="h-6 w-6" />
          </div>
          <p className="mt-3 text-[15px] font-medium text-zinc-800 dark:text-zinc-200">
            {query ? "没有找到匹配的熟人" : "还没有沉淀下熟人档案"}
          </p>
          <p className="mt-1 text-[13px] text-zinc-500 dark:text-zinc-400">
            {query
              ? "换个称呼或外号试试"
              : "在群聊或私聊互动后，EchoSea 会自动建立人物印象"}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
          {filtered.map((person) => {
            const pct = Math.round(person.intimacy * 100);
            return (
              <motion.button
                key={person.canonical_id}
                type="button"
                whileTap={{ scale: 0.985 }}
                transition={{ type: "spring", stiffness: 360, damping: 32 }}
                onClick={() => setSelected(person)}
                className="surface-card group flex w-full flex-col gap-3 rounded-[22px] p-4 text-left transition hover:shadow-md"
              >
                <div className="flex items-center gap-3">
                  <PersonAvatar person={person} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="truncate text-[16px] font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
                        {person.primary_alias}
                      </h3>
                      <span className="tabular-nums shrink-0 text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                        亲密 {pct}%
                      </span>
                    </div>

                    {/* Slim Intimacy Bar */}
                    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-black/[0.06] dark:bg-white/[0.08]">
                      <div
                        style={{ width: `${Math.max(4, pct)}%` }}
                        className="h-full rounded-full bg-gradient-to-r from-amber-400 via-orange-400 to-rose-400 transition-all duration-300"
                      />
                    </div>
                  </div>
                </div>

                {person.nicknames && person.nicknames.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {person.nicknames.slice(0, 5).map((alias) => (
                      <span
                        key={alias}
                        className="rounded-full bg-black/[0.045] px-2.5 py-0.5 text-[12px] text-zinc-600 dark:bg-white/[0.07] dark:text-zinc-300"
                      >
                        {alias}
                      </span>
                    ))}
                    {person.nicknames.length > 5 && (
                      <span className="rounded-full bg-black/[0.03] px-2 py-0.5 text-[11px] text-zinc-400 dark:bg-white/[0.05]">
                        +{person.nicknames.length - 5}
                      </span>
                    )}
                  </div>
                )}

                <p className="line-clamp-2 text-[13px] leading-relaxed text-zinc-500 dark:text-zinc-400">
                  {person.interaction_style || "点击查看跨群记忆与编辑相处基调"}
                </p>
              </motion.button>
            );
          })}
        </div>
      )}

      <PersonInspectorSheet
        person={selected}
        token={token}
        onClose={() => setSelected(null)}
        onUpdated={handleUpdated}
        onUnauthorized={onUnauthorized}
      />
    </div>
  );
}
