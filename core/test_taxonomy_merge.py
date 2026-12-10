#!/usr/bin/env python3
"""Tests for bulk Genre/Subgenre merge, cross-tier support, alias resolution, and Undo."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from mutagen.id3 import GEOB, ID3, TBPM, TCON, TIT2, TKEY, TPE1

from core.genre_suggester import suggest_genres_for_track
from core.serato_crate import read_crate_file, write_crate_file
from core.taxonomy import CANONICAL_GENRE_TAXONOMY, import_serato_csv
from db.database import (
    init_db,
    list_genre_aliases,
    resolve_genre_alias,
    upsert_track,
)
from engine.bridge import (
    merge_taxonomy_items,
    preview_merge_taxonomy,
    undo_taxonomy_merge,
)


def _create_dummy_mp3(
    filepath: Path,
    title: str,
    artist: str,
    bpm: str,
    musical_key: str,
    genre: str,
) -> Path:
    filepath.parent.mkdir(parents=True, exist_ok=True)
    mpeg_frame = b"\xff\xfb\x90\x64" + (b"\x00" * 413)
    filepath.write_bytes(mpeg_frame * 80)

    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TBPM(encoding=3, text=[bpm]))
    tags.add(TKEY(encoding=3, text=[musical_key]))
    tags.add(TCON(encoding=3, text=[genre]))
    tags.add(
        GEOB(
            encoding=0,
            mime="application/octet-stream",
            desc="Serato Markers2",
            data=b"\x01\x01CuePointDataPreserved\x00",
        )
    )
    tags.add(
        GEOB(
            encoding=0,
            mime="application/octet-stream",
            desc="Serato BeatGrid",
            data=b"\x01\x00BeatGridDataPreserved\x00",
        )
    )
    tags.save(str(filepath), v2_version=4)
    return filepath


def _create_flat_serato_sqlite(
    path: Path,
    root_id: int,
    parent_name: str,
    sub_names: list[str],
    genres: list[str],
) -> None:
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
        conn.execute(
            "INSERT INTO container VALUES (?, 10, 0, 'Serato Library root', 0, 1, 1, 1, 1, '', NULL)",
            (root_id,),
        )
        conn.execute(
            "INSERT INTO container VALUES (20, 10, ?, ?, 1, 1, 1, 1, 1, '', NULL)",
            (root_id, parent_name),
        )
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
        conn.execute("INSERT INTO container VALUES (500, 8, 'R&B', 1, 1, 8, 1, 1, '', NULL)")
        conn.execute("INSERT INTO container VALUES (501, 500, 'Nu-Soul', 1, 1, 8, 1, 1, '', NULL)")
        conn.execute("INSERT INTO container VALUES (502, 500, 'Neo-Soul', 1, 2, 8, 1, 1, '', NULL)")
        conn.execute("INSERT INTO container VALUES (503, 500, 'Neo-Soul & Modern Moods', 1, 3, 8, 1, 1, '', NULL)")

        conn.execute("INSERT INTO asset VALUES (9001, 'Track One', 'Odeal', 'R&B / Nu-Soul')")
        conn.execute("INSERT INTO asset VALUES (9002, 'Track Two', 'Erykah Badu', 'R&B / Neo-Soul')")
        conn.execute("INSERT INTO asset VALUES (9003, 'Track Three', 'Cleo Sol', 'R&B / Neo-Soul & Modern Moods')")

        conn.execute("INSERT INTO location_container VALUES (1, 501, 5, 30)")
        conn.execute("INSERT INTO location_container VALUES (2, 502, 5, 31)")
        conn.execute("INSERT INTO location_container VALUES (3, 503, 5, 32)")
        conn.execute("INSERT INTO container_asset VALUES (1, 9001, 1, 101, 201, 1, 1)")
        conn.execute("INSERT INTO container_asset VALUES (2, 9002, 2, 102, 202, 1, 1)")
        conn.execute("INSERT INTO container_asset VALUES (3, 9003, 3, 103, 203, 1, 1)")
    conn.close()


def test_subgenre_bulk_merge_updates_db_embeddings_crates_sqlites_and_aliases(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    cfg_path = tmp_path / "backup_config.json"
    lib_root = tmp_path / "DJ Library"
    subcrates_dir = tmp_path / "Subcrates"
    serato_lib_dir = tmp_path / "SeratoLibrary"
    metadata_dir = tmp_path / "Metadata"
    serato_lib_dir.mkdir(parents=True)
    tidal_meta = metadata_dir / "Tidal"
    tidal_meta.mkdir(parents=True)

    init_db(db_path)
    upsert_track("streaming://tidal/101", "Trying Things", "Odeal", "R&B", "Nu-Soul", 92.0, "5A", "streaming", "tidal:101", db_path=db_path)
    upsert_track("streaming://tidal/102", "Back In The Day", "Erykah Badu", "R&B", "Neo-Soul", 88.0, "4A", "streaming", "tidal:102", db_path=db_path)
    upsert_track("streaming://tidal/103", "Rose Tint", "Cleo Sol", "R&B", "Neo-Soul & Modern Moods", 84.0, "6A", "streaming", "tidal:103", db_path=db_path)

    write_crate_file(subcrates_dir / "R&B.crate", ["streaming://tidal/101", "streaming://tidal/102", "streaming://tidal/103"])
    write_crate_file(subcrates_dir / "R&B%%Nu-Soul.crate", ["streaming://tidal/101"])
    write_crate_file(subcrates_dir / "R&B%%Neo-Soul.crate", ["streaming://tidal/102"])
    write_crate_file(subcrates_dir / "R&B%%Neo-Soul & Modern Moods.crate", ["streaming://tidal/103"])

    _create_flat_serato_sqlite(
        serato_lib_dir / "tidal.sqlite",
        root_id=98,
        parent_name="R&B",
        sub_names=["Nu-Soul", "Neo-Soul", "Neo-Soul & Modern Moods"],
        genres=["R&B / Nu-Soul", "R&B / Neo-Soul", "R&B / Neo-Soul & Modern Moods"],
    )
    _create_master_sqlite(serato_lib_dir / "master.sqlite")

    xml_file = tidal_meta / "101.xml"
    xml_file.write_text("<SSLMetadata>\n    <Genre>R&B / Nu-Soul</Genre>\n    <BPM>92.0</BPM>\n</SSLMetadata>\n")

    tax = {k: list(v) for k, v in CANONICAL_GENRE_TAXONOMY.items()}
    res = merge_taxonomy_items(
        merge_mode="subgenre",
        sources=[
            {"genre": "R&B", "subgenre": "Nu-Soul"},
            {"genre": "R&B", "subgenre": "Neo-Soul"},
            {"genre": "R&B", "subgenre": "Neo-Soul & Modern Moods"},
        ],
        target_genre="R&B",
        target_subgenre="Neo-Soul & Modern Moods",
        preserve_subgenres=False,
        taxonomy=tax,
        sync_serato=True,
        db_path=db_path,
        library_root=lib_root,
        subcrates_dir=subcrates_dir,
        serato_library_dir=serato_lib_dir,
        serato_metadata_dir=metadata_dir,
        config_path=cfg_path,
    )

    assert res["ok"] is True
    assert res["affected_tracks"] == 2
    assert "Nu-Soul" not in res["taxonomy"]["R&B"]
    assert "Neo-Soul" not in res["taxonomy"]["R&B"]
    assert "Neo-Soul & Modern Moods" in res["taxonomy"]["R&B"]

    saved_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "Nu-Soul" not in saved_cfg["taxonomy"]["R&B"]

    with sqlite3.connect(str(db_path)) as conn:
        subgenres = {r[0] for r in conn.execute("SELECT subgenre FROM tracks").fetchall()}
        assert subgenres == {"Neo-Soul & Modern Moods"}
        summaries = [r[0] for r in conn.execute("SELECT textual_summary FROM track_embeddings").fetchall()]
        assert all("Neo-Soul & Modern Moods" in s and "Nu-Soul" not in s for s in summaries)

    assert not (subcrates_dir / "R&B%%Nu-Soul.crate").exists()
    assert not (subcrates_dir / "R&B%%Neo-Soul.crate").exists()
    assert set(read_crate_file(subcrates_dir / "R&B%%Neo-Soul & Modern Moods.crate").tracks) == {
        "streaming://tidal/101",
        "streaming://tidal/102",
        "streaming://tidal/103",
    }

    tconn = sqlite3.connect(str(serato_lib_dir / "tidal.sqlite"))
    assert [r[0] for r in tconn.execute("SELECT name FROM container WHERE parent_id=20").fetchall()] == [
        "Neo-Soul & Modern Moods"
    ]
    assert {r[0] for r in tconn.execute("SELECT genre FROM asset").fetchall()} == {
        "R&B / Neo-Soul & Modern Moods"
    }
    tconn.close()

    mconn = sqlite3.connect(str(serato_lib_dir / "master.sqlite"))
    assert [r[0] for r in mconn.execute("SELECT name FROM container WHERE parent_id=500").fetchall()] == [
        "Neo-Soul & Modern Moods"
    ]
    assert {r[0] for r in mconn.execute("SELECT genre FROM asset").fetchall()} == {
        "R&B / Neo-Soul & Modern Moods"
    }
    mconn.close()

    xml_txt = xml_file.read_text()
    assert "<Genre>R&B / Neo-Soul & Modern Moods</Genre>" in xml_txt
    assert "<BPM>92.0</BPM>" in xml_txt

    aliases = list_genre_aliases(db_path=db_path)
    keys = {a["source_key"] for a in aliases}
    assert "r&b::nu-soul" in keys
    assert "r&b::neo-soul" in keys
    assert resolve_genre_alias("R&B", "Nu-Soul", db_path=db_path) == ("R&B", "Neo-Soul & Modern Moods")


def test_primary_merge_migrates_and_deduplicates_child_subgenres(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    cfg_path = tmp_path / "backup_config.json"
    init_db(db_path)

    upsert_track("streaming://tidal/201", "Broken Groove", "Kaidi", "Alt Dance", "Broken Beat", 122.0, "6A", "streaming", "tidal:201", db_path=db_path)
    upsert_track("streaming://tidal/202", "Deep Cut", "Kerri", "Alt Dance", "deep house", 124.0, "5A", "streaming", "tidal:202", db_path=db_path)
    upsert_track("streaming://tidal/203", "Tech Groove", "Fisher", "House", "Tech House", 126.0, "8A", "streaming", "tidal:203", db_path=db_path)

    tax = {k: list(v) for k, v in CANONICAL_GENRE_TAXONOMY.items()}
    tax["Alt Dance"] = ["deep house", "Broken Beat"]

    res = merge_taxonomy_items(
        merge_mode="genre",
        sources=[{"genre": "Alt Dance"}],
        target_genre="House",
        target_subgenre="",
        preserve_subgenres=True,
        taxonomy=tax,
        sync_serato=False,
        db_path=db_path,
        config_path=cfg_path,
    )

    assert res["ok"] is True
    assert res["affected_tracks"] == 2
    assert "Alt Dance" not in res["taxonomy"]
    assert "Broken Beat" in res["taxonomy"]["House"]
    assert "Broken Beat" in res["migrated_subgenres"]
    assert "deep house" in res["deduplicated_subgenres"]
    # Case-insensitive deduplication preserves single canonical Deep House entry
    house_deep_matches = [s for s in res["taxonomy"]["House"] if s.lower() == "deep house"]
    assert house_deep_matches == ["Deep House"]

    with sqlite3.connect(str(db_path)) as conn:
        rows = sorted(conn.execute("SELECT title, genre, subgenre FROM tracks").fetchall())
    assert rows == [
        ("Broken Groove", "House", "Broken Beat"),
        ("Deep Cut", "House", "Deep House"),
        ("Tech Groove", "House", "Tech House"),
    ]
    assert resolve_genre_alias("Alt Dance", "Broken Beat", db_path=db_path) == ("House", "Broken Beat")


def test_cross_tier_primary_to_subgenre_merge_with_local_geob_preservation(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    cfg_path = tmp_path / "backup_config.json"
    lib_root = tmp_path / "DJ Library"
    subcrates_dir = tmp_path / "Subcrates"
    serato_lib_dir = tmp_path / "SeratoLibrary"
    metadata_dir = tmp_path / "Metadata"
    serato_lib_dir.mkdir(parents=True)
    init_db(db_path)

    local_src = _create_dummy_mp3(
        lib_root / "EDM" / "General" / "Festival_Drop.mp3",
        title="Festival Drop",
        artist="Test DJ",
        bpm="128.0",
        musical_key="8A",
        genre="EDM - General",
    )
    upsert_track(local_src, "Festival Drop", "Test DJ", "EDM", "General", 128.0, "8A", "local", None, db_path=db_path)
    upsert_track("streaming://tidal/301", "Big Room Anthem", "Martin", "EDM", "Big Room", 128.0, "9A", "streaming", "tidal:301", db_path=db_path)

    write_crate_file(subcrates_dir / "EDM.crate", [str(local_src), "streaming://tidal/301"])
    write_crate_file(subcrates_dir / "EDM%%General.crate", [str(local_src)])
    write_crate_file(subcrates_dir / "EDM%%Big Room.crate", ["streaming://tidal/301"])

    tax = {k: list(v) for k, v in CANONICAL_GENRE_TAXONOMY.items()}
    tax["EDM"] = ["General", "Big Room"]

    res = merge_taxonomy_items(
        merge_mode="genre",
        sources=[{"genre": "EDM"}],
        target_genre="Electronic",
        target_subgenre="EDM & Festival Mainstage",
        preserve_subgenres=False,
        taxonomy=tax,
        sync_serato=True,
        db_path=db_path,
        library_root=lib_root,
        subcrates_dir=subcrates_dir,
        serato_library_dir=serato_lib_dir,
        serato_metadata_dir=metadata_dir,
        config_path=cfg_path,
    )

    assert res["ok"] is True
    assert res["affected_tracks"] == 2
    assert "EDM" not in res["taxonomy"]

    expected_dest = (lib_root / "Electronic" / "EDM & Festival Mainstage" / "Festival_Drop.mp3").resolve()
    assert expected_dest.is_file()
    assert not local_src.exists()

    id3 = ID3(str(expected_dest))
    assert str(id3["TCON"].text[0]) == "Electronic - EDM & Festival Mainstage"
    geob_descs = {frame.desc: frame.data for frame in id3.getall("GEOB")}
    assert geob_descs["Serato Markers2"] == b"\x01\x01CuePointDataPreserved\x00"
    assert geob_descs["Serato BeatGrid"] == b"\x01\x00BeatGridDataPreserved\x00"

    assert not (subcrates_dir / "EDM.crate").exists()
    assert not (subcrates_dir / "EDM%%General.crate").exists()
    assert not (subcrates_dir / "EDM%%Big Room.crate").exists()
    sub_crate_tracks = read_crate_file(subcrates_dir / "Electronic%%EDM & Festival Mainstage.crate").tracks
    assert len(sub_crate_tracks) == 2
    assert "streaming://tidal/301" in sub_crate_tracks

    with sqlite3.connect(str(db_path)) as conn:
        rows = sorted(conn.execute("SELECT title, genre, subgenre, filepath FROM tracks").fetchall())
    assert rows[0] == ("Big Room Anthem", "Electronic", "EDM & Festival Mainstage", "streaming://tidal/301")
    assert rows[1] == ("Festival Drop", "Electronic", "EDM & Festival Mainstage", str(expected_dest))

    assert resolve_genre_alias("EDM", "Big Room", db_path=db_path) == ("Electronic", "EDM & Festival Mainstage")


def test_alias_prevents_recreation_on_csv_ai_and_chained_merges(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    cfg_path = tmp_path / "backup_config.json"
    init_db(db_path)

    tax = {k: list(v) for k, v in CANONICAL_GENRE_TAXONOMY.items()}
    tax["EDM"] = ["General"]
    tax["Alt Dance"] = ["Broken Beat"]

    r1 = merge_taxonomy_items(
        merge_mode="subgenre",
        sources=[{"genre": "R&B", "subgenre": "Nu-Soul"}],
        target_genre="R&B",
        target_subgenre="Neo-Soul & Modern Moods",
        preserve_subgenres=False,
        taxonomy=tax,
        sync_serato=False,
        db_path=db_path,
        config_path=cfg_path,
    )
    r2 = merge_taxonomy_items(
        merge_mode="genre",
        sources=[{"genre": "EDM"}],
        target_genre="Electronic",
        target_subgenre="EDM & Festival Mainstage",
        preserve_subgenres=False,
        taxonomy=r1["taxonomy"],
        sync_serato=False,
        db_path=db_path,
        config_path=cfg_path,
    )
    r3 = merge_taxonomy_items(
        merge_mode="genre",
        sources=[{"genre": "Alt Dance"}],
        target_genre="House",
        target_subgenre="",
        preserve_subgenres=True,
        taxonomy=r2["taxonomy"],
        sync_serato=False,
        db_path=db_path,
        config_path=cfg_path,
    )
    active_tax = r3["taxonomy"]

    # CSV import containing merged source strings must resolve cleanly to targets
    sample_csv = (
        "Title,Artist,Genre,BPM,Key,Filepath,Source\n"
        "Mainstage ID,DJ One,EDM,128,8A,streaming://tidal/801,streaming\n"
        "Moody Groove,DJ Two,R&B - Nu-Soul,88,5A,streaming://tidal/802,streaming\n"
        "Broken Rhythm,DJ Three,Alt Dance - Broken Beat,122,6A,streaming://tidal/803,streaming\n"
    )
    imp = import_serato_csv(sample_csv, db_path=db_path, sync_serato=False, taxonomy=active_tax)
    assert imp["imported_count"] == 3
    imported_pairs = {t["title"]: (t["genre"], t["subgenre"]) for t in imp["tracks"]}
    assert imported_pairs == {
        "Mainstage ID": ("Electronic", "EDM & Festival Mainstage"),
        "Moody Groove": ("R&B", "Neo-Soul & Modern Moods"),
        "Broken Rhythm": ("House", "Broken Beat"),
    }

    # Local/AI genre suggester must NOT propose retired "Nu-Soul"
    sug = suggest_genres_for_track(
        artist="Test Artist",
        title="Late Night (Nu-Soul Mix)",
        bpm=88.0,
        taxonomy=active_tax,
        allow_network=False,
        db_path=db_path,
    )
    assert sug["ok"] is True
    proposed_pairs = [(s["genre"], s["subgenre"]) for s in sug["suggestions"]]
    assert ("R&B", "Nu-Soul") not in proposed_pairs
    assert ("R&B", "Neo-Soul & Modern Moods") in proposed_pairs

    # Chained second merge: Neo-Soul & Modern Moods -> Soulful R&B updates earlier Nu-Soul alias transitively
    tax_chain = {k: list(v) for k, v in active_tax.items()}
    tax_chain["R&B"] = list(tax_chain["R&B"]) + ["Soulful R&B"]
    merge_taxonomy_items(
        merge_mode="subgenre",
        sources=[{"genre": "R&B", "subgenre": "Neo-Soul & Modern Moods"}],
        target_genre="R&B",
        target_subgenre="Soulful R&B",
        preserve_subgenres=False,
        taxonomy=tax_chain,
        sync_serato=False,
        db_path=db_path,
        config_path=cfg_path,
    )
    assert resolve_genre_alias("R&B", "Nu-Soul", db_path=db_path) == ("R&B", "Soulful R&B")


def test_preview_accuracy_and_undo_merge_rollback(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    cfg_path = tmp_path / "backup_config.json"
    lib_root = tmp_path / "DJ Library"
    subcrates_dir = tmp_path / "Subcrates"
    serato_lib_dir = tmp_path / "SeratoLibrary"
    serato_lib_dir.mkdir(parents=True)
    init_db(db_path)

    local_fp = _create_dummy_mp3(
        lib_root / "EDM" / "General" / "Festival.mp3",
        title="Festival",
        artist="DJ Preview",
        bpm="128.0",
        musical_key="8A",
        genre="EDM - General",
    )
    upsert_track(local_fp, "Festival", "DJ Preview", "EDM", "General", 128.0, "8A", "local", None, db_path=db_path)
    upsert_track("streaming://tidal/901", "Club Wave", "DJ Two", "EDM", "General", 128.0, "9A", "streaming", "tidal:901", db_path=db_path)
    upsert_track("streaming://tidal/902", "Existing Synth", "DJ Three", "Electronic", "EDM & Festival Mainstage", 128.0, "10A", "streaming", "tidal:902", db_path=db_path)

    write_crate_file(subcrates_dir / "EDM.crate", [str(local_fp), "streaming://tidal/901"])
    write_crate_file(subcrates_dir / "EDM%%General.crate", [str(local_fp), "streaming://tidal/901"])

    tax = {k: list(v) for k, v in CANONICAL_GENRE_TAXONOMY.items()}
    tax["EDM"] = ["General"]

    # Checking both EDM and Electronic with target Electronic strips survivor from effective_sources
    prev = preview_merge_taxonomy(
        merge_mode="genre",
        sources=[{"genre": "EDM"}, {"genre": "Electronic"}],
        target_genre="Electronic",
        target_subgenre="EDM & Festival Mainstage",
        preserve_subgenres=False,
        taxonomy=tax,
        db_path=db_path,
        config_path=cfg_path,
    )
    assert prev["ok"] is True
    assert prev["valid"] is True
    assert prev["source_labels"] == ["EDM"]
    assert prev["affected_tracks"] == 2
    assert prev["local_count"] == 1
    assert prev["streaming_count"] == 1

    merged = merge_taxonomy_items(
        merge_mode="genre",
        sources=[{"genre": "EDM"}, {"genre": "Electronic"}],
        target_genre="Electronic",
        target_subgenre="EDM & Festival Mainstage",
        preserve_subgenres=False,
        taxonomy=tax,
        sync_serato=True,
        db_path=db_path,
        library_root=lib_root,
        subcrates_dir=subcrates_dir,
        serato_library_dir=serato_lib_dir,
        config_path=cfg_path,
    )
    assert merged["ok"] is True
    moved_dest = (lib_root / "Electronic" / "EDM & Festival Mainstage" / "Festival.mp3").resolve()
    assert moved_dest.is_file()
    assert not local_fp.exists()

    undone = undo_taxonomy_merge(
        merge_id=merged["merge_id"],
        sync_serato=True,
        db_path=db_path,
        library_root=lib_root,
        subcrates_dir=subcrates_dir,
        serato_library_dir=serato_lib_dir,
        config_path=cfg_path,
    )
    assert undone["ok"] is True
    assert undone["restored_tracks"] == 2
    assert "EDM" in undone["taxonomy"]
    assert list_genre_aliases(db_path=db_path) == []

    assert local_fp.resolve().is_file()
    assert not moved_dest.exists()
    assert str(ID3(str(local_fp))["TCON"].text[0]) == "EDM - General"

    with sqlite3.connect(str(db_path)) as conn:
        restored_rows = sorted(conn.execute("SELECT title, genre, subgenre FROM tracks").fetchall())
    assert restored_rows == [
        ("Club Wave", "EDM", "General"),
        ("Existing Synth", "Electronic", "EDM & Festival Mainstage"),
        ("Festival", "EDM", "General"),
    ]
