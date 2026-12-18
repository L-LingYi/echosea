import { useQuery, useQueryClient } from "@tanstack/react-query";
import { LoadError } from "../components/LoadError";
import { useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import { HeartHandshake, Loader2, RefreshCw, Search, X } from "lucide-react";
import { fetchIdentities } from "../api/client";
import { PersonDetailPanel, PersonInspectorSheet } from "../components/PersonInspectorSheet";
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

function PersonAvatar({ person, size = "md" }: { person: IdentityProfile; size?: "sm" | "md" | "lg" }) {
  const qq = useMemo(() => extractQqNumber(person), [person]);
  const [imgFailed, setImgFailed] = useState(false);
  const initial = (person.primary_alias || "?").trim().slice(0, 1);

  const dimClass =
    size === "lg"
      ? "h-14 w-14 text-[20px]"
      : size === "sm"
        ? "h-10 w-10 text-[15px]"
        : "h-12 w-12 text-[17px]";

  if (qq && !imgFailed) {
    return (
      <img
        src={`https://q1.qlogo.cn/g?b=qq&nk=${qq}&s=100`}
        alt={person.primary_alias}
        loading="lazy"
        onError={() => setImgFailed(true)}
        className={`${dimClass} shrink-0 rounded-full object-cover ring-1 ring-black/[0.06] dark:ring-white/[0.1]`}
      />
    );
  }

  return (
    <div
      className={`${dimClass} flex shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-blue-100 to-sky-200 font-semibold text-blue-800 ring-1 ring-black/[0.06] dark:from-blue-900 dark:to-sky-800 dark:text-sky-100 dark:ring-white/[0.1]`}
    >
      {initial}
    </div>
  );
}

export function PeoplePage({ token, onUnauthorized }: PeoplePageProps) {
  const client = useQueryClient();
  const current = useQuery({ queryKey: ["people"], queryFn: () => fetchIdentities(token) });
  const people = current.data ?? [];
  const [mobileSelected, setMobileSelected] = useState<IdentityProfile | null>(null);
  const [desktop, setDesktop] = useState(() => window.matchMedia("(min-width: 1024px)").matches);
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)");
    const sync = () => {
      setDesktop(mq.matches);
      if (mq.matches) setMobileSelected(null);
    };
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);
  const [query, setQuery] = useState("");
  const [desktopSelectedId, setDesktopSelectedId] = useState<string>("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const sorted = [...people].sort((a, b) => b.intimacy - a.intimacy);
    if (!q) return sorted;
    return sorted.filter((p) => {
      const hay = [
        p.primary_alias,
        ...(p.nicknames || []),
        ...(p.portrait_json?.tags || []),
        p.interaction_style || "",
        p.profile_summary || "",
        p.canonical_id,
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [people, query]);

  const desktopSelected = useMemo(() => {
    if (!filtered.length) return null;
    return filtered.find((p) => p.canonical_id === desktopSelectedId) || filtered[0];
  }, [filtered, desktopSelectedId]);

  const handleUpdated = (updated: IdentityProfile) => {
    void client.cancelQueries({ queryKey: ["people"] });
    client.setQueryData<IdentityProfile[]>(["people"], (prev) =>
      prev?.map((p) => (p.canonical_id === updated.canonical_id ? updated : p))
    );
    setMobileSelected((prev) => (prev?.canonical_id === updated.canonical_id ? updated : prev));
    void client.invalidateQueries({ queryKey: ["memories", updated.canonical_id] });
  };

  return (
    <div className="space-y-4">
      {/* Top Search Bar */}
      <div className="flex items-center gap-2">
        <div className="surface-card relative flex min-w-0 min-h-[46px] flex-1 items-center rounded-full px-4">
          <Search className="mr-2.5 h-4 w-4 shrink-0 text-zinc-400" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="搜索人物"
            placeholder="搜称呼、外号、画像标签或相处基调…"
            className="min-w-0 w-full bg-transparent text-zinc-900 outline-none placeholder:text-zinc-400 dark:text-zinc-50 dark:placeholder:text-zinc-500"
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
          disabled={current.isFetching}
          onClick={() => void current.refetch()}
          aria-label="刷新熟人列表"
          className="surface-card flex h-[46px] w-[46px] shrink-0 items-center justify-center rounded-full text-zinc-600 transition hover:border-black/[0.1] active:scale-95 dark:text-zinc-300 dark:hover:border-white/[0.14]"
        >
          <RefreshCw className={`h-4 w-4 ${current.isFetching ? "animate-spin" : ""}`} />
        </button>
      </div>

      {current.isError && <LoadError retry={() => void current.refetch()} stale={!!current.data} />}
      {current.isError && !current.data ? null : current.isPending ? (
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
            {query ? "换个称呼、外号或画像标签试试" : "在群聊或私聊互动后，EchoSea 会自动建立人物印象"}
          </p>
        </div>
      ) : (
        <>
          {/* Mobile / Tablet Card Grid (< lg) */}
          {!desktop ? (
            <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
              {filtered.map((person) => {
                const pct = Math.round(person.intimacy * 100);
                const tags = person.portrait_json?.tags || [];
                return (
                  <motion.button
                    key={person.canonical_id}
                    type="button"
                    whileTap={{ scale: 0.985 }}
                    transition={{ type: "spring", stiffness: 360, damping: 32 }}
                    onClick={() => {
                      setMobileSelected(person);
                      setDesktopSelectedId(person.canonical_id);
                    }}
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

                        <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-black/[0.06] dark:bg-white/[0.08]">
                          <div
                            style={{ width: `${Math.max(4, pct)}%` }}
                            className="h-full rounded-full bg-gradient-to-r from-amber-400 via-orange-400 to-rose-400 transition-all duration-300"
                          />
                        </div>
                      </div>
                    </div>

                    {(person.nicknames?.length > 0 || tags.length > 0) && (
                      <div className="flex flex-wrap gap-1.5">
                        {(person.nicknames || []).slice(0, 3).map((alias) => (
                          <span
                            key={alias}
                            className="rounded-full bg-black/[0.045] px-2.5 py-0.5 text-[12px] text-zinc-600 dark:bg-white/[0.07] dark:text-zinc-300"
                          >
                            {alias}
                          </span>
                        ))}
                        {tags.slice(0, 2).map((t) => (
                          <span
                            key={t}
                            className="rounded-full bg-sky-500/10 px-2.5 py-0.5 text-[12px] text-sky-700 dark:bg-sky-400/15 dark:text-sky-300"
                          >
                            #{t}
                          </span>
                        ))}
                      </div>
                    )}

                    <p className="line-clamp-2 text-[13px] leading-relaxed text-zinc-500 dark:text-zinc-400">
                      {person.profile_summary ||
                        person.interaction_style ||
                        "点击查看结构化画像、跨群记忆与编辑相处基调"}
                    </p>
                  </motion.button>
                );
              })}
            </div>
          ) : (
            <div className="hidden items-start gap-5 lg:grid lg:grid-cols-12">
              {/* Left Master List */}
              <div className="surface-card sticky top-6 flex max-h-[calc(100dvh-160px)] flex-col overflow-hidden rounded-[24px] lg:col-span-4">
                <div className="flex items-center justify-between border-b border-black/[0.05] px-4 py-3 dark:border-white/[0.07]">
                  <span className="text-[13px] font-semibold text-zinc-800 dark:text-zinc-100">
                    熟人名录
                  </span>
                  <span className="tabular-nums text-[12px] text-zinc-400">{filtered.length} 位</span>
                </div>
                <div className="min-h-0 flex-1 space-y-1 overflow-y-auto p-2.5">
                  {filtered.map((person) => {
                    const pct = Math.round(person.intimacy * 100);
                    const active = desktopSelected?.canonical_id === person.canonical_id;
                    const tagCount = person.portrait_json?.tags?.length ?? 0;
                    return (
                      <button
                        key={person.canonical_id}
                        type="button"
                        onClick={() => setDesktopSelectedId(person.canonical_id)}
                        className={`flex w-full items-center gap-3 rounded-[16px] p-3 text-left transition ${
                          active
                            ? "bg-blue-600 text-white shadow-sm dark:bg-blue-600"
                            : "hover:bg-black/[0.04] dark:hover:bg-white/[0.05]"
                        }`}
                      >
                        <PersonAvatar person={person} size="sm" />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-[14px] font-semibold">
                              {person.primary_alias}
                            </span>
                            <span
                              className={`tabular-nums shrink-0 text-[11.5px] font-medium ${
                                active ? "text-white/90" : "text-zinc-500 dark:text-zinc-400"
                              }`}
                            >
                              {pct}%
                            </span>
                          </div>
                          <div className="mt-1.5 h-1 w-full overflow-hidden rounded-full bg-black/[0.08] dark:bg-white/[0.1]">
                            <div
                              style={{ width: `${Math.max(4, pct)}%` }}
                              className={`h-full rounded-full ${
                                active ? "bg-amber-400" : "bg-gradient-to-r from-amber-400 to-rose-400"
                              }`}
                            />
                          </div>
                          <p
                            className={`mt-1 truncate text-[11.5px] ${
                              active ? "text-white/85" : "text-zinc-400 dark:text-zinc-500"
                            }`}
                          >
                            {person.profile_summary ||
                              person.interaction_style ||
                              (tagCount > 0 ? `${tagCount} 个画像标签` : person.canonical_id)}
                          </p>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Right Inspector Detail Pane */}
              <div className="surface-card rounded-[24px] p-6 lg:col-span-8">
                {desktopSelected ? (
                  <div className="space-y-5">
                    <div className="flex items-center justify-between gap-4 border-b border-black/[0.05] pb-4 dark:border-white/[0.07]">
                      <div className="flex min-w-0 items-center gap-3.5">
                        <PersonAvatar person={desktopSelected} size="lg" />
                        <div className="min-w-0">
                          <h3 className="truncate text-[20px] font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
                            {desktopSelected.primary_alias}
                          </h3>
                          <p className="mt-0.5 truncate text-[12.5px] text-zinc-500 dark:text-zinc-400">
                            ID · {desktopSelected.canonical_id}
                          </p>
                        </div>
                      </div>
                      <div className="shrink-0 text-right">
                        <div className="text-[11px] text-zinc-400">当前亲密度</div>
                        <div className="tabular-nums text-[22px] font-semibold text-zinc-900 dark:text-zinc-50">
                          {Math.round(desktopSelected.intimacy * 100)}%
                        </div>
                      </div>
                    </div>

                    <PersonDetailPanel
                      key={desktopSelected.canonical_id}
                      person={desktopSelected}
                      token={token}
                      onUpdated={handleUpdated}
                      onUnauthorized={onUnauthorized}
                    />
                  </div>
                ) : null}
              </div>
            </div>
          )}
        </>
      )}

      {/* Mobile Inspector Sheet */}
      <PersonInspectorSheet
        person={desktop ? null : mobileSelected}
        token={token}
        onClose={() => setMobileSelected(null)}
        onUpdated={handleUpdated}
        onUnauthorized={onUnauthorized}
      />
    </div>
  );
}
