import { useCallback, useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import { Images, Loader2, Lock, RefreshCw, Search, X } from "lucide-react";
import { ApiError, fetchStickers, stickerImageUrl } from "../api/client";
import { StickerLightbox } from "../components/StickerLightbox";
import type { StickerEntry } from "../types/console";

interface StickersPageProps {
  token: string;
  onUnauthorized: () => void;
}

export function StickersPage({ token, onUnauthorized }: StickersPageProps) {
  const [stickers, setStickers] = useState<StickerEntry[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [maxItems, setMaxItems] = useState(300);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [query, setQuery] = useState("");
  const [activeTag, setActiveTag] = useState("");
  const [selected, setSelected] = useState<StickerEntry | null>(null);

  const load = useCallback(
    async (silent = false) => {
      if (silent) setRefreshing(true);
      else setLoading(true);
      try {
        const res = await fetchStickers(token);
        setStickers(res.items || []);
        setTotalCount(res.count ?? res.items.length);
        setMaxItems(res.max_items || 300);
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

  const allTags = useMemo(() => {
    const counts = new Map<string, number>();
    for (const s of stickers) {
      for (const t of s.emotion_tags || []) {
        const key = t.trim();
        if (key) counts.set(key, (counts.get(key) || 0) + 1);
      }
    }
    return Array.from(counts.entries())
      .sort((a, b) => b[1] - a[1])
      .map(([tag]) => tag);
  }, [stickers]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return stickers.filter((s) => {
      if (activeTag && !(s.emotion_tags || []).includes(activeTag)) {
        return false;
      }
      if (!q) return true;
      const hay = `${s.vibe_note || ""} ${(s.emotion_tags || []).join(" ")}`.toLowerCase();
      return hay.includes(q);
    });
  }, [stickers, query, activeTag]);

  const capacityPct = maxItems > 0 ? Math.min(100, Math.round((totalCount / maxItems) * 100)) : 0;

  const handleUpdated = (updated: StickerEntry) => {
    setStickers((prev) =>
      prev.map((s) => (s.sticker_id === updated.sticker_id ? updated : s))
    );
    setSelected(updated);
  };

  const handleDeleted = (stickerId: string) => {
    setStickers((prev) => prev.filter((s) => s.sticker_id !== stickerId));
    setTotalCount((c) => Math.max(0, c - 1));
  };

  return (
    <div className="space-y-4">
      {/* Top Bar: Search + Capacity + Emotion Tag Pills */}
      <div className="surface-card space-y-3 rounded-[22px] p-4">
        <div className="flex items-center gap-2">
          <div className="relative flex min-h-[44px] flex-1 items-center rounded-full bg-black/[0.04] px-3.5 dark:bg-white/[0.06]">
            <Search className="mr-2 h-4 w-4 shrink-0 text-zinc-400" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜表情包语境备注…"
              className="w-full bg-transparent text-[16px] text-zinc-900 outline-none placeholder:text-zinc-400 dark:text-zinc-50 dark:placeholder:text-zinc-500"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery("")}
                aria-label="清空搜索"
                className="ml-1 flex h-8 w-8 items-center justify-center rounded-full text-zinc-400"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>
          <button
            type="button"
            onClick={() => load(true)}
            aria-label="刷新图库"
            className="flex h-[44px] w-[44px] shrink-0 items-center justify-center rounded-full bg-black/[0.04] text-zinc-600 transition active:scale-95 dark:bg-white/[0.06] dark:text-zinc-300"
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
          </button>
        </div>

        {/* Capacity Slim Bar */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-[12px]">
            <span className="text-zinc-500 dark:text-zinc-400">个人图库容量</span>
            <span className="tabular-nums font-medium text-zinc-700 dark:text-zinc-200">
              {totalCount} / {maxItems}
            </span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-black/[0.06] dark:bg-white/[0.08]">
            <div
              style={{ width: `${capacityPct}%` }}
              className="h-full rounded-full bg-gradient-to-r from-sky-400 via-indigo-400 to-violet-400 transition-all duration-300"
            />
          </div>
        </div>

        {/* Horizontal Emotion Tags */}
        {allTags.length > 0 && (
          <div className="-mx-1 flex gap-1.5 overflow-x-auto px-1 pb-0.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            <button
              type="button"
              onClick={() => setActiveTag("")}
              className={`min-h-[34px] shrink-0 rounded-full px-3.5 text-[12px] font-medium transition ${
                activeTag === ""
                  ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-950"
                  : "bg-black/[0.045] text-zinc-600 dark:bg-white/[0.07] dark:text-zinc-300"
              }`}
            >
              全部
            </button>
            {allTags.map((tag) => (
              <button
                key={tag}
                type="button"
                onClick={() => setActiveTag((prev) => (prev === tag ? "" : tag))}
                className={`min-h-[34px] shrink-0 rounded-full px-3.5 text-[12px] font-medium transition ${
                  activeTag === tag
                    ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-950"
                    : "bg-black/[0.045] text-zinc-600 dark:bg-white/[0.07] dark:text-zinc-300"
                }`}
              >
                #{tag}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Apple Photos Borderless Masonry */}
      {loading ? (
        <div className="surface-card flex items-center justify-center rounded-[24px] py-16 text-[14px] text-zinc-400">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          正在加载表情包图库…
        </div>
      ) : filtered.length === 0 ? (
        <div className="surface-card flex flex-col items-center justify-center rounded-[24px] px-6 py-16 text-center">
          <div className="flex h-14 w-14 items-center justify-center rounded-[18px] bg-black/[0.04] text-zinc-400 dark:bg-white/[0.07]">
            <Images className="h-7 w-7" strokeWidth={1.7} />
          </div>
          <p className="mt-3.5 text-[15px] font-semibold text-zinc-800 dark:text-zinc-100">
            {totalCount === 0 ? "图库还是空的" : "没有找到符合条件的表情包"}
          </p>
          <p className="mt-1.5 max-w-[280px] text-[13px] leading-relaxed text-zinc-500 dark:text-zinc-400">
            {totalCount === 0
              ? "在群里发一些有趣的表情包，小呆呆看到后会自己悄悄收藏并打上情绪标签"
              : "试试清空搜索关键词或切换其他情绪标签"}
          </p>
        </div>
      ) : (
        <div className="columns-2 gap-3 space-y-3 sm:columns-3 md:columns-4 xl:columns-5 2xl:columns-6">
          {filtered.map((sticker) => (
            <motion.button
              key={sticker.sticker_id}
              type="button"
              whileTap={{ scale: 0.97 }}
              transition={{ type: "spring", stiffness: 360, damping: 32 }}
              onClick={() => setSelected(sticker)}
              className="group relative block w-full break-inside-avoid overflow-hidden rounded-[18px] bg-black/[0.04] text-left ring-1 ring-black/[0.04] transition hover:shadow-md focus:outline-none dark:bg-white/[0.05] dark:ring-white/[0.06]"
            >
              <img
                src={stickerImageUrl(sticker.sticker_id, token)}
                alt={sticker.vibe_note || "表情包"}
                loading="lazy"
                className="block w-full object-cover transition duration-300 group-hover:scale-[1.03]"
              />
              {/* Desktop Hover Vibe Note Overlay */}
              {sticker.vibe_note && (
                <div className="pointer-events-none absolute inset-x-0 bottom-0 hidden bg-gradient-to-t from-black/70 via-black/30 to-transparent px-2.5 pt-7 pb-2 text-[11px] leading-snug text-white opacity-0 transition-opacity duration-200 group-hover:opacity-100 lg:block">
                  <p className="line-clamp-2 pr-10">{sticker.vibe_note}</p>
                </div>
              )}
              {/* Bottom-Right Vitality & Pin Micro-Pill */}
              <div className="pointer-events-none absolute right-2 bottom-2 flex items-center gap-1 rounded-full bg-black/55 px-2 py-0.5 text-[11px] font-medium text-white backdrop-blur-md">
                {sticker.pinned && (
                  <Lock className="h-3 w-3 text-amber-300" strokeWidth={2.2} />
                )}
                <span className="tabular-nums">{Math.round(sticker.vitality)}</span>
              </div>
            </motion.button>
          ))}
        </div>
      )}

      <StickerLightbox
        sticker={selected}
        token={token}
        onClose={() => setSelected(null)}
        onUpdated={handleUpdated}
        onDeleted={handleDeleted}
        onUnauthorized={onUnauthorized}
      />
    </div>
  );
}
