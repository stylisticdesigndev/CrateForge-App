#!/usr/bin/env python3
"""
CrateForge Backup, Cloud-Folder Sync & Smart Relink Restore (`core/backup_manager.py`).

Phase 1 Architecture:
1. Portable Snapshot Export (`.cfbackup`):
   - Captures track labels, BPM, musical keys, streaming `cloud_id`s, custom genre &
     sub-genre taxonomy, and custom `.crate` memberships — without duplicating audio files.
2. Toggleable Auto-Save & macOS Cloud Folder Detection:
   - Maintains rolling snapshots in `~/Documents/CrateForge Backups` when enabled.
   - Detects synced Dropbox, Google Drive, iCloud Drive, and OneDrive folders on macOS
     for 1-click backup export or automatic cloud mirroring.
3. Smart Relinking & Pending Relink Recovery:
   - On a fresh Mac or after wiping a library, matches restored records against newly
     added local audio files by relative path, filename + size, filename, or metadata,
     rebuilds Serato crates/ID3 tags, and remembers missing songs in `pending_relinks`
     until the user adds those audio files back.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.file_router import (
    DEFAULT_LIBRARY_ROOT,
    extract_track_metadata,
    route_audio_file,
    sanitize_folder_name,
    write_id3_bpm_tag,
    write_id3_genre_tag,
)
from core.serato_crate import (
    DEFAULT_SERATO_SUBCRATES_DIR,
    SERATO_NESTED_DELIMITER,
    add_tracks_to_crate,
    normalize_serato_track_path,
    read_crate_file,
    update_genre_crates,
    write_crate_file,
)
from core.serato_sync import sync_track_to_serato
from core.taxonomy import clean_active_taxonomy
from db.database import (
    DB_DIR,
    DEFAULT_DB_PATH,
    get_connection,
    init_db,
    list_all_tracks,
    list_genre_aliases,
    log_crate_export,
    upsert_genre_alias,
    upsert_track,
)

DEFAULT_BACKUP_CONFIG_PATH = DB_DIR / "backup_config.json"
DEFAULT_PENDING_RELINKS_PATH = DB_DIR / "pending_relinks.json"
DEFAULT_AUTO_SAVE_DIR = Path.home() / "Documents" / "CrateForge Backups"

BACKUP_FORMAT_VERSION = 1
AUTO_SNAPSHOT_MIN_INTERVAL_SEC = 300  # Rotate timestamped autosave at most every 5 min
SUPPORTED_AUDIO_EXTENSIONS = {".mp3", ".aif", ".aiff", ".wav", ".flac", ".m4a", ".aac", ".ogg"}

_IGNORED_SCAN_DIRS = {
    ".git",
    ".Trash",
    "__pycache__",
    "node_modules",
    "_CrateForge_Backups",
    "CrateForge Backups",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, path)


def _atomic_write_json(path: Path, data: Any) -> None:
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))


def load_backup_config(config_path: Path = DEFAULT_BACKUP_CONFIG_PATH) -> Dict[str, Any]:
    """Load persistent CrateForge backup and auto-save configuration."""
    defaults: Dict[str, Any] = {
        "auto_save_enabled": True,
        "auto_save_dir": str(DEFAULT_AUTO_SAVE_DIR),
        "cloud_mirror_dir": None,
        "cloud_auto_sync": False,
        "max_rolling_snapshots": 10,
        "last_auto_save_at": None,
        "last_auto_save_path": None,
        "last_manual_backup_at": None,
        "last_manual_backup_path": None,
        "legacy_taxonomy_migrated": False,
        "taxonomy": {},
    }
    if not config_path.is_file():
        defaults["legacy_taxonomy_migrated"] = True
        return defaults
    try:
        loaded = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            defaults.update(loaded)
    except Exception:
        pass
    defaults["auto_save_enabled"] = bool(defaults.get("auto_save_enabled", True))
    defaults["cloud_auto_sync"] = bool(defaults.get("cloud_auto_sync", False))
    defaults["legacy_taxonomy_migrated"] = bool(defaults.get("legacy_taxonomy_migrated", False))
    defaults["max_rolling_snapshots"] = max(1, min(50, int(defaults.get("max_rolling_snapshots") or 10)))
    if not defaults.get("auto_save_dir"):
        defaults["auto_save_dir"] = str(DEFAULT_AUTO_SAVE_DIR)
    if not isinstance(defaults.get("taxonomy"), dict):
        defaults["taxonomy"] = {}
    elif config_path == DEFAULT_BACKUP_CONFIG_PATH and defaults["taxonomy"]:
        aliases = list_genre_aliases(DEFAULT_DB_PATH) if DEFAULT_DB_PATH.exists() else []
        defaults["taxonomy"] = clean_active_taxonomy(defaults["taxonomy"], aliases=aliases)
    return defaults


def save_backup_config(
    updates: Dict[str, Any],
    config_path: Path = DEFAULT_BACKUP_CONFIG_PATH,
) -> Dict[str, Any]:
    """Merge and atomically persist updates into backup configuration."""
    cfg = load_backup_config(config_path=config_path)
    for key in (
        "auto_save_enabled",
        "auto_save_dir",
        "cloud_mirror_dir",
        "cloud_auto_sync",
        "max_rolling_snapshots",
        "last_auto_save_at",
        "last_auto_save_path",
        "last_manual_backup_at",
        "last_manual_backup_path",
        "legacy_taxonomy_migrated",
        "taxonomy",
    ):
        if key in updates:
            if key == "taxonomy" and isinstance(updates[key], dict) and config_path == DEFAULT_BACKUP_CONFIG_PATH:
                aliases = list_genre_aliases(DEFAULT_DB_PATH) if DEFAULT_DB_PATH.exists() else []
                cfg[key] = clean_active_taxonomy(updates[key], aliases=aliases)
            else:
                cfg[key] = updates[key]
    cfg["auto_save_enabled"] = bool(cfg.get("auto_save_enabled", True))
    cfg["cloud_auto_sync"] = bool(cfg.get("cloud_auto_sync", False))
    cfg["legacy_taxonomy_migrated"] = bool(cfg.get("legacy_taxonomy_migrated", False))
    cfg["max_rolling_snapshots"] = max(1, min(50, int(cfg.get("max_rolling_snapshots") or 10)))
    _atomic_write_json(config_path, cfg)
    return cfg


def _normalize_text_token(value: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _resolve_cloud_backup_dir(base_path: Path) -> Path:
    if base_path.name.lower() == "crateforge backups":
        return base_path
    return base_path / "CrateForge Backups"


def detect_cloud_drive_folders(home_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Detect synced Dropbox, Google Drive, iCloud Drive, and OneDrive folders on macOS."""
    home = (home_dir or Path.home()).expanduser()
    candidates: List[Tuple[str, str, Path]] = []

    for p in (home / "Dropbox",):
        if p.is_dir():
            candidates.append(("dropbox", "Dropbox", p))
    cloud_storage = home / "Library" / "CloudStorage"
    if cloud_storage.is_dir():
        for entry in sorted(cloud_storage.iterdir()):
            if not entry.is_dir():
                continue
            low = entry.name.lower()
            if "dropbox" in low:
                candidates.append(("dropbox", f"Dropbox ({entry.name})", entry))
            elif "googledrive" in low:
                my_drive = entry / "My Drive"
                target = my_drive if my_drive.is_dir() else entry
                candidates.append(("google_drive", f"Google Drive ({entry.name})", target))
            elif "onedrive" in low:
                candidates.append(("onedrive", f"OneDrive ({entry.name})", entry))

    if (home / "Google Drive").is_dir():
        gd_root = home / "Google Drive"
        gd_target = (gd_root / "My Drive") if (gd_root / "My Drive").is_dir() else gd_root
        candidates.append(("google_drive", "Google Drive", gd_target))

    icloud_root = home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    if icloud_root.is_dir():
        candidates.append(("icloud", "iCloud Drive", icloud_root))

    if (home / "OneDrive").is_dir():
        candidates.append(("onedrive", "OneDrive", home / "OneDrive"))

    seen_resolved: set[str] = set()
    detected: List[Dict[str, Any]] = []
    for provider, label, root_path in candidates:
        try:
            resolved = str(root_path.resolve())
        except Exception:
            resolved = str(root_path)
        if resolved in seen_resolved:
            continue
        seen_resolved.add(resolved)
        backup_dir = _resolve_cloud_backup_dir(root_path)
        detected.append(
            {
                "id": f"{provider}:{len(detected)}",
                "provider": provider,
                "label": label,
                "root_path": str(root_path),
                "backup_dir": str(backup_dir),
                "has_existing_backup": (backup_dir / "latest_crateforge_backup.cfbackup").is_file(),
            }
        )
    return detected


def _collect_custom_crates(
    tracks: List[Any],
    crate_exports: List[Dict[str, Any]],
    taxonomy: Dict[str, List[str]],
    subcrates_dir: Path,
    library_root: Path,
) -> List[Dict[str, Any]]:
    """Collect custom `.crate` definitions (e.g. AI Set Builder or Hybrid crates)."""
    genre_stems: set[str] = set()
    for t in tracks:
        g = sanitize_folder_name(t.genre or "")
        s = sanitize_folder_name(t.subgenre or "")
        if g:
            genre_stems.add(g.lower())
        if g and s:
            genre_stems.add(f"{g}{SERATO_NESTED_DELIMITER}{s}".lower())
    for g, subs in taxonomy.items():
        sg_parent = sanitize_folder_name(g)
        if sg_parent:
            genre_stems.add(sg_parent.lower())
        for sub in subs or []:
            sg_sub = sanitize_folder_name(sub)
            if sg_parent and sg_sub:
                genre_stems.add(f"{sg_parent}{SERATO_NESTED_DELIMITER}{sg_sub}".lower())

    custom_crates: List[Dict[str, Any]] = []
    seen_files: set[str] = set()
    if not subcrates_dir.is_dir():
        return custom_crates

    for exp in crate_exports:
        raw_p = str(exp.get("crate_path") or "").strip()
        if not raw_p:
            continue
        cpath = Path(raw_p).expanduser()
        if not cpath.is_file() or cpath.name in seen_files:
            continue
        if cpath.stem.lower() in genre_stems:
            continue
        seen_files.add(cpath.name)
        try:
            parsed = read_crate_file(cpath)
        except Exception:
            continue
        crate_tracks: List[Dict[str, Any]] = []
        for serato_entry in parsed.tracks:
            if "://" in serato_entry:
                crate_tracks.append(
                    {
                        "source_type": "streaming",
                        "portable_id": serato_entry,
                        "filename": serato_entry,
                        "relative_path": "",
                    }
                )
            else:
                abs_candidate = Path("/" + serato_entry.lstrip("/"))
                rel_path = ""
                try:
                    rel_path = str(abs_candidate.resolve().relative_to(library_root.expanduser().resolve()))
                except Exception:
                    rel_path = ""
                crate_tracks.append(
                    {
                        "source_type": "local",
                        "portable_id": serato_entry,
                        "filename": abs_candidate.name,
                        "relative_path": rel_path,
                    }
                )
        if crate_tracks:
            custom_crates.append(
                {
                    "crate_name": exp.get("crate_name") or cpath.stem,
                    "filename": cpath.name,
                    "query_prompt": exp.get("query_prompt") or "",
                    "tracks": crate_tracks,
                }
            )
    return custom_crates


def build_backup_snapshot(
    taxonomy: Optional[Dict[str, List[str]]] = None,
    db_path: Path = DEFAULT_DB_PATH,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    config_path: Path = DEFAULT_BACKUP_CONFIG_PATH,
) -> Dict[str, Any]:
    """Build a complete portable CrateForge backup snapshot dictionary."""
    init_db(db_path)
    cfg = load_backup_config(config_path=config_path)
    merged_taxonomy: Dict[str, List[str]] = {}
    base_tax = taxonomy if isinstance(taxonomy, dict) and taxonomy else cfg.get("taxonomy", {})
    for g, subs in (base_tax or {}).items():
        clean_g = str(g).strip()
        if not clean_g:
            continue
        clean_subs = [str(s).strip() for s in (subs or []) if str(s).strip()]
        merged_taxonomy[clean_g] = list(dict.fromkeys(clean_subs))

    tracks = list_all_tracks(db_path=db_path)
    resolved_lib = library_root.expanduser().resolve()

    track_entries: List[Dict[str, Any]] = []
    local_count = 0
    streaming_count = 0
    labeled_count = 0

    for t in tracks:
        genre_clean = (t.genre or "").strip()
        sub_clean = (t.subgenre or "").strip()
        if genre_clean:
            labeled_count += 1
            subs_list = merged_taxonomy.setdefault(genre_clean, ["General"])
            if sub_clean and sub_clean not in subs_list:
                subs_list.append(sub_clean)

        rel_path = ""
        filename = t.filepath
        file_size: Optional[int] = None
        if t.source_type == "local" and "://" not in (t.filepath or ""):
            local_count += 1
            p_obj = Path(t.filepath).expanduser()
            filename = p_obj.name
            try:
                if p_obj.is_file():
                    file_size = p_obj.stat().st_size
                rel_path = str(p_obj.resolve().relative_to(resolved_lib))
            except Exception:
                rel_path = ""
        else:
            streaming_count += 1

        track_entries.append(
            {
                "filepath": t.filepath,
                "relative_path": rel_path,
                "filename": filename,
                "file_size": file_size,
                "title": t.title or "",
                "artist": t.artist or "",
                "bpm": t.bpm,
                "musical_key": t.musical_key,
                "camelot_code": t.camelot_code,
                "genre": genre_clean,
                "subgenre": sub_clean,
                "source_type": t.source_type,
                "cloud_id": t.cloud_id,
                "created_at": t.created_at,
            }
        )

    crate_exports: List[Dict[str, Any]] = []
    with get_connection(db_path) as conn:
        for r in conn.execute(
            "SELECT crate_name, crate_path, query_prompt, track_count, created_at FROM crate_exports ORDER BY id ASC"
        ).fetchall():
            crate_exports.append(dict(r))

    custom_crates = _collect_custom_crates(
        tracks=tracks,
        crate_exports=crate_exports,
        taxonomy=merged_taxonomy,
        subcrates_dir=subcrates_dir,
        library_root=library_root,
    )

    if isinstance(taxonomy, dict) and taxonomy:
        save_backup_config({"taxonomy": merged_taxonomy}, config_path=config_path)

    subgenre_count = sum(len(v) for v in merged_taxonomy.values())
    aliases = list_genre_aliases(db_path=db_path)
    return {
        "app": "CrateForge",
        "format_version": BACKUP_FORMAT_VERSION,
        "created_at": _utc_now_iso(),
        "source_library_root": str(library_root),
        "summary": {
            "track_count": len(track_entries),
            "labeled_count": labeled_count,
            "local_count": local_count,
            "streaming_count": streaming_count,
            "genre_count": len(merged_taxonomy),
            "subgenre_count": subgenre_count,
            "custom_crate_count": len(custom_crates),
        },
        "taxonomy": merged_taxonomy,
        "genre_aliases": aliases,
        "tracks": track_entries,
        "crate_exports": crate_exports,
        "custom_crates": custom_crates,
    }


def export_backup_file(
    target_path: str | Path,
    taxonomy: Optional[Dict[str, List[str]]] = None,
    db_path: Path = DEFAULT_DB_PATH,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    config_path: Path = DEFAULT_BACKUP_CONFIG_PATH,
    mark_manual: bool = True,
) -> Dict[str, Any]:
    """Write a `.cfbackup` snapshot to disk atomically and return metadata."""
    out_path = Path(target_path).expanduser()
    if out_path.suffix.lower() not in {".cfbackup", ".json"}:
        out_path = out_path.with_suffix(".cfbackup")

    snapshot = build_backup_snapshot(
        taxonomy=taxonomy,
        db_path=db_path,
        library_root=library_root,
        subcrates_dir=subcrates_dir,
        config_path=config_path,
    )
    _atomic_write_json(out_path, snapshot)

    if mark_manual:
        save_backup_config(
            {
                "last_manual_backup_at": snapshot["created_at"],
                "last_manual_backup_path": str(out_path),
            },
            config_path=config_path,
        )

    return {
        "ok": True,
        "path": str(out_path),
        "filename": out_path.name,
        "size_bytes": out_path.stat().st_size,
        "created_at": snapshot["created_at"],
        "summary": snapshot["summary"],
    }


def save_backup_to_cloud_folder(
    cloud_folder: str | Path,
    taxonomy: Optional[Dict[str, List[str]]] = None,
    db_path: Path = DEFAULT_DB_PATH,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    config_path: Path = DEFAULT_BACKUP_CONFIG_PATH,
) -> Dict[str, Any]:
    """Save a snapshot into `<cloud_folder>/CrateForge Backups/` (latest + timestamped)."""
    target_dir = _resolve_cloud_backup_dir(Path(cloud_folder).expanduser())
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    stamped_path = target_dir / f"crateforge_backup_{ts}.cfbackup"
    latest_path = target_dir / "latest_crateforge_backup.cfbackup"

    snapshot = build_backup_snapshot(
        taxonomy=taxonomy,
        db_path=db_path,
        library_root=library_root,
        subcrates_dir=subcrates_dir,
        config_path=config_path,
    )
    serialized = json.dumps(snapshot, indent=2, ensure_ascii=False)
    _atomic_write_text(stamped_path, serialized)
    _atomic_write_text(latest_path, serialized)

    save_backup_config(
        {
            "last_manual_backup_at": snapshot["created_at"],
            "last_manual_backup_path": str(stamped_path),
        },
        config_path=config_path,
    )
    return {
        "ok": True,
        "path": str(stamped_path),
        "latest_path": str(latest_path),
        "filename": stamped_path.name,
        "size_bytes": stamped_path.stat().st_size,
        "created_at": snapshot["created_at"],
        "summary": snapshot["summary"],
    }


def run_auto_save(
    reason: str = "mutation",
    force_snapshot: bool = False,
    taxonomy: Optional[Dict[str, List[str]]] = None,
    db_path: Path = DEFAULT_DB_PATH,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    config_path: Path = DEFAULT_BACKUP_CONFIG_PATH,
) -> Dict[str, Any]:
    """
    Create an incremental rolling auto-backup if `auto_save_enabled` is True.
    Always refreshes `latest_autosave.cfbackup` immediately, and writes a rotated
    timestamped file when `force_snapshot` is set or >= 5 minutes have elapsed.
    """
    cfg = load_backup_config(config_path=config_path)
    if not cfg.get("auto_save_enabled", True):
        return {"ok": True, "skipped": True, "reason": "auto_save_disabled"}

    auto_dir = Path(str(cfg.get("auto_save_dir") or DEFAULT_AUTO_SAVE_DIR)).expanduser()
    auto_dir.mkdir(parents=True, exist_ok=True)

    snapshot = build_backup_snapshot(
        taxonomy=taxonomy,
        db_path=db_path,
        library_root=library_root,
        subcrates_dir=subcrates_dir,
        config_path=config_path,
    )
    snapshot["auto_save_reason"] = reason
    serialized = json.dumps(snapshot, indent=2, ensure_ascii=False)

    latest_file = auto_dir / "latest_autosave.cfbackup"
    _atomic_write_text(latest_file, serialized)

    rolling_files = sorted(
        auto_dir.glob("autosave_*.cfbackup"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    should_rotate = force_snapshot or not rolling_files
    if not should_rotate and rolling_files:
        age = time.time() - rolling_files[0].stat().st_mtime
        if age >= AUTO_SNAPSHOT_MIN_INTERVAL_SEC:
            should_rotate = True

    rotated_path: Optional[Path] = None
    if should_rotate:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        rotated_path = auto_dir / f"autosave_{ts}.cfbackup"
        _atomic_write_text(rotated_path, serialized)
        rolling_files = sorted(
            auto_dir.glob("autosave_*.cfbackup"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        max_keep = int(cfg.get("max_rolling_snapshots") or 10)
        for stale in rolling_files[max_keep:]:
            try:
                stale.unlink(missing_ok=True)
            except Exception:
                pass

    cloud_mirror_raw = cfg.get("cloud_mirror_dir")
    mirrored_path: Optional[str] = None
    if cloud_mirror_raw:
        try:
            mirror_dir = _resolve_cloud_backup_dir(Path(str(cloud_mirror_raw)).expanduser())
            mirror_dir.mkdir(parents=True, exist_ok=True)
            mirror_latest = mirror_dir / "latest_crateforge_backup.cfbackup"
            _atomic_write_text(mirror_latest, serialized)
            mirrored_path = str(mirror_latest)
        except Exception:
            mirrored_path = None

    saved_path = str(rotated_path or latest_file)
    save_backup_config(
        {
            "last_auto_save_at": snapshot["created_at"],
            "last_auto_save_path": saved_path,
        },
        config_path=config_path,
    )

    if cfg.get("cloud_auto_sync") and config_path == DEFAULT_BACKUP_CONFIG_PATH:
        import threading as _threading

        def _bg_cloud_upload(snap_path: Path) -> None:
            try:
                from core.cloud_sync import get_cloud_auth_status, upload_backup_to_cloud

                auth_st = get_cloud_auth_status()
                for prov, pinfo in (auth_st.get("providers") or {}).items():
                    if pinfo.get("connected"):
                        upload_backup_to_cloud(prov, snap_path)
            except Exception:
                pass

        _threading.Thread(target=_bg_cloud_upload, args=(latest_file,), daemon=True).start()

    return {
        "ok": True,
        "skipped": False,
        "path": saved_path,
        "latest_path": str(latest_file),
        "cloud_mirror_path": mirrored_path,
        "created_at": snapshot["created_at"],
        "summary": snapshot["summary"],
    }


def _read_snapshot_meta(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = _load_snapshot_payload(snapshot_path=path)
        summary = data.get("summary") or {}
        return {
            "filename": path.name,
            "path": str(path),
            "size_bytes": path.stat().st_size,
            "created_at": data.get("created_at") or "",
            "modified_at": datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z"),
            "track_count": int(summary.get("track_count") or len(data.get("tracks") or [])),
            "genre_count": int(summary.get("genre_count") or len(data.get("taxonomy") or {})),
            "kind": "autosave" if "autosave" in path.name.lower() else "manual",
        }
    except Exception:
        return None


def list_available_backups(
    config_path: Path = DEFAULT_BACKUP_CONFIG_PATH,
    home_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """List recent snapshots across auto-save directory, cloud mirror, and detected cloud drives."""
    cfg = load_backup_config(config_path=config_path)
    scan_dirs: List[Path] = [Path(str(cfg.get("auto_save_dir") or DEFAULT_AUTO_SAVE_DIR)).expanduser()]
    if cfg.get("cloud_mirror_dir"):
        scan_dirs.append(_resolve_cloud_backup_dir(Path(str(cfg["cloud_mirror_dir"])).expanduser()))
    for cf in detect_cloud_drive_folders(home_dir=home_dir):
        scan_dirs.append(Path(cf["backup_dir"]))

    seen: set[str] = set()
    items: List[Dict[str, Any]] = []
    for directory in scan_dirs:
        if not directory.is_dir():
            continue
        for fpath in directory.glob("*.cfbackup"):
            try:
                resolved = str(fpath.resolve())
            except Exception:
                resolved = str(fpath)
            if resolved in seen:
                continue
            seen.add(resolved)
            meta = _read_snapshot_meta(fpath)
            if meta:
                items.append(meta)

    items.sort(key=lambda item: item.get("modified_at") or "", reverse=True)
    return items[:25]


def _load_snapshot_payload(
    snapshot_path: Optional[str | Path] = None,
    snapshot_content: Optional[str] = None,
    snapshot_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if isinstance(snapshot_data, dict):
        parsed = snapshot_data
    elif snapshot_content is not None:
        parsed = json.loads(snapshot_content)
    elif snapshot_path is not None:
        p = Path(snapshot_path).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"Backup file not found: {p}")
        raw_bytes = p.read_bytes()
        if raw_bytes[:2] == b"\x1f\x8b":
            raw_bytes = gzip.decompress(raw_bytes)
        parsed = json.loads(raw_bytes.decode("utf-8"))
    else:
        raise ValueError("Missing snapshot_path, snapshot_content, or snapshot_data.")

    if not isinstance(parsed, dict) or parsed.get("app") != "CrateForge" or "tracks" not in parsed:
        raise ValueError("Invalid CrateForge backup snapshot format.")
    return parsed


def _build_local_file_index(search_dirs: Iterable[Path]) -> Dict[str, Any]:
    """Scan search directories once to build fast relinking lookup maps."""
    by_relpath: Dict[str, Path] = {}
    by_name_size: Dict[Tuple[str, int], Path] = {}
    by_name: Dict[str, List[Path]] = {}
    by_artist_title: Dict[Tuple[str, str], List[Path]] = {}
    all_files: List[Path] = []

    seen_files: set[str] = set()
    for raw_root in search_dirs:
        root = Path(raw_root).expanduser()
        if not root.is_dir():
            continue
        resolved_root = root.resolve()
        for current_dir, dirnames, filenames in os.walk(resolved_root):
            dirnames[:] = [
                d for d in dirnames if not d.startswith(".") and d not in _IGNORED_SCAN_DIRS
            ]
            for fname in filenames:
                if fname.startswith("."):
                    continue
                fpath = Path(current_dir) / fname
                if fpath.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
                    continue
                rstr = str(fpath)
                if rstr in seen_files:
                    continue
                seen_files.add(rstr)
                all_files.append(fpath)

                try:
                    rel = str(fpath.relative_to(resolved_root)).lower()
                    by_relpath.setdefault(rel, fpath)
                except Exception:
                    pass

                low_name = fname.lower()
                by_name.setdefault(low_name, []).append(fpath)
                try:
                    by_name_size.setdefault((low_name, fpath.stat().st_size), fpath)
                except Exception:
                    pass

                # Fast filename heuristic (`Artist - Title`) before touching mutagen
                stem = fpath.stem
                if " - " in stem:
                    a_part, t_part = stem.split(" - ", 1)
                    key = (_normalize_text_token(a_part), _normalize_text_token(t_part))
                    if key[0] and key[1]:
                        by_artist_title.setdefault(key, []).append(fpath)

    return {
        "by_relpath": by_relpath,
        "by_name_size": by_name_size,
        "by_name": by_name,
        "by_artist_title": by_artist_title,
        "all_files": all_files,
        "tag_index_built": False,
    }


def _populate_tag_index(index: Dict[str, Any]) -> None:
    """Lazily read ID3/audio tags when filename/path matching misses a renamed file."""
    if index.get("tag_index_built"):
        return
    by_artist_title: Dict[Tuple[str, str], List[Path]] = index["by_artist_title"]
    for fpath in index["all_files"][:2000]:
        try:
            meta = extract_track_metadata(fpath)
            key = (_normalize_text_token(meta.artist), _normalize_text_token(meta.title))
            if key[0] and key[1]:
                existing = by_artist_title.setdefault(key, [])
                if fpath not in existing:
                    existing.append(fpath)
        except Exception:
            continue
    index["tag_index_built"] = True


def _match_local_track(
    entry: Dict[str, Any],
    index: Dict[str, Any],
    claimed: set[str],
) -> Tuple[Optional[Path], str]:
    """Match a backed-up local track entry against scanned audio files."""
    orig_fp = str(entry.get("filepath") or "").strip()
    if orig_fp and "://" not in orig_fp:
        orig_p = Path(orig_fp).expanduser()
        if orig_p.is_file():
            return orig_p.resolve(), "exact_path"

    rel_p = str(entry.get("relative_path") or "").strip().lower()
    if rel_p and rel_p in index["by_relpath"]:
        cand = index["by_relpath"][rel_p]
        if cand.is_file() and str(cand) not in claimed:
            return cand, "relative_path"

    fname = str(entry.get("filename") or "").strip().lower()
    fsize = entry.get("file_size")
    if fname and fsize is not None:
        cand = index["by_name_size"].get((fname, int(fsize)))
        if cand and cand.is_file() and str(cand) not in claimed:
            return cand, "filename_size"

    if fname and fname in index["by_name"]:
        for cand in index["by_name"][fname]:
            if cand.is_file() and str(cand) not in claimed:
                return cand, "filename"

    artist_tok = _normalize_text_token(entry.get("artist"))
    title_tok = _normalize_text_token(entry.get("title"))
    if artist_tok and title_tok:
        cands = index["by_artist_title"].get((artist_tok, title_tok), [])
        for cand in cands:
            if cand.is_file() and str(cand) not in claimed:
                return cand, "artist_title"
        _populate_tag_index(index)
        cands = index["by_artist_title"].get((artist_tok, title_tok), [])
        for cand in cands:
            if cand.is_file() and str(cand) not in claimed:
                return cand, "id3_artist_title"

    return None, "missing"


def load_pending_relinks(pending_path: Path = DEFAULT_PENDING_RELINKS_PATH) -> List[Dict[str, Any]]:
    if not pending_path.is_file():
        return []
    try:
        data = json.loads(pending_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_pending_relinks(items: List[Dict[str, Any]], pending_path: Path = DEFAULT_PENDING_RELINKS_PATH) -> None:
    _atomic_write_json(pending_path, items)


def _track_signature(entry: Dict[str, Any]) -> str:
    fname = str(entry.get("filename") or "").strip().lower()
    artist = _normalize_text_token(entry.get("artist"))
    title = _normalize_text_token(entry.get("title"))
    return f"{fname}::{artist}::{title}"


def _default_scan_dirs(library_root: Path, extra_dirs: Optional[List[str | Path]] = None) -> List[Path]:
    dirs: List[Path] = []
    for raw in extra_dirs or []:
        if raw:
            p = Path(raw).expanduser()
            if p.is_dir():
                dirs.append(p)
    for base in (
        library_root,
        Path.home() / "Music",
        Path.home() / "Downloads",
    ):
        p = Path(base).expanduser()
        if p.is_dir() and p not in dirs:
            dirs.append(p)
    return dirs


def preview_backup_snapshot(
    snapshot_path: Optional[str | Path] = None,
    snapshot_content: Optional[str] = None,
    snapshot_data: Optional[Dict[str, Any]] = None,
    search_dirs: Optional[List[str | Path]] = None,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
) -> Dict[str, Any]:
    """Dry-run inspection of a `.cfbackup` snapshot showing how many tracks match right now."""
    snapshot = _load_snapshot_payload(
        snapshot_path=snapshot_path,
        snapshot_content=snapshot_content,
        snapshot_data=snapshot_data,
    )
    scan_dirs = _default_scan_dirs(library_root, search_dirs)
    index = _build_local_file_index(scan_dirs)
    claimed: set[str] = set()

    tracks = snapshot.get("tracks") or []
    matched_local = 0
    missing_local = 0
    streaming_count = 0
    missing_samples: List[str] = []

    for entry in tracks:
        if entry.get("source_type") == "streaming" or "://" in str(entry.get("filepath") or ""):
            streaming_count += 1
            continue
        matched_path, _ = _match_local_track(entry, index, claimed)
        if matched_path:
            claimed.add(str(matched_path))
            matched_local += 1
        else:
            missing_local += 1
            if len(missing_samples) < 8:
                label = f"{entry.get('artist') or 'Unknown'} - {entry.get('title') or entry.get('filename')}"
                missing_samples.append(label)

    taxonomy = snapshot.get("taxonomy") or {}
    return {
        "ok": True,
        "created_at": snapshot.get("created_at"),
        "source_library_root": snapshot.get("source_library_root"),
        "total_tracks": len(tracks),
        "matched_local": matched_local,
        "missing_local": missing_local,
        "streaming_count": streaming_count,
        "genre_count": len(taxonomy),
        "subgenre_count": sum(len(v) for v in taxonomy.values() if isinstance(v, list)),
        "custom_crate_count": len(snapshot.get("custom_crates") or []),
        "missing_samples": missing_samples,
        "taxonomy": taxonomy,
    }


def _restore_single_track(
    entry: Dict[str, Any],
    matched_local_path: Optional[Path],
    library_root: Path,
    subcrates_dir: Path,
    db_path: Path,
    file_mode: str,
    sync_serato: bool,
) -> Optional[str]:
    """Restore one track (local or streaming) into `library.db` and Serato crates."""
    genre = str(entry.get("genre") or "").strip()
    subgenre = str(entry.get("subgenre") or "").strip()
    is_labeled = bool(genre and genre != "Pending Review")
    source_type = "streaming" if (
        entry.get("source_type") == "streaming" or "://" in str(entry.get("filepath") or "")
    ) else "local"

    bpm_val: Optional[float] = None
    if entry.get("bpm") not in (None, ""):
        try:
            bpm_val = round(float(entry["bpm"]), 2)
        except Exception:
            bpm_val = None
    musical_key = entry.get("musical_key")

    if source_type == "streaming":
        fp = str(entry.get("filepath") or "")
        if not fp and entry.get("cloud_id"):
            fp = str(entry["cloud_id"])
        upsert_track(
            filepath=fp,
            title=str(entry.get("title") or ""),
            artist=str(entry.get("artist") or ""),
            genre=genre,
            subgenre=subgenre or ("General" if is_labeled else ""),
            bpm=bpm_val,
            musical_key=musical_key,
            source_type="streaming",
            cloud_id=entry.get("cloud_id") or fp,
            db_path=db_path,
        )
        if is_labeled and sync_serato:
            sync_track_to_serato(
                filepath=fp,
                primary_genre=genre,
                subgenre=subgenre or "General",
                source_type="streaming",
                subcrates_dir=subcrates_dir,
            )
            _log_genre_crates(genre, subgenre or "General", subcrates_dir, db_path)
        return normalize_serato_track_path(fp)

    if matched_local_path is None or not matched_local_path.is_file():
        return None

    resolved_lib = library_root.expanduser().resolve()
    inside_lib = resolved_lib in matched_local_path.resolve().parents
    effective_mode = "move" if (inside_lib or file_mode == "move") else "copy"

    if is_labeled:
        final_sub = subgenre or "General"
        route_res = route_audio_file(
            filepath=matched_local_path,
            primary_genre=genre,
            subgenre=final_sub,
            mode=effective_mode,
            library_root=library_root,
        )
        routed_path = route_res.target_path
        update_genre_crates(
            filepath=routed_path,
            primary_genre=genre,
            subgenre=final_sub,
            subcrates_dir=subcrates_dir,
        )
        write_id3_genre_tag(routed_path, genre, final_sub)
        if bpm_val is not None and bpm_val > 0:
            write_id3_bpm_tag(routed_path, bpm_val)
        upsert_track(
            filepath=routed_path,
            title=str(entry.get("title") or route_res.metadata.title or routed_path.stem),
            artist=str(entry.get("artist") or route_res.metadata.artist or ""),
            genre=genre,
            subgenre=final_sub,
            bpm=bpm_val if bpm_val is not None else route_res.metadata.bpm,
            musical_key=musical_key or route_res.metadata.musical_key,
            source_type="local",
            db_path=db_path,
        )
        if sync_serato:
            sync_track_to_serato(
                filepath=routed_path,
                primary_genre=genre,
                subgenre=final_sub,
                source_type="local",
                subcrates_dir=subcrates_dir,
            )
        _log_genre_crates(genre, final_sub, subcrates_dir, db_path)
        return normalize_serato_track_path(routed_path)

    meta = extract_track_metadata(matched_local_path)
    upsert_track(
        filepath=matched_local_path,
        title=str(entry.get("title") or meta.title or matched_local_path.stem),
        artist=str(entry.get("artist") or meta.artist or ""),
        genre="",
        subgenre="",
        bpm=bpm_val if bpm_val is not None else meta.bpm,
        musical_key=musical_key or meta.musical_key,
        source_type="local",
        db_path=db_path,
    )
    return normalize_serato_track_path(matched_local_path)


def _log_genre_crates(genre: str, subgenre: str, subcrates_dir: Path, db_path: Path) -> None:
    safe_g = sanitize_folder_name(genre)
    safe_s = sanitize_folder_name(subgenre)
    parent_p = subcrates_dir / f"{safe_g}.crate"
    sub_p = subcrates_dir / f"{safe_g}{SERATO_NESTED_DELIMITER}{safe_s}.crate"
    if parent_p.is_file():
        count = len(read_crate_file(parent_p).tracks)
        log_crate_export(genre, parent_p, f"Genre Crate: {genre}", count, db_path=db_path)
    if safe_s and sub_p.is_file():
        count = len(read_crate_file(sub_p).tracks)
        log_crate_export(f"{genre} / {subgenre}", sub_p, f"Sub-Genre Crate: {genre} / {subgenre}", count, db_path=db_path)


def _merge_taxonomy(
    base: Dict[str, List[str]],
    incoming: Dict[str, List[str]],
    replace: bool,
) -> Dict[str, List[str]]:
    merged: Dict[str, List[str]] = {} if replace else {
        k: list(dict.fromkeys(v)) for k, v in (base or {}).items() if isinstance(v, list)
    }
    for g, subs in (incoming or {}).items():
        clean_g = str(g).strip()
        if not clean_g:
            continue
        existing = merged.setdefault(clean_g, [])
        for s in subs or []:
            clean_s = str(s).strip()
            if clean_s and clean_s not in existing:
                existing.append(clean_s)
        if not existing:
            existing.append("General")
    return merged


def restore_backup_snapshot(
    snapshot_path: Optional[str | Path] = None,
    snapshot_content: Optional[str] = None,
    snapshot_data: Optional[Dict[str, Any]] = None,
    search_dirs: Optional[List[str | Path]] = None,
    file_mode: str = "copy",
    merge_mode: str = "merge",
    sync_serato: bool = True,
    db_path: Path = DEFAULT_DB_PATH,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    config_path: Path = DEFAULT_BACKUP_CONFIG_PATH,
    pending_path: Path = DEFAULT_PENDING_RELINKS_PATH,
) -> Dict[str, Any]:
    """
    Restore CrateForge taxonomy, track labels, Serato crates, and DB records from a `.cfbackup`
    snapshot, storing any unmatched local tracks in `pending_relinks.json` for later relinking.
    """
    init_db(db_path)
    snapshot = _load_snapshot_payload(
        snapshot_path=snapshot_path,
        snapshot_content=snapshot_content,
        snapshot_data=snapshot_data,
    )

    if merge_mode == "replace":
        with get_connection(db_path) as conn:
            conn.execute("DELETE FROM track_embeddings")
            conn.execute("DELETE FROM tracks")
            conn.execute("DELETE FROM crate_exports")
            conn.execute("DELETE FROM genre_aliases")

    for alias_row in snapshot.get("genre_aliases") or []:
        if isinstance(alias_row, dict):
            upsert_genre_alias(
                source_genre=str(alias_row.get("source_genre") or ""),
                source_subgenre=str(alias_row.get("source_subgenre") or ""),
                target_genre=str(alias_row.get("target_genre") or ""),
                target_subgenre=str(alias_row.get("target_subgenre") or ""),
                db_path=db_path,
            )

    cfg = load_backup_config(config_path=config_path)
    restored_taxonomy = _merge_taxonomy(
        cfg.get("taxonomy", {}),
        snapshot.get("taxonomy") or {},
        replace=(merge_mode == "replace"),
    )
    save_backup_config({"taxonomy": restored_taxonomy}, config_path=config_path)

    scan_dirs = _default_scan_dirs(library_root, search_dirs)
    index = _build_local_file_index(scan_dirs)
    claimed: set[str] = set()

    restored_local = 0
    restored_streaming = 0
    failed_count = 0
    restore_errors: List[str] = []
    pending_items: List[Dict[str, Any]] = []
    if merge_mode == "merge":
        pending_items = load_pending_relinks(pending_path=pending_path)
    pending_sigs = {_track_signature(p) for p in pending_items}

    # Map old portable/relative/filename identifiers -> newly restored Serato path for custom crates
    relinked_crate_map: Dict[str, str] = {}

    for entry in snapshot.get("tracks") or []:
        is_streaming = entry.get("source_type") == "streaming" or "://" in str(entry.get("filepath") or "")
        try:
            if is_streaming:
                norm_res = _restore_single_track(
                    entry=entry,
                    matched_local_path=None,
                    library_root=library_root,
                    subcrates_dir=subcrates_dir,
                    db_path=db_path,
                    file_mode=file_mode,
                    sync_serato=sync_serato,
                )
                if norm_res:
                    restored_streaming += 1
                    relinked_crate_map[str(entry.get("filepath") or "").lower()] = norm_res
                    relinked_crate_map[norm_res.lower()] = norm_res
            else:
                matched_path, _ = _match_local_track(entry, index, claimed)
                if matched_path is None:
                    sig = _track_signature(entry)
                    if sig not in pending_sigs:
                        pending_sigs.add(sig)
                        pending_items.append(entry)
                    continue
                claimed.add(str(matched_path))
                norm_res = _restore_single_track(
                    entry=entry,
                    matched_local_path=matched_path,
                    library_root=library_root,
                    subcrates_dir=subcrates_dir,
                    db_path=db_path,
                    file_mode=file_mode,
                    sync_serato=sync_serato,
                )
                if norm_res:
                    restored_local += 1
                    for key_cand in (
                        str(entry.get("filename") or "").lower(),
                        str(entry.get("relative_path") or "").lower(),
                        normalize_serato_track_path(entry.get("filepath") or "").lower(),
                    ):
                        if key_cand:
                            relinked_crate_map[key_cand] = norm_res
        except Exception as exc:
            failed_count += 1
            if len(restore_errors) < 10:
                restore_errors.append(f"{entry.get('filename') or entry.get('title')}: {exc}")

    _save_pending_relinks(pending_items, pending_path=pending_path)

    custom_crates_restored = 0
    for c_item in snapshot.get("custom_crates") or []:
        c_fname = str(c_item.get("filename") or "").strip()
        if not c_fname:
            continue
        target_paths: List[str] = []
        for ct in c_item.get("tracks") or []:
            mapped = None
            for cand_k in (
                str(ct.get("portable_id") or "").lower(),
                str(ct.get("relative_path") or "").lower(),
                str(ct.get("filename") or "").lower(),
            ):
                if cand_k and cand_k in relinked_crate_map:
                    mapped = relinked_crate_map[cand_k]
                    break
            if mapped and mapped not in target_paths:
                target_paths.append(mapped)
        if target_paths:
            crate_out = subcrates_dir / c_fname
            if crate_out.is_file() and merge_mode == "merge":
                add_tracks_to_crate(crate_out, target_paths)
            else:
                write_crate_file(crate_out, target_paths)
            log_crate_export(
                crate_name=str(c_item.get("crate_name") or crate_out.stem),
                crate_path=crate_out,
                query_prompt=str(c_item.get("query_prompt") or "Restored Crate"),
                track_count=len(target_paths),
                db_path=db_path,
            )
            custom_crates_restored += 1

    return {
        "ok": True,
        "restored_local": restored_local,
        "restored_streaming": restored_streaming,
        "pending_local": len(pending_items),
        "failed_count": failed_count,
        "errors": restore_errors,
        "custom_crates_restored": custom_crates_restored,
        "genres_restored": len(restored_taxonomy),
        "subgenres_restored": sum(len(v) for v in restored_taxonomy.values()),
        "taxonomy": restored_taxonomy,
        "pending_relinks": pending_items[:100],
    }


def relink_pending_tracks(
    search_dirs: Optional[List[str | Path]] = None,
    file_mode: str = "copy",
    sync_serato: bool = True,
    db_path: Path = DEFAULT_DB_PATH,
    library_root: Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: Path = DEFAULT_SERATO_SUBCRATES_DIR,
    pending_path: Path = DEFAULT_PENDING_RELINKS_PATH,
) -> Dict[str, Any]:
    """Scan local folders to match and restore tracks stored in `pending_relinks.json`."""
    pending = load_pending_relinks(pending_path=pending_path)
    if not pending:
        return {"ok": True, "relinked_count": 0, "remaining_pending": 0, "pending_relinks": []}

    init_db(db_path)
    scan_dirs = _default_scan_dirs(library_root, search_dirs)
    index = _build_local_file_index(scan_dirs)
    claimed: set[str] = set()

    relinked_count = 0
    still_pending: List[Dict[str, Any]] = []
    for entry in pending:
        matched_path, _ = _match_local_track(entry, index, claimed)
        if matched_path is None:
            still_pending.append(entry)
            continue
        claimed.add(str(matched_path))
        try:
            _restore_single_track(
                entry=entry,
                matched_local_path=matched_path,
                library_root=library_root,
                subcrates_dir=subcrates_dir,
                db_path=db_path,
                file_mode=file_mode,
                sync_serato=sync_serato,
            )
            relinked_count += 1
        except Exception:
            still_pending.append(entry)

    _save_pending_relinks(still_pending, pending_path=pending_path)
    return {
        "ok": True,
        "relinked_count": relinked_count,
        "remaining_pending": len(still_pending),
        "pending_relinks": still_pending[:100],
    }


def consume_pending_relink_for_file(
    filepath: str | Path,
    pending_path: Path = DEFAULT_PENDING_RELINKS_PATH,
) -> Optional[Dict[str, Any]]:
    """
    If a newly ingested audio file matches a pending backed-up track, consume it and
    return its backed-up classification (`genre`, `subgenre`, `bpm`) for auto-labeling.
    """
    pending = load_pending_relinks(pending_path=pending_path)
    if not pending:
        return None
    p = Path(filepath).expanduser()
    if not p.is_file():
        return None
    fname_low = p.name.lower()
    try:
        fsize = p.stat().st_size
    except Exception:
        fsize = None

    meta = extract_track_metadata(p)
    a_tok = _normalize_text_token(meta.artist)
    t_tok = _normalize_text_token(meta.title)

    matched_idx: Optional[int] = None
    for idx, entry in enumerate(pending):
        e_fname = str(entry.get("filename") or "").strip().lower()
        e_size = entry.get("file_size")
        if e_fname and e_fname == fname_low and (e_size is None or fsize is None or int(e_size) == int(fsize)):
            matched_idx = idx
            break
    if matched_idx is None and a_tok and t_tok:
        for idx, entry in enumerate(pending):
            if _normalize_text_token(entry.get("artist")) == a_tok and _normalize_text_token(entry.get("title")) == t_tok:
                matched_idx = idx
                break

    if matched_idx is None:
        return None

    matched_entry = pending.pop(matched_idx)
    _save_pending_relinks(pending, pending_path=pending_path)
    return matched_entry
