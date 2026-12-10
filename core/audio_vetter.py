#!/usr/bin/env python3
"""
CrateForge Audio Profanity Vetter & Vocal Clarity Scanner (`core/audio_vetter.py`).

Responsibilities:
1. Immutable 143-word System Core Blocklist + SQLite-backed Custom Blocklist (with Duplicate Guard).
2. Deterministic Title Anti-Stacking (`[Clean]`, `[Clean-P]`, `[Dirty]`, `[Unverified]`),
   Skip Protection, and Record Pool `(Dirty)`/`(Explicit)`/`(Clean)` Pre-Check.
3. Strict `\b...\b` word-boundary profanity scanner with Whisper BPE token span alignment
   and multi-signal vocal clarity confidence scoring (`word.probability` + `exp(avg_logprob)`).
4. Local audio transcription via `faster-whisper` (`fast` mode) and vocal isolation via
   `demucs` (`htdemucs` MPS/CPU) with DSP center-channel + FFT bandpass (`180Hz-4500Hz`)
   fallback (`deep` mode), using PyAV or macOS `/usr/bin/afconvert` (no system `ffmpeg` CLI required).
5. Per-track metadata persistence (ID3 `TIT2`, `library.db` `tracks.title` + embedding recompute,
   and Serato `root.sqlite` / `master.sqlite` `asset.name` sync).
6. Persistent SQLite queue (`vetter_queue`), settings (`vetter_settings`), background batch runner
   (`VetterBatchManager`) with `/usr/bin/caffeinate` sleep prevention and graceful pause/resume.
"""

from __future__ import annotations

import atexit
import importlib.util
import inspect
import json
import math
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
import wave
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

from core.file_router import DEFAULT_LIBRARY_ROOT, extract_track_metadata, write_id3_title_tag
from core.serato_sync import sync_track_title_to_serato
from db.database import (
    DEFAULT_DB_PATH,
    init_db,
    recompute_track_embedding_in_conn,
)

# ---------------------------------------------------------------------------
# 1. Immutable System Core Blocklist (143 explicit & slur terms; "biting" excluded)
# ---------------------------------------------------------------------------

SYSTEM_CORE_BLOCKLIST_CATEGORIES: Tuple[Dict[str, Any], ...] = (
    {
        "label": "F-Variants",
        "words": (
            "fuck",
            "fucks",
            "fucker",
            "fuckers",
            "fucking",
            "fuckin",
            "fucked",
            "fuckboy",
            "fuckboys",
            "fuckery",
            "motherfucker",
            "motherfuckers",
            "motherfucking",
        ),
    },
    {
        "label": "B-Variants",
        "words": (
            "bitch",
            "bitches",
            "bitching",
            "bitchy",
            "bastard",
            "bastards",
            "bullshit",
            "boob",
            "boobs",
            "boobies",
            "boner",
            "boners",
            "ballsack",
            "ballsacks",
            "blowjob",
            "blowjobs",
            "bukake",
        ),
    },
    {
        "label": "S-Variants",
        "words": (
            "shit",
            "shits",
            "shitting",
            "shitty",
            "shithole",
            "shitshow",
            "slut",
            "sluts",
            "slutty",
            "skank",
            "skanks",
            "skeet",
            "stronker",
            "sodomy",
            "spic",
            "spics",
        ),
    },
    {
        "label": "A-Variants",
        "words": (
            "ass",
            "asshole",
            "assholes",
            "dumbass",
            "jackass",
            "anal",
        ),
    },
    {
        "label": "D-Variants",
        "words": (
            "dick",
            "dicks",
            "dickhead",
            "dickheads",
            "dildo",
            "dildos",
            "deepthroat",
            "dyke",
            "dykes",
        ),
    },
    {
        "label": "P-Variants",
        "words": (
            "pussy",
            "pussies",
            "prick",
            "pricks",
            "penis",
            "penises",
            "porn",
        ),
    },
    {
        "label": "C-Variants",
        "words": (
            "cunt",
            "cunts",
            "clit",
            "clits",
            "clitoris",
            "cock",
            "cocks",
            "cocksucker",
            "cocksuckers",
            "cum",
            "cums",
            "cumming",
            "coon",
            "coons",
            "chink",
            "chinks",
        ),
    },
    {
        "label": "T-Variants",
        "words": (
            "twat",
            "twats",
            "twerk",
            "twerking",
            "threesome",
            "threesomes",
            "tit",
            "tits",
            "titty",
            "titties",
            "thot",
            "thots",
            "tranny",
            "trannies",
        ),
    },
    {
        "label": "W-Variants",
        "words": (
            "wanker",
            "wankers",
            "whore",
            "whores",
            "whorish",
            "wetback",
            "wetbacks",
        ),
    },
    {
        "label": "H-Variants",
        "words": (
            "hoe",
            "hoes",
            "horseshit",
            "handjob",
            "handjobs",
        ),
    },
    {
        "label": "Other Explicit & Slur Terms",
        "words": (
            "rawdog",
            "gangbang",
            "gangbangs",
            "nutsack",
            "nutsacks",
            "vagina",
            "vaginas",
            "ejaculate",
            "ejaculating",
            "erotic",
            "jizz",
            "rimjob",
            "rimjobs",
            "orgasm",
            "orgasms",
            "orgy",
            "orgies",
            "queef",
            "fetish",
            "milf",
            "nigger",
            "niggers",
            "nigga",
            "niggas",
            "niggaz",
            "fag",
            "fags",
            "faggot",
            "faggots",
            "retard",
            "retards",
            "kyke",
            "kykes",
        ),
    },
)

SYSTEM_CORE_BLOCKLIST: Tuple[str, ...] = tuple(
    word for cat in SYSTEM_CORE_BLOCKLIST_CATEGORIES for word in cat["words"]
)
SYSTEM_CORE_BLOCKLIST_SET: frozenset[str] = frozenset(SYSTEM_CORE_BLOCKLIST)

# ---------------------------------------------------------------------------
# 2. Constants & Path/Tag Rules
# ---------------------------------------------------------------------------

VALID_SAFETY_TAGS: Tuple[str, ...] = ("[Clean]", "[Clean-P]", "[Dirty]", "[Unverified]")
_CANONICAL_TAG_MAP: Dict[str, str] = {tag.lower(): tag for tag in VALID_SAFETY_TAGS}
_TRAILING_TAGS_RE = re.compile(r"(?:\s*\[(Clean|Dirty|Clean-P|Unverified)\])+\s*$", re.IGNORECASE)
_SINGLE_TRAILING_TAG_RE = re.compile(r"\[(Clean|Dirty|Clean-P|Unverified)\]\s*$", re.IGNORECASE)
_RECORD_POOL_DIRTY_RE = re.compile(r"\(\s*(dirty|explicit)\s*\)", re.IGNORECASE)
_RECORD_POOL_CLEAN_RE = re.compile(r"\(\s*clean\s*\)", re.IGNORECASE)

AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp3", ".aif", ".aiff", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus"}
)
_STREAMING_SCHEMES: Tuple[str, ...] = (
    "tidal://",
    "beatport://",
    "beatsource://",
    "soundcloud://",
    "apple_music://",
    "streaming://",
)

DEFAULT_SETTINGS: Dict[str, Any] = {
    "clarity_threshold": 85,
    "processing_mode": "fast",
    "prevent_sleep": True,
    "rescan_already_vetted": False,
    "custom_list_enabled": True,
    "auto_escalate_deep": True,
}

_AFCONVERT_BIN = Path("/usr/bin/afconvert")
_CAFFEINATE_BIN = Path("/usr/bin/caffeinate")

_WHISPER_LOCK = threading.Lock()
_WHISPER_MODEL: Any = None
_WHISPER_MODEL_NAME: Optional[str] = None

_DEMUCS_LOCK = threading.Lock()
_DEMUCS_MODEL: Any = None


def _connect_vetter_db(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open SQLite connection with WAL mode, foreign keys, and 15s busy timeout."""
    resolved = Path(db_path).expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def ensure_vetter_tables(db_path: str | Path = DEFAULT_DB_PATH) -> Path:
    """Idempotently initialize core tables and vetter tables in `db_path`."""
    resolved = init_db(db_path)
    with _connect_vetter_db(resolved) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS vetter_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                track_id INTEGER,
                filepath TEXT NOT NULL UNIQUE,
                filename TEXT NOT NULL,
                original_title TEXT NOT NULL,
                new_title TEXT,
                artist TEXT NOT NULL DEFAULT 'Unknown Artist',
                status TEXT NOT NULL CHECK (status IN ('pending', 'processing', 'done', 'error')) DEFAULT 'pending',
                processing_mode TEXT NOT NULL DEFAULT 'fast',
                result_tag TEXT,
                clarity_pct REAL,
                matched_words_json TEXT NOT NULL DEFAULT '[]',
                decision_reason TEXT,
                manual_override INTEGER NOT NULL DEFAULT 0,
                error_message TEXT,
                duration_ms INTEGER,
                added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                started_at DATETIME,
                completed_at DATETIME
            );

            CREATE INDEX IF NOT EXISTS idx_vetter_queue_status ON vetter_queue(status, id);

            CREATE TABLE IF NOT EXISTS custom_vetter_words (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                word TEXT NOT NULL UNIQUE,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS vetter_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
    return resolved


# ---------------------------------------------------------------------------
# 3. Title Anti-Stacking, Skip Protection & Record Pool Pre-Check
# ---------------------------------------------------------------------------


def strip_trailing_safety_tags(title: str) -> str:
    """Strip any stacked trailing `[Clean]`, `[Dirty]`, `[Clean-P]`, `[Unverified]` tags."""
    if not title:
        return ""
    return _TRAILING_TAGS_RE.sub("", str(title)).strip()


def get_trailing_safety_tag(title: str) -> Optional[str]:
    """Return canonical trailing safety tag if `title` ends with one, else `None`."""
    if not title:
        return None
    m = _SINGLE_TRAILING_TAG_RE.search(str(title).strip())
    if not m:
        return None
    return _CANONICAL_TAG_MAP.get(f"[{m.group(1).lower()}]")


def apply_safety_tag_to_title(title: str, tag: str) -> str:
    """Replace any existing trailing safety tags on `title` with canonical `tag`."""
    canonical = _CANONICAL_TAG_MAP.get(str(tag or "").strip().lower())
    if not canonical:
        raise ValueError(f"Invalid safety tag '{tag}'. Expected one of {VALID_SAFETY_TAGS}.")
    base = strip_trailing_safety_tags(title)
    return f"{base} {canonical}".strip() if base else canonical


def check_skip_protection(title: str, rescan_already_vetted: bool) -> Optional[str]:
    """
    Skip tracks already tagged `[Clean]` or `[Dirty]` unless `rescan_already_vetted` is True.
    Tracks tagged `[Clean-P]`, `[Unverified]`, or untagged always return `None` (must scan).
    """
    if rescan_already_vetted:
        return None
    trailing = get_trailing_safety_tag(title)
    if trailing in ("[Clean]", "[Dirty]"):
        return trailing
    return None


def check_record_pool_precheck(filename: str, title: str) -> Optional[Tuple[str, str]]:
    """
    Inspect `filename` and `title` for record pool labels `(Dirty)` / `(Explicit)` first,
    then `(Clean)`. Checking dirty/explicit across both inputs first guarantees priority.
    """
    candidates = (str(title or ""), str(filename or ""))
    for text in candidates:
        m = _RECORD_POOL_DIRTY_RE.search(text)
        if m:
            return ("[Dirty]", m.group(0).strip())
    for text in candidates:
        m = _RECORD_POOL_CLEAN_RE.search(text)
        if m:
            return ("[Clean]", "(Clean)")
    return None


# ---------------------------------------------------------------------------
# 4. Strict Word-Boundary Profanity Scanner & Clarity Scoring
# ---------------------------------------------------------------------------


def format_timestamp(seconds: Optional[float]) -> str:
    """Format seconds into `M:SS` or `H:MM:SS` (e.g. `42.3 -> '0:42'`, `3661 -> '1:01:01'`)."""
    if seconds is None:
        return "0:00"
    total = max(0, int(float(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _get_field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _build_segment_text_and_spans(
    raw_text: str,
    words: Optional[Sequence[Any]],
) -> Tuple[str, List[Tuple[int, int, Any]]]:
    """
    Build normalized segment text and character-span index `(start_char, end_char, word_obj)`
    that preserves Whisper BPE subword joins (`" mother"` + `"fucker"`) as well as mock
    space-separated tokens (`"mother"`, `"fucker"`).
    """
    if not words:
        return raw_text, []

    word_items: List[Tuple[str, Any]] = []
    for w in words:
        w_str = str(_get_field(w, "word", "") or "")
        if w_str:
            word_items.append((w_str, w))

    if not word_items:
        return raw_text, []

    raw_stripped = raw_text.strip()
    bpe_joined = "".join(w_str for w_str, _ in word_items)

    # Case 1: Exact BPE match (including Whisper leading-space tokens)
    if not raw_stripped or bpe_joined.strip() == raw_stripped:
        if raw_stripped or any(w_str[:1].isspace() for w_str, _ in word_items):
            spans: List[Tuple[int, int, Any]] = []
            cursor = 0
            for w_str, w_obj in word_items:
                end = cursor + len(w_str)
                spans.append((cursor, end, w_obj))
                cursor = end
            return bpe_joined, spans

        # Synthetic words without text and without leading spaces: join with spaces
        parts: List[str] = []
        spans = []
        cursor = 0
        for w_str, w_obj in word_items:
            token = w_str.strip()
            if not token:
                continue
            if parts:
                parts.append(" ")
                cursor += 1
            start = cursor
            end = start + len(token)
            parts.append(token)
            spans.append((start, end, w_obj))
            cursor = end
        return "".join(parts), spans

    # Case 2: Sequential alignment of tokens inside `raw_text` (e.g. mock words without leading spaces)
    spans = []
    cursor = 0
    aligned_all = True
    for w_str, w_obj in word_items:
        idx = raw_text.find(w_str, cursor)
        tok = w_str
        if idx < 0:
            tok = w_str.strip()
            idx = raw_text.find(tok, cursor) if tok else -1
        if idx < 0:
            aligned_all = False
            break
        end = idx + len(tok)
        spans.append((idx, end, w_obj))
        cursor = end

    if aligned_all:
        return raw_text, spans

    # Case 3: Fallback directly to raw_text (without broken partial spans)
    return raw_text, []


def scan_segments_for_profanity_and_clarity(
    segments: Iterable[Any],
    active_custom_words: Iterable[str] = (),
    custom_list_enabled: bool = True,
) -> Dict[str, Any]:
    """
    Scan Whisper segments using strict `\\b...\\b` word boundaries and compute vocal clarity.

    Returns:
        {
            "has_vocals": bool,
            "clarity_pct": float,
            "matches": [{"word", "confidence", "timestamp", "timestamp_formatted", "source"}],
            "segment_count": int,
            "word_count": int,
        }
    """
    custom_terms: set[str] = set()
    if custom_list_enabled:
        for w in active_custom_words or ():
            norm = str(w or "").strip().lower()
            if norm:
                custom_terms.add(norm)

    all_terms = set(SYSTEM_CORE_BLOCKLIST_SET) | custom_terms
    sorted_terms = sorted(all_terms, key=lambda s: (-len(s), s))
    pattern = re.compile(
        r"\b(?:" + "|".join(re.escape(term) for term in sorted_terms) + r")\b",
        re.IGNORECASE,
    )

    matches: List[Dict[str, Any]] = []
    word_probs: List[float] = []
    seg_probs: List[Tuple[float, int]] = []
    segment_count = 0
    word_count = 0

    for seg in segments or ():
        no_speech = _get_field(seg, "no_speech_prob", None)
        if no_speech is not None and float(no_speech) >= 0.6:
            continue

        raw_text = str(_get_field(seg, "text", "") or "")
        words = _get_field(seg, "words", None)
        if not raw_text.strip() and not words:
            continue

        scan_text, spans = _build_segment_text_and_spans(raw_text, words)
        if not scan_text.strip():
            continue

        segment_count += 1
        alnum_tokens = re.findall(r"[^\W_]+(?:'[^\W_]+)*", scan_text)
        word_count += len(alnum_tokens)

        seg_start = float(_get_field(seg, "start", 0.0) or 0.0)
        avg_logprob = _get_field(seg, "avg_logprob", None)
        seg_prob: Optional[float] = None
        if avg_logprob is not None:
            seg_prob = min(1.0, max(0.0, math.exp(float(avg_logprob))))
            tokens = _get_field(seg, "tokens", None)
            if isinstance(tokens, (list, tuple)) and len(tokens) > 0:
                weight = len(tokens)
            elif words:
                weight = len(words)
            else:
                weight = max(1, len(alnum_tokens), len(scan_text.split()))
            seg_probs.append((seg_prob, weight))

        if words:
            for w in words:
                prob = _get_field(w, "probability", None)
                if prob is not None:
                    word_probs.append(min(1.0, max(0.0, float(prob))))

        lower_text = scan_text.lower()
        for m in pattern.finditer(lower_text):
            matched_word = m.group(0).lower()
            source = "system" if matched_word in SYSTEM_CORE_BLOCKLIST_SET else "custom"
            overlapping = [
                w_obj for s_start, s_end, w_obj in spans if s_start < m.end() and s_end > m.start()
            ]
            if overlapping:
                first_start = _get_field(overlapping[0], "start", None)
                timestamp = round(float(first_start), 2) if first_start is not None else round(seg_start, 2)
                probs = [
                    min(1.0, max(0.0, float(_get_field(w_obj, "probability"))))
                    for w_obj in overlapping
                    if _get_field(w_obj, "probability", None) is not None
                ]
                conf_float = (sum(probs) / len(probs)) if probs else (seg_prob if seg_prob is not None else 0.0)
            else:
                timestamp = round(seg_start, 2)
                conf_float = seg_prob if seg_prob is not None else 0.0

            matches.append(
                {
                    "word": matched_word,
                    "confidence": int(round(min(1.0, max(0.0, conf_float)) * 100)),
                    "timestamp": timestamp,
                    "timestamp_formatted": format_timestamp(timestamp),
                    "source": source,
                }
            )

    has_vocals = word_count > 0
    mean_word_prob = (sum(word_probs) / len(word_probs)) if word_probs else None
    if seg_probs:
        total_weight = sum(w for _, w in seg_probs)
        weighted_seg_prob = (sum(p * w for p, w in seg_probs) / total_weight) if total_weight > 0 else None
    else:
        weighted_seg_prob = None

    if mean_word_prob is not None and weighted_seg_prob is not None:
        clarity_raw = (0.7 * mean_word_prob + 0.3 * weighted_seg_prob) * 100.0
    elif mean_word_prob is not None:
        clarity_raw = mean_word_prob * 100.0
    elif weighted_seg_prob is not None:
        clarity_raw = weighted_seg_prob * 100.0
    else:
        clarity_raw = 0.0

    clarity_pct = round(min(100.0, max(0.0, clarity_raw)), 1)

    return {
        "has_vocals": has_vocals,
        "clarity_pct": clarity_pct,
        "matches": matches,
        "segment_count": segment_count,
        "word_count": word_count,
    }


def determine_safety_tag(
    has_vocals: bool,
    clarity_pct: float,
    matches: Sequence[Dict[str, Any]],
    clarity_threshold: int = 85,
) -> Tuple[str, str]:
    """
    Pure clarity + match safety decision rule (zero genre dependency):
    1. Any blocklist match -> (`[Dirty]`, `blocklist_match`)
    2. No vocals detected -> (`[Unverified]`, `no_vocals_detected`)
    3. Clarity >= threshold -> (`[Clean]`, `audio_clean_high_clarity`)
    4. Else -> (`[Clean-P]`, `audio_clean_low_clarity`)
    """
    if matches:
        return ("[Dirty]", "blocklist_match")
    if not has_vocals:
        return ("[Unverified]", "no_vocals_detected")
    if float(clarity_pct) >= float(clarity_threshold):
        return ("[Clean]", "audio_clean_high_clarity")
    return ("[Clean-P]", "audio_clean_low_clarity")


SPARSE_VOCAL_MIN_TRACK_SECONDS: float = 30.0
SPARSE_VOCAL_MIN_WORDS: int = 5


def _get_audio_duration_seconds(filepath: Path) -> Optional[float]:
    """Return track duration in seconds from container metadata, or `None` if unavailable."""
    try:
        meta = extract_track_metadata(filepath)
        if meta.duration_seconds and meta.duration_seconds > 0:
            return float(meta.duration_seconds)
    except Exception:
        pass
    return None


def _should_retry_without_vad(
    scan_res: Dict[str, Any],
    result_tag: str,
    duration_seconds: Optional[float],
) -> bool:
    """
    Return True when Tier 1 (Fast + VAD) missed vocals (`not has_vocals`) or caught
    too few words (`< SPARSE_VOCAL_MIN_WORDS`) on a track longer than 30 seconds.
    """
    if result_tag == "[Dirty]":
        return False
    if not scan_res.get("has_vocals"):
        return True
    if (
        duration_seconds is not None
        and duration_seconds > SPARSE_VOCAL_MIN_TRACK_SECONDS
        and int(scan_res.get("word_count", 0)) < SPARSE_VOCAL_MIN_WORDS
    ):
        return True
    return False


# ---------------------------------------------------------------------------
# 5. Audio Decoding, Demucs / DSP Vocal Isolation & Faster-Whisper Transcription
# ---------------------------------------------------------------------------


def _decode_with_afconvert(src_path: Path, dst_wav: Path, sample_rate: int = 16000, channels: int = 1) -> None:
    if not _AFCONVERT_BIN.exists():
        raise RuntimeError("/usr/bin/afconvert is not available on this system.")
    cmd = [
        str(_AFCONVERT_BIN),
        "-f",
        "WAVE",
        "-d",
        f"LEI16@{sample_rate}",
        "-c",
        str(channels),
        str(src_path),
        str(dst_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180.0)
    if proc.returncode != 0 or not dst_wav.is_file():
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"afconvert decode failed ({proc.returncode}): {err}")


def _read_pcm16_wav(wav_path: Path) -> Tuple[Any, int]:
    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        sampwidth = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got {sampwidth * 8}-bit.")
    arr = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if arr.size == 0:
        return np.zeros((channels, 0), dtype=np.float32), sample_rate
    arr = arr.reshape(-1, channels).T
    return arr, sample_rate


def _write_pcm16_wav(out_wav: Path, audio_data: Any, sample_rate: int) -> None:
    import numpy as np

    arr = np.asarray(audio_data, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[np.newaxis, :]
    channels = arr.shape[0]
    interleaved = np.clip(arr.T, -1.0, 1.0)
    pcm16 = (interleaved * 32767.0).astype(np.int16)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())


def _decode_audio_to_numpy(filepath: Path, target_sr: int, channels: int = 2) -> Any:
    """Decode `filepath` to float32 numpy array `(channels, N)` via PyAV, falling back to `afconvert`."""
    import numpy as np

    layout = "stereo" if channels == 2 else "mono"
    try:
        import av

        container = av.open(str(filepath))
        resampler = av.AudioResampler(format="fltp", layout=layout, rate=target_sr)
        chunks: List[Any] = []
        try:
            for frame in container.decode(audio=0):
                for resampled in resampler.resample(frame):
                    arr = resampled.to_ndarray()
                    if arr.size:
                        chunks.append(arr.astype(np.float32, copy=False))
            for resampled in resampler.resample(None):
                arr = resampled.to_ndarray()
                if arr.size:
                    chunks.append(arr.astype(np.float32, copy=False))
        finally:
            container.close()
        if chunks:
            return np.concatenate(chunks, axis=1)
    except Exception:
        pass

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        _decode_with_afconvert(filepath, tmp_path, sample_rate=target_sr, channels=channels)
        arr, _ = _read_pcm16_wav(tmp_path)
        return arr
    finally:
        tmp_path.unlink(missing_ok=True)


def _get_demucs_model() -> Any:
    global _DEMUCS_MODEL
    with _DEMUCS_LOCK:
        if _DEMUCS_MODEL is None:
            from demucs.pretrained import get_model

            _DEMUCS_MODEL = get_model("htdemucs")
            _DEMUCS_MODEL.eval()
        return _DEMUCS_MODEL


def _isolate_vocals_demucs(filepath: Path, tmp_wav: Path) -> None:
    import numpy as np
    import torch
    from demucs.apply import apply_model

    model = _get_demucs_model()
    sr = int(getattr(model, "samplerate", 44100))
    audio_ch = int(getattr(model, "audio_channels", 2))
    audio_np = _decode_audio_to_numpy(filepath, target_sr=sr, channels=audio_ch)
    if audio_np.shape[1] == 0:
        raise ValueError("Decoded audio stream is empty.")

    mix = torch.from_numpy(audio_np).unsqueeze(0).to(torch.float32)
    devices: List[str] = ["mps", "cpu"] if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available() else ["cpu"]

    sources_tensor = None
    last_err: Optional[Exception] = None
    for dev in devices:
        try:
            model.to(dev)
            with torch.no_grad():
                sources_tensor = apply_model(
                    model,
                    mix.to(dev),
                    shifts=0,
                    split=True,
                    overlap=0.25,
                    progress=False,
                    device=dev,
                )
            break
        except Exception as exc:
            last_err = exc
            continue

    if sources_tensor is None:
        raise RuntimeError(f"Demucs vocal separation failed: {last_err}")

    sources_list = list(getattr(model, "sources", ["drums", "bass", "other", "vocals"]))
    vocals_idx = sources_list.index("vocals") if "vocals" in sources_list else -1
    vocals_np = sources_tensor[0, vocals_idx].detach().cpu().numpy()
    mono_vocals = np.mean(vocals_np, axis=0, keepdims=True)
    _write_pcm16_wav(tmp_wav, mono_vocals, sr)


def _isolate_vocals_dsp(filepath: Path, tmp_wav: Path) -> None:
    """
    Pure NumPy DSP fallback:
    Extracts center-channel energy (`|Mid| / (|Mid| + |Side|)`) combined with an FFT
    vocal bandpass (`180Hz-4500Hz`) via overlap-add Hann STFT.
    """
    import numpy as np

    sr = 16000
    audio_np = _decode_audio_to_numpy(filepath, target_sr=sr, channels=2)
    n_samples = audio_np.shape[1]
    if n_samples == 0:
        _write_pcm16_wav(tmp_wav, np.zeros((1, 1600), dtype=np.float32), sr)
        return

    if audio_np.shape[0] >= 2:
        left = audio_np[0]
        right = audio_np[1]
        mid = 0.5 * (left + right)
        side = 0.5 * (left - right)
    else:
        mid = audio_np[0]
        side = np.zeros_like(mid)

    win_len = 2048
    hop = 1024
    if n_samples < win_len:
        pad = win_len - n_samples
        mid = np.pad(mid, (0, pad))
        side = np.pad(side, (0, pad))

    pad_tail = (hop - (len(mid) - win_len) % hop) % hop
    if pad_tail:
        mid = np.pad(mid, (0, pad_tail))
        side = np.pad(side, (0, pad_tail))

    n_frames = 1 + (len(mid) - win_len) // hop
    stride = mid.strides[0]
    mid_frames = np.lib.stride_tricks.as_strided(
        mid, shape=(n_frames, win_len), strides=(hop * stride, stride)
    ).copy()
    side_frames = np.lib.stride_tricks.as_strided(
        side, shape=(n_frames, win_len), strides=(hop * side.strides[0], side.strides[0])
    ).copy()

    window = np.hanning(win_len).astype(np.float32)
    mid_win = mid_frames * window
    side_win = side_frames * window

    M = np.fft.rfft(mid_win, axis=-1)
    S = np.fft.rfft(side_win, axis=-1)
    freqs = np.fft.rfftfreq(win_len, d=1.0 / sr)
    band_mask = ((freqs >= 180.0) & (freqs <= 4500.0)).astype(np.float32)

    mag_m = np.abs(M)
    mag_s = np.abs(S)
    center_mask = mag_m / (mag_m + mag_s + 1e-8)

    Y = M * center_mask * band_mask
    y_frames = np.fft.irfft(Y, n=win_len, axis=-1).astype(np.float32) * window

    out = np.zeros(len(mid), dtype=np.float32)
    norm = np.zeros(len(mid), dtype=np.float32)
    win_sq = window * window
    for idx in range(n_frames):
        pos = idx * hop
        out[pos : pos + win_len] += y_frames[idx]
        norm[pos : pos + win_len] += win_sq

    valid = norm > 1e-8
    out[valid] /= norm[valid]
    out = out[:n_samples]

    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > 0.99:
        out = out * (0.95 / peak)

    _write_pcm16_wav(tmp_wav, out[np.newaxis, :], sr)


def isolate_vocals_to_wav(filepath: Path, tmp_wav: Path) -> str:
    """
    Isolate vocals into `tmp_wav`, preferring `demucs` (`htdemucs`) and falling back
    cleanly to DSP center-channel + FFT bandpass (`180Hz-4500Hz`). Returns `"demucs"` or `"dsp"`.
    """
    try:
        if importlib.util.find_spec("demucs") is not None:
            _isolate_vocals_demucs(filepath, tmp_wav)
            if tmp_wav.is_file() and tmp_wav.stat().st_size > 44:
                return "demucs"
    except Exception:
        pass

    _isolate_vocals_dsp(filepath, tmp_wav)
    return "dsp"


def is_whisper_model_cached(model_name: str = "base") -> bool:
    """Return True if a non-empty `model.bin` exists in the local HuggingFace Hub cache."""
    hf_hub_cache = os.environ.get("HF_HUB_CACHE", "").strip()
    hf_home = os.environ.get("HF_HOME", "").strip()
    if hf_hub_cache:
        hub_dir = Path(hf_hub_cache).expanduser()
    elif hf_home:
        hub_dir = Path(hf_home).expanduser() / "hub"
    else:
        hub_dir = Path.home() / ".cache" / "huggingface" / "hub"

    snapshots_dir = hub_dir / f"models--Systran--faster-whisper-{model_name}" / "snapshots"
    try:
        if not snapshots_dir.is_dir():
            return False
        for model_bin in snapshots_dir.glob("*/model.bin"):
            if model_bin.is_file() and model_bin.stat().st_size > 0:
                return True
    except OSError:
        return False
    return False


def is_demucs_model_cached() -> bool:
    """Return True if a non-empty `htdemucs` checkpoint exists in the local PyTorch Hub cache."""
    torch_home = os.environ.get("TORCH_HOME", "").strip()
    if torch_home:
        checkpoints_dir = Path(torch_home).expanduser() / "hub" / "checkpoints"
    else:
        checkpoints_dir = Path.home() / ".cache" / "torch" / "hub" / "checkpoints"

    try:
        if not checkpoints_dir.is_dir():
            return False
        for pattern in ("955717e8*.th", "*htdemucs*.th"):
            for ckpt in checkpoints_dir.glob(pattern):
                if ckpt.is_file() and ckpt.stat().st_size > 0:
                    return True
    except OSError:
        return False
    return False


def _get_whisper_model(model_name: str = "base") -> Any:
    global _WHISPER_MODEL, _WHISPER_MODEL_NAME
    with _WHISPER_LOCK:
        if _WHISPER_MODEL is None or _WHISPER_MODEL_NAME != model_name:
            from faster_whisper import WhisperModel

            cpu_threads = min(6, max(4, (os.cpu_count() or 4) - 2))
            _WHISPER_MODEL = WhisperModel(
                model_name,
                device="cpu",
                compute_type="int8",
                cpu_threads=cpu_threads,
            )
            _WHISPER_MODEL_NAME = model_name
        return _WHISPER_MODEL


def transcribe_audio_file(
    filepath: Path,
    mode: str = "fast",
    model_name: str = "base",
    stage_callback: Optional[Callable[[str], None]] = None,
    vad_filter: bool = True,
) -> Tuple[List[Any], str]:
    """
    Transcribe `filepath` via `faster-whisper` in either `fast` or `deep` mode.
    Returns `(segments, engine_used)`.
    """
    path = Path(filepath).expanduser().resolve()
    mode_norm = "deep" if str(mode or "").strip().lower() == "deep" else "fast"
    use_vad = bool(vad_filter)
    model = _get_whisper_model(model_name)

    if mode_norm == "deep":
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_wav = Path(tmp.name)
        try:
            if stage_callback:
                stage_callback("isolating_vocals")
            iso_method = isolate_vocals_to_wav(path, tmp_wav)
            if stage_callback:
                stage_callback("transcribing")
            seg_gen, _ = model.transcribe(
                str(tmp_wav),
                word_timestamps=True,
                vad_filter=use_vad,
                beam_size=1,
                condition_on_previous_text=False,
                temperature=0.0,
            )
            return list(seg_gen), f"deep_{iso_method}"
        finally:
            tmp_wav.unlink(missing_ok=True)

    if stage_callback:
        stage_callback("transcribing" if use_vad else "retrying_no_vad")
    try:
        seg_gen, _ = model.transcribe(
            str(path),
            word_timestamps=True,
            vad_filter=use_vad,
            beam_size=1,
            condition_on_previous_text=False,
            temperature=0.0,
        )
        return list(seg_gen), ("fast_whisper" if use_vad else "fast_whisper_no_vad")
    except Exception:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_wav = Path(tmp.name)
        try:
            _decode_with_afconvert(path, tmp_wav, sample_rate=16000, channels=1)
            seg_gen, _ = model.transcribe(
                str(tmp_wav),
                word_timestamps=True,
                vad_filter=use_vad,
                beam_size=1,
                condition_on_previous_text=False,
                temperature=0.0,
            )
            return list(seg_gen), (
                "fast_whisper_afconvert" if use_vad else "fast_whisper_no_vad_afconvert"
            )
        finally:
            tmp_wav.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 6. Per-Track Persistence (ID3 TIT2 + library.db + Serato SQLite)
# ---------------------------------------------------------------------------


def persist_vetted_title(
    filepath: str | Path,
    new_title: str,
    track_id: Optional[int] = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    serato_library_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Persist a vetted title across:
    1. File metadata (ID3 `TIT2` / container title) via `write_id3_title_tag`.
    2. `library.db` `tracks.title` + `recompute_track_embedding_in_conn()` in one transaction.
    3. Serato `root.sqlite` & `master.sqlite` `asset.name` via `sync_track_title_to_serato`.
    """
    path = Path(filepath).expanduser().resolve()
    clean_title = (new_title or "").strip()
    written_title = write_id3_title_tag(path, clean_title)
    effective_title = written_title or clean_title

    db_updated = False
    if effective_title:
        ensure_vetter_tables(db_path)
        with _connect_vetter_db(db_path) as conn:
            row = None
            if track_id is not None and int(track_id) > 0:
                row = conn.execute("SELECT * FROM tracks WHERE id = ? LIMIT 1", (int(track_id),)).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM tracks WHERE filepath = ? OR filepath = ? LIMIT 1",
                    (str(path), str(filepath)),
                ).fetchone()
            if row is not None:
                tid = int(row["id"])
                conn.execute("UPDATE tracks SET title = ? WHERE id = ?", (effective_title, tid))
                updated_row = conn.execute("SELECT * FROM tracks WHERE id = ? LIMIT 1", (tid,)).fetchone()
                if updated_row is not None:
                    recompute_track_embedding_in_conn(
                        conn,
                        updated_row,
                        str(updated_row["genre"] or ""),
                        str(updated_row["subgenre"] or ""),
                    )
                db_updated = True

    serato_res = sync_track_title_to_serato(
        path,
        effective_title,
        serato_library_dir=serato_library_dir,
    )
    return {
        "ok": True,
        "filepath": str(path),
        "title": effective_title,
        "id3_written": bool(written_title),
        "db_updated": db_updated,
        "serato": serato_res,
    }


# ---------------------------------------------------------------------------
# 7. Batch Manager, Enqueue Filtering, Settings, Custom Blocklist & Caffeinate
# ---------------------------------------------------------------------------


def _coerce_bool(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off", ""):
            return False
    return default


def _is_streaming_source(raw: str) -> bool:
    s = str(raw or "").strip()
    low = s.lower()
    if any(low.startswith(prefix) for prefix in _STREAMING_SCHEMES):
        return True
    if "://" in low and not low.startswith("file://"):
        return True
    return False


def _normalize_local_uri_or_path(raw: str) -> Path:
    s = str(raw or "").strip().strip('"').strip("'")
    if s.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(s)
        s = urllib.parse.unquote(parsed.path or "")
    return Path(s).expanduser()


def _lookup_dropped_file_on_disk(
    filename: str,
    file_size: Optional[int],
    conn: sqlite3.Connection,
) -> Tuple[Optional[Path], Optional[int], Optional[str]]:
    """
    Resolve a dropped `{filename, file_size}` entry against `tracks`, `~/Music/DJ Library`,
    and standard macOS directories. Returns `(local_path, track_id, streaming_label)`.
    """
    safe_name = Path(str(filename)).name
    if not safe_name:
        return None, None, None

    rows = conn.execute(
        "SELECT id, filepath, title, artist, source_type FROM tracks WHERE filepath LIKE ?",
        (f"%{safe_name}",),
    ).fetchall()
    for r in rows:
        fp_str = str(r["filepath"] or "")
        if r["source_type"] == "streaming" or _is_streaming_source(fp_str):
            label = str(r["title"] or safe_name)
            return None, None, label
        cand = Path(fp_str).expanduser()
        if cand.name == safe_name and cand.is_file():
            if file_size is None or cand.stat().st_size == int(file_size):
                return cand.resolve(), int(r["id"]), None

    search_roots = [
        DEFAULT_LIBRARY_ROOT,
        Path.home() / "Downloads",
        Path.home() / "Music",
        Path.home() / "Desktop",
        Path.home() / "Documents",
    ]
    seen_roots: set[Path] = set()
    for root in search_roots:
        try:
            r_exp = root.expanduser()
            if not r_exp.exists() or r_exp in seen_roots:
                continue
            seen_roots.add(r_exp)
            direct = r_exp / safe_name
            if direct.is_file() and direct.suffix.lower() in AUDIO_EXTENSIONS:
                if file_size is None or direct.stat().st_size == int(file_size):
                    return direct.resolve(), None, None
            for match in r_exp.rglob(safe_name):
                if match.is_file() and match.suffix.lower() in AUDIO_EXTENSIONS:
                    if file_size is None or match.stat().st_size == int(file_size):
                        return match.resolve(), None, None
        except Exception:
            continue

    return None, None, None


class VetterBatchManager:
    """Thread-safe controller for Audio Vetter queue, settings, blocklist, and worker execution."""

    def __init__(
        self,
        db_path: str | Path = DEFAULT_DB_PATH,
        serato_library_dir: Optional[Path] = None,
        transcribe_fn: Optional[Callable[..., Any]] = None,
        caffeinate_factory: Optional[Callable[[List[str]], Any]] = None,
    ) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.serato_library_dir = (
            Path(serato_library_dir).expanduser().resolve() if serato_library_dir is not None else None
        )
        self._transcribe_fn = transcribe_fn
        self._caffeinate_factory = caffeinate_factory

        self._lock = threading.RLock()
        self._worker_thread: Optional[threading.Thread] = None
        self._caffeinate_proc: Any = None
        self._status: str = "idle"
        self._pause_requested: bool = False
        self._pending_restart: bool = False
        self._current_item_id: Optional[int] = None
        self._current_filename: Optional[str] = None
        self._current_stage: Optional[str] = None
        self._run_started_monotonic: Optional[float] = None
        self._accumulated_elapsed_seconds: float = 0.0
        self._session_durations: List[float] = []

        ensure_vetter_tables(self.db_path)
        self._recover_interrupted_rows()
        atexit.register(self._stop_caffeinate)

    def _recover_interrupted_rows(self) -> None:
        """Reset any rows left in `processing` from an unclean shutdown back to `pending`."""
        with _connect_vetter_db(self.db_path) as conn:
            conn.execute(
                """
                UPDATE vetter_queue
                SET status = 'pending', started_at = NULL
                WHERE status = 'processing'
                """
            )

    def _start_caffeinate(self) -> None:
        with self._lock:
            if self._caffeinate_proc is not None:
                if not hasattr(self._caffeinate_proc, "poll") or self._caffeinate_proc.poll() is None:
                    return
                self._caffeinate_proc = None

            cmd = [str(_CAFFEINATE_BIN), "-i", "-m", "-s", "-w", str(os.getpid())]
            try:
                if self._caffeinate_factory is not None:
                    self._caffeinate_proc = self._caffeinate_factory(cmd)
                elif _CAFFEINATE_BIN.exists():
                    self._caffeinate_proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
            except Exception as exc:
                print(f"[audio_vetter] caffeinate start warning: {exc}")
                self._caffeinate_proc = None

    def _stop_caffeinate(self) -> None:
        with self._lock:
            proc = self._caffeinate_proc
            self._caffeinate_proc = None
        if proc is None:
            return
        try:
            if hasattr(proc, "poll") and proc.poll() is not None:
                return
            if hasattr(proc, "terminate"):
                proc.terminate()
            if hasattr(proc, "wait"):
                try:
                    proc.wait(timeout=1.5)
                except Exception:
                    if hasattr(proc, "kill"):
                        proc.kill()
        except Exception:
            pass

    def _is_caffeinate_active(self) -> bool:
        with self._lock:
            proc = self._caffeinate_proc
        if proc is None:
            return False
        if hasattr(proc, "poll"):
            try:
                return proc.poll() is None
            except Exception:
                return False
        return getattr(proc, "returncode", None) is None

    def _load_settings(self) -> Dict[str, Any]:
        settings = dict(DEFAULT_SETTINGS)
        with _connect_vetter_db(self.db_path) as conn:
            rows = conn.execute("SELECT key, value FROM vetter_settings").fetchall()
        raw_map = {str(r["key"]): r["value"] for r in rows}

        if "clarity_threshold" in raw_map:
            try:
                val = json.loads(raw_map["clarity_threshold"])
            except Exception:
                val = raw_map["clarity_threshold"]
            try:
                settings["clarity_threshold"] = max(50, min(99, int(round(float(val)))))
            except (ValueError, TypeError):
                pass

        if "processing_mode" in raw_map:
            try:
                val = json.loads(raw_map["processing_mode"])
            except Exception:
                val = raw_map["processing_mode"]
            settings["processing_mode"] = "deep" if str(val).strip().lower() == "deep" else "fast"

        for bool_key in (
            "prevent_sleep",
            "rescan_already_vetted",
            "custom_list_enabled",
            "auto_escalate_deep",
        ):
            if bool_key in raw_map:
                try:
                    val = json.loads(raw_map[bool_key])
                except Exception:
                    val = raw_map[bool_key]
                settings[bool_key] = _coerce_bool(val, settings[bool_key])

        return settings

    def update_settings(self, updates: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Validate, clamp, and persist updates to `vetter_settings`."""
        updates = updates or {}
        current = self._load_settings()
        next_vals: Dict[str, Any] = {}

        if "clarity_threshold" in updates and updates["clarity_threshold"] is not None:
            try:
                next_vals["clarity_threshold"] = max(50, min(99, int(round(float(updates["clarity_threshold"])))))
            except (ValueError, TypeError):
                pass

        if "processing_mode" in updates and updates["processing_mode"] is not None:
            mode_s = str(updates["processing_mode"]).strip().lower()
            next_vals["processing_mode"] = "deep" if mode_s == "deep" else "fast"

        for bool_key in (
            "prevent_sleep",
            "rescan_already_vetted",
            "custom_list_enabled",
            "auto_escalate_deep",
        ):
            if bool_key in updates and updates[bool_key] is not None:
                next_vals[bool_key] = _coerce_bool(updates[bool_key], current[bool_key])

        if next_vals:
            with _connect_vetter_db(self.db_path) as conn:
                for k, v in next_vals.items():
                    conn.execute(
                        """
                        INSERT INTO vetter_settings (key, value, updated_at)
                        VALUES (?, ?, CURRENT_TIMESTAMP)
                        ON CONFLICT(key) DO UPDATE SET
                            value = excluded.value,
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        (k, json.dumps(v)),
                    )

        merged = self._load_settings()
        with self._lock:
            if self._status == "running":
                if merged["prevent_sleep"]:
                    self._start_caffeinate()
                else:
                    self._stop_caffeinate()

        state = self.get_state()
        return {**state, "state": state}

    def add_custom_word(self, word: str) -> Dict[str, Any]:
        """Add a custom blocklist term with Immutable System Core Duplicate Guard."""
        norm = str(word or "").strip().lower()
        if not norm:
            return {
                "ok": False,
                "code": "empty_word",
                "error": "Word cannot be empty",
                "state": self.get_state(),
            }
        if norm in SYSTEM_CORE_BLOCKLIST_SET:
            return {
                "ok": False,
                "code": "in_system_core",
                "error": "Already covered by System Core Blocklist",
                "state": self.get_state(),
            }

        with _connect_vetter_db(self.db_path) as conn:
            existing = conn.execute(
                "SELECT id, word, created_at FROM custom_vetter_words WHERE LOWER(word) = LOWER(?) LIMIT 1",
                (norm,),
            ).fetchone()
            if existing:
                return {
                    "ok": False,
                    "code": "already_exists",
                    "error": f"'{norm}' is already in your Custom Blocklist",
                    "word": {
                        "id": int(existing["id"]),
                        "word": str(existing["word"]),
                        "created_at": str(existing["created_at"]),
                    },
                    "state": self.get_state(),
                }
            cur = conn.execute(
                "INSERT INTO custom_vetter_words (word) VALUES (?)",
                (norm,),
            )
            row = conn.execute(
                "SELECT id, word, created_at FROM custom_vetter_words WHERE id = ?",
                (int(cur.lastrowid),),
            ).fetchone()

        return {
            "ok": True,
            "word": {
                "id": int(row["id"]),
                "word": str(row["word"]),
                "created_at": str(row["created_at"]),
            },
            "state": self.get_state(),
        }

    def remove_custom_word(
        self,
        word_id: Optional[int] = None,
        word: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Remove a word from `custom_vetter_words` by ID or normalized word."""
        deleted = 0
        with _connect_vetter_db(self.db_path) as conn:
            if word_id is not None:
                cur = conn.execute("DELETE FROM custom_vetter_words WHERE id = ?", (int(word_id),))
                deleted = cur.rowcount or 0
            elif word:
                cur = conn.execute(
                    "DELETE FROM custom_vetter_words WHERE LOWER(word) = LOWER(?)",
                    (str(word).strip(),),
                )
                deleted = cur.rowcount or 0

        if deleted == 0:
            return {
                "ok": False,
                "code": "not_found",
                "error": "Custom blocklist word not found",
                "state": self.get_state(),
            }
        return {"ok": True, "state": self.get_state()}

    def enqueue(
        self,
        filepaths: Optional[List[str]] = None,
        track_ids: Optional[List[int]] = None,
        dropped_files: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Enqueue local audio files, folders, library `track_ids`, or Finder `dropped_files`.
        Filters out cloud streaming sources and returns a structured enqueue summary + full state.
        """
        settings = self._load_settings()
        candidates: List[Tuple[Path, Optional[int], Optional[str], Optional[str]]] = []
        ignored_streaming_names: List[str] = []

        with _connect_vetter_db(self.db_path) as conn:
            if track_ids:
                clean_ids = [int(tid) for tid in track_ids if tid is not None]
                if clean_ids:
                    placeholders = ",".join("?" for _ in clean_ids)
                    rows = conn.execute(
                        f"SELECT id, filepath, title, artist, source_type FROM tracks WHERE id IN ({placeholders})",
                        clean_ids,
                    ).fetchall()
                    for r in rows:
                        fp_raw = str(r["filepath"] or "").strip()
                        if r["source_type"] == "streaming" or _is_streaming_source(fp_raw):
                            title_lbl = str(r["title"] or fp_raw).strip()
                            artist_lbl = str(r["artist"] or "").strip()
                            display = f"{artist_lbl} - {title_lbl}" if artist_lbl and artist_lbl != "Unknown Artist" else title_lbl
                            ignored_streaming_names.append(display)
                            continue
                        p = Path(fp_raw).expanduser().resolve()
                        candidates.append((p, int(r["id"]), r["title"], r["artist"]))

            if filepaths:
                for raw in filepaths:
                    raw_s = str(raw or "").strip()
                    if not raw_s:
                        continue
                    if _is_streaming_source(raw_s):
                        ignored_streaming_names.append(raw_s)
                        continue
                    p = _normalize_local_uri_or_path(raw_s)
                    if p.is_dir():
                        for child in sorted(p.rglob("*")):
                            if (
                                child.is_file()
                                and not child.name.startswith(".")
                                and child.suffix.lower() in AUDIO_EXTENSIONS
                            ):
                                candidates.append((child.resolve(), None, None, None))
                    elif p.is_file():
                        if p.suffix.lower() in AUDIO_EXTENSIONS:
                            candidates.append((p.resolve(), None, None, None))
                    elif p.suffix.lower() in AUDIO_EXTENSIONS:
                        candidates.append((p.resolve(), None, None, None))

            if dropped_files:
                for entry in dropped_files:
                    if not isinstance(entry, dict):
                        continue
                    fp_opt = entry.get("filepath") or entry.get("path")
                    if fp_opt:
                        fp_s = str(fp_opt).strip()
                        if _is_streaming_source(fp_s):
                            ignored_streaming_names.append(fp_s)
                            continue
                        p = _normalize_local_uri_or_path(fp_s)
                        if p.is_dir():
                            for child in sorted(p.rglob("*")):
                                if (
                                    child.is_file()
                                    and not child.name.startswith(".")
                                    and child.suffix.lower() in AUDIO_EXTENSIONS
                                ):
                                    candidates.append((child.resolve(), None, None, None))
                        elif p.suffix.lower() in AUDIO_EXTENSIONS:
                            candidates.append((p.resolve(), None, None, None))
                        continue

                    fname = str(entry.get("filename") or "").strip()
                    if not fname:
                        continue
                    raw_size = entry.get("file_size")
                    try:
                        fsize = int(raw_size) if raw_size is not None else None
                    except (ValueError, TypeError):
                        fsize = None
                    found_path, found_tid, stream_lbl = _lookup_dropped_file_on_disk(fname, fsize, conn)
                    if stream_lbl:
                        ignored_streaming_names.append(stream_lbl)
                    elif found_path is not None:
                        candidates.append((found_path, found_tid, None, None))

            added_count = 0
            already_queued_count = 0
            seen_batch: set[str] = set()

            for cand_path, cand_tid, hint_title, hint_artist in candidates:
                fp_str = str(cand_path)
                if fp_str in seen_batch:
                    already_queued_count += 1
                    continue
                seen_batch.add(fp_str)

                existing_q = conn.execute(
                    "SELECT id, status, result_tag FROM vetter_queue WHERE filepath = ? LIMIT 1",
                    (fp_str,),
                ).fetchone()
                requeue_id: Optional[int] = None
                if existing_q is not None:
                    ex_status = str(existing_q["status"] or "")
                    ex_tag = existing_q["result_tag"]
                    should_requeue = (
                        ex_status == "error"
                        or (
                            ex_status == "done"
                            and (
                                ex_tag in ("[Clean-P]", "[Unverified]", None)
                                or bool(settings["rescan_already_vetted"])
                            )
                        )
                    )
                    if not should_requeue:
                        already_queued_count += 1
                        continue
                    requeue_id = int(existing_q["id"])

                tr_row = None
                if cand_tid is None:
                    tr_row = conn.execute(
                        "SELECT id, title, artist, source_type FROM tracks WHERE filepath = ? LIMIT 1",
                        (fp_str,),
                    ).fetchone()
                    if tr_row is not None:
                        if tr_row["source_type"] == "streaming":
                            ignored_streaming_names.append(str(tr_row["title"] or cand_path.name))
                            continue
                        cand_tid = int(tr_row["id"])
                        hint_title = hint_title or tr_row["title"]
                        hint_artist = hint_artist or tr_row["artist"]

                meta_title = None
                meta_artist = None
                if cand_path.is_file():
                    meta = extract_track_metadata(cand_path)
                    meta_title = meta.title
                    meta_artist = meta.artist

                if meta_title and meta_title != cand_path.stem:
                    orig_title = meta_title
                else:
                    orig_title = str(hint_title or meta_title or cand_path.stem).strip() or cand_path.stem

                if meta_artist and meta_artist != "Unknown Artist":
                    artist_val = meta_artist
                else:
                    artist_val = str(hint_artist or meta_artist or "Unknown Artist").strip() or "Unknown Artist"

                if requeue_id is not None:
                    conn.execute(
                        """
                        UPDATE vetter_queue
                        SET track_id = ?,
                            filename = ?,
                            original_title = ?,
                            artist = ?,
                            status = 'pending',
                            processing_mode = ?,
                            new_title = NULL,
                            result_tag = NULL,
                            clarity_pct = NULL,
                            matched_words_json = '[]',
                            decision_reason = NULL,
                            manual_override = 0,
                            error_message = NULL,
                            duration_ms = NULL,
                            started_at = NULL,
                            completed_at = NULL
                        WHERE id = ?
                        """,
                        (
                            cand_tid,
                            cand_path.name,
                            orig_title,
                            artist_val,
                            settings["processing_mode"],
                            requeue_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO vetter_queue (
                            track_id, filepath, filename, original_title, artist, status, processing_mode
                        ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
                        """,
                        (
                            cand_tid,
                            fp_str,
                            cand_path.name,
                            orig_title,
                            artist_val,
                            settings["processing_mode"],
                        ),
                    )
                added_count += 1

        ignored_count = len(ignored_streaming_names)
        notice: Optional[str] = None
        if ignored_count > 0:
            notice = (
                f"Ignored {ignored_count} cloud streaming track(s) "
                "(Audio Vetter only scans local audio files on disk)."
            )

        return {
            "ok": True,
            "added_count": added_count,
            "already_queued_count": already_queued_count,
            "ignored_streaming_count": ignored_count,
            "ignored_streaming_names": ignored_streaming_names,
            "notice": notice,
            "state": self.get_state(),
        }

    def start(self, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Apply optional settings overrides and start processing pending queue items."""
        if overrides:
            self.update_settings(overrides)

        settings = self._load_settings()
        with _connect_vetter_db(self.db_path) as conn:
            pending_cnt = int(
                conn.execute("SELECT COUNT(*) FROM vetter_queue WHERE status = 'pending'").fetchone()[0]
            )
            if pending_cnt == 0 and settings["rescan_already_vetted"]:
                conn.execute(
                    """
                    UPDATE vetter_queue
                    SET status = 'pending',
                        processing_mode = ?,
                        new_title = NULL,
                        result_tag = NULL,
                        clarity_pct = NULL,
                        matched_words_json = '[]',
                        decision_reason = NULL,
                        manual_override = 0,
                        error_message = NULL,
                        duration_ms = NULL,
                        started_at = NULL,
                        completed_at = NULL
                    WHERE status IN ('done', 'error')
                    """,
                    (settings["processing_mode"],),
                )
                pending_cnt = int(
                    conn.execute("SELECT COUNT(*) FROM vetter_queue WHERE status = 'pending'").fetchone()[0]
                )

        if pending_cnt == 0:
            with self._lock:
                if self._worker_thread is None or not self._worker_thread.is_alive():
                    self._status = "idle"
                    self._stop_caffeinate()
            state = self.get_state()
            return {**state, "state": state}

        with self._lock:
            self._pause_requested = False
            self._status = "running"
            self._accumulated_elapsed_seconds = 0.0
            self._run_started_monotonic = time.monotonic()
            self._session_durations = []
            if settings["prevent_sleep"]:
                self._start_caffeinate()
            else:
                self._stop_caffeinate()
            self._ensure_worker_started_locked()

        state = self.get_state()
        return {**state, "state": state}

    def pause(self) -> Dict[str, Any]:
        """Request graceful pause after current in-flight item completes and stop caffeinate."""
        with self._lock:
            if self._status == "running":
                if self._run_started_monotonic is not None:
                    self._accumulated_elapsed_seconds += time.monotonic() - self._run_started_monotonic
                    self._run_started_monotonic = None
                self._pause_requested = True
                self._status = "paused"
            self._stop_caffeinate()
        state = self.get_state()
        return {**state, "state": state}

    def resume(self) -> Dict[str, Any]:
        """Resume processing remaining pending items."""
        settings = self._load_settings()
        with _connect_vetter_db(self.db_path) as conn:
            pending_cnt = int(
                conn.execute("SELECT COUNT(*) FROM vetter_queue WHERE status = 'pending'").fetchone()[0]
            )

        with self._lock:
            if pending_cnt == 0:
                self._pause_requested = False
                self._status = "idle"
                self._stop_caffeinate()
                state = self.get_state()
                return {**state, "state": state}

            self._pause_requested = False
            self._status = "running"
            if self._run_started_monotonic is None:
                self._run_started_monotonic = time.monotonic()
            if settings["prevent_sleep"]:
                self._start_caffeinate()
            else:
                self._stop_caffeinate()
            self._ensure_worker_started_locked()

        state = self.get_state()
        return {**state, "state": state}

    def _ensure_worker_started_locked(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._pending_restart = True
            return
        self._pending_restart = False
        self._worker_thread = threading.Thread(
            target=self._worker_loop,
            name="crateforge-audio-vetter",
            daemon=True,
        )
        self._worker_thread.start()

    def _invoke_transcribe(
        self,
        filepath: Path,
        processing_mode: str,
        stage_callback: Optional[Callable[[str], None]] = None,
        vad_filter: bool = True,
    ) -> Tuple[List[Any], str]:
        if self._transcribe_fn is None:
            sig = inspect.signature(transcribe_audio_file)
            params = list(sig.parameters.values())
            accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
            has_vad_kw = any(
                p.name == "vad_filter"
                and p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
                for p in params
            )
            if accepts_kwargs or has_vad_kw:
                return transcribe_audio_file(
                    filepath,
                    mode=processing_mode,
                    stage_callback=stage_callback,
                    vad_filter=vad_filter,
                )
            return transcribe_audio_file(
                filepath,
                mode=processing_mode,
                stage_callback=stage_callback,
            )

        sig = inspect.signature(self._transcribe_fn)
        params = list(sig.parameters.values())
        accepts_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
        accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
        has_stage_kw = any(
            p.name == "stage_callback"
            and p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
            for p in params
        )
        has_vad_kw = any(
            p.name == "vad_filter"
            and p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
            for p in params
        )
        pos_params = [
            p
            for p in params
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        kwargs: Dict[str, Any] = {}
        if stage_callback is not None and (accepts_kwargs or has_stage_kw):
            kwargs["stage_callback"] = stage_callback
        if accepts_kwargs or has_vad_kw:
            kwargs["vad_filter"] = vad_filter

        if accepts_varargs or len(pos_params) >= 2:
            raw = self._transcribe_fn(filepath, processing_mode, **kwargs)
        else:
            raw = self._transcribe_fn(filepath, **kwargs)

        if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[1], str):
            return list(raw[0]), raw[1]
        return list(raw), "custom"

    def _worker_loop(self) -> None:
        while True:
            with self._lock:
                if self._pause_requested:
                    if self._pending_restart:
                        self._pending_restart = False
                    else:
                        self._status = "paused"
                        self._current_item_id = None
                        self._current_filename = None
                        self._current_stage = None
                        self._stop_caffeinate()
                        self._worker_thread = None
                        return

            row = None
            with _connect_vetter_db(self.db_path) as conn:
                row = conn.execute(
                    "SELECT * FROM vetter_queue WHERE status = 'pending' ORDER BY id ASC LIMIT 1"
                ).fetchone()
                if row is not None:
                    settings = self._load_settings()
                    conn.execute(
                        """
                        UPDATE vetter_queue
                        SET status = 'processing',
                            processing_mode = ?,
                            started_at = CURRENT_TIMESTAMP,
                            error_message = NULL
                        WHERE id = ?
                        """,
                        (settings["processing_mode"], int(row["id"])),
                    )
                    custom_rows = conn.execute(
                        "SELECT word FROM custom_vetter_words ORDER BY id ASC"
                    ).fetchall()
                    custom_words = [str(cr["word"]) for cr in custom_rows]
                else:
                    settings = {}
                    custom_words = []

            if row is None:
                with self._lock:
                    if self._pending_restart:
                        self._pending_restart = False
                        continue
                    if self._run_started_monotonic is not None:
                        self._accumulated_elapsed_seconds += time.monotonic() - self._run_started_monotonic
                        self._run_started_monotonic = None
                    self._status = "idle"
                    self._current_item_id = None
                    self._current_filename = None
                    self._current_stage = None
                    self._stop_caffeinate()
                    self._worker_thread = None
                    return

            qid = int(row["id"])
            track_id = int(row["track_id"]) if row["track_id"] is not None else None
            fp_path = Path(str(row["filepath"]))
            filename = str(row["filename"])
            orig_title = str(row["original_title"])
            mode = str(settings.get("processing_mode", "fast"))

            with self._lock:
                self._current_item_id = qid
                self._current_filename = filename
                self._current_stage = "precheck"

            item_t0 = time.monotonic()
            try:
                skip_tag = check_skip_protection(orig_title, bool(settings["rescan_already_vetted"]))
                if skip_tag is not None:
                    new_title = apply_safety_tag_to_title(orig_title, skip_tag)
                    if new_title != orig_title:
                        with self._lock:
                            self._current_stage = "writing_tags"
                        persist_vetted_title(
                            fp_path,
                            new_title,
                            track_id=track_id,
                            db_path=self.db_path,
                            serato_library_dir=self.serato_library_dir,
                        )
                    dur_ms = int(round((time.monotonic() - item_t0) * 1000))
                    with _connect_vetter_db(self.db_path) as conn:
                        conn.execute(
                            """
                            UPDATE vetter_queue
                            SET status = 'done',
                                new_title = ?,
                                result_tag = ?,
                                clarity_pct = NULL,
                                matched_words_json = '[]',
                                decision_reason = 'skip_protection',
                                manual_override = 0,
                                error_message = NULL,
                                duration_ms = ?,
                                completed_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (new_title, skip_tag, dur_ms, qid),
                        )
                    continue

                precheck = check_record_pool_precheck(filename, orig_title)
                if precheck is not None:
                    pre_tag, matched_lbl = precheck
                    new_title = apply_safety_tag_to_title(orig_title, pre_tag)
                    with self._lock:
                        self._current_stage = "writing_tags"
                    persist_vetted_title(
                        fp_path,
                        new_title,
                        track_id=track_id,
                        db_path=self.db_path,
                        serato_library_dir=self.serato_library_dir,
                    )
                    dur_ms = int(round((time.monotonic() - item_t0) * 1000))
                    with _connect_vetter_db(self.db_path) as conn:
                        conn.execute(
                            """
                            UPDATE vetter_queue
                            SET status = 'done',
                                new_title = ?,
                                result_tag = ?,
                                clarity_pct = NULL,
                                matched_words_json = '[]',
                                decision_reason = ?,
                                manual_override = 0,
                                error_message = NULL,
                                duration_ms = ?,
                                completed_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (new_title, pre_tag, f"record_pool_precheck:{matched_lbl}", dur_ms, qid),
                        )
                    continue

                if not fp_path.is_file():
                    raise FileNotFoundError(f"Audio file not found: {fp_path}")

                def _set_stage(st: str) -> None:
                    with self._lock:
                        self._current_stage = st

                if self._transcribe_fn is None:
                    if _WHISPER_MODEL is None:
                        _set_stage(
                            "loading_model" if is_whisper_model_cached() else "downloading_model"
                        )
                        _get_whisper_model()
                    if (
                        mode == "deep"
                        and importlib.util.find_spec("demucs") is not None
                        and _DEMUCS_MODEL is None
                    ):
                        _set_stage(
                            "loading_demucs" if is_demucs_model_cached() else "downloading_demucs"
                        )
                        try:
                            _get_demucs_model()
                        except Exception:
                            pass
                    # Reset per-track timing after one-time model download/load warmup.
                    item_t0 = time.monotonic()

                _set_stage("isolating_vocals" if mode == "deep" else "transcribing")

                effective_mode = mode
                segments, _engine = self._invoke_transcribe(
                    fp_path,
                    mode,
                    stage_callback=_set_stage,
                    vad_filter=True,
                )

                _set_stage("scanning_profanity")

                scan_res = scan_segments_for_profanity_and_clarity(
                    segments,
                    active_custom_words=custom_words,
                    custom_list_enabled=bool(settings["custom_list_enabled"]),
                )
                result_tag, reason = determine_safety_tag(
                    has_vocals=bool(scan_res["has_vocals"]),
                    clarity_pct=float(scan_res["clarity_pct"]),
                    matches=scan_res["matches"],
                    clarity_threshold=int(settings["clarity_threshold"]),
                )

                if mode == "fast":
                    track_duration = _get_audio_duration_seconds(fp_path)
                    if _should_retry_without_vad(scan_res, result_tag, track_duration):
                        _set_stage("retrying_no_vad")
                        t2_segments, _t2_engine = self._invoke_transcribe(
                            fp_path,
                            "fast",
                            stage_callback=_set_stage,
                            vad_filter=False,
                        )
                        _set_stage("scanning_profanity")
                        t2_scan = scan_segments_for_profanity_and_clarity(
                            t2_segments,
                            active_custom_words=custom_words,
                            custom_list_enabled=bool(settings["custom_list_enabled"]),
                        )
                        t2_tag, t2_reason = determine_safety_tag(
                            has_vocals=bool(t2_scan["has_vocals"]),
                            clarity_pct=float(t2_scan["clarity_pct"]),
                            matches=t2_scan["matches"],
                            clarity_threshold=int(settings["clarity_threshold"]),
                        )
                        if t2_tag == "[Dirty]" or (
                            t2_scan["has_vocals"]
                            and (
                                not scan_res["has_vocals"]
                                or int(t2_scan.get("word_count", 0))
                                > int(scan_res.get("word_count", 0))
                            )
                        ):
                            scan_res = t2_scan
                            result_tag = t2_tag
                            reason = t2_reason
                            effective_mode = "fast_no_vad"

                    if bool(settings.get("auto_escalate_deep", True)) and result_tag == "[Unverified]":
                        if (
                            self._transcribe_fn is None
                            and importlib.util.find_spec("demucs") is not None
                            and _DEMUCS_MODEL is None
                        ):
                            warmup_t0 = time.monotonic()
                            _set_stage(
                                "loading_demucs" if is_demucs_model_cached() else "downloading_demucs"
                            )
                            try:
                                _get_demucs_model()
                            except Exception:
                                pass
                            item_t0 += time.monotonic() - warmup_t0

                        _set_stage("escalating_deep")
                        t3_segments, _t3_engine = self._invoke_transcribe(
                            fp_path,
                            "deep",
                            stage_callback=_set_stage,
                            vad_filter=True,
                        )
                        _set_stage("scanning_profanity")
                        t3_scan = scan_segments_for_profanity_and_clarity(
                            t3_segments,
                            active_custom_words=custom_words,
                            custom_list_enabled=bool(settings["custom_list_enabled"]),
                        )
                        t3_tag, t3_reason = determine_safety_tag(
                            has_vocals=bool(t3_scan["has_vocals"]),
                            clarity_pct=float(t3_scan["clarity_pct"]),
                            matches=t3_scan["matches"],
                            clarity_threshold=int(settings["clarity_threshold"]),
                        )
                        scan_res = t3_scan
                        result_tag = t3_tag
                        reason = t3_reason
                        effective_mode = "deep_auto"

                new_title = apply_safety_tag_to_title(orig_title, result_tag)

                with self._lock:
                    self._current_stage = "writing_tags"

                persist_vetted_title(
                    fp_path,
                    new_title,
                    track_id=track_id,
                    db_path=self.db_path,
                    serato_library_dir=self.serato_library_dir,
                )

                elapsed_item = time.monotonic() - item_t0
                dur_ms = int(round(elapsed_item * 1000))
                with _connect_vetter_db(self.db_path) as conn:
                    conn.execute(
                        """
                        UPDATE vetter_queue
                        SET status = 'done',
                            processing_mode = ?,
                            new_title = ?,
                            result_tag = ?,
                            clarity_pct = ?,
                            matched_words_json = ?,
                            decision_reason = ?,
                            manual_override = 0,
                            error_message = NULL,
                            duration_ms = ?,
                            completed_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (
                            effective_mode,
                            new_title,
                            result_tag,
                            float(scan_res["clarity_pct"]),
                            json.dumps(scan_res["matches"]),
                            reason,
                            dur_ms,
                            qid,
                        ),
                    )
                with self._lock:
                    self._session_durations.append(elapsed_item)

            except Exception as exc:
                dur_ms = int(round((time.monotonic() - item_t0) * 1000))
                with _connect_vetter_db(self.db_path) as conn:
                    conn.execute(
                        """
                        UPDATE vetter_queue
                        SET status = 'error',
                            error_message = ?,
                            duration_ms = ?,
                            completed_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (str(exc), dur_ms, qid),
                    )
            finally:
                with self._lock:
                    if self._pause_requested:
                        self._current_item_id = None
                        self._current_filename = None
                        self._current_stage = None

    def override_item_tag(self, queue_id: int, target_tag: str) -> Dict[str, Any]:
        """Manually override an item's safety tag and persist immediately to file, DB & Serato."""
        canonical = _CANONICAL_TAG_MAP.get(str(target_tag or "").strip().lower())
        if not canonical:
            raise ValueError(f"Invalid target_tag '{target_tag}'. Expected one of {VALID_SAFETY_TAGS}.")

        with _connect_vetter_db(self.db_path) as conn:
            row = conn.execute("SELECT * FROM vetter_queue WHERE id = ? LIMIT 1", (int(queue_id),)).fetchone()
        if row is None:
            raise ValueError(f"Queue item {queue_id} not found.")

        base_title = str(row["new_title"] or row["original_title"])
        new_title = apply_safety_tag_to_title(base_title, canonical)
        track_id = int(row["track_id"]) if row["track_id"] is not None else None
        persist_vetted_title(
            str(row["filepath"]),
            new_title,
            track_id=track_id,
            db_path=self.db_path,
            serato_library_dir=self.serato_library_dir,
        )

        with _connect_vetter_db(self.db_path) as conn:
            conn.execute(
                """
                UPDATE vetter_queue
                SET status = 'done',
                    new_title = ?,
                    result_tag = ?,
                    decision_reason = 'manual_override',
                    manual_override = 1,
                    error_message = NULL,
                    completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP)
                WHERE id = ?
                """,
                (new_title, canonical, int(queue_id)),
            )

        state = self.get_state()
        item = next((q for q in state["queue"] if q["id"] == int(queue_id)), None)
        return {**state, "item": item, "state": state}

    def remove_items(
        self,
        queue_ids: Optional[List[int]] = None,
        scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Remove or requeue items in `vetter_queue` (`completed`, `all`, `requeue_review`, `retry_errors`)."""
        clean_ids = [int(qid) for qid in queue_ids if qid is not None] if queue_ids else []
        scope_norm = str(scope).strip().lower() if scope else None

        with _connect_vetter_db(self.db_path) as conn:
            if scope_norm == "completed":
                conn.execute("DELETE FROM vetter_queue WHERE status = 'done'")
            elif scope_norm == "all":
                conn.execute("DELETE FROM vetter_queue WHERE status != 'processing'")
            elif scope_norm == "requeue_review":
                if clean_ids:
                    placeholders = ",".join("?" for _ in clean_ids)
                    conn.execute(
                        f"""
                        UPDATE vetter_queue
                        SET status = 'pending',
                            new_title = NULL,
                            result_tag = NULL,
                            clarity_pct = NULL,
                            matched_words_json = '[]',
                            decision_reason = NULL,
                            manual_override = 0,
                            error_message = NULL,
                            duration_ms = NULL,
                            started_at = NULL,
                            completed_at = NULL
                        WHERE id IN ({placeholders}) AND status != 'processing'
                        """,
                        clean_ids,
                    )
                else:
                    conn.execute(
                        """
                        UPDATE vetter_queue
                        SET status = 'pending',
                            new_title = NULL,
                            result_tag = NULL,
                            clarity_pct = NULL,
                            matched_words_json = '[]',
                            decision_reason = NULL,
                            manual_override = 0,
                            error_message = NULL,
                            duration_ms = NULL,
                            started_at = NULL,
                            completed_at = NULL
                        WHERE status = 'done' AND result_tag IN ('[Clean-P]', '[Unverified]')
                        """
                    )
            elif scope_norm == "retry_errors":
                if clean_ids:
                    placeholders = ",".join("?" for _ in clean_ids)
                    conn.execute(
                        f"""
                        UPDATE vetter_queue
                        SET status = 'pending',
                            error_message = NULL,
                            duration_ms = NULL,
                            started_at = NULL,
                            completed_at = NULL
                        WHERE id IN ({placeholders}) AND status = 'error'
                        """,
                        clean_ids,
                    )
                else:
                    conn.execute(
                        """
                        UPDATE vetter_queue
                        SET status = 'pending',
                            error_message = NULL,
                            duration_ms = NULL,
                            started_at = NULL,
                            completed_at = NULL
                        WHERE status = 'error'
                        """
                    )
            elif clean_ids:
                placeholders = ",".join("?" for _ in clean_ids)
                conn.execute(
                    f"DELETE FROM vetter_queue WHERE id IN ({placeholders}) AND status != 'processing'",
                    clean_ids,
                )

        state = self.get_state()
        return {**state, "state": state}

    def get_state(self) -> Dict[str, Any]:
        """Return full `VetterStateResponse` snapshot for UI polling and tests."""
        settings = self._load_settings()

        with _connect_vetter_db(self.db_path) as conn:
            queue_rows = conn.execute(
                "SELECT * FROM vetter_queue ORDER BY id ASC"
            ).fetchall()
            custom_rows = conn.execute(
                "SELECT id, word, created_at FROM custom_vetter_words ORDER BY id ASC"
            ).fetchall()

        queue_items: List[Dict[str, Any]] = []
        completed_count = 0
        pending_count = 0
        processing_count = 0
        error_count = 0
        tag_counts: Dict[str, int] = {tag: 0 for tag in VALID_SAFETY_TAGS}
        db_durations_sec: List[float] = []

        for r in queue_rows:
            st = str(r["status"])
            if st == "done":
                completed_count += 1
            elif st == "pending":
                pending_count += 1
            elif st == "processing":
                processing_count += 1
            elif st == "error":
                error_count += 1

            rtag = r["result_tag"]
            if rtag in tag_counts:
                tag_counts[str(rtag)] += 1

            dur_ms = int(r["duration_ms"]) if r["duration_ms"] is not None else None
            if st == "done" and dur_ms is not None and dur_ms > 0 and r["decision_reason"] not in ("skip_protection",):
                db_durations_sec.append(dur_ms / 1000.0)

            try:
                matched_words = json.loads(r["matched_words_json"] or "[]")
            except Exception:
                matched_words = []

            queue_items.append(
                {
                    "id": int(r["id"]),
                    "track_id": int(r["track_id"]) if r["track_id"] is not None else None,
                    "filepath": str(r["filepath"]),
                    "filename": str(r["filename"]),
                    "original_title": str(r["original_title"]),
                    "new_title": str(r["new_title"]) if r["new_title"] is not None else None,
                    "artist": str(r["artist"] or "Unknown Artist"),
                    "status": st,
                    "processing_mode": str(r["processing_mode"] or "fast"),
                    "result_tag": str(rtag) if rtag is not None else None,
                    "clarity_pct": float(r["clarity_pct"]) if r["clarity_pct"] is not None else None,
                    "matched_words": matched_words,
                    "decision_reason": str(r["decision_reason"]) if r["decision_reason"] is not None else None,
                    "manual_override": bool(r["manual_override"]),
                    "error_message": str(r["error_message"]) if r["error_message"] is not None else None,
                    "duration_ms": dur_ms,
                    "added_at": str(r["added_at"]),
                    "started_at": str(r["started_at"]) if r["started_at"] is not None else None,
                    "completed_at": str(r["completed_at"]) if r["completed_at"] is not None else None,
                }
            )

        total_count = len(queue_items)
        progress_pct = (
            round(((completed_count + error_count) / total_count) * 100.0, 1)
            if total_count > 0
            else 0.0
        )

        with self._lock:
            status_val = self._status
            cur_id = self._current_item_id
            cur_fname = self._current_filename
            cur_stage = self._current_stage
            elapsed = self._accumulated_elapsed_seconds
            if self._run_started_monotonic is not None and status_val == "running":
                elapsed += time.monotonic() - self._run_started_monotonic
            session_durs = list(self._session_durations)

        durs = session_durs if session_durs else db_durations_sec
        avg_track_seconds = round(sum(durs) / len(durs), 2) if durs else None
        remaining = pending_count + processing_count
        eta_seconds = (
            round(avg_track_seconds * remaining, 1)
            if (avg_track_seconds is not None and remaining > 0 and status_val in ("running", "paused"))
            else None
        )

        custom_words = [
            {
                "id": int(cr["id"]),
                "word": str(cr["word"]),
                "created_at": str(cr["created_at"]),
            }
            for cr in custom_rows
        ]

        return {
            "ok": True,
            "runner": {
                "status": status_val,
                "current_item_id": cur_id,
                "current_filename": cur_fname,
                "current_stage": cur_stage,
                "caffeinate_active": self._is_caffeinate_active(),
                "elapsed_seconds": round(max(0.0, elapsed), 1),
                "eta_seconds": eta_seconds,
                "avg_track_seconds": avg_track_seconds,
                "completed_count": completed_count,
                "pending_count": pending_count,
                "processing_count": processing_count,
                "error_count": error_count,
                "total_count": total_count,
                "progress_pct": progress_pct,
                "tag_counts": tag_counts,
            },
            "settings": settings,
            "blocklist": {
                "system_core": list(SYSTEM_CORE_BLOCKLIST),
                "system_core_categories": [
                    {"label": str(c["label"]), "words": list(c["words"])}
                    for c in SYSTEM_CORE_BLOCKLIST_CATEGORIES
                ],
                "system_core_count": len(SYSTEM_CORE_BLOCKLIST),
                "custom_words": custom_words,
                "custom_list_enabled": bool(settings["custom_list_enabled"]),
            },
            "capabilities": {
                "faster_whisper_available": importlib.util.find_spec("faster_whisper") is not None,
                "demucs_available": importlib.util.find_spec("demucs") is not None,
                "caffeinate_available": _CAFFEINATE_BIN.exists(),
                "whisper_model_cached": is_whisper_model_cached(),
                "demucs_model_cached": is_demucs_model_cached(),
            },
            "queue": queue_items,
        }


_VETTER_MANAGER_LOCK = threading.Lock()
_VETTER_MANAGER: Optional[VetterBatchManager] = None


def get_vetter_manager(db_path: str | Path = DEFAULT_DB_PATH) -> VetterBatchManager:
    """Return the process-wide singleton `VetterBatchManager` for `db_path`."""
    global _VETTER_MANAGER
    resolved = Path(db_path).expanduser().resolve()
    with _VETTER_MANAGER_LOCK:
        if _VETTER_MANAGER is None or _VETTER_MANAGER.db_path != resolved:
            _VETTER_MANAGER = VetterBatchManager(db_path=resolved)
        return _VETTER_MANAGER
