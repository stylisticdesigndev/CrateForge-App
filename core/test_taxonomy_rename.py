#!/usr/bin/env python3
"""Tests for authoritative genre/subgenre rename across DB, crates, and Serato SQLites."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from core.serato_crate import read_crate_file, write_crate_file
from core.serato_sync import rename_serato_taxonomy
from db.database import init_db, list_taxonomy_renames, upsert_track, log_crate_export
from engine.bridge import rename_taxonomy_item


def _create_flat_serato_sqlite(path: Path, root_id: int, parent_name: str, sub_names: list[str], genres: list[str]) -> None:
    conn = sqlite3.connect(str(path))
    with conn:
        conn.executescript(
            """
            CREATE TABLE serato (database_name TEXT, time_created INTEGER, time_last_connected INTEGER, last_master_uuid TEXT, revision INTEGER);
            CREATE TABLE space (id INTEGER PRIMARY KEY, name TEXT, revision INTEGER);
            CREATE TABLE container (id INTEGER PRIMARY KEY, revision INTEGER, parent_id INTEGER, name TEXT, type INTEGER, list_order INTEGER, space_id INTEGER, time_added INTEGER, expanded INTEGER, portable_id TEXT, color INTEGER);
            CREATE TABLE asset (id INTEGER PRIMARY KEY, name TEXT, artist TEXT, genre TEXT);
            CREATE TABLE container_asset (id INTEGER PRIMARY KEY AUTOINCREMENT, revision INTEGER, container_id INTEGER, space_asset_id INTEGER, list_order INTEGER, time_added INTEGER);
            """
        )
        conn.execute("INSERT INTO serato VALUES ('db', 1, 1, 'uuid', 10)")
        conn.execute("INSERT INTO space VALUES (1, 'Serato Library', 10)")
        conn.execute("INSERT INTO container VALUES (?, 10, 0, 'Serato Library root', 0, 1, 1, 1, 1, '', NULL)", (root_id,))
        conn.execute("INSERT INTO container VALUES (20, 10, ?, ?, 1, 1, 1, 1, 1, '', NULL)", (root_id, parent_name))
        cid = 30
        for idx, sub_name in enumerate(sub_names, start=1):
            conn.execute(
                "INSERT INTO container VALUES (?, 10, 20, ?, 1, ?, 1, 1, 1, '', NULL)",
                (cid, sub_name, idx),
            )
            conn.execute(
                "INSERT INTO asset VALUES (?, ?, 'Artist', ?)",
                (100 + idx, f"Track {idx}", genres[idx - 1]),
            )
            conn.execute(
                "INSERT INTO container_asset (revision, container_id, space_asset_id, list_order, time_added) VALUES (10, ?, ?, 1, 1)",
                (cid, 1000 + idx),
            )
            cid += 1
    conn.close()


def _create_master_sqlite(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    with conn:
        conn.executescript(
            """
            CREATE TABLE location (id INTEGER PRIMARY KEY, revision INTEGER);
            CREATE TABLE container (id INTEGER PRIMARY KEY, parent_id INTEGER, name TEXT, type INTEGER, list_order INTEGER, space_id INTEGER, time_added INTEGER, expanded INTEGER, portable_id TEXT, color INTEGER);
            CREATE TABLE location_container (id INTEGER PRIMARY KEY AUTOINCREMENT, container_id INTEGER, location_id INTEGER, external_container_id INTEGER);
            CREATE TABLE container_asset (id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id INTEGER, location_container_id INTEGER, space_asset_id INTEGER, external_container_asset_id INTEGER, list_order INTEGER, time_added INTEGER);
            CREATE TABLE asset (id INTEGER PRIMARY KEY, name TEXT, artist TEXT, genre TEXT);
            CREATE TABLE updated_container (container_id INTEGER PRIMARY KEY);
            """
        )
        conn.execute("INSERT INTO location VALUES (3, 5)")
        conn.execute("INSERT INTO location VALUES (5, 5)")
        # Parent R&B container (id=500 under parent_id=8)
        conn.execute("INSERT INTO container VALUES (500, 8, 'R&B', 1, 1, 8, 1, 1, '', NULL)")
        # Existing duplicate subgenres: old "90s R&B" (501) and already-created "90's R&B" (502)
        conn.execute("INSERT INTO container VALUES (501, 500, '90s R&B', 1, 1, 8, 1, 1, '', NULL)")
        conn.execute("INSERT INTO container VALUES (502, 500, \"90's R&B\", 1, 2, 8, 1, 1, '', NULL)")

        conn.execute("INSERT INTO asset VALUES (9001, 'Goodbye Love', 'Guy', 'R&B / 90s R&B')")
        conn.execute("INSERT INTO asset VALUES (9002, '4 Page Letter', 'Aaliyah', 'R&B / 90s R&B')")

        conn.execute("INSERT INTO location_container VALUES (1, 501, 5, 30)")
        conn.execute("INSERT INTO location_container VALUES (2, 502, 5, 31)")
        conn.execute("INSERT INTO container_asset VALUES (1, 9001, 1, 101, 201, 1, 1)")
        conn.execute("INSERT INTO container_asset VALUES (2, 9002, 2, 102, 202, 1, 1)")
    conn.close()


def test_rename_subgenre_merges_and_updates_streaming_sqlites_and_crates(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    lib_root = tmp_path / "DJ Library"
    subcrates_dir = tmp_path / "Subcrates"
    serato_lib_dir = tmp_path / "SeratoLibrary"
    serato_lib_dir.mkdir(parents=True)

    init_db(db_path)
    upsert_track(
        filepath="streaming://tidal/35690569",
        title="Goodbye Love",
        artist="Guy",
        bpm=104.0,
        musical_key="Am",
        genre="R&B",
        subgenre="90s R&B",
        source_type="streaming",
        cloud_id="tidal:35690569",
        db_path=db_path,
    )
    upsert_track(
        filepath="streaming://tidal/388573984",
        title="4 Page Letter",
        artist="Aaliyah",
        bpm=119.0,
        musical_key="Am",
        genre="R&B",
        subgenre="90's R&B",
        source_type="streaming",
        cloud_id="tidal:388573984",
        db_path=db_path,
    )
    old_crate_path = subcrates_dir / "R&B%%90s R&B.crate"
    new_crate_path = subcrates_dir / "R&B%%90's R&B.crate"
    write_crate_file(old_crate_path, ["streaming://tidal/35690569"])
    write_crate_file(new_crate_path, ["streaming://tidal/388573984"])

    log_crate_export(
        crate_name="R&B / 90s R&B",
        crate_path=old_crate_path,
        query_prompt="Streaming Sub-Genre Crate: R&B / 90s R&B",
        track_count=1,
        db_path=db_path,
    )

    _create_flat_serato_sqlite(
        serato_lib_dir / "tidal.sqlite",
        root_id=98,
        parent_name="R&B",
        sub_names=["90s R&B"],
        genres=["R&B / 90s R&B"],
    )
    _create_master_sqlite(serato_lib_dir / "master.sqlite")

    metadata_dir = tmp_path / "Metadata"
    tidal_meta = metadata_dir / "Tidal"
    tidal_meta.mkdir(parents=True)
    xml_file = tidal_meta / "35690569.xml"
    xml_file.write_text("<SSLMetadata>\n    <Genre>R&B / 90s R&B</Genre>\n    <BPM>104.0</BPM>\n</SSLMetadata>\n")

    res = rename_taxonomy_item(
        item_type="subgenre",
        old_name="90s R&B",
        new_name="90's R&B",
        parent_genre="R&B",
        db_path=db_path,
        library_root=lib_root,
        subcrates_dir=subcrates_dir,
        serato_library_dir=serato_lib_dir,
        serato_metadata_dir=metadata_dir,
    )
    assert res["ok"] is True
    assert res["affected_tracks"] == 1

    # Metadata XML updated while preserving other tags
    xml_txt = xml_file.read_text()
    assert "<Genre>R&B / 90's R&B</Genre>" in xml_txt
    assert "<BPM>104.0</BPM>" in xml_txt

    # taxonomy_renames persisted for frontend localStorage reconciliation
    renames = list_taxonomy_renames(db_path=db_path)
    assert len(renames) == 1
    assert renames[0]["old_name"] == "90s R&B"
    assert renames[0]["new_name"] == "90's R&B"

    # Old .crate removed, new .crate contains both tracks
    assert not old_crate_path.exists()
    assert new_crate_path.is_file()
    assert set(read_crate_file(new_crate_path).tracks) == {
        "streaming://tidal/35690569",
        "streaming://tidal/388573984",
    }

    # crate_exports updated
    with sqlite3.connect(str(db_path)) as conn:
        exp = conn.execute("SELECT crate_name, crate_path FROM crate_exports").fetchone()
        assert exp == ("R&B / 90's R&B", str(new_crate_path))
        subs = [r[0] for r in conn.execute("SELECT DISTINCT subgenre FROM tracks WHERE genre='R&B'").fetchall()]
        assert subs == ["90's R&B"]

    # tidal.sqlite renamed container and asset.genre
    tconn = sqlite3.connect(str(serato_lib_dir / "tidal.sqlite"))
    assert [r[0] for r in tconn.execute("SELECT name FROM container WHERE parent_id=20").fetchall()] == ["90's R&B"]
    assert [r[0] for r in tconn.execute("SELECT genre FROM asset").fetchall()] == ["R&B / 90's R&B"]
    assert tconn.execute("SELECT revision FROM serato").fetchone()[0] == 11
    tconn.close()

    # master.sqlite merged old 501 into 502 cleanly without duplicates & updated asset.genre
    mconn = sqlite3.connect(str(serato_lib_dir / "master.sqlite"))
    assert [r[0] for r in mconn.execute("SELECT name FROM container WHERE parent_id=500").fetchall()] == ["90's R&B"]
    assert [r[0] for r in mconn.execute("SELECT genre FROM asset ORDER BY id").fetchall()] == [
        "R&B / 90's R&B",
        "R&B / 90's R&B",
    ]
    ca_rows = mconn.execute(
        "SELECT ca.asset_id FROM container_asset ca JOIN location_container lc ON lc.id = ca.location_container_id WHERE lc.container_id = 502 ORDER BY ca.asset_id"
    ).fetchall()
    assert [r[0] for r in ca_rows] == [9001, 9002]
    mconn.close()


def test_rename_genre_updates_crates_exports_and_serato_sqlites(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    lib_root = tmp_path / "DJ Library"
    subcrates_dir = tmp_path / "Subcrates"
    serato_lib_dir = tmp_path / "SeratoLibrary"
    serato_lib_dir.mkdir(parents=True)

    init_db(db_path)
    upsert_track(
        filepath="streaming://tidal/123",
        title="Song",
        artist="Artist",
        bpm=100.0,
        musical_key="8A",
        genre="R&B",
        subgenre="90s R&B",
        source_type="streaming",
        cloud_id="tidal:123",
        db_path=db_path,
    )
    parent_c = subcrates_dir / "R&B.crate"
    sub_c = subcrates_dir / "R&B%%90s R&B.crate"
    write_crate_file(parent_c, ["streaming://tidal/123"])
    write_crate_file(sub_c, ["streaming://tidal/123"])
    log_crate_export("R&B", parent_c, "Streaming Genre Crate: R&B", 1, db_path=db_path)
    log_crate_export("R&B / 90s R&B", sub_c, "Streaming Sub-Genre Crate: R&B / 90s R&B", 1, db_path=db_path)

    _create_flat_serato_sqlite(
        serato_lib_dir / "root.sqlite",
        root_id=1,
        parent_name="R&B",
        sub_names=["90s R&B"],
        genres=["R&B / 90s R&B"],
    )

    res = rename_serato_taxonomy(
        item_type="genre",
        old_name="R&B",
        new_name="R&B & Soul",
        library_root=lib_root,
        subcrates_dir=subcrates_dir,
        serato_library_dir=serato_lib_dir,
    )
    assert res["ok"] is True
    assert (subcrates_dir / "R&B & Soul.crate").is_file()
    assert (subcrates_dir / "R&B & Soul%%90s R&B.crate").is_file()
    assert not parent_c.exists()
    assert not sub_c.exists()

    rconn = sqlite3.connect(str(serato_lib_dir / "root.sqlite"))
    assert rconn.execute("SELECT name FROM container WHERE id=20").fetchone()[0] == "R&B & Soul"
    assert rconn.execute("SELECT genre FROM asset WHERE id=101").fetchone()[0] == "R&B & Soul / 90s R&B"
    rconn.close()


def test_canonical_taxonomy_normalization_csv_and_migration(tmp_path: Path) -> None:
    """Verify the 20-genre closed taxonomy, legacy tag normalization, Serato formatting, and CSV/DB migration."""
    from core.taxonomy import (
        CANONICAL_GENRE_TAXONOMY,
        CANONICAL_PRIMARY_GENRES,
        DEFAULT_GENRE_TAXONOMY,
        export_serato_csv,
        format_serato_genre,
        import_serato_csv,
        migrate_legacy_database_and_crates,
        normalize_genre_and_subgenre,
        normalize_taxonomy_dict,
    )

    assert DEFAULT_GENRE_TAXONOMY == {}
    assert len(CANONICAL_PRIMARY_GENRES) == 20
    assert list(CANONICAL_GENRE_TAXONOMY.keys()) == CANONICAL_PRIMARY_GENRES

    # Preserved existing subgenres + newly added Section 2 subgenres
    assert "Liquid" in CANONICAL_GENRE_TAXONOMY["Electronic"]
    assert "UK Garage & 2-Step" in CANONICAL_GENRE_TAXONOMY["Electronic"]
    assert "Party / Club Rap" in CANONICAL_GENRE_TAXONOMY["Hip-Hop"]
    assert "Boom Bap, Jazz Rap & Lyricism" in CANONICAL_GENRE_TAXONOMY["Hip-Hop"]
    assert "Afro House" in CANONICAL_GENRE_TAXONOMY["Afro"]
    assert "Amapiano & Log Drum Grooves" in CANONICAL_GENRE_TAXONOMY["Afro"]

    # Legacy duplicate removal & normalization rules
    assert normalize_genre_and_subgenre("EDM") == ("Electronic", "EDM & Festival Mainstage")
    assert normalize_genre_and_subgenre("Alternative") == ("Rock", "Alternative & Alternative Rock")
    assert normalize_genre_and_subgenre("Alternative/Punk") == ("Rock", "Punk & Post-Punk")
    assert normalize_genre_and_subgenre("Amapiano") == ("Afro", "Amapiano & Log Drum Grooves")
    assert normalize_genre_and_subgenre("Afro - Amapiano & Log Drum Grooves") == ("Afro", "Amapiano & Log Drum Grooves")
    assert normalize_genre_and_subgenre("Country / Folk - Singer-Songwriter") == ("Country / Folk", "Singer-Songwriter")

    # Serato export hyphen formatting
    assert format_serato_genre("Afro", "Amapiano & Log Drum Grooves") == "Afro - Amapiano & Log Drum Grooves"
    assert format_serato_genre("Electronic", "UK Garage & 2-Step") == "Electronic - UK Garage & 2-Step"

    # Legacy taxonomy dict merge removes standalone duplicates and retains canonical 20
    merged = normalize_taxonomy_dict(
        {
            "EDM": ["General"],
            "Indie": ["New Wave", "Indie Soul"],
            "Afrobeats / Amapiano": ["Amapiano"],
            "Funk / Soul / R&B": ["Soul"],
            "R&B": ["90s R&B"],
        }
    )
    assert list(merged.keys()) == CANONICAL_PRIMARY_GENRES
    assert "EDM" not in merged
    assert "Indie" not in merged
    assert "New Wave" in merged["Rock"]
    assert "Indie Soul" in merged["Rock"]
    assert "Soul" in merged["Funk / Soul"]

    # Isolated DB migration + CSV round-trip
    db_path = tmp_path / "test_migration.db"
    subcrates_dir = tmp_path / "Subcrates"
    cfg_path = tmp_path / "backup_config.json"
    init_db(db_path)

    upsert_track("streaming://tidal/1", "Turn On The Lights", "Future", "EDM", "General", 130.0, "5A", "streaming", "tidal:1", db_path=db_path)
    upsert_track("streaming://tidal/2", "Better Love", "Luther Vandross", "Funk / Soul / R&B", "Soul", 118.0, "6A", "streaming", "tidal:2", db_path=db_path)
    upsert_track("streaming://tidal/3", "Romantic Lover", "Eyedress", "Indie", "New Wave", 120.0, "8A", "streaming", "tidal:3", db_path=db_path)
    upsert_track("streaming://tidal/4", "Back In The Day", "Erykah Badu", "R&B / Soul", "Neo-Soul", 88.0, "4A", "streaming", "tidal:4", db_path=db_path)

    write_crate_file(subcrates_dir / "EDM.crate", ["streaming://tidal/1"])
    write_crate_file(subcrates_dir / "EDM%%General.crate", ["streaming://tidal/1"])
    write_crate_file(subcrates_dir / "Indie.crate", ["streaming://tidal/3"])
    write_crate_file(subcrates_dir / "Indie%%New Wave.crate", ["streaming://tidal/3"])

    mig = migrate_legacy_database_and_crates(
        db_path=db_path,
        subcrates_dir=subcrates_dir,
        library_root=tmp_path / "DJ Library",
        config_path=cfg_path,
        sync_serato=False,
    )
    assert mig["migrated_tracks"] == 4
    assert not (subcrates_dir / "EDM.crate").exists()
    assert not (subcrates_dir / "Indie.crate").exists()
    assert (subcrates_dir / "Electronic%%EDM & Festival Mainstage.crate").is_file()
    assert (subcrates_dir / "Rock%%New Wave.crate").is_file()

    with sqlite3.connect(str(db_path)) as conn:
        rows = sorted(conn.execute("SELECT title, genre, subgenre FROM tracks").fetchall())
    assert rows == [
        ("Back In The Day", "R&B", "Neo-Soul"),
        ("Better Love", "Funk / Soul", "Soul"),
        ("Romantic Lover", "Rock", "New Wave"),
        ("Turn On The Lights", "Electronic", "EDM & Festival Mainstage"),
    ]

    # Export Serato CSV formats Genre as `[Primary Genre] - [Subgenre]`
    csv_out = export_serato_csv(db_path=db_path)
    assert "Electronic - EDM & Festival Mainstage" in csv_out
    assert "Funk / Soul - Soul" in csv_out

    # Import CSV normalizes legacy tags onto canonical 20 genres
    sample_csv = (
        "Title,Artist,Genre,BPM,Key,Filepath,Source\n"
        "Imported Song,DJ Test,Alternative/Punk,132,7A,streaming://tidal/999,streaming\n"
    )
    imp = import_serato_csv(sample_csv, db_path=db_path, sync_serato=False)
    assert imp["imported_count"] == 1
    assert imp["tracks"][0]["genre"] == "Rock"
    assert imp["tracks"][0]["subgenre"] == "Punk & Post-Punk"


def test_portable_db_dir_and_blank_slate_fresh_install(tmp_path: Path, monkeypatch) -> None:
    """Verify portable DB resolution, fresh-install blank-slate taxonomy, and no auto-seed migration."""
    import json
    import db.database as database_mod
    from core.backup_manager import load_backup_config
    from core.taxonomy import (
        clean_active_taxonomy,
        migrate_legacy_database_and_crates,
        normalize_genre_and_subgenre,
    )

    # 1. CRATEFORGE_DATA_DIR override takes precedence
    custom_data_dir = tmp_path / "custom_data"
    monkeypatch.setenv("CRATEFORGE_DATA_DIR", str(custom_data_dir))
    assert database_mod.resolve_data_db_dir() == custom_data_dir.resolve()

    # 2. Standard workspace path (no .app/Contents/Resources) uses CODE_DB_DIR
    monkeypatch.delenv("CRATEFORGE_DATA_DIR", raising=False)
    ws_code_dir = tmp_path / "workspace" / "db"
    monkeypatch.setattr(database_mod, "CODE_DB_DIR", ws_code_dir)
    assert database_mod.resolve_data_db_dir() == ws_code_dir

    # 3. Bundled .app/Contents/Resources uses ~/Documents/DJ Music App/db when local DB exists
    fake_home = tmp_path / "home"
    local_db_dir = fake_home / "Documents" / "DJ Music App" / "db"
    local_db_dir.mkdir(parents=True)
    (local_db_dir / "library.db").write_bytes(b"")
    app_code_dir = tmp_path / "CrateForge.app" / "Contents" / "Resources" / "runtime" / "db"
    monkeypatch.setattr(database_mod, "CODE_DB_DIR", app_code_dir)
    monkeypatch.setattr(database_mod.Path, "home", classmethod(lambda cls: fake_home))
    assert database_mod.resolve_data_db_dir() == local_db_dir.resolve()

    # 4. Bundled .app/Contents/Resources on fresh Mac uses ~/Library/Application Support/CrateForge/db
    fresh_home = tmp_path / "fresh_home"
    monkeypatch.setattr(database_mod.Path, "home", classmethod(lambda cls: fresh_home))
    expected_app_support = fresh_home / "Library" / "Application Support" / "CrateForge" / "db"
    resolved_fresh = database_mod.resolve_data_db_dir()
    assert resolved_fresh == expected_app_support
    assert expected_app_support.is_dir()

    # 5. Missing backup_config.json defaults to blank-slate taxonomy & migrated=True
    missing_cfg = tmp_path / "nonexistent_backup_config.json"
    cfg = load_backup_config(config_path=missing_cfg)
    assert cfg["taxonomy"] == {}
    assert cfg["legacy_taxonomy_migrated"] is True
    assert clean_active_taxonomy(None) == {}
    assert clean_active_taxonomy({}) == {}

    # 6. normalize_genre_and_subgenre still resolves via CANONICAL_GENRE_TAXONOMY when active taxonomy is empty
    assert normalize_genre_and_subgenre("House", "Deep House", taxonomy={}) == ("House", "Deep House")

    # 7. migrate_legacy_database_and_crates does not inject 20 genres into an empty taxonomy
    empty_db = tmp_path / "empty_library.db"
    init_db(empty_db)
    empty_cfg = tmp_path / "empty_backup_config.json"
    empty_cfg.write_text(json.dumps({"taxonomy": {}, "legacy_taxonomy_migrated": False}), encoding="utf-8")
    migrate_legacy_database_and_crates(
        db_path=empty_db,
        subcrates_dir=tmp_path / "NoSubcrates",
        library_root=tmp_path / "NoLibrary",
        config_path=empty_cfg,
        sync_serato=False,
    )
    saved_after = json.loads(empty_cfg.read_text(encoding="utf-8"))
    assert saved_after["taxonomy"] == {}
    assert saved_after["legacy_taxonomy_migrated"] is True
