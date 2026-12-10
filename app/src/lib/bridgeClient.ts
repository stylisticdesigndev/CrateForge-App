export interface TrackRecord {
  id: number;
  filepath: string;
  title: string;
  artist: string;
  bpm: number | null;
  musical_key: string | null;
  camelot_code: string | null;
  genre: string;
  subgenre: string;
  source_type: 'local' | 'streaming';
  cloud_id: string | null;
  energy_score: number;
  textual_summary: string;
  created_at: string;
  similarity_score?: number;
}

export interface GenreBreakdown {
  genre: string;
  subgenre: string;
  count: number;
}

export interface CrateExportLog {
  id: number;
  crate_name: string;
  crate_path: string;
  query_prompt: string;
  track_count: number;
  created_at: string;
}

export interface LibraryStats {
  total_tracks: number;
  local_tracks: number;
  streaming_tracks: number;
  average_bpm: number;
  genre_breakdown: GenreBreakdown[];
  recent_exports: CrateExportLog[];
}

export interface SeratoCrateInfo {
  filename: string;
  path: string;
  parent_crate: string;
  subcrate: string | null;
  is_nested: boolean;
  size_bytes: number;
  version: string;
  track_count: number;
  tracks: string[];
}

export interface BackupMetaSummary {
  auto_save_enabled: boolean;
  auto_save_dir: string;
  cloud_mirror_dir: string | null;
  last_auto_save_at: string | null;
  pending_relink_count: number;
  taxonomy?: Record<string, string[]>;
}

export interface TaxonomyRenameRecord {
  id?: number;
  item_type: 'genre' | 'subgenre';
  parent_genre?: string;
  old_name: string;
  new_name: string;
  renamed_at?: string;
}

export interface GenreAliasRecord {
  id?: number;
  source_genre: string;
  source_subgenre: string;
  source_key: string;
  target_genre: string;
  target_subgenre: string;
  created_at?: string;
}

export interface MergeTaxonomySource {
  genre: string;
  subgenre?: string;
}

export interface MergeTaxonomyPreviewResponse {
  ok: boolean;
  valid: boolean;
  merge_mode: 'genre' | 'subgenre';
  affected_tracks: number;
  local_count: number;
  streaming_count: number;
  source_labels: string[];
  effective_sources: MergeTaxonomySource[];
  target_genre: string;
  target_subgenre: string;
  preserve_subgenres: boolean;
  target_label: string;
  migrated_subgenres: string[];
  deduplicated_subgenres: string[];
  tracks_sample: string[];
}

export interface MergeTaxonomyResponse {
  ok: boolean;
  merge_id: number;
  merge_mode: 'genre' | 'subgenre';
  affected_tracks: number;
  source_labels: string[];
  target_genre: string;
  target_subgenre: string;
  preserve_subgenres: boolean;
  migrated_subgenres: string[];
  deduplicated_subgenres: string[];
  taxonomy: Record<string, string[]>;
  aliases: GenreAliasRecord[];
  error?: string;
}

export interface UndoMergeTaxonomyResponse {
  ok: boolean;
  merge_id?: number;
  restored_tracks: number;
  taxonomy: Record<string, string[]>;
  aliases: GenreAliasRecord[];
  error?: string;
}

export interface DashboardStateResponse {
  ok: boolean;
  tracks: TrackRecord[];
  stats: LibraryStats;
  serato_crates: SeratoCrateInfo[];
  paths: {
    library_root: string;
    serato_subcrates: string;
    sqlite_db: string;
  };
  backup_meta?: BackupMetaSummary;
  taxonomy_renames?: TaxonomyRenameRecord[];
  genre_aliases?: GenreAliasRecord[];
}

export interface CloudDriveFolder {
  id: string;
  provider: 'dropbox' | 'google_drive' | 'icloud' | 'onedrive';
  label: string;
  root_path: string;
  backup_dir: string;
  has_existing_backup: boolean;
}

export interface BackupFileMeta {
  filename: string;
  path: string;
  size_bytes: number;
  created_at: string;
  modified_at: string;
  track_count: number;
  genre_count: number;
  kind: 'autosave' | 'manual';
}

export interface BackupConfig {
  auto_save_enabled: boolean;
  auto_save_dir: string;
  cloud_mirror_dir: string | null;
  cloud_auto_sync?: boolean;
  max_rolling_snapshots: number;
  last_auto_save_at: string | null;
  last_auto_save_path: string | null;
  last_manual_backup_at: string | null;
  last_manual_backup_path: string | null;
  taxonomy: Record<string, string[]>;
}

export interface CloudOAuthProviderStatus {
  provider: 'google_drive' | 'dropbox';
  label: string;
  connected: boolean;
  has_client_id: boolean;
  client_id: string;
  client_secret_configured: boolean;
  account_email: string;
  account_name: string;
  expires_at: number;
  connected_at: string;
  last_sync_at: string;
  last_sync_file: string;
}

export interface CloudAuthStatus {
  any_connected: boolean;
  providers: {
    google_drive: CloudOAuthProviderStatus;
    dropbox: CloudOAuthProviderStatus;
  };
}

export interface CloudRemoteBackupFile {
  provider: 'google_drive' | 'dropbox';
  id: string;
  name: string;
  path: string;
  size_bytes: number;
  modified_at: string;
}

export interface PendingRelinkTrack {
  filepath?: string;
  filename: string;
  title: string;
  artist: string;
  genre: string;
  subgenre: string;
  bpm: number | null;
}

export interface BackupStatusResponse {
  ok: boolean;
  config: BackupConfig;
  cloud_folders: CloudDriveFolder[];
  cloud_auth?: CloudAuthStatus;
  backups: BackupFileMeta[];
  pending_relinks: PendingRelinkTrack[];
  current_summary: {
    track_count: number;
    labeled_count: number;
    local_count: number;
    streaming_count: number;
    genre_count: number;
    subgenre_count: number;
    custom_crate_count: number;
  };
}

export interface BackupPreviewResponse {
  ok: boolean;
  created_at: string;
  source_library_root: string;
  total_tracks: number;
  matched_local: number;
  missing_local: number;
  streaming_count: number;
  genre_count: number;
  subgenre_count: number;
  custom_crate_count: number;
  missing_samples: string[];
  taxonomy: Record<string, string[]>;
}

export interface RestoreBackupResponse {
  ok: boolean;
  restored_local: number;
  restored_streaming: number;
  pending_local: number;
  failed_count: number;
  errors?: string[];
  custom_crates_restored: number;
  genres_restored: number;
  subgenres_restored: number;
  taxonomy: Record<string, string[]>;
  pending_relinks: PendingRelinkTrack[];
}

export interface SequencedSetTrack {
  position: number;
  track: TrackRecord;
  transition_from_prev: string;
  harmonic_compatibility: 'opener' | 'perfect' | 'harmonic' | 'boost' | 'contrast' | 'neutral';
}

export interface SynthesizedCrateResult {
  parsed_prompt: {
    raw_prompt: string;
    suggested_crate_name: string;
    bpm_min: number | null;
    bpm_max: number | null;
    target_bpm: number | null;
    target_key: string | null;
    genre_filter: string | null;
    subgenre_filter: string | null;
    source_filter: string | null;
    energy_arc: string;
  };
  crate_name: string;
  crate_path: string | null;
  tracks: SequencedSetTrack[];
  narrative_summary: string;
}

export interface GenreSuggestionItem {
  genre: string;
  subgenre: string;
  confidence: number;
  in_taxonomy: boolean;
  is_fusion: boolean;
  vibe_tags: string[];
  reason: string;
  source: string;
}

export interface GenreSuggestResponse {
  ok: boolean;
  track_id: number | null;
  artist: string;
  title: string;
  effective_bpm: number | null;
  engine: string;
  track_vibe_summary: string;
  audio_profile: {
    analyzed?: boolean;
    estimated_bpm?: number | null;
    sub_bass_ratio?: number;
    mid_warmth_ratio?: number;
    brightness_ratio?: number;
    four_on_floor_score?: number;
    syncopation_score?: number;
    groove_style?: string;
    vibe_descriptors?: string[];
  };
  context_clues: {
    playlists: string[];
    remixer: string;
    recording_tags: string[];
    neighbors_count: number;
  };
  suggestions: GenreSuggestionItem[];
}

export type VetterTag = '[Clean]' | '[Clean-P]' | '[Dirty]' | '[Unverified]';

export type VetterQueueStatus = 'pending' | 'processing' | 'done' | 'error';

export type VetterProcessingMode = 'fast' | 'deep';

export interface VetterMatchedWord {
  word: string;
  confidence: number;
  timestamp: number | null;
  timestamp_formatted: string;
  source: 'system' | 'custom' | string;
}

export interface VetterQueueItem {
  id: number;
  track_id: number | null;
  filepath: string;
  filename: string;
  original_title: string;
  new_title: string | null;
  artist: string;
  status: VetterQueueStatus;
  processing_mode: VetterProcessingMode | string;
  result_tag: VetterTag | null;
  clarity_pct: number | null;
  matched_words: VetterMatchedWord[];
  decision_reason: string | null;
  manual_override: boolean;
  error_message: string | null;
  duration_ms: number | null;
  added_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface VetterRunnerState {
  status: 'idle' | 'running' | 'paused';
  current_item_id: number | null;
  current_filename: string | null;
  current_stage: string | null;
  caffeinate_active: boolean;
  elapsed_seconds: number;
  eta_seconds: number | null;
  avg_track_seconds: number | null;
  completed_count: number;
  pending_count: number;
  processing_count: number;
  error_count: number;
  total_count: number;
  progress_pct: number;
  tag_counts: Record<VetterTag, number>;
}

export interface VetterSettings {
  clarity_threshold: number;
  processing_mode: VetterProcessingMode;
  prevent_sleep: boolean;
  rescan_already_vetted: boolean;
  custom_list_enabled: boolean;
  auto_escalate_deep?: boolean;
}

export interface VetterBlocklistCategory {
  label: string;
  words: string[];
}

export interface VetterCustomWord {
  id: number;
  word: string;
  created_at: string;
}

export interface VetterBlocklistState {
  system_core: string[];
  system_core_categories: VetterBlocklistCategory[];
  system_core_count: number;
  custom_words: VetterCustomWord[];
  custom_list_enabled: boolean;
}

export interface VetterCapabilities {
  faster_whisper_available: boolean;
  demucs_available: boolean;
  caffeinate_available: boolean;
  whisper_model_cached?: boolean;
  demucs_model_cached?: boolean;
}

export interface VetterStateResponse {
  ok: boolean;
  runner: VetterRunnerState;
  settings: VetterSettings;
  blocklist: VetterBlocklistState;
  capabilities: VetterCapabilities;
  queue: VetterQueueItem[];
}

export interface VetterEnqueueResponse {
  ok: boolean;
  added_count: number;
  already_queued_count: number;
  ignored_streaming_count: number;
  ignored_streaming_names: string[];
  notice: string | null;
  state: VetterStateResponse;
}

export interface VetterCustomWordMutationResponse {
  ok: boolean;
  code?: string;
  error?: string;
  word?: VetterCustomWord;
  state?: VetterStateResponse;
}

declare global {
  interface Window {
    __TAURI_INTERNALS__?: {
      invoke: (cmd: string, args?: Record<string, unknown>) => Promise<string>;
    };
  }
}

export async function callBridge<T = Record<string, unknown>>(
  action: string,
  payload: Record<string, unknown> = {}
): Promise<T> {
  if (typeof window !== 'undefined' && window.__TAURI_INTERNALS__?.invoke) {
    const raw = await window.__TAURI_INTERNALS__.invoke('invoke_crateforge_bridge', {
      action,
      payload: JSON.stringify(payload),
    });
    return JSON.parse(raw) as T;
  }

  const response = await fetch('http://127.0.0.1:8765/api/rpc', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, payload }),
  });

  if (!response.ok) {
    const errText = await response.text();
    throw new Error(`Bridge HTTP Error (${response.status}): ${errText}`);
  }
  return (await response.json()) as T;
}
