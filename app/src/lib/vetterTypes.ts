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

export interface VetterBatchControlResponse {
  ok: boolean;
  state: VetterStateResponse;
}

export interface VetterUpdateSettingsResponse {
  ok: boolean;
  settings: VetterSettings;
  state: VetterStateResponse;
}

export interface VetterOverrideTagResponse {
  ok: boolean;
  item?: VetterQueueItem;
  error?: string;
  state: VetterStateResponse;
}

export interface VetterCustomWordMutationResponse {
  ok: boolean;
  code?: string;
  error?: string;
  word?: VetterCustomWord;
  state?: VetterStateResponse;
}

export interface VetterPickFilesResponse {
  ok: boolean;
  filepaths: string[];
}

export interface VetterPickFolderResponse {
  ok: boolean;
  path?: string;
  cancelled?: boolean;
}
