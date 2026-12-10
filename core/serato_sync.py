#!/usr/bin/env python3
"""
CrateForge Unified Serato Synchronizer (`core/serato_sync.py`).

Provides bidirectional synchronization between CrateForge and Serato DJ Pro:
1. Legacy binary `.crate` files in `~/Music/_Serato_/Subcrates/`
   - `[Primary Genre].crate`
   - `[Primary Genre]%%[Sub-Genre].crate`
2. Serato DJ Pro 3.x/5.0 Location SQLite database (`root.sqlite`)
   - Tracks local audio files on Location 3 (`/`)
   - Maintains container hierarchy, space_asset, and container_asset links
   - Increments `revision` in `serato` and `space` tables to notify Serato
3. Serato DJ Pro 3.x/5.0 Master SQLite database (`master.sqlite`)
   - Maintains global container hierarchy (local + streaming)
   - Manages `location_container` mappings for location 3 (local) and 5 (streaming)
   - Updates asset metadata (`genre`, `portable_id`, `time_modified`)
   - Triggers native Serato change-notification triggers
4. Streaming catalog synchronization (Tidal, Beatport, SoundCloud)
   - Updates Serato streaming XML and provider SQLite caches
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.file_router import (
    DEFAULT_LIBRARY_ROOT,
    sanitize_folder_name,
    write_id3_genre_tag,
)
from core.serato_crate import (
    DEFAULT_SERATO_SUBCRATES_DIR,
    SERATO_NESTED_DELIMITER,
    add_tracks_to_crate,
    normalize_serato_track_path,
    read_crate_file,
    remove_track_from_crate,
    update_genre_crates,
    write_crate_file,
)
from core.streaming_adapter import (
    PROVIDER_CONFIG,
    SERATO_APP_SUPPORT_LIBRARY_DIR,
    SERATO_METADATA_DIR,
    connect_serato_sqlite,
    sync_track_to_serato_provider_sqlite,
    write_serato_streaming_xml_genre,
)
from core.taxonomy import format_serato_genre, parse_serato_genre


def _connect_sqlite(path: Path) -> sqlite3.Connection:
    return connect_serato_sqlite(path, timeout=10.0)


def _clean_track_from_binary_crates(
    target_filepath: str | Path,
    genre: Optional[str] = None,
    subgenre: Optional[str] = None,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
) -> None:
    """Safely remove a track from specified or all CrateForge binary crate files."""
    if not subcrates_dir.exists():
        return

    safe_g = sanitize_folder_name(genre) if genre else ""
    safe_sub = sanitize_folder_name(subgenre) if subgenre else ""

    candidates: List[Path] = []
    if safe_g and safe_sub:
        candidates.append(subcrates_dir / f"{safe_g}{SERATO_NESTED_DELIMITER}{safe_sub}.crate")
    elif safe_g:
        candidates.append(subcrates_dir / f"{safe_g}.crate")
        candidates.extend(subcrates_dir.glob(f"{safe_g}{SERATO_NESTED_DELIMITER}*.crate"))
    else:
        candidates.extend(subcrates_dir.glob("*.crate"))

    for crate_p in candidates:
        if crate_p.is_file():
            remove_track_from_crate(crate_p, target_filepath)


def sync_track_to_root_sqlite(
    filepath: str | Path,
    primary_genre: str,
    subgenre: str,
    old_genre: Optional[str] = None,
    old_subgenre: Optional[str] = None,
) -> bool:
    """
    Synchronizes a local audio track into Serato DJ Pro's `root.sqlite` database.
    Manages parent genre container and sub-genre container under 'Serato Library root' (id=1).
    """
    root_sqlite = SERATO_APP_SUPPORT_LIBRARY_DIR / "root.sqlite"
    if not root_sqlite.is_file():
        return False

    norm_path = normalize_serato_track_path(filepath)
    file_name = Path(filepath).name
    safe_parent = sanitize_folder_name(primary_genre)
    safe_sub = sanitize_folder_name(subgenre) if subgenre else ""
    combined_genre = format_serato_genre(primary_genre, subgenre)
    now_ts = int(time.time())

    try:
        rconn = _connect_sqlite(root_sqlite)
        with rconn:
            # 1. Locate or insert asset
            asset = rconn.execute(
                "SELECT id, revision FROM asset WHERE portable_id = ? OR file_name = ? LIMIT 1",
                (norm_path, file_name),
            ).fetchone()

            rev = rconn.execute("SELECT revision FROM serato LIMIT 1").fetchone()[0] + 1

            if asset:
                asset_id = int(asset["id"])
                rconn.execute(
                    "UPDATE asset SET revision = ?, portable_id = ?, genre = ?, time_modified = ? WHERE id = ?",
                    (rev, norm_path, combined_genre, now_ts, asset_id),
                )
            else:
                cur = rconn.execute(
                    """
                    INSERT INTO asset (
                        revision, portable_id, file_name, type, format, artist, name, genre,
                        time_added, time_modified, is_missing, is_readonly, is_corrupt
                    ) VALUES (?, ?, ?, 'audio', 'mp3', '', ?, ?, ?, ?, 0, 0, 0)
                    """,
                    (rev, norm_path, file_name, Path(filepath).stem, combined_genre, now_ts, now_ts),
                )
                asset_id = int(cur.lastrowid)

            # 2. Ensure space_asset exists (space_id = 1)
            sa = rconn.execute(
                "SELECT id FROM space_asset WHERE asset_id = ? AND space_id = 1 LIMIT 1",
                (asset_id,),
            ).fetchone()
            if sa:
                sa_id = int(sa["id"])
            else:
                cur = rconn.execute(
                    "INSERT INTO space_asset (asset_id, space_id, revision) VALUES (?, 1, ?)",
                    (asset_id, rev),
                )
                sa_id = int(cur.lastrowid)

            # 3. Locate or create parent container under Serato Library root (parent_id = 1)
            p_cont = rconn.execute(
                "SELECT id FROM container WHERE parent_id = 1 AND LOWER(name) = LOWER(?) AND type = 1 LIMIT 1",
                (safe_parent,),
            ).fetchone()
            if p_cont:
                parent_cid = int(p_cont["id"])
                rconn.execute("UPDATE container SET expanded = 1 WHERE id = ?", (parent_cid,))
            else:
                max_order = (
                    rconn.execute("SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = 1").fetchone()[0] or 0
                )
                cur = rconn.execute(
                    """
                    INSERT INTO container (revision, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                    VALUES (?, 1, ?, 1, ?, 1, ?, 1, '')
                    """,
                    (rev, safe_parent, int(max_order) + 1, now_ts),
                )
                parent_cid = int(cur.lastrowid)

            # 4. Locate or create subgenre container under parent container
            sub_cid = None
            if safe_sub:
                s_cont = rconn.execute(
                    "SELECT id FROM container WHERE parent_id = ? AND LOWER(name) = LOWER(?) AND type = 1 LIMIT 1",
                    (parent_cid, safe_sub),
                ).fetchone()
                if s_cont:
                    sub_cid = int(s_cont["id"])
                    rconn.execute("UPDATE container SET expanded = 1 WHERE id = ?", (sub_cid,))
                else:
                    max_sub_order = (
                        rconn.execute(
                            "SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = ?",
                            (parent_cid,),
                        ).fetchone()[0] or 0
                    )
                    cur = rconn.execute(
                        """
                        INSERT INTO container (revision, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                        VALUES (?, ?, ?, 1, ?, 1, ?, 1, '')
                        """,
                        (rev, parent_cid, safe_sub, int(max_sub_order) + 1, now_ts),
                    )
                    sub_cid = int(cur.lastrowid)

            # 5. Clean up old container_asset links if re-classifying
            # Remove from sibling subcrates under parent_cid
            other_sub_cids = [
                int(r["id"])
                for r in rconn.execute(
                    "SELECT id FROM container WHERE parent_id = ? AND id != ?",
                    (parent_cid, sub_cid or 0),
                ).fetchall()
            ]
            # Also remove from old_genre containers if old_genre was different
            if old_genre and sanitize_folder_name(old_genre) != safe_parent:
                old_p_cont = rconn.execute(
                    "SELECT id FROM container WHERE parent_id = 1 AND LOWER(name) = LOWER(?) LIMIT 1",
                    (sanitize_folder_name(old_genre),),
                ).fetchone()
                if old_p_cont:
                    other_sub_cids.append(int(old_p_cont["id"]))
                    for r in rconn.execute("SELECT id FROM container WHERE parent_id = ?", (old_p_cont["id"],)).fetchall():
                        other_sub_cids.append(int(r["id"]))

            if other_sub_cids:
                q = ",".join(str(cid) for cid in other_sub_cids)
                rconn.execute(
                    f"DELETE FROM container_asset WHERE space_asset_id = ? AND container_id IN ({q})",
                    (sa_id,),
                )

            # 6. Ensure container_asset links exist for parent and subgenre
            target_cids = [parent_cid]
            if sub_cid:
                target_cids.append(sub_cid)

            for cid in target_cids:
                existing = rconn.execute(
                    "SELECT id FROM container_asset WHERE container_id = ? AND space_asset_id = ? LIMIT 1",
                    (cid, sa_id),
                ).fetchone()
                if not existing:
                    max_lo = (
                        rconn.execute(
                            "SELECT COALESCE(MAX(list_order), 0) FROM container_asset WHERE container_id = ?",
                            (cid,),
                        ).fetchone()[0] or 0
                    )
                    rconn.execute(
                        """
                        INSERT INTO container_asset (revision, container_id, space_asset_id, list_order, time_added)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (rev, cid, sa_id, int(max_lo) + 1, now_ts),
                    )

            # 7. Bump revision in serato and space tables
            rconn.execute("UPDATE serato SET revision = ?", (rev,))
            rconn.execute("UPDATE space SET revision = ? WHERE id = 1", (rev,))

        rconn.close()
        return True
    except Exception as e:
        print(f"[serato_sync] root.sqlite sync failed: {e}")
        return False


def sync_track_to_master_sqlite(
    filepath: str | Path,
    primary_genre: str,
    subgenre: str,
    location_id: int = 3,
    old_genre: Optional[str] = None,
    old_subgenre: Optional[str] = None,
) -> bool:
    """
    Synchronizes a track (local location_id=3 or streaming location_id=5) into Serato DJ Pro's
    `master.sqlite` database. Maintains container hierarchy under 'Serato Library root' (id=8)
    and location_container mappings.
    """
    master_sqlite = SERATO_APP_SUPPORT_LIBRARY_DIR / "master.sqlite"
    if not master_sqlite.is_file():
        return False

    norm_path = normalize_serato_track_path(filepath)
    file_name = Path(filepath).name if location_id == 3 else norm_path
    safe_parent = sanitize_folder_name(primary_genre)
    safe_sub = sanitize_folder_name(subgenre) if subgenre else ""
    combined_genre = format_serato_genre(primary_genre, subgenre)
    now_ts = int(time.time())

    try:
        mconn = _connect_sqlite(master_sqlite)
        with mconn:
            # 1. Locate or insert asset in master.sqlite
            asset = mconn.execute(
                "SELECT id FROM asset WHERE portable_id = ? OR file_name = ? LIMIT 1",
                (norm_path, file_name),
            ).fetchone()

            if asset:
                asset_id = int(asset["id"])
                mconn.execute(
                    "UPDATE asset SET portable_id = ?, genre = ?, time_modified = ? WHERE id = ?",
                    (norm_path, combined_genre, now_ts, asset_id),
                )
            else:
                cur = mconn.execute(
                    """
                    INSERT INTO asset (
                        location_id, external_id, portable_id, file_name, type, format, artist, name, genre,
                        time_added, time_modified, is_missing, is_readonly, is_corrupt
                    ) VALUES (?, 0, ?, ?, 'audio', 'mp3', '', ?, ?, ?, ?, 0, 0, 0)
                    """,
                    (location_id, norm_path, file_name, Path(filepath).stem, combined_genre, now_ts, now_ts),
                )
                asset_id = int(cur.lastrowid)

            # 2. Ensure space_asset exists (space_id = 8)
            sa = mconn.execute(
                "SELECT id FROM space_asset WHERE asset_id = ? AND space_id = 8 LIMIT 1",
                (asset_id,),
            ).fetchone()
            if sa:
                sa_id = int(sa["id"])
            else:
                cur = mconn.execute(
                    "INSERT INTO space_asset (asset_id, space_id) VALUES (?, 8)",
                    (asset_id,),
                )
                sa_id = int(cur.lastrowid)

            # 3. Locate or create parent container under Serato Library root (parent_id = 8)
            p_cont = mconn.execute(
                "SELECT id FROM container WHERE parent_id = 8 AND LOWER(name) = LOWER(?) AND type = 1 LIMIT 1",
                (safe_parent,),
            ).fetchone()
            if p_cont:
                parent_cid = int(p_cont["id"])
                mconn.execute("UPDATE container SET expanded = 1 WHERE id = ?", (parent_cid,))
            else:
                max_order = (
                    mconn.execute("SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = 8").fetchone()[0] or 0
                )
                cur = mconn.execute(
                    """
                    INSERT INTO container (parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                    VALUES (8, ?, 1, ?, 8, ?, 1, '')
                    """,
                    (safe_parent, int(max_order) + 1, now_ts),
                )
                parent_cid = int(cur.lastrowid)

            # 4. Locate or create subgenre container under parent container
            sub_cid = None
            if safe_sub:
                s_cont = mconn.execute(
                    "SELECT id FROM container WHERE parent_id = ? AND LOWER(name) = LOWER(?) AND type = 1 LIMIT 1",
                    (parent_cid, safe_sub),
                ).fetchone()
                if s_cont:
                    sub_cid = int(s_cont["id"])
                    mconn.execute("UPDATE container SET expanded = 1 WHERE id = ?", (sub_cid,))
                else:
                    max_sub_order = (
                        mconn.execute(
                            "SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = ?",
                            (parent_cid,),
                        ).fetchone()[0] or 0
                    )
                    cur = mconn.execute(
                        """
                        INSERT INTO container (parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                        VALUES (?, ?, 1, ?, 8, ?, 1, '')
                        """,
                        (parent_cid, safe_sub, int(max_sub_order) + 1, now_ts),
                    )
                    sub_cid = int(cur.lastrowid)

            # 5. Ensure location_container exists for location_id
            target_cids = [parent_cid]
            if sub_cid:
                target_cids.append(sub_cid)

            # Look up external_container_id from root.sqlite (location 3) or tidal.sqlite (location 5)
            ext_cids: Dict[int, Optional[int]] = {}
            if location_id == 3:
                root_sqlite = SERATO_APP_SUPPORT_LIBRARY_DIR / "root.sqlite"
                if root_sqlite.is_file():
                    try:
                        rconn = _connect_sqlite(root_sqlite)
                        p_r = rconn.execute("SELECT id FROM container WHERE parent_id = 1 AND LOWER(name) = LOWER(?) LIMIT 1", (safe_parent,)).fetchone()
                        if p_r:
                            ext_cids[parent_cid] = int(p_r["id"])
                            if sub_cid:
                                s_r = rconn.execute("SELECT id FROM container WHERE parent_id = ? AND LOWER(name) = LOWER(?) LIMIT 1", (p_r["id"], safe_sub)).fetchone()
                                if s_r:
                                    ext_cids[sub_cid] = int(s_r["id"])
                        rconn.close()
                    except Exception:
                        pass
            elif location_id == 5:
                tidal_sqlite = SERATO_APP_SUPPORT_LIBRARY_DIR / "tidal.sqlite"
                if tidal_sqlite.is_file():
                    try:
                        tconn = _connect_sqlite(tidal_sqlite)
                        p_t = tconn.execute("SELECT id FROM container WHERE parent_id = 98 AND LOWER(name) = LOWER(?) LIMIT 1", (safe_parent,)).fetchone()
                        if p_t:
                            ext_cids[parent_cid] = int(p_t["id"])
                            if sub_cid:
                                s_t = tconn.execute("SELECT id FROM container WHERE parent_id = ? AND LOWER(name) = LOWER(?) LIMIT 1", (p_t["id"], safe_sub)).fetchone()
                                if s_t:
                                    ext_cids[sub_cid] = int(s_t["id"])
                        tconn.close()
                    except Exception:
                        pass

            target_lcs: List[int] = []
            for cid in target_cids:
                ext_cid = ext_cids.get(cid)
                lc = mconn.execute(
                    "SELECT id, external_container_id FROM location_container WHERE container_id = ? AND location_id = ? LIMIT 1",
                    (cid, location_id),
                ).fetchone()
                if lc:
                    lc_id = int(lc["id"])
                    if ext_cid and lc["external_container_id"] != ext_cid:
                        mconn.execute("UPDATE location_container SET external_container_id = ? WHERE id = ?", (ext_cid, lc_id))
                    target_lcs.append(lc_id)
                else:
                    cur = mconn.execute(
                        "INSERT INTO location_container (container_id, location_id, external_container_id) VALUES (?, ?, ?)",
                        (cid, location_id, ext_cid),
                    )
                    target_lcs.append(int(cur.lastrowid))

            # 6. Clean up old container_asset links from old / sibling subcrates
            other_sub_lcs = [
                int(r["id"])
                for r in mconn.execute(
                    """
                    SELECT lc.id FROM location_container lc
                    JOIN container c ON c.id = lc.container_id
                    WHERE c.parent_id = ? AND c.id != ? AND lc.location_id = ?
                    """,
                    (parent_cid, sub_cid or 0, location_id),
                ).fetchall()
            ]
            if old_genre and sanitize_folder_name(old_genre) != safe_parent:
                old_p_cont = mconn.execute(
                    "SELECT id FROM container WHERE parent_id = 8 AND LOWER(name) = LOWER(?) LIMIT 1",
                    (sanitize_folder_name(old_genre),),
                ).fetchone()
                if old_p_cont:
                    old_lcs = [
                        int(r["id"])
                        for r in mconn.execute(
                            """
                            SELECT lc.id FROM location_container lc
                            JOIN container c ON c.id = lc.container_id
                            WHERE (c.id = ? OR c.parent_id = ?) AND lc.location_id = ?
                            """,
                            (old_p_cont["id"], old_p_cont["id"], location_id),
                        ).fetchall()
                    ]
                    other_sub_lcs.extend(old_lcs)

            if other_sub_lcs:
                q = ",".join(str(lc_id) for lc_id in other_sub_lcs)
                mconn.execute(
                    f"DELETE FROM container_asset WHERE asset_id = ? AND location_container_id IN ({q})",
                    (asset_id,),
                )

            # 7. Insert container_asset links
            for lc_id in target_lcs:
                existing = mconn.execute(
                    "SELECT id FROM container_asset WHERE asset_id = ? AND location_container_id = ? LIMIT 1",
                    (asset_id, lc_id),
                ).fetchone()
                if not existing:
                    max_lo = (
                        mconn.execute(
                            "SELECT COALESCE(MAX(list_order), 0) FROM container_asset WHERE location_container_id = ?",
                            (lc_id,),
                        ).fetchone()[0] or 0
                    )
                    mconn.execute(
                        """
                        INSERT INTO container_asset (
                            asset_id, location_container_id, space_asset_id, external_container_asset_id, list_order, time_added
                        ) VALUES (?, ?, ?, 0, ?, ?)
                        """,
                        (asset_id, lc_id, sa_id, int(max_lo) + 1, now_ts),
                    )

            # 8. Notify Serato of updated containers and increment revision
            for cid in target_cids:
                mconn.execute("INSERT OR IGNORE INTO updated_container (container_id) VALUES (?)", (cid,))
            mconn.execute("UPDATE location SET revision = revision + 1 WHERE id = ?", (location_id,))

        mconn.close()
        return True
    except Exception as e:
        print(f"[serato_sync] master.sqlite sync failed: {e}")
        return False


def remove_track_from_serato_sqlite(
    filepath: str | Path,
    genre: Optional[str] = None,
    subgenre: Optional[str] = None,
) -> None:
    """
    Removes a track's container membership links from both `root.sqlite` and `master.sqlite`.
    """
    norm_path = normalize_serato_track_path(filepath)
    file_name = Path(filepath).name

    # 1. Root SQLite
    root_sqlite = SERATO_APP_SUPPORT_LIBRARY_DIR / "root.sqlite"
    if root_sqlite.is_file():
        try:
            rconn = _connect_sqlite(root_sqlite)
            with rconn:
                asset = rconn.execute(
                    "SELECT id FROM asset WHERE portable_id = ? OR file_name = ? LIMIT 1",
                    (norm_path, file_name),
                ).fetchone()
                if asset:
                    asset_id = int(asset["id"])
                    sa = rconn.execute("SELECT id FROM space_asset WHERE asset_id = ?", (asset_id,)).fetchone()
                    if sa:
                        sa_id = int(sa["id"])
                        if genre and subgenre:
                            safe_p = sanitize_folder_name(genre)
                            safe_s = sanitize_folder_name(subgenre)
                            c = rconn.execute(
                                """
                                SELECT s.id FROM container s
                                JOIN container p ON p.id = s.parent_id
                                WHERE LOWER(p.name) = LOWER(?) AND LOWER(s.name) = LOWER(?) LIMIT 1
                                """,
                                (safe_p, safe_s),
                            ).fetchone()
                            if c:
                                rconn.execute(
                                    "DELETE FROM container_asset WHERE container_id = ? AND space_asset_id = ?",
                                    (c["id"], sa_id),
                                )
                        elif genre:
                            safe_p = sanitize_folder_name(genre)
                            p = rconn.execute(
                                "SELECT id FROM container WHERE LOWER(name) = LOWER(?) AND parent_id = 1 LIMIT 1",
                                (safe_p,),
                            ).fetchone()
                            if p:
                                cids = [int(p["id"])] + [
                                    int(r["id"]) for r in rconn.execute("SELECT id FROM container WHERE parent_id = ?", (p["id"],)).fetchall()
                                ]
                                q = ",".join(str(i) for i in cids)
                                rconn.execute(
                                    f"DELETE FROM container_asset WHERE container_id IN ({q}) AND space_asset_id = ?",
                                    (sa_id,),
                                )
                        else:
                            rconn.execute("DELETE FROM container_asset WHERE space_asset_id = ?", (sa_id,))

                        rev = rconn.execute("SELECT revision FROM serato LIMIT 1").fetchone()[0] + 1
                        rconn.execute("UPDATE serato SET revision = ?", (rev,))
                        rconn.execute("UPDATE space SET revision = ? WHERE id = 1", (rev,))
            rconn.close()
        except Exception as e:
            print(f"[serato_sync] remove root.sqlite failed: {e}")

    # 2. Master SQLite
    master_sqlite = SERATO_APP_SUPPORT_LIBRARY_DIR / "master.sqlite"
    if master_sqlite.is_file():
        try:
            mconn = _connect_sqlite(master_sqlite)
            with mconn:
                asset = mconn.execute(
                    "SELECT id, location_id FROM asset WHERE portable_id = ? OR file_name = ? LIMIT 1",
                    (norm_path, file_name),
                ).fetchone()
                if asset:
                    asset_id = int(asset["id"])
                    loc_id = int(asset["location_id"] or 3)
                    if genre and subgenre:
                        safe_p = sanitize_folder_name(genre)
                        safe_s = sanitize_folder_name(subgenre)
                        c = mconn.execute(
                            """
                            SELECT s.id FROM container s
                            JOIN container p ON p.id = s.parent_id
                            WHERE LOWER(p.name) = LOWER(?) AND LOWER(s.name) = LOWER(?) LIMIT 1
                            """,
                            (safe_p, safe_s),
                        ).fetchone()
                        if c:
                            lc = mconn.execute("SELECT id FROM location_container WHERE container_id = ? AND location_id = ?", (c["id"], loc_id)).fetchone()
                            if lc:
                                mconn.execute("DELETE FROM container_asset WHERE asset_id = ? AND location_container_id = ?", (asset_id, lc["id"]))
                    elif genre:
                        safe_p = sanitize_folder_name(genre)
                        p = mconn.execute("SELECT id FROM container WHERE LOWER(name) = LOWER(?) AND parent_id = 8 LIMIT 1", (safe_p,)).fetchone()
                        if p:
                            cids = [int(p["id"])] + [int(r["id"]) for r in mconn.execute("SELECT id FROM container WHERE parent_id = ?", (p["id"],)).fetchall()]
                            lcs = [int(r["id"]) for r in mconn.execute(f"SELECT id FROM location_container WHERE container_id IN ({','.join(str(i) for i in cids)}) AND location_id = ?", (loc_id,)).fetchall()]
                            if lcs:
                                mconn.execute(f"DELETE FROM container_asset WHERE asset_id = ? AND location_container_id IN ({','.join(str(i) for i in lcs)})", (asset_id,))
                    else:
                        mconn.execute("DELETE FROM container_asset WHERE asset_id = ?", (asset_id,))

                    mconn.execute("UPDATE location SET revision = revision + 1 WHERE id = ?", (loc_id,))
            mconn.close()
        except Exception as e:
            print(f"[serato_sync] remove master.sqlite failed: {e}")


def sync_track_to_serato(
    filepath: str | Path,
    primary_genre: str,
    subgenre: str,
    old_filepath: Optional[str | Path] = None,
    old_genre: Optional[str] = None,
    old_subgenre: Optional[str] = None,
    source_type: str = "local",
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
) -> Dict[str, Any]:
    """
    Authoritative single-point synchronization for a track across all Serato systems:
    1. Legacy binary crates (.crate)
    2. root.sqlite (local tracks)
    3. master.sqlite (local and streaming tracks)
    4. Streaming XML and provider SQLite (if streaming)
    """
    results: Dict[str, Any] = {
        "crate_files": False,
        "root_sqlite": False,
        "master_sqlite": False,
        "streaming_xml": False,
    }

    if not primary_genre or not primary_genre.strip():
        # Untagged or reset: remove from all managed Serato crates and databases
        if old_filepath:
            _clean_track_from_binary_crates(old_filepath, old_genre, old_subgenre, subcrates_dir=subcrates_dir)
            remove_track_from_serato_sqlite(old_filepath, old_genre, old_subgenre)
        _clean_track_from_binary_crates(filepath, old_genre, old_subgenre, subcrates_dir=subcrates_dir)
        remove_track_from_serato_sqlite(filepath, old_genre, old_subgenre)
        return results

    # 1. Update binary .crate files
    # Clean old path if path or genre changed
    if old_filepath and (str(old_filepath) != str(filepath) or old_genre != primary_genre or old_subgenre != subgenre):
        _clean_track_from_binary_crates(old_filepath, old_genre, old_subgenre, subcrates_dir=subcrates_dir)

    crate_res = update_genre_crates(
        filepath=filepath,
        primary_genre=primary_genre,
        subgenre=subgenre,
        subcrates_dir=subcrates_dir,
    )
    results["crate_files"] = bool(crate_res.parent_crate_path)

    # 2. Update Serato SQLite databases
    if source_type == "local":
        results["root_sqlite"] = sync_track_to_root_sqlite(
            filepath=filepath,
            primary_genre=primary_genre,
            subgenre=subgenre,
            old_genre=old_genre,
            old_subgenre=old_subgenre,
        )
        results["master_sqlite"] = sync_track_to_master_sqlite(
            filepath=filepath,
            primary_genre=primary_genre,
            subgenre=subgenre,
            location_id=3,
            old_genre=old_genre,
            old_subgenre=old_subgenre,
        )
    else:
        # Streaming track (location 5)
        raw_fp = str(filepath)
        prov = "tidal"
        if "://" in raw_fp:
            prov = raw_fp.split("://", 1)[1].split("/", 1)[0]
        write_serato_streaming_xml_genre(prov, raw_fp, primary_genre, subgenre)
        sync_track_to_serato_provider_sqlite(prov, raw_fp, primary_genre, subgenre)
        results["streaming_xml"] = True
        results["master_sqlite"] = sync_track_to_master_sqlite(
            filepath=filepath,
            primary_genre=primary_genre,
            subgenre=subgenre,
            location_id=5,
            old_genre=old_genre,
            old_subgenre=old_subgenre,
        )

    return results


def sync_track_title_to_serato(
    filepath: str | Path,
    new_title: str,
    serato_library_dir: Optional[Path] = None,
) -> Dict[str, bool]:
    """
    Synchronize an updated track title (`asset.name`) into Serato DJ Pro's
    `root.sqlite` and `master.sqlite` databases.
    """
    results: Dict[str, bool] = {"root_sqlite": False, "master_sqlite": False}
    clean_title = (new_title or "").strip()
    if not clean_title:
        return results

    lib_dir = Path(serato_library_dir) if serato_library_dir is not None else SERATO_APP_SUPPORT_LIBRARY_DIR
    norm_path = normalize_serato_track_path(filepath)
    file_name = Path(filepath).name
    now_ts = int(time.time())

    root_sqlite = lib_dir / "root.sqlite"
    if root_sqlite.is_file():
        rconn: Optional[sqlite3.Connection] = None
        try:
            rconn = _connect_sqlite(root_sqlite)
            with rconn:
                asset = rconn.execute(
                    """
                    SELECT id FROM asset
                    WHERE portable_id = ? OR file_name = ?
                    ORDER BY CASE WHEN portable_id = ? THEN 0 ELSE 1 END
                    LIMIT 1
                    """,
                    (norm_path, file_name, norm_path),
                ).fetchone()
                if asset:
                    asset_id = int(asset["id"])
                    rev_row = rconn.execute("SELECT revision FROM serato LIMIT 1").fetchone()
                    rev = (int(rev_row[0]) if rev_row and rev_row[0] is not None else 0) + 1
                    rconn.execute(
                        "UPDATE asset SET name = ?, revision = ?, time_modified = ? WHERE id = ?",
                        (clean_title, rev, now_ts, asset_id),
                    )
                    rconn.execute("UPDATE serato SET revision = ?", (rev,))
                    rconn.execute("UPDATE space SET revision = ? WHERE id = 1", (rev,))
                    results["root_sqlite"] = True
        except Exception as e:
            print(f"[serato_sync] root.sqlite title sync failed: {e}")
        finally:
            if rconn is not None:
                try:
                    rconn.close()
                except Exception:
                    pass

    master_sqlite = lib_dir / "master.sqlite"
    if master_sqlite.is_file():
        mconn: Optional[sqlite3.Connection] = None
        try:
            mconn = _connect_sqlite(master_sqlite)
            with mconn:
                asset = mconn.execute(
                    """
                    SELECT id FROM asset
                    WHERE portable_id = ? OR file_name = ?
                    ORDER BY CASE WHEN portable_id = ? THEN 0 ELSE 1 END
                    LIMIT 1
                    """,
                    (norm_path, file_name, norm_path),
                ).fetchone()
                if asset:
                    asset_id = int(asset["id"])
                    mconn.execute(
                        "UPDATE asset SET name = ?, time_modified = ? WHERE id = ?",
                        (clean_title, now_ts, asset_id),
                    )
                    mconn.execute("UPDATE location SET revision = revision + 1 WHERE id = 3")
                    results["master_sqlite"] = True
        except Exception as e:
            print(f"[serato_sync] master.sqlite title sync failed: {e}")
        finally:
            if mconn is not None:
                try:
                    mconn.close()
                except Exception:
                    pass

    return results


def _rewrite_crate_track_prefix(crate_path: Path, old_prefix: str, new_prefix: str) -> None:
    """Rewrite normalized local track path prefixes inside a binary `.crate` file if present."""
    if not crate_path.is_file() or not old_prefix or old_prefix == new_prefix:
        return
    parsed = read_crate_file(crate_path)
    changed = False
    updated_tracks: List[str] = []
    for t in parsed.tracks:
        if old_prefix in t:
            updated_tracks.append(t.replace(old_prefix, new_prefix))
            changed = True
        else:
            updated_tracks.append(t)
    if changed:
        write_crate_file(
            crate_path,
            updated_tracks,
            version=parsed.version,
            preserved_tlv_blocks=parsed.preserved_tlv_blocks,
        )


def _merge_crate_into(old_crate: Path, new_crate: Path) -> None:
    """Rename `old_crate` to `new_crate`, or merge tracks if `new_crate` already exists."""
    if not old_crate.is_file() or old_crate == new_crate:
        return
    if new_crate.is_file():
        existing = read_crate_file(old_crate).tracks
        add_tracks_to_crate(new_crate, existing)
        old_crate.unlink(missing_ok=True)
    else:
        old_crate.rename(new_crate)


def _update_asset_genre_column(
    conn: sqlite3.Connection,
    item_type: str,
    old_clean: str,
    new_clean: str,
    parent_genre: Optional[str] = None,
) -> int:
    """Update `asset.genre` strings matching a renamed genre or subgenre (`Genre - Subgenre` or `Genre / Subgenre`)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(asset)").fetchall()}
    if "genre" not in cols:
        return 0

    changed = 0
    if item_type == "genre":
        old_variants = {old_clean, sanitize_folder_name(old_clean)}
        for old_v in old_variants:
            cur = conn.execute(
                "UPDATE asset SET genre = ? WHERE genre = ?",
                (new_clean, old_v),
            )
            changed += cur.rowcount
            for sep in (" - ", " / "):
                rows = conn.execute(
                    "SELECT id, genre FROM asset WHERE genre LIKE ?",
                    (f"{old_v}{sep}%",),
                ).fetchall()
                for r in rows:
                    suffix = r["genre"][len(old_v):]
                    conn.execute("UPDATE asset SET genre = ? WHERE id = ?", (f"{new_clean}{suffix}", r["id"]))
                    changed += 1
    elif item_type == "subgenre" and parent_genre:
        p_clean = parent_genre.strip()
        p_variants = {p_clean, sanitize_folder_name(p_clean)}
        old_variants = {old_clean, sanitize_folder_name(old_clean)}
        for sep in (" - ", " / "):
            new_tag = f"{p_clean}{sep}{new_clean}"
            for p_v in p_variants:
                for old_v in old_variants:
                    cur = conn.execute(
                        "UPDATE asset SET genre = ? WHERE LOWER(genre) = LOWER(?)",
                        (new_tag, f"{p_v}{sep}{old_v}"),
                    )
                    changed += cur.rowcount
    return changed


def _merge_flat_container(
    conn: sqlite3.Connection,
    old_id: int,
    dest_id: int,
) -> None:
    """Merge `container_asset` and child containers from `old_id` into `dest_id`, then delete `old_id`."""
    if old_id == dest_id:
        return
    # Merge any child containers (when merging two top-level genre containers)
    for child in conn.execute(
        "SELECT id, name FROM container WHERE parent_id = ? AND type = 1",
        (old_id,),
    ).fetchall():
        dup_child = conn.execute(
            "SELECT id FROM container WHERE parent_id = ? AND name = ? AND type = 1 LIMIT 1",
            (dest_id, child["name"]),
        ).fetchone()
        if dup_child:
            _merge_flat_container(conn, int(child["id"]), int(dup_child["id"]))
        else:
            conn.execute("UPDATE container SET parent_id = ? WHERE id = ?", (dest_id, int(child["id"])))

    existing_sas = {
        int(r["space_asset_id"])
        for r in conn.execute(
            "SELECT space_asset_id FROM container_asset WHERE container_id = ?",
            (dest_id,),
        ).fetchall()
    }
    max_order = (
        conn.execute(
            "SELECT COALESCE(MAX(list_order), 0) FROM container_asset WHERE container_id = ?",
            (dest_id,),
        ).fetchone()[0]
        or 0
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(container_asset)").fetchall()}
    has_rev = "revision" in cols
    next_rev = 1
    if has_rev:
        rev_row = conn.execute("SELECT revision FROM serato LIMIT 1").fetchone()
        if rev_row and rev_row[0] is not None:
            next_rev = int(rev_row[0]) + 1

    for row in conn.execute(
        "SELECT id, space_asset_id, time_added FROM container_asset WHERE container_id = ? ORDER BY list_order ASC",
        (old_id,),
    ).fetchall():
        sa_id = int(row["space_asset_id"])
        if sa_id not in existing_sas:
            existing_sas.add(sa_id)
            max_order += 1
            if has_rev:
                conn.execute(
                    "INSERT INTO container_asset (revision, container_id, space_asset_id, list_order, time_added) VALUES (?, ?, ?, ?, ?)",
                    (next_rev, dest_id, sa_id, max_order, row["time_added"]),
                )
            else:
                conn.execute(
                    "INSERT INTO container_asset (container_id, space_asset_id, list_order, time_added) VALUES (?, ?, ?, ?)",
                    (dest_id, sa_id, max_order, row["time_added"]),
                )
    conn.execute("DELETE FROM container_asset WHERE container_id = ?", (old_id,))
    conn.execute("DELETE FROM container WHERE id = ?", (old_id,))


def _rename_in_flat_serato_sqlite(
    sqlite_path: Path,
    item_type: str,
    old_clean: str,
    new_clean: str,
    parent_genre: Optional[str] = None,
    default_root_parent_id: Optional[int] = None,
) -> bool:
    """
    Rename or merge a genre/subgenre container (and update `asset.genre` + revisions)
    inside `root.sqlite` or a streaming provider SQLite (`tidal.sqlite`, etc.).
    """
    if not sqlite_path.is_file():
        return False

    conn = _connect_sqlite(sqlite_path)
    try:
        with conn:
            root_row = conn.execute(
                "SELECT id FROM container WHERE name = 'Serato Library root' AND type = 0 LIMIT 1"
            ).fetchone()
            root_parent_id = int(root_row["id"]) if root_row else default_root_parent_id
            if root_parent_id is None:
                conn.close()
                return False

            rev_row = conn.execute("SELECT revision FROM serato LIMIT 1").fetchone()
            new_rev = int(rev_row[0]) + 1 if (rev_row and rev_row[0] is not None) else 1

            old_safe = sanitize_folder_name(old_clean)
            new_safe = sanitize_folder_name(new_clean)
            old_names = list(dict.fromkeys([old_clean, old_safe]))

            target_parent_id: Optional[int] = None
            if item_type == "genre":
                target_parent_id = root_parent_id
            elif item_type == "subgenre" and parent_genre:
                p_clean = parent_genre.strip()
                p_safe = sanitize_folder_name(p_clean)
                p_row = conn.execute(
                    "SELECT id FROM container WHERE parent_id = ? AND type = 1 AND name IN (?, ?) LIMIT 1",
                    (root_parent_id, p_clean, p_safe),
                ).fetchone()
                if p_row:
                    target_parent_id = int(p_row["id"])

            changed = False
            if target_parent_id is not None:
                placeholders = ",".join("?" * len(old_names))
                old_rows = conn.execute(
                    f"SELECT id, name FROM container WHERE parent_id = ? AND type = 1 AND name IN ({placeholders}) ORDER BY id ASC",
                    [target_parent_id] + old_names,
                ).fetchall()
                old_ids = [int(r["id"]) for r in old_rows]

                if old_ids:
                    dest_row = conn.execute(
                        "SELECT id FROM container WHERE parent_id = ? AND type = 1 AND name = ? LIMIT 1",
                        (target_parent_id, new_safe),
                    ).fetchone()
                    if dest_row and int(dest_row["id"]) not in old_ids:
                        dest_id = int(dest_row["id"])
                        for oid in old_ids:
                            _merge_flat_container(conn, oid, dest_id)
                        conn.execute("UPDATE container SET revision = ? WHERE id = ?", (new_rev, dest_id))
                    else:
                        keep_id = old_ids[0]
                        conn.execute(
                            "UPDATE container SET name = ?, revision = ? WHERE id = ?",
                            (new_safe, new_rev, keep_id),
                        )
                        for extra_id in old_ids[1:]:
                            _merge_flat_container(conn, extra_id, keep_id)
                    changed = True

            asset_changes = _update_asset_genre_column(
                conn,
                item_type=item_type,
                old_clean=old_clean,
                new_clean=new_clean,
                parent_genre=parent_genre,
            )
            if asset_changes > 0:
                changed = True

            if changed:
                conn.execute("UPDATE serato SET revision = ?", (new_rev,))
                space_cols = {r[1] for r in conn.execute("PRAGMA table_info(space)").fetchall()}
                if "revision" in space_cols:
                    conn.execute(
                        "UPDATE space SET revision = ? WHERE name = 'Serato Library'",
                        (new_rev,),
                    )
        conn.close()
        return True
    except Exception as e:
        print(f"[serato_sync] sqlite rename failed for {sqlite_path.name}: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def _merge_master_container(mconn: sqlite3.Connection, old_id: int, dest_id: int) -> None:
    """Merge `location_container` and `container_asset` links from `old_id` into `dest_id` in `master.sqlite`."""
    if old_id == dest_id:
        return
    # Recursively merge any subcontainers first
    for child in mconn.execute(
        "SELECT id, name FROM container WHERE parent_id = ? AND type = 1",
        (old_id,),
    ).fetchall():
        dup_child = mconn.execute(
            "SELECT id FROM container WHERE parent_id = ? AND name = ? AND type = 1 LIMIT 1",
            (dest_id, child["name"]),
        ).fetchone()
        if dup_child:
            _merge_master_container(mconn, int(child["id"]), int(dup_child["id"]))
        else:
            mconn.execute("UPDATE container SET parent_id = ? WHERE id = ?", (dest_id, int(child["id"])))

    for lc in mconn.execute(
        "SELECT id, location_id FROM location_container WHERE container_id = ?",
        (old_id,),
    ).fetchall():
        old_lc_id = int(lc["id"])
        dest_lc = mconn.execute(
            "SELECT id FROM location_container WHERE container_id = ? AND location_id = ? LIMIT 1",
            (dest_id, lc["location_id"]),
        ).fetchone()
        if dest_lc:
            dest_lc_id = int(dest_lc["id"])
            existing_assets = {
                int(r["asset_id"])
                for r in mconn.execute(
                    "SELECT asset_id FROM container_asset WHERE location_container_id = ?",
                    (dest_lc_id,),
                ).fetchall()
            }
            max_order = (
                mconn.execute(
                    "SELECT COALESCE(MAX(list_order), 0) FROM container_asset WHERE location_container_id = ?",
                    (dest_lc_id,),
                ).fetchone()[0]
                or 0
            )
            for ca in mconn.execute(
                "SELECT id, asset_id FROM container_asset WHERE location_container_id = ? ORDER BY list_order ASC",
                (old_lc_id,),
            ).fetchall():
                if int(ca["asset_id"]) not in existing_assets:
                    existing_assets.add(int(ca["asset_id"]))
                    max_order += 1
                    mconn.execute(
                        "UPDATE container_asset SET location_container_id = ?, list_order = ? WHERE id = ?",
                        (dest_lc_id, max_order, int(ca["id"])),
                    )
                else:
                    mconn.execute("DELETE FROM container_asset WHERE id = ?", (int(ca["id"]),))
            mconn.execute("DELETE FROM location_container WHERE id = ?", (old_lc_id,))
        else:
            mconn.execute(
                "UPDATE location_container SET container_id = ? WHERE id = ?",
                (dest_id, old_lc_id),
            )

    mconn.execute("DELETE FROM updated_container WHERE container_id = ?", (old_id,))
    mconn.execute("DELETE FROM container WHERE id = ?", (old_id,))


def _rename_in_master_sqlite(
    master_sqlite: Path,
    item_type: str,
    old_clean: str,
    new_clean: str,
    parent_genre: Optional[str] = None,
) -> bool:
    """Rename or merge a genre/subgenre container and update `asset.genre` inside `master.sqlite`."""
    if not master_sqlite.is_file():
        return False

    mconn = _connect_sqlite(master_sqlite)
    try:
        with mconn:
            old_safe = sanitize_folder_name(old_clean)
            new_safe = sanitize_folder_name(new_clean)
            old_names = list(dict.fromkeys([old_clean, old_safe]))

            target_parent_id: Optional[int] = None
            if item_type == "genre":
                target_parent_id = 8
            elif item_type == "subgenre" and parent_genre:
                p_clean = parent_genre.strip()
                p_safe = sanitize_folder_name(p_clean)
                p_row = mconn.execute(
                    "SELECT id FROM container WHERE parent_id = 8 AND type = 1 AND name IN (?, ?) LIMIT 1",
                    (p_clean, p_safe),
                ).fetchone()
                if p_row:
                    target_parent_id = int(p_row["id"])

            changed = False
            if target_parent_id is not None:
                placeholders = ",".join("?" * len(old_names))
                old_rows = mconn.execute(
                    f"SELECT id, name FROM container WHERE parent_id = ? AND type = 1 AND name IN ({placeholders}) ORDER BY id ASC",
                    [target_parent_id] + old_names,
                ).fetchall()
                old_ids = [int(r["id"]) for r in old_rows]
                if old_ids:
                    dest_row = mconn.execute(
                        "SELECT id FROM container WHERE parent_id = ? AND type = 1 AND name = ? LIMIT 1",
                        (target_parent_id, new_safe),
                    ).fetchone()
                    if dest_row and int(dest_row["id"]) not in old_ids:
                        dest_id = int(dest_row["id"])
                        for oid in old_ids:
                            _merge_master_container(mconn, oid, dest_id)
                        mconn.execute("INSERT OR IGNORE INTO updated_container (container_id) VALUES (?)", (dest_id,))
                    else:
                        keep_id = old_ids[0]
                        mconn.execute("UPDATE container SET name = ? WHERE id = ?", (new_safe, keep_id))
                        for extra_id in old_ids[1:]:
                            _merge_master_container(mconn, extra_id, keep_id)
                        mconn.execute("INSERT OR IGNORE INTO updated_container (container_id) VALUES (?)", (keep_id,))
                    changed = True

            asset_changes = _update_asset_genre_column(
                mconn,
                item_type=item_type,
                old_clean=old_clean,
                new_clean=new_clean,
                parent_genre=parent_genre,
            )
            if asset_changes > 0:
                changed = True

            if changed:
                mconn.execute("UPDATE location SET revision = revision + 1 WHERE id IN (3, 5)")
        mconn.close()
        return True
    except Exception as e:
        print(f"[serato_sync] master rename failed: {e}")
        try:
            mconn.close()
        except Exception:
            pass
        return False


def _update_streaming_metadata_xmls(
    serato_metadata_dir: Path,
    item_type: str,
    old_clean: str,
    new_clean: str,
    parent_genre: Optional[str] = None,
) -> int:
    """Update `<Genre>...</Genre>` tags inside Serato streaming Metadata XML files."""
    if not serato_metadata_dir.is_dir():
        return 0

    genre_re = re.compile(r"(<Genre>)(.*?)(</Genre>)", re.DOTALL)
    changed = 0
    old_variants = {old_clean.lower(), sanitize_folder_name(old_clean).lower()}
    p_clean = (parent_genre or "").strip()
    p_variants = {p_clean.lower(), sanitize_folder_name(p_clean).lower()} if p_clean else set()

    for cfg in PROVIDER_CONFIG.values():
        folder = serato_metadata_dir / cfg["metadata_folder"]
        if not folder.is_dir():
            continue
        for xml_path in folder.glob("*.xml"):
            try:
                raw_text = xml_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            m = genre_re.search(raw_text)
            if not m:
                continue
            current_val = m.group(2).strip()
            new_val: Optional[str] = None
            head, tail = parse_serato_genre(current_val)
            sep_used = " - " if (tail and f"{head} - {tail}".lower() == current_val.lower()) else " / "
            if item_type == "genre":
                if current_val.lower() in old_variants:
                    new_val = new_clean
                elif tail and head.lower() in old_variants:
                    new_val = f"{new_clean}{sep_used}{tail}"
            elif item_type == "subgenre" and p_clean and tail:
                if head.lower() in p_variants and tail.lower() in old_variants:
                    new_val = f"{p_clean}{sep_used}{new_clean}"

            if new_val and new_val != current_val:
                updated = raw_text[: m.start(2)] + new_val + raw_text[m.end(2) :]
                try:
                    xml_path.write_text(updated, encoding="utf-8")
                    changed += 1
                except OSError:
                    continue
    return changed


def rename_serato_taxonomy(
    item_type: str,
    old_name: str,
    new_name: str,
    parent_genre: Optional[str] = None,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    serato_library_dir: Path = SERATO_APP_SUPPORT_LIBRARY_DIR,
    serato_metadata_dir: Path = SERATO_METADATA_DIR,
) -> Dict[str, Any]:
    """
    Authoritative rename across:
    1. Physical folder structure in `~/Music/DJ Library/` & `.m3u8` playlists
    2. ID3 genre tags in moved files & local track paths in `.crate` files
    3. Serato binary `.crate` files (renaming or merging if target already exists)
    4. `root.sqlite`, streaming provider SQLites (`tidal.sqlite`, etc.), and `master.sqlite`
       container names, `updated_container`, and `asset.genre`
    5. Serato streaming Metadata XMLs in `~/Music/_Serato_/Metadata/`
    """
    old_clean = old_name.strip()
    new_clean = new_name.strip()
    if not old_clean or not new_clean or old_clean == new_clean:
        return {"ok": False, "error": "Invalid names"}

    lib_path = Path(library_root).expanduser().resolve()
    old_crate_prefix = ""
    new_crate_prefix = ""

    # 1. Physical folder rename & file moves
    if item_type == "genre":
        old_safe = sanitize_folder_name(old_clean)
        new_safe = sanitize_folder_name(new_clean)
        old_dir = lib_path / old_safe
        new_dir = lib_path / new_safe
        old_crate_prefix = normalize_serato_track_path(old_dir) + "/"
        new_crate_prefix = normalize_serato_track_path(new_dir) + "/"
        if old_dir.is_dir() and old_dir != new_dir:
            if not new_dir.exists():
                shutil.move(str(old_dir), str(new_dir))
            else:
                for item in old_dir.iterdir():
                    dest = new_dir / item.name
                    if not dest.exists():
                        shutil.move(str(item), str(dest))
                try:
                    old_dir.rmdir()
                except OSError:
                    pass

            for f in new_dir.rglob("*"):
                if f.is_file() and not f.name.startswith(".") and f.suffix.lower() != ".m3u8":
                    rel_parts = f.relative_to(new_dir).parts
                    subg = rel_parts[0] if len(rel_parts) > 1 else ""
                    write_id3_genre_tag(f, new_clean, subg)
        if new_dir.is_dir():
            old_m3u = new_dir / f"{old_safe}.m3u8"
            new_m3u = new_dir / f"{new_safe}.m3u8"
            if old_m3u.is_file() and old_m3u != new_m3u:
                if new_m3u.exists():
                    old_m3u.unlink(missing_ok=True)
                else:
                    old_m3u.rename(new_m3u)

    elif item_type == "subgenre" and parent_genre:
        p_safe = sanitize_folder_name(parent_genre)
        old_sub_safe = sanitize_folder_name(old_clean)
        new_sub_safe = sanitize_folder_name(new_clean)
        old_sub_dir = lib_path / p_safe / old_sub_safe
        new_sub_dir = lib_path / p_safe / new_sub_safe
        old_crate_prefix = normalize_serato_track_path(old_sub_dir) + "/"
        new_crate_prefix = normalize_serato_track_path(new_sub_dir) + "/"
        if old_sub_dir.is_dir() and old_sub_dir != new_sub_dir:
            if not new_sub_dir.exists():
                shutil.move(str(old_sub_dir), str(new_sub_dir))
            else:
                for item in old_sub_dir.iterdir():
                    dest = new_sub_dir / item.name
                    if not dest.exists():
                        shutil.move(str(item), str(dest))
                try:
                    old_sub_dir.rmdir()
                except OSError:
                    pass

            for f in new_sub_dir.glob("*"):
                if f.is_file() and not f.name.startswith(".") and f.suffix.lower() != ".m3u8":
                    write_id3_genre_tag(f, parent_genre, new_clean)
        if new_sub_dir.is_dir():
            old_m3u = new_sub_dir / f"{old_sub_safe}.m3u8"
            new_m3u = new_sub_dir / f"{new_sub_safe}.m3u8"
            if old_m3u.is_file() and old_m3u != new_m3u:
                if new_m3u.exists():
                    old_m3u.unlink(missing_ok=True)
                else:
                    old_m3u.rename(new_m3u)

    # 2. Binary .crate files (rename/merge + rewrite any moved local track paths)
    if subcrates_dir.is_dir():
        if item_type == "genre":
            old_safe = sanitize_folder_name(old_clean)
            new_safe = sanitize_folder_name(new_clean)
            old_p = subcrates_dir / f"{old_safe}.crate"
            new_p = subcrates_dir / f"{new_safe}.crate"
            _rewrite_crate_track_prefix(old_p, old_crate_prefix, new_crate_prefix)
            _merge_crate_into(old_p, new_p)

            for sub_p in list(subcrates_dir.glob(f"{old_safe}{SERATO_NESTED_DELIMITER}*.crate")):
                sub_tail = sub_p.name[len(old_safe) + len(SERATO_NESTED_DELIMITER):]
                new_sub_p = subcrates_dir / f"{new_safe}{SERATO_NESTED_DELIMITER}{sub_tail}"
                _rewrite_crate_track_prefix(sub_p, old_crate_prefix, new_crate_prefix)
                _merge_crate_into(sub_p, new_sub_p)

        elif item_type == "subgenre" and parent_genre:
            p_safe = sanitize_folder_name(parent_genre)
            old_sub_safe = sanitize_folder_name(old_clean)
            new_sub_safe = sanitize_folder_name(new_clean)
            parent_c = subcrates_dir / f"{p_safe}.crate"
            old_c = subcrates_dir / f"{p_safe}{SERATO_NESTED_DELIMITER}{old_sub_safe}.crate"
            new_c = subcrates_dir / f"{p_safe}{SERATO_NESTED_DELIMITER}{new_sub_safe}.crate"
            _rewrite_crate_track_prefix(parent_c, old_crate_prefix, new_crate_prefix)
            _rewrite_crate_track_prefix(old_c, old_crate_prefix, new_crate_prefix)
            _merge_crate_into(old_c, new_c)

    # 3. root.sqlite container + asset rename/merge
    _rename_in_flat_serato_sqlite(
        serato_library_dir / "root.sqlite",
        item_type=item_type,
        old_clean=old_clean,
        new_clean=new_clean,
        parent_genre=parent_genre,
        default_root_parent_id=1,
    )

    # 4. Streaming provider SQLites (tidal.sqlite, apple_music.sqlite, beatport.sqlite, etc.)
    for cfg in PROVIDER_CONFIG.values():
        _rename_in_flat_serato_sqlite(
            serato_library_dir / cfg["sqlite"],
            item_type=item_type,
            old_clean=old_clean,
            new_clean=new_clean,
            parent_genre=parent_genre,
        )

    # 5. master.sqlite container + asset rename/merge
    _rename_in_master_sqlite(
        serato_library_dir / "master.sqlite",
        item_type=item_type,
        old_clean=old_clean,
        new_clean=new_clean,
        parent_genre=parent_genre,
    )

    # 6. Streaming Metadata XMLs in ~/Music/_Serato_/Metadata/
    _update_streaming_metadata_xmls(
        serato_metadata_dir=serato_metadata_dir,
        item_type=item_type,
        old_clean=old_clean,
        new_clean=new_clean,
        parent_genre=parent_genre,
    )

    return {"ok": True}


def _cleanup_empty_genre_dir(start_dir: Path, library_root: Path) -> None:
    """Remove empty genre/subgenre folders (and orphaned `.m3u8` playlists) up to `library_root`."""
    curr = start_dir
    while curr != library_root and library_root in curr.parents:
        if not curr.is_dir():
            curr = curr.parent
            continue
        has_audio_or_other = any(
            p.is_file() and not p.name.startswith(".") and p.suffix.lower() != ".m3u8"
            for p in curr.rglob("*")
        )
        if has_audio_or_other:
            break
        for child in list(curr.iterdir()):
            if child.is_file() and (child.suffix.lower() == ".m3u8" or child.name.startswith(".")):
                child.unlink(missing_ok=True)
        try:
            curr.rmdir()
        except OSError:
            break
        curr = curr.parent


def _rewrite_crate_track_map(crate_path: Path, path_rewrites: List[Tuple[str, str]]) -> None:
    """Rewrite moved local track paths inside a binary `.crate` file."""
    if not crate_path.is_file() or not path_rewrites:
        return
    rewrite_dict = {old_p: new_p for old_p, new_p in path_rewrites if old_p and new_p and old_p != new_p}
    if not rewrite_dict:
        return
    parsed = read_crate_file(crate_path)
    changed = False
    updated: List[str] = []
    for t in parsed.tracks:
        if t in rewrite_dict:
            updated.append(rewrite_dict[t])
            changed = True
        else:
            updated.append(t)
    if changed:
        deduped = list(dict.fromkeys(updated))
        write_crate_file(
            crate_path,
            deduped,
            version=parsed.version,
            preserved_tlv_blocks=parsed.preserved_tlv_blocks,
        )


def _flatten_flat_container_into(
    conn: sqlite3.Connection,
    src_cid: int,
    dest_cids: List[int],
    new_rev: int,
) -> List[int]:
    """Copy `space_asset_id` links from `src_cid` into `dest_cids` (deduped), then delete `src_cid`."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(container_asset)").fetchall()}
    has_rev = "revision" in cols
    src_rows = conn.execute(
        "SELECT space_asset_id, time_added FROM container_asset WHERE container_id = ? ORDER BY list_order ASC",
        (src_cid,),
    ).fetchall()
    moved_sa_ids: List[int] = [int(r["space_asset_id"]) for r in src_rows]

    for dest_cid in dest_cids:
        if dest_cid == src_cid:
            continue
        existing = {
            int(r["space_asset_id"])
            for r in conn.execute("SELECT space_asset_id FROM container_asset WHERE container_id = ?", (dest_cid,)).fetchall()
        }
        max_order = (
            conn.execute("SELECT COALESCE(MAX(list_order), 0) FROM container_asset WHERE container_id = ?", (dest_cid,)).fetchone()[0]
            or 0
        )
        for row in src_rows:
            sa_id = int(row["space_asset_id"])
            if sa_id not in existing:
                existing.add(sa_id)
                max_order += 1
                if has_rev:
                    conn.execute(
                        "INSERT INTO container_asset (revision, container_id, space_asset_id, list_order, time_added) VALUES (?, ?, ?, ?, ?)",
                        (new_rev, dest_cid, sa_id, max_order, row["time_added"]),
                    )
                else:
                    conn.execute(
                        "INSERT INTO container_asset (container_id, space_asset_id, list_order, time_added) VALUES (?, ?, ?, ?)",
                        (dest_cid, sa_id, max_order, row["time_added"]),
                    )

    if src_cid not in dest_cids:
        conn.execute("DELETE FROM container_asset WHERE container_id = ?", (src_cid,))
        conn.execute("DELETE FROM container WHERE id = ?", (src_cid,))
    return moved_sa_ids


def _update_asset_genre_for_merge(
    conn: sqlite3.Connection,
    merge_mode: str,
    sources: List[Dict[str, str]],
    target_genre: str,
    target_subgenre: str,
) -> int:
    """Update `asset.genre` strings matching any merged source tag."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(asset)").fetchall()}
    if "genre" not in cols:
        return 0
    changed = 0
    if merge_mode == "genre":
        for src in sources:
            src_g = (src.get("genre") or "").strip()
            if not src_g or src_g.lower() == target_genre.lower():
                continue
            for old_v in {src_g, sanitize_folder_name(src_g)}:
                rows = conn.execute("SELECT id, genre FROM asset WHERE LOWER(genre) = LOWER(?)", (old_v,)).fetchall()
                for r in rows:
                    conn.execute(
                        "UPDATE asset SET genre = ? WHERE id = ?",
                        (format_serato_genre(target_genre, target_subgenre), r["id"]),
                    )
                    changed += 1
                for sep in (" - ", " / "):
                    rows = conn.execute(
                        "SELECT id, genre FROM asset WHERE LOWER(genre) LIKE LOWER(?)",
                        (f"{old_v}{sep}%",),
                    ).fetchall()
                    for r in rows:
                        if target_subgenre:
                            new_val = f"{target_genre}{sep}{target_subgenre}"
                        else:
                            suffix = r["genre"][len(old_v):]
                            new_val = f"{target_genre}{suffix}"
                        conn.execute("UPDATE asset SET genre = ? WHERE id = ?", (new_val, r["id"]))
                        changed += 1
    elif merge_mode == "subgenre":
        for src in sources:
            src_g = (src.get("genre") or "").strip()
            src_sg = (src.get("subgenre") or "").strip()
            if not src_g or not src_sg:
                continue
            if src_g.lower() == target_genre.lower() and src_sg.lower() == target_subgenre.lower():
                continue
            p_vars = {src_g, sanitize_folder_name(src_g)}
            s_vars = {src_sg, sanitize_folder_name(src_sg)}
            for sep in (" - ", " / "):
                new_val = f"{target_genre}{sep}{target_subgenre}" if target_subgenre else target_genre
                for pv in p_vars:
                    for sv in s_vars:
                        cur = conn.execute(
                            "UPDATE asset SET genre = ? WHERE LOWER(genre) = LOWER(?)",
                            (new_val, f"{pv}{sep}{sv}"),
                        )
                        changed += cur.rowcount
    return changed


def _merge_flat_serato_to_target(
    sqlite_path: Path,
    merge_mode: str,
    sources: List[Dict[str, str]],
    target_genre: str,
    target_subgenre: str,
    path_rewrites: Optional[List[Tuple[str, str]]] = None,
    default_root_parent_id: Optional[int] = None,
) -> bool:
    """Merge source containers and update `asset.genre` into `(target_genre, target_subgenre)` inside a flat Serato SQLite."""
    if not sqlite_path.is_file():
        return False

    conn = _connect_sqlite(sqlite_path)
    try:
        with conn:
            root_row = conn.execute(
                "SELECT id FROM container WHERE name = 'Serato Library root' AND type = 0 LIMIT 1"
            ).fetchone()
            root_parent_id = int(root_row["id"]) if root_row else default_root_parent_id
            if root_parent_id is None:
                conn.close()
                return False

            rev_row = conn.execute("SELECT revision FROM serato LIMIT 1").fetchone()
            new_rev = int(rev_row[0]) + 1 if (rev_row and rev_row[0] is not None) else 1
            now_ts = int(time.time())

            tgt_g_safe = sanitize_folder_name(target_genre)
            tgt_sg_safe = sanitize_folder_name(target_subgenre) if target_subgenre else ""

            # Locate or create target parent container
            p_row = conn.execute(
                "SELECT id FROM container WHERE parent_id = ? AND type = 1 AND LOWER(name) IN (LOWER(?), LOWER(?)) LIMIT 1",
                (root_parent_id, target_genre, tgt_g_safe),
            ).fetchone()
            if p_row:
                dest_parent_id = int(p_row["id"])
            else:
                max_order = (
                    conn.execute("SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = ?", (root_parent_id,)).fetchone()[0]
                    or 0
                )
                cur = conn.execute(
                    "INSERT INTO container (revision, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id) VALUES (?, ?, ?, 1, ?, 1, ?, 1, '')",
                    (new_rev, root_parent_id, tgt_g_safe, int(max_order) + 1, now_ts),
                )
                dest_parent_id = int(cur.lastrowid)

            dest_sub_id: Optional[int] = None
            if tgt_sg_safe:
                s_row = conn.execute(
                    "SELECT id FROM container WHERE parent_id = ? AND type = 1 AND LOWER(name) IN (LOWER(?), LOWER(?)) LIMIT 1",
                    (dest_parent_id, target_subgenre, tgt_sg_safe),
                ).fetchone()
                if s_row:
                    dest_sub_id = int(s_row["id"])
                else:
                    max_sub_order = (
                        conn.execute("SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = ?", (dest_parent_id,)).fetchone()[0]
                        or 0
                    )
                    cur = conn.execute(
                        "INSERT INTO container (revision, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id) VALUES (?, ?, ?, 1, ?, 1, ?, 1, '')",
                        (new_rev, dest_parent_id, tgt_sg_safe, int(max_sub_order) + 1, now_ts),
                    )
                    dest_sub_id = int(cur.lastrowid)

            dest_cids = [dest_parent_id] + ([dest_sub_id] if dest_sub_id else [])
            changed = False

            if merge_mode == "genre":
                for src in sources:
                    src_g = (src.get("genre") or "").strip()
                    if not src_g or src_g.lower() == target_genre.lower():
                        continue
                    src_g_safe = sanitize_folder_name(src_g)
                    src_parents = conn.execute(
                        "SELECT id FROM container WHERE parent_id = ? AND type = 1 AND LOWER(name) IN (LOWER(?), LOWER(?))",
                        (root_parent_id, src_g, src_g_safe),
                    ).fetchall()
                    for sp in src_parents:
                        sp_id = int(sp["id"])
                        if sp_id == dest_parent_id:
                            continue
                        children = conn.execute(
                            "SELECT id FROM container WHERE parent_id = ? AND type = 1",
                            (sp_id,),
                        ).fetchall()
                        for ch in children:
                            _flatten_flat_container_into(conn, int(ch["id"]), dest_cids, new_rev)
                        _flatten_flat_container_into(conn, sp_id, dest_cids, new_rev)
                        changed = True

            elif merge_mode == "subgenre":
                for src in sources:
                    src_g = (src.get("genre") or "").strip()
                    src_sg = (src.get("subgenre") or "").strip()
                    if not src_g or not src_sg:
                        continue
                    if src_g.lower() == target_genre.lower() and src_sg.lower() == target_subgenre.lower():
                        continue
                    src_g_safe = sanitize_folder_name(src_g)
                    src_sg_safe = sanitize_folder_name(src_sg)
                    src_parents = conn.execute(
                        "SELECT id FROM container WHERE parent_id = ? AND type = 1 AND LOWER(name) IN (LOWER(?), LOWER(?))",
                        (root_parent_id, src_g, src_g_safe),
                    ).fetchall()
                    for sp in src_parents:
                        sp_id = int(sp["id"])
                        src_subs = conn.execute(
                            "SELECT id FROM container WHERE parent_id = ? AND type = 1 AND LOWER(name) IN (LOWER(?), LOWER(?))",
                            (sp_id, src_sg, src_sg_safe),
                        ).fetchall()
                        for ss in src_subs:
                            ss_id = int(ss["id"])
                            if ss_id == dest_sub_id:
                                continue
                            moved_sas = _flatten_flat_container_into(conn, ss_id, dest_cids, new_rev)
                            changed = True
                            # If cross-parent subgenre merge, remove moved assets from old parent if no sibling child has them
                            if sp_id != dest_parent_id and moved_sas:
                                rem_children = [
                                    int(r["id"])
                                    for r in conn.execute("SELECT id FROM container WHERE parent_id = ?", (sp_id,)).fetchall()
                                ]
                                for sa_id in moved_sas:
                                    still_in_sibling = False
                                    if rem_children:
                                        q = ",".join(str(cid) for cid in rem_children)
                                        still_in_sibling = (
                                            conn.execute(
                                                f"SELECT 1 FROM container_asset WHERE space_asset_id = ? AND container_id IN ({q}) LIMIT 1",
                                                (sa_id,),
                                            ).fetchone()
                                            is not None
                                        )
                                    if not still_in_sibling:
                                        conn.execute(
                                            "DELETE FROM container_asset WHERE container_id = ? AND space_asset_id = ?",
                                            (sp_id, sa_id),
                                        )

            if path_rewrites:
                asset_cols = {r[1] for r in conn.execute("PRAGMA table_info(asset)").fetchall()}
                if "portable_id" in asset_cols:
                    for old_p, new_p in path_rewrites:
                        cur = conn.execute(
                            "UPDATE asset SET portable_id = ? WHERE portable_id = ?",
                            (new_p, old_p),
                        )
                        if cur.rowcount > 0:
                            changed = True

            asset_changes = _update_asset_genre_for_merge(
                conn,
                merge_mode=merge_mode,
                sources=sources,
                target_genre=target_genre,
                target_subgenre=target_subgenre,
            )
            if asset_changes > 0:
                changed = True

            if changed:
                for cid in dest_cids:
                    conn.execute("UPDATE container SET revision = ? WHERE id = ?", (new_rev, cid))
                conn.execute("UPDATE serato SET revision = ?", (new_rev,))
                space_cols = {r[1] for r in conn.execute("PRAGMA table_info(space)").fetchall()}
                if "revision" in space_cols:
                    conn.execute(
                        "UPDATE space SET revision = ? WHERE name = 'Serato Library'",
                        (new_rev,),
                    )
        conn.close()
        return True
    except Exception as e:
        print(f"[serato_sync] flat merge failed for {sqlite_path.name}: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def _flatten_master_container_into(
    mconn: sqlite3.Connection,
    src_cid: int,
    dest_cids: List[int],
) -> List[Tuple[int, int]]:
    """Copy `container_asset` links from `src_cid` into `dest_cids` in `master.sqlite`, then delete `src_cid`."""
    moved_assets: List[Tuple[int, int]] = []
    lc_rows = mconn.execute(
        "SELECT id, location_id FROM location_container WHERE container_id = ?",
        (src_cid,),
    ).fetchall()
    for lc in lc_rows:
        old_lc_id = int(lc["id"])
        loc_id = int(lc["location_id"])
        ca_rows = mconn.execute(
            "SELECT id, asset_id, space_asset_id, time_added FROM container_asset WHERE location_container_id = ? ORDER BY list_order ASC",
            (old_lc_id,),
        ).fetchall()
        for ca in ca_rows:
            moved_assets.append((int(ca["asset_id"]), loc_id))

        for dest_cid in dest_cids:
            if dest_cid == src_cid:
                continue
            dest_lc = mconn.execute(
                "SELECT id FROM location_container WHERE container_id = ? AND location_id = ? LIMIT 1",
                (dest_cid, loc_id),
            ).fetchone()
            if dest_lc:
                dest_lc_id = int(dest_lc["id"])
            else:
                cur = mconn.execute(
                    "INSERT INTO location_container (container_id, location_id, external_container_id) VALUES (?, ?, NULL)",
                    (dest_cid, loc_id),
                )
                dest_lc_id = int(cur.lastrowid)

            existing_assets = {
                int(r["asset_id"])
                for r in mconn.execute(
                    "SELECT asset_id FROM container_asset WHERE location_container_id = ?",
                    (dest_lc_id,),
                ).fetchall()
            }
            max_order = (
                mconn.execute(
                    "SELECT COALESCE(MAX(list_order), 0) FROM container_asset WHERE location_container_id = ?",
                    (dest_lc_id,),
                ).fetchone()[0]
                or 0
            )
            for ca in ca_rows:
                aid = int(ca["asset_id"])
                if aid not in existing_assets:
                    existing_assets.add(aid)
                    max_order += 1
                    mconn.execute(
                        """
                        INSERT INTO container_asset (
                            asset_id, location_container_id, space_asset_id, external_container_asset_id, list_order, time_added
                        ) VALUES (?, ?, ?, 0, ?, ?)
                        """,
                        (aid, dest_lc_id, ca["space_asset_id"], max_order, ca["time_added"]),
                    )
        if src_cid not in dest_cids:
            mconn.execute("DELETE FROM container_asset WHERE location_container_id = ?", (old_lc_id,))
            mconn.execute("DELETE FROM location_container WHERE id = ?", (old_lc_id,))

    if src_cid not in dest_cids:
        mconn.execute("DELETE FROM updated_container WHERE container_id = ?", (src_cid,))
        mconn.execute("DELETE FROM container WHERE id = ?", (src_cid,))
    return moved_assets


def _merge_master_serato_to_target(
    master_sqlite: Path,
    merge_mode: str,
    sources: List[Dict[str, str]],
    target_genre: str,
    target_subgenre: str,
    path_rewrites: Optional[List[Tuple[str, str]]] = None,
) -> bool:
    """Merge containers and update `asset.genre` into `(target_genre, target_subgenre)` inside `master.sqlite`."""
    if not master_sqlite.is_file():
        return False

    mconn = _connect_sqlite(master_sqlite)
    try:
        with mconn:
            now_ts = int(time.time())
            tgt_g_safe = sanitize_folder_name(target_genre)
            tgt_sg_safe = sanitize_folder_name(target_subgenre) if target_subgenre else ""

            p_row = mconn.execute(
                "SELECT id FROM container WHERE parent_id = 8 AND type = 1 AND LOWER(name) IN (LOWER(?), LOWER(?)) LIMIT 1",
                (target_genre, tgt_g_safe),
            ).fetchone()
            if p_row:
                dest_parent_id = int(p_row["id"])
            else:
                max_order = (
                    mconn.execute("SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = 8").fetchone()[0]
                    or 0
                )
                cur = mconn.execute(
                    "INSERT INTO container (parent_id, name, type, list_order, space_id, time_added, expanded, portable_id) VALUES (8, ?, 1, ?, 8, ?, 1, '')",
                    (tgt_g_safe, int(max_order) + 1, now_ts),
                )
                dest_parent_id = int(cur.lastrowid)

            dest_sub_id: Optional[int] = None
            if tgt_sg_safe:
                s_row = mconn.execute(
                    "SELECT id FROM container WHERE parent_id = ? AND type = 1 AND LOWER(name) IN (LOWER(?), LOWER(?)) LIMIT 1",
                    (dest_parent_id, target_subgenre, tgt_sg_safe),
                ).fetchone()
                if s_row:
                    dest_sub_id = int(s_row["id"])
                else:
                    max_sub_order = (
                        mconn.execute("SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = ?", (dest_parent_id,)).fetchone()[0]
                        or 0
                    )
                    cur = mconn.execute(
                        "INSERT INTO container (parent_id, name, type, list_order, space_id, time_added, expanded, portable_id) VALUES (?, ?, 1, ?, 8, ?, 1, '')",
                        (dest_parent_id, tgt_sg_safe, int(max_sub_order) + 1, now_ts),
                    )
                    dest_sub_id = int(cur.lastrowid)

            dest_cids = [dest_parent_id] + ([dest_sub_id] if dest_sub_id else [])
            changed = False

            if merge_mode == "genre":
                for src in sources:
                    src_g = (src.get("genre") or "").strip()
                    if not src_g or src_g.lower() == target_genre.lower():
                        continue
                    src_g_safe = sanitize_folder_name(src_g)
                    src_parents = mconn.execute(
                        "SELECT id FROM container WHERE parent_id = 8 AND type = 1 AND LOWER(name) IN (LOWER(?), LOWER(?))",
                        (src_g, src_g_safe),
                    ).fetchall()
                    for sp in src_parents:
                        sp_id = int(sp["id"])
                        if sp_id == dest_parent_id:
                            continue
                        children = mconn.execute(
                            "SELECT id FROM container WHERE parent_id = ? AND type = 1",
                            (sp_id,),
                        ).fetchall()
                        for ch in children:
                            _flatten_master_container_into(mconn, int(ch["id"]), dest_cids)
                        _flatten_master_container_into(mconn, sp_id, dest_cids)
                        changed = True

            elif merge_mode == "subgenre":
                for src in sources:
                    src_g = (src.get("genre") or "").strip()
                    src_sg = (src.get("subgenre") or "").strip()
                    if not src_g or not src_sg:
                        continue
                    if src_g.lower() == target_genre.lower() and src_sg.lower() == target_subgenre.lower():
                        continue
                    src_g_safe = sanitize_folder_name(src_g)
                    src_sg_safe = sanitize_folder_name(src_sg)
                    src_parents = mconn.execute(
                        "SELECT id FROM container WHERE parent_id = 8 AND type = 1 AND LOWER(name) IN (LOWER(?), LOWER(?))",
                        (src_g, src_g_safe),
                    ).fetchall()
                    for sp in src_parents:
                        sp_id = int(sp["id"])
                        src_subs = mconn.execute(
                            "SELECT id FROM container WHERE parent_id = ? AND type = 1 AND LOWER(name) IN (LOWER(?), LOWER(?))",
                            (sp_id, src_sg, src_sg_safe),
                        ).fetchall()
                        for ss in src_subs:
                            ss_id = int(ss["id"])
                            if ss_id == dest_sub_id:
                                continue
                            moved = _flatten_master_container_into(mconn, ss_id, dest_cids)
                            changed = True
                            if sp_id != dest_parent_id and moved:
                                rem_children = [
                                    int(r["id"])
                                    for r in mconn.execute("SELECT id FROM container WHERE parent_id = ?", (sp_id,)).fetchall()
                                ]
                                for aid, loc_id in moved:
                                    still_in_sibling = False
                                    if rem_children:
                                        q = ",".join(str(cid) for cid in rem_children)
                                        still_in_sibling = (
                                            mconn.execute(
                                                f"""
                                                SELECT 1 FROM container_asset ca
                                                JOIN location_container lc ON lc.id = ca.location_container_id
                                                WHERE ca.asset_id = ? AND lc.container_id IN ({q}) AND lc.location_id = ?
                                                LIMIT 1
                                                """,
                                                (aid, loc_id),
                                            ).fetchone()
                                            is not None
                                        )
                                    if not still_in_sibling:
                                        old_p_lc = mconn.execute(
                                            "SELECT id FROM location_container WHERE container_id = ? AND location_id = ? LIMIT 1",
                                            (sp_id, loc_id),
                                        ).fetchone()
                                        if old_p_lc:
                                            mconn.execute(
                                                "DELETE FROM container_asset WHERE asset_id = ? AND location_container_id = ?",
                                                (aid, int(old_p_lc["id"])),
                                            )

            if path_rewrites:
                asset_cols = {r[1] for r in mconn.execute("PRAGMA table_info(asset)").fetchall()}
                if "portable_id" in asset_cols:
                    for old_p, new_p in path_rewrites:
                        cur = mconn.execute(
                            "UPDATE asset SET portable_id = ? WHERE portable_id = ?",
                            (new_p, old_p),
                        )
                        if cur.rowcount > 0:
                            changed = True

            asset_changes = _update_asset_genre_for_merge(
                mconn,
                merge_mode=merge_mode,
                sources=sources,
                target_genre=target_genre,
                target_subgenre=target_subgenre,
            )
            if asset_changes > 0:
                changed = True

            if changed:
                for cid in dest_cids:
                    mconn.execute("INSERT OR IGNORE INTO updated_container (container_id) VALUES (?)", (cid,))
                mconn.execute("UPDATE location SET revision = revision + 1 WHERE id IN (3, 5)")
        mconn.close()
        return True
    except Exception as e:
        print(f"[serato_sync] master merge failed: {e}")
        try:
            mconn.close()
        except Exception:
            pass
        return False


def _merge_streaming_metadata_xmls(
    serato_metadata_dir: Path,
    merge_mode: str,
    sources: List[Dict[str, str]],
    target_genre: str,
    target_subgenre: str,
) -> int:
    """Update `<Genre>...</Genre>` tags inside Serato streaming Metadata XML files for merged sources."""
    if not serato_metadata_dir.is_dir():
        return 0

    genre_re = re.compile(r"(<Genre>)(.*?)(</Genre>)", re.DOTALL)
    changed = 0

    primary_variants = set()
    pair_variants = set()
    for src in sources:
        sg = (src.get("genre") or "").strip()
        ssg = (src.get("subgenre") or "").strip()
        if sg:
            primary_variants.add(sg.lower())
            primary_variants.add(sanitize_folder_name(sg).lower())
            if ssg:
                for g_v in (sg.lower(), sanitize_folder_name(sg).lower()):
                    for s_v in (ssg.lower(), sanitize_folder_name(ssg).lower()):
                        pair_variants.add((g_v, s_v))

    for cfg in PROVIDER_CONFIG.values():
        folder = serato_metadata_dir / cfg["metadata_folder"]
        if not folder.is_dir():
            continue
        for xml_path in folder.glob("*.xml"):
            try:
                raw_text = xml_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            m = genre_re.search(raw_text)
            if not m:
                continue
            current_val = m.group(2).strip()
            head, tail = parse_serato_genre(current_val)
            sep_used = " - " if (tail and f"{head} - {tail}".lower() == current_val.lower()) else " / "
            new_val: Optional[str] = None

            if merge_mode == "genre":
                if current_val.lower() in primary_variants or head.lower() in primary_variants:
                    new_val = (
                        f"{target_genre}{sep_used}{target_subgenre}"
                        if target_subgenre
                        else (f"{target_genre}{sep_used}{tail}" if tail else target_genre)
                    )
            elif merge_mode == "subgenre" and tail:
                if (head.lower(), tail.lower()) in pair_variants:
                    new_val = f"{target_genre}{sep_used}{target_subgenre}" if target_subgenre else target_genre

            if new_val and new_val != current_val:
                updated = raw_text[: m.start(2)] + new_val + raw_text[m.end(2) :]
                try:
                    xml_path.write_text(updated, encoding="utf-8")
                    changed += 1
                except OSError:
                    continue
    return changed


def merge_serato_taxonomy(
    merge_mode: str,
    sources: List[Dict[str, str]],
    target_genre: str,
    target_subgenre: str = "",
    preserve_subgenres: bool = False,
    affected_tracks: Optional[List[Dict[str, Any]]] = None,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    serato_library_dir: Path = SERATO_APP_SUPPORT_LIBRARY_DIR,
    serato_metadata_dir: Path = SERATO_METADATA_DIR,
) -> Dict[str, Any]:
    """
    Synchronize a bulk genre/subgenre merge across local audio files + ID3 tags,
    binary `.crate` files, Serato `root.sqlite` / provider SQLites / `master.sqlite`,
    and streaming Metadata XMLs without triggering `file_router` global DB hooks.
    """
    target_g_clean = target_genre.strip()
    target_sg_clean = target_subgenre.strip()
    lib_path = Path(library_root).expanduser().resolve()

    moved_filepaths: Dict[int, str] = {}
    path_rewrites: List[Tuple[str, str]] = []

    # 1. Relocate existing local audio files & update ID3 TCON tags (preserving Serato GEOB frames)
    for tr in affected_tracks or []:
        old_fp_str = str(tr.get("old_filepath") or tr.get("filepath") or "").strip()
        new_g = str(tr.get("new_genre") or target_g_clean).strip()
        new_sg = str(tr.get("new_subgenre") or target_sg_clean).strip()
        if tr.get("source_type") != "local" or not old_fp_str or "://" in old_fp_str:
            continue
        old_p = Path(old_fp_str).expanduser()
        if not old_p.is_file():
            continue

        dest_dir = (
            lib_path / sanitize_folder_name(new_g) / sanitize_folder_name(new_sg)
            if new_sg
            else lib_path / sanitize_folder_name(new_g)
        )
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_p = dest_dir / old_p.name
        if old_p.resolve() != dest_p.resolve() and dest_p.exists():
            counter = 1
            while dest_p.exists():
                dest_p = dest_dir / f"{old_p.stem}_{counter}{old_p.suffix}"
                counter += 1

        if old_p.resolve() != dest_p.resolve():
            shutil.move(str(old_p), str(dest_p))
            if tr.get("id") is not None:
                moved_filepaths[int(tr["id"])] = str(dest_p)
            path_rewrites.append((normalize_serato_track_path(old_p), normalize_serato_track_path(dest_p)))
            _cleanup_empty_genre_dir(old_p.parent, lib_path)
        write_id3_genre_tag(dest_p, new_g, new_sg)

    # 2. Binary .crate files
    if subcrates_dir.is_dir():
        if path_rewrites:
            for crate_p in list(subcrates_dir.glob("*.crate")):
                _rewrite_crate_track_map(crate_p, path_rewrites)

        tgt_g_safe = sanitize_folder_name(target_g_clean)
        tgt_parent_c = subcrates_dir / f"{tgt_g_safe}.crate"

        if merge_mode == "genre" and preserve_subgenres:
            for src in sources:
                src_g = (src.get("genre") or "").strip()
                if not src_g or src_g.lower() == target_g_clean.lower():
                    continue
                src_g_safe = sanitize_folder_name(src_g)
                _merge_crate_into(subcrates_dir / f"{src_g_safe}.crate", tgt_parent_c)
                existing_target_subs = {
                    p.stem.split(SERATO_NESTED_DELIMITER, 1)[1].lower(): p
                    for p in subcrates_dir.glob(f"{tgt_g_safe}{SERATO_NESTED_DELIMITER}*.crate")
                    if SERATO_NESTED_DELIMITER in p.stem
                }
                for sub_p in list(subcrates_dir.glob(f"{src_g_safe}{SERATO_NESTED_DELIMITER}*.crate")):
                    sub_stem = sub_p.stem.split(SERATO_NESTED_DELIMITER, 1)[1]
                    dest_sub = existing_target_subs.get(
                        sub_stem.lower(),
                        subcrates_dir / f"{tgt_g_safe}{SERATO_NESTED_DELIMITER}{sub_stem}.crate",
                    )
                    _merge_crate_into(sub_p, dest_sub)

        elif merge_mode == "genre":
            tgt_sg_safe = sanitize_folder_name(target_sg_clean) if target_sg_clean else ""
            tgt_sub_c = (
                subcrates_dir / f"{tgt_g_safe}{SERATO_NESTED_DELIMITER}{tgt_sg_safe}.crate"
                if tgt_sg_safe
                else None
            )
            for src in sources:
                src_g = (src.get("genre") or "").strip()
                if not src_g or src_g.lower() == target_g_clean.lower():
                    continue
                src_g_safe = sanitize_folder_name(src_g)
                src_crates = [subcrates_dir / f"{src_g_safe}.crate"] + list(
                    subcrates_dir.glob(f"{src_g_safe}{SERATO_NESTED_DELIMITER}*.crate")
                )
                for sc in src_crates:
                    if sc.is_file():
                        tr_paths = read_crate_file(sc).tracks
                        if tr_paths:
                            add_tracks_to_crate(tgt_parent_c, tr_paths)
                            if tgt_sub_c is not None:
                                add_tracks_to_crate(tgt_sub_c, tr_paths)
                        sc.unlink(missing_ok=True)

        elif merge_mode == "subgenre":
            tgt_sg_safe = sanitize_folder_name(target_sg_clean)
            tgt_sub_c = subcrates_dir / f"{tgt_g_safe}{SERATO_NESTED_DELIMITER}{tgt_sg_safe}.crate"
            for src in sources:
                src_g = (src.get("genre") or "").strip()
                src_sg = (src.get("subgenre") or "").strip()
                if not src_g or not src_sg:
                    continue
                if src_g.lower() == target_g_clean.lower() and src_sg.lower() == target_sg_clean.lower():
                    continue
                src_g_safe = sanitize_folder_name(src_g)
                src_sg_safe = sanitize_folder_name(src_sg)
                src_sub_c = subcrates_dir / f"{src_g_safe}{SERATO_NESTED_DELIMITER}{src_sg_safe}.crate"
                if src_sub_c.is_file():
                    tr_paths = read_crate_file(src_sub_c).tracks
                    if tr_paths:
                        add_tracks_to_crate(tgt_parent_c, tr_paths)
                        add_tracks_to_crate(tgt_sub_c, tr_paths)
                    src_sub_c.unlink(missing_ok=True)
                if src_g.lower() != target_g_clean.lower():
                    src_parent_c = subcrates_dir / f"{src_g_safe}.crate"
                    if src_parent_c.is_file():
                        for tr in affected_tracks or []:
                            if (
                                (tr.get("old_genre") or "").strip().lower() == src_g.lower()
                                and (tr.get("old_subgenre") or "").strip().lower() == src_sg.lower()
                            ):
                                old_fp = str(tr.get("old_filepath") or tr.get("filepath") or "")
                                new_fp = (
                                    moved_filepaths.get(int(tr["id"]), old_fp)
                                    if tr.get("id") is not None
                                    else old_fp
                                )
                                if old_fp:
                                    remove_track_from_crate(src_parent_c, old_fp)
                                if new_fp and new_fp != old_fp:
                                    remove_track_from_crate(src_parent_c, new_fp)
                        if src_parent_c.is_file() and len(read_crate_file(src_parent_c).tracks) == 0:
                            src_parent_c.unlink(missing_ok=True)

    # 3-6. Serato SQLite databases and Metadata XMLs
    if merge_mode == "genre" and preserve_subgenres:
        for src in sources:
            src_g = (src.get("genre") or "").strip()
            if not src_g or src_g.lower() == target_g_clean.lower():
                continue
            _rename_in_flat_serato_sqlite(
                serato_library_dir / "root.sqlite",
                item_type="genre",
                old_clean=src_g,
                new_clean=target_g_clean,
                default_root_parent_id=1,
            )
            for cfg in PROVIDER_CONFIG.values():
                _rename_in_flat_serato_sqlite(
                    serato_library_dir / cfg["sqlite"],
                    item_type="genre",
                    old_clean=src_g,
                    new_clean=target_g_clean,
                )
            _rename_in_master_sqlite(
                serato_library_dir / "master.sqlite",
                item_type="genre",
                old_clean=src_g,
                new_clean=target_g_clean,
            )
            _update_streaming_metadata_xmls(
                serato_metadata_dir=serato_metadata_dir,
                item_type="genre",
                old_clean=src_g,
                new_clean=target_g_clean,
            )
    else:
        _merge_flat_serato_to_target(
            serato_library_dir / "root.sqlite",
            merge_mode=merge_mode,
            sources=sources,
            target_genre=target_g_clean,
            target_subgenre=target_sg_clean,
            path_rewrites=path_rewrites,
            default_root_parent_id=1,
        )
        for cfg in PROVIDER_CONFIG.values():
            _merge_flat_serato_to_target(
                serato_library_dir / cfg["sqlite"],
                merge_mode=merge_mode,
                sources=sources,
                target_genre=target_g_clean,
                target_subgenre=target_sg_clean,
            )
        _merge_master_serato_to_target(
            serato_library_dir / "master.sqlite",
            merge_mode=merge_mode,
            sources=sources,
            target_genre=target_g_clean,
            target_subgenre=target_sg_clean,
            path_rewrites=path_rewrites,
        )
        _merge_streaming_metadata_xmls(
            serato_metadata_dir=serato_metadata_dir,
            merge_mode=merge_mode,
            sources=sources,
            target_genre=target_g_clean,
            target_subgenre=target_sg_clean,
        )

    return {"ok": True, "moved_filepaths": moved_filepaths}
