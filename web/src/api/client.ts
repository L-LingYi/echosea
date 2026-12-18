import type {
  CorePersonaProposal,
  DreamTriggerResponse,
  DynamicMeme,
  EditableConfig,
  EditableConfigPatch,
  EpisodicMemory,
  IdentityProfile,
  ProviderProbeResponse,
  RuntimeStatus,
  SearchStrategy,
  SearchTestResponse,
  StickerEntry,
  StickerListResponse,
  SurfResponse,
  WorldSnapshotResponse,
} from "../types/console";

const TOKEN_STORAGE_KEY = "echosea_ui_token";

export class ApiError extends Error {
  status: number;
  code: string;
  detail?: string;

  constructor(status: number, code: string, message?: string, detail?: string) {
    super(detail || message || code);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export function loadStoredToken(): string {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

export function saveStoredToken(token: string): void {
  try {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token.trim());
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

export function clearStoredToken(): void {
  try {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
}

async function requestJson<T>(
  path: string,
  token: string,
  init: RequestInit = {}
): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  if (init.method && init.method !== "GET") return sendJson<T>(path, init, headers);

  // Bound reads (including response bodies) without cancelling slow dream / surf jobs.
  const controller = new AbortController();
  const cancel = () => controller.abort();
  if (init.signal?.aborted) cancel();
  else init.signal?.addEventListener("abort", cancel, { once: true });
  const timer = window.setTimeout(() => controller.abort(), 15_000);
  try {
    return await sendJson<T>(path, { ...init, signal: controller.signal }, headers);
  } finally {
    window.clearTimeout(timer);
    init.signal?.removeEventListener("abort", cancel);
  }
}

async function sendJson<T>(path: string, init: RequestInit, headers: Headers): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers,
    cache: "no-store",
  });

  if (!res.ok) {
    let code = `http_${res.status}`;
    let detail: string | undefined;
    try {
      const errBody = (await res.json()) as { error?: string; detail?: string };
      if (errBody?.error) code = errBody.error;
      if (errBody?.detail) detail = errBody.detail;
    } catch {
      // Non-JSON error body
    }
    throw new ApiError(res.status, code, detail, detail);
  }

  return (await res.json()) as T;
}

export async function verifyToken(token: string): Promise<boolean> {
  const res = await requestJson<{ ok: boolean }>("/api/auth/verify", token);
  return Boolean(res.ok);
}

export async function fetchRuntime(token: string): Promise<RuntimeStatus> {
  return requestJson<RuntimeStatus>("/api/runtime", token);
}

export interface RuntimePatch {
  shadow_mode?: boolean;
  qq_guard_enabled?: boolean;
  qzone_enabled?: boolean;
  proactive_bubble_enabled?: boolean;
}

export async function patchRuntime(
  token: string,
  patch: RuntimePatch
): Promise<RuntimeStatus> {
  return requestJson<RuntimeStatus>("/api/runtime", token, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export async function triggerManualSurf(
  token: string,
  channelId?: string
): Promise<SurfResponse> {
  return requestJson<SurfResponse>("/api/runtime/surf", token, {
    method: "POST",
    body: JSON.stringify(channelId ? { channel_id: channelId } : {}),
  });
}

export async function triggerManualDream(
  token: string,
  channelId?: string
): Promise<DreamTriggerResponse> {
  return requestJson<DreamTriggerResponse>("/api/runtime/dream", token, {
    method: "POST",
    body: JSON.stringify(channelId ? { channel_id: channelId } : {}),
  });
}

// --- Identities & Cross-Channel Memories ---

export async function fetchIdentities(token: string): Promise<IdentityProfile[]> {
  const res = await requestJson<{ items: IdentityProfile[] }>(
    "/api/identities",
    token
  );
  return res.items || [];
}

export interface IdentityPatch {
  primary_alias?: string;
  nicknames?: string[];
  intimacy?: number;
  interaction_style?: string;
  profile_summary?: string;
  confirm_zero_intimacy?: boolean;
}

export async function patchIdentity(
  token: string,
  canonicalId: string,
  patch: IdentityPatch
): Promise<IdentityProfile> {
  return requestJson<IdentityProfile>(
    `/api/identities/${encodeURIComponent(canonicalId)}`,
    token,
    {
      method: "PATCH",
      body: JSON.stringify(patch),
    }
  );
}

export async function fetchIdentityMemories(
  token: string,
  canonicalId: string,
  signal?: AbortSignal
): Promise<EpisodicMemory[]> {
  const res = await requestJson<{ items: EpisodicMemory[] }>(
    `/api/identities/${encodeURIComponent(canonicalId)}/memories`,
    token,
    { signal }
  );
  return res.items || [];
}

export async function deleteMemory(
  token: string,
  memoryId: string
): Promise<{ deleted: boolean; memory_id: string }> {
  return requestJson<{ deleted: boolean; memory_id: string }>(
    `/api/memories/${encodeURIComponent(memoryId)}`,
    token,
    { method: "DELETE" }
  );
}

// --- Sticker Library ---

export async function fetchStickers(
  token: string,
  params?: { q?: string; tag?: string }
): Promise<StickerListResponse> {
  const qs = new URLSearchParams();
  if (params?.q?.trim()) qs.set("q", params.q.trim());
  if (params?.tag?.trim()) qs.set("tag", params.tag.trim());
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<StickerListResponse>(`/api/stickers${suffix}`, token);
}

export function stickerImageUrl(stickerId: string, token: string): string {
  const qs = new URLSearchParams({ token });
  return `/api/stickers/${encodeURIComponent(stickerId)}/image?${qs.toString()}`;
}

export interface StickerPatch {
  vibe_note?: string;
  emotion_tags?: string[];
  pinned?: boolean;
}

export async function patchSticker(
  token: string,
  stickerId: string,
  patch: StickerPatch
): Promise<StickerEntry> {
  return requestJson<StickerEntry>(
    `/api/stickers/${encodeURIComponent(stickerId)}`,
    token,
    {
      method: "PATCH",
      body: JSON.stringify(patch),
    }
  );
}

export async function deleteSticker(
  token: string,
  stickerId: string
): Promise<{ deleted: boolean; sticker_id: string }> {
  return requestJson<{ deleted: boolean; sticker_id: string }>(
    `/api/stickers/${encodeURIComponent(stickerId)}`,
    token,
    { method: "DELETE" }
  );
}

// --- Evolution Proposals, Memes & World ---

export async function fetchProposals(
  token: string,
  status = "all"
): Promise<CorePersonaProposal[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : "";
  const res = await requestJson<{ items: CorePersonaProposal[] }>(
    `/api/proposals${qs}`,
    token
  );
  return res.items || [];
}

export async function decideProposal(
  token: string,
  proposalId: string,
  decision: "approve" | "reject",
  editedChange?: string
): Promise<CorePersonaProposal> {
  return requestJson<CorePersonaProposal>(
    `/api/proposals/${encodeURIComponent(proposalId)}/decide`,
    token,
    {
      method: "POST",
      body: JSON.stringify({
        decision,
        ...(editedChange !== undefined ? { edited_change: editedChange } : {}),
      }),
    }
  );
}

export async function fetchMemes(token: string): Promise<DynamicMeme[]> {
  const res = await requestJson<{ items: DynamicMeme[] }>("/api/memes", token);
  return res.items || [];
}

export async function deleteMeme(
  token: string,
  memeId: string
): Promise<{ deleted: boolean; meme_id: string }> {
  return requestJson<{ deleted: boolean; meme_id: string }>(
    `/api/memes/${encodeURIComponent(memeId)}`,
    token,
    { method: "DELETE" }
  );
}

export async function fetchWorld(token: string): Promise<WorldSnapshotResponse> {
  return requestJson<WorldSnapshotResponse>("/api/world", token);
}

// --- Config Center ---

export async function fetchConfig(token: string): Promise<EditableConfig> {
  return requestJson<EditableConfig>("/api/config", token);
}

export async function patchConfig(
  token: string,
  patch: EditableConfigPatch
): Promise<EditableConfig> {
  return requestJson<EditableConfig>("/api/config", token, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export async function probeProviderModels(
  token: string,
  providerId: string
): Promise<ProviderProbeResponse> {
  return requestJson<ProviderProbeResponse>(
    `/api/config/providers/${encodeURIComponent(providerId)}/probe`,
    token,
    { method: "POST" }
  );
}

export async function testWebSearch(
  token: string,
  query: string,
  strategy?: SearchStrategy
): Promise<SearchTestResponse> {
  return requestJson<SearchTestResponse>("/api/config/search/test", token, {
    method: "POST",
    body: JSON.stringify({ query, ...(strategy ? { strategy } : {}) }),
  });
}
