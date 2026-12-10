# CrateForge — Project Architecture & System Map

**CrateForge** is a local macOS DJ Ingestion & Library Intelligence Engine engineered for Serato DJ Pro crate automation, deterministic genre/sub-genre folder routing, SQLite + 80-D vector metadata tracking, hybrid cloud streaming synchronization, and conversational crate building.

---

## 1. Core Operational Invariants

1. **Sprint-Based Autonomy**: Execution proceeds in strict sequential sprints. Foundational routing, binary `.crate` serialization, and database schemas are verified headlessly before UI integration.
2. **Preservation of Existing Classification Logic**: `engine/serato_vetter.py` is the canonical genre/sub-genre classification engine. CrateForge wraps and routes its output via `engine/vetter_adapter.py` without reinventing its genre-tagging heuristics.
3. **Audio & Metadata Integrity**: Audio data streams are never transcoded, altered, or degraded. Any metadata inspection targets ID3v2 tags via `mutagen` while strictly preserving existing Serato `GEOB` frames (`Serato Markers2`, `Serato BeatGrid`, cue points, loops, Flip data, and key tags).
4. **Native Serato Crate Compatibility**: Nested Serato crates use the `%%` hierarchy delimiter (e.g., `~/Music/_Serato_/Subcrates/House%%Deep House.crate`) and conform strictly to Serato's big-endian UTF-16BE TLV (Tag-Length-Value) binary `.crate` specification.

---

## 2. Workspace Directory Topology

```text
CrateForge/
├── PROJECT_MAP.md                  # System architecture, schemas, and sprint tracker
├── engine/                         # Python 3 virtual environment & classification bridge
│   ├── venv/                       # Isolated Python 3 virtual environment
│   ├── requirements.txt            # Pinned Python dependencies (mutagen, pytest, rich, etc.)
│   ├── serato_vetter.py            # User-supplied genre/sub-genre classification engine (hooked)
│   ├── vetter_adapter.py           # Wrapper connecting serato_vetter.py to file_router & serato_crate
│   └── bridge.py                   # Subprocess JSON CLI + Local HTTP RPC Bridge for Tauri & React UI
├── core/                           # Deterministic routing, crate synthesis & streaming adapters
│   ├── __init__.py
│   ├── file_router.py              # Audio file relocation/symlink + dual .m3u8 playlist generator
│   ├── serato_crate.py             # Native UTF-16BE TLV binary .crate reader/writer
│   ├── crate_synthesizer.py        # Sprint 4: NLP query parser + Camelot harmonic set sequencer
│   ├── streaming_adapter.py        # Sprint 5: Tidal & Beatport catalog ingestion + hybrid crates
│   ├── test_sprint1.py             # Headless verification suite for Sprint 1
│   └── test_sprints_4_5.py         # Headless verification suite for Sprints 4 & 5
├── db/                             # Local SQLite database & 80-D vector memory (Sprint 2)
│   ├── __init__.py
│   ├── schema.sql                  # DDL for library.db (tracks, track_embeddings, crate_exports)
│   ├── vector_memory.py            # 16-D Acoustic/Harmonic + 64-D Textual Semantic embeddings
│   ├── database.py                 # Auto-indexing hook + hybrid vector search manager
│   ├── test_sprint2.py             # Headless verification suite for Sprint 2
│   └── library.db                  # Local SQLite WAL metadata & embedding store
└── app/                            # Tauri (Rust) + React + Tailwind CSS Desktop Shell (Sprints 3–5)
    ├── package.json
    ├── vite.config.ts
    ├── index.html
    ├── src/
    │   ├── main.tsx
    │   ├── index.css               # Hardware dark theme tokens, native <dialog>, responsive tables
    │   ├── App.tsx                 # Studio UI (Dropzone, Tag Review Drawer, AI Crate Synth, Hybrid Sync)
    │   └── lib/bridgeClient.ts     # Hybrid Tauri IPC & HTTP JSON RPC client
    └── src-tauri/
        ├── Cargo.toml
        ├── tauri.conf.json
        └── src/main.rs             # Rust #[tauri::command] bridge to engine/bridge.py
```

---

## 3. Storage & Output Targets

| Target Type | Default macOS Path Pattern | Format / Specification |
| :--- | :--- | :--- |
| **Audio Library Root** | `~/Music/DJ Library/[Primary Genre]/[Sub-Genre]/[Filename]` | Original audio stream (move, symlink, or copy) |
| **Primary Genre Playlist** | `~/Music/DJ Library/[Primary Genre]/[Primary Genre].m3u8` | UTF-8 Extended M3U (`#EXTM3U` / `#EXTINF`) |
| **Sub-Genre Playlist** | `~/Music/DJ Library/[Primary Genre]/[Sub-Genre]/[Sub-Genre].m3u8` | UTF-8 Extended M3U (`#EXTM3U` / `#EXTINF`) |
| **Parent Serato Crate** | `~/Music/_Serato_/Subcrates/[Primary Genre].crate` | Big-Endian Binary TLV (`vrsn`, `ovct`, `otrk` -> `ptrk`) |
| **Sub-Genre Serato Crate** | `~/Music/_Serato_/Subcrates/[Primary Genre]%%[Sub-Genre].crate` | Big-Endian Binary TLV (`vrsn`, `ovct`, `otrk` -> `ptrk`) |
| **AI Conversational Crate** | `~/Music/_Serato_/Subcrates/CrateForge AI%%[Set Name].crate` | Harmonically sequenced local + streaming tracks |
| **Unified Hybrid Crate** | `~/Music/_Serato_/Subcrates/CrateForge Hybrid%%[Crate Name].crate` | Combined local POSIX paths + `tidal://` & `beatport://` URIs |

---

## 4. Data Schemas

### 4.1 SQLite Schema (`db/library.db`)

```sql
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
```

### 4.2 Serato `.crate` Binary TLV Specification (`core/serato_crate.py`)

```text
[vrsn][0x00000038]["1.0/Serato ScratchLive Crate" in UTF-16BE (56 bytes)]
[ovct][Length][tvcn + tvcw column definitions in UTF-16BE] (x7 default columns)
[otrk][Length of ptrk TLV]
  └── [ptrk][Length of path bytes]["Users/.../Music/DJ Library/Genre/SubGenre/Track.mp3" in UTF-16BE]
```

---

## 5. Sprint Roadmap & Status Tracker

| Sprint | Phase Name | Key Deliverables | Status |
| :--- | :--- | :--- | :--- |
| **Sprint 1** | Foundation, File Router & Serato Crate Builder | `PROJECT_MAP.md`, workspace layout, `core/file_router.py`, `core/serato_crate.py`, 3-track headless test pass | ✅ **COMPLETED** |
| **Sprint 2** | Local Database & Vector Memory | `db/library.db`, automatic indexing hook in `file_router.py`, 16-D acoustic + 64-D textual embeddings | ✅ **COMPLETED** |
| **Sprint 3** | Tauri Desktop UI | Tauri + React + Tailwind shell, drag-and-drop ingestion dropzone, native `<dialog>` tag review/override drawer | ✅ **COMPLETED** |
| **Sprint 4** | Conversational Crate Builder | Natural language query parser (`core/crate_synthesizer.py`), Camelot harmonic sequencer, Serato `.crate` export | ✅ **COMPLETED** |
| **Sprint 5** | Streaming Adapter (Tidal & Beatport) | Headless catalog ingestion (`core/streaming_adapter.py`), hybrid local + streaming `.crate` & SQLite sync | ✅ **COMPLETED** |
