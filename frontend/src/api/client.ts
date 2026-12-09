export type WorkType = "original" | "fanfiction";
export type ScalePreset = "obscure" | "niche" | "mid" | "breakout";
export type AccountRole = "sim" | "human_author" | "human_burner" | "system";
export type ReadingStatus = "caught_up" | "behind" | "dropped_lurking" | "osmosis_only";
export type TickType = "chapter_drop" | "time_skip" | "human_intervention";
export type TickStatus = "running" | "completed" | "failed";
export type NodeType =
  | "post"
  | "thread"
  | "reply"
  | "quote"
  | "chat_msg"
  | "fanwork"
  | "author_post"
  | "mod_notice";
export type NodeStatus = "active" | "locked" | "removed";

export interface PlatformDescriptor {
  platform_id: string;
  display_name: string;
  topology: string;
  allowed_node_types: NodeType[];
  titled_node_types: NodeType[];
  metric_capabilities: Record<string, boolean | number>;
  replies_count_mode: "direct" | "subtree";
  feed_ranking_strategy: string;
  spawns_chapter_megathread: boolean;
  supports_splinter_spaces: boolean;
  supports_moderation: boolean;
}

export interface ProjectDynamics {
  visibility: number;
  stickiness: number;
  volatility: number;
  mood_inertia: number;
  active_reader_est: number;
}

export interface HistoricalSignals {
  chapters_seen: number;
  tone_maturity: number;
  volatility_potential: number;
  pacing_tempo: number;
  hook_weights: Record<string, number>;
  demographic_attractors: Record<string, number>;
}

export interface Project {
  id: string;
  title: string;
  work_type: WorkType;
  fandom_context: string;
  scale_preset: ScalePreset;
  sim_day: number;
  last_chapter_num: number;
  last_chapter_sim_day: number;
  dynamics: ProjectDynamics;
  historical_signals: HistoricalSignals;
  created_at: string | null;
}

export interface Space {
  project_id: string;
  space_id: string;
  platform_id: string;
  display_name: string;
  is_default: boolean;
  is_active: boolean;
  created_sim_day: number;
  founding_context: string;
  local_culture_note: string;
}

export interface StorySignals {
  tone_maturity: number;
  volatility_potential: number;
  pacing_tempo: number;
  hook_categories: string[];
  demographic_attractors: Record<string, number>;
  drift_score: number;
}

export interface ChapterMetrics {
  views: number;
  likes: number;
  bookmarks: number;
  drop_offs: number;
}

export interface Chapter {
  id: string;
  project_id: string;
  chapter_num: number;
  title: string;
  raw_text: string;
  word_count: number;
  author_note: string;
  signals: StorySignals;
  metrics: ChapterMetrics;
  published_sim_day: number;
}

export interface ChapterDraft {
  id: string;
  project_id: string;
  order_index: number;
  title: string;
  raw_text: string;
  word_count: number;
  author_note: string;
  created_at: string | null;
}

export interface DraftSplitPreviewItem {
  title: string;
  raw_text: string;
  word_count: number;
  author_note: string;
}

export interface UpdateProjectInput {
  title?: string;
  fandom_context?: string;
  scale_preset?: ScalePreset;
}

export interface UpdateChapterInput {
  title?: string;
  raw_text?: string;
  author_note?: string;
}

export interface SilentChapterInput {
  title: string;
  raw_text: string;
  author_note?: string;
  days_since_last_chapter_override?: number | null;
}

export interface PublishDraftInput {
  simulate?: boolean;
  days_since_last_chapter_override?: number | null;
  advance_clock?: boolean;
}

export interface PostCanonInput {
  draft_ids?: string[] | null;
  days_between_chapters?: number;
}

export interface DeleteNodeResponse {
  deleted: boolean;
  mode: "hard" | "soft_removed";
  node_id: string;
}

export interface TickMetadata {
  days_since_last_chapter: number;
  cadence_trend: string;
  catalysts: string[];
  drift_score: number;
  token_usage: Record<string, number>;
  cache_stats: Record<string, unknown>;
  aftermath_pending: boolean;
  advance_clock: boolean;
  warnings: string[];
  errors: string[];
}

export interface SimulationTick {
  id: string;
  project_id: string;
  tick_type: TickType;
  status: TickStatus;
  last_completed_stage: string;
  start_sim_day: number;
  sim_day: number;
  clock_advanced: boolean;
  chapter_num: number | null;
  metadata: TickMetadata;
  created_at: string | null;
}

export interface ContentNodePayload {
  title: string | null;
  body: string;
  media_desc: string | null;
  tags: string[];
  quoted_node_id: string | null;
  quoted_platform_id: string | null;
  is_megathread: boolean;
}

export interface ContentNodeMetrics {
  likes: number;
  dislikes: number | null;
  reposts: number | null;
  quotes_count: number | null;
  views: number;
  replies_count: number;
}

export interface QuotedNodePreview {
  id: string;
  platform_id: string;
  space_id: string;
  node_type: NodeType;
  status: NodeStatus;
  author_handle: string;
  author_display_name: string;
  title: string | null;
  body: string;
}

export interface FeedNode {
  id: string;
  project_id: string;
  platform_id: string;
  space_id: string;
  parent_id: string | null;
  root_id: string;
  node_type: NodeType;
  author_id: string;
  tick_id: string;
  stage: string;
  sim_day: number;
  sim_timestamp: string;
  payload: ContentNodePayload;
  metrics: ContentNodeMetrics;
  status: NodeStatus;
  author_handle: string;
  author_display_name: string;
  author_role: AccountRole;
  quoted_node: QuotedNodePreview | null;
}

export interface MemeEntry {
  id: string;
  phrase: string;
  origin_chapter: number;
  age_ticks: number;
}

export interface ReceiptRef {
  node_id: string;
  author_handle: string;
  chapter_num: number;
  note: string;
}

export interface KnownFigure {
  user_id: string;
  handle: string;
  note: string;
}

export interface ZeitgeistState {
  demographic_balance: string;
  dominant_vibe: string;
  active_memes_with_age: MemeEntry[];
  fault_lines: string[];
  fanon_myths: string[];
  author_perception: string;
  known_figures: KnownFigure[];
  platform_splits: Record<string, string>;
  iconic_moments: ReceiptRef[];
  active_predictions: ReceiptRef[];
}

export interface ZeitgeistRecord {
  project_id: string;
  updated_sim_day: number;
  state: ZeitgeistState;
}

export interface UserTemperament {
  stubbornness: number;
  friction: number;
  irony_shield: number;
  effort: number;
}

export interface ReadingState {
  status: ReadingStatus;
  last_chapter_read: number;
  attention: number;
}

export interface User {
  id: string;
  project_id: string;
  handle: string;
  display_name: string;
  account_role: AccountRole;
  joined_chapter: number;
  joined_sim_day: number;
  is_dormant: boolean;
  is_mod_spaces: string[];
  reputation_score: number;
  activity_drive: number;
  identity_anchor: string;
  style_fingerprint: string;
  temperament: UserTemperament | null;
  reading_state: ReadingState | null;
  current_lenses: string[];
  personal_history: string[];
  active_platforms: string[];
  active_spaces: string[];
}

export interface FandomEra {
  id: string;
  project_id: string;
  era_index: number;
  title: string;
  chapter_range: string;
  sim_day_range: string;
  summary: string;
}

export interface UserRelationship {
  project_id: string;
  user_a_id: string;
  user_b_id: string;
  interaction_count: number;
  affinity: number;
  memory_note: string;
  last_sim_day: number;
}

export type CrowdDensity = "compact" | "standard" | "bustling";
export type ThinkingLevel = "minimal" | "low" | "medium" | "high";

export interface SettingsResponse {
  cache_story_model: string;
  discourse_model: string;
  structured_json_model: string;
  max_cached_calls_per_tick: number;
  story_cache_ttl_minutes: number;
  gemini_discourse_thinking_budget: number | null;
  gemini_structured_thinking_budget: number | null;
  gemini_thinking_level: ThinkingLevel | null;
  crowd_density: CrowdDensity;
  openai_base_url: string;
  has_gemini_key: boolean;
  has_openai_key: boolean;
  has_anthropic_key: boolean;
}

export interface UpdateSettingsInput {
  cache_story_model?: string;
  discourse_model?: string;
  structured_json_model?: string;
  max_cached_calls_per_tick?: number;
  story_cache_ttl_minutes?: number;
  gemini_discourse_thinking_budget?: number | null;
  gemini_structured_thinking_budget?: number | null;
  gemini_thinking_level?: ThinkingLevel | null;
  crowd_density?: CrowdDensity;
  openai_base_url?: string;
  gemini_api_key?: string;
  openai_api_key?: string;
  anthropic_api_key?: string;
}

export interface AuthStatusResponse {
  auth_required: boolean;
  authenticated: boolean;
}

export interface CreateBurnerInput {
  handle: string;
  display_name?: string;
}

export interface HumanInterventionInput {
  author_id: string;
  platform_id: string;
  space_id: string;
  node_type: NodeType;
  body: string;
  title?: string | null;
  parent_id?: string | null;
  quoted_node_id?: string | null;
  force_aftermath?: boolean;
}

export interface HumanInterventionResponse {
  tick: SimulationTick;
  pending_aftermath_count: number;
}

export interface ConsolidateResponse {
  consolidated: boolean;
  tick: SimulationTick | null;
  zeitgeist: ZeitgeistRecord | null;
  pending_aftermath_count: number;
}

export type EngageAction =
  | "like"
  | "unlike"
  | "dislike"
  | "undislike"
  | "repost"
  | "unrepost";

export interface EngageNodeInput {
  actor_id: string;
  action: EngageAction;
}

export interface UserProfileStats {
  total_posts: number;
  total_replies: number;
  total_fanworks: number;
  total_likes_received: number;
  total_dislikes_received: number;
  post_karma: number;
  comment_karma: number;
  total_quotes_received: number;
}

export interface UserProfileResponse {
  user: User;
  nodes: FeedNode[];
  stats: UserProfileStats;
}

export interface TimeSkipResponse {
  project: Project | null;
  tick: SimulationTick;
}

export interface ActiveSimulationStatus {
  is_live: boolean;
  kind: string;
  label: string;
  tick_id: string | null;
  tick_type: string;
  chapter_num: number | null;
  stages: string[];
  last_completed_stage: string;
  current_stage: string;
  completed_stages_count: number;
  total_stages: number;
  nodes_generated: number;
  elapsed_seconds: number | null;
}

export interface ProjectStatusResponse {
  active_simulation: ActiveSimulationStatus | null;
  latest_tick: SimulationTick | null;
  pending_aftermath_count: number;
}

export interface ProjectDetailResponse {
  project: Project;
  spaces: Space[];
  chapters: Chapter[];
  drafts: ChapterDraft[];
  zeitgeist: ZeitgeistRecord | null;
  eras: FandomEra[];
  ticks: SimulationTick[];
  human_accounts: User[];
  pending_aftermath_count: number;
  active_simulation: ActiveSimulationStatus | null;
}

export interface ChapterDropResponse {
  project: Project | null;
  chapter: Chapter | null;
  tick: SimulationTick;
}

export interface CreateProjectInput {
  title: string;
  work_type: WorkType;
  scale_preset: ScalePreset;
  fandom_context?: string;
}

export interface ChapterDropInput {
  title: string;
  raw_text: string;
  author_note?: string;
  days_since_last_chapter_override?: number | null;
  advance_clock?: boolean;
}

export class ApiError extends Error {
  status: number;
  tickId?: string;
  stage?: string;
  detail?: unknown;

  constructor(
    message: string,
    status: number,
    options?: { tickId?: string; stage?: string; detail?: unknown }
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.tickId = options?.tickId;
    this.stage = options?.stage;
    this.detail = options?.detail;
  }
}

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL ||
  (import.meta.env.DEV ? "http://localhost:8000" : "")
).replace(/\/+$/, "");

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    credentials: "include",
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    let detail: unknown = undefined;
    let message = `Request failed with status ${response.status}`;
    let tickId: string | undefined;
    let stage: string | undefined;

    try {
      const body = (await response.json()) as { detail?: unknown };
      detail = body.detail;
      if (typeof body.detail === "string") {
        message = body.detail;
      } else if (body.detail && typeof body.detail === "object") {
        const obj = body.detail as Record<string, unknown>;
        if (typeof obj.message === "string") message = obj.message;
        if (typeof obj.tick_id === "string") tickId = obj.tick_id;
        if (typeof obj.stage === "string") stage = obj.stage;
      }
    } catch {
      // Ignore JSON parse error on non-JSON error responses
    }
    throw new ApiError(message, response.status, { tickId, stage, detail });
  }

  return (await response.json()) as T;
}

export function fetchPlatforms(): Promise<PlatformDescriptor[]> {
  return requestJson<PlatformDescriptor[]>("/api/platforms");
}

export function fetchAuthStatus(): Promise<AuthStatusResponse> {
  return requestJson<AuthStatusResponse>("/api/auth/status");
}

export function loginWithPassword(password: string): Promise<AuthStatusResponse> {
  return requestJson<AuthStatusResponse>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ password }),
  });
}

export function logoutSession(): Promise<AuthStatusResponse> {
  return requestJson<AuthStatusResponse>("/api/auth/logout", {
    method: "POST",
  });
}

export function fetchProjectStatus(
  projectId: string
): Promise<ProjectStatusResponse> {
  return requestJson<ProjectStatusResponse>(`/api/projects/${projectId}/status`);
}

export function fetchProjects(): Promise<Project[]> {
  return requestJson<Project[]>("/api/projects");
}

export function createProject(input: CreateProjectInput): Promise<Project> {
  return requestJson<Project>("/api/projects", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function fetchProjectDetail(projectId: string): Promise<ProjectDetailResponse> {
  return requestJson<ProjectDetailResponse>(`/api/projects/${projectId}`);
}

export function uploadChapter(
  projectId: string,
  input: ChapterDropInput
): Promise<ChapterDropResponse> {
  return requestJson<ChapterDropResponse>(`/api/projects/${projectId}/chapters`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function resumeTick(
  projectId: string,
  tickId: string
): Promise<{ tick: SimulationTick }> {
  return requestJson<{ tick: SimulationTick }>(
    `/api/projects/${projectId}/ticks/${tickId}/resume`,
    { method: "POST" }
  );
}

export function fetchFeed(
  projectId: string,
  params?: { platform_id?: string; space_id?: string; tick_id?: string }
): Promise<FeedNode[]> {
  const qs = new URLSearchParams();
  if (params?.platform_id) qs.set("platform_id", params.platform_id);
  if (params?.space_id) qs.set("space_id", params.space_id);
  if (params?.tick_id) qs.set("tick_id", params.tick_id);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<FeedNode[]>(`/api/projects/${projectId}/feed${suffix}`);
}

export function fetchUsers(
  projectId: string,
  params?: { role?: AccountRole; active_only?: boolean }
): Promise<User[]> {
  const qs = new URLSearchParams();
  if (params?.role) qs.set("role", params.role);
  if (params?.active_only) qs.set("active_only", "true");
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<User[]>(`/api/projects/${projectId}/users${suffix}`);
}

export function fetchZeitgeist(projectId: string): Promise<ZeitgeistRecord> {
  return requestJson<ZeitgeistRecord>(`/api/projects/${projectId}/zeitgeist`);
}

export function fetchEras(projectId: string): Promise<FandomEra[]> {
  return requestJson<FandomEra[]>(`/api/projects/${projectId}/eras`);
}

export function fetchRelationships(
  projectId: string,
  userId?: string
): Promise<UserRelationship[]> {
  const suffix = userId ? `?user_id=${encodeURIComponent(userId)}` : "";
  return requestJson<UserRelationship[]>(
    `/api/projects/${projectId}/relationships${suffix}`
  );
}

export function triggerTimeSkip(
  projectId: string,
  deltaDays: number
): Promise<TimeSkipResponse> {
  return requestJson<TimeSkipResponse>(`/api/projects/${projectId}/time-skip`, {
    method: "POST",
    body: JSON.stringify({ delta_days: deltaDays }),
  });
}

export function createBurner(
  projectId: string,
  input: CreateBurnerInput
): Promise<User> {
  return requestJson<User>(`/api/projects/${projectId}/burners`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function postIntervention(
  projectId: string,
  input: HumanInterventionInput
): Promise<HumanInterventionResponse> {
  return requestJson<HumanInterventionResponse>(
    `/api/projects/${projectId}/interventions`,
    {
      method: "POST",
      body: JSON.stringify(input),
    }
  );
}

export function consolidateAftermath(
  projectId: string
): Promise<ConsolidateResponse> {
  return requestJson<ConsolidateResponse>(
    `/api/projects/${projectId}/consolidate`,
    { method: "POST" }
  );
}

export function fetchSettings(): Promise<SettingsResponse> {
  return requestJson<SettingsResponse>("/api/settings");
}

export function updateSettings(
  input: UpdateSettingsInput
): Promise<SettingsResponse> {
  return requestJson<SettingsResponse>("/api/settings", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function engageNode(
  projectId: string,
  nodeId: string,
  input: EngageNodeInput
): Promise<ContentNodeMetrics> {
  return requestJson<ContentNodeMetrics>(
    `/api/projects/${projectId}/nodes/${nodeId}/engage`,
    {
      method: "POST",
      body: JSON.stringify(input),
    }
  );
}

export function fetchUserProfile(
  projectId: string,
  userId: string,
  params?: { platform_id?: string }
): Promise<UserProfileResponse> {
  const suffix = params?.platform_id
    ? `?platform_id=${encodeURIComponent(params.platform_id)}`
    : "";
  return requestJson<UserProfileResponse>(
    `/api/projects/${projectId}/users/${userId}/profile${suffix}`
  );
}

export function updateProject(
  projectId: string,
  input: UpdateProjectInput
): Promise<Project> {
  return requestJson<Project>(`/api/projects/${projectId}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

export function deleteProject(
  projectId: string
): Promise<{ deleted: boolean; project_id: string }> {
  return requestJson<{ deleted: boolean; project_id: string }>(
    `/api/projects/${projectId}`,
    { method: "DELETE" }
  );
}

export function publishChapterSilent(
  projectId: string,
  input: SilentChapterInput
): Promise<{ project: Project | null; chapter: Chapter }> {
  return requestJson<{ project: Project | null; chapter: Chapter }>(
    `/api/projects/${projectId}/chapters/silent`,
    {
      method: "POST",
      body: JSON.stringify(input),
    }
  );
}

export function updateChapter(
  projectId: string,
  chapterNum: number,
  input: UpdateChapterInput
): Promise<Chapter> {
  return requestJson<Chapter>(
    `/api/projects/${projectId}/chapters/${chapterNum}`,
    {
      method: "PATCH",
      body: JSON.stringify(input),
    }
  );
}

export function deleteLatestChapter(
  projectId: string
): Promise<{ deleted_chapter_num: number; deleted_nodes_count: number; project: Project }> {
  return requestJson<{
    deleted_chapter_num: number;
    deleted_nodes_count: number;
    project: Project;
  }>(`/api/projects/${projectId}/chapters/latest`, { method: "DELETE" });
}

export function deleteHumanNode(
  projectId: string,
  nodeId: string,
  actorId: string
): Promise<DeleteNodeResponse> {
  return requestJson<DeleteNodeResponse>(
    `/api/projects/${projectId}/nodes/${nodeId}?actor_id=${encodeURIComponent(actorId)}`,
    { method: "DELETE" }
  );
}

export function previewSplitManuscript(
  projectId: string,
  rawText: string,
  delimiterRegex?: string
): Promise<{ chapters: DraftSplitPreviewItem[] }> {
  return requestJson<{ chapters: DraftSplitPreviewItem[] }>(
    `/api/projects/${projectId}/drafts/preview-split`,
    {
      method: "POST",
      body: JSON.stringify({
        raw_text: rawText,
        delimiter_regex: delimiterRegex || null,
      }),
    }
  );
}

export function createDraftsBulk(
  projectId: string,
  drafts: { title: string; raw_text: string; author_note?: string }[]
): Promise<ChapterDraft[]> {
  return requestJson<ChapterDraft[]>(`/api/projects/${projectId}/drafts`, {
    method: "POST",
    body: JSON.stringify({ drafts }),
  });
}

export function updateDraft(
  projectId: string,
  draftId: string,
  input: UpdateChapterInput
): Promise<ChapterDraft> {
  return requestJson<ChapterDraft>(
    `/api/projects/${projectId}/drafts/${draftId}`,
    {
      method: "PATCH",
      body: JSON.stringify(input),
    }
  );
}

export function deleteDraft(
  projectId: string,
  draftId: string
): Promise<{ deleted: boolean; draft_id: string }> {
  return requestJson<{ deleted: boolean; draft_id: string }>(
    `/api/projects/${projectId}/drafts/${draftId}`,
    { method: "DELETE" }
  );
}

export function reorderDrafts(
  projectId: string,
  draftIds: string[]
): Promise<ChapterDraft[]> {
  return requestJson<ChapterDraft[]>(`/api/projects/${projectId}/drafts/reorder`, {
    method: "PUT",
    body: JSON.stringify({ draft_ids: draftIds }),
  });
}

export function publishDraft(
  projectId: string,
  draftId: string,
  input: PublishDraftInput
): Promise<{ project: Project | null; chapter: Chapter | null; tick: SimulationTick | null }> {
  return requestJson<{
    project: Project | null;
    chapter: Chapter | null;
    tick: SimulationTick | null;
  }>(`/api/projects/${projectId}/drafts/${draftId}/publish`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function publishPostCanon(
  projectId: string,
  input: PostCanonInput
): Promise<{
  project: Project | null;
  silent_chapters: Chapter[];
  final_chapter: Chapter | null;
  tick: SimulationTick;
}> {
  return requestJson<{
    project: Project | null;
    silent_chapters: Chapter[];
    final_chapter: Chapter | null;
    tick: SimulationTick;
  }>(`/api/projects/${projectId}/drafts/post-canon`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}
