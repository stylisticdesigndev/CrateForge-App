#!/usr/bin/env python3
"""
Unit & Integration Tests for CrateForge Phase 1 Backup, Toggleable Auto-Save & Smart Relink Restore.
Runs 100% isolated in `tmp_path` without touching the user's real DJ library or Serato databases.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from mutagen.id3 import ID3, TIT2, TPE1

from core.backup_manager import (
    consume_pending_relink_for_file,
    detect_cloud_drive_folders,
    export_backup_file,
    load_backup_config,
    load_pending_relinks,
    preview_backup_snapshot,
    relink_pending_tracks,
    restore_backup_snapshot,
    run_auto_save,
    save_backup_config,
)
from core.serato_crate import read_crate_file, write_crate_file
from db.database import init_db, list_all_tracks, log_crate_export, upsert_track


def _create_dummy_mp3(path: Path, artist: str, title: str, payload: bytes = b"\xff\xfb\x90\x00" + b"\x00" * 2048) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    tags = ID3()
    tags.add(TPE1(encoding=3, text=artist))
    tags.add(TIT2(encoding=3, text=title))
    tags.save(path)
    return path


def test_backup_export_and_toggleable_autosave(tmp_path: Path) -> None:
    db_path = tmp_path / "source.db"
    lib_root = tmp_path / "DJ Library"
    subcrates = tmp_path / "Subcrates"
    cfg_path = tmp_path / "backup_config.json"
    auto_dir = tmp_path / "Autosaves"
    cloud_dir = tmp_path / "FakeDropbox"
    cloud_dir.mkdir(parents=True, exist_ok=True)

    init_db(db_path)
    track_file = _create_dummy_mp3(lib_root / "House" / "Deep House" / "Odeal_Vibe.mp3", "Odeal", "Vibe")
    upsert_track(
        filepath=track_file,
        title="Vibe",
        artist="Odeal",
        genre="House",
        subgenre="Deep House",
        bpm=122.5,
        musical_key="5A",
        source_type="local",
        db_path=db_path,
    )
    upsert_track(
        filepath="streaming://tidal/99887766",
        title="Bluey Vitton",
        artist="Odeal",
        genre="Afrobeats",
        subgenre="Alté",
        bpm=118.0,
        musical_key="12A",
        source_type="streaming",
        cloud_id="99887766",
        db_path=db_path,
    )

    custom_crate = subcrates / "Sunset Warmup 5A.crate"
    write_crate_file(custom_crate, [str(track_file).lstrip("/"), "streaming://tidal/99887766"])
    log_crate_export("Sunset Warmup 5A", custom_crate, "Sunset vibe", 2, db_path=db_path)

    taxonomy = {"House": ["Deep House", "Afro House"], "Afrobeats": ["Alté"]}

    # 1. Explicit manual export
    out_file = tmp_path / "manual_test.cfbackup"
    export_res = export_backup_file(
        target_path=out_file,
        taxonomy=taxonomy,
        db_path=db_path,
        library_root=lib_root,
        subcrates_dir=subcrates,
        config_path=cfg_path,
    )
    assert export_res["ok"] is True
    assert out_file.is_file()
    snap = json.loads(out_file.read_text(encoding="utf-8"))
    assert snap["summary"]["track_count"] == 2
    assert snap["summary"]["custom_crate_count"] == 1
    assert "Afrobeats" in snap["taxonomy"]

    # 2. Toggle Auto-Save OFF -> must skip cleanly without writing
    save_backup_config(
        {
            "auto_save_enabled": False,
            "auto_save_dir": str(auto_dir),
            "cloud_mirror_dir": str(cloud_dir),
            "max_rolling_snapshots": 2,
        },
        config_path=cfg_path,
    )
    skipped = run_auto_save(
        reason="test_disabled",
        force_snapshot=True,
        taxonomy=taxonomy,
        db_path=db_path,
        library_root=lib_root,
        subcrates_dir=subcrates,
        config_path=cfg_path,
    )
    assert skipped["skipped"] is True
    assert not (auto_dir / "latest_autosave.cfbackup").exists()

    # 3. Toggle Auto-Save ON -> writes latest, rotating snapshot, and cloud mirror
    save_backup_config({"auto_save_enabled": True}, config_path=cfg_path)
    saved = run_auto_save(
        reason="test_enabled",
        force_snapshot=True,
        taxonomy=taxonomy,
        db_path=db_path,
        library_root=lib_root,
        subcrates_dir=subcrates,
        config_path=cfg_path,
    )
    assert saved["skipped"] is False
    assert (auto_dir / "latest_autosave.cfbackup").is_file()
    assert (cloud_dir / "CrateForge Backups" / "latest_crateforge_backup.cfbackup").is_file()
    assert load_backup_config(cfg_path)["auto_save_enabled"] is True


def test_smart_relink_restore_and_pending_recovery(tmp_path: Path) -> None:
    # Build source snapshot on "Old Mac"
    old_db = tmp_path / "old_mac.db"
    old_lib = tmp_path / "OldMac" / "DJ Library"
    old_sub = tmp_path / "OldMac" / "Subcrates"
    old_cfg = tmp_path / "old_cfg.json"
    init_db(old_db)

    song_a = _create_dummy_mp3(
        old_lib / "R&B" / "Japanese R&B" / "Akemi_MyBest.mp3",
        "AK Akemi Kakihara",
        "@My Best",
        payload=b"\xff\xfb\x90\x00" + b"A" * 3000,
    )
    song_b = _create_dummy_mp3(
        old_lib / "Dancehall" / "General" / "Drake_Controlla.mp3",
        "Drake",
        "Controlla",
        payload=b"\xff\xfb\x90\x00" + b"B" * 3500,
    )
    upsert_track(song_a, "@My Best", "AK Akemi Kakihara", "R&B", "Japanese R&B", 103.1, "1A", "local", db_path=old_db)
    upsert_track(song_b, "Controlla", "Drake", "Dancehall", "General", 92.0, "6A", "local", db_path=old_db)
    upsert_track(
        "streaming://tidal/445566",
        "Show Me",
        "Sampha",
        "Alternative",
        "Indie Electronic",
        114.0,
        "4A",
        "streaming",
        "445566",
        db_path=old_db,
    )

    backup_file = tmp_path / "migration.cfbackup"
    export_backup_file(
        backup_file,
        taxonomy={"R&B": ["Japanese R&B"], "Dancehall": ["General"], "Alternative": ["Indie Electronic"]},
        db_path=old_db,
        library_root=old_lib,
        subcrates_dir=old_sub,
        config_path=old_cfg,
    )

    # Simulate "Fresh Mac": old_lib no longer exists, only Song A was copied into MusicFromUSB
    staged_b = tmp_path / "USB_Later" / "Drake_Controlla.mp3"
    staged_b.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(song_b, staged_b)

    new_db = tmp_path / "new_mac.db"
    new_lib = tmp_path / "NewMac" / "DJ Library"
    new_sub = tmp_path / "NewMac" / "Subcrates"
    new_cfg = tmp_path / "new_cfg.json"
    new_pending = tmp_path / "new_pending.json"
    incoming_music = tmp_path / "NewMac" / "MusicFromUSB"
    incoming_music.mkdir(parents=True, exist_ok=True)
    shutil.copy2(song_a, incoming_music / "Akemi_MyBest.mp3")
    shutil.rmtree(old_lib)

    preview = preview_backup_snapshot(
        snapshot_path=backup_file,
        search_dirs=[incoming_music],
        library_root=new_lib,
    )
    assert preview["matched_local"] == 1
    assert preview["missing_local"] == 1
    assert preview["streaming_count"] == 1

    # Restore! Note sync_serato=False so tests never mutate ~/Library/Application Support/Serato
    res = restore_backup_snapshot(
        snapshot_path=backup_file,
        search_dirs=[incoming_music],
        file_mode="copy",
        merge_mode="merge",
        sync_serato=False,
        db_path=new_db,
        library_root=new_lib,
        subcrates_dir=new_sub,
        config_path=new_cfg,
        pending_path=new_pending,
    )
    assert res["ok"] is True
    assert res["restored_local"] == 1
    assert res["restored_streaming"] == 1
    assert res["pending_local"] == 1
    assert "Japanese R&B" in res["taxonomy"]["R&B"]

    restored_tracks = list_all_tracks(new_db)
    assert len(restored_tracks) == 2
    # Local track should now be routed cleanly into new_lib/R&B/Japanese R&B/
    local_restored = [t for t in restored_tracks if t.source_type == "local"][0]
    assert "Japanese R&B" in local_restored.filepath
    assert Path(local_restored.filepath).is_file()
    assert (new_sub / "R&B%%Japanese R&B.crate").is_file()
    assert len(read_crate_file(new_sub / "R&B%%Japanese R&B.crate").tracks) == 1

    # Now user copies Song B onto the new Mac and clicks "Relink Pending Tracks"
    shutil.copy2(staged_b, incoming_music / "Drake_Controlla.mp3")
    relink_res = relink_pending_tracks(
        search_dirs=[incoming_music],
        file_mode="copy",
        sync_serato=False,
        db_path=new_db,
        library_root=new_lib,
        subcrates_dir=new_sub,
        pending_path=new_pending,
    )
    assert relink_res["relinked_count"] == 1
    assert relink_res["remaining_pending"] == 0
    assert load_pending_relinks(new_pending) == []
    assert len(list_all_tracks(new_db)) == 3


def test_detect_cloud_folders_and_consume_pending(tmp_path: Path) -> None:
    fake_home = tmp_path / "Home"
    (fake_home / "Dropbox").mkdir(parents=True)
    (fake_home / "Library" / "CloudStorage" / "GoogleDrive-dj@example.com" / "My Drive").mkdir(parents=True)
    folders = detect_cloud_drive_folders(home_dir=fake_home)
    providers = {f["provider"] for f in folders}
    assert "dropbox" in providers
    assert "google_drive" in providers

    pending_p = tmp_path / "pending.json"
    mp3 = _create_dummy_mp3(tmp_path / "Club_Tool.mp3", "Kerri", "Atmosphere", payload=b"\xff\xfb\x90\x00" + b"Z" * 1024)
    pending_p.write_text(
        json.dumps([{"filename": "Club_Tool.mp3", "artist": "Kerri", "title": "Atmosphere", "genre": "House", "subgenre": "Deep House", "bpm": 124.0}]),
        encoding="utf-8",
    )
    matched = consume_pending_relink_for_file(mp3, pending_path=pending_p)
    assert matched is not None
    assert matched["genre"] == "House"
    assert matched["subgenre"] == "Deep House"
    assert load_pending_relinks(pending_p) == []
