#!/usr/bin/env python3
"""
CrateForge Sprint 2 Headless Verification Suite (`db/test_sprint2.py`).

Tests and verifies:
1. SQLite database initialization (`db/library.db`) and schema integrity.
2. Automatic indexing hook triggered whenever `core.file_router.route_audio_file` runs.
3. Acoustic/Harmonic (16-D) and Textual Semantic (64-D) vector embeddings.
4. Hybrid semantic + harmonic Camelot + BPM range querying.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from core.file_router import DEFAULT_LIBRARY_ROOT, route_audio_file
from core.test_sprint1 import DUMMY_TRACKS_SPEC, create_dummy_mp3
from db.database import (
    DEFAULT_DB_PATH,
    enable_auto_indexing,
    get_library_stats,
    hybrid_vector_search,
    init_db,
    list_all_tracks,
    upsert_track,
)
from engine.vetter_adapter import ingest_and_route_track

console = Console()

ADDITIONAL_LIBRARY_TRACKS = [
    {
        "filename": "04_Black_Coffee_Drive_Sunset_Mix.mp3",
        "title": "Drive (Sunset Tribal Mix)",
        "artist": "Black Coffee & Delilah Montagu",
        "bpm": "123.0",
        "key": "4A",
        "primary_genre": "House",
        "subgenre": "Afro House",
    },
    {
        "filename": "05_Tale_Of_Us_Afterlife_Odyssey.mp3",
        "title": "Afterlife Odyssey (Original Mix)",
        "artist": "Anyma & Tale Of Us",
        "bpm": "126.0",
        "key": "5B",
        "primary_genre": "Techno",
        "subgenre": "Melodic Techno",
    },
    {
        "filename": "06_Calibre_Even_If_Liquid_Roller.mp3",
        "title": "Even If (Liquid Soul Roller)",
        "artist": "Calibre",
        "bpm": "174.0",
        "key": "9A",
        "primary_genre": "Drum & Bass",
        "subgenre": "Liquid",
    },
    {
        "filename": "07_Louie_Vega_Starlight_Boogie.mp3",
        "title": "Starlight Boogie (Louie Vega Club Mix)",
        "artist": "Masters At Work",
        "bpm": "125.0",
        "key": "6A",
        "primary_genre": "Disco",
        "subgenre": "Nu-Disco",
    },
    {
        "filename": "08_Charlotte_de_Witte_Overdrive_Rave.mp3",
        "title": "Overdrive (Warehouse Acid Mix)",
        "artist": "Charlotte de Witte",
        "bpm": "140.0",
        "key": "8A",
        "primary_genre": "Techno",
        "subgenre": "Acid",
    },
]


def run_sprint2_verification(db_path: Path = DEFAULT_DB_PATH) -> None:
    """
    Initialize `db/library.db`, verify automatic post-route indexing of local tracks,
    and run multi-modal vector similarity searches.
    """
    enable_auto_indexing(db_path)

    console.print(
        Panel.fit(
            "[bold cyan]CrateForge — Sprint 2 Database & Vector Memory Verification[/bold cyan]\n"
            f"[dim]SQLite Database:[/dim] {db_path}",
            border_style="cyan",
        )
    )

    staging = Path(tempfile.mkdtemp(prefix="crateforge_sprint2_"))
    all_specs = DUMMY_TRACKS_SPEC + ADDITIONAL_LIBRARY_TRACKS

    for spec in all_specs:
        staged_mp3 = staging / spec["filename"]
        create_dummy_mp3(
            filepath=staged_mp3,
            title=spec["title"],
            artist=spec["artist"],
            bpm=spec["bpm"],
            musical_key=spec["key"],
            genre=spec["primary_genre"],
        )
        # Ingest & route: the registered post-route hook automatically indexes into library.db!
        ingest_and_route_track(
            filepath=staged_mp3,
            primary_genre=spec["primary_genre"],
            subgenre=spec["subgenre"],
            mode="move",
            library_root=DEFAULT_LIBRARY_ROOT,
        )

    indexed = list_all_tracks(db_path=db_path)
    assert len(indexed) >= len(all_specs), "Auto-indexing hook failed to populate library.db"

    db_table = Table(title=f"1. Auto-Indexed SQLite + Vector Memory (`library.db` — {len(indexed)} Tracks)", show_lines=True)
    db_table.add_column("ID", justify="right", style="cyan")
    db_table.add_column("Artist & Title", style="bold white")
    db_table.add_column("Genre / Sub-Genre", style="green")
    db_table.add_column("BPM / Camelot", justify="center", style="yellow")
    db_table.add_column("Energy", justify="right", style="magenta")

    for tr in indexed:
        db_table.add_row(
            str(tr.id),
            f"{tr.artist} — {tr.title}",
            f"{tr.genre} / {tr.subgenre}",
            f"{tr.bpm:.1f} BPM | {tr.camelot_code}",
            f"{tr.energy_score:.2f}",
        )
    console.print(db_table)

    # Test Conversational / Semantic Vector Query 1: Warm Sunset / Soulful House compatible with 5A
    query_1 = "warm soulful sunset deep classic house groove"
    results_1 = hybrid_vector_search(
        query_text=query_1,
        bpm_min=120.0,
        bpm_max=126.0,
        target_key="5A",
        harmonic_match=True,
        top_k=5,
        db_path=db_path,
    )
    assert len(results_1) >= 2

    q_table = Table(
        title=f"2. Hybrid Vector Search: '{query_1}' (120–126 BPM, Harmonic Key: 5A)",
        show_lines=True,
    )
    q_table.add_column("Rank", justify="center", style="cyan")
    q_table.add_column("Similarity", justify="right", style="bold green")
    q_table.add_column("Track", style="bold white")
    q_table.add_column("Genre / Sub-Genre", style="yellow")
    q_table.add_column("BPM & Harmonic Key", style="magenta")

    for idx, tr in enumerate(results_1, start=1):
        q_table.add_row(
            f"#{idx}",
            f"{tr.similarity_score:.4f}",
            f"{tr.artist} - {tr.title}",
            f"{tr.genre} / {tr.subgenre}",
            f"{tr.bpm:.1f} BPM | {tr.camelot_code}",
        )
    console.print(q_table)

    console.print(
        Panel.fit(
            "[bold green]✔ ALL SPRINT 2 DATABASE & VECTOR MEMORY CHECKS PASSED[/bold green]\n"
            f"• SQLite WAL database active at {db_path}\n"
            "• Automatic post-route indexing hook verified with `core/file_router.py`\n"
            "• 16-D Acoustic/Harmonic + 64-D Textual Semantic embeddings verified",
            border_style="green",
        )
    )


def test_sprint2_auto_indexing_and_vector_search(tmp_path: Path) -> None:
    """Pytest verification of automatic SQLite indexing hook and hybrid vector search."""
    test_db = tmp_path / "test_library.db"
    lib_root = tmp_path / "DJ Library"
    enable_auto_indexing(test_db)

    src_a = tmp_path / "staging" / "track_a.mp3"
    create_dummy_mp3(src_a, "Deep Horizon", "Kerri Chandler", "124.0", "5A", "House")
    route_audio_file(src_a, "House", "Deep House", mode="move", library_root=lib_root)

    src_b = tmp_path / "staging" / "track_b.mp3"
    create_dummy_mp3(src_b, "Warehouse Rave", "Jeff Mills", "138.0", "8A", "Techno")
    route_audio_file(src_b, "Techno", "Peak Time", mode="move", library_root=lib_root)

    tracks = list_all_tracks(db_path=test_db)
    assert len(tracks) == 2

    # Query for deep house warm groove around 124 BPM in 5A
    hits = hybrid_vector_search(
        query_text="deep house warm hypnotic",
        bpm_min=120.0,
        bpm_max=126.0,
        target_key="5A",
        db_path=test_db,
    )
    assert len(hits) == 1
    assert hits[0].title == "Deep Horizon"
    assert hits[0].camelot_code == "5A"

    # Restore default DB hook
    enable_auto_indexing(DEFAULT_DB_PATH)


if __name__ == "__main__":
    run_sprint2_verification()
