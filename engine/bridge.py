#!/usr/bin/env python3
"""
CrateForge Unified Engine Bridge (`engine/bridge.py`).

Exposes all Sprint 1–5 operations over both:
1. Subprocess JSON CLI (`./engine/venv/bin/python -m engine.bridge <action> --payload '{...}'`)
   for Tauri's Rust `#[tauri::command]` invocations.
2. Local HTTP JSON server (`./engine/venv/bin/python -m engine.bridge --serve --port 8765`)
   for live React UI communication and DevTools verification.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.backup_manager import (
    DEFAULT_AUTO_SAVE_DIR,
    DEFAULT_BACKUP_CONFIG_PATH,
    DEFAULT_PENDING_RELINKS_PATH,
    build_backup_snapshot,
    consume_pending_relink_for_file,
    detect_cloud_drive_folders,
    export_backup_file,
    list_available_backups,
    load_backup_config,
    load_pending_relinks,
    preview_backup_snapshot,
    relink_pending_tracks,
    restore_backup_snapshot,
    run_auto_save,
    save_backup_config,
    save_backup_to_cloud_folder,
)
from core.crate_synthesizer import synthesize_conversational_crate
from core.file_router import (
    DEFAULT_LIBRARY_ROOT,
    extract_track_metadata,
    sanitize_folder_name,
    write_id3_genre_tag,
    write_id3_bpm_tag,
)
from core.serato_crate import (
    DEFAULT_SERATO_SUBCRATES_DIR,
    SERATO_NESTED_DELIMITER,
    normalize_serato_track_path,
    read_crate_file,
    update_genre_crates,
    write_crate_file,
)
from core.serato_sync import (
    merge_serato_taxonomy,
    sync_track_to_serato,
    remove_track_from_serato_sqlite,
    rename_serato_taxonomy,
)
from core.streaming_adapter import (
    build_unified_hybrid_crate,
    fetch_serato_streaming_tracks,
    ingest_streaming_track,
    list_serato_streaming_playlists,
    list_serato_streaming_services,
    sync_streaming_catalog,
)
from core.taxonomy import (
    DEFAULT_GENRE_TAXONOMY,
    clean_active_taxonomy,
    export_serato_csv,
    import_serato_csv,
    migrate_legacy_database_and_crates,
    normalize_genre_and_subgenre,
    normalize_taxonomy_dict,
    prune_aliased_taxonomy,
)
from db.database import (
    DEFAULT_DB_PATH,
    _ensure_genre_aliases_tables,
    delete_tracks,
    enable_auto_indexing,
    get_connection,
    get_library_stats,
    get_track_by_id,
    hybrid_vector_search,
    init_db,
    list_all_tracks,
    list_genre_aliases,
    list_taxonomy_renames,
    log_crate_export,
    make_genre_alias_key,
    recompute_track_embedding_in_conn,
    record_taxonomy_rename,
    reset_track_tags,
    resolve_genre_alias,
    upsert_genre_alias,
    upsert_track,
)
from engine.vetter_adapter import ingest_and_route_track, load_serato_vetter_classifier

enable_auto_indexing(DEFAULT_DB_PATH)
_LEGACY_MIGRATION_COMPLETED = False


def _ensure_legacy_migration_once() -> None:
    global _LEGACY_MIGRATION_COMPLETED
    if _LEGACY_MIGRATION_COMPLETED:
        return
    try:
        cfg = load_backup_config()
        if not cfg.get("legacy_taxonomy_migrated", False):
            migrate_legacy_database_and_crates()
    except Exception as exc:
        print(f"[bridge] legacy migration warning: {exc}")
    _LEGACY_MIGRATION_COMPLETED = True


def classify_track_heuristic_or_vetter(filepath: Path) -> Dict[str, Any]:
    """
    Inspect ID3v2 tags (`TCON`, `TBPM`, `TKEY`) via `mutagen` or `engine/serato_vetter.py`.
    If the track has an embedded genre tag, returns it with 1.0 confidence.
    If untagged, returns empty strings (`""`) so untagged tracks remain blank in Serato.
    """
    meta = extract_track_metadata(filepath)

    # 1. Respect embedded ID3/container genre tag if present
    if meta.genre and meta.genre.strip():
        return {
            "primary_genre": meta.genre.strip(),
            "subgenre": (meta.subgenre or "").strip(),
            "confidence": 1.0,
            "engine": "embedded_id3",
            "metadata": {
                "title": meta.title,
                "artist": meta.artist,
                "bpm": meta.bpm,
                "musical_key": meta.musical_key,
                "serato_geob_frames": meta.serato_geob_frames,
            },
        }

    # 2. Check engine/serato_vetter.py if custom classifier is available
    classifier = load_serato_vetter_classifier()
    if classifier is not None:
        raw = classifier(filepath)
        if isinstance(raw, dict):
            raw_g = raw.get("genre") or raw.get("primary_genre") or ""
            raw_sub = raw.get("subgenre") or raw.get("sub_genre") or ""
            return {
                "primary_genre": str(raw_g).strip(),
                "subgenre": str(raw_sub).strip(),
                "confidence": float(raw.get("confidence", 0.0)),
                "engine": "serato_vetter.py",
                "metadata": {
                    "title": meta.title,
                    "artist": meta.artist,
                    "bpm": meta.bpm,
                    "musical_key": meta.musical_key,
                    "serato_geob_frames": meta.serato_geob_frames,
                },
            }
        elif isinstance(raw, (tuple, list)) and len(raw) >= 2:
            return {
                "primary_genre": str(raw[0]).strip(),
                "subgenre": str(raw[1]).strip(),
                "confidence": 0.95,
                "engine": "serato_vetter.py",
                "metadata": {
                    "title": meta.title,
                    "artist": meta.artist,
                    "bpm": meta.bpm,
                    "musical_key": meta.musical_key,
                    "serato_geob_frames": meta.serato_geob_frames,
                },
            }

    # 3. If untagged and no genre found, do NOT guess or default to House
    return {
        "primary_genre": "",
        "subgenre": "",
        "confidence": 0.0,
        "engine": "untagged",
        "metadata": {
            "title": meta.title,
            "artist": meta.artist,
            "bpm": meta.bpm,
            "musical_key": meta.musical_key,
            "serato_geob_frames": meta.serato_geob_frames,
        },
    }


def _remove_track_from_crateforge_crate(
    crate_path: Path,
    old_filepath: str | Path,
    db_path: Path = DEFAULT_DB_PATH,
) -> None:
    """Remove an old track path from a CrateForge-created `.crate` file when a track is re-classified."""
    if not crate_path.exists():
        return
    try:
        parsed = read_crate_file(crate_path)
        norm_old = normalize_serato_track_path(old_filepath)
        remaining = [t for t in parsed.tracks if t != norm_old and t != str(old_filepath)]
        if len(remaining) == len(parsed.tracks):
            return
        if remaining:
            write_crate_file(
                crate_path=crate_path,
                tracks=remaining,
                version=parsed.version,
                preserved_tlv_blocks=parsed.preserved_tlv_blocks,
            )
        else:
            crate_path.unlink(missing_ok=True)
            with get_connection(db_path) as conn:
                conn.execute("DELETE FROM crate_exports WHERE crate_path = ?", (str(crate_path),))
    except Exception:
        pass


def update_track_bpm(
    track_id: Optional[int] = None,
    filepath: Optional[str | Path] = None,
    new_bpm: float = 0.0,
    db_path: Path = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """
    Update BPM for a track:
    - Writes ID3v2 TBPM frame via mutagen for local files (preserving Serato GEOB markers)
    - Updates SQLite `tracks` and `track_embeddings` table
    - Returns updated TrackRecord dict
    """
    row = None
    with get_connection(db_path) as conn:
        if track_id is not None and int(track_id) > 0:
            row = conn.execute("SELECT * FROM tracks WHERE id = ?", (int(track_id),)).fetchone()
        if not row and filepath:
            row = conn.execute("SELECT * FROM tracks WHERE filepath = ?", (str(filepath),)).fetchone()

    if not row:
        raise ValueError(f"Track {track_id or filepath} not found in database.")

    fp = row["filepath"]
    bpm_val = round(float(new_bpm), 2) if new_bpm > 0 else None

    if row["source_type"] == "local" and Path(fp).exists() and bpm_val is not None:
        write_id3_bpm_tag(fp, bpm_val)

    indexed = upsert_track(
        filepath=fp,
        title=row["title"],
        artist=row["artist"],
        genre=row["genre"] or "",
        subgenre=row["subgenre"] or "",
        bpm=bpm_val,
        musical_key=row["musical_key"],
        source_type=row["source_type"],
        cloud_id=row["cloud_id"],
        db_path=db_path,
    )
    return indexed.to_dict()


def delete_tracks_from_library(
    track_ids: Optional[List[int]] = None,
    delete_all: bool = False,
    db_path: Path = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """
    Remove tracks from CrateForge library and from Serato subcrates:
    - If delete_all=True: removes all tracks from `tracks`, cascades to `track_embeddings`.
    - If track_ids is given: removes only those specific tracks.
    Returns: {"ok": True, "removed_count": int, "remaining_count": int}
    """
    with get_connection(db_path) as conn:
        if delete_all:
            rows = conn.execute("SELECT id, filepath, genre, subgenre FROM tracks").fetchall()
        elif track_ids:
            placeholders = ",".join("?" for _ in track_ids)
            rows = conn.execute(
                f"SELECT id, filepath, genre, subgenre FROM tracks WHERE id IN ({placeholders})",
                [int(tid) for tid in track_ids],
            ).fetchall()
        else:
            return {"ok": True, "removed_count": 0, "remaining_count": len(list_all_tracks(db_path))}

    # Remove track paths from Serato crates managed by CrateForge and clean Serato SQLite links
    for r in rows:
        fp = r["filepath"]
        g = (r["genre"] or "").strip()
        sub = (r["subgenre"] or "").strip()
        if g:
            safe_g = sanitize_folder_name(g)
            _remove_track_from_crateforge_crate(
                DEFAULT_SERATO_SUBCRATES_DIR / f"{safe_g}.crate",
                fp,
                db_path=db_path,
            )
            if sub:
                safe_sub = sanitize_folder_name(sub)
                _remove_track_from_crateforge_crate(
                    DEFAULT_SERATO_SUBCRATES_DIR / f"{safe_g}{SERATO_NESTED_DELIMITER}{safe_sub}.crate",
                    fp,
                    db_path=db_path,
                )
        remove_track_from_serato_sqlite(fp, g, sub)

    ids_to_delete = [int(r["id"]) for r in rows]
    deleted_count = delete_tracks(
        track_ids=ids_to_delete if not delete_all else None,
        delete_all=delete_all,
        db_path=db_path,
    )
    remaining = len(list_all_tracks(db_path))
    return {
        "ok": True,
        "removed_count": deleted_count,
        "remaining_count": remaining,
    }


def reset_track_to_queue(
    track_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """
    Remove track from Serato subcrates and reset its genre and subgenre to blank,
    moving it back into the untagged review Queue.
    """
    track = get_track_by_id(track_id, db_path=db_path)
    if not track:
        return {"ok": False, "error": f"Track id={track_id} not found"}

    old_genre = (track.genre or "").strip()
    old_subgenre = (track.subgenre or "").strip()
    old_safe_g = sanitize_folder_name(old_genre)
    old_safe_sub = sanitize_folder_name(old_subgenre)

    if old_safe_g:
        _remove_track_from_crateforge_crate(
            DEFAULT_SERATO_SUBCRATES_DIR / f"{old_safe_g}.crate",
            track.filepath,
            db_path=db_path,
        )
    if old_safe_g and old_safe_sub:
        _remove_track_from_crateforge_crate(
            DEFAULT_SERATO_SUBCRATES_DIR / f"{old_safe_g}{SERATO_NESTED_DELIMITER}{old_safe_sub}.crate",
            track.filepath,
            db_path=db_path,
        )
    remove_track_from_serato_sqlite(track.filepath, old_genre, old_subgenre)

    updated = reset_track_tags(track_id, db_path=db_path)
    return {
        "ok": True,
        "track": updated.to_dict() if updated else None,
    }


def rename_taxonomy_item(
    item_type: str,
    old_name: str,
    new_name: str,
    parent_genre: Optional[str] = None,
    db_path: Path = DEFAULT_DB_PATH,
    library_root: Optional[Path] = None,
    subcrates_dir: Optional[Path] = None,
    serato_library_dir: Optional[Path] = None,
    serato_metadata_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Renames a primary genre or sub-genre across:
    1. SQLite library database (`tracks` and `crate_exports`)
    2. Physical folder paths and ID3 tags in `~/Music/DJ Library/`
    3. Serato binary `.crate` files in `~/Music/_Serato_/Subcrates/`
    4. Serato `root.sqlite`, streaming provider SQLites, and `master.sqlite`
    """
    old_clean = old_name.strip()
    new_clean = new_name.strip()
    if not old_clean or not new_clean or old_clean == new_clean:
        return {"ok": False, "error": "Invalid genre names provided"}

    affected_tracks = 0
    with get_connection(db_path) as conn:
        if item_type == "genre":
            cur = conn.execute(
                "UPDATE tracks SET genre = ? WHERE genre = ?",
                (new_clean, old_clean),
            )
            affected_tracks = cur.rowcount
            old_safe = sanitize_folder_name(old_clean)
            new_safe = sanitize_folder_name(new_clean)
            old_prefix = f"/{old_safe}/"
            new_prefix = f"/{new_safe}/"
            conn.execute(
                "UPDATE tracks SET filepath = replace(filepath, ?, ?) WHERE filepath LIKE ? AND source_type = 'local'",
                (old_prefix, new_prefix, f"%{old_prefix}%"),
            )
            # Update logged crate_exports for top-level and nested sub-genre crates
            conn.execute(
                "UPDATE crate_exports SET crate_name = ?, crate_path = replace(crate_path, ?, ?) WHERE crate_name = ?",
                (new_clean, f"/{old_safe}.crate", f"/{new_safe}.crate", old_clean),
            )
            for row in conn.execute(
                "SELECT id, crate_name, crate_path FROM crate_exports WHERE crate_name LIKE ?",
                (f"{old_clean} / %",),
            ).fetchall():
                suffix = row["crate_name"][len(old_clean):]
                new_cname = f"{new_clean}{suffix}"
                new_cpath = row["crate_path"].replace(
                    f"/{old_safe}{SERATO_NESTED_DELIMITER}",
                    f"/{new_safe}{SERATO_NESTED_DELIMITER}",
                )
                conn.execute(
                    "UPDATE crate_exports SET crate_name = ?, crate_path = ? WHERE id = ?",
                    (new_cname, new_cpath, row["id"]),
                )
        elif item_type == "subgenre" and parent_genre:
            parent_clean = parent_genre.strip()
            cur = conn.execute(
                "UPDATE tracks SET subgenre = ? WHERE subgenre = ? AND genre = ?",
                (new_clean, old_clean, parent_clean),
            )
            affected_tracks = cur.rowcount
            p_safe = sanitize_folder_name(parent_clean)
            old_sub_safe = sanitize_folder_name(old_clean)
            new_sub_safe = sanitize_folder_name(new_clean)
            old_part = f"/{p_safe}/{old_sub_safe}/"
            new_part = f"/{p_safe}/{new_sub_safe}/"
            conn.execute(
                "UPDATE tracks SET filepath = replace(filepath, ?, ?) WHERE filepath LIKE ? AND source_type = 'local'",
                (old_part, new_part, f"%{old_part}%"),
            )
            old_cname = f"{parent_clean} / {old_clean}"
            new_cname = f"{parent_clean} / {new_clean}"
            old_crate_file = f"/{p_safe}{SERATO_NESTED_DELIMITER}{old_sub_safe}.crate"
            new_crate_file = f"/{p_safe}{SERATO_NESTED_DELIMITER}{new_sub_safe}.crate"
            conn.execute(
                "UPDATE crate_exports SET crate_name = ?, crate_path = replace(crate_path, ?, ?) WHERE crate_name = ?",
                (new_cname, old_crate_file, new_crate_file, old_cname),
            )

    serato_kwargs: Dict[str, Any] = {
        "item_type": item_type,
        "old_name": old_clean,
        "new_name": new_clean,
        "parent_genre": parent_genre,
    }
    if library_root is not None:
        serato_kwargs["library_root"] = library_root
    if subcrates_dir is not None:
        serato_kwargs["subcrates_dir"] = subcrates_dir
    if serato_library_dir is not None:
        serato_kwargs["serato_library_dir"] = serato_library_dir
    if serato_metadata_dir is not None:
        serato_kwargs["serato_metadata_dir"] = serato_metadata_dir

    rename_serato_taxonomy(**serato_kwargs)
    record_taxonomy_rename(
        item_type=item_type,
        old_name=old_clean,
        new_name=new_clean,
        parent_genre=parent_genre,
        db_path=db_path,
    )

    return {
        "ok": True,
        "type": item_type,
        "old_name": old_clean,
        "new_name": new_clean,
        "affected_tracks": affected_tracks,
    }


def _normalize_merge_sources(
    merge_mode: str,
    sources: List[Dict[str, Any]],
    target_genre: str,
    target_subgenre: str,
) -> List[Dict[str, str]]:
    """Normalize and deduplicate merge sources while stripping out the chosen survivor."""
    tgt_g_low = target_genre.strip().lower()
    tgt_sg_low = target_subgenre.strip().lower()
    effective: List[Dict[str, str]] = []
    seen: set[Tuple[str, str]] = set()

    for raw in sources or []:
        if not isinstance(raw, dict):
            continue
        sg = str(raw.get("genre") or "").strip()
        ssg = str(raw.get("subgenre") or "").strip()
        if not sg:
            continue
        if merge_mode == "genre":
            if sg.lower() == tgt_g_low:
                continue
            key = (sg.lower(), "")
            if key not in seen:
                seen.add(key)
                effective.append({"genre": sg, "subgenre": ""})
        else:
            if not ssg:
                continue
            if sg.lower() == tgt_g_low and ssg.lower() == tgt_sg_low:
                continue
            key = (sg.lower(), ssg.lower())
            if key not in seen:
                seen.add(key)
                effective.append({"genre": sg, "subgenre": ssg})
    return effective


def _query_merge_matching_rows(
    conn: Any,
    merge_mode: str,
    effective_sources: List[Dict[str, str]],
) -> List[Any]:
    """Query `tracks` rows matching any of `effective_sources` inside an open SQLite connection."""
    if not effective_sources:
        return []
    if merge_mode == "genre":
        genres_low = [s["genre"].lower() for s in effective_sources]
        placeholders = ",".join("LOWER(?)" for _ in genres_low)
        return conn.execute(
            f"SELECT * FROM tracks WHERE LOWER(genre) IN ({placeholders}) ORDER BY id ASC",
            genres_low,
        ).fetchall()

    clauses: List[str] = []
    params: List[str] = []
    for s in effective_sources:
        clauses.append("(LOWER(genre) = LOWER(?) AND LOWER(subgenre) = LOWER(?))")
        params.extend([s["genre"], s["subgenre"]])
    where_sql = " OR ".join(clauses)
    return conn.execute(
        f"SELECT * FROM tracks WHERE {where_sql} ORDER BY id ASC",
        params,
    ).fetchall()


def preview_merge_taxonomy(
    merge_mode: str,
    sources: List[Dict[str, Any]],
    target_genre: str,
    target_subgenre: str = "",
    preserve_subgenres: bool = False,
    taxonomy: Optional[Dict[str, List[str]]] = None,
    db_path: Path = DEFAULT_DB_PATH,
    config_path: Path = DEFAULT_BACKUP_CONFIG_PATH,
) -> Dict[str, Any]:
    """Read-only preview of a bulk genre/subgenre merge: exact affected tracks & child subgenre migration."""
    mode = "subgenre" if str(merge_mode).strip().lower() == "subgenre" else "genre"
    tgt_g = (target_genre or "").strip()
    tgt_sg = (target_subgenre or "").strip()
    preserve = bool(preserve_subgenres) if mode == "genre" else False
    if mode == "genre" and not preserve and not tgt_sg:
        pass  # validated via `valid` flag below

    effective_sources = _normalize_merge_sources(mode, sources, tgt_g, tgt_sg)
    init_db(db_path)

    if taxonomy and isinstance(taxonomy, dict) and len(taxonomy) > 0:
        active_tax = {str(k): list(v) for k, v in taxonomy.items() if isinstance(v, list)}
    else:
        cfg_tax = load_backup_config(config_path=config_path).get("taxonomy") or {}
        active_tax = {str(k): list(v) for k, v in cfg_tax.items()} if cfg_tax else {
            k: list(v) for k, v in DEFAULT_GENRE_TAXONOMY.items()
        }

    tax_by_low = {k.lower(): k for k in active_tax.keys()}
    tgt_g_canon = tax_by_low.get(tgt_g.lower(), tgt_g)

    local_count = 0
    streaming_count = 0
    tracks_sample: List[str] = []
    track_subgenres_by_src: Dict[str, List[str]] = {}

    with get_connection(db_path) as conn:
        _ensure_genre_aliases_tables(conn)
        rows = _query_merge_matching_rows(conn, mode, effective_sources)
        for r in rows:
            if r["source_type"] == "streaming":
                streaming_count += 1
            else:
                local_count += 1
            if len(tracks_sample) < 5:
                tracks_sample.append(f"{r['artist'] or 'Unknown'} - {r['title'] or 'Untitled'}")
            rg_low = str(r["genre"] or "").strip().lower()
            rsg = str(r["subgenre"] or "").strip()
            if rsg:
                track_subgenres_by_src.setdefault(rg_low, []).append(rsg)

    migrated_subgenres: List[str] = []
    deduplicated_subgenres: List[str] = []
    if mode == "genre" and preserve and tgt_g_canon:
        existing_subs_map = {
            s.lower(): s for s in (active_tax.get(tgt_g_canon) or []) if str(s).strip()
        }
        for src in effective_sources:
            src_key = tax_by_low.get(src["genre"].lower())
            candidates = list(active_tax.get(src_key, [])) if src_key else []
            for ts in track_subgenres_by_src.get(src["genre"].lower(), []):
                if ts.lower() not in {c.lower() for c in candidates}:
                    candidates.append(ts)
            for cs in candidates:
                cs_clean = str(cs or "").strip()
                if not cs_clean:
                    continue
                if cs_clean.lower() in existing_subs_map:
                    if cs_clean not in deduplicated_subgenres:
                        deduplicated_subgenres.append(cs_clean)
                else:
                    existing_subs_map[cs_clean.lower()] = cs_clean
                    migrated_subgenres.append(cs_clean)

    if mode == "genre":
        source_labels = [s["genre"] for s in effective_sources]
        target_label = (
            f"{tgt_g_canon} (preserve child subgenres)"
            if preserve
            else (f"{tgt_g_canon} - {tgt_sg}" if tgt_sg else tgt_g_canon)
        )
    else:
        source_labels = [
            s["subgenre"] if s["genre"].lower() == tgt_g_canon.lower() else f"{s['genre']} - {s['subgenre']}"
            for s in effective_sources
        ]
        target_label = f"{tgt_g_canon} - {tgt_sg}" if tgt_sg else tgt_g_canon

    valid = bool(effective_sources) and bool(tgt_g_canon) and (
        (mode == "genre" and (preserve or bool(tgt_sg)))
        or (mode == "subgenre" and bool(tgt_sg))
    )
    return {
        "ok": True,
        "valid": valid,
        "merge_mode": mode,
        "affected_tracks": local_count + streaming_count,
        "local_count": local_count,
        "streaming_count": streaming_count,
        "source_labels": source_labels,
        "effective_sources": effective_sources,
        "target_genre": tgt_g_canon,
        "target_subgenre": "" if preserve else tgt_sg,
        "preserve_subgenres": preserve,
        "target_label": target_label,
        "migrated_subgenres": migrated_subgenres,
        "deduplicated_subgenres": deduplicated_subgenres,
        "tracks_sample": tracks_sample,
    }


def merge_taxonomy_items(
    merge_mode: str,
    sources: List[Dict[str, Any]],
    target_genre: str,
    target_subgenre: str = "",
    preserve_subgenres: bool = False,
    taxonomy: Optional[Dict[str, List[str]]] = None,
    sync_serato: bool = True,
    db_path: Path = DEFAULT_DB_PATH,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    serato_library_dir: Optional[Path] = None,
    serato_metadata_dir: Optional[Path] = None,
    config_path: Path = DEFAULT_BACKUP_CONFIG_PATH,
) -> Dict[str, Any]:
    """
    Execute an atomic single-transaction bulk merge of Primary Genres or Subgenres:
    1. Reassign all matching tracks in SQLite `tracks` + recompute `track_embeddings`.
    2. Migrate/deduplicate child subgenres if merging Primary Genres with `preserve_subgenres=True`.
    3. Remove empty/merged source genres or subgenres from active taxonomy.
    4. Save persistent mappings into `genre_aliases` (updating any transitive aliases).
    5. Record a rollback snapshot in `taxonomy_merge_history` for Undo.
    6. Synchronize local files, ID3 tags, `.crate` files, and Serato SQLites/XMLs.
    """
    mode = "subgenre" if str(merge_mode).strip().lower() == "subgenre" else "genre"
    tgt_g_clean = (target_genre or "").strip()
    tgt_sg_clean = (target_subgenre or "").strip()
    preserve = bool(preserve_subgenres) if mode == "genre" else False

    effective_sources = _normalize_merge_sources(mode, sources, tgt_g_clean, tgt_sg_clean)
    if not effective_sources:
        return {"ok": False, "error": "Select at least one source genre or subgenre distinct from the target."}
    if not tgt_g_clean:
        return {"ok": False, "error": "Target primary genre is required."}
    if (mode == "subgenre" or not preserve) and not tgt_sg_clean:
        return {"ok": False, "error": "Target subgenre is required."}

    # Ensure schema exists before beginning the explicit transaction
    init_db(db_path)

    if taxonomy and isinstance(taxonomy, dict) and len(taxonomy) > 0:
        base_taxonomy = {str(k): list(v) for k, v in taxonomy.items() if isinstance(v, list)}
    else:
        cfg_tax = load_backup_config(config_path=config_path).get("taxonomy") or {}
        base_taxonomy = {str(k): list(v) for k, v in cfg_tax.items()} if cfg_tax else {
            k: list(v) for k, v in DEFAULT_GENRE_TAXONOMY.items()
        }
    previous_taxonomy = {k: list(v) for k, v in base_taxonomy.items()}

    tax_by_low = {k.lower(): k for k in base_taxonomy.keys()}
    target_g_canon = tax_by_low.get(tgt_g_clean.lower(), tgt_g_clean)
    target_sub_list = list(base_taxonomy.get(target_g_canon) or [])
    target_sub_by_low = {s.lower(): s for s in target_sub_list if str(s).strip()}
    target_sg_canon = (
        ""
        if preserve
        else target_sub_by_low.get(tgt_sg_clean.lower(), tgt_sg_clean)
    )

    next_taxonomy: Dict[str, List[str]] = {k: list(v) for k, v in base_taxonomy.items()}
    migrated_subgenres: List[str] = []
    deduplicated_subgenres: List[str] = []
    affected_track_records: List[Dict[str, Any]] = []
    updated_aliases: List[Dict[str, Any]] = []
    merge_id = 0

    conn = get_connection(db_path)
    try:
        _ensure_genre_aliases_tables(conn)
        conn.commit()
    finally:
        conn.close()

    conn = get_connection(db_path)
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")

        previous_aliases = [
            dict(r)
            for r in conn.execute(
                "SELECT source_genre, source_subgenre, source_key, target_genre, target_subgenre FROM genre_aliases ORDER BY id ASC"
            ).fetchall()
        ]

        rows = _query_merge_matching_rows(conn, mode, effective_sources)

        if mode == "genre":
            tgt_subs = list(next_taxonomy.setdefault(target_g_canon, []))
            target_subs_by_low = {s.lower(): s for s in tgt_subs if str(s).strip()}
            track_subs_by_src: Dict[str, List[str]] = {}
            for r in rows:
                rsg = str(r["subgenre"] or "").strip()
                if rsg:
                    track_subs_by_src.setdefault(str(r["genre"] or "").strip().lower(), []).append(rsg)

            for src in effective_sources:
                src_g = src["genre"]
                src_key = next((k for k in list(next_taxonomy.keys()) if k.lower() == src_g.lower()), None)
                child_subs = list(next_taxonomy.pop(src_key, [])) if src_key else []
                for ts in track_subs_by_src.get(src_g.lower(), []):
                    if ts.lower() not in {c.lower() for c in child_subs}:
                        child_subs.append(ts)

                if preserve:
                    for cs in child_subs:
                        cs_clean = str(cs or "").strip()
                        if not cs_clean:
                            continue
                        if cs_clean.lower() in target_subs_by_low:
                            if cs_clean not in deduplicated_subgenres:
                                deduplicated_subgenres.append(cs_clean)
                        else:
                            tgt_subs.append(cs_clean)
                            target_subs_by_low[cs_clean.lower()] = cs_clean
                            migrated_subgenres.append(cs_clean)

            if not preserve and target_sg_canon and target_sg_canon.lower() not in target_subs_by_low:
                tgt_subs.append(target_sg_canon)
                target_subs_by_low[target_sg_canon.lower()] = target_sg_canon
            next_taxonomy[target_g_canon] = tgt_subs if tgt_subs else ["General"]
        else:
            target_subs_by_low = {}
            tgt_subs = list(next_taxonomy.setdefault(target_g_canon, []))
            if target_sg_canon and target_sg_canon.lower() not in {s.lower() for s in tgt_subs}:
                tgt_subs.append(target_sg_canon)
            next_taxonomy[target_g_canon] = tgt_subs
            for src in effective_sources:
                src_g = src["genre"]
                src_sg = src["subgenre"]
                src_key = next((k for k in next_taxonomy.keys() if k.lower() == src_g.lower()), None)
                if src_key:
                    filtered = [
                        s
                        for s in next_taxonomy[src_key]
                        if s.lower() != src_sg.lower()
                        or (src_key.lower() == target_g_canon.lower() and s.lower() == target_sg_canon.lower())
                    ]
                    next_taxonomy[src_key] = filtered if filtered else ["General"]

        for r in rows:
            old_g = str(r["genre"] or "").strip()
            old_sg = str(r["subgenre"] or "").strip()
            if mode == "genre" and preserve:
                new_g = target_g_canon
                new_sg = target_subs_by_low.get(old_sg.lower(), old_sg or "General")
            else:
                new_g = target_g_canon
                new_sg = target_sg_canon

            conn.execute(
                "UPDATE tracks SET genre = ?, subgenre = ? WHERE id = ?",
                (new_g, new_sg, int(r["id"])),
            )
            recompute_track_embedding_in_conn(conn, r, new_g, new_sg)
            affected_track_records.append(
                {
                    "id": int(r["id"]),
                    "filepath": r["filepath"],
                    "old_filepath": r["filepath"],
                    "new_filepath": r["filepath"],
                    "old_genre": old_g,
                    "old_subgenre": old_sg,
                    "new_genre": new_g,
                    "new_subgenre": new_sg,
                    "source_type": r["source_type"],
                }
            )

        # Clean stale crate_exports rows referencing merged source crates
        if mode == "genre":
            for src in effective_sources:
                sg = src["genre"]
                conn.execute(
                    "DELETE FROM crate_exports WHERE LOWER(crate_name) = LOWER(?) OR LOWER(crate_name) LIKE LOWER(?)",
                    (sg, f"{sg} / %"),
                )
        else:
            for src in effective_sources:
                conn.execute(
                    "DELETE FROM crate_exports WHERE LOWER(crate_name) = LOWER(?)",
                    (f"{src['genre']} / {src['subgenre']}",),
                )

        # Persist source -> target aliases (and update transitive aliases pointing to merged sources)
        if mode == "genre":
            alias_tgt_sg = "" if preserve else target_sg_canon
            for src in effective_sources:
                src_g = src["genre"]
                upsert_genre_alias(
                    source_genre=src_g,
                    target_genre=target_g_canon,
                    source_subgenre="",
                    target_subgenre=alias_tgt_sg,
                    conn=conn,
                )
                trans_rows = conn.execute(
                    "SELECT id, target_subgenre FROM genre_aliases WHERE LOWER(target_genre) = LOWER(?)",
                    (src_g,),
                ).fetchall()
                for tr in trans_rows:
                    if preserve:
                        tr_sg = str(tr["target_subgenre"] or "").strip()
                        new_tr_sg = target_subs_by_low.get(tr_sg.lower(), tr_sg) if tr_sg else ""
                    else:
                        new_tr_sg = target_sg_canon
                    conn.execute(
                        "UPDATE genre_aliases SET target_genre = ?, target_subgenre = ? WHERE id = ?",
                        (target_g_canon, new_tr_sg, int(tr["id"])),
                    )
        else:
            for src in effective_sources:
                src_g = src["genre"]
                src_sg = src["subgenre"]
                upsert_genre_alias(
                    source_genre=src_g,
                    target_genre=target_g_canon,
                    source_subgenre=src_sg,
                    target_subgenre=target_sg_canon,
                    conn=conn,
                )
                conn.execute(
                    """
                    UPDATE genre_aliases
                    SET target_genre = ?, target_subgenre = ?
                    WHERE LOWER(target_genre) = LOWER(?) AND LOWER(target_subgenre) = LOWER(?)
                    """,
                    (target_g_canon, target_sg_canon, src_g, src_sg),
                )

        conn.execute(
            "DELETE FROM genre_aliases WHERE LOWER(source_genre) = LOWER(target_genre) AND LOWER(source_subgenre) = LOWER(target_subgenre)"
        )
        updated_aliases = [
            dict(r)
            for r in conn.execute(
                "SELECT id, source_genre, source_subgenre, source_key, target_genre, target_subgenre, created_at FROM genre_aliases ORDER BY id ASC"
            ).fetchall()
        ]
        next_taxonomy = clean_active_taxonomy(next_taxonomy, aliases=updated_aliases)

        hist_cur = conn.execute(
            """
            INSERT INTO taxonomy_merge_history (
                merge_mode, sources_json, target_genre, target_subgenre, preserve_subgenres,
                affected_tracks_json, previous_aliases_json, previous_taxonomy_json, undone
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                mode,
                json.dumps(effective_sources),
                target_g_canon,
                target_sg_canon,
                1 if preserve else 0,
                json.dumps(affected_track_records),
                json.dumps(previous_aliases),
                json.dumps(previous_taxonomy),
            ),
        )
        merge_id = int(hist_cur.lastrowid or 0)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()

    save_backup_config({"taxonomy": next_taxonomy}, config_path=config_path)

    if sync_serato:
        serato_kwargs: Dict[str, Any] = {
            "merge_mode": mode,
            "sources": effective_sources,
            "target_genre": target_g_canon,
            "target_subgenre": target_sg_canon,
            "preserve_subgenres": preserve,
            "affected_tracks": affected_track_records,
            "library_root": library_root,
            "subcrates_dir": subcrates_dir,
        }
        if serato_library_dir is not None:
            serato_kwargs["serato_library_dir"] = serato_library_dir
        if serato_metadata_dir is not None:
            serato_kwargs["serato_metadata_dir"] = serato_metadata_dir

        sync_res = merge_serato_taxonomy(**serato_kwargs)
        moved_map: Dict[int, str] = sync_res.get("moved_filepaths") or {}
        if moved_map:
            for rec in affected_track_records:
                tid = int(rec["id"])
                if tid in moved_map:
                    rec["new_filepath"] = moved_map[tid]
                    rec["filepath"] = moved_map[tid]
            with get_connection(db_path) as upd_conn:
                for tid, new_fp in moved_map.items():
                    upd_conn.execute("UPDATE tracks SET filepath = ? WHERE id = ?", (new_fp, tid))
                upd_conn.execute(
                    "UPDATE taxonomy_merge_history SET affected_tracks_json = ? WHERE id = ?",
                    (json.dumps(affected_track_records), merge_id),
                )

    source_labels = (
        [s["genre"] for s in effective_sources]
        if mode == "genre"
        else [
            s["subgenre"] if s["genre"].lower() == target_g_canon.lower() else f"{s['genre']} - {s['subgenre']}"
            for s in effective_sources
        ]
    )

    return {
        "ok": True,
        "merge_id": merge_id,
        "merge_mode": mode,
        "affected_tracks": len(affected_track_records),
        "source_labels": source_labels,
        "target_genre": target_g_canon,
        "target_subgenre": target_sg_canon,
        "preserve_subgenres": preserve,
        "migrated_subgenres": migrated_subgenres,
        "deduplicated_subgenres": deduplicated_subgenres,
        "taxonomy": next_taxonomy,
        "aliases": updated_aliases,
    }


def undo_taxonomy_merge(
    merge_id: Optional[int] = None,
    sync_serato: bool = True,
    db_path: Path = DEFAULT_DB_PATH,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    serato_library_dir: Optional[Path] = None,
    config_path: Path = DEFAULT_BACKUP_CONFIG_PATH,
) -> Dict[str, Any]:
    """Undo a completed taxonomy merge, restoring track labels, embeddings, aliases, taxonomy, and files."""
    init_db(db_path)
    with get_connection(db_path) as conn:
        _ensure_genre_aliases_tables(conn)
        if merge_id is not None and int(merge_id) > 0:
            hist_row = conn.execute(
                "SELECT * FROM taxonomy_merge_history WHERE id = ? AND undone = 0 LIMIT 1",
                (int(merge_id),),
            ).fetchone()
        else:
            hist_row = conn.execute(
                "SELECT * FROM taxonomy_merge_history WHERE undone = 0 ORDER BY id DESC LIMIT 1"
            ).fetchone()

    if not hist_row:
        return {"ok": False, "error": "No reversible merge record found."}

    eff_merge_id = int(hist_row["id"])
    affected_records: List[Dict[str, Any]] = json.loads(hist_row["affected_tracks_json"] or "[]")
    previous_aliases: List[Dict[str, Any]] = json.loads(hist_row["previous_aliases_json"] or "[]")
    previous_taxonomy: Dict[str, List[str]] = json.loads(hist_row["previous_taxonomy_json"] or "{}")

    restored_tracks = 0
    restored_aliases: List[Dict[str, Any]] = []

    conn = get_connection(db_path)
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        for rec in affected_records:
            tid = int(rec["id"])
            old_g = str(rec.get("old_genre") or "")
            old_sg = str(rec.get("old_subgenre") or "")
            row = conn.execute("SELECT * FROM tracks WHERE id = ?", (tid,)).fetchone()
            if not row:
                continue
            conn.execute(
                "UPDATE tracks SET genre = ?, subgenre = ? WHERE id = ?",
                (old_g, old_sg, tid),
            )
            recompute_track_embedding_in_conn(conn, row, old_g, old_sg)
            restored_tracks += 1

        conn.execute("DELETE FROM genre_aliases")
        for al in previous_aliases:
            src_g = str(al.get("source_genre") or "").strip()
            src_sg = str(al.get("source_subgenre") or "").strip()
            tgt_g = str(al.get("target_genre") or "").strip()
            tgt_sg = str(al.get("target_subgenre") or "").strip()
            src_key = str(al.get("source_key") or "") or make_genre_alias_key(src_g, src_sg)
            if src_g and tgt_g:
                conn.execute(
                    """
                    INSERT INTO genre_aliases (source_genre, source_subgenre, source_key, target_genre, target_subgenre)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (src_g, src_sg, src_key, tgt_g, tgt_sg),
                )

        conn.execute("UPDATE taxonomy_merge_history SET undone = 1 WHERE id = ?", (eff_merge_id,))
        restored_aliases = [
            dict(r)
            for r in conn.execute(
                "SELECT id, source_genre, source_subgenre, source_key, target_genre, target_subgenre, created_at FROM genre_aliases ORDER BY id ASC"
            ).fetchall()
        ]
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()

    cleaned_prev_tax = clean_active_taxonomy(previous_taxonomy, aliases=restored_aliases)
    save_backup_config({"taxonomy": cleaned_prev_tax}, config_path=config_path)

    if sync_serato:
        for rec in affected_records:
            tid = int(rec["id"])
            old_g = str(rec.get("old_genre") or "")
            old_sg = str(rec.get("old_subgenre") or "")
            new_g = str(rec.get("new_genre") or "")
            new_sg = str(rec.get("new_subgenre") or "")
            old_fp = str(rec.get("old_filepath") or "")
            new_fp = str(rec.get("new_filepath") or old_fp)
            src_type = str(rec.get("source_type") or "local")

            target_fp = new_fp
            if src_type == "local" and old_fp and new_fp and new_fp != old_fp and Path(new_fp).is_file():
                old_p = Path(old_fp)
                old_p.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(new_fp, str(old_p))
                target_fp = str(old_p)
                with get_connection(db_path) as fp_conn:
                    fp_conn.execute("UPDATE tracks SET filepath = ? WHERE id = ?", (target_fp, tid))

            if src_type == "local" and target_fp and Path(target_fp).is_file():
                write_id3_genre_tag(Path(target_fp), old_g, old_sg)

            if serato_library_dir is None:
                sync_track_to_serato(
                    filepath=target_fp,
                    primary_genre=old_g,
                    subgenre=old_sg,
                    old_filepath=new_fp,
                    old_genre=new_g,
                    old_subgenre=new_sg,
                    source_type=src_type,
                    subcrates_dir=subcrates_dir,
                )
            elif subcrates_dir.is_dir():
                if new_g:
                    safe_ng = sanitize_folder_name(new_g)
                    _remove_track_from_crateforge_crate(subcrates_dir / f"{safe_ng}.crate", new_fp, db_path=db_path)
                    if new_sg:
                        safe_nsg = sanitize_folder_name(new_sg)
                        _remove_track_from_crateforge_crate(
                            subcrates_dir / f"{safe_ng}{SERATO_NESTED_DELIMITER}{safe_nsg}.crate",
                            new_fp,
                            db_path=db_path,
                        )
                if old_g:
                    update_genre_crates(
                        filepath=target_fp,
                        primary_genre=old_g,
                        subgenre=old_sg,
                        subcrates_dir=subcrates_dir,
                    )

    return {
        "ok": True,
        "merge_id": eff_merge_id,
        "restored_tracks": restored_tracks,
        "taxonomy": cleaned_prev_tax,
        "aliases": restored_aliases,
    }


def override_track_classification(
    track_id: Optional[int] = None,
    filepath: Optional[str] = None,
    new_genre: str = "",
    new_subgenre: str = "",
    new_bpm: Optional[float] = None,
    mode: str = "move",
    db_path: Path = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """
    Manual Sub-Genre / Genre & BPM Override from the Tag Review Drawer:
    - If `source_type == 'local'` and the file exists on disk, re-routes the file into
      `~/Music/DJ Library/[New Genre]/[New Sub-Genre]/`, updates dual `.m3u8` playlists,
      updates `[New Genre].crate` and `[New Genre]%%[New Sub-Genre].crate`, and updates
      the existing SQLite row & vector embeddings.
    - If `source_type == 'streaming'`, updates the SQLite record, vector embeddings, and
      Serato `.crate` files for the new classification.
    """
    row = None
    with get_connection(db_path) as conn:
        if track_id is not None and int(track_id) > 0:
            row = conn.execute("SELECT * FROM tracks WHERE id = ?", (int(track_id),)).fetchone()
        if not row and filepath:
            row = conn.execute("SELECT * FROM tracks WHERE filepath = ?", (str(filepath),)).fetchone()

    # If this is a streaming track not yet in library.db, ingest it directly!
    if not row and filepath and "://" in str(filepath):
        prov = str(filepath).split("://", 1)[1].split("/", 1)[0]
        cloud_id = str(filepath).split("://", 1)[1].split("/", 1)[1]
        indexed, crates = ingest_streaming_track(
            provider=prov,
            cloud_id=cloud_id,
            title="",
            artist="",
            genre=new_genre,
            subgenre=new_subgenre,
            db_path=db_path,
        )
        if new_bpm is not None and new_bpm > 0:
            indexed = upsert_track(
                filepath=indexed.filepath,
                title=indexed.title,
                artist=indexed.artist,
                genre=new_genre,
                subgenre=new_subgenre,
                bpm=round(float(new_bpm), 2),
                musical_key=indexed.musical_key,
                source_type="streaming",
                cloud_id=indexed.cloud_id,
                db_path=db_path,
            )
        return {
            "status": "overridden",
            "track": indexed.to_dict(),
            "parent_crate": str(crates[0]),
            "subgenre_crate": str(crates[1]),
        }

    if not row:
        raise ValueError(f"Track ID {track_id} or filepath {filepath} not found in library.db")

    old_filepath = row["filepath"]
    old_genre = row["genre"]
    old_subgenre = row["subgenre"]
    source_type = row["source_type"]

    target_bpm = round(float(new_bpm), 2) if (new_bpm is not None and new_bpm > 0) else row["bpm"]

    if source_type == "local" and Path(old_filepath).exists():
        # Remove old DB entry if path changes so we don't keep a stale duplicate row
        res = ingest_and_route_track(
            filepath=old_filepath,
            primary_genre=new_genre,
            subgenre=new_subgenre,
            mode="move" if mode == "move" else "copy",
        )
        write_id3_genre_tag(res.route_result.target_path, new_genre, new_subgenre)
        if target_bpm is not None:
            write_id3_bpm_tag(res.route_result.target_path, target_bpm)

        new_path_str = str(res.route_result.target_path)
        if new_path_str != old_filepath:
            with get_connection(db_path) as conn:
                conn.execute("DELETE FROM tracks WHERE filepath = ?", (old_filepath,))

        # Synchronize track across Serato root.sqlite, master.sqlite, and binary .crate files
        sync_track_to_serato(
            filepath=new_path_str,
            primary_genre=new_genre,
            subgenre=new_subgenre,
            old_filepath=old_filepath,
            old_genre=old_genre,
            old_subgenre=old_subgenre,
            source_type="local",
        )

        # Update BPM in DB for the routed track
        with get_connection(db_path) as conn:
            conn.execute("UPDATE tracks SET bpm = ? WHERE filepath = ?", (target_bpm, new_path_str))

        log_crate_export(
            crate_name=new_genre,
            crate_path=res.crate_result.parent_crate_path,
            query_prompt=f"Genre Crate: {new_genre}",
            track_count=res.crate_result.parent_track_count,
            db_path=db_path,
        )
        log_crate_export(
            crate_name=f"{new_genre} / {new_subgenre}",
            crate_path=res.crate_result.subgenre_crate_path,
            query_prompt=f"Sub-Genre Crate: {new_genre} / {new_subgenre}",
            track_count=res.crate_result.subgenre_track_count,
            db_path=db_path,
        )
        updated_tracks = [t for t in list_all_tracks(db_path=db_path) if t.filepath == new_path_str]
        return {
            "status": "overridden",
            "track": updated_tracks[0].to_dict() if updated_tracks else {},
            "parent_crate": str(res.crate_result.parent_crate_path),
            "subgenre_crate": str(res.crate_result.subgenre_crate_path),
        }
    else:
        indexed = upsert_track(
            filepath=old_filepath,
            title=row["title"],
            artist=row["artist"],
            genre=new_genre,
            subgenre=new_subgenre,
            bpm=target_bpm,
            musical_key=row["musical_key"],
            source_type=source_type,
            cloud_id=row["cloud_id"],
            db_path=db_path,
        )
        # Synchronize track across Serato master.sqlite, binary .crate files, XML, and provider sqlite
        sync_track_to_serato(
            filepath=old_filepath,
            primary_genre=new_genre,
            subgenre=new_subgenre,
            old_filepath=old_filepath,
            old_genre=old_genre,
            old_subgenre=old_subgenre,
            source_type="streaming",
        )

        crate_res = update_genre_crates(
            filepath=old_filepath,
            primary_genre=new_genre,
            subgenre=new_subgenre,
        )
        log_crate_export(
            crate_name=new_genre,
            crate_path=crate_res.parent_crate_path,
            query_prompt=f"Genre Crate: {new_genre}",
            track_count=crate_res.parent_track_count,
            db_path=db_path,
        )
        log_crate_export(
            crate_name=f"{new_genre} / {new_subgenre}",
            crate_path=crate_res.subgenre_crate_path,
            query_prompt=f"Sub-Genre Crate: {new_genre} / {new_subgenre}",
            track_count=crate_res.subgenre_track_count,
            db_path=db_path,
        )
        return {
            "status": "overridden",
            "track": indexed.to_dict(),
            "parent_crate": str(crate_res.parent_crate_path),
            "subgenre_crate": str(crate_res.subgenre_crate_path),
        }


def batch_override_classification(
    track_ids: List[int],
    new_genre: str = "",
    new_subgenre: str = "",
    new_bpm: Optional[float] = None,
    mode: str = "move",
    db_path: Path = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """
    Applies Genre & Sub-Genre classification to a batch of tracks.
    Routes local files, updates Serato crates, and updates database records.
    """
    updated_tracks = []
    errors = []
    parent_crate = ""
    subgenre_crate = ""
    for tid in track_ids:
        try:
            res = override_track_classification(
                track_id=tid,
                new_genre=new_genre,
                new_subgenre=new_subgenre,
                new_bpm=new_bpm,
                mode=mode,
                db_path=db_path,
            )
            if res.get("status") == "overridden":
                updated_tracks.append(res.get("track"))
                if not parent_crate:
                    parent_crate = res.get("parent_crate", "")
                    subgenre_crate = res.get("subgenre_crate", "")
        except Exception as e:
            errors.append(f"Track {tid}: {str(e)}")

    return {
        "ok": len(errors) == 0 or len(updated_tracks) > 0,
        "updated_count": len(updated_tracks),
        "total": len(track_ids),
        "genre": new_genre,
        "subgenre": new_subgenre,
        "parent_crate": parent_crate,
        "subgenre_crate": subgenre_crate,
        "errors": errors,
    }


def list_serato_crates(
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    db_path: Path = DEFAULT_DB_PATH,
) -> List[Dict[str, Any]]:
    """
    Inspect binary `.crate` files in `~/Music/_Serato_/Subcrates/` and return ONLY
    crates and subcrates created by CrateForge itself (tracked via `crate_exports`
    or matching active tracks in `library.db`). If CrateForge has not created any
    crates yet, returns `[]`.
    """
    if not subcrates_dir.exists():
        return []

    allowed_paths: set[str] = set()
    allowed_filenames: set[str] = set()
    try:
        with get_connection(db_path) as conn:
            export_rows = conn.execute("SELECT DISTINCT crate_path FROM crate_exports").fetchall()
            for r in export_rows:
                if r["crate_path"]:
                    p_obj = Path(str(r["crate_path"])).expanduser().resolve()
                    allowed_paths.add(str(p_obj))
                    allowed_filenames.add(p_obj.name)

            track_rows = conn.execute("SELECT DISTINCT genre, subgenre FROM tracks").fetchall()
            for r in track_rows:
                g = sanitize_folder_name(r["genre"] or "")
                sub = sanitize_folder_name(r["subgenre"] or "")
                if g:
                    allowed_filenames.add(f"{g}.crate")
                if g and sub:
                    allowed_filenames.add(f"{g}{SERATO_NESTED_DELIMITER}{sub}.crate")
    except Exception:
        pass

    if not allowed_paths and not allowed_filenames:
        return []

    crates_info: List[Dict[str, Any]] = []
    for p in sorted(subcrates_dir.glob("*.crate")):
        resolved_str = str(p.resolve())
        if resolved_str not in allowed_paths and p.name not in allowed_filenames:
            continue
        try:
            parsed = read_crate_file(p)
            if len(parsed.tracks) == 0:
                continue
            stem = p.stem
            is_nested = "%%" in stem
            parts = stem.split("%%", 1) if is_nested else [stem, None]
            crates_info.append(
                {
                    "filename": p.name,
                    "path": str(p),
                    "parent_crate": parts[0],
                    "subcrate": parts[1],
                    "is_nested": is_nested,
                    "size_bytes": p.stat().st_size,
                    "version": parsed.version,
                    "track_count": len(parsed.tracks),
                    "tracks": parsed.tracks,
                }
            )
        except Exception:
            continue
    return crates_info


_AUTOSAVE_TRIGGER_ACTIONS = {
    "ingest_file",
    "override_classification",
    "batch_override_classification",
    "update_bpm",
    "delete_tracks",
    "reset_track_tags",
    "rename_taxonomy_item",
    "merge_taxonomy_items",
    "undo_taxonomy_merge",
    "add_streaming_track",
    "ingest_streaming_selection",
    "conversational_crate",
    "relink_pending_tracks",
}


def _run_osascript_pick_audio_files(prompt_text: str, extensions: Tuple[str, ...]) -> Dict[str, Any]:
    """Open macOS Finder multi-file picker restricted to the given audio extensions."""
    safe_prompt = prompt_text.replace('"', "'")
    ext_list = ", ".join(f'"{ext}"' for ext in extensions)
    script = f"""
    try
        set selectedFiles to choose file with prompt "{safe_prompt}" of type {{{ext_list}}} with multiple selections allowed without invisibles
        set posixPaths to {{}}
        repeat with aFile in selectedFiles
            set end of posixPaths to POSIX path of aFile
        end repeat
        set AppleScript's text item delimiters to linefeed
        return posixPaths as text
    on error number -128
        return ""
    end try
    """
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=120.0,
        )
        raw = res.stdout.strip()
        paths = [p.strip() for p in raw.split("\n") if p.strip()]
        return {"ok": True, "filepaths": paths}
    except Exception as e:
        return {"ok": False, "error": str(e), "filepaths": []}


def _run_osascript_pick_folder(prompt_text: str) -> Dict[str, Any]:
    """Open macOS Finder folder picker and return POSIX path or cancellation status."""
    safe_prompt = prompt_text.replace('"', "'")
    script = f"""
    try
        set chosenFolder to choose folder with prompt "{safe_prompt}"
        return POSIX path of chosenFolder
    on error number -128
        return ""
    end try
    """
    try:
        proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=120.0)
        chosen = proc.stdout.strip().rstrip("/")
        if not chosen:
            return {"ok": False, "cancelled": True}
        return {"ok": True, "path": chosen}
    except Exception as e:
        return {"ok": False, "cancelled": False, "error": str(e)}


def dispatch_action(action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Execute a named CrateForge backend action and trigger auto-save when enabled."""
    result = _dispatch_action_inner(action, payload)
    if (
        action in _AUTOSAVE_TRIGGER_ACTIONS
        and not (action == "conversational_crate" and not payload.get("export_to_serato", True))
        and isinstance(result, dict)
        and result.get("ok", True) is not False
    ):
        try:
            tax_arg = payload.get("taxonomy") if isinstance(payload.get("taxonomy"), dict) else None
            result["auto_save"] = run_auto_save(reason=action, taxonomy=tax_arg)
        except Exception as exc:
            result["auto_save"] = {"ok": False, "error": str(exc)}
    return result


def _dispatch_action_inner(action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Internal dispatcher for named CrateForge backend actions."""
    if action == "dashboard_state":
        _ensure_legacy_migration_once()
        tracks = [t.to_dict() for t in list_all_tracks()]
        stats = get_library_stats()
        crates = list_serato_crates()
        cfg = load_backup_config()
        pending = load_pending_relinks()
        aliases = list_genre_aliases()
        return {
            "ok": True,
            "tracks": tracks,
            "stats": stats,
            "serato_crates": crates,
            "paths": {
                "library_root": str(DEFAULT_LIBRARY_ROOT),
                "serato_subcrates": str(DEFAULT_SERATO_SUBCRATES_DIR),
                "sqlite_db": str(DEFAULT_DB_PATH),
            },
            "backup_meta": {
                "auto_save_enabled": bool(cfg.get("auto_save_enabled", True)),
                "auto_save_dir": str(cfg.get("auto_save_dir") or DEFAULT_AUTO_SAVE_DIR),
                "cloud_mirror_dir": cfg.get("cloud_mirror_dir"),
                "last_auto_save_at": cfg.get("last_auto_save_at"),
                "pending_relink_count": len(pending),
                "taxonomy": clean_active_taxonomy(
                    cfg.get("taxonomy") or DEFAULT_GENRE_TAXONOMY,
                    aliases=aliases,
                ),
            },
            "taxonomy_renames": list_taxonomy_renames(),
            "genre_aliases": aliases,
        }

    elif action == "ingest_file":
        filepath = payload.get("filepath")
        primary_genre = payload.get("primary_genre")
        subgenre = payload.get("subgenre")
        mode = payload.get("mode", "copy")
        filename = payload.get("filename")
        file_size = payload.get("file_size")
        file_base64 = payload.get("file_base64")

        resolved_source: Optional[Path] = None
        if filepath:
            candidate = Path(str(filepath).strip().strip('"').strip("'")).expanduser()
            if candidate.is_file():
                resolved_source = candidate.resolve()

        # If dropped from Finder into WebView, locate the real file in standard macOS folders first
        if resolved_source is None and filename:
            safe_name = Path(str(filename)).name
            search_roots = [
                Path.home() / "Downloads",
                Path.home() / "Music",
                Path.home() / "Desktop",
                Path.home() / "Documents",
            ]
            for root in search_roots:
                if not root.exists():
                    continue
                direct = root / safe_name
                if direct.is_file() and DEFAULT_LIBRARY_ROOT not in direct.resolve().parents:
                    if not file_size or direct.stat().st_size == int(file_size):
                        resolved_source = direct.resolve()
                        break
                for match in root.rglob(safe_name):
                    if match.is_file() and DEFAULT_LIBRARY_ROOT not in match.resolve().parents:
                        if not file_size or match.stat().st_size == int(file_size):
                            resolved_source = match.resolve()
                            break
                if resolved_source is not None:
                    break

        # Or if raw binary bytes were uploaded from the browser File object, write exact bytes
        if resolved_source is None and file_base64 and filename:
            staging = Path(tempfile.mkdtemp(prefix="crateforge_upload_"))
            staged_file = staging / Path(str(filename)).name
            raw_bytes = base64.b64decode(str(file_base64))
            staged_file.write_bytes(raw_bytes)
            resolved_source = staged_file
            mode = "move"

        if resolved_source is None or not resolved_source.is_file():
            raise FileNotFoundError(
                f"Could not find real audio file '{filepath or filename}'. "
                "Please drop a valid local audio file or paste its full path."
            )

        classification = classify_track_heuristic_or_vetter(resolved_source)
        pending_relink = (
            consume_pending_relink_for_file(resolved_source) if primary_genre is None else None
        )
        if pending_relink and pending_relink.get("genre"):
            final_genre = str(pending_relink["genre"])
            final_subgenre = str(pending_relink.get("subgenre") or "General")
            classification["auto_relinked_from_backup"] = True
        else:
            final_genre = primary_genre if primary_genre is not None else classification.get("primary_genre", "")
            final_subgenre = subgenre if subgenre is not None else classification.get("subgenre", "")

        if final_genre:
            final_genre, final_subgenre = resolve_genre_alias(
                final_genre,
                final_subgenre,
                db_path=DEFAULT_DB_PATH,
            )

        pipeline_res = ingest_and_route_track(
            filepath=resolved_source,
            primary_genre=final_genre,
            subgenre=final_subgenre,
            mode=mode,  # type: ignore[arg-type]
        )
        if final_genre:
            write_id3_genre_tag(pipeline_res.route_result.target_path, final_genre, final_subgenre)
            if pending_relink and pending_relink.get("bpm"):
                try:
                    restored_bpm = round(float(pending_relink["bpm"]), 2)
                    write_id3_bpm_tag(pipeline_res.route_result.target_path, restored_bpm)
                    with get_connection() as conn:
                        conn.execute(
                            "UPDATE tracks SET bpm = ? WHERE filepath = ?",
                            (restored_bpm, str(pipeline_res.route_result.target_path)),
                        )
                except Exception:
                    pass
            if pending_relink:
                sync_track_to_serato(
                    filepath=pipeline_res.route_result.target_path,
                    primary_genre=final_genre,
                    subgenre=final_subgenre,
                    source_type="local",
                )
            log_crate_export(
                crate_name=final_genre,
                crate_path=pipeline_res.crate_result.parent_crate_path,
                query_prompt=f"Genre Crate: {final_genre}",
                track_count=pipeline_res.crate_result.parent_track_count,
            )
            if final_subgenre:
                log_crate_export(
                    crate_name=f"{final_genre} / {final_subgenre}",
                    crate_path=pipeline_res.crate_result.subgenre_crate_path,
                    query_prompt=f"Sub-Genre Crate: {final_genre} / {final_subgenre}",
                    track_count=pipeline_res.crate_result.subgenre_track_count,
                )
        all_tracks = list_all_tracks()
        matched = next(
            (t.to_dict() for t in all_tracks if t.filepath == str(pipeline_res.route_result.target_path)),
            None,
        )
        return {
            "ok": True,
            "classification": classification,
            "routed_path": str(pipeline_res.route_result.target_path),
            "primary_m3u8": str(pipeline_res.route_result.primary_m3u8_path),
            "subgenre_m3u8": str(pipeline_res.route_result.subgenre_m3u8_path),
            "parent_crate": str(pipeline_res.crate_result.parent_crate_path),
            "subgenre_crate": str(pipeline_res.crate_result.subgenre_crate_path),
            "track": matched,
        }

    elif action == "override_classification":
        bpm_val = None
        if payload.get("bpm") is not None and str(payload.get("bpm")).strip() != "":
            try:
                bpm_val = float(payload["bpm"])
            except (ValueError, TypeError):
                bpm_val = None

        raw_g = str(payload.get("genre", "")).strip()
        raw_sg = str(payload.get("subgenre", "")).strip()
        if raw_g:
            aliases = list_genre_aliases()
            cfg_tax = load_backup_config().get("taxonomy") or DEFAULT_GENRE_TAXONOMY
            raw_g, raw_sg = normalize_genre_and_subgenre(raw_g, raw_sg, cfg_tax, aliases=aliases)

        res = override_track_classification(
            track_id=payload.get("track_id"),
            filepath=payload.get("filepath"),
            new_genre=raw_g,
            new_subgenre=raw_sg,
            new_bpm=bpm_val,
            mode=str(payload.get("mode", "move")),
        )
        return {"ok": True, **res}

    elif action == "batch_override_classification":
        raw_ids = payload.get("track_ids", [])
        track_ids = [int(x) for x in raw_ids if x is not None]
        genre = str(payload.get("genre", "")).strip()
        subgenre = str(payload.get("subgenre", "")).strip()
        if genre:
            aliases = list_genre_aliases()
            cfg_tax = load_backup_config().get("taxonomy") or DEFAULT_GENRE_TAXONOMY
            genre, subgenre = normalize_genre_and_subgenre(genre, subgenre, cfg_tax, aliases=aliases)
        raw_bpm = payload.get("bpm")
        bpm_val = None
        if raw_bpm is not None and str(raw_bpm).strip():
            try:
                bpm_val = float(raw_bpm)
            except (ValueError, TypeError):
                bpm_val = None
        res = batch_override_classification(
            track_ids=track_ids,
            new_genre=genre,
            new_subgenre=subgenre,
            new_bpm=bpm_val,
        )
        return res

    elif action == "update_bpm":
        track_id = payload.get("track_id")
        filepath = payload.get("filepath")
        raw_bpm = payload.get("bpm", 0.0)
        try:
            bpm_val = float(raw_bpm)
        except (ValueError, TypeError):
            bpm_val = 0.0
        res = update_track_bpm(track_id=track_id, filepath=filepath, new_bpm=bpm_val)
        return {"ok": True, "track": res}

    elif action == "delete_tracks":
        track_ids = payload.get("track_ids")
        delete_all = bool(payload.get("delete_all", False))
        res = delete_tracks_from_library(track_ids=track_ids, delete_all=delete_all)
        return res

    elif action == "reset_track_tags":
        track_id = int(payload.get("track_id", 0))
        res = reset_track_to_queue(track_id)
        return res

    elif action == "rename_taxonomy_item":
        item_type = str(payload.get("item_type", "genre"))
        old_name = str(payload.get("old_name", ""))
        new_name = str(payload.get("new_name", ""))
        parent_genre = payload.get("parent_genre")
        res = rename_taxonomy_item(
            item_type=item_type,
            old_name=old_name,
            new_name=new_name,
            parent_genre=str(parent_genre) if parent_genre else None,
        )
        return res

    elif action == "preview_merge_taxonomy":
        return preview_merge_taxonomy(
            merge_mode=str(payload.get("merge_mode", "genre")),
            sources=payload.get("sources") if isinstance(payload.get("sources"), list) else [],
            target_genre=str(payload.get("target_genre", "")),
            target_subgenre=str(payload.get("target_subgenre", "")),
            preserve_subgenres=bool(payload.get("preserve_subgenres", False)),
            taxonomy=payload.get("taxonomy") if isinstance(payload.get("taxonomy"), dict) else None,
        )

    elif action == "merge_taxonomy_items":
        return merge_taxonomy_items(
            merge_mode=str(payload.get("merge_mode", "genre")),
            sources=payload.get("sources") if isinstance(payload.get("sources"), list) else [],
            target_genre=str(payload.get("target_genre", "")),
            target_subgenre=str(payload.get("target_subgenre", "")),
            preserve_subgenres=bool(payload.get("preserve_subgenres", False)),
            taxonomy=payload.get("taxonomy") if isinstance(payload.get("taxonomy"), dict) else None,
            sync_serato=bool(payload.get("sync_serato", True)),
        )

    elif action == "undo_taxonomy_merge":
        raw_mid = payload.get("merge_id")
        merge_id = int(raw_mid) if raw_mid is not None else None
        return undo_taxonomy_merge(
            merge_id=merge_id,
            sync_serato=bool(payload.get("sync_serato", True)),
        )

    elif action == "list_genre_aliases":
        return {"ok": True, "aliases": list_genre_aliases()}

    elif action == "reveal_in_finder":
        track_id = payload.get("track_id")
        filepath = payload.get("filepath")
        if track_id is not None and not filepath:
            with get_connection() as conn:
                row = conn.execute("SELECT filepath FROM tracks WHERE id = ?", (int(track_id),)).fetchone()
                if row:
                    filepath = row["filepath"]
        if not filepath:
            raise ValueError("Missing track_id or filepath for reveal_in_finder.")
        if "://" in str(filepath):
            raise ValueError(f"Track '{filepath}' is a cloud streaming track and does not have a local Finder file.")
        resolved_path = Path(str(filepath)).expanduser().resolve()
        if not resolved_path.exists():
            raise FileNotFoundError(f"Local audio file not found on disk: {resolved_path}")
        subprocess.run(["open", "-R", str(resolved_path)], check=False)
        return {
            "ok": True,
            "revealed_path": str(resolved_path),
        }

    elif action == "conversational_crate":
        prompt = str(payload.get("prompt", "Warm sunset Deep House groove in 5A"))
        custom_name = payload.get("crate_name")
        export_flag = bool(payload.get("export_to_serato", True))
        max_tracks = int(payload.get("max_tracks", 8))
        ai_provider = str(payload.get("ai_provider", "local"))
        ai_model = str(payload.get("ai_model", "local-80d-harmonic"))
        api_key = payload.get("api_key")
        base_url = payload.get("base_url")
        synth = synthesize_conversational_crate(
            prompt=prompt,
            custom_crate_name=custom_name,
            max_tracks=max_tracks,
            export_to_serato=export_flag,
            ai_provider=ai_provider,
            ai_model=ai_model,
            api_key=api_key,
            base_url=base_url,
        )
        return {"ok": True, "result": synth.to_dict()}

    elif action == "streaming_browser_state":
        provider = str(payload.get("provider", "tidal")).lower()
        container_id = payload.get("container_id")
        search_query = payload.get("search_query")
        genre_filter = payload.get("genre_filter")
        status_filter = payload.get("status_filter")
        limit = int(payload.get("limit", 15000))

        services = list_serato_streaming_services()
        playlists = list_serato_streaming_playlists(provider=provider)
        selected_cid = (
            int(container_id)
            if container_id not in (None, "", 0, "0")
            else None
        )
        tracks = fetch_serato_streaming_tracks(
            provider=provider,
            container_id=selected_cid,
            search_query=str(search_query) if search_query else None,
            genre_filter=str(genre_filter) if genre_filter else None,
            status_filter=str(status_filter) if status_filter else None,
            limit=limit,
        )
        return {
            "ok": True,
            "provider": provider,
            "selected_container_id": selected_cid,
            "services": services,
            "playlists": playlists,
            "tracks": tracks,
        }

    elif action == "ingest_streaming_selection":
        tracks_payload = payload.get("tracks") or []
        report = sync_streaming_catalog(catalog_entries=tracks_payload)
        return {
            "ok": True,
            "ingested_count": report.ingested_count,
            "sync_report": report.to_dict(),
        }

    elif action == "sync_streaming":
        provider = payload.get("provider")
        entries = payload.get("tracks")
        report = sync_streaming_catalog(catalog_entries=entries, provider_filter=provider)
        hybrid_info = None
        if payload.get("build_hybrid_crate", False):
            hybrid_info = build_unified_hybrid_crate(
                crate_name=payload.get("hybrid_crate_name", "Club & Cloud Unified Select"),
                genre_filter=payload.get("genre_filter"),
            )
        return {
            "ok": True,
            "sync_report": report.to_dict(),
            "hybrid_crate": hybrid_info,
        }

    elif action == "add_streaming_track":
        aliases = list_genre_aliases()
        cfg_tax = load_backup_config().get("taxonomy") or DEFAULT_GENRE_TAXONOMY
        norm_g, norm_sg = normalize_genre_and_subgenre(
            str(payload.get("genre", "")),
            str(payload.get("subgenre", "")),
            cfg_tax,
            aliases=aliases,
        )
        indexed, crate_paths = ingest_streaming_track(
            provider=payload.get("provider", "tidal"),
            cloud_id=str(payload["cloud_id"]),
            title=str(payload["title"]),
            artist=str(payload["artist"]),
            genre=norm_g,
            subgenre=norm_sg,
            bpm=float(payload["bpm"]) if payload.get("bpm") else None,
            musical_key=payload.get("musical_key"),
        )
        return {
            "ok": True,
            "track": indexed.to_dict(),
            "crates": [str(p) for p in crate_paths],
        }

    elif action == "export_serato_csv":
        csv_text = export_serato_csv()
        return {
            "ok": True,
            "filename": "crateforge_serato_export.csv",
            "csv": csv_text,
        }

    elif action == "import_serato_csv":
        csv_text = str(payload.get("csv_text") or "")
        sync_flag = bool(payload.get("sync_serato", False))
        return import_serato_csv(csv_text=csv_text, sync_serato=sync_flag)

    elif action == "migrate_legacy_taxonomy":
        sync_flag = bool(payload.get("sync_serato", True))
        return migrate_legacy_database_and_crates(sync_serato=sync_flag)

    elif action == "vector_search":
        hits = hybrid_vector_search(
            query_text=str(payload.get("query", "")),
            bpm_min=float(payload["bpm_min"]) if payload.get("bpm_min") else None,
            bpm_max=float(payload["bpm_max"]) if payload.get("bpm_max") else None,
            target_key=payload.get("target_key"),
            genre_filter=payload.get("genre"),
            source_type=payload.get("source_type"),
            top_k=int(payload.get("top_k", 15)),
        )
        return {"ok": True, "results": [h.to_dict() for h in hits]}

    elif action == "check_taxonomy_usage":
        genre = str(payload.get("genre", "")).strip()
        subgenre = str(payload.get("subgenre", "")).strip()
        local_count = 0
        streaming_count = 0
        tracks_sample: List[str] = []
        try:
            with get_connection(DEFAULT_DB_PATH) as conn:
                if genre and subgenre:
                    rows = conn.execute(
                        "SELECT title, artist, genre, subgenre, source_type FROM tracks WHERE LOWER(genre) = LOWER(?) AND LOWER(subgenre) = LOWER(?)",
                        (genre, subgenre),
                    ).fetchall()
                elif genre:
                    rows = conn.execute(
                        "SELECT title, artist, genre, subgenre, source_type FROM tracks WHERE LOWER(genre) = LOWER(?)",
                        (genre,),
                    ).fetchall()
                else:
                    rows = []
                for r in rows:
                    if r["source_type"] == "streaming":
                        streaming_count += 1
                    else:
                        local_count += 1
                    if len(tracks_sample) < 5:
                        tracks_sample.append(f"{r['artist']} - {r['title']}")
        except Exception:
            pass
        return {
            "ok": True,
            "total_count": local_count + streaming_count,
            "local_count": local_count,
            "streaming_count": streaming_count,
            "tracks_sample": tracks_sample,
        }

    elif action == "pick_audio_files":
        return _run_osascript_pick_audio_files(
            "Select audio files for CrateForge ingestion:",
            ("mp3", "aif", "aiff", "wav", "flac", "m4a", "aac"),
        )

    elif action == "suggest_genre":
        from core.genre_suggester import suggest_genres_for_track

        ai_cfg = payload.get("ai_config") if isinstance(payload.get("ai_config"), dict) else None
        taxonomy = payload.get("taxonomy") if isinstance(payload.get("taxonomy"), dict) else None
        raw_bpm = payload.get("bpm")
        try:
            bpm_val = float(raw_bpm) if raw_bpm not in (None, "") else None
        except Exception:
            bpm_val = None
        return suggest_genres_for_track(
            track_id=int(payload["track_id"]) if payload.get("track_id") is not None else None,
            artist=str(payload.get("artist") or ""),
            title=str(payload.get("title") or ""),
            filepath=str(payload.get("filepath") or ""),
            cloud_id=str(payload["cloud_id"]) if payload.get("cloud_id") else None,
            bpm=bpm_val,
            musical_key=str(payload["musical_key"]) if payload.get("musical_key") else None,
            taxonomy=taxonomy,
            ai_config=ai_cfg,
            audio_resolver=_resolve_streaming_audio_preview,
            allow_network=bool(payload.get("allow_network", True)),
        )

    elif action == "batch_suggest_genre":
        from core.genre_suggester import suggest_genres_batch

        ai_cfg = payload.get("ai_config") if isinstance(payload.get("ai_config"), dict) else None
        taxonomy = payload.get("taxonomy") if isinstance(payload.get("taxonomy"), dict) else None
        tracks_list = payload.get("tracks") if isinstance(payload.get("tracks"), list) else []
        if not tracks_list and isinstance(payload.get("track_ids"), list):
            tracks_list = [{"track_id": tid} for tid in payload["track_ids"]]
        return suggest_genres_batch(
            tracks_payload=tracks_list,
            taxonomy=taxonomy,
            ai_config=ai_cfg,
            audio_resolver=_resolve_streaming_audio_preview,
            allow_network=bool(payload.get("allow_network", True)),
        )

    elif action == "backup_status":
        from core.cloud_sync import get_cloud_auth_status

        cfg = load_backup_config()
        if isinstance(payload.get("taxonomy"), dict) and payload.get("taxonomy"):
            cfg = save_backup_config({"taxonomy": payload["taxonomy"]})
        snap = build_backup_snapshot(taxonomy=cfg.get("taxonomy") or None)
        return {
            "ok": True,
            "config": cfg,
            "cloud_folders": detect_cloud_drive_folders(),
            "cloud_auth": get_cloud_auth_status(),
            "backups": list_available_backups(),
            "pending_relinks": load_pending_relinks(),
            "current_summary": snap["summary"],
        }

    elif action == "set_backup_settings":
        updates: Dict[str, Any] = {}
        for key in (
            "auto_save_enabled",
            "auto_save_dir",
            "cloud_mirror_dir",
            "cloud_auto_sync",
            "max_rolling_snapshots",
            "taxonomy",
        ):
            if key in payload:
                updates[key] = payload[key]
        cfg = save_backup_config(updates)
        auto_res = None
        if cfg.get("auto_save_enabled") and bool(payload.get("run_now", False)):
            auto_res = run_auto_save(
                reason="settings_enabled",
                force_snapshot=True,
                taxonomy=cfg.get("taxonomy") or None,
            )
            cfg = load_backup_config()
        return {"ok": True, "config": cfg, "auto_save": auto_res, "backups": list_available_backups()}

    elif action == "sync_taxonomy":
        raw_tax = payload.get("taxonomy") if isinstance(payload.get("taxonomy"), dict) else {}
        aliases = list_genre_aliases()
        taxonomy = clean_active_taxonomy(raw_tax, aliases=aliases)
        cfg = save_backup_config({"taxonomy": taxonomy})
        auto_res = run_auto_save(reason="taxonomy_update", taxonomy=taxonomy)
        return {"ok": True, "config": cfg, "auto_save": auto_res}

    elif action == "create_backup":
        from datetime import datetime as _dt

        target = str(payload.get("target", "auto_dir"))
        taxonomy = payload.get("taxonomy") if isinstance(payload.get("taxonomy"), dict) else None
        if target == "cloud_folder":
            cloud_dir = str(payload.get("cloud_folder") or "").strip()
            if not cloud_dir:
                raise ValueError("Missing cloud_folder path.")
            res = save_backup_to_cloud_folder(cloud_dir, taxonomy=taxonomy)
            return {**res, "backups": list_available_backups()}
        elif target == "save_dialog":
            default_name = f"crateforge_backup_{_dt.now().strftime('%Y%m%d_%H%M%S')}.cfbackup"
            script = f"""
            try
                set outFile to choose file name with prompt "Save CrateForge Library Backup:" default name "{default_name}"
                return POSIX path of outFile
            on error number -128
                return ""
            end try
            """
            proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=120.0)
            chosen = proc.stdout.strip()
            if not chosen:
                return {"ok": False, "cancelled": True}
            res = export_backup_file(chosen, taxonomy=taxonomy, mark_manual=True)
            return {**res, "backups": list_available_backups()}
        elif target == "download":
            snap = build_backup_snapshot(taxonomy=taxonomy)
            return {
                "ok": True,
                "filename": f"crateforge_backup_{_dt.now().strftime('%Y%m%d_%H%M%S')}.cfbackup",
                "snapshot": snap,
            }
        else:
            cfg = load_backup_config()
            out_dir = Path(str(cfg.get("auto_save_dir") or DEFAULT_AUTO_SAVE_DIR)).expanduser()
            ts = _dt.now().strftime("%Y%m%d_%H%M%S")
            res = export_backup_file(
                out_dir / f"manual_backup_{ts}.cfbackup",
                taxonomy=taxonomy,
                mark_manual=True,
            )
            return {**res, "backups": list_available_backups()}

    elif action == "pick_backup_file":
        script = """
        try
            set chosenFile to choose file with prompt "Select CrateForge Backup (.cfbackup / .json):"
            return POSIX path of chosenFile
        on error number -128
            return ""
        end try
        """
        proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=120.0)
        chosen = proc.stdout.strip()
        if not chosen:
            return {"ok": False, "cancelled": True}
        search_dirs = payload.get("search_dirs") if isinstance(payload.get("search_dirs"), list) else None
        preview = preview_backup_snapshot(snapshot_path=chosen, search_dirs=search_dirs)
        return {"ok": True, "path": chosen, "preview": preview}

    elif action == "pick_folder":
        safe_payload = payload if isinstance(payload, dict) else {}
        prompt_text = str(safe_payload.get("prompt") or "Select Folder:")
        return _run_osascript_pick_folder(prompt_text)

    elif action == "preview_backup":
        return preview_backup_snapshot(
            snapshot_path=payload.get("snapshot_path"),
            snapshot_content=payload.get("snapshot_content"),
            search_dirs=payload.get("search_dirs") if isinstance(payload.get("search_dirs"), list) else None,
        )

    elif action == "restore_backup":
        res = restore_backup_snapshot(
            snapshot_path=payload.get("snapshot_path"),
            snapshot_content=payload.get("snapshot_content"),
            search_dirs=payload.get("search_dirs") if isinstance(payload.get("search_dirs"), list) else None,
            file_mode=str(payload.get("file_mode", "copy")),
            merge_mode=str(payload.get("merge_mode", "merge")),
            sync_serato=bool(payload.get("sync_serato", True)),
        )
        return res

    elif action == "relink_pending_tracks":
        res = relink_pending_tracks(
            search_dirs=payload.get("search_dirs") if isinstance(payload.get("search_dirs"), list) else None,
            file_mode=str(payload.get("file_mode", "copy")),
            sync_serato=bool(payload.get("sync_serato", True)),
        )
        return res

    elif action == "reveal_backup_folder":
        cfg = load_backup_config()
        target_dir = Path(str(payload.get("path") or cfg.get("auto_save_dir") or DEFAULT_AUTO_SAVE_DIR)).expanduser()
        target_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["open", str(target_dir)], check=False)
        return {"ok": True, "path": str(target_dir)}

    elif action == "cloud_auth_status":
        from core.cloud_sync import get_cloud_auth_status

        return {"ok": True, "cloud_auth": get_cloud_auth_status()}

    elif action == "cloud_save_credentials":
        from core.cloud_sync import save_cloud_client_credentials

        status = save_cloud_client_credentials(
            provider=str(payload.get("provider") or ""),
            client_id=str(payload.get("client_id") or ""),
            client_secret=str(payload.get("client_secret") or ""),
        )
        return {"ok": True, "cloud_auth": status}

    elif action == "cloud_oauth_start":
        from core.cloud_sync import start_cloud_oauth_flow

        res = start_cloud_oauth_flow(
            provider=str(payload.get("provider") or ""),
            client_id=payload.get("client_id"),
            client_secret=payload.get("client_secret"),
            timeout_seconds=int(payload.get("timeout_seconds") or 180),
            open_browser=bool(payload.get("open_browser", True)),
        )
        return {"ok": True, "cloud_auth": res["status"], "provider": res["provider"]}

    elif action == "cloud_disconnect":
        from core.cloud_sync import disconnect_cloud_provider

        status = disconnect_cloud_provider(
            provider=str(payload.get("provider") or ""),
            clear_client=bool(payload.get("clear_client", False)),
        )
        return {"ok": True, "cloud_auth": status}

    elif action == "cloud_upload_backup":
        from datetime import datetime as _dt
        from core.cloud_sync import get_cloud_auth_status, upload_backup_to_cloud

        provider = str(payload.get("provider") or "").strip()
        taxonomy = payload.get("taxonomy") if isinstance(payload.get("taxonomy"), dict) else None
        local_path_raw = str(payload.get("backup_path") or "").strip()
        if local_path_raw:
            local_p = Path(local_path_raw).expanduser()
        else:
            cfg = load_backup_config()
            out_dir = Path(str(cfg.get("auto_save_dir") or DEFAULT_AUTO_SAVE_DIR)).expanduser()
            ts = _dt.now().strftime("%Y%m%d_%H%M%S")
            exported = export_backup_file(
                out_dir / f"cloud_backup_{ts}.cfbackup",
                taxonomy=taxonomy,
                mark_manual=True,
            )
            local_p = Path(exported["path"])

        up_res = upload_backup_to_cloud(provider=provider, local_backup_path=local_p)
        return {
            **up_res,
            "local_path": str(local_p),
            "cloud_auth": get_cloud_auth_status(),
            "backups": list_available_backups(),
        }

    elif action == "cloud_list_backups":
        from core.cloud_sync import list_cloud_backups

        provider = str(payload.get("provider") or "").strip()
        files = list_cloud_backups(provider=provider, limit=int(payload.get("limit") or 25))
        return {"ok": True, "provider": provider, "files": files}

    elif action == "cloud_download_preview":
        from core.cloud_sync import download_cloud_backup

        provider = str(payload.get("provider") or "").strip()
        remote_id = str(payload.get("remote_id") or "").strip()
        filename = str(payload.get("filename") or "").strip() or None
        search_dirs = payload.get("search_dirs") if isinstance(payload.get("search_dirs"), list) else None
        dl_path = download_cloud_backup(
            provider=provider,
            remote_id_or_path=remote_id,
            filename=filename,
        )
        preview = preview_backup_snapshot(snapshot_path=dl_path, search_dirs=search_dirs)
        return {
            "ok": True,
            "provider": provider,
            "path": str(dl_path),
            "preview": preview,
        }

    elif action == "vetter_state":
        from core.audio_vetter import get_vetter_manager

        return get_vetter_manager().get_state()

    elif action == "vetter_enqueue":
        from core.audio_vetter import get_vetter_manager

        safe_payload = payload if isinstance(payload, dict) else {}
        return get_vetter_manager().enqueue(
            filepaths=safe_payload.get("filepaths") if isinstance(safe_payload.get("filepaths"), list) else None,
            track_ids=safe_payload.get("track_ids") if isinstance(safe_payload.get("track_ids"), list) else None,
            dropped_files=safe_payload.get("dropped_files") if isinstance(safe_payload.get("dropped_files"), list) else None,
        )

    elif action == "vetter_start":
        from core.audio_vetter import get_vetter_manager

        return get_vetter_manager().start(overrides=payload if isinstance(payload, dict) else None)

    elif action == "vetter_pause":
        from core.audio_vetter import get_vetter_manager

        return get_vetter_manager().pause()

    elif action == "vetter_resume":
        from core.audio_vetter import get_vetter_manager

        return get_vetter_manager().resume()

    elif action == "vetter_update_settings":
        from core.audio_vetter import get_vetter_manager

        return get_vetter_manager().update_settings(payload if isinstance(payload, dict) else {})

    elif action == "vetter_override_tag":
        from core.audio_vetter import get_vetter_manager

        safe_payload = payload if isinstance(payload, dict) else {}
        return get_vetter_manager().override_item_tag(
            queue_id=int(safe_payload["queue_id"]),
            target_tag=str(safe_payload["target_tag"]),
        )

    elif action == "vetter_remove_items":
        from core.audio_vetter import get_vetter_manager

        safe_payload = payload if isinstance(payload, dict) else {}
        return get_vetter_manager().remove_items(
            queue_ids=safe_payload.get("queue_ids") if isinstance(safe_payload.get("queue_ids"), list) else None,
            scope=safe_payload.get("scope"),
        )

    elif action == "vetter_add_custom_word":
        from core.audio_vetter import get_vetter_manager

        safe_payload = payload if isinstance(payload, dict) else {}
        return get_vetter_manager().add_custom_word(str(safe_payload.get("word") or ""))

    elif action == "vetter_remove_custom_word":
        from core.audio_vetter import get_vetter_manager

        safe_payload = payload if isinstance(payload, dict) else {}
        return get_vetter_manager().remove_custom_word(
            word_id=int(safe_payload["id"]) if safe_payload.get("id") is not None else None,
            word=str(safe_payload["word"]) if safe_payload.get("word") else None,
        )

    elif action == "vetter_pick_files":
        safe_payload = payload if isinstance(payload, dict) else {}
        prompt_text = str(safe_payload.get("prompt") or "Select local audio files for Audio Vetter:")
        return _run_osascript_pick_audio_files(
            prompt_text,
            ("mp3", "aif", "aiff", "wav", "flac", "m4a", "aac", "ogg", "opus"),
        )

    elif action == "vetter_pick_folder":
        safe_payload = payload if isinstance(payload, dict) else {}
        prompt_text = str(safe_payload.get("prompt") or "Select Audio Folder for Audio Vetter:")
        return _run_osascript_pick_folder(prompt_text)

    else:
        raise ValueError(f"Unknown CrateForge bridge action: {action}")


def _resolve_streaming_audio_preview(artist: str, title: str) -> Optional[Path]:
    """
    Resolve and cache a 30-second high-quality audio preview (`.m4a` / `.mp3`) for a
    streaming track (TIDAL, Beatport, Beatsource, SoundCloud) by querying the public
    Apple iTunes Search API with a Deezer Search API fallback.
    """
    clean_artist = re.sub(r"\(.*?\)|\[.*?\]", " ", artist or "").strip()
    primary_artist = re.split(
        r"\s*[,&/]\s*|\s+(?:feat\.?|ft\.?|with|x)\s+",
        clean_artist,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip() or clean_artist

    clean_title = re.sub(
        r"\((?:Original|Extended|Club|Radio|Intro|Clean|Dirty|Explicit|VIP|Dub|Edit|Remix|feat\..*?|ft\..*?|with\s+.*?)\)|\[.*?\]",
        " ",
        title or "",
        flags=re.IGNORECASE,
    ).strip()
    clean_title = re.sub(r"^\s*[@#*~•]+\s*", "", clean_title).strip()
    if "/" in clean_title and len(clean_title) > 8:
        first_seg = clean_title.split("/", 1)[0].strip()
        if len(first_seg) >= 3:
            clean_title = first_seg
    if not clean_title:
        clean_title = (title or "").strip()

    cache_dir = Path(tempfile.gettempdir()) / "crateforge_stream_previews_v2"
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.md5(f"{primary_artist.lower()}::{clean_title.lower()}".encode("utf-8")).hexdigest()[:16]

    for ext in (".m4a", ".mp3"):
        cached = cache_dir / f"preview_{digest}{ext}"
        if cached.is_file() and cached.stat().st_size > 4096:
            return cached

    queries = []
    for q in (
        f"{primary_artist} {clean_title}".strip(),
        f"{clean_artist} {clean_title}".strip(),
        f"{artist} {title}".strip(),
    ):
        if q and q not in queries:
            queries.append(q)

    norm_target_title = re.sub(r"[^\w\s]", "", clean_title.lower()).strip()
    norm_primary_artist = re.sub(r"[^\w\s]", "", primary_artist.lower()).strip()

    preview_url: Optional[str] = None
    target_ext = ".m4a"

    # 1. Try Apple iTunes Search API (prefer best artist + title match)
    for q in queries:
        try:
            qs = urllib.parse.urlencode({"term": q, "entity": "song", "limit": 5})
            req = urllib.request.Request(
                f"https://itunes.apple.com/search?{qs}",
                headers={"User-Agent": "CrateForge/1.0"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                results = [item for item in (data.get("results") or []) if item.get("previewUrl")]
                results.sort(
                    key=lambda item: (
                        (1 if norm_primary_artist in re.sub(r"[^\w\s]", "", str(item.get("artistName", "")).lower()) else 0)
                        + (2 if norm_target_title and norm_target_title in re.sub(r"[^\w\s]", "", str(item.get("trackName", "")).lower()) else 0)
                    ),
                    reverse=True,
                )
                if results:
                    preview_url = str(results[0]["previewUrl"])
                    target_ext = ".m4a" if ".m4a" in preview_url else ".mp3"
                    break
        except Exception:
            continue

    # 2. Fallback to Deezer Public Search API (30s 128kbps .mp3 preview)
    if not preview_url:
        for q in queries:
            if not q:
                continue
            try:
                qs = urllib.parse.urlencode({"q": q, "limit": 2})
                req = urllib.request.Request(
                    f"https://api.deezer.com/search?{qs}",
                    headers={"User-Agent": "CrateForge/1.0"},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    for item in data.get("data") or []:
                        if item.get("preview"):
                            preview_url = str(item["preview"])
                            target_ext = ".mp3"
                            break
                if preview_url:
                    break
            except Exception:
                continue

    if not preview_url:
        return None

    try:
        req = urllib.request.Request(preview_url, headers={"User-Agent": "CrateForge/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            audio_bytes = resp.read()
        if len(audio_bytes) > 4096:
            out_path = cache_dir / f"preview_{digest}{target_ext}"
            out_path.write_bytes(audio_bytes)
            return out_path
    except Exception:
        return None

    return None


class BridgeHTTPRequestHandler(BaseHTTPRequestHandler):
    """Lightweight CORS-enabled JSON RPC handler for the CrateForge desktop frontend."""

    def log_message(self, format: str, *args: Any) -> None:
        return  # Keep stdout clean

    def _send_json(self, data: Dict[str, Any], status: int = 200) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self._send_json({"ok": True})

    def _serve_audio_file(self, audio_path: Path) -> None:
        if not audio_path.is_file():
            self._send_json({"ok": False, "error": f"Audio file not found: {audio_path}"}, status=404)
            return

        ext = audio_path.suffix.lower()
        mime_map = {
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".aif": "audio/aiff",
            ".aiff": "audio/aiff",
            ".flac": "audio/flac",
            ".m4a": "audio/mp4",
            ".aac": "audio/aac",
            ".ogg": "audio/ogg",
        }
        content_type = mime_map.get(ext, "audio/mpeg")
        file_size = audio_path.stat().st_size
        range_header = self.headers.get("Range")

        try:
            if range_header and range_header.startswith("bytes="):
                byte_range = range_header.split("=", 1)[1].split(",")[0].strip()
                start_str, end_str = (byte_range.split("-", 1) + [""])[:2]
                start = int(start_str) if start_str else 0
                end = int(end_str) if end_str else file_size - 1
                start = max(0, min(start, file_size - 1))
                end = max(start, min(end, file_size - 1))
                chunk_len = end - start + 1

                with audio_path.open("rb") as f:
                    f.seek(start)
                    data = f.read(chunk_len)

                self.send_response(206)
                self.send_header("Content-Type", content_type)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)
            else:
                data = audio_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self) -> None:
        if self.path.startswith("/api/state"):
            self._send_json(dispatch_action("dashboard_state", {}))
            return

        if self.path.startswith("/api/audio"):
            from urllib.parse import parse_qs, urlparse

            qs = parse_qs(urlparse(self.path).query)
            track_id_list = qs.get("id")
            artist_param = (qs.get("artist") or [""])[0]
            title_param = (qs.get("title") or [""])[0]

            if track_id_list:
                try:
                    tid = int(track_id_list[0])
                    with get_connection(DEFAULT_DB_PATH) as conn:
                        row = conn.execute(
                            "SELECT filepath, artist, title, source_type FROM tracks WHERE id = ?",
                            (tid,),
                        ).fetchone()
                    if row:
                        fp = str(row["filepath"] or "")
                        if row["source_type"] == "local" and "://" not in fp:
                            self._serve_audio_file(Path(fp).expanduser())
                            return
                        preview_path = _resolve_streaming_audio_preview(
                            str(row["artist"] or ""),
                            str(row["title"] or ""),
                        )
                        if preview_path:
                            self._serve_audio_file(preview_path)
                            return
                except Exception:
                    pass

            if artist_param or title_param:
                preview_path = _resolve_streaming_audio_preview(artist_param, title_param)
                if preview_path:
                    self._serve_audio_file(preview_path)
                    return

            self._send_json({"ok": False, "error": "Track audio preview not found"}, status=404)
            return

        dist_dir = (Path(__file__).resolve().parent.parent / "app" / "dist").resolve()
        clean_path = self.path.split("?", 1)[0].lstrip("/")
        target = dist_dir / (clean_path if clean_path else "index.html")
        if target.is_file() and dist_dir in target.resolve().parents:
            ext = target.suffix.lower()
            mime_map = {
                ".html": "text/html; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".svg": "image/svg+xml",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
                ".ico": "image/x-icon",
            }
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime_map.get(ext, "application/octet-stream"))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.end_headers()
            self.wfile.write(body)
            return

        self._send_json({"ok": True, "service": "CrateForge Engine Bridge"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        try:
            req = json.loads(raw_body)
            action = req.get("action", "dashboard_state")
            payload = req.get("payload", {})
            result = dispatch_action(action, payload)
            self._send_json(result, status=200)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=400)


class _ThreadingBridgeHTTPServer(ThreadingHTTPServer):
    """Multi-threaded HTTP server with address reuse so polling stays non-blocking."""

    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    parser = argparse.ArgumentParser(description="CrateForge Unified Engine Bridge.")
    parser.add_argument("action", nargs="?", default="dashboard_state", help="Bridge action name.")
    parser.add_argument("--payload", default="{}", help="JSON payload string.")
    parser.add_argument("--serve", action="store_true", help="Run local HTTP JSON bridge server.")
    parser.add_argument("--port", type=int, default=8765, help="Port for HTTP bridge server.")
    args = parser.parse_args()

    if args.serve:
        server = _ThreadingBridgeHTTPServer(("127.0.0.1", args.port), BridgeHTTPRequestHandler)
        print(f"[CrateForge Bridge] Listening on http://127.0.0.1:{args.port}", flush=True)
        server.serve_forever()
    else:
        try:
            payload_dict = json.loads(args.payload)
            out = dispatch_action(args.action, payload_dict)
            print(json.dumps(out))
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}))
            sys.exit(1)


if __name__ == "__main__":
    main()
