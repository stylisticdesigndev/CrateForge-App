#!/usr/bin/env python3
"""
CrateForge SQLite Database & Vector Memory Manager (`db/database.py`).

Responsibilities:
1. Initialize and manage `db/library.db` using `db/schema.sql`.
2. Automatically hook into `core/file_router.py` via `register_post_route_hook`
   so every routed audio track is indexed into `tracks` and `track_embeddings`.
3. Provide hybrid semantic + acoustic vector search and structured SQL filtering
   for the Conversational Crate Builder (Sprint 4) and Streaming Adapter (Sprint 5).
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from core.file_router import RouteResult, register_post_route_hook, sanitize_folder_name
from db.vector_memory import (
    build_textual_summary,
    compute_acoustic_embedding,
    compute_textual_embedding,
    cosine_similarity,
    get_harmonic_neighbors,
    infer_energy_and_profile,
    normalize_camelot_key,
)

CODE_DB_DIR = Path(__file__).resolve().parent
SCHEMA_SQL_PATH = CODE_DB_DIR / "schema.sql"


def resolve_data_db_dir() -> Path:
    """Resolve the persistent database/config directory for workspace, local app, or fresh Mac installs."""
    env_dir = (os.environ.get("CRATEFORGE_DATA_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    if ".app/Contents/Resources" not in str(CODE_DB_DIR):
        return CODE_DB_DIR

    local_workspace_db = Path.home() / "Documents" / "DJ Music App" / "db"
    if (local_workspace_db / "library.db").exists() or (local_workspace_db / "backup_config.json").exists():
        return local_workspace_db.resolve()

    app_support_db = Path.home() / "Library" / "Application Support" / "CrateForge" / "db"
    app_support_db.mkdir(parents=True, exist_ok=True)
    return app_support_db


DB_DIR = resolve_data_db_dir()
DEFAULT_DB_PATH = DB_DIR / "library.db"

_ACTIVE_DB_PATH: Path = DEFAULT_DB_PATH


@dataclass
class IndexedTrack:
    """Hydrated track record combining `tracks` and `track_embeddings` metadata."""

    id: int
    filepath: str
    title: str
    artist: str
    bpm: Optional[float]
    musical_key: Optional[str]
    camelot_code: Optional[str]
    genre: str
    subgenre: str
    source_type: str
    cloud_id: Optional[str]
    energy_score: float
    textual_summary: str
    created_at: str
    similarity_score: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def get_connection(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL mode and Row factory."""
    resolved = Path(db_path).expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | Path = DEFAULT_DB_PATH) -> Path:
    """Initialize `library.db` schema idempotently from `db/schema.sql`."""
    resolved = Path(db_path).expanduser().resolve()
    schema_sql = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    with get_connection(resolved) as conn:
        conn.executescript(schema_sql)
    return resolved


def upsert_track(
    filepath: str | Path,
    title: str,
    artist: str,
    genre: str,
    subgenre: str,
    bpm: Optional[float] = None,
    musical_key: Optional[str] = None,
    source_type: Literal["local", "streaming"] = "local",
    cloud_id: Optional[str] = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> IndexedTrack:
    """
    Insert or update a track in `tracks` and compute + store its multi-modal
    acoustic and textual embeddings in `track_embeddings`.
    """
    init_db(db_path)
    filepath_str = str(filepath) if "://" in str(filepath) else str(Path(filepath).expanduser().resolve())
    camelot = normalize_camelot_key(musical_key) or musical_key
    energy, _, _, _, _ = infer_energy_and_profile(genre, subgenre, bpm)

    textual_summary = build_textual_summary(
        title=title,
        artist=artist,
        bpm=bpm,
        musical_key=camelot,
        genre=genre,
        subgenre=subgenre,
        source_type=source_type,
    )
    textual_vec = compute_textual_embedding(textual_summary)
    acoustic_vec = compute_acoustic_embedding(
        bpm=bpm,
        musical_key=camelot,
        genre=genre,
        subgenre=subgenre,
    )

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO tracks (
                filepath, title, artist, bpm, musical_key, genre, subgenre, source_type, cloud_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(filepath) DO UPDATE SET
                title = excluded.title,
                artist = excluded.artist,
                bpm = excluded.bpm,
                musical_key = excluded.musical_key,
                genre = excluded.genre,
                subgenre = excluded.subgenre,
                source_type = excluded.source_type,
                cloud_id = excluded.cloud_id
            """,
            (filepath_str, title, artist, bpm, musical_key, genre, subgenre, source_type, cloud_id),
        )

        row = conn.execute("SELECT * FROM tracks WHERE filepath = ?", (filepath_str,)).fetchone()
        track_id = int(row["id"])

        conn.execute(
            """
            INSERT INTO track_embeddings (
                track_id, textual_summary, textual_embedding, acoustic_embedding, camelot_code, energy_score, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(track_id) DO UPDATE SET
                textual_summary = excluded.textual_summary,
                textual_embedding = excluded.textual_embedding,
                acoustic_embedding = excluded.acoustic_embedding,
                camelot_code = excluded.camelot_code,
                energy_score = excluded.energy_score,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                track_id,
                textual_summary,
                json.dumps(textual_vec),
                json.dumps(acoustic_vec),
                camelot,
                energy,
            ),
        )

        return IndexedTrack(
            id=track_id,
            filepath=row["filepath"],
            title=row["title"],
            artist=row["artist"],
            bpm=row["bpm"],
            musical_key=row["musical_key"],
            camelot_code=camelot,
            genre=row["genre"],
            subgenre=row["subgenre"],
            source_type=row["source_type"],
            cloud_id=row["cloud_id"],
            energy_score=energy,
            textual_summary=textual_summary,
            created_at=row["created_at"],
        )


def index_route_result(route_result: RouteResult, db_path: Optional[str | Path] = None) -> IndexedTrack:
    """
    Automatic indexing callback invoked whenever `core.file_router.route_audio_file` completes.
    """
    target_db = Path(db_path) if db_path is not None else _ACTIVE_DB_PATH
    meta = route_result.metadata
    return upsert_track(
        filepath=route_result.target_path,
        title=meta.title,
        artist=meta.artist,
        bpm=meta.bpm,
        musical_key=meta.musical_key,
        genre=route_result.primary_genre,
        subgenre=route_result.subgenre,
        source_type="local",
        cloud_id=None,
        db_path=target_db,
    )


def enable_auto_indexing(db_path: str | Path = DEFAULT_DB_PATH) -> Path:
    """
    Configure the active SQLite database path and register the automatic post-route
    indexing hook with `core.file_router`.
    """
    global _ACTIVE_DB_PATH
    _ACTIVE_DB_PATH = init_db(db_path)
    register_post_route_hook(index_route_result)
    return _ACTIVE_DB_PATH


def list_all_tracks(
    db_path: str | Path = DEFAULT_DB_PATH,
    genre: Optional[str] = None,
    subgenre: Optional[str] = None,
    source_type: Optional[str] = None,
) -> List[IndexedTrack]:
    """Retrieve all indexed tracks with optional structured filters."""
    init_db(db_path)
    clauses: List[str] = []
    params: List[Any] = []

    if genre:
        clauses.append("LOWER(t.genre) = LOWER(?)")
        params.append(genre)
    if subgenre:
        clauses.append("LOWER(t.subgenre) = LOWER(?)")
        params.append(subgenre)
    if source_type:
        clauses.append("t.source_type = ?")
        params.append(source_type)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT
            t.id, t.filepath, t.title, t.artist, t.bpm, t.musical_key,
            t.genre, t.subgenre, t.source_type, t.cloud_id, t.created_at,
            e.camelot_code, e.energy_score, e.textual_summary
        FROM tracks t
        LEFT JOIN track_embeddings e ON e.track_id = t.id
        {where_sql}
        ORDER BY t.created_at DESC, t.id DESC
    """
    with get_connection(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()

    results: List[IndexedTrack] = []
    for r in rows:
        results.append(
            IndexedTrack(
                id=int(r["id"]),
                filepath=r["filepath"],
                title=r["title"] or "Untitled",
                artist=r["artist"] or "Unknown Artist",
                bpm=r["bpm"],
                musical_key=r["musical_key"],
                camelot_code=r["camelot_code"] or normalize_camelot_key(r["musical_key"]),
                genre=r["genre"],
                subgenre=r["subgenre"],
                source_type=r["source_type"],
                cloud_id=r["cloud_id"],
                energy_score=float(r["energy_score"] if r["energy_score"] is not None else 0.7),
                textual_summary=r["textual_summary"] or "",
                created_at=r["created_at"],
            )
        )
    return results


def get_track_by_id(track_id: int, db_path: str | Path = DEFAULT_DB_PATH) -> Optional[IndexedTrack]:
    """Retrieve an IndexedTrack by primary key ID."""
    sql = """
        SELECT
            t.id, t.filepath, t.title, t.artist, t.bpm, t.musical_key,
            t.genre, t.subgenre, t.source_type, t.cloud_id, t.created_at,
            e.camelot_code, e.energy_score, e.textual_summary
        FROM tracks t
        LEFT JOIN track_embeddings e ON e.track_id = t.id
        WHERE t.id = ?
        LIMIT 1
    """
    with get_connection(db_path) as conn:
        r = conn.execute(sql, (track_id,)).fetchone()
    if not r:
        return None
    return IndexedTrack(
        id=int(r["id"]),
        filepath=r["filepath"],
        title=r["title"] or "Untitled",
        artist=r["artist"] or "Unknown Artist",
        bpm=r["bpm"],
        musical_key=r["musical_key"],
        camelot_code=r["camelot_code"] or normalize_camelot_key(r["musical_key"]),
        genre=r["genre"] or "",
        subgenre=r["subgenre"] or "",
        source_type=r["source_type"],
        cloud_id=r["cloud_id"],
        energy_score=float(r["energy_score"] if r["energy_score"] is not None else 0.7),
        textual_summary=r["textual_summary"] or "",
        created_at=r["created_at"],
    )


def reset_track_tags(track_id: int, db_path: str | Path = DEFAULT_DB_PATH) -> Optional[IndexedTrack]:
    """
    Clears the genre and subgenre for a track, putting it back in the untagged review queue.
    """
    with get_connection(db_path) as conn:
        conn.execute("UPDATE tracks SET genre = '', subgenre = '' WHERE id = ?", (track_id,))
        conn.commit()
    return get_track_by_id(track_id, db_path=db_path)


def delete_tracks(
    track_ids: Optional[List[int]] = None,
    delete_all: bool = False,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> int:
    """
    Delete tracks from `tracks` table (cascading automatically to `track_embeddings`).
    - If delete_all=True: deletes ALL tracks in the library.
    - If track_ids is given: deletes tracks matching those IDs.
    Returns the count of deleted rows.
    """
    init_db(db_path)
    with get_connection(db_path) as conn:
        if delete_all:
            res = conn.execute("DELETE FROM tracks")
            count = res.rowcount
            return count if (count is not None and count >= 0) else 0
        elif track_ids:
            placeholders = ",".join("?" for _ in track_ids)
            res = conn.execute(f"DELETE FROM tracks WHERE id IN ({placeholders})", [int(tid) for tid in track_ids])
            count = res.rowcount
            return count if (count is not None and count >= 0) else 0
        return 0


def hybrid_vector_search(
    query_text: str,
    bpm_min: Optional[float] = None,
    bpm_max: Optional[float] = None,
    target_bpm: Optional[float] = None,
    target_key: Optional[str] = None,
    harmonic_match: bool = True,
    genre_filter: Optional[str] = None,
    subgenre_filter: Optional[str] = None,
    source_type: Optional[str] = None,
    top_k: int = 20,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> List[IndexedTrack]:
    """
    Execute a hybrid multi-modal vector + structured metadata search over `library.db`:
    - Computes a query textual embedding from `query_text`
    - Computes a query acoustic embedding if `target_bpm`, `target_key`, or `genre_filter` are present
    - Combines textual cosine similarity (65%) + acoustic/harmonic cosine similarity (35%) +
      keyword/harmonic bonuses, while respecting hard SQL/BPM/Key filters.
    """
    init_db(db_path)
    q_text_vec = compute_textual_embedding(query_text)
    q_acoustic_vec = compute_acoustic_embedding(
        bpm=target_bpm or ((bpm_min + bpm_max) / 2.0 if (bpm_min and bpm_max) else None),
        musical_key=target_key,
        genre=genre_filter or query_text,
        subgenre=subgenre_filter or query_text,
    )

    compatible_keys: set[str] = set()
    if target_key:
        norm_k = normalize_camelot_key(target_key)
        if norm_k:
            compatible_keys = set(get_harmonic_neighbors(norm_k)) if harmonic_match else {norm_k}

    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                t.id, t.filepath, t.title, t.artist, t.bpm, t.musical_key,
                t.genre, t.subgenre, t.source_type, t.cloud_id, t.created_at,
                e.camelot_code, e.energy_score, e.textual_summary,
                e.textual_embedding, e.acoustic_embedding
            FROM tracks t
            JOIN track_embeddings e ON e.track_id = t.id
            """
        ).fetchall()

    scored_tracks: List[IndexedTrack] = []
    q_tokens = [tok for tok in query_text.lower().split() if len(tok) >= 2]

    for r in rows:
        bpm_val = r["bpm"]
        if bpm_min is not None and bpm_val is not None and bpm_val < bpm_min:
            continue
        if bpm_max is not None and bpm_val is not None and bpm_val > bpm_max:
            continue
        if source_type and r["source_type"] != source_type:
            continue
        if genre_filter and genre_filter.lower() not in r["genre"].lower():
            continue
        if subgenre_filter and subgenre_filter.lower() not in r["subgenre"].lower():
            continue

        track_camelot = r["camelot_code"] or normalize_camelot_key(r["musical_key"])
        if compatible_keys and track_camelot and track_camelot not in compatible_keys:
            continue

        t_vec = json.loads(r["textual_embedding"])
        a_vec = json.loads(r["acoustic_embedding"])

        text_sim = cosine_similarity(q_text_vec, t_vec)
        acoust_sim = cosine_similarity(q_acoustic_vec, a_vec)

        # Lexical boost for exact artist/title/genre/subgenre token hits
        summary_lower = (r["textual_summary"] or "").lower()
        lexical_hits = sum(1 for tok in q_tokens if tok in summary_lower)
        lexical_boost = min(0.25, lexical_hits * 0.06)

        harmonic_boost = 0.0
        if target_key and track_camelot:
            norm_target = normalize_camelot_key(target_key)
            if track_camelot == norm_target:
                harmonic_boost = 0.12
            elif track_camelot in compatible_keys:
                harmonic_boost = 0.08

        combined_score = round((0.60 * text_sim) + (0.40 * acoust_sim) + lexical_boost + harmonic_boost, 4)

        scored_tracks.append(
            IndexedTrack(
                id=int(r["id"]),
                filepath=r["filepath"],
                title=r["title"] or "Untitled",
                artist=r["artist"] or "Unknown Artist",
                bpm=bpm_val,
                musical_key=r["musical_key"],
                camelot_code=track_camelot,
                genre=r["genre"],
                subgenre=r["subgenre"],
                source_type=r["source_type"],
                cloud_id=r["cloud_id"],
                energy_score=float(r["energy_score"] or 0.7),
                textual_summary=r["textual_summary"] or "",
                created_at=r["created_at"],
                similarity_score=combined_score,
            )
        )

    scored_tracks.sort(key=lambda tr: tr.similarity_score, reverse=True)
    return scored_tracks[:top_k]


def log_crate_export(
    crate_name: str,
    crate_path: str | Path,
    query_prompt: str,
    track_count: int,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> int:
    """Record an exported custom or genre Serato crate in `crate_exports`."""
    init_db(db_path)
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO crate_exports (crate_name, crate_path, query_prompt, track_count)
            VALUES (?, ?, ?, ?)
            """,
            (crate_name, str(crate_path), query_prompt, track_count),
        )
        return int(cur.lastrowid or 0)


def get_library_stats(db_path: str | Path = DEFAULT_DB_PATH) -> Dict[str, Any]:
    """Return aggregate statistics for the CrateForge UI dashboard."""
    init_db(db_path)
    with get_connection(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
        local_cnt = conn.execute("SELECT COUNT(*) FROM tracks WHERE source_type = 'local'").fetchone()[0]
        stream_cnt = conn.execute("SELECT COUNT(*) FROM tracks WHERE source_type = 'streaming'").fetchone()[0]
        avg_bpm = conn.execute("SELECT ROUND(AVG(bpm), 1) FROM tracks WHERE bpm IS NOT NULL").fetchone()[0]
        genres = conn.execute(
            """
            SELECT genre, subgenre, COUNT(*) as count
            FROM tracks
            GROUP BY genre, subgenre
            ORDER BY count DESC, genre ASC
            """
        ).fetchall()
        exports = conn.execute(
            """
            SELECT id, crate_name, crate_path, query_prompt, track_count, created_at
            FROM crate_exports
            ORDER BY id DESC
            LIMIT 15
            """
        ).fetchall()

    return {
        "total_tracks": total,
        "local_tracks": local_cnt,
        "streaming_tracks": stream_cnt,
        "average_bpm": avg_bpm or 0.0,
        "genre_breakdown": [dict(r) for r in genres],
        "recent_exports": [dict(r) for r in exports],
    }


def _ensure_taxonomy_renames_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS taxonomy_renames (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_type TEXT NOT NULL,
            parent_genre TEXT DEFAULT '',
            old_name TEXT NOT NULL,
            new_name TEXT NOT NULL,
            renamed_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )


def record_taxonomy_rename(
    item_type: str,
    old_name: str,
    new_name: str,
    parent_genre: Optional[str] = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> None:
    """Persist a taxonomy rename event so UI/taxonomy caches reconcile on load."""
    init_db(db_path)
    with get_connection(db_path) as conn:
        _ensure_taxonomy_renames_table(conn)
        conn.execute(
            """
            INSERT INTO taxonomy_renames (item_type, parent_genre, old_name, new_name)
            VALUES (?, ?, ?, ?)
            """,
            (item_type, (parent_genre or "").strip(), old_name.strip(), new_name.strip()),
        )


def list_taxonomy_renames(db_path: str | Path = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    """Return all recorded taxonomy rename events in chronological order."""
    init_db(db_path)
    with get_connection(db_path) as conn:
        _ensure_taxonomy_renames_table(conn)
        rows = conn.execute(
            "SELECT id, item_type, parent_genre, old_name, new_name, renamed_at FROM taxonomy_renames ORDER BY id ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def _ensure_genre_aliases_tables(conn: sqlite3.Connection) -> None:
    """Idempotently ensure `genre_aliases` and `taxonomy_merge_history` exist on an open connection."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS genre_aliases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_genre TEXT NOT NULL,
            source_subgenre TEXT NOT NULL DEFAULT '',
            source_key TEXT NOT NULL UNIQUE,
            target_genre TEXT NOT NULL,
            target_subgenre TEXT NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_genre_aliases_source_key ON genre_aliases(source_key)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_genre_aliases_target ON genre_aliases(target_genre, target_subgenre)")
    conn.execute(
        """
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
        )
        """
    )


def make_genre_alias_key(source_genre: str, source_subgenre: str = "") -> str:
    """Build normalized lookup key `lower(source_genre)::lower(source_subgenre)`."""
    return f"{(source_genre or '').strip().lower()}::{(source_subgenre or '').strip().lower()}"


def list_genre_aliases(db_path: str | Path = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    """Return all persisted genre/subgenre alias mappings ordered chronologically."""
    init_db(db_path)
    with get_connection(db_path) as conn:
        _ensure_genre_aliases_tables(conn)
        rows = conn.execute(
            """
            SELECT id, source_genre, source_subgenre, source_key, target_genre, target_subgenre, created_at
            FROM genre_aliases
            ORDER BY id ASC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def upsert_genre_alias(
    source_genre: str,
    target_genre: str,
    source_subgenre: str = "",
    target_subgenre: str = "",
    db_path: str | Path = DEFAULT_DB_PATH,
    conn: Optional[sqlite3.Connection] = None,
) -> None:
    """Persist or update an alias mapping in `genre_aliases`, skipping self-aliases."""
    src_g = (source_genre or "").strip()
    src_sg = (source_subgenre or "").strip()
    tgt_g = (target_genre or "").strip()
    tgt_sg = (target_subgenre or "").strip()
    if not src_g or not tgt_g:
        return
    if src_g.lower() == tgt_g.lower() and src_sg.lower() == tgt_sg.lower():
        return

    src_key = make_genre_alias_key(src_g, src_sg)

    def _apply(active_conn: sqlite3.Connection) -> None:
        active_conn.execute(
            """
            INSERT INTO genre_aliases (source_genre, source_subgenre, source_key, target_genre, target_subgenre)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source_key) DO UPDATE SET
                source_genre = excluded.source_genre,
                source_subgenre = excluded.source_subgenre,
                target_genre = excluded.target_genre,
                target_subgenre = excluded.target_subgenre
            """,
            (src_g, src_sg, src_key, tgt_g, tgt_sg),
        )

    if conn is not None:
        _apply(conn)
        return

    init_db(db_path)
    with get_connection(db_path) as owned_conn:
        _ensure_genre_aliases_tables(owned_conn)
        _apply(owned_conn)


def resolve_genre_alias(
    raw_genre: str,
    raw_subgenre: str = "",
    db_path: Optional[str | Path] = None,
    aliases: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, str]:
    """
    Resolve `(raw_genre, raw_subgenre)` through `genre_aliases` using cycle-safe chained hops.
    Supports exact `(genre, subgenre)` aliases, primary-level aliases (both primary->primary
    and cross-tier primary->(target_genre, target_subgenre)), and unambiguous subgenre-only lookups.
    """
    g = (raw_genre or "").strip()
    sg = (raw_subgenre or "").strip()
    if not g and not sg:
        return "", ""

    eff_aliases = aliases
    if eff_aliases is None:
        if db_path is None:
            return g, sg
        eff_aliases = list_genre_aliases(db_path=db_path)

    if not eff_aliases:
        return g, sg

    by_key: Dict[str, Dict[str, Any]] = {}
    by_sub_only: Dict[str, List[Dict[str, Any]]] = {}
    for row in eff_aliases:
        sg_src = str(row.get("source_genre") or "").strip()
        ssg_src = str(row.get("source_subgenre") or "").strip()
        key = str(row.get("source_key") or "").strip() or make_genre_alias_key(sg_src, ssg_src)
        by_key[key] = row
        if sg_src:
            safe_g = sanitize_folder_name(sg_src)
            if ssg_src:
                safe_sg = sanitize_folder_name(ssg_src)
                by_key.setdefault(make_genre_alias_key(safe_g, safe_sg), row)
            else:
                by_key.setdefault(make_genre_alias_key(safe_g, ""), row)
        if ssg_src:
            by_sub_only.setdefault(ssg_src.lower(), []).append(row)
            by_sub_only.setdefault(sanitize_folder_name(ssg_src).lower(), []).append(row)

    def _variants(val: str) -> List[str]:
        v = val.strip()
        if not v:
            return [""]
        safe_v = sanitize_folder_name(v)
        return [v] if safe_v.lower() == v.lower() else [v, safe_v]

    visited: set[Tuple[str, str]] = set()
    for _ in range(8):
        state = (g.lower(), sg.lower())
        if state in visited:
            break
        visited.add(state)

        matched_row: Optional[Dict[str, Any]] = None
        if sg:
            for g_var in _variants(g):
                for sg_var in _variants(sg):
                    cand = by_key.get(make_genre_alias_key(g_var, sg_var))
                    if cand is not None:
                        matched_row = cand
                        break
                if matched_row is not None:
                    break

        if matched_row is not None:
            next_g = str(matched_row.get("target_genre") or "").strip() or g
            next_sg = str(matched_row.get("target_subgenre") or "").strip() or sg
            if (next_g.lower(), next_sg.lower()) == state:
                break
            g, sg = next_g, next_sg
            continue

        for g_var in _variants(g):
            cand = by_key.get(make_genre_alias_key(g_var, ""))
            if cand is not None:
                matched_row = cand
                break

        if matched_row is not None:
            next_g = str(matched_row.get("target_genre") or "").strip() or g
            tgt_sg = str(matched_row.get("target_subgenre") or "").strip()
            next_sg = tgt_sg if tgt_sg else sg
            if (next_g.lower(), next_sg.lower()) == state:
                break
            g, sg = next_g, next_sg
            continue

        if not sg and g:
            sub_matches = by_sub_only.get(g.lower(), [])
            targets = {
                (
                    str(r.get("target_genre") or "").strip(),
                    str(r.get("target_subgenre") or "").strip(),
                )
                for r in sub_matches
                if str(r.get("target_genre") or "").strip()
            }
            if len(targets) == 1:
                next_g, next_sg = next(iter(targets))
                if (next_g.lower(), next_sg.lower()) != state:
                    g, sg = next_g, next_sg
                    continue
        break

    return g, sg


def recompute_track_embedding_in_conn(
    conn: sqlite3.Connection,
    track_row: sqlite3.Row,
    new_genre: str,
    new_subgenre: str,
) -> None:
    """Recompute and upsert `track_embeddings` for a track inside an active transaction."""
    track_id = int(track_row["id"])
    title = str(track_row["title"] or "")
    artist = str(track_row["artist"] or "")
    bpm = track_row["bpm"]
    musical_key = track_row["musical_key"]
    source_type = str(track_row["source_type"] or "local")

    camelot = normalize_camelot_key(musical_key) or musical_key
    energy, _, _, _, _ = infer_energy_and_profile(new_genre, new_subgenre, bpm)
    textual_summary = build_textual_summary(
        title=title,
        artist=artist,
        bpm=bpm,
        musical_key=camelot,
        genre=new_genre,
        subgenre=new_subgenre,
        source_type=source_type,
    )
    textual_vec = compute_textual_embedding(textual_summary)
    acoustic_vec = compute_acoustic_embedding(
        bpm=bpm,
        musical_key=camelot,
        genre=new_genre,
        subgenre=new_subgenre,
    )
    conn.execute(
        """
        INSERT INTO track_embeddings (
            track_id, textual_summary, textual_embedding, acoustic_embedding, camelot_code, energy_score, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(track_id) DO UPDATE SET
            textual_summary = excluded.textual_summary,
            textual_embedding = excluded.textual_embedding,
            acoustic_embedding = excluded.acoustic_embedding,
            camelot_code = excluded.camelot_code,
            energy_score = excluded.energy_score,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            track_id,
            textual_summary,
            json.dumps(textual_vec),
            json.dumps(acoustic_vec),
            camelot,
            energy,
        ),
    )


# Activate auto-indexing hook on module import so any `route_audio_file` call is indexed
enable_auto_indexing(DEFAULT_DB_PATH)
