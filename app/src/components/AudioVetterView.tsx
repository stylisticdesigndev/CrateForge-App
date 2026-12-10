import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FolderOpen,
  Library,
  ListFilter,
  Lock,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  UploadCloud,
  X,
  Zap,
} from 'lucide-react';
import { callBridge, TrackRecord } from '../lib/bridgeClient';
import type {
  VetterBatchControlResponse,
  VetterCustomWordMutationResponse,
  VetterEnqueueResponse,
  VetterMatchedWord,
  VetterOverrideTagResponse,
  VetterPickFilesResponse,
  VetterPickFolderResponse,
  VetterProcessingMode,
  VetterQueueItem,
  VetterStateResponse,
  VetterTag,
  VetterUpdateSettingsResponse,
} from '../lib/vetterTypes';

interface AudioVetterViewProps {
  libraryTracks: TrackRecord[];
  onRefreshLibrary: () => Promise<void> | void;
  onVetterStateChange?: (state: VetterStateResponse) => void;
  onToast?: (msg: string) => void;
}

type QueueFilterTab =
  | 'all'
  | 'pending'
  | 'dirty'
  | 'clean_p'
  | 'clean'
  | 'unverified'
  | 'errors';

const DEFAULT_TAG_COUNTS: Record<VetterTag, number> = {
  '[Clean]': 0,
  '[Clean-P]': 0,
  '[Dirty]': 0,
  '[Unverified]': 0,
};

const STREAMING_SCHEMES = [
  'tidal://',
  'beatport://',
  'beatsource://',
  'soundcloud://',
  'apple_music://',
  'spotify://',
];

function formatDuration(totalSeconds: number | null | undefined): string {
  if (totalSeconds === null || totalSeconds === undefined || !Number.isFinite(totalSeconds)) {
    return '—';
  }
  const secs = Math.max(0, Math.floor(totalSeconds));
  const hrs = Math.floor(secs / 3600);
  const mins = Math.floor((secs % 3600) / 60);
  const remSecs = secs % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, '0')}:${String(remSecs).padStart(2, '0')}`;
  }
  return `${String(mins).padStart(2, '0')}:${String(remSecs).padStart(2, '0')}`;
}

function formatClarityPct(clarity: number): string {
  const rounded = Math.round(clarity * 10) / 10;
  return Number.isInteger(rounded) ? `${rounded}%` : `${rounded.toFixed(1)}%`;
}

function formatConfidencePct(confidence: number): number {
  if (!Number.isFinite(confidence)) return 0;
  if (confidence > 0 && confidence <= 1 && !Number.isInteger(confidence)) {
    return Math.round(confidence * 100);
  }
  return Math.round(confidence);
}

function formatStageLabel(stage: string | null): string {
  if (!stage) return 'Processing audio';
  switch (stage) {
    case 'downloading_model':
      return 'Downloading Whisper AI model (one-time ~145 MB)…';
    case 'loading_model':
      return 'Loading Whisper AI model into memory…';
    case 'downloading_demucs':
      return 'Downloading Demucs vocal model (one-time ~80 MB)…';
    case 'loading_demucs':
      return 'Loading Demucs vocal model into memory…';
    case 'precheck':
      return 'Record pool pre-check';
    case 'isolating_vocals':
      return 'Isolating vocals';
    case 'transcribing':
      return 'Transcribing speech';
    case 'retrying_no_vad':
      return 'Retrying Fast Mode without VAD…';
    case 'escalating_deep':
      return 'Auto-escalating to Deep Vocal-Isolation…';
    case 'scanning_profanity':
      return 'Scanning blocklist';
    case 'writing_tags':
      return 'Writing ID3 title tag';
    case 'syncing_serato':
      return 'Syncing Serato database';
    default:
      return stage.replace(/_/g, ' ');
  }
}

function formatCompactFindings(matchedWords: VetterMatchedWord[]): string | null {
  if (matchedWords.length === 0) return null;
  if (matchedWords.length === 1) {
    const m = matchedWords[0];
    return `"${m.word}" ${formatConfidencePct(m.confidence)}%${
      m.timestamp_formatted ? ` @ ${m.timestamp_formatted}` : ''
    }`;
  }
  const top = matchedWords.reduce((best, cur) =>
    formatConfidencePct(cur.confidence) > formatConfidencePct(best.confidence) ? cur : best
  );
  return `${matchedWords.length} matches · top "${top.word}" ${formatConfidencePct(top.confidence)}%${
    top.timestamp_formatted ? ` @ ${top.timestamp_formatted}` : ''
  } · +${matchedWords.length - 1} more`;
}

function PillSwitch({
  checked,
  onChange,
  ariaLabel,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  ariaLabel: string;
}) {
  return (
    <span className="relative inline-flex items-center shrink-0">
      <input
        type="checkbox"
        role="switch"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        aria-label={ariaLabel}
        className="sr-only cf-switch-input"
      />
      <span
        aria-hidden="true"
        className="cf-switch cf-switch-lg"
        data-on={checked ? 'true' : 'false'}
      />
    </span>
  );
}

function getTrailingSafetyTag(title: string): VetterTag | null {
  const match = title.match(/\s*\[(Clean|Dirty|Clean-P|Unverified)\]\s*$/i);
  if (!match) return null;
  const raw = match[1].toLowerCase();
  if (raw === 'clean') return '[Clean]';
  if (raw === 'clean-p') return '[Clean-P]';
  if (raw === 'dirty') return '[Dirty]';
  if (raw === 'unverified') return '[Unverified]';
  return null;
}

function getStreamingProviderLabel(track: TrackRecord): string {
  const cid = track.cloud_id || '';
  if (cid.startsWith('apple_music')) return 'Apple Music';
  if (cid.startsWith('beatport')) return 'Beatport';
  if (cid.startsWith('beatsource')) return 'Beatsource';
  if (cid.startsWith('soundcloud')) return 'SoundCloud';
  return 'TIDAL';
}

function getSafetyTagBadgeClass(tag: VetterTag | null): string {
  switch (tag) {
    case '[Clean]':
      return 'bg-[#3FE0F0]/10 text-[#3FE0F0] border border-[#3FE0F0]/50';
    case '[Clean-P]':
      return 'bg-[#F5B841]/10 text-[#F5B841] border border-[#F5B841]/50';
    case '[Dirty]':
      return 'bg-[#F0506E]/10 text-[#F0506E] border border-[#F0506E]/50';
    case '[Unverified]':
      return 'bg-white/[0.06] text-white/65 border border-white/[0.16]';
    default:
      return 'bg-white/[0.05] text-white/50 border border-white/10';
  }
}

function decodeFileUri(uri: string): string {
  const stripped = uri.replace(/^file:\/\/localhost/i, '').replace(/^file:\/\//i, '');
  try {
    return decodeURIComponent(stripped);
  } catch {
    return stripped;
  }
}

function isStreamingUri(value: string): boolean {
  const lower = value.trim().toLowerCase();
  return STREAMING_SCHEMES.some((scheme) => lower.startsWith(scheme));
}

export default function AudioVetterView({
  libraryTracks,
  onRefreshLibrary,
  onVetterStateChange,
  onToast,
}: AudioVetterViewProps) {
  const [vetterState, setVetterState] = useState<VetterStateResponse | null>(null);
  const [isLoadingState, setIsLoadingState] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [isMutating, setIsMutating] = useState(false);

  // Local slider value synced with settings.clarity_threshold
  const [localThreshold, setLocalThreshold] = useState<number>(85);
  const isDraggingSliderRef = useRef(false);
  const thresholdCommitTimerRef = useRef<number | null>(null);

  // Live-ticking elapsed timer synced to backend polls
  const [liveElapsedSeconds, setLiveElapsedSeconds] = useState<number>(0);
  const pollAnchorRef = useRef<{ baseElapsed: number; syncedAtMs: number }>({
    baseElapsed: 0,
    syncedAtMs: Date.now(),
  });

  // Track completed count increases to refresh main library
  const prevCompletedRef = useRef<number | null>(null);
  const pollingInFlightRef = useRef(false);

  // Enqueue / Dropzone / Streaming notice state
  const [isDragging, setIsDragging] = useState(false);
  const [pathInput, setPathInput] = useState('');
  const [streamingNotice, setStreamingNotice] = useState<{
    count: number;
    names: string[];
    message: string;
  } | null>(null);
  const fileFallbackInputRef = useRef<HTMLInputElement | null>(null);

  // Queue filter & search
  const [activeFilter, setActiveFilter] = useState<QueueFilterTab>('all');
  const [queueSearch, setQueueSearch] = useState('');
  const [overridingId, setOverridingId] = useState<number | null>(null);

  // Two-Tier Blocklist Drawer (<dialog className="tag-review-drawer">)
  const [isBlocklistDrawerOpen, setIsBlocklistDrawerOpen] = useState(false);
  const blocklistDialogRef = useRef<HTMLDialogElement | null>(null);
  const blocklistPointerDownOutsideRef = useRef(false);
  const customWordInputRef = useRef<HTMLInputElement | null>(null);
  const [newCustomWord, setNewCustomWord] = useState('');
  const [customWordServerError, setCustomWordServerError] = useState<string | null>(null);
  const [coreBlocklistSearch, setCoreBlocklistSearch] = useState('');

  // Library Track Picker Modal (<dialog className="cf-modal">)
  const [isLibraryPickerOpen, setIsLibraryPickerOpen] = useState(false);
  const libraryPickerDialogRef = useRef<HTMLDialogElement | null>(null);
  const libraryPickerPointerDownOutsideRef = useRef(false);
  const libraryPickerSearchRef = useRef<HTMLInputElement | null>(null);
  const [libraryPickerSearch, setLibraryPickerSearch] = useState('');
  const [localOnlyFilter, setLocalOnlyFilter] = useState(false);
  const [selectedLibraryTrackIds, setSelectedLibraryTrackIds] = useState<Set<number>>(new Set());

  const applyVetterState = useCallback(
    (nextState: VetterStateResponse) => {
      setVetterState(nextState);
      setLoadError(null);
      onVetterStateChange?.(nextState);

      if (!isDraggingSliderRef.current) {
        setLocalThreshold(nextState.settings.clarity_threshold);
      }

      const elapsed = nextState.runner.elapsed_seconds || 0;
      pollAnchorRef.current = {
        baseElapsed: elapsed,
        syncedAtMs: Date.now(),
      };
      setLiveElapsedSeconds(elapsed);

      const nextCompleted = nextState.runner.completed_count || 0;
      if (prevCompletedRef.current !== null && nextCompleted > prevCompletedRef.current) {
        void onRefreshLibrary();
      }
      prevCompletedRef.current = nextCompleted;
    },
    [onRefreshLibrary, onVetterStateChange]
  );

  const fetchVetterState = useCallback(
    async (options?: { silent?: boolean }) => {
      if (options?.silent && pollingInFlightRef.current) return;
      if (!options?.silent) setIsLoadingState(true);
      pollingInFlightRef.current = true;
      try {
        const res = await callBridge<VetterStateResponse>('vetter_state');
        if (res && res.ok) {
          applyVetterState(res);
        } else {
          setLoadError('Could not load Audio Vetter state.');
        }
      } catch (err) {
        if (!options?.silent) {
          setLoadError(`Audio Vetter bridge unavailable: ${String(err)}`);
        }
      } finally {
        pollingInFlightRef.current = false;
        if (!options?.silent) setIsLoadingState(false);
      }
    },
    [applyVetterState]
  );

  useEffect(() => {
    void fetchVetterState();
    return () => {
      if (thresholdCommitTimerRef.current !== null) {
        window.clearTimeout(thresholdCommitTimerRef.current);
      }
    };
  }, [fetchVetterState]);

  // Poll vetter_state every 1000ms while runner.status === 'running'
  const runnerStatus = vetterState?.runner.status ?? 'idle';
  useEffect(() => {
    if (runnerStatus !== 'running') return;
    const pollId = window.setInterval(() => {
      void fetchVetterState({ silent: true });
    }, 1000);
    return () => window.clearInterval(pollId);
  }, [runnerStatus, fetchVetterState]);

  // Live-ticking elapsed timer while running
  useEffect(() => {
    if (runnerStatus !== 'running') return;
    const tickId = window.setInterval(() => {
      const deltaSec = Math.floor((Date.now() - pollAnchorRef.current.syncedAtMs) / 1000);
      setLiveElapsedSeconds(pollAnchorRef.current.baseElapsed + Math.max(0, deltaSec));
    }, 1000);
    return () => window.clearInterval(tickId);
  }, [runnerStatus]);

  // Native <dialog> sync for Two-Tier Blocklist Drawer
  useEffect(() => {
    const dlg = blocklistDialogRef.current;
    if (!dlg) return;
    if (isBlocklistDrawerOpen) {
      if (!dlg.open && typeof dlg.showModal === 'function') {
        dlg.showModal();
      }
      window.requestAnimationFrame(() => {
        customWordInputRef.current?.focus();
      });
    } else if (dlg.open) {
      dlg.close();
    }
  }, [isBlocklistDrawerOpen]);

  // Native <dialog> sync for Library Track Picker Modal
  useEffect(() => {
    const dlg = libraryPickerDialogRef.current;
    if (!dlg) return;
    if (isLibraryPickerOpen) {
      if (!dlg.open && typeof dlg.showModal === 'function') {
        dlg.showModal();
      }
      window.requestAnimationFrame(() => {
        libraryPickerSearchRef.current?.focus();
      });
    } else if (dlg.open) {
      dlg.close();
    }
  }, [isLibraryPickerOpen]);

  const enqueueToVetter = async (payload: {
    filepaths?: string[];
    track_ids?: number[];
    dropped_files?: Array<{ filename: string; file_size?: number }>;
  }) => {
    setIsMutating(true);
    try {
      const res = await callBridge<VetterEnqueueResponse>('vetter_enqueue', payload);
      if (res && res.state) {
        applyVetterState(res.state);
      }
      if (res && res.ignored_streaming_count > 0) {
        setStreamingNotice({
          count: res.ignored_streaming_count,
          names: res.ignored_streaming_names || [],
          message:
            res.notice ||
            `${res.ignored_streaming_count} TIDAL / streaming track(s) skipped because local audio files on disk are required for speech scanning and ID3 tagging.`,
        });
      }
      if (res?.ok) {
        if (res.added_count > 0) {
          onToast?.(
            `Queued ${res.added_count} local track${res.added_count === 1 ? '' : 's'} for Audio Vetter`
          );
        } else if (res.already_queued_count > 0 && res.ignored_streaming_count === 0) {
          onToast?.('Selected track(s) are already in the Audio Vetter queue');
        } else if (res.ignored_streaming_count === 0) {
          onToast?.('No compatible local audio files found to enqueue');
        }
      }
    } catch (err) {
      onToast?.(`Failed to enqueue tracks: ${String(err)}`);
    } finally {
      setIsMutating(false);
    }
  };

  const handleUpdateSettings = async (
    partial: Partial<VetterStateResponse['settings']>
  ) => {
    try {
      const res = await callBridge<VetterUpdateSettingsResponse>('vetter_update_settings', partial);
      if (res && res.state) {
        applyVetterState(res.state);
      }
    } catch (err) {
      onToast?.(`Failed to update Audio Vetter settings: ${String(err)}`);
    }
  };

  const commitThresholdValue = (value: number) => {
    const clamped = Math.min(99, Math.max(50, Math.round(value)));
    if (thresholdCommitTimerRef.current !== null) {
      window.clearTimeout(thresholdCommitTimerRef.current);
      thresholdCommitTimerRef.current = null;
    }
    void handleUpdateSettings({ clarity_threshold: clamped });
  };

  const handleSliderChange = (value: number) => {
    const clamped = Math.min(99, Math.max(50, Math.round(value)));
    setLocalThreshold(clamped);
    if (thresholdCommitTimerRef.current !== null) {
      window.clearTimeout(thresholdCommitTimerRef.current);
    }
    thresholdCommitTimerRef.current = window.setTimeout(() => {
      thresholdCommitTimerRef.current = null;
      void handleUpdateSettings({ clarity_threshold: clamped });
    }, 180);
  };

  const handleStartBatch = async () => {
    setIsMutating(true);
    try {
      const settingsPayload = vetterState?.settings
        ? { ...vetterState.settings, clarity_threshold: localThreshold }
        : { clarity_threshold: localThreshold };
      const res = await callBridge<VetterBatchControlResponse>('vetter_start', settingsPayload);
      if (res && res.state) {
        applyVetterState(res.state);
      }
    } catch (err) {
      onToast?.(`Failed to start Audio Vetter batch: ${String(err)}`);
    } finally {
      setIsMutating(false);
    }
  };

  const handlePauseBatch = async () => {
    setIsMutating(true);
    try {
      const res = await callBridge<VetterBatchControlResponse>('vetter_pause');
      if (res && res.state) {
        applyVetterState(res.state);
      }
    } catch (err) {
      onToast?.(`Failed to pause batch: ${String(err)}`);
    } finally {
      setIsMutating(false);
    }
  };

  const handleResumeBatch = async () => {
    setIsMutating(true);
    try {
      const res = await callBridge<VetterBatchControlResponse>('vetter_resume');
      if (res && res.state) {
        applyVetterState(res.state);
      }
    } catch (err) {
      onToast?.(`Failed to resume batch: ${String(err)}`);
    } finally {
      setIsMutating(false);
    }
  };

  const handlePickLocalFiles = async () => {
    try {
      const res = await callBridge<VetterPickFilesResponse>('vetter_pick_files');
      if (res && res.ok && Array.isArray(res.filepaths) && res.filepaths.length > 0) {
        await enqueueToVetter({ filepaths: res.filepaths });
        return;
      }
      if (res && res.ok) return;
    } catch {
      // Fallback to native HTML file picker in non-Tauri browser dev mode
    }
    fileFallbackInputRef.current?.click();
  };

  const handlePickFolder = async () => {
    try {
      const res = await callBridge<VetterPickFolderResponse>('vetter_pick_folder');
      if (res && res.ok && res.path) {
        await enqueueToVetter({ filepaths: [res.path] });
      }
    } catch (err) {
      onToast?.(`Folder picker unavailable: ${String(err)}`);
    }
  };

  const handleFilesSelectedOrDropped = async (
    files: File[],
    uriListText = '',
    plainText = ''
  ) => {
    const filepaths: string[] = [];
    const droppedFiles: Array<{ filename: string; file_size?: number }> = [];

    // 1. Parse text/uri-list and text/plain for file:// URLs, streaming URIs, or plain local paths
    const rawLines = [uriListText, plainText]
      .join('\n')
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0 && !line.startsWith('#'));

    for (const line of rawLines) {
      if (line.toLowerCase().startsWith('file://')) {
        filepaths.push(decodeFileUri(line));
      } else if (
        isStreamingUri(line) ||
        line.includes('://') ||
        line.startsWith('/') ||
        line.startsWith('~/')
      ) {
        filepaths.push(line);
      }
    }

    // 2. Inspect dropped/selected File objects
    for (const f of files) {
      const nativePath = (f as unknown as { path?: string }).path;
      if (nativePath) {
        filepaths.push(nativePath);
      } else if (f.name) {
        droppedFiles.push({ filename: f.name, file_size: f.size });
      }
    }

    if (filepaths.length === 0 && droppedFiles.length === 0) return;

    await enqueueToVetter({
      filepaths: filepaths.length > 0 ? Array.from(new Set(filepaths)) : undefined,
      dropped_files: droppedFiles.length > 0 ? droppedFiles : undefined,
    });
  };

  const handleOverrideTag = async (queueId: number, targetTag: '[Clean]' | '[Clean-P]') => {
    setOverridingId(queueId);
    try {
      const res = await callBridge<VetterOverrideTagResponse>('vetter_override_tag', {
        queue_id: queueId,
        target_tag: targetTag,
      });
      if (res && res.state) {
        applyVetterState(res.state);
      }
      if (res?.ok) {
        await onRefreshLibrary();
        onToast?.(`Overrode track tag to ${targetTag} and synced ID3 + Serato`);
      } else if (res?.error) {
        onToast?.(res.error);
      }
    } catch (err) {
      onToast?.(`Failed to override tag: ${String(err)}`);
    } finally {
      setOverridingId(null);
    }
  };

  const handleRemoveQueueItems = async (params: {
    queue_ids?: number[];
    scope?: 'completed' | 'all' | 'requeue_review' | 'retry_errors';
  }) => {
    setIsMutating(true);
    try {
      const res = await callBridge<VetterBatchControlResponse>('vetter_remove_items', params);
      if (res && res.state) {
        applyVetterState(res.state);
      }
    } catch (err) {
      onToast?.(`Queue action failed: ${String(err)}`);
    } finally {
      setIsMutating(false);
    }
  };

  // Blocklist derived sets and real-time duplicate guard
  const systemCoreWords = vetterState?.blocklist.system_core || [];
  const systemCoreCategories = vetterState?.blocklist.system_core_categories || [];
  const systemCoreCount = vetterState?.blocklist.system_core_count ?? 143;
  const customWords = vetterState?.blocklist.custom_words || [];

  const systemCoreSet = useMemo(() => {
    const s = new Set<string>();
    for (const w of systemCoreWords) s.add(w.toLowerCase());
    for (const cat of systemCoreCategories) {
      for (const w of cat.words) s.add(w.toLowerCase());
    }
    return s;
  }, [systemCoreWords, systemCoreCategories]);

  const normalizedCustomInput = newCustomWord.trim().toLowerCase();
  const isDuplicateInSystemCore =
    normalizedCustomInput.length > 0 && systemCoreSet.has(normalizedCustomInput);
  const isDuplicateInCustom =
    normalizedCustomInput.length > 0 &&
    customWords.some((cw) => cw.word.toLowerCase() === normalizedCustomInput);

  const inlineDuplicateGuardMessage = isDuplicateInSystemCore
    ? 'Already covered by System Core Blocklist'
    : isDuplicateInCustom
    ? 'Already in your Custom Flagged Words list'
    : customWordServerError;

  const filteredCoreCategories = useMemo(() => {
    const q = coreBlocklistSearch.trim().toLowerCase();
    if (!q) return systemCoreCategories;
    return systemCoreCategories
      .map((cat) => ({
        ...cat,
        words: cat.words.filter(
          (w) => w.toLowerCase().includes(q) || cat.label.toLowerCase().includes(q)
        ),
      }))
      .filter((cat) => cat.words.length > 0);
  }, [systemCoreCategories, coreBlocklistSearch]);

  const handleAddCustomWord = async (e: React.FormEvent) => {
    e.preventDefault();
    const word = newCustomWord.trim();
    if (!word) return;
    if (isDuplicateInSystemCore) {
      setCustomWordServerError('Already covered by System Core Blocklist');
      return;
    }
    if (isDuplicateInCustom) {
      setCustomWordServerError('Already in your Custom Flagged Words list');
      return;
    }
    setCustomWordServerError(null);
    try {
      const res = await callBridge<VetterCustomWordMutationResponse>('vetter_add_custom_word', {
        word,
      });
      if (res?.ok) {
        setNewCustomWord('');
        if (res.state) applyVetterState(res.state);
      } else {
        setCustomWordServerError(res?.error || 'Could not add custom flagged word');
      }
    } catch (err) {
      setCustomWordServerError(`Error adding word: ${String(err)}`);
    }
  };

  const handleRemoveCustomWord = async (id: number) => {
    try {
      const res = await callBridge<VetterCustomWordMutationResponse>('vetter_remove_custom_word', {
        id,
      });
      if (res?.state) applyVetterState(res.state);
    } catch (err) {
      onToast?.(`Failed to remove custom word: ${String(err)}`);
    }
  };

  // Queue data & counts
  const queue = vetterState?.queue || [];
  const runner = vetterState?.runner;
  const settings = vetterState?.settings;
  const capabilities = vetterState?.capabilities;
  const tagCounts = runner?.tag_counts || DEFAULT_TAG_COUNTS;

  const filterCounts = useMemo(() => {
    let pending = 0;
    let dirty = 0;
    let cleanP = 0;
    let clean = 0;
    let unverified = 0;
    let errors = 0;
    for (const item of queue) {
      if (item.status === 'pending' || item.status === 'processing') pending++;
      if (item.status === 'error') errors++;
      if (item.result_tag === '[Dirty]') dirty++;
      else if (item.result_tag === '[Clean-P]') cleanP++;
      else if (item.result_tag === '[Clean]') clean++;
      else if (item.result_tag === '[Unverified]') unverified++;
    }
    return {
      all: queue.length,
      pending,
      dirty,
      clean_p: cleanP,
      clean,
      unverified,
      errors,
    };
  }, [queue]);

  const filteredQueue = useMemo(() => {
    const q = queueSearch.trim().toLowerCase();
    return queue.filter((item) => {
      if (activeFilter === 'pending' && item.status !== 'pending' && item.status !== 'processing') {
        return false;
      }
      if (activeFilter === 'dirty' && item.result_tag !== '[Dirty]') return false;
      if (activeFilter === 'clean_p' && item.result_tag !== '[Clean-P]') return false;
      if (activeFilter === 'clean' && item.result_tag !== '[Clean]') return false;
      if (activeFilter === 'unverified' && item.result_tag !== '[Unverified]') return false;
      if (activeFilter === 'errors' && item.status !== 'error') return false;

      if (!q) return true;
      const haystack = [
        item.original_title,
        item.new_title || '',
        item.artist,
        item.filename,
        item.result_tag || '',
        ...item.matched_words.map((m) => m.word),
      ]
        .join(' ')
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [queue, activeFilter, queueSearch]);

  // Library Track Picker filtering
  const queuedTrackIds = useMemo(() => {
    const s = new Set<number>();
    for (const item of queue) {
      if (item.track_id !== null && item.track_id !== undefined) {
        s.add(item.track_id);
      }
    }
    return s;
  }, [queue]);

  const filteredLibraryTracks = useMemo(() => {
    const q = libraryPickerSearch.trim().toLowerCase();
    return libraryTracks.filter((tr) => {
      if (localOnlyFilter && tr.source_type !== 'local') return false;
      if (!q) return true;
      return (
        tr.title.toLowerCase().includes(q) ||
        tr.artist.toLowerCase().includes(q) ||
        (tr.genre || '').toLowerCase().includes(q) ||
        (tr.filepath || '').toLowerCase().includes(q)
      );
    });
  }, [libraryTracks, libraryPickerSearch, localOnlyFilter]);

  const handleSelectAllLocalUnvetted = () => {
    const next = new Set<number>(selectedLibraryTrackIds);
    for (const tr of libraryTracks) {
      if (tr.source_type !== 'local') continue;
      if (!getTrailingSafetyTag(tr.title)) {
        next.add(tr.id);
      }
    }
    setSelectedLibraryTrackIds(next);
  };

  const handleSelectAllReviewTracks = () => {
    const next = new Set<number>(selectedLibraryTrackIds);
    for (const tr of libraryTracks) {
      if (tr.source_type !== 'local') continue;
      const tag = getTrailingSafetyTag(tr.title);
      if (tag === '[Clean-P]' || tag === '[Unverified]') {
        next.add(tr.id);
      }
    }
    setSelectedLibraryTrackIds(next);
  };

  const handleConfirmLibrarySelection = async () => {
    const ids = Array.from(selectedLibraryTrackIds);
    if (ids.length === 0) return;
    setIsLibraryPickerOpen(false);
    setSelectedLibraryTrackIds(new Set());
    await enqueueToVetter({ track_ids: ids });
  };

  const remainingCount = (runner?.pending_count ?? 0) + (runner?.processing_count ?? 0);
  const completedCount = runner?.completed_count ?? 0;
  const totalCount = runner?.total_count ?? queue.length;
  const progressPct = Math.min(100, Math.max(0, runner?.progress_pct ?? 0));
  const processingMode: VetterProcessingMode = settings?.processing_mode ?? 'fast';
  const preventSleep = settings?.prevent_sleep ?? true;
  const rescanVetted = settings?.rescan_already_vetted ?? false;
  const customListEnabled = settings?.custom_list_enabled ?? true;
  const autoEscalateDeep = settings?.auto_escalate_deep ?? true;

  return (
    <div className="flex-1 w-full tidal-hero-wash">
      <div className="max-w-[1440px] w-full mx-auto px-8 pt-8 pb-10 flex flex-col gap-6">
        {/* Header */}
        <header className="flex flex-col gap-2.5">
          <div className="flex items-center gap-2.5">
            <span className="text-[10px] font-semibold uppercase leading-[1.2] tracking-[1.5px] text-white/45">
              SPEECH SAFETY &amp; EXPLICIT TAGGING
            </span>
            {runnerStatus === 'running' && (
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-[#3FE0F0]/15 border border-[#3FE0F0]/35 text-[10px] font-mono-tech font-semibold text-[#3FE0F0]">
                <span className="w-1.5 h-1.5 rounded-full bg-[#3FE0F0] animate-pulse" />
                <span>BATCH RUNNING</span>
              </span>
            )}
          </div>
          <h1 className="text-[40px] font-bold leading-[1.2] tracking-[-1px] text-white">
            Audio Vetter
          </h1>
          <p className="text-[13px] leading-[1.35] text-white/55">
            Scan local DJ tracks for explicit lyrics, score vocal transcription clarity, and write [Clean], [Clean-P], [Dirty] or [Unverified] into ID3 &amp; Serato titles.
          </p>
        </header>

        {/* Left-Aligned Actions Row */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void fetchVetterState()}
            disabled={isLoadingState}
            className="h-8 px-3 rounded-[4px] border border-white/[0.12] hover:bg-white/[0.06] text-[12px] font-medium text-white inline-flex items-center gap-1.5 transition-colors disabled:opacity-45"
          >
            {isLoadingState && (
              <RefreshCw className="w-3 h-3 animate-spin" aria-hidden="true" />
            )}
            <span>Refresh</span>
          </button>

          <button
            type="button"
            onClick={() => setIsBlocklistDrawerOpen(true)}
            className="h-8 px-3 rounded-[4px] border border-white/[0.12] hover:bg-white/[0.06] text-[12px] font-medium text-white inline-flex items-center gap-2 transition-colors"
          >
            <span>Blocklist / Flagged Words</span>
            <span className="px-1.5 py-0.5 rounded-[3px] bg-[#3FE0F0]/10 font-mono-tech text-[10px] font-medium uppercase text-[#3FE0F0]">
              {systemCoreCount} CORE + {customWords.length} CUSTOM
            </span>
          </button>
        </div>

        {/* Load error notice */}
        {loadError && (
          <div
            role="alert"
            className="rounded-[4px] bg-[#F0506E]/10 border border-[#F0506E]/35 px-4 py-3 flex items-center justify-between gap-3 text-xs text-[#F0506E]"
          >
            <div className="flex items-center gap-2 min-w-0">
              <AlertTriangle className="w-4 h-4 text-[#F0506E] shrink-0" aria-hidden="true" />
              <span className="truncate text-white/90">{loadError}</span>
            </div>
            <button
              type="button"
              onClick={() => void fetchVetterState()}
              className="h-7 px-3 rounded-[4px] border border-white/[0.14] hover:bg-white/[0.06] text-[12px] font-medium text-white shrink-0 transition-colors"
            >
              Retry
            </button>
          </div>
        )}

        {/* Dismissible Streaming Track Rejection Banner */}
        {streamingNotice && streamingNotice.count > 0 && (
          <div
            role="status"
            aria-live="polite"
            className="rounded-[4px] bg-[#F5B841]/10 border border-[#F5B841]/35 px-4 py-3.5 flex items-start justify-between gap-4 text-xs text-white/90"
          >
            <div className="flex items-start gap-3 min-w-0">
              <AlertTriangle
                className="w-4 h-4 text-[#F5B841] shrink-0 mt-0.5"
                aria-hidden="true"
              />
              <div className="space-y-1 min-w-0">
                <div className="font-semibold text-[#F5B841]">
                  {streamingNotice.count} TIDAL / Streaming Track
                  {streamingNotice.count === 1 ? '' : 's'} Filtered Out — Local Audio Files Required
                </div>
                <p className="text-white/75 leading-relaxed">
                  {streamingNotice.message}
                </p>
                {streamingNotice.names.length > 0 && (
                  <div className="font-mono-tech text-[11px] text-[#F5B841]/90 truncate">
                    Skipped: {streamingNotice.names.slice(0, 5).join(', ')}
                    {streamingNotice.names.length > 5
                      ? ` (+${streamingNotice.names.length - 5} more)`
                      : ''}
                  </div>
                )}
              </div>
            </div>
            <button
              type="button"
              aria-label="Dismiss streaming track notice"
              onClick={() => setStreamingNotice(null)}
              className="p-1 rounded-[4px] text-[#F5B841]/80 hover:text-white hover:bg-white/[0.08] shrink-0 transition-colors"
            >
              <X className="w-4 h-4" aria-hidden="true" />
            </button>
          </div>
        )}

        {/* Equal-Height Top Two-Column Grid: Overnight Batch Controls & Live Telemetry */}
        <section className="grid grid-cols-1 lg:grid-cols-[3fr_2fr] gap-4 items-stretch">
          {/* Left Card — Overnight Batch Controls */}
          <div className="rounded-[4px] bg-[#0E0F11] cf-ring-faint p-6 flex flex-col gap-5">
            <div className="flex flex-col gap-1">
              <h2 className="text-[16px] font-semibold leading-[1.19] text-white">
                Overnight Batch Controls
              </h2>
              <p className="text-[12px] leading-[1.25] text-white/50">
                Vocal processing mode, clarity threshold and macOS sleep protection.
              </p>
            </div>

            {/* Processing Mode Section */}
            <div className="flex flex-col gap-3">
              <span className="text-[10px] font-semibold uppercase leading-[1.2] tracking-[1.5px] text-white/40">
                PROCESSING MODE
              </span>
              <div
                role="group"
                aria-label="Processing Mode"
                className="grid grid-cols-1 sm:grid-cols-2 gap-px bg-white/[0.07]"
              >
                <button
                  type="button"
                  aria-pressed={processingMode === 'fast'}
                  onClick={() => void handleUpdateSettings({ processing_mode: 'fast' })}
                  className={`p-3.5 text-left flex flex-col gap-2 transition-colors ${
                    processingMode === 'fast'
                      ? 'bg-[#141518] border-b-2 border-[#3FE0F0]'
                      : 'bg-[#0E0F11] hover:bg-[#121316] border-b-2 border-transparent'
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <Zap
                      className={`w-3.5 h-3.5 shrink-0 ${
                        processingMode === 'fast' ? 'text-[#3FE0F0]' : 'text-white/55'
                      }`}
                      aria-hidden="true"
                    />
                    <span
                      className={`text-[13px] font-semibold leading-[1.23] ${
                        processingMode === 'fast' ? 'text-white' : 'text-white/75'
                      }`}
                    >
                      Fast Mode (Default)
                    </span>
                  </div>
                  <div
                    className={`font-mono-tech text-[9px] font-medium uppercase leading-[1.33] tracking-[1px] ${
                      processingMode === 'fast' ? 'text-[#3FE0F0]' : 'text-white/40'
                    }`}
                  >
                    <span>WHISPER INT8</span>
                    {capabilities?.whisper_model_cached === true && (
                      <span> · CACHED LOCALLY</span>
                    )}
                    {capabilities?.whisper_model_cached === false && (
                      <span className="text-[#F5B841]"> · 1ST RUN ~145 MB</span>
                    )}
                  </div>
                  <p
                    className={`text-[12px] leading-[1.25] ${
                      processingMode === 'fast' ? 'text-white/55' : 'text-white/50'
                    }`}
                  >
                    Direct VAD speech transcription, for full overnight crates.
                  </p>
                </button>

                <button
                  type="button"
                  aria-pressed={processingMode === 'deep'}
                  onClick={() => void handleUpdateSettings({ processing_mode: 'deep' })}
                  className={`p-3.5 text-left flex flex-col gap-2 transition-colors ${
                    processingMode === 'deep'
                      ? 'bg-[#141518] border-b-2 border-[#3FE0F0]'
                      : 'bg-[#0E0F11] hover:bg-[#121316] border-b-2 border-transparent'
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <Sparkles
                      className={`w-3.5 h-3.5 shrink-0 ${
                        processingMode === 'deep' ? 'text-[#3FE0F0]' : 'text-white/55'
                      }`}
                      aria-hidden="true"
                    />
                    <span
                      className={`text-[13px] font-semibold leading-[1.23] ${
                        processingMode === 'deep' ? 'text-white' : 'text-white/75'
                      }`}
                    >
                      Deep Vocal-Isolation
                    </span>
                  </div>
                  <div
                    className={`font-mono-tech text-[9px] font-medium uppercase leading-[1.33] tracking-[1px] ${
                      processingMode === 'deep' ? 'text-[#3FE0F0]' : 'text-white/40'
                    }`}
                  >
                    {capabilities?.demucs_available ? (
                      <>
                        <span>DEMUCS AI</span>
                        {capabilities.demucs_model_cached === true && (
                          <span> · CACHED LOCALLY</span>
                        )}
                        {capabilities.demucs_model_cached === false && (
                          <span className="text-[#F5B841]"> · 1ST RUN ~80 MB</span>
                        )}
                      </>
                    ) : (
                      <span className="text-[#F5B841]">DSP ISOLATION</span>
                    )}
                  </div>
                  <p
                    className={`text-[12px] leading-[1.25] ${
                      processingMode === 'deep' ? 'text-white/55' : 'text-white/50'
                    }`}
                  >
                    Strips beats/bass before the speech scan, for club mixes &amp; mashups.
                  </p>
                </button>
              </div>
            </div>

            {/* Clean Clarity Threshold Dark Inset Card */}
            <div className="rounded-[3px] bg-[#141518] p-3.5 flex flex-col gap-2.5">
              <div className="flex items-center justify-between gap-3">
                <label
                  htmlFor="vetter-clarity-slider"
                  className="text-[13px] font-semibold leading-[1.23] text-white"
                >
                  Clean Clarity Threshold
                </label>
                <span className="font-mono-tech text-[14px] font-medium leading-[1.29] text-[#3FE0F0]">
                  {localThreshold}%
                </span>
              </div>
              <input
                id="vetter-clarity-slider"
                type="range"
                min={50}
                max={99}
                step={1}
                value={localThreshold}
                aria-valuetext={`${localThreshold}%`}
                onPointerDown={() => {
                  isDraggingSliderRef.current = true;
                }}
                onPointerUp={(e) => {
                  isDraggingSliderRef.current = false;
                  commitThresholdValue(Number(e.currentTarget.value));
                }}
                onKeyUp={(e) => {
                  commitThresholdValue(Number(e.currentTarget.value));
                }}
                onBlur={(e) => {
                  isDraggingSliderRef.current = false;
                  commitThresholdValue(Number(e.currentTarget.value));
                }}
                onChange={(e) => handleSliderChange(Number(e.target.value))}
                className="cf-clarity-slider w-full"
                style={
                  {
                    '--attr-min': 50,
                    '--attr-max': 99,
                    '--control-value': localThreshold,
                  } as React.CSSProperties
                }
              />
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono-tech text-[9px] font-medium uppercase tracking-[1px] text-white/40">
                  50% PERMISSIVE
                </span>
                <span className="font-mono-tech text-[10px] text-white/60">
                  {`≥${localThreshold}% → [Clean] · <${localThreshold}% → [Clean-P]`}
                </span>
                <span className="font-mono-tech text-[9px] font-medium uppercase tracking-[1px] text-white/40">
                  99% STRICT
                </span>
              </div>
            </div>

            {/* Three Toggle Rows */}
            <div className="flex flex-col">
              <label className="py-3.5 border-t border-white/[0.07] flex items-center justify-between gap-4 cursor-pointer">
                <div className="min-w-0 flex flex-col gap-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-[13px] font-semibold leading-[1.23] text-white">
                      Prevent Mac Sleep (caffeinate)
                    </span>
                    {runner?.caffeinate_active ? (
                      <span className="inline-flex items-center gap-1.5 font-mono-tech text-[9px] font-medium uppercase tracking-[1px] text-[#3FE0F0]">
                        <span className="w-1.5 h-1.5 rounded-full bg-[#3FE0F0] animate-pulse" />
                        ACTIVE LOCK
                      </span>
                    ) : preventSleep ? (
                      <span
                        className={`font-mono-tech text-[9px] font-medium uppercase tracking-[1px] ${
                          capabilities && !capabilities.caffeinate_available
                            ? 'text-white/40'
                            : 'text-[#3FE0F0]'
                        }`}
                      >
                        {capabilities && !capabilities.caffeinate_available
                          ? 'UNAVAILABLE'
                          : 'ARMED'}
                      </span>
                    ) : (
                      <span className="font-mono-tech text-[9px] font-medium uppercase tracking-[1px] text-white/35">
                        OFF
                      </span>
                    )}
                  </div>
                  <p className="text-[12px] leading-[1.25] text-white/50">
                    Keeps your Mac awake via /usr/bin/caffeinate during overnight scans.
                  </p>
                </div>
                <PillSwitch
                  checked={preventSleep}
                  onChange={(checked) => void handleUpdateSettings({ prevent_sleep: checked })}
                  ariaLabel="Prevent Mac Sleep (caffeinate)"
                />
              </label>

              <label className="py-3.5 border-t border-white/[0.07] flex items-center justify-between gap-4 cursor-pointer">
                <div className="min-w-0 flex flex-col gap-1">
                  <span className="text-[13px] font-semibold leading-[1.23] text-white">
                    Re-scan already vetted tracks
                  </span>
                  <p className="text-[12px] leading-[1.25] text-white/50">
                    When off, titles ending in [Clean] or [Dirty] are skipped.
                  </p>
                </div>
                <PillSwitch
                  checked={rescanVetted}
                  onChange={(checked) =>
                    void handleUpdateSettings({ rescan_already_vetted: checked })
                  }
                  ariaLabel="Re-scan already vetted tracks"
                />
              </label>

              <label className="pt-3.5 border-t border-white/[0.07] flex items-center justify-between gap-4 cursor-pointer">
                <div className="min-w-0 flex flex-col gap-1">
                  <span className="text-[13px] font-semibold leading-[1.23] text-white">
                    Auto-escalate [Unverified] to Deep Mode
                  </span>
                  <p className="text-[12px] leading-[1.25] text-white/50">
                    In Fast Mode, retries without VAD, then runs Deep Vocal-Isolation (htdemucs) on [Unverified] tracks.
                  </p>
                </div>
                <PillSwitch
                  checked={autoEscalateDeep}
                  onChange={(checked) =>
                    void handleUpdateSettings({ auto_escalate_deep: checked })
                  }
                  ariaLabel="Auto-escalate [Unverified] to Deep Mode"
                />
              </label>
            </div>
          </div>

          {/* Right Card — LIVE TELEMETRY */}
          <div className="rounded-[4px] bg-[#0E0F11] cf-ring-faint p-6 flex flex-col gap-4">
            <div className="flex items-center justify-between gap-3">
              <span className="text-[10px] font-semibold uppercase leading-[1.2] tracking-[1.5px] text-white/45">
                LIVE TELEMETRY
              </span>
              <span className="font-mono-tech text-[12px] font-medium text-[#3FE0F0]">
                {Math.round(progressPct)}%
              </span>
            </div>

            <progress
              value={Math.round(progressPct)}
              max={100}
              aria-label="Audio Vetter batch progress"
              className="cf-vetter-progress"
            />

            <div className="flex items-center justify-between gap-2 font-mono-tech text-[10px] uppercase text-white/55">
              <span>COMPLETED {completedCount}</span>
              <span>REMAINING {remainingCount}</span>
              {(runner?.error_count ?? 0) > 0 && (
                <span className="text-[#F0506E]">ERRORS {runner?.error_count}</span>
              )}
              <span>TOTAL {totalCount}</span>
            </div>

            <div className="grid grid-cols-3 gap-px bg-white/[0.07]">
              <div className="bg-[#0E0F11] p-3 flex flex-col gap-1">
                <span className="text-[10px] font-semibold uppercase tracking-[1.2px] text-white/40">
                  ELAPSED
                </span>
                <span className="font-mono-tech text-[18px] font-medium leading-[1.33] text-white">
                  {formatDuration(liveElapsedSeconds)}
                </span>
              </div>
              <div className="bg-[#0E0F11] p-3 flex flex-col gap-1">
                <span className="text-[10px] font-semibold uppercase tracking-[1.2px] text-white/40">
                  ETA
                </span>
                <span className="font-mono-tech text-[18px] font-medium leading-[1.33] text-white">
                  {runnerStatus === 'running' || runnerStatus === 'paused'
                    ? formatDuration(runner?.eta_seconds)
                    : '—'}
                </span>
              </div>
              <div className="bg-[#0E0F11] p-3 flex flex-col gap-1">
                <span className="text-[10px] font-semibold uppercase tracking-[1.2px] text-white/40">
                  AVG / TRACK
                </span>
                <span className="font-mono-tech text-[18px] font-medium leading-[1.33] text-white">
                  {runner?.avg_track_seconds != null
                    ? `${runner.avg_track_seconds.toFixed(1)}s`
                    : '—'}
                </span>
              </div>
            </div>

            <div className="rounded-[3px] bg-[#141518] p-3.5 flex flex-col gap-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[10px] font-semibold uppercase tracking-[1.2px] text-white/40">
                  ACTIVE TRACK &amp; STAGE
                </span>
                <span
                  className={`font-mono-tech text-[10px] font-medium uppercase ${
                    runnerStatus === 'running' ? 'text-[#3FE0F0]' : 'text-white/50'
                  }`}
                >
                  {runnerStatus.toUpperCase()}
                </span>
              </div>
              {runner?.current_filename ? (
                <div className="flex flex-col gap-1 min-w-0">
                  <div className="text-[12px] font-medium text-white truncate flex items-center gap-2">
                    {runnerStatus === 'running' && (
                      <RefreshCw
                        className="w-3.5 h-3.5 text-[#3FE0F0] animate-spin shrink-0"
                        aria-hidden="true"
                      />
                    )}
                    <span className="truncate">{runner.current_filename}</span>
                  </div>
                  <div className="text-[11px] font-mono-tech text-[#3FE0F0] truncate">
                    {formatStageLabel(runner.current_stage)}
                  </div>
                </div>
              ) : (
                <div className="text-[12px] text-white/60">
                  {runnerStatus === 'paused'
                    ? `Paused with ${remainingCount} track(s) remaining.`
                    : totalCount > 0 && remainingCount === 0
                    ? 'All queued tracks have been processed.'
                    : 'Waiting for tracks to be queued.'}
                </div>
              )}
            </div>

            <div className="flex-1" />

            <div className="pt-3.5 border-t border-white/[0.07] flex flex-col gap-2.5">
              <span className="text-[10px] font-semibold uppercase tracking-[1.5px] text-white/45">
                SAFETY TAG BREAKDOWN
              </span>
              <div className="flex flex-wrap gap-1.5">
                <span
                  className={`px-2 py-1 rounded-[3px] font-mono-tech text-[11px] leading-[1.36] text-[#3FE0F0] border ${
                    (tagCounts['[Clean]'] ?? 0) > 0
                      ? 'bg-[#3FE0F0]/10 border-[#3FE0F0]/50'
                      : 'border-[#3FE0F0]/40'
                  }`}
                >
                  [Clean] {tagCounts['[Clean]'] ?? 0}
                </span>
                <span
                  className={`px-2 py-1 rounded-[3px] font-mono-tech text-[11px] leading-[1.36] text-[#F5B841] border ${
                    (tagCounts['[Clean-P]'] ?? 0) > 0
                      ? 'bg-[#F5B841]/10 border-[#F5B841]/50'
                      : 'border-[#F5B841]/40'
                  }`}
                >
                  [Clean-P] {tagCounts['[Clean-P]'] ?? 0}
                </span>
                <span
                  className={`px-2 py-1 rounded-[3px] font-mono-tech text-[11px] leading-[1.36] text-[#F0506E] border ${
                    (tagCounts['[Dirty]'] ?? 0) > 0
                      ? 'bg-[#F0506E]/10 border-[#F0506E]/50'
                      : 'border-[#F0506E]/40'
                  }`}
                >
                  [Dirty] {tagCounts['[Dirty]'] ?? 0}
                </span>
                <span
                  className={`px-2 py-1 rounded-[3px] font-mono-tech text-[11px] leading-[1.36] text-white/60 border ${
                    (tagCounts['[Unverified]'] ?? 0) > 0
                      ? 'bg-white/[0.06] border-white/[0.22]'
                      : 'border-white/[0.14]'
                  }`}
                >
                  [Unverified] {tagCounts['[Unverified]'] ?? 0}
                </span>
              </div>
            </div>
          </div>
        </section>

        {/* Dashed Dropzone Card */}
        <section
          onDragOver={(e) => {
            e.preventDefault();
            setIsDragging(true);
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node)) {
              setIsDragging(false);
            }
          }}
          onDrop={(e) => {
            e.preventDefault();
            setIsDragging(false);
            const files = Array.from(e.dataTransfer?.files || []);
            const uriList = e.dataTransfer?.getData('text/uri-list') || '';
            const plain = e.dataTransfer?.getData('text/plain') || '';
            void handleFilesSelectedOrDropped(files, uriList, plain);
          }}
          className={`rounded-[4px] border border-dashed p-7 flex flex-col items-center text-center gap-3 transition-colors ${
            isDragging
              ? 'border-[#3FE0F0] bg-[#3FE0F0]/[0.06]'
              : 'border-white/[0.14] bg-transparent'
          }`}
        >
          <UploadCloud
            className="w-[26px] h-[26px] text-[#3FE0F0]"
            strokeWidth={1.6}
            aria-hidden="true"
          />
          <div className="text-[16px] font-semibold leading-[1.19] text-white">
            Drop local audio files or folders here to vet
          </div>
          <p className="text-[12px] leading-[1.25] text-white/50">
            MP3, AIFF, WAV, FLAC, M4A, AAC, OGG and OPUS. Streaming URLs (TIDAL, Beatport) are filtered out with a notice.
          </p>

          <div className="flex flex-wrap items-center justify-center gap-2">
            <button
              type="button"
              onClick={() => void handlePickLocalFiles()}
              disabled={isMutating}
              className="h-8 px-3 rounded-[4px] bg-[#0E0F11] border border-white/[0.12] hover:bg-white/[0.06] text-[12px] font-medium text-white inline-flex items-center gap-1.5 transition-colors disabled:opacity-45"
            >
              <Plus className="w-3.5 h-3.5 text-white/70" aria-hidden="true" />
              <span>Add Local Files…</span>
            </button>

            <button
              type="button"
              onClick={() => void handlePickFolder()}
              disabled={isMutating}
              className="h-8 px-3 rounded-[4px] border border-white/[0.12] hover:bg-white/[0.06] text-[12px] font-medium text-white inline-flex items-center gap-1.5 transition-colors disabled:opacity-45"
            >
              <FolderOpen className="w-3.5 h-3.5 text-white/70" aria-hidden="true" />
              <span>Add Folder…</span>
            </button>

            <button
              type="button"
              onClick={() => setIsLibraryPickerOpen(true)}
              disabled={isMutating}
              className="h-8 px-3 rounded-[4px] border border-white/[0.12] hover:bg-white/[0.06] text-[12px] font-medium text-white inline-flex items-center gap-1.5 transition-colors disabled:opacity-45"
            >
              <Library className="w-3.5 h-3.5 text-white/70" aria-hidden="true" />
              <span>Pick from Library</span>
            </button>

            <input
              ref={fileFallbackInputRef}
              type="file"
              multiple
              accept=".mp3,.aif,.aiff,.wav,.flac,.m4a,.aac,.ogg,.opus,audio/*"
              className="hidden"
              onChange={(e) => {
                const files = Array.from(e.target.files || []);
                void handleFilesSelectedOrDropped(files);
                e.target.value = '';
              }}
            />
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              const trimmed = pathInput.trim();
              if (!trimmed) return;
              setPathInput('');
              void enqueueToVetter({ filepaths: [trimmed] });
            }}
            className="w-full max-w-[560px] flex items-center gap-1.5"
          >
            <input
              type="text"
              value={pathInput}
              onChange={(e) => setPathInput(e.target.value)}
              placeholder="~/Music/Crate/Track.mp3"
              aria-label="Local macOS file or folder path"
              className="cf-field flex-1 h-8 px-3 rounded-[3px] text-[11px] font-mono-tech"
            />
            <button
              type="submit"
              disabled={!pathInput.trim() || isMutating}
              className="h-8 px-3 rounded-[3px] border border-white/[0.14] hover:bg-white/[0.06] text-[12px] font-medium text-white shrink-0 transition-colors disabled:opacity-45"
            >
              Queue Path
            </button>
          </form>
        </section>

        {/* Primary Ingestion & Batch Execution Strip */}
        <section
          aria-label="Batch execution controls"
          className="rounded-[4px] bg-[#0E0F11] cf-ring-faint px-5 py-3.5 flex flex-wrap items-center justify-between gap-4"
        >
          <div className="flex flex-wrap items-center gap-3 min-w-0">
            {runnerStatus === 'running' ? (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[#3FE0F0]/15 border border-[#3FE0F0]/35 text-[10px] font-mono-tech font-semibold uppercase tracking-[1px] text-[#3FE0F0]">
                <span className="w-1.5 h-1.5 rounded-full bg-[#3FE0F0] animate-pulse" aria-hidden="true" />
                <span>BATCH RUNNING</span>
              </span>
            ) : runnerStatus === 'paused' ? (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[#F5B841]/15 border border-[#F5B841]/35 text-[10px] font-mono-tech font-semibold uppercase tracking-[1px] text-[#F5B841]">
                <span className="w-1.5 h-1.5 rounded-full bg-[#F5B841]" aria-hidden="true" />
                <span>BATCH PAUSED</span>
              </span>
            ) : remainingCount > 0 || (totalCount > 0 && rescanVetted) ? (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[#3FE0F0]/10 border border-[#3FE0F0]/30 text-[10px] font-mono-tech font-semibold uppercase tracking-[1px] text-[#3FE0F0]">
                <span className="w-1.5 h-1.5 rounded-full bg-[#3FE0F0]" aria-hidden="true" />
                <span>READY TO VET</span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/[0.06] border border-white/[0.12] text-[10px] font-mono-tech font-semibold uppercase tracking-[1px] text-white/55">
                <span className="w-1.5 h-1.5 rounded-full bg-white/35" aria-hidden="true" />
                <span>{totalCount > 0 ? 'BATCH COMPLETE' : 'QUEUE EMPTY'}</span>
              </span>
            )}
            <span className="font-mono-tech text-[11px] text-white/60">
              {remainingCount} pending · {completedCount} completed · {totalCount} total
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 ml-auto">
            {runnerStatus === 'running' ? (
              <button
                type="button"
                onClick={() => void handlePauseBatch()}
                disabled={isMutating}
                className="h-9 px-4 rounded-full bg-white text-[#050506] hover:bg-white/90 text-[12px] font-semibold inline-flex items-center gap-2 transition-colors disabled:opacity-45"
              >
                <span
                  className="w-2 h-2 rounded-full bg-[#3FE0F0] animate-pulse shrink-0"
                  aria-hidden="true"
                />
                <Pause className="w-3 h-3 fill-current" aria-hidden="true" />
                <span>Pause Batch</span>
              </button>
            ) : runnerStatus === 'paused' ? (
              <button
                type="button"
                onClick={() => void handleResumeBatch()}
                disabled={isMutating}
                className="h-9 px-4 rounded-full bg-white text-[#050506] hover:bg-white/90 text-[12px] font-semibold inline-flex items-center gap-2 transition-colors disabled:opacity-45"
              >
                <Play className="w-3 h-3 fill-current" aria-hidden="true" />
                <span>Resume Batch</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={() => void handleStartBatch()}
                disabled={
                  isMutating || totalCount === 0 || (remainingCount === 0 && !rescanVetted)
                }
                title={
                  totalCount === 0
                    ? 'Add local tracks to the queue first'
                    : remainingCount === 0 && !rescanVetted
                    ? 'No pending tracks — add tracks or re-queue for scan'
                    : 'Start Audio Vetter batch'
                }
                className="h-9 px-4 rounded-full bg-white text-[#050506] hover:bg-white/90 text-[12px] font-semibold inline-flex items-center gap-2 transition-colors disabled:opacity-45"
              >
                <Play className="w-3 h-3 fill-current" aria-hidden="true" />
                <span>Start Batch</span>
              </button>
            )}
          </div>
        </section>

        {/* Queue Section & Clean Table */}
        <section className="flex flex-col">
          {/* Underline Tabs & Compact Utility Bar */}
          <div className="pb-2.5 border-b border-white/[0.08] flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-5" role="tablist" aria-label="Queue filters">
              {(
                [
                  { id: 'all', label: 'All', count: filterCounts.all },
                  { id: 'pending', label: 'Pending', count: filterCounts.pending },
                  { id: 'dirty', label: 'Dirty', count: filterCounts.dirty },
                  { id: 'clean_p', label: 'Clean-P', count: filterCounts.clean_p },
                  { id: 'clean', label: 'Clean', count: filterCounts.clean },
                  { id: 'unverified', label: 'Unverified', count: filterCounts.unverified },
                  { id: 'errors', label: 'Errors', count: filterCounts.errors },
                ] as const
              ).map((tab) => {
                const selected = activeFilter === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    onClick={() => setActiveFilter(tab.id)}
                    className={
                      selected
                        ? 'relative pb-2.5 -mb-[11px] inline-flex items-center gap-1.5 text-[12px] font-semibold text-white border-b-2 border-[#3FE0F0] transition-colors'
                        : 'relative pb-2.5 -mb-[11px] inline-flex items-center gap-1.5 text-[12px] font-medium text-white/50 hover:text-white/80 border-b-2 border-transparent transition-colors'
                    }
                  >
                    <span>{tab.label}</span>
                    <span
                      className={`font-mono-tech text-[11px] ${
                        selected ? 'text-[#3FE0F0]' : 'text-white/50'
                      }`}
                    >
                      {tab.count}
                    </span>
                  </button>
                );
              })}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => void handleRemoveQueueItems({ scope: 'requeue_review' })}
                disabled={isMutating || (filterCounts.clean_p === 0 && filterCounts.unverified === 0)}
                className="h-7 px-2.5 rounded-[4px] border border-white/[0.12] hover:bg-white/[0.06] text-[11px] font-medium text-white inline-flex items-center gap-1.5 disabled:opacity-40 transition-colors"
                title="Move [Clean-P] and [Unverified] rows back to Pending for re-scan"
              >
                <RotateCcw className="w-3 h-3" aria-hidden="true" />
                <span>Re-scan [Clean-P]/[Unverified]</span>
              </button>

              <button
                type="button"
                onClick={() => void handleRemoveQueueItems({ scope: 'retry_errors' })}
                disabled={isMutating || filterCounts.errors === 0}
                className="h-7 px-2.5 rounded-[4px] border border-white/[0.12] hover:bg-white/[0.06] text-[11px] font-medium text-white/60 hover:text-white inline-flex items-center disabled:opacity-40 transition-colors"
              >
                <span>Retry Errors</span>
              </button>

              <button
                type="button"
                onClick={() => void handleRemoveQueueItems({ scope: 'completed' })}
                disabled={isMutating || completedCount === 0}
                className="h-7 px-2.5 rounded-[4px] border border-white/[0.12] hover:bg-white/[0.06] text-[11px] font-medium text-white inline-flex items-center disabled:opacity-40 transition-colors"
              >
                <span>Clear Completed</span>
              </button>

              <button
                type="button"
                onClick={() => void handleRemoveQueueItems({ scope: 'all' })}
                disabled={isMutating || queue.length === 0 || runnerStatus === 'running'}
                className="h-7 px-2.5 rounded-[4px] border border-[#F0506E]/40 hover:bg-[#F0506E]/10 text-[11px] font-medium text-[#F0506E] inline-flex items-center gap-1.5 disabled:opacity-40 transition-colors"
              >
                <Trash2 className="w-3 h-3" aria-hidden="true" />
                <span>Clear Queue</span>
              </button>
            </div>
          </div>

          {/* Full-Width Filter Search Bar */}
          <div className="relative mt-0">
            <Search
              className="w-3.5 h-3.5 text-white/40 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
              aria-hidden="true"
            />
            <input
              type="search"
              value={queueSearch}
              onChange={(e) => setQueueSearch(e.target.value)}
              placeholder="Filter queue…"
              aria-label="Filter audio vetter queue"
              className="w-full h-9 pl-9 pr-3 rounded-[4px] bg-[#0E0F11] cf-ring-faint text-[12px] text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/60"
            />
          </div>

          {/* Queue Table */}
          <div
            tabIndex={0}
            role="region"
            aria-label="Audio Vetter queue"
            className="table-wrapper vetter-queue-table"
          >
            {filteredQueue.length === 0 ? (
              <div className="py-16 px-6 text-center space-y-2">
                <ShieldCheck className="w-8 h-8 text-white/25 mx-auto" aria-hidden="true" />
                <div className="text-[14px] font-semibold text-white/80">
                  {queue.length === 0
                    ? 'Audio Vetter queue is empty'
                    : 'No queue items match this filter'}
                </div>
                <p className="text-[12px] text-white/45 max-w-md mx-auto">
                  {queue.length === 0
                    ? 'Drop local audio files above, pick a folder, or choose tracks from your Library to start vetting.'
                    : 'Switch filter tabs or clear your search query to view other tracks.'}
                </p>
              </div>
            ) : (
              <table className="w-full text-left text-[12px]">
                <thead>
                  <tr className="border-b border-white/[0.06] text-[10px] font-semibold uppercase tracking-[1.2px] text-white/40">
                    <th className="py-3.5 px-3">TRACK &amp; TAGGED TITLE</th>
                    <th className="py-3.5 px-3">ARTIST</th>
                    <th className="py-3.5 px-3 w-[96px]">STATUS</th>
                    <th className="py-3.5 px-3 w-[150px]">TAG · CLARITY</th>
                    <th className="py-3.5 px-3">FINDINGS</th>
                    <th className="py-3.5 px-3 w-[190px]">OVERRIDE</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredQueue.map((item: VetterQueueItem) => {
                    const isActiveItem = runner?.current_item_id === item.id;
                    const titleChanged = Boolean(
                      item.new_title && item.new_title !== item.original_title
                    );
                    const compactFindings = formatCompactFindings(item.matched_words);
                    const fullFindingsTooltip =
                      item.matched_words.length > 0
                        ? `Matched: ${item.matched_words
                            .map(
                              (m) =>
                                `"${m.word}" (${formatConfidencePct(m.confidence)}%)${
                                  m.timestamp_formatted ? ` at ${m.timestamp_formatted}` : ''
                                }`
                            )
                            .join(', ')}`
                        : undefined;

                    return (
                      <tr
                        key={item.id}
                        className={`hover:bg-white/[0.025] ${
                          isActiveItem ? 'bg-[#3FE0F0]/[0.04]' : ''
                        }`}
                      >
                        {/* TRACK & TAGGED TITLE */}
                        <td className="py-3 px-3 max-w-[320px]">
                          <div className="flex flex-col gap-1 min-w-0">
                            {titleChanged ? (
                              <>
                                <span className="text-[11px] leading-[1.18] text-white/35 line-through truncate">
                                  {item.original_title}
                                </span>
                                <span
                                  className="text-[13px] font-semibold leading-[1.23] text-white truncate"
                                  title={item.filepath}
                                >
                                  {item.new_title}
                                </span>
                              </>
                            ) : (
                              <>
                                <span className="text-[13px] font-semibold leading-[1.23] text-white truncate">
                                  {item.new_title || item.original_title || item.filename}
                                </span>
                                <span
                                  className="font-mono-tech text-[10px] text-white/35 truncate"
                                  title={item.filepath}
                                >
                                  {item.filename}
                                </span>
                              </>
                            )}
                          </div>
                        </td>

                        {/* ARTIST */}
                        <td className="py-3 px-3 text-[12px] text-white/70 truncate max-w-[180px]">
                          {item.artist || 'Unknown Artist'}
                        </td>

                        {/* STATUS */}
                        <td className="py-3 px-3 whitespace-nowrap">
                          {item.status === 'done' ? (
                            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#3FE0F0]">
                              <CheckCircle2 className="w-3 h-3 shrink-0" aria-hidden="true" />
                              <span>{item.manual_override ? 'Overridden' : 'Done'}</span>
                            </span>
                          ) : item.status === 'processing' ? (
                            <span className="inline-flex items-center gap-1.5 text-[11px] font-mono-tech text-[#3FE0F0]">
                              <span className="w-1.5 h-1.5 rounded-full bg-[#3FE0F0] animate-pulse shrink-0" />
                              <span className="truncate max-w-[130px]">
                                {isActiveItem && runner?.current_stage
                                  ? formatStageLabel(runner.current_stage)
                                  : 'Processing'}
                              </span>
                            </span>
                          ) : item.status === 'error' ? (
                            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#F0506E]">
                              <AlertTriangle className="w-3 h-3 shrink-0" aria-hidden="true" />
                              <span>Error</span>
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-white/45">
                              <Clock className="w-3 h-3 shrink-0" aria-hidden="true" />
                              <span>Pending</span>
                            </span>
                          )}
                        </td>

                        {/* TAG · CLARITY */}
                        <td className="py-3 px-3 whitespace-nowrap">
                          <div className="flex flex-col items-start gap-1">
                            <div className="flex items-center gap-1 flex-wrap">
                              {item.result_tag ? (
                                <span
                                  className={`px-1.5 py-0.5 rounded-[3px] font-mono-tech text-[10px] font-medium ${getSafetyTagBadgeClass(
                                    item.result_tag
                                  )}`}
                                >
                                  {item.result_tag}
                                </span>
                              ) : (
                                <span className="text-white/35 font-mono-tech text-[10px]">—</span>
                              )}

                              {item.status === 'done' && item.processing_mode === 'fast_no_vad' && (
                                <span
                                  title="Recovered by Tier 2 Fast Mode without VAD"
                                  className="px-1.5 py-0.5 rounded-[3px] bg-[#141518] border border-white/[0.14] font-mono-tech text-[9px] font-medium text-white/65"
                                >
                                  No-VAD
                                </span>
                              )}

                              {item.status === 'done' && item.processing_mode === 'deep_auto' && (
                                <span
                                  title="Auto-escalated to Tier 3 Deep Vocal-Isolation Mode"
                                  className="px-1.5 py-0.5 rounded-[3px] bg-[#3FE0F0]/10 border border-[#3FE0F0]/35 font-mono-tech text-[9px] font-medium text-[#3FE0F0]"
                                >
                                  Auto-Deep
                                </span>
                              )}
                            </div>

                            {item.status === 'done' && item.clarity_pct != null && (
                              <span className="font-mono-tech text-[10px] text-white/50">
                                {formatClarityPct(item.clarity_pct)} clarity
                              </span>
                            )}
                          </div>
                        </td>

                        {/* FINDINGS */}
                        <td className="py-3 px-3 max-w-[300px]">
                          {item.status === 'error' && item.error_message ? (
                            <span className="font-mono-tech text-[10px] leading-[1.5] text-[#F0506E] block">
                              {item.error_message}
                            </span>
                          ) : compactFindings ? (
                            <span
                              title={fullFindingsTooltip}
                              className="font-mono-tech text-[10px] leading-[1.5] text-white/60 block"
                            >
                              {compactFindings}
                            </span>
                          ) : item.decision_reason ? (
                            <span className="font-mono-tech text-[10px] leading-[1.5] text-white/45 block">
                              {item.decision_reason.replace(/_/g, ' ')}
                            </span>
                          ) : (
                            <span className="font-mono-tech text-[10px] leading-[1.5] text-white/30 block">
                              {item.processing_mode} mode
                            </span>
                          )}
                        </td>

                        {/* OVERRIDE */}
                        <td className="py-3 px-3 whitespace-nowrap">
                          <div className="flex items-center gap-1 whitespace-nowrap">
                            {item.status === 'done' && (
                              <>
                                <button
                                  type="button"
                                  disabled={
                                    overridingId === item.id || item.result_tag === '[Clean]'
                                  }
                                  onClick={() => void handleOverrideTag(item.id, '[Clean]')}
                                  title="Override to [Clean]"
                                  className="h-[26px] px-2 rounded-[4px] border border-white/[0.12] hover:border-[#3FE0F0]/50 hover:text-[#3FE0F0] hover:bg-white/[0.04] text-[11px] font-medium text-white disabled:opacity-35 transition-colors"
                                >
                                  → Clean
                                </button>
                                <button
                                  type="button"
                                  disabled={
                                    overridingId === item.id || item.result_tag === '[Clean-P]'
                                  }
                                  onClick={() => void handleOverrideTag(item.id, '[Clean-P]')}
                                  title="Override to [Clean-P]"
                                  className="h-[26px] px-2 rounded-[4px] border border-white/[0.12] hover:border-[#F5B841]/50 hover:text-[#F5B841] hover:bg-white/[0.04] text-[11px] font-medium text-white disabled:opacity-35 transition-colors"
                                >
                                  → Clean-P
                                </button>
                              </>
                            )}
                            <button
                              type="button"
                              aria-label={`Remove ${item.original_title || item.filename} from queue`}
                              disabled={item.status === 'processing' || isMutating}
                              onClick={() => void handleRemoveQueueItems({ queue_ids: [item.id] })}
                              className="h-[26px] w-[26px] inline-flex items-center justify-center rounded-[4px] text-white/35 hover:text-[#F0506E] hover:bg-white/[0.05] disabled:opacity-30 transition-colors"
                              title="Remove from queue"
                            >
                              <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        </section>
      </div>

      {/* Two-Tier Blocklist Drawer (<dialog className="tag-review-drawer">) */}
      <dialog
        ref={blocklistDialogRef}
        aria-labelledby="vetter-blocklist-drawer-title"
        onCancel={() => setIsBlocklistDrawerOpen(false)}
        onClose={(e) => {
          e.currentTarget.returnValue = '';
          setIsBlocklistDrawerOpen(false);
        }}
        onPointerDown={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          blocklistPointerDownOutsideRef.current =
            e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
        }}
        onPointerUp={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          const outside =
            e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
          if (blocklistPointerDownOutsideRef.current && outside) {
            setIsBlocklistDrawerOpen(false);
          }
          blocklistPointerDownOutsideRef.current = false;
        }}
        className="tag-review-drawer"
      >
        <div className="flex items-start justify-between gap-3 px-6 py-5 border-b border-white/[0.08]">
          <div className="min-w-0">
            <span className="cf-label block">Two-Tier Blocklist Engine</span>
            <h2
              id="vetter-blocklist-drawer-title"
              className="text-[18px] font-bold text-white mt-1"
            >
              Blocklist &amp; Flagged Words
            </h2>
            <p className="text-[11px] font-mono-tech text-[#3FE0F0] mt-1">
              {systemCoreCount} Core (Locked) + {customWords.length} Custom
            </p>
          </div>
          <button
            type="button"
            aria-label="Close blocklist drawer"
            onClick={() => setIsBlocklistDrawerOpen(false)}
            className="w-8 h-8 rounded-full cf-ring-strong flex items-center justify-center text-white/75 hover:text-white hover:bg-white/[0.06] shrink-0"
          >
            <X className="w-4 h-4" aria-hidden="true" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-6 space-y-7">
          {/* Tier 2: Custom Flagged Words (User-Editable) */}
          <section className="space-y-3.5">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h3 className="text-[14px] font-semibold text-white">
                  Tier 2: Custom Flagged Words
                </h3>
                <p className="text-[11px] text-white/50 mt-0.5">
                  User-editable words &amp; phrases scanned with whole-word boundaries.
                </p>
              </div>
              <label className="flex items-center gap-2 cursor-pointer shrink-0">
                <span className="text-[11px] font-mono-tech text-white/65">
                  {customListEnabled ? 'Enabled' : 'Paused'}
                </span>
                <PillSwitch
                  checked={customListEnabled}
                  onChange={(checked) =>
                    void handleUpdateSettings({ custom_list_enabled: checked })
                  }
                  ariaLabel="Enable custom flagged words list"
                />
              </label>
            </div>

            <form onSubmit={(e) => void handleAddCustomWord(e)} className="space-y-2">
              <div className="flex items-center gap-2">
                <input
                  ref={customWordInputRef}
                  autoFocus
                  type="text"
                  value={newCustomWord}
                  onChange={(e) => {
                    setNewCustomWord(e.target.value);
                    setCustomWordServerError(null);
                  }}
                  placeholder="Add word or phrase (e.g. xanax)"
                  aria-label="Add custom flagged word"
                  className="cf-field flex-1 h-9 px-3 text-[12px]"
                />
                <button
                  type="submit"
                  disabled={
                    !normalizedCustomInput || isDuplicateInSystemCore || isDuplicateInCustom
                  }
                  className="cf-btn-primary !h-9 !px-4 shrink-0"
                >
                  <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>Add</span>
                </button>
              </div>

              {inlineDuplicateGuardMessage && (
                <div
                  role="alert"
                  className="flex items-center gap-2 px-3 py-2 rounded-[4px] bg-[#F5B841]/10 border border-[#F5B841]/40 text-[11px] text-[#F5B841]"
                >
                  <ShieldAlert className="w-3.5 h-3.5 text-[#F5B841] shrink-0" aria-hidden="true" />
                  <span>{inlineDuplicateGuardMessage}</span>
                </div>
              )}
            </form>

            {customWords.length === 0 ? (
              <div className="rounded-[4px] bg-[#111214] border border-white/[0.06] px-3.5 py-3 text-[11px] text-white/45">
                No custom words added yet. All {systemCoreCount} System Core terms remain active.
              </div>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {customWords.map((cw) => (
                  <span
                    key={cw.id}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[4px] border text-[12px] font-mono-tech ${
                      customListEnabled
                        ? 'bg-[#3FE0F0]/10 border-[#3FE0F0]/35 text-white'
                        : 'bg-[#111214] border-white/[0.08] text-white/40 line-through'
                    }`}
                  >
                    <span>{cw.word}</span>
                    <button
                      type="button"
                      aria-label={`Remove ${cw.word}`}
                      onClick={() => void handleRemoveCustomWord(cw.id)}
                      className="text-white/50 hover:text-[#F0506E] transition-colors"
                    >
                      <X className="w-3 h-3" aria-hidden="true" />
                    </button>
                  </span>
                ))}
              </div>
            )}
          </section>

          {/* Tier 1: System Core Blocklist (Locked / Read-Only) */}
          <section className="space-y-3.5 pt-5 border-t border-white/[0.08]">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h3 className="text-[14px] font-semibold text-white flex items-center gap-2">
                  <Lock className="w-3.5 h-3.5 text-[#3FE0F0]" aria-hidden="true" />
                  <span>Tier 1: System Core Blocklist ({systemCoreCount})</span>
                </h3>
                <p className="text-[11px] text-white/50 mt-0.5">
                  Locked &amp; immutable safety foundation — cannot be edited or deleted.
                </p>
              </div>
              <span className="font-mono-tech text-[10px] px-2 py-0.5 rounded-[4px] bg-[#141518] border border-white/[0.1] text-white/60 shrink-0">
                READ-ONLY
              </span>
            </div>

            <div className="relative">
              <Search
                className="w-3.5 h-3.5 text-white/35 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                aria-hidden="true"
              />
              <input
                type="search"
                value={coreBlocklistSearch}
                onChange={(e) => setCoreBlocklistSearch(e.target.value)}
                placeholder="Search 143 system core words…"
                aria-label="Search system core blocklist"
                className="cf-field w-full h-9 pl-9 pr-3 text-[12px]"
              />
            </div>

            <div className="space-y-4">
              {filteredCoreCategories.length === 0 ? (
                <div className="text-[12px] text-white/45 py-4 text-center">
                  No system core terms match &ldquo;{coreBlocklistSearch}&rdquo;.
                </div>
              ) : (
                filteredCoreCategories.map((cat) => (
                  <div key={cat.label} className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="cf-label">{cat.label}</span>
                      <span className="font-mono-tech text-[10px] text-white/35">
                        {cat.words.length}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {cat.words.map((word) => (
                        <span
                          key={word}
                          className="inline-flex items-center px-2 py-0.5 rounded-[4px] bg-[#141518] border border-white/[0.08] font-mono-tech text-[11px] text-white/75"
                        >
                          {word}
                        </span>
                      ))}
                    </div>
                  </div>
                ))
              )}
            </div>
          </section>
        </div>
      </dialog>

      {/* Library Track Picker Modal (<dialog className="cf-modal">) */}
      <dialog
        ref={libraryPickerDialogRef}
        aria-labelledby="vetter-library-picker-title"
        onCancel={() => setIsLibraryPickerOpen(false)}
        onClose={(e) => {
          e.currentTarget.returnValue = '';
          setIsLibraryPickerOpen(false);
        }}
        onPointerDown={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          libraryPickerPointerDownOutsideRef.current =
            e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
        }}
        onPointerUp={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          const outside =
            e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
          if (libraryPickerPointerDownOutsideRef.current && outside) {
            setIsLibraryPickerOpen(false);
          }
          libraryPickerPointerDownOutsideRef.current = false;
        }}
        className="cf-modal"
      >
        <div className="flex items-center justify-between px-6 py-4 border-b border-white/[0.1]">
          <div className="min-w-0">
            <h3 id="vetter-library-picker-title" className="text-base font-semibold text-white">
              Pick Tracks from Library
            </h3>
            <p className="text-xs text-white/50 mt-0.5">
              Select local audio files on disk to queue for speech vetting. Streaming tracks require local files.
            </p>
          </div>
          <button
            type="button"
            aria-label="Close library track picker"
            onClick={() => setIsLibraryPickerOpen(false)}
            className="p-1.5 rounded-[4px] text-white/50 hover:text-white hover:bg-white/[0.08] shrink-0"
          >
            <X className="w-4 h-4" aria-hidden="true" />
          </button>
        </div>

        {/* Search & Quick Select Controls */}
        <div className="px-6 py-3.5 border-b border-white/[0.08] space-y-3 bg-[#0a0a0c]">
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="relative flex-1 min-w-[200px]">
              <Search
                className="w-3.5 h-3.5 text-white/35 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                aria-hidden="true"
              />
              <input
                ref={libraryPickerSearchRef}
                autoFocus
                type="search"
                value={libraryPickerSearch}
                onChange={(e) => setLibraryPickerSearch(e.target.value)}
                placeholder="Search title, artist, genre, or path…"
                aria-label="Search library tracks"
                className="cf-field w-full h-9 pl-9 pr-3 text-[12px]"
              />
            </div>

            <label className="inline-flex items-center gap-2 px-3 h-9 rounded-[4px] bg-[#141518] border border-white/[0.1] text-[12px] text-white/80 cursor-pointer shrink-0">
              <input
                type="checkbox"
                checked={localOnlyFilter}
                onChange={(e) => setLocalOnlyFilter(e.target.checked)}
                className="cf-checkbox"
              />
              <ListFilter className="w-3.5 h-3.5 text-[#3FE0F0]" aria-hidden="true" />
              <span>Local Only</span>
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleSelectAllLocalUnvetted}
              className="cf-btn-rect"
            >
              Select All Local Unvetted
            </button>
            <button
              type="button"
              onClick={handleSelectAllReviewTracks}
              className="cf-btn-rect"
            >
              Select All [Clean-P] / [Unverified]
            </button>
            {selectedLibraryTrackIds.size > 0 && (
              <button
                type="button"
                onClick={() => setSelectedLibraryTrackIds(new Set())}
                className="cf-btn-rect text-white/60"
              >
                Clear Selection
              </button>
            )}
          </div>
        </div>

        {/* Track List */}
        <div className="flex-1 overflow-y-auto divide-y divide-white/[0.05] px-6 py-2">
          {filteredLibraryTracks.length === 0 ? (
            <div className="py-12 text-center text-xs text-white/45">
              No library tracks match your search/filter.
            </div>
          ) : (
            filteredLibraryTracks.map((tr) => {
              const isLocal = tr.source_type === 'local';
              const existingTag = getTrailingSafetyTag(tr.title);
              const isSelected = selectedLibraryTrackIds.has(tr.id);
              const alreadyQueued = queuedTrackIds.has(tr.id);
              const streamingLabel = !isLocal ? getStreamingProviderLabel(tr) : null;

              return (
                <label
                  key={tr.id}
                  className={`py-2.5 flex items-center justify-between gap-3 ${
                    isLocal ? 'cursor-pointer hover:bg-white/[0.02]' : 'opacity-55 cursor-not-allowed'
                  }`}
                >
                  <div className="flex items-center gap-3 min-w-0 flex-1">
                    <input
                      type="checkbox"
                      disabled={!isLocal}
                      checked={isSelected}
                      onChange={() => {
                        if (!isLocal) return;
                        setSelectedLibraryTrackIds((prev) => {
                          const next = new Set(prev);
                          if (next.has(tr.id)) next.delete(tr.id);
                          else next.add(tr.id);
                          return next;
                        });
                      }}
                      className="cf-checkbox"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="text-[12px] font-medium text-white truncate">
                        {tr.artist ? `${tr.artist} — ` : ''}
                        {tr.title}
                      </div>
                      <div className="text-[10px] font-mono-tech text-white/40 truncate">
                        {tr.genre || 'Unassigned'}
                        {tr.subgenre ? ` / ${tr.subgenre}` : ''}
                        {tr.bpm ? ` · ${tr.bpm.toFixed(1)} BPM` : ''}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
                    {!isLocal && streamingLabel && (
                      <span className="px-2 py-0.5 rounded-[4px] bg-[#F5B841]/10 border border-[#F5B841]/45 font-mono-tech text-[10px] text-[#F5B841]">
                        {streamingLabel} · Local file required
                      </span>
                    )}
                    {existingTag && (
                      <span
                        className={`px-2 py-0.5 rounded-[4px] font-mono-tech text-[10px] ${getSafetyTagBadgeClass(
                          existingTag
                        )}`}
                      >
                        {existingTag}
                      </span>
                    )}
                    {alreadyQueued && (
                      <span className="px-2 py-0.5 rounded-[4px] bg-white/[0.08] font-mono-tech text-[10px] text-white/65">
                        Queued
                      </span>
                    )}
                  </div>
                </label>
              );
            })
          )}
        </div>

        <div className="px-6 py-4 border-t border-white/[0.1] flex items-center justify-between gap-3 bg-[#0a0a0c]">
          <span className="font-mono-tech text-[12px] text-white/65">
            {selectedLibraryTrackIds.size} local track{selectedLibraryTrackIds.size === 1 ? '' : 's'} selected
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setIsLibraryPickerOpen(false)}
              className="cf-btn-pill !h-9"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={selectedLibraryTrackIds.size === 0 || isMutating}
              onClick={() => void handleConfirmLibrarySelection()}
              className="cf-btn-primary !h-9"
            >
              Add Selected to Queue
            </button>
          </div>
        </div>
      </dialog>
    </div>
  );
}
