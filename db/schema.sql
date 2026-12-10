-- CrateForge SQLite Database Schema (`db/schema.sql`)
-- Target: `db/library.db`

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tracks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filepath TEXT NOT NULL UNIQUE,
    title TEXT,
    artist TEXT,
    bpm REAL,
    musical_key TEXT,
    genre TEXT NOT NULL,
    subgenre TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK (source_type IN ('local', 'streaming')) DEFAULT 'local',
    cloud_id TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_tracks_genre_subgenre ON tracks(genre, subgenre);
CREATE INDEX IF NOT EXISTS idx_tracks_bpm_key ON tracks(bpm, musical_key);
CREATE INDEX IF NOT EXISTS idx_tracks_source_type ON tracks(source_type);
CREATE INDEX IF NOT EXISTS idx_tracks_cloud_id ON tracks(cloud_id);

-- Vector Memory Table storing Acoustic/Harmonic & Textual Semantic Embeddings
CREATE TABLE IF NOT EXISTS track_embeddings (
    track_id INTEGER PRIMARY KEY,
    textual_summary TEXT NOT NULL,
    textual_embedding TEXT NOT NULL,   -- JSON-serialized L2-normalized 64-D float vector
    acoustic_embedding TEXT NOT NULL,  -- JSON-serialized L2-normalized 16-D harmonic/tempo/energy vector
    camelot_code TEXT,
    energy_score REAL NOT NULL DEFAULT 0.5,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE
);

-- Exported Crate History for UI & Conversational Crate Builder auditing
CREATE TABLE IF NOT EXISTS crate_exports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    crate_name TEXT NOT NULL,
    crate_path TEXT NOT NULL,
    query_prompt TEXT,
    track_count INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Persistent Genre & Subgenre Aliases (prevents merged tags from reappearing)
CREATE TABLE IF NOT EXISTS genre_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_genre TEXT NOT NULL,
    source_subgenre TEXT NOT NULL DEFAULT '',
    source_key TEXT NOT NULL UNIQUE,
    target_genre TEXT NOT NULL,
    target_subgenre TEXT NOT NULL DEFAULT '',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_genre_aliases_source_key ON genre_aliases(source_key);
CREATE INDEX IF NOT EXISTS idx_genre_aliases_target ON genre_aliases(target_genre, target_subgenre);

-- Taxonomy Merge History for one-click Undo snapshots
CREATE TABLE IF NOT EXISTS taxonomy_merge_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    merge_mode TEXT NOT NULL,
    sources_json TEXT NOT NULL,
    target_genre TEXT NOT NULL,
    target_subgenre TEXT NOT NULL DEFAULT '',
    preserve_subgenres INTEGER NOT NULL DEFAULT 0,
    affected_tracks_json TEXT NOT NULL,
    previous_aliases_json TEXT NOT NULL,
    previous_taxonomy_json TEXT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    undone INTEGER NOT NULL DEFAULT 0
);

-- Audio Profanity Vetter Queue, Custom Blocklist & Settings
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
