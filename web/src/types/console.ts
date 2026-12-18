export type TabId = "pulse" | "bonds" | "stickers" | "evolution";

export type IntentType =
  | "speak"
  | "silent"
  | "react_emoji"
  | "poke_back"
  | "send_sticker";

export type EventKind =
  | "turn"
  | "feedback"
  | "state"
  | "surf"
  | "sticker"
  | "error";

export type ThoughtFilter =
  | "all"
  | "speak"
  | "silent"
  | "light"
  | "feedback"
  | "error";

export interface CircadianInfo {
  wake_hour: number;
  wake_minute?: number;
  sleep_start_hour: number;
  sleep_start_minute?: number;
  current_hour: number;
  sleep_state?: "awake" | "sleeping" | "napping" | string;
  nap_until?: string | null;
  sleep_unread_channels?: number;
  is_awake: boolean;
}

export interface ChannelSnapshot {
  channel_name?: string;
  display_name?: string;
  mood: number;
  social_battery: number;
  urge: number;
  in_active_thread?: boolean;
  active_thread_until?: string | null;
  muted_until?: string | null;
  last_updated_at?: string | null;
}

export interface BrainTokenBucket {
  prompt_tokens: number;
  completion_tokens: number;
  cached_tokens: number;
  total_tokens: number;
  requests: number;
}

export interface TokenUsageSummary {
  date: string;
  total: BrainTokenBucket;
  by_brain: Record<string, BrainTokenBucket>;
}

export interface RuntimeStatus {
  status: string;
  ws_connected: boolean;
  shadow_mode: boolean;
  global_energy: number;
  active_channels: Record<string, ChannelSnapshot>;
  channels?: Record<string, ChannelSnapshot>;
  last_active_at: string | null;
  uptime_seconds: number;
  sticker_count: number;
  tts_chars: number;
  circadian: CircadianInfo;
  qq_guard_enabled: boolean;
  qzone_enabled: boolean;
  proactive_bubble_enabled: boolean;
  sticker_max_items: number;
  surf_feeds: string[];
  token_usage?: TokenUsageSummary;
}

export interface FeedbackPayload {
  utterance_id?: string;
  outcome: string;
  delta_battery: number;
  lesson_note: string;
}

export interface TurnStateSnapshot {
  energy: number;
  mood: number;
  social_battery: number;
  urge: number;
}

export interface TurnPayload {
  sender: string;
  input_text: string;
  monologue: string;
  intent: IntentType;
  reason: string;
  curiosity_query?: string | null;
  degraded_from?: string | null;
  bubbles: string[];
  interrupted: boolean;
  reaction?: { target_id: string; emoji: string } | null;
  poke_target?: string | null;
  sticker_id?: string | null;
  voice_accent?: boolean;
  state_snapshot?: TurnStateSnapshot;
  feedback?: FeedbackPayload | null;
}

export interface ErrorPayload {
  stage: string;
  error_type: string;
  status_code?: number | null;
  message: string;
}

export interface ConsoleEvent<P = Record<string, unknown>> {
  event_id: string;
  kind: EventKind;
  channel_id: string;
  channel_name?: string;
  turn_id?: string | null;
  timestamp: string;
  payload: P;
}

export interface TurnEvent extends ConsoleEvent<TurnPayload> {
  kind: "turn";
}

export interface ErrorEvent extends ConsoleEvent<ErrorPayload> {
  kind: "error";
}

export type StreamFeedItem = TurnEvent | ErrorEvent;

export interface SurfResponse {
  count: number;
  items: Array<{
    item_id?: string;
    topic?: string;
    summary?: string;
    source?: string;
  }>;
}

export interface DreamTriggerResponse {
  ok?: boolean;
  error?: string;
  channels_processed?: number;
  episodes_created?: number;
  memes_updated?: number;
  proposals_created?: number;
  thoughts_created?: number;
  [key: string]: unknown;
}

export interface EnergyPoint {
  ts: number;
  energy: number;
}

export interface PortraitFocusItem {
  topic: string;
  updated_at?: string;
}

export interface PortraitTraitEvidence {
  fact: string;
  source_excerpt?: string;
  episode_id?: string;
  channel_id?: string;
  recorded_at?: string;
}

export interface IdentityPortrait {
  tags?: string[];
  recent_focus?: PortraitFocusItem[];
  trait_evidence?: PortraitTraitEvidence[];
}

export interface IdentityProfile {
  canonical_id: string;
  primary_alias: string;
  nicknames: string[];
  platform_bindings: Record<string, string>;
  intimacy: number;
  interaction_style: string;
  profile_summary: string;
  portrait_json?: IdentityPortrait;
  updated_at: string;
}

export interface EpisodicMemory {
  memory_id: string;
  channel_id: string;
  source_label: string;
  summary: string;
  source_excerpt: string;
  mood_tags: string[];
  participant_ids: string[];
  importance: number;
  created_at: string;
  last_recalled_at?: string | null;
}

export interface StickerEntry {
  sticker_id: string;
  sha256: string;
  local_path: string;
  emotion_tags: string[];
  vibe_note: string;
  vitality: number;
  pinned: boolean;
  created_at: string;
  last_used_at?: string | null;
}

export interface StickerListResponse {
  count: number;
  max_items: number;
  items: StickerEntry[];
}

export interface CorePersonaProposal {
  proposal_id: string;
  proposed_change: string;
  rationale: string;
  source_excerpt: string;
  status: "pending" | "approved" | "rejected" | "evicted";
  created_at: string;
}

export interface DynamicMeme {
  meme_id: string;
  scope_channel_id: string;
  kind: "meme" | "slang" | "habit" | "alias_hint" | string;
  phrase: string;
  meaning_and_vibe: string;
  vitality: number;
  hit_count: number;
  positive_hits: number;
  negative_hits: number;
  last_triggered_at: string;
  created_at: string;
}

export interface WorldContextItem {
  item_id: string;
  topic: string;
  subjective_take: string;
  source_url: string;
  related_aliases: string[];
  created_at: string;
  expires_at: string;
}

export interface LingeringThought {
  thought_id: string;
  channel_id: string;
  thought_text: string;
  evidence_excerpt: string;
  mood_affinity: string;
  source: "dream" | "world_sense";
  created_at: string;
  expires_at: string;
  used_at?: string | null;
}

export interface WorldSnapshotResponse {
  world_items: WorldContextItem[];
  lingering_thoughts: LingeringThought[];
}

export type BrainChannelKey = "subconscious" | "main" | "dream" | "vision";

export type ReasoningEffort = "" | "none" | "low" | "medium" | "high";

export type SearchStrategy =
  | "tavily_first"
  | "deepseek_first"
  | "tavily_only"
  | "deepseek_only"
  | "searxng_only";

export interface PersonaConfig {
  name: string;
  self_aliases: string[];
  anchors: string[];
}

export interface ProviderConfig {
  id: string;
  label: string;
  default_base_url: string;
  base_url_env: string;
  api_key_env: string;
  fallback_api_key_env: string;
  key_configured: boolean;
  extra_headers: Record<string, string>;
  models: string[];
}

export interface ProviderPreset {
  preset_id: string;
  id: string;
  label: string;
  default_base_url: string;
  base_url_env: string;
  api_key_env: string;
  fallback_api_key_env: string;
  extra_headers: Record<string, string>;
  models: string[];
}

export interface BrainChannelConfig {
  provider: string;
  model: string;
  fallback_model: string;
  temperature: number;
  max_tokens: number;
  reasoning_effort: ReasoningEffort;
}

export interface SurfFeedConfig {
  name: string;
  url: string;
}

export interface SurfFeedPreset {
  name: string;
  url: string;
  category: string;
}

export interface SearchEngineStatus {
  tavily_configured: boolean;
  deepseek_configured: boolean;
  searxng_configured: boolean;
}

export interface BehaviorConfig {
  voice_mode: "accent_only" | "off";
  search_strategy: SearchStrategy;
  proactive_bubble_enabled: boolean;
  proactive_min_energy: number;
  proactive_min_battery: number;
  proactive_min_idle_minutes: number;
  proactive_cold_cooldown_hours: number;
  surf_feeds: SurfFeedConfig[];
}

export interface EditableConfig {
  persona: PersonaConfig;
  providers: ProviderConfig[];
  channels: Record<BrainChannelKey, BrainChannelConfig>;
  behavior: BehaviorConfig;
  search_status: SearchEngineStatus;
  model_presets: string[];
  provider_presets: ProviderPreset[];
  surf_feed_presets?: SurfFeedPreset[];
}

export interface EditableConfigPatch {
  persona?: PersonaConfig;
  providers?: Array<Omit<ProviderConfig, "key_configured">>;
  channels?: Partial<Record<BrainChannelKey, BrainChannelConfig>>;
  behavior?: BehaviorConfig;
}

export interface ProviderProbeResponse {
  ok: boolean;
  provider_id: string;
  models: string[];
  count: number;
  elapsed_ms: number;
  error?: string;
}

export interface SearchTestItem {
  title: string;
  url: string;
  snippet: string;
  source: string;
}

export interface SearchTestResponse {
  ok: boolean;
  query: string;
  strategy: SearchStrategy;
  engine: string;
  elapsed_ms: number;
  items: SearchTestItem[];
  errors: string[];
}
