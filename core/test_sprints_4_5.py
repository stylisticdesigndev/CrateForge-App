#!/usr/bin/env python3
"""
CrateForge Headless Verification for Conversational Crate Builder (Sprint 4)
& Streaming Adapter for Tidal/Beatport (Sprint 5).
"""

from __future__ import annotations

from pathlib import Path

from core.crate_synthesizer import (
    parse_natural_language_prompt,
    synthesize_conversational_crate,
)
from core.serato_crate import read_crate_file
from core.streaming_adapter import (
    build_unified_hybrid_crate,
    connect_serato_sqlite,
    sync_streaming_catalog,
)
from db.database import init_db, upsert_track


def _seed_local_house_tracks(test_db: Path) -> None:
    """Initialize an isolated test DB and seed local House tracks."""
    init_db(test_db)
    upsert_track(
        filepath="/Users/test/Music/DJ Library/House/Deep House/Track1.mp3",
        title="Track 1",
        artist="Artist 1",
        genre="House",
        subgenre="Deep House",
        bpm=122.0,
        musical_key="5A",
        source_type="local",
        db_path=test_db,
    )
    upsert_track(
        filepath="/Users/test/Music/DJ Library/House/Afro House/Track2.mp3",
        title="Track 2",
        artist="Artist 2",
        genre="House",
        subgenre="Afro House",
        bpm=124.0,
        musical_key="5A",
        source_type="local",
        db_path=test_db,
    )


def test_conversational_prompt_parser_and_crate_export(tmp_path: Path) -> None:
    """Verify natural language parsing, harmonic sequencing, and Serato .crate export."""
    parsed = parse_natural_language_prompt(
        "Build a 121-126 BPM warm sunset Deep House & Afro House set in 5A"
    )
    assert parsed.bpm_min == 121.0
    assert parsed.bpm_max == 126.0
    assert parsed.target_key == "5A"
    assert parsed.energy_arc == "warmup"

    test_db = tmp_path / "test_sprints_4_5.db"
    _seed_local_house_tracks(test_db)

    subcrates_dir = tmp_path / "_Serato_" / "Subcrates"
    synth = synthesize_conversational_crate(
        prompt="Build a 121-126 BPM warm sunset Deep House & Afro House set in 5A",
        custom_crate_name="Rooftop Sunset 5A",
        max_tracks=5,
        export_to_serato=True,
        subcrates_dir=subcrates_dir,
        db_path=test_db,
    )
    assert len(synth.tracks) >= 2
    assert synth.crate_path is not None
    crate_file = Path(synth.crate_path)
    assert crate_file.exists()
    decoded = read_crate_file(crate_file)
    assert len(decoded.tracks) == len(synth.tracks)


def test_streaming_adapter_and_hybrid_crate(tmp_path: Path) -> None:
    """Verify Tidal & Beatport streaming catalog ingestion and unified hybrid crate export."""
    test_db = tmp_path / "test_sprints_4_5.db"
    _seed_local_house_tracks(test_db)

    subcrates_dir = tmp_path / "_Serato_" / "Subcrates"
    report = sync_streaming_catalog(subcrates_dir=subcrates_dir, db_path=test_db)
    assert report.ingested_count >= 2
    assert "beatport" in report.providers
    assert "tidal" in report.providers

    hybrid = build_unified_hybrid_crate(
        crate_name="House Hybrid Select",
        genre_filter="House",
        subcrates_dir=subcrates_dir,
        db_path=test_db,
    )
    assert hybrid["local_count"] >= 1
    assert hybrid["streaming_count"] >= 2
    assert hybrid["total_tracks"] == hybrid["local_count"] + hybrid["streaming_count"]

    parsed_hybrid = read_crate_file(Path(hybrid["crate_path"]))
    has_local = any(t.startswith("Users/") for t in parsed_hybrid.tracks)
    has_streaming = any("streaming://" in t or t.startswith(("tidal://", "beatport://")) for t in parsed_hybrid.tracks)
    assert has_local and has_streaming


def test_connect_serato_sqlite_enforces_foreign_key_cascade(tmp_path: Path) -> None:
    """Verify Serato SQLite helper enables foreign_keys=ON so deletes cascade instead of orphaning rows."""
    db_file = tmp_path / "master.sqlite"
    conn = connect_serato_sqlite(db_file)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    with conn:
        conn.executescript(
            """
            CREATE TABLE container (id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES container(id) ON DELETE CASCADE);
            CREATE TABLE location_container (id INTEGER PRIMARY KEY, container_id INTEGER REFERENCES container(id) ON DELETE CASCADE, external_container_id INTEGER);
            CREATE TABLE container_asset (id INTEGER PRIMARY KEY, location_container_id INTEGER REFERENCES location_container(id) ON DELETE CASCADE);
            INSERT INTO container (id, parent_id) VALUES (8, NULL), (10, 8);
            INSERT INTO location_container (id, container_id, external_container_id) VALUES (54919, 10, 0);
            INSERT INTO container_asset (id, location_container_id) VALUES (5003770, 54919);
            DELETE FROM location_container WHERE external_container_id = 0;
            """
        )
    assert conn.execute("SELECT COUNT(*) FROM container_asset").fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()
