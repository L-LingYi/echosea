import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import { Check, Loader2, Lock, Plus, Trash2, Unlock, X } from "lucide-react";
import {
  ApiError,
  deleteSticker,
  patchSticker,
  stickerImageUrl,
} from "../api/client";
import type { StickerEntry } from "../types/console";

interface StickerLightboxProps {
  sticker: StickerEntry | null;
  token: string;
  onClose: () => void;
  onUpdated: (updated: StickerEntry) => void;
  onDeleted: (stickerId: string) => void;
  onUnauthorized: () => void;
}

export function StickerLightbox({
  sticker,
  token,
  onClose,
  onUpdated,
  onDeleted,
  onUnauthorized,
}: StickerLightboxProps) {
  const [vibeNote, setVibeNote] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [newTag, setNewTag] = useState("");
  const [pinned, setPinned] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savedFlash, setSavedFlash] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  useEffect(() => {
    if (!sticker) return;
    setVibeNote(sticker.vibe_note || "");
    setTags(sticker.emotion_tags || []);
    setNewTag("");
    setPinned(Boolean(sticker.pinned));
    setSavedFlash(false);
    setConfirmDelete(false);
    setErrorMsg("");
  }, [sticker]);

  useEffect(() => {
    if (!sticker) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [sticker, onClose]);

  const handleAddTag = () => {
    const trimmed = newTag.trim();
    if (!trimmed) return;
    if (!tags.includes(trimmed)) {
      setTags((prev) => [...prev, trimmed]);
    }
    setNewTag("");
  };

  const handleSave = async () => {
    if (!sticker || saving) return;
    setSaving(true);
    setErrorMsg("");
    setSavedFlash(false);
    try {
      const updated = await patchSticker(token, sticker.sticker_id, {
        vibe_note: vibeNote.trim(),
        emotion_tags: tags,
        pinned,
      });
      onUpdated(updated);
      setSavedFlash(true);
      window.setTimeout(() => setSavedFlash(false), 1600);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setErrorMsg("保存失败，请稍后重试");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!sticker || deleting) return;
    setDeleting(true);
    try {
      await deleteSticker(token, sticker.sticker_id);
      onDeleted(sticker.sticker_id);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setErrorMsg("移出图库失败，请稍后重试");
    } finally {
      setDeleting(false);
    }
  };

  useEffect(() => {
    if (!sticker) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [sticker]);

  if (typeof document === "undefined") return null;

  return createPortal(
    <AnimatePresence>
      {sticker && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="表情包详情"
          className="fixed inset-0 z-[60] flex items-end justify-center sm:items-center sm:p-4"
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            onClick={onClose}
            className="fixed inset-0 bg-black/55 backdrop-blur-[12px]"
          />

          <motion.div
            initial={{ y: 24, opacity: 0, scale: 0.98 }}
            animate={{ y: 0, opacity: 1, scale: 1 }}
            exit={{ y: 24, opacity: 0, scale: 0.98 }}
            transition={{ type: "spring", stiffness: 360, damping: 32 }}
            className="glass-surface relative z-10 flex max-h-[90dvh] w-full max-w-[480px] flex-col rounded-t-[28px] border-t border-black/[0.08] px-5 pt-3 pb-[max(24px,env(safe-area-inset-bottom))] shadow-2xl dark:border-white/[0.12] sm:rounded-[26px] sm:border sm:pb-6 md:max-w-[820px] md:px-6 md:pt-5"
          >
            <div className="mx-auto mb-3 h-1 w-10 shrink-0 rounded-full bg-zinc-300 dark:bg-zinc-700 sm:hidden" />

            <div className="mb-3.5 flex shrink-0 items-center justify-between gap-2">
              <div>
                <h2 className="text-[16px] font-semibold text-zinc-900 dark:text-zinc-50">
                  表情包检视
                </h2>
                <p className="tabular-nums text-[12px] text-zinc-500 dark:text-zinc-400">
                  活力 {Math.round(sticker.vitality)} ·{" "}
                  {pinned ? "已锁定免淘汰" : "自然淘汰池"}
                </p>
              </div>
              <button
                type="button"
                onClick={onClose}
                aria-label="关闭灯箱"
                className="flex h-10 w-10 items-center justify-center rounded-full bg-black/[0.05] text-zinc-600 transition hover:bg-black/[0.09] dark:bg-white/[0.08] dark:text-zinc-300"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto pr-0.5 md:grid md:grid-cols-12 md:gap-6 md:overflow-hidden">
              {/* Image Preview (Left column on Desktop) */}
              <div className="mb-4 flex max-h-[260px] items-center justify-center overflow-hidden rounded-[20px] bg-black/[0.04] p-3 dark:bg-white/[0.04] md:col-span-6 md:mb-0 md:max-h-none md:min-h-[380px] md:p-5">
                <img
                  src={stickerImageUrl(sticker.sticker_id, token)}
                  alt={sticker.vibe_note || "表情包"}
                  className="max-h-[236px] max-w-full rounded-[14px] object-contain md:max-h-[420px]"
                />
              </div>

              {/* Metadata Editor (Right column on Desktop) */}
              <div className="space-y-4 md:col-span-6 md:overflow-y-auto md:pr-1">
              {/* Vibe Note */}
              <div className="space-y-1.5">
                <label className="text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                  语境备注（vibe_note）
                </label>
                <textarea
                  rows={2}
                  value={vibeNote}
                  onChange={(e) => setVibeNote(e.target.value)}
                  placeholder="描述这张图的适用情绪或吐槽语境…"
                  className="w-full rounded-[14px] border border-black/[0.08] bg-white/80 px-3.5 py-2.5 text-[16px] leading-relaxed text-zinc-900 outline-none focus:border-zinc-900 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50 dark:focus:border-zinc-300"
                />
              </div>

              {/* Emotion Tags */}
              <div className="space-y-2">
                <label className="text-[12px] font-medium text-zinc-500 dark:text-zinc-400">
                  情绪标签
                </label>
                {tags.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {tags.map((tag) => (
                      <span
                        key={tag}
                        className="inline-flex min-h-[34px] items-center gap-1 rounded-full bg-black/[0.05] pl-3 pr-1.5 text-[13px] text-zinc-800 dark:bg-white/[0.08] dark:text-zinc-100"
                      >
                        <span>{tag}</span>
                        <button
                          type="button"
                          onClick={() =>
                            setTags((prev) => prev.filter((t) => t !== tag))
                          }
                          aria-label={`删除标签 ${tag}`}
                          className="flex h-7 w-7 items-center justify-center rounded-full text-zinc-400 hover:bg-black/[0.08] hover:text-zinc-800 dark:hover:bg-white/[0.12] dark:hover:text-zinc-100"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </span>
                    ))}
                  </div>
                )}

                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={newTag}
                    onChange={(e) => setNewTag(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        handleAddTag();
                      }
                    }}
                    placeholder="新增情绪标签（如 安慰、无语）"
                    className="min-h-[44px] flex-1 rounded-[14px] border border-black/[0.08] bg-white/80 px-3.5 text-[16px] text-zinc-900 outline-none focus:border-zinc-900 dark:border-white/[0.1] dark:bg-zinc-900/70 dark:text-zinc-50 dark:focus:border-zinc-300"
                  />
                  <button
                    type="button"
                    onClick={handleAddTag}
                    disabled={!newTag.trim()}
                    className="inline-flex min-h-[44px] shrink-0 items-center gap-1 rounded-[14px] bg-zinc-900 px-3.5 text-[14px] font-medium text-white disabled:opacity-40 dark:bg-zinc-100 dark:text-zinc-950"
                  >
                    <Plus className="h-4 w-4" />
                    <span>添加</span>
                  </button>
                </div>
              </div>

              {/* Pin Lock Toggle */}
              <button
                type="button"
                onClick={() => setPinned((p) => !p)}
                className="flex min-h-[48px] w-full items-center justify-between rounded-[16px] bg-black/[0.035] px-4 text-left transition dark:bg-white/[0.05]"
              >
                <div className="flex items-center gap-2.5">
                  {pinned ? (
                    <Lock className="h-4 w-4 text-amber-500" />
                  ) : (
                    <Unlock className="h-4 w-4 text-zinc-400" />
                  )}
                  <div>
                    <div className="text-[14px] font-medium text-zinc-900 dark:text-zinc-100">
                      锁定免淘汰
                    </div>
                    <div className="text-[12px] text-zinc-500 dark:text-zinc-400">
                      图库满载清理低活力表情包时跳过此图
                    </div>
                  </div>
                </div>
                <span
                  className={`flex h-7 w-12 items-center rounded-full p-1 transition-colors ${
                    pinned
                      ? "bg-amber-500 justify-end"
                      : "bg-zinc-300 dark:bg-zinc-700 justify-start"
                  }`}
                >
                  <span className="h-5 w-5 rounded-full bg-white shadow-sm" />
                </span>
              </button>

              {errorMsg && (
                <p className="text-[13px] text-rose-600 dark:text-rose-400">
                  {errorMsg}
                </p>
              )}

              {/* Actions */}
              <div className="flex flex-col gap-2 pt-1">
                <button
                  type="button"
                  onClick={handleSave}
                  disabled={saving}
                  className="flex min-h-[46px] w-full items-center justify-center gap-2 rounded-[16px] bg-zinc-900 text-[15px] font-medium text-white transition active:scale-[0.99] disabled:opacity-60 dark:bg-zinc-100 dark:text-zinc-950"
                >
                  {saving ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : savedFlash ? (
                    <Check className="h-4 w-4" />
                  ) : null}
                  <span>{savedFlash ? "已保存修改" : "保存修改"}</span>
                </button>

                {confirmDelete ? (
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setConfirmDelete(false)}
                      className="min-h-[44px] flex-1 rounded-[14px] bg-black/[0.05] text-[14px] font-medium text-zinc-700 dark:bg-white/[0.08] dark:text-zinc-200"
                    >
                      取消
                    </button>
                    <button
                      type="button"
                      disabled={deleting}
                      onClick={handleDelete}
                      className="min-h-[44px] flex-1 rounded-[14px] bg-rose-600 text-[14px] font-medium text-white disabled:opacity-50"
                    >
                      {deleting ? "移出中…" : "确认移出图库"}
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmDelete(true)}
                    className="flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-[14px] text-[14px] font-medium text-rose-600 transition hover:bg-rose-500/10 dark:text-rose-400"
                  >
                    <Trash2 className="h-4 w-4" />
                    <span>移出图库</span>
                  </button>
                )}
              </div>
              </div>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>,
    document.body
  );
}
