#!/usr/bin/env python3
"""
CrateForge Audio Profanity Vetter & Vocal Clarity Scanner Verification Suite (`core/test_audio_vetter.py`).

All tests run strictly isolated in `tmp_path` using synthetic MP3s/WAVs, temp SQLite DBs,
isolated temp Serato `root.sqlite` / `master.sqlite` DBs, and deterministic mocked
transcription/caffeinate hooks — NEVER touching real `db/library.db` or real Serato DBs.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import subprocess
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pytest
from mutagen.id3 import GEOB, ID3, TBPM, TCON, TIT2, TKEY, TPE1

import core.audio_vetter as audio_vetter
import engine.bridge as bridge
from core.audio_vetter import (
    SYSTEM_CORE_BLOCKLIST,
    SYSTEM_CORE_BLOCKLIST_CATEGORIES,
    SYSTEM_CORE_BLOCKLIST_SET,
    VetterBatchManager,
    apply_safety_tag_to_title,
    check_record_pool_precheck,
    check_skip_protection,
    determine_safety_tag,
    ensure_vetter_tables,
    format_timestamp,
    get_trailing_safety_tag,
    is_demucs_model_cached,
    is_whisper_model_cached,
    isolate_vocals_to_wav,
    persist_vetted_title,
    scan_segments_for_profanity_and_clarity,
    strip_trailing_safety_tags,
    transcribe_audio_file,
)
from core.file_router import write_id3_title_tag
from core.serato_crate import normalize_serato_track_path
from core.serato_sync import sync_track_title_to_serato
from db.database import init_db, upsert_track

# ---------------------------------------------------------------------------
# Helpers for Isolated Synthetic Audio, Mock Transcriber & Temp Serato DBs
# ---------------------------------------------------------------------------

EXPECTED_SYSTEM_CORE_CATEGORIES: List[Tuple[str, Tuple[str, ...]]] = [
    (
        "F-Variants",
        (
            "fuck",
            "fucks",
            "fucker",
            "fuckers",
            "fucking",
            "fuckin",
            "fucked",
            "fuckboy",
            "fuckboys",
            "fuckery",
            "motherfucker",
            "motherfuckers",
            "motherfucking",
        ),
    ),
    (
        "B-Variants",
        (
            "bitch",
            "bitches",
            "bitching",
            "bitchy",
            "bastard",
            "bastards",
            "bullshit",
            "boob",
            "boobs",
            "boobies",
            "boner",
            "boners",
            "ballsack",
            "ballsacks",
            "blowjob",
            "blowjobs",
            "bukake",
        ),
    ),
    (
        "S-Variants",
        (
            "shit",
            "shits",
            "shitting",
            "shitty",
            "shithole",
            "shitshow",
            "slut",
            "sluts",
            "slutty",
            "skank",
            "skanks",
            "skeet",
            "stronker",
            "sodomy",
            "spic",
            "spics",
        ),
    ),
    (
        "A-Variants",
        (
            "ass",
            "asshole",
            "assholes",
            "dumbass",
            "jackass",
            "anal",
        ),
    ),
    (
        "D-Variants",
        (
            "dick",
            "dicks",
            "dickhead",
            "dickheads",
            "dildo",
            "dildos",
            "deepthroat",
            "dyke",
            "dykes",
        ),
    ),
    (
        "P-Variants",
        (
            "pussy",
            "pussies",
            "prick",
            "pricks",
            "penis",
            "penises",
            "porn",
        ),
    ),
    (
        "C-Variants",
        (
            "cunt",
            "cunts",
            "clit",
            "clits",
            "clitoris",
            "cock",
            "cocks",
            "cocksucker",
            "cocksuckers",
            "cum",
            "cums",
            "cumming",
            "coon",
            "coons",
            "chink",
            "chinks",
        ),
    ),
    (
        "T-Variants",
        (
            "twat",
            "twats",
            "twerk",
            "twerking",
            "threesome",
            "threesomes",
            "tit",
            "tits",
            "titty",
            "titties",
            "thot",
            "thots",
            "tranny",
            "trannies",
        ),
    ),
    (
        "W-Variants",
        (
            "wanker",
            "wankers",
            "whore",
            "whores",
            "whorish",
            "wetback",
            "wetbacks",
        ),
    ),
    (
        "H-Variants",
        (
            "hoe",
            "hoes",
            "horseshit",
            "handjob",
            "handjobs",
        ),
    ),
    (
        "Other Explicit & Slur Terms",
        (
            "rawdog",
            "gangbang",
            "gangbangs",
            "nutsack",
            "nutsacks",
            "vagina",
            "vaginas",
            "ejaculate",
            "ejaculating",
            "erotic",
            "jizz",
            "rimjob",
            "rimjobs",
            "orgasm",
            "orgasms",
            "orgy",
            "orgies",
            "queef",
            "fetish",
            "milf",
            "nigger",
            "niggers",
            "nigga",
            "niggas",
            "niggaz",
            "fag",
            "fags",
            "faggot",
            "faggots",
            "retard",
            "retards",
            "kyke",
            "kykes",
        ),
    ),
]


def _make_word(word: str, start: float, end: float, probability: float) -> SimpleNamespace:
    return SimpleNamespace(word=word, start=start, end=end, probability=probability)


def _make_segment(
    text: str,
    start: float = 0.0,
    end: float = 2.0,
    words: Optional[List[Any]] = None,
    avg_logprob: Optional[float] = None,
    no_speech_prob: float = 0.05,
    tokens: Optional[List[int]] = None,
) -> SimpleNamespace:
    if avg_logprob is None:
        avg_logprob = math.log(0.95)
    return SimpleNamespace(
        text=text,
        start=start,
        end=end,
        words=words,
        avg_logprob=avg_logprob,
        no_speech_prob=no_speech_prob,
        tokens=tokens,
    )


def _create_synthetic_mp3(
    filepath: Path,
    title: str = "Midnight Groove",
    artist: str = "Test Artist",
    bpm: str = "124.0",
    musical_key: str = "5A",
    genre: str = "House - Deep House",
) -> Tuple[Path, bytes]:
    """Create a synthetic MP3 with ID3v2.4 frames + Serato GEOB cues and return `(path, raw_audio_bytes)`."""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    mpeg_frame = b"\xff\xfb\x90\x64" + (b"\x00" * 413)
    audio_bytes = mpeg_frame * 80
    filepath.write_bytes(audio_bytes)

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
    return filepath, audio_bytes


def _extract_mpeg_payload(mp3_path: Path) -> bytes:
    """Return raw audio bytes after any leading ID3v2 tag header."""
    id3 = ID3(str(mp3_path))
    raw = mp3_path.read_bytes()
    return raw[id3.size :]


def _create_isolated_serato_dbs(
    serato_dir: Path,
    track_path: Path,
    initial_name: str,
) -> Tuple[Path, Path]:
    """
    Create isolated `root.sqlite` and `master.sqlite` (including Serato `after_asset_update`
    trigger calling `serato_str_norm`) in `serato_dir`.
    """
    serato_dir.mkdir(parents=True, exist_ok=True)
    norm_path = normalize_serato_track_path(track_path)
    file_name = track_path.name

    root_db = serato_dir / "root.sqlite"
    with sqlite3.connect(str(root_db)) as rconn:
        rconn.executescript(
            """
            CREATE TABLE serato (revision INTEGER);
            CREATE TABLE space (id INTEGER PRIMARY KEY, revision INTEGER);
            CREATE TABLE asset (
                id INTEGER PRIMARY KEY,
                revision INTEGER,
                portable_id TEXT,
                file_name TEXT,
                name TEXT,
                time_modified INTEGER
            );
            """
        )
        rconn.execute("INSERT INTO serato (revision) VALUES (10)")
        rconn.execute("INSERT INTO space (id, revision) VALUES (1, 10)")
        rconn.execute(
            "INSERT INTO asset (id, revision, portable_id, file_name, name, time_modified) VALUES (1, 10, ?, ?, ?, 1000)",
            (norm_path, file_name, initial_name),
        )

    master_db = serato_dir / "master.sqlite"
    with sqlite3.connect(str(master_db)) as mconn:
        mconn.create_function("serato_str_norm", 1, lambda s: s.lower() if s else "")
        mconn.executescript(
            """
            CREATE TABLE location (id INTEGER PRIMARY KEY, revision INTEGER);
            CREATE TABLE asset (
                id INTEGER PRIMARY KEY,
                location_id INTEGER,
                portable_id TEXT,
                file_name TEXT,
                name TEXT,
                name_norm TEXT,
                time_modified INTEGER
            );
            CREATE TRIGGER after_asset_update
            AFTER UPDATE OF name ON asset
            BEGIN
                UPDATE asset SET name_norm = serato_str_norm(NEW.name) WHERE id = NEW.id;
            END;
            """
        )
        mconn.execute("INSERT INTO location (id, revision) VALUES (3, 20)")
        mconn.execute(
            "INSERT INTO asset (id, location_id, portable_id, file_name, name, name_norm, time_modified) VALUES (1, 3, ?, ?, ?, ?, 1000)",
            (norm_path, file_name, initial_name, initial_name.lower()),
        )

    return root_db, master_db


def _wait_until_idle(manager: VetterBatchManager, timeout: float = 5.0) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = manager.get_state()
        if st["runner"]["status"] == "idle":
            return st
        time.sleep(0.02)
    raise AssertionError(f"Manager did not return to idle within {timeout}s: {manager.get_state()['runner']}")


class _FakeCaffeinateProc:
    """Deterministic fake subprocess object mimicking `subprocess.Popen` for `/usr/bin/caffeinate`."""

    def __init__(self, cmd: List[str]) -> None:
        self.cmd = list(cmd)
        self.returncode: Optional[int] = None
        self.terminated = False
        self.killed = False

    def poll(self) -> Optional[int]:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15

    def wait(self, timeout: Optional[float] = None) -> int:
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


# ---------------------------------------------------------------------------
# 1. Immutable System Core Blocklist Tests
# ---------------------------------------------------------------------------


def test_system_core_blocklist_exact_143_words_and_immutability() -> None:
    assert isinstance(SYSTEM_CORE_BLOCKLIST, tuple)
    assert isinstance(SYSTEM_CORE_BLOCKLIST_CATEGORIES, tuple)
    assert isinstance(SYSTEM_CORE_BLOCKLIST_SET, frozenset)

    assert len(SYSTEM_CORE_BLOCKLIST) == 143
    assert len(SYSTEM_CORE_BLOCKLIST_SET) == 143
    assert "biting" not in SYSTEM_CORE_BLOCKLIST_SET

    actual_categories = [
        (cat["label"], tuple(cat["words"])) for cat in SYSTEM_CORE_BLOCKLIST_CATEGORIES
    ]
    assert actual_categories == EXPECTED_SYSTEM_CORE_CATEGORIES

    expected_flat = tuple(w for _, words in EXPECTED_SYSTEM_CORE_CATEGORIES for w in words)
    assert SYSTEM_CORE_BLOCKLIST == expected_flat

    with pytest.raises((TypeError, AttributeError)):
        SYSTEM_CORE_BLOCKLIST_SET.add("biting")  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# 2. Word-Boundary False-Positive & Positive Match Tests
# ---------------------------------------------------------------------------


def test_word_boundary_prevents_scunthorpe_false_positives() -> None:
    clean_text = (
        "Put on classic shoes with spice, read the document, "
        "sip a cocktail, feel the bass, pass the mic without biting."
    )
    seg = _make_segment(
        text=clean_text,
        start=1.0,
        end=8.0,
        words=[
            _make_word(w, 1.0 + idx * 0.3, 1.2 + idx * 0.3, 0.96)
            for idx, w in enumerate(clean_text.split())
        ],
        avg_logprob=math.log(0.95),
    )

    res = scan_segments_for_profanity_and_clarity([seg])
    assert res["has_vocals"] is True
    assert res["matches"] == []
    assert res["word_count"] >= 16


def test_positive_matches_punctuation_bpe_tokens_custom_phrases_and_timestamps() -> None:
    assert format_timestamp(42.3) == "0:42"
    assert format_timestamp(3661.0) == "1:01:01"
    assert format_timestamp(None) == "0:00"

    seg_punct = _make_segment(
        text="Oh fuck! Don't act like a dirty bird.",
        start=40.0,
        end=45.0,
        words=[
            _make_word("Oh", 40.2, 40.5, 0.99),
            _make_word("fuck!", 42.3, 42.8, 0.98),
            _make_word("Don't", 43.0, 43.3, 0.97),
            _make_word("act", 43.4, 43.6, 0.96),
            _make_word("like", 43.7, 43.9, 0.96),
            _make_word("a", 44.0, 44.1, 0.98),
            _make_word("dirty", 44.2, 44.5, 0.94),
            _make_word("bird.", 44.6, 44.9, 0.96),
        ],
    )
    # Whisper BPE subword split: " mother" + "fucker"
    seg_bpe = _make_segment(
        text="You motherfucker",
        start=77.0,
        end=80.0,
        words=[
            _make_word("You", 77.2, 77.5, 0.99),
            _make_word(" mother", 78.4, 78.8, 0.90),
            _make_word("fucker", 78.8, 79.3, 0.80),
        ],
    )

    res = scan_segments_for_profanity_and_clarity(
        [seg_punct, seg_bpe],
        active_custom_words=["dirty bird"],
        custom_list_enabled=True,
    )

    assert res["has_vocals"] is True
    assert len(res["matches"]) == 3

    m_fuck, m_phrase, m_bpe = res["matches"]
    assert m_fuck == {
        "word": "fuck",
        "confidence": 98,
        "timestamp": 42.3,
        "timestamp_formatted": "0:42",
        "source": "system",
    }
    assert m_phrase == {
        "word": "dirty bird",
        "confidence": 95,  # round((0.94 + 0.96) / 2 * 100)
        "timestamp": 44.2,
        "timestamp_formatted": "0:44",
        "source": "custom",
    }
    assert m_bpe == {
        "word": "motherfucker",
        "confidence": 85,  # round((0.90 + 0.80) / 2 * 100)
        "timestamp": 78.4,
        "timestamp_formatted": "1:18",
        "source": "system",
    }


# ---------------------------------------------------------------------------
# 3. Clarity % Calculation, Silent Segment Filtering & Threshold Boundaries
# ---------------------------------------------------------------------------


def test_clarity_filters_silent_segments_and_applies_threshold_boundaries() -> None:
    vocal_seg = _make_segment(
        text="Dance all night",
        start=2.0,
        end=4.0,
        words=[
            _make_word("Dance", 2.0, 2.5, 0.85),
            _make_word("all", 2.6, 2.9, 0.85),
            _make_word("night", 3.0, 3.5, 0.85),
        ],
        avg_logprob=math.log(0.85),
        no_speech_prob=0.1,
    )
    # Silent segment (no_speech_prob == 0.6 >= 0.6) must be filtered out completely
    silent_seg = _make_segment(
        text="fuck noise",
        start=5.0,
        end=8.0,
        words=[
            _make_word("fuck", 5.2, 5.6, 0.10),
            _make_word("noise", 5.7, 6.2, 0.10),
        ],
        avg_logprob=math.log(0.10),
        no_speech_prob=0.6,
    )

    res = scan_segments_for_profanity_and_clarity([vocal_seg, silent_seg])
    assert res["has_vocals"] is True
    assert res["matches"] == []
    assert res["segment_count"] == 1
    assert res["clarity_pct"] == 85.0

    assert determine_safety_tag(True, 85.0, [], clarity_threshold=85) == (
        "[Clean]",
        "audio_clean_high_clarity",
    )
    assert determine_safety_tag(True, 84.9, [], clarity_threshold=85) == (
        "[Clean-P]",
        "audio_clean_low_clarity",
    )
    assert determine_safety_tag(True, 91.9, [], clarity_threshold=92) == (
        "[Clean-P]",
        "audio_clean_low_clarity",
    )
    assert determine_safety_tag(True, 92.0, [], clarity_threshold=92) == (
        "[Clean]",
        "audio_clean_high_clarity",
    )

    # All segments silent -> no vocals -> [Unverified]
    unverified_res = scan_segments_for_profanity_and_clarity([silent_seg])
    assert unverified_res["has_vocals"] is False
    assert unverified_res["clarity_pct"] == 0.0
    assert determine_safety_tag(
        unverified_res["has_vocals"],
        unverified_res["clarity_pct"],
        unverified_res["matches"],
        clarity_threshold=85,
    ) == ("[Unverified]", "no_vocals_detected")


# ---------------------------------------------------------------------------
# 4. Zero Genre Dependency
# ---------------------------------------------------------------------------


def test_zero_genre_dependency_identical_audio_gospel_vs_hip_hop(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    serato_dir = tmp_path / "Serato"
    init_db(db_path)

    gospel_mp3, _ = _create_synthetic_mp3(
        tmp_path / "gospel_song.mp3",
        title="Sunday Choir",
        artist="Choir",
        genre="Gospel - Praise",
    )
    hiphop_mp3, _ = _create_synthetic_mp3(
        tmp_path / "hiphop_song.mp3",
        title="Street Cypher",
        artist="MC",
        genre="Hip-Hop - Boom Bap",
    )
    upsert_track(gospel_mp3, "Sunday Choir", "Choir", "Gospel", "Praise", 100.0, "4A", "local", None, db_path=db_path)
    upsert_track(hiphop_mp3, "Street Cypher", "MC", "Hip-Hop", "Boom Bap", 100.0, "4A", "local", None, db_path=db_path)

    identical_segments = [
        _make_segment(
            text="Raise your hands up high",
            start=1.0,
            end=4.0,
            words=[
                _make_word("Raise", 1.0, 1.3, 0.94),
                _make_word("your", 1.4, 1.6, 0.95),
                _make_word("hands", 1.7, 2.1, 0.93),
                _make_word("up", 2.2, 2.4, 0.96),
                _make_word("high", 2.5, 2.9, 0.95),
            ],
            avg_logprob=math.log(0.94),
        )
    ]

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=lambda _fp, _mode: (list(identical_segments), "mock"),
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    mgr.update_settings({"prevent_sleep": False})
    mgr.enqueue(filepaths=[str(gospel_mp3), str(hiphop_mp3)])
    mgr.start()
    state = _wait_until_idle(mgr)

    tags_by_file = {Path(q["filepath"]).name: q["result_tag"] for q in state["queue"]}
    assert tags_by_file == {
        "gospel_song.mp3": "[Clean]",
        "hiphop_song.mp3": "[Clean]",
    }


# ---------------------------------------------------------------------------
# 5. Skip Protection & Record Pool Pre-Check
# ---------------------------------------------------------------------------


def test_skip_protection_unit_and_batch_execution(tmp_path: Path) -> None:
    assert check_skip_protection("Track [Clean]", False) == "[Clean]"
    assert check_skip_protection("Track [Dirty]", False) == "[Dirty]"
    assert check_skip_protection("Track [Clean-P]", False) is None
    assert check_skip_protection("Track [Unverified]", False) is None
    assert check_skip_protection("Track", False) is None
    assert check_skip_protection("Track [Clean]", True) is None
    assert check_skip_protection("Track [Dirty]", True) is None

    db_path = tmp_path / "library.db"
    serato_dir = tmp_path / "Serato"
    init_db(db_path)

    clean_mp3, _ = _create_synthetic_mp3(tmp_path / "a_clean.mp3", title="Song A [Clean]")
    dirty_mp3, _ = _create_synthetic_mp3(tmp_path / "b_dirty.mp3", title="Song B [Dirty]")
    clean_p_mp3, _ = _create_synthetic_mp3(tmp_path / "c_clean_p.mp3", title="Song C [Clean-P]")
    unver_mp3, _ = _create_synthetic_mp3(tmp_path / "d_unver.mp3", title="Song D [Unverified]")

    transcribed_files: List[str] = []

    def mock_transcribe(fp: Path, _mode: str) -> Tuple[List[Any], str]:
        transcribed_files.append(fp.name)
        return (
            [
                _make_segment(
                    text="crystal clear vocals",
                    start=1.0,
                    end=3.0,
                    words=[
                        _make_word("crystal", 1.0, 1.4, 0.96),
                        _make_word("clear", 1.5, 1.9, 0.97),
                        _make_word("vocals", 2.0, 2.5, 0.95),
                    ],
                    avg_logprob=math.log(0.95),
                )
            ],
            "mock",
        )

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=mock_transcribe,
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    mgr.update_settings({"prevent_sleep": False, "rescan_already_vetted": False})
    mgr.enqueue(filepaths=[str(clean_mp3), str(dirty_mp3), str(clean_p_mp3), str(unver_mp3)])
    mgr.start()
    state = _wait_until_idle(mgr)

    # Only [Clean-P] and [Unverified] should be transcribed
    assert transcribed_files == ["c_clean_p.mp3", "d_unver.mp3"]
    by_name = {q["filename"]: q for q in state["queue"]}
    assert by_name["a_clean.mp3"]["decision_reason"] == "skip_protection"
    assert by_name["b_dirty.mp3"]["decision_reason"] == "skip_protection"
    assert by_name["c_clean_p.mp3"]["new_title"] == "Song C [Clean]"
    assert by_name["d_unver.mp3"]["new_title"] == "Song D [Clean]"

    # Turning on rescan_already_vetted and starting again re-scans all 4 tracks
    transcribed_files.clear()
    mgr.update_settings({"rescan_already_vetted": True})
    mgr.start()
    state_rescan = _wait_until_idle(mgr)
    assert len(transcribed_files) == 4
    assert all(q["decision_reason"] != "skip_protection" for q in state_rescan["queue"])


def test_record_pool_precheck_priority_dirty_over_clean(tmp_path: Path) -> None:
    assert check_record_pool_precheck("Club_Track_(Dirty).mp3", "Club Track") == ("[Dirty]", "(Dirty)")
    assert check_record_pool_precheck("Club_Track.mp3", "Club Track (Explicit)") == ("[Dirty]", "(Explicit)")
    assert check_record_pool_precheck("Club_Track_(Clean).mp3", "Club Track") == ("[Clean]", "(Clean)")
    assert check_record_pool_precheck("Club_Track_(Clean).mp3", "Club Track (Dirty)") == ("[Dirty]", "(Dirty)")
    assert check_record_pool_precheck("Club_Track_(Clean)_(Explicit).mp3", "Club Track") == ("[Dirty]", "(Explicit)")

    db_path = tmp_path / "library.db"
    serato_dir = tmp_path / "Serato"
    init_db(db_path)

    f_dirty, _ = _create_synthetic_mp3(tmp_path / "Pool_Track_(Dirty).mp3", title="Pool Track (Dirty)")
    f_exp, _ = _create_synthetic_mp3(tmp_path / "Pool_Track_Exp.mp3", title="Pool Track (Explicit)")
    f_clean, _ = _create_synthetic_mp3(tmp_path / "Pool_Track_(Clean).mp3", title="Pool Track (Clean)")
    f_both, _ = _create_synthetic_mp3(tmp_path / "Pool_Track_(Clean)_(Dirty).mp3", title="Pool Track (Clean)")

    calls = 0

    def fail_if_transcribed(_fp: Path, _mode: str) -> Tuple[List[Any], str]:
        nonlocal calls
        calls += 1
        return [], "mock"

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=fail_if_transcribed,
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    mgr.update_settings({"prevent_sleep": False})
    mgr.enqueue(filepaths=[str(f_dirty), str(f_exp), str(f_clean), str(f_both)])
    mgr.start()
    state = _wait_until_idle(mgr)

    assert calls == 0
    tags = {q["filename"]: q["result_tag"] for q in state["queue"]}
    assert tags == {
        "Pool_Track_(Dirty).mp3": "[Dirty]",
        "Pool_Track_Exp.mp3": "[Dirty]",
        "Pool_Track_(Clean).mp3": "[Clean]",
        "Pool_Track_(Clean)_(Dirty).mp3": "[Dirty]",
    }


# ---------------------------------------------------------------------------
# 6. Anti-Stacking, ID3 TIT2, GEOB Preservation, SQLite & Isolated Serato Sync
# ---------------------------------------------------------------------------


def test_anti_stacking_id3_geob_sqlite_and_isolated_serato_sync(tmp_path: Path) -> None:
    assert strip_trailing_safety_tags("Track [Clean-P] [Dirty]") == "Track"
    assert get_trailing_safety_tag("Track [clean-p]") == "[Clean-P]"
    assert apply_safety_tag_to_title("Track [Clean-P]", "[Clean]") == "Track [Clean]"
    assert apply_safety_tag_to_title("Track [Clean-P] [Unverified]", "[Dirty]") == "Track [Dirty]"

    db_path = tmp_path / "library.db"
    serato_dir = tmp_path / "SeratoLib"
    init_db(db_path)

    mp3_path, orig_audio = _create_synthetic_mp3(
        tmp_path / "DJ Library" / "House" / "Deep House" / "Horizon.mp3",
        title="Horizon [Clean-P]",
        artist="Kerri Chandler",
        bpm="124.0",
        musical_key="5A",
        genre="House - Deep House",
    )
    indexed = upsert_track(
        mp3_path,
        "Horizon [Clean-P]",
        "Kerri Chandler",
        "House",
        "Deep House",
        124.0,
        "5A",
        "local",
        None,
        db_path=db_path,
    )
    root_db, master_db = _create_isolated_serato_dbs(serato_dir, mp3_path, "Horizon [Clean-P]")

    new_title = apply_safety_tag_to_title("Horizon [Clean-P]", "[Clean]")
    assert new_title == "Horizon [Clean]"

    res = persist_vetted_title(
        mp3_path,
        new_title,
        track_id=indexed.id,
        db_path=db_path,
        serato_library_dir=serato_dir,
    )
    assert res["ok"] is True
    assert res["id3_written"] is True
    assert res["db_updated"] is True
    assert res["serato"] == {"root_sqlite": True, "master_sqlite": True}

    # Verify ID3 TIT2 + preservation of all other frames & raw audio bytes
    id3 = ID3(str(mp3_path))
    assert str(id3["TIT2"].text[0]) == "Horizon [Clean]"
    assert str(id3["TPE1"].text[0]) == "Kerri Chandler"
    assert str(id3["TBPM"].text[0]) == "124.0"
    assert str(id3["TKEY"].text[0]) == "5A"
    assert str(id3["TCON"].text[0]) == "House - Deep House"
    geobs = {f.desc: f.data for f in id3.getall("GEOB")}
    assert geobs["Serato Markers2"] == b"\x01\x01CuePointDataPreserved\x00"
    assert geobs["Serato BeatGrid"] == b"\x01\x00BeatGridDataPreserved\x00"
    assert _extract_mpeg_payload(mp3_path) == orig_audio

    # Verify library.db tracks.title and track_embeddings updated
    with sqlite3.connect(str(db_path)) as conn:
        t_row = conn.execute("SELECT title FROM tracks WHERE id = ?", (indexed.id,)).fetchone()
        e_row = conn.execute("SELECT textual_summary FROM track_embeddings WHERE track_id = ?", (indexed.id,)).fetchone()
    assert t_row[0] == "Horizon [Clean]"
    assert "Horizon [Clean]" in e_row[0]

    # Verify isolated Serato root.sqlite & master.sqlite asset.name + revisions + trigger
    with sqlite3.connect(str(root_db)) as rconn:
        r_asset = rconn.execute("SELECT name, revision FROM asset WHERE id = 1").fetchone()
        r_serato = rconn.execute("SELECT revision FROM serato").fetchone()
        r_space = rconn.execute("SELECT revision FROM space WHERE id = 1").fetchone()
    assert r_asset == ("Horizon [Clean]", 11)
    assert r_serato == (11,)
    assert r_space == (11,)

    with sqlite3.connect(str(master_db)) as mconn:
        m_asset = mconn.execute("SELECT name, name_norm FROM asset WHERE id = 1").fetchone()
        m_loc = mconn.execute("SELECT revision FROM location WHERE id = 3").fetchone()
    assert m_asset == ("Horizon [Clean]", "horizon [clean]")
    assert m_loc == (21,)


# ---------------------------------------------------------------------------
# 7. Two-Tier Blocklist CRUD, Duplicate Guard & Session Toggle
# ---------------------------------------------------------------------------


def test_custom_blocklist_crud_duplicate_guard_and_session_toggle(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    serato_dir = tmp_path / "Serato"
    init_db(db_path)

    mp3_path, _ = _create_synthetic_mp3(tmp_path / "custom_word_test.mp3", title="Custom Word Test")
    segments = [
        _make_segment(
            text="Popping xanax tonight",
            start=1.0,
            end=4.0,
            words=[
                _make_word("Popping", 1.0, 1.4, 0.95),
                _make_word("xanax", 1.5, 2.0, 0.93),
                _make_word("tonight", 2.1, 2.6, 0.96),
            ],
            avg_logprob=math.log(0.95),
        )
    ]

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=lambda _fp, _mode: (list(segments), "mock"),
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    mgr.update_settings({"prevent_sleep": False})

    # Duplicate Guard against System Core Blocklist
    dup_sys = mgr.add_custom_word("FUCK")
    assert dup_sys["ok"] is False
    assert dup_sys["code"] == "in_system_core"
    assert dup_sys["error"] == "Already covered by System Core Blocklist"

    empty_res = mgr.add_custom_word("   ")
    assert empty_res["ok"] is False
    assert empty_res["code"] == "empty_word"

    add_res = mgr.add_custom_word("Xanax")
    assert add_res["ok"] is True
    assert add_res["word"]["word"] == "xanax"
    word_id = add_res["word"]["id"]

    dup_custom = mgr.add_custom_word("xanax")
    assert dup_custom["ok"] is False
    assert dup_custom["code"] == "already_exists"

    # With custom_list_enabled=True -> [Dirty]
    mgr.enqueue(filepaths=[str(mp3_path)])
    mgr.start()
    st_on = _wait_until_idle(mgr)
    assert st_on["queue"][0]["result_tag"] == "[Dirty]"
    assert st_on["queue"][0]["matched_words"][0]["word"] == "xanax"
    assert st_on["queue"][0]["matched_words"][0]["source"] == "custom"

    # Toggle custom_list_enabled=False and re-enqueue -> [Clean]
    mgr.update_settings({"custom_list_enabled": False, "rescan_already_vetted": True})
    mgr.enqueue(filepaths=[str(mp3_path)])
    mgr.start()
    st_off = _wait_until_idle(mgr)
    assert st_off["queue"][0]["result_tag"] == "[Clean]"
    assert st_off["queue"][0]["matched_words"] == []

    # Remove custom word
    rm_res = mgr.remove_custom_word(word_id=word_id)
    assert rm_res["ok"] is True
    assert rm_res["state"]["blocklist"]["custom_words"] == []


# ---------------------------------------------------------------------------
# 8. Streaming Track Filtering & Library Re-Enqueue
# ---------------------------------------------------------------------------


def test_streaming_track_filtering_and_requeue_on_enqueue(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    serato_dir = tmp_path / "Serato"
    init_db(db_path)

    local_mp3, _ = _create_synthetic_mp3(tmp_path / "Crate" / "Local_Track.mp3", title="Local Track")
    local_tr = upsert_track(
        local_mp3,
        "Local Track",
        "Local DJ",
        "House",
        "Deep House",
        124.0,
        "5A",
        "local",
        None,
        db_path=db_path,
    )
    stream_tr = upsert_track(
        "tidal://track/99999",
        "Cloud Jam",
        "Stream Artist",
        "House",
        "Afro House",
        122.0,
        "6A",
        "streaming",
        "tidal:99999",
        db_path=db_path,
    )

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=lambda _fp, _mode: (
            [_make_segment("low confidence words", 0.5, 2.0, [_make_word("low", 0.5, 1.0, 0.7)], avg_logprob=math.log(0.7))],
            "mock",
        ),
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )

    enq = mgr.enqueue(
        filepaths=["tidal://track/111", "beatport://track/222", str(local_mp3)],
        track_ids=[local_tr.id, stream_tr.id],
    )
    assert enq["ok"] is True
    assert enq["added_count"] == 1
    assert enq["ignored_streaming_count"] == 3
    assert enq["notice"] is not None
    assert "3 cloud streaming track(s)" in enq["notice"]
    assert len(enq["state"]["queue"]) == 1

    # Run once -> becomes [Clean-P] (70% < 85%)
    mgr.update_settings({"prevent_sleep": False})
    mgr.start()
    st_done = _wait_until_idle(mgr)
    assert st_done["queue"][0]["result_tag"] == "[Clean-P]"

    # Re-enqueueing a [Clean-P] track from Library Track Picker must reset it back to pending
    re_enq = mgr.enqueue(track_ids=[local_tr.id])
    assert re_enq["added_count"] == 1
    assert re_enq["state"]["queue"][0]["status"] == "pending"


# ---------------------------------------------------------------------------
# 9. Overnight Batch Start/Pause/Resume, Crash Recovery & Caffeinate Lifecycle
# ---------------------------------------------------------------------------


def test_overnight_pause_resume_caffeinate_lifecycle_and_crash_recovery(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    serato_dir = tmp_path / "Serato"
    init_db(db_path)

    mp3_1, _ = _create_synthetic_mp3(tmp_path / "01_Track.mp3", title="Track 01")
    mp3_2, _ = _create_synthetic_mp3(tmp_path / "02_Track.mp3", title="Track 02")
    mp3_3, _ = _create_synthetic_mp3(tmp_path / "03_Track.mp3", title="Track 03")

    spawned_procs: List[_FakeCaffeinateProc] = []

    def fake_caffeinate(cmd: List[str]) -> _FakeCaffeinateProc:
        proc = _FakeCaffeinateProc(cmd)
        spawned_procs.append(proc)
        return proc

    track1_started = threading.Event()
    release_track1 = threading.Event()

    def mock_transcribe(fp: Path, _mode: str) -> Tuple[List[Any], str]:
        if fp.name == "01_Track.mp3":
            track1_started.set()
            assert release_track1.wait(timeout=5.0)
        return (
            [
                _make_segment(
                    "clean lyrics here",
                    start=0.5,
                    end=2.5,
                    words=[
                        _make_word("clean", 0.5, 0.9, 0.95),
                        _make_word("lyrics", 1.0, 1.5, 0.95),
                        _make_word("here", 1.6, 2.0, 0.95),
                    ],
                    avg_logprob=math.log(0.95),
                )
            ],
            "mock",
        )

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=mock_transcribe,
        caffeinate_factory=fake_caffeinate,
    )
    mgr.enqueue(filepaths=[str(mp3_1), str(mp3_2), str(mp3_3)])
    st_run = mgr.start({"prevent_sleep": True, "clarity_threshold": 92})
    assert st_run["settings"]["clarity_threshold"] == 92
    assert st_run["runner"]["status"] == "running"
    assert st_run["runner"]["caffeinate_active"] is True
    assert len(spawned_procs) == 1
    assert spawned_procs[0].cmd == ["/usr/bin/caffeinate", "-i", "-m", "-s", "-w", str(os.getpid())]

    assert track1_started.wait(timeout=5.0)

    # Toggle prevent_sleep off & back on immediately while running
    st_no_sleep = mgr.update_settings({"prevent_sleep": False})
    assert spawned_procs[0].terminated is True
    assert st_no_sleep["runner"]["caffeinate_active"] is False

    st_with_sleep = mgr.update_settings({"prevent_sleep": True})
    assert len(spawned_procs) == 2
    assert st_with_sleep["runner"]["caffeinate_active"] is True

    # Pause while track 1 is in flight -> stops caffeinate, lets track 1 finish, holds tracks 2 & 3
    st_paused = mgr.pause()
    assert st_paused["runner"]["status"] == "paused"
    assert st_paused["runner"]["caffeinate_active"] is False
    assert spawned_procs[1].terminated is True

    release_track1.set()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        cur = mgr.get_state()
        if cur["runner"]["completed_count"] == 1 and mgr._worker_thread is None:
            break
        time.sleep(0.02)

    mid = mgr.get_state()
    assert mid["runner"]["status"] == "paused"
    assert mid["runner"]["completed_count"] == 1
    assert mid["runner"]["pending_count"] == 2
    assert mid["runner"]["caffeinate_active"] is False

    # Resume -> restarts caffeinate, finishes tracks 2 & 3, then stops caffeinate cleanly
    st_resumed = mgr.resume()
    assert st_resumed["runner"]["status"] == "running"
    assert st_resumed["runner"]["caffeinate_active"] is True
    assert len(spawned_procs) == 3

    st_done = _wait_until_idle(mgr)
    assert st_done["runner"]["completed_count"] == 3
    assert st_done["runner"]["pending_count"] == 0
    assert st_done["runner"]["caffeinate_active"] is False
    assert spawned_procs[2].terminated is True

    # Crash / Restart recovery: 'processing' reset to 'pending', 'done' preserved
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("UPDATE vetter_queue SET status = 'processing', started_at = CURRENT_TIMESTAMP WHERE filename = '02_Track.mp3'")
    mgr_restarted = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=mock_transcribe,
        caffeinate_factory=fake_caffeinate,
    )
    rec_state = mgr_restarted.get_state()
    rec_by_name = {q["filename"]: q for q in rec_state["queue"]}
    assert rec_by_name["01_Track.mp3"]["status"] == "done"
    assert rec_by_name["02_Track.mp3"]["status"] == "pending"
    assert rec_by_name["02_Track.mp3"]["started_at"] is None
    assert rec_by_name["03_Track.mp3"]["status"] == "done"
    assert rec_state["settings"]["clarity_threshold"] == 92


# ---------------------------------------------------------------------------
# 10. Manual Override ([Dirty] -> [Clean] & [Clean-P])
# ---------------------------------------------------------------------------


def test_manual_override_updates_queue_id3_sqlite_and_serato(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    serato_dir = tmp_path / "SeratoLib"
    init_db(db_path)

    mp3_path, orig_audio = _create_synthetic_mp3(tmp_path / "Club_Banger.mp3", title="Club Banger")
    tr = upsert_track(mp3_path, "Club Banger", "DJ Test", "Hip-Hop", "Trap", 140.0, "7A", "local", None, db_path=db_path)
    root_db, master_db = _create_isolated_serato_dbs(serato_dir, mp3_path, "Club Banger")

    dirty_seg = [
        _make_segment(
            text="shit goes hard",
            start=1.0,
            end=3.0,
            words=[
                _make_word("shit", 1.0, 1.4, 0.99),
                _make_word("goes", 1.5, 1.8, 0.95),
                _make_word("hard", 1.9, 2.3, 0.96),
            ],
            avg_logprob=math.log(0.95),
        )
    ]

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=lambda _fp, _mode: (list(dirty_seg), "mock"),
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    mgr.update_settings({"prevent_sleep": False})
    mgr.enqueue(track_ids=[tr.id])
    mgr.start()
    st_dirty = _wait_until_idle(mgr)
    qid = st_dirty["queue"][0]["id"]
    assert st_dirty["queue"][0]["result_tag"] == "[Dirty]"

    # Override [Dirty] -> [Clean]
    ov1 = mgr.override_item_tag(qid, "[Clean]")
    assert ov1["item"]["result_tag"] == "[Clean]"
    assert ov1["item"]["new_title"] == "Club Banger [Clean]"
    assert ov1["item"]["manual_override"] is True
    assert ov1["item"]["decision_reason"] == "manual_override"

    id3_1 = ID3(str(mp3_path))
    assert str(id3_1["TIT2"].text[0]) == "Club Banger [Clean]"
    assert {f.desc: f.data for f in id3_1.getall("GEOB")}["Serato Markers2"] == b"\x01\x01CuePointDataPreserved\x00"
    assert _extract_mpeg_payload(mp3_path) == orig_audio

    # Override [Clean] -> [Clean-P]
    ov2 = mgr.override_item_tag(qid, "[Clean-P]")
    assert ov2["item"]["result_tag"] == "[Clean-P]"
    assert ov2["item"]["new_title"] == "Club Banger [Clean-P]"

    assert str(ID3(str(mp3_path))["TIT2"].text[0]) == "Club Banger [Clean-P]"
    with sqlite3.connect(str(db_path)) as conn:
        assert conn.execute("SELECT title FROM tracks WHERE id = ?", (tr.id,)).fetchone()[0] == "Club Banger [Clean-P]"
    with sqlite3.connect(str(root_db)) as rconn:
        assert rconn.execute("SELECT name FROM asset WHERE id = 1").fetchone()[0] == "Club Banger [Clean-P]"
    with sqlite3.connect(str(master_db)) as mconn:
        assert mconn.execute("SELECT name, name_norm FROM asset WHERE id = 1").fetchone() == (
            "Club Banger [Clean-P]",
            "club banger [clean-p]",
        )


# ---------------------------------------------------------------------------
# 11. DSP Vocal Isolation Fallback Verification
# ---------------------------------------------------------------------------


def test_dsp_vocal_isolation_fallback_produces_valid_mono_wav(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src_wav = tmp_path / "stereo_mix.wav"
    out_wav = tmp_path / "isolated_vocals.wav"

    sr = 16000
    t = np.linspace(0.0, 0.5, int(sr * 0.5), endpoint=False, dtype=np.float32)
    vocal = 0.4 * np.sin(2.0 * np.pi * 440.0 * t)
    bass_side_l = 0.25 * np.sin(2.0 * np.pi * 60.0 * t)
    bass_side_r = -0.25 * np.sin(2.0 * np.pi * 60.0 * t)
    stereo = np.stack([vocal + bass_side_l, vocal + bass_side_r], axis=1)
    pcm16 = (np.clip(stereo, -1.0, 1.0) * 32767.0).astype(np.int16)

    with wave.open(str(src_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())

    # Force fallback from demucs to DSP
    monkeypatch.setattr(
        audio_vetter,
        "_isolate_vocals_demucs",
        lambda _src, _dst: (_ for _ in ()).throw(RuntimeError("force dsp fallback")),
    )
    method = isolate_vocals_to_wav(src_wav, out_wav)
    assert method == "dsp"
    assert out_wav.is_file()
    with wave.open(str(out_wav), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 16000
        assert wf.getnframes() > 0


# ---------------------------------------------------------------------------
# 12. Bridge Dispatch Action Smoke Tests (All `vetter_*` Actions Isolated)
# ---------------------------------------------------------------------------


def test_bridge_dispatch_vetter_actions_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "bridge_vetter.db"
    serato_dir = tmp_path / "BridgeSerato"
    init_db(db_path)

    mp3_clean, _ = _create_synthetic_mp3(tmp_path / "Bridge_Clean.mp3", title="Bridge Clean")
    mp3_dirty, _ = _create_synthetic_mp3(tmp_path / "Bridge_Dirty.mp3", title="Bridge Dirty")
    _create_isolated_serato_dbs(serato_dir, mp3_dirty, "Bridge Dirty")

    def mock_transcribe(fp: Path, _mode: str) -> Tuple[List[Any], str]:
        if "Dirty" in fp.name:
            return (
                [
                    _make_segment(
                        "bitch please",
                        start=2.0,
                        end=4.0,
                        words=[
                            _make_word("bitch", 2.0, 2.4, 0.97),
                            _make_word("please", 2.5, 2.9, 0.96),
                        ],
                        avg_logprob=math.log(0.96),
                    )
                ],
                "mock",
            )
        return (
            [
                _make_segment(
                    "pure sunshine",
                    start=1.0,
                    end=3.0,
                    words=[
                        _make_word("pure", 1.0, 1.3, 0.96),
                        _make_word("sunshine", 1.4, 2.0, 0.96),
                    ],
                    avg_logprob=math.log(0.96),
                )
            ],
            "mock",
        )

    temp_mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=mock_transcribe,
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    monkeypatch.setattr(audio_vetter, "get_vetter_manager", lambda db_path=None: temp_mgr)

    st = bridge.dispatch_action("vetter_state", {})
    assert st["ok"] is True
    assert st["blocklist"]["system_core_count"] == 143
    assert st["settings"]["clarity_threshold"] == 85

    upd = bridge.dispatch_action(
        "vetter_update_settings",
        {"clarity_threshold": 90, "processing_mode": "deep", "prevent_sleep": False},
    )
    assert upd["settings"]["clarity_threshold"] == 90
    assert upd["settings"]["processing_mode"] == "deep"

    add_bad = bridge.dispatch_action("vetter_add_custom_word", {"word": "bitch"})
    assert add_bad["ok"] is False
    assert add_bad["error"] == "Already covered by System Core Blocklist"

    add_ok = bridge.dispatch_action("vetter_add_custom_word", {"word": "molly"})
    assert add_ok["ok"] is True
    word_id = add_ok["word"]["id"]

    rm_word = bridge.dispatch_action("vetter_remove_custom_word", {"id": word_id})
    assert rm_word["ok"] is True

    enq = bridge.dispatch_action(
        "vetter_enqueue",
        {"filepaths": [str(mp3_clean), str(mp3_dirty), "tidal://track/555"]},
    )
    assert enq["ok"] is True
    assert enq["added_count"] == 2
    assert enq["ignored_streaming_count"] == 1

    start_res = bridge.dispatch_action("vetter_start", {"processing_mode": "fast"})
    assert start_res["ok"] is True
    done_state = _wait_until_idle(temp_mgr)
    assert done_state["runner"]["completed_count"] == 2

    dirty_item = next(q for q in done_state["queue"] if q["filename"] == "Bridge_Dirty.mp3")
    ov_res = bridge.dispatch_action(
        "vetter_override_tag",
        {"queue_id": dirty_item["id"], "target_tag": "[Clean]"},
    )
    assert ov_res["ok"] is True
    assert ov_res["item"]["result_tag"] == "[Clean]"

    pause_res = bridge.dispatch_action("vetter_pause", {})
    assert pause_res["ok"] is True
    resume_res = bridge.dispatch_action("vetter_resume", {})
    assert resume_res["ok"] is True

    rm_res = bridge.dispatch_action("vetter_remove_items", {"scope": "completed"})
    assert rm_res["ok"] is True
    assert rm_res["runner"]["total_count"] == 0

    def fake_osascript(cmd: List[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        script_txt = cmd[-1]
        if "choose folder" in script_txt:
            return subprocess.CompletedProcess(cmd, 0, stdout=f"{tmp_path}/\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{mp3_clean}\n", stderr="")

    monkeypatch.setattr(bridge.subprocess, "run", fake_osascript)
    pick_files = bridge.dispatch_action("vetter_pick_files", {})
    assert pick_files == {"ok": True, "filepaths": [str(mp3_clean)]}
    pick_folder = bridge.dispatch_action("vetter_pick_folder", {})
    assert pick_folder == {"ok": True, "path": str(tmp_path)}


def test_folder_uri_dropped_files_and_queue_scopes(tmp_path: Path) -> None:
    db_path = tmp_path / "scopes_vetter.db"
    serato_dir = tmp_path / "ScopesSerato"
    init_db(db_path)

    folder = tmp_path / "Crate Drop"
    nested = folder / "Nested"
    mp3_a, _ = _create_synthetic_mp3(nested / "Track Alpha.mp3", title="Track Alpha")
    mp3_b, _ = _create_synthetic_mp3(tmp_path / "Track Beta.mp3", title="Track Beta")
    missing_mp3 = tmp_path / "Missing_File.mp3"

    upsert_track(mp3_b, "Track Beta", "Beta DJ", "House", "Tech House", 126.0, "8A", "local", None, db_path=db_path)
    upsert_track(
        "tidal://track/777",
        "Cloud Drop",
        "Stream DJ",
        "House",
        "Afro House",
        122.0,
        "6A",
        "streaming",
        "tidal:777",
        db_path=db_path,
    )

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=lambda _fp, _mode: (
            [
                _make_segment(
                    "fairly clear vocal",
                    start=1.0,
                    end=3.0,
                    words=[
                        _make_word("fairly", 1.0, 1.4, 0.89),
                        _make_word("clear", 1.5, 1.9, 0.89),
                        _make_word("vocal", 2.0, 2.5, 0.89),
                    ],
                    avg_logprob=math.log(0.89),
                )
            ],
            "mock",
        ),
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )

    # Enqueue folder + file:// URI + dropped_files (local DB match + streaming DB match) + missing file
    file_uri = mp3_a.as_uri()
    enq = mgr.enqueue(
        filepaths=[str(folder), file_uri, str(missing_mp3)],
        dropped_files=[
            {"filename": mp3_b.name, "file_size": mp3_b.stat().st_size},
            {"filename": "777", "file_size": 1234},
        ],
    )
    assert enq["added_count"] == 3
    assert enq["already_queued_count"] == 1  # file_uri duplicates nested mp3_a
    assert enq["ignored_streaming_count"] == 1

    # With clarity_threshold=92 -> 89.0 < 92 -> [Clean-P] (while Missing_File.mp3 errors)
    mgr.update_settings({"prevent_sleep": False, "clarity_threshold": 92})
    mgr.start()
    st = _wait_until_idle(mgr)
    by_name = {q["filename"]: q for q in st["queue"]}
    assert by_name["Track Alpha.mp3"]["result_tag"] == "[Clean-P]"
    assert by_name["Track Beta.mp3"]["result_tag"] == "[Clean-P]"
    assert by_name["Missing_File.mp3"]["status"] == "error"

    # Requeue review items & retry errors, then lower threshold to 85 -> 89.0 >= 85 -> [Clean]
    mgr.remove_items(scope="requeue_review")
    mgr.remove_items(scope="retry_errors")
    st_req = mgr.get_state()
    assert st_req["runner"]["pending_count"] == 3

    mgr.update_settings({"clarity_threshold": 85})
    mgr.start()
    st_clean = _wait_until_idle(mgr)
    by_name2 = {q["filename"]: q for q in st_clean["queue"]}
    assert by_name2["Track Alpha.mp3"]["result_tag"] == "[Clean]"
    assert by_name2["Track Beta.mp3"]["result_tag"] == "[Clean]"
    assert by_name2["Missing_File.mp3"]["status"] == "error"

    # write_id3_title_tag missing file / empty title safety
    assert write_id3_title_tag(missing_mp3, "Nope") == ""
    assert write_id3_title_tag(mp3_a, "   ") == ""
    assert sync_track_title_to_serato(mp3_a, "") == {"root_sqlite": False, "master_sqlite": False}

    mgr.remove_items(scope="all")
    assert mgr.get_state()["runner"]["total_count"] == 0


# ---------------------------------------------------------------------------
# 13. Performance, Model Cache Detection & Pre-Track Warmup Tests
# ---------------------------------------------------------------------------


def test_hf_hub_disable_xet_env_is_set() -> None:
    assert os.environ.get("HF_HUB_DISABLE_XET") == "1"
    import huggingface_hub.constants as hf_constants

    assert hf_constants.HF_HUB_DISABLE_XET is True


def test_model_cache_detection_and_capabilities_booleans(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("TORCH_HOME", raising=False)

    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: fake_home))

    # Empty default cache paths
    assert is_whisper_model_cached() is False
    assert is_demucs_model_cached() is False

    # HF_HUB_CACHE override: 0-byte model.bin must NOT count as cached
    hub_cache = tmp_path / "hf_hub_cache"
    monkeypatch.setenv("HF_HUB_CACHE", str(hub_cache))
    snap_dir = hub_cache / "models--Systran--faster-whisper-base" / "snapshots" / "rev1"
    snap_dir.mkdir(parents=True)
    model_bin = snap_dir / "model.bin"
    model_bin.write_bytes(b"")
    assert is_whisper_model_cached() is False

    model_bin.write_bytes(b"weights")
    assert is_whisper_model_cached() is True

    # HF_HOME/hub fallback
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    hf_home = tmp_path / "hf_home"
    monkeypatch.setenv("HF_HOME", str(hf_home))
    assert is_whisper_model_cached() is False
    hf_home_bin = hf_home / "hub" / "models--Systran--faster-whisper-base" / "snapshots" / "rev2" / "model.bin"
    hf_home_bin.parent.mkdir(parents=True)
    hf_home_bin.write_bytes(b"ok")
    assert is_whisper_model_cached() is True

    # Default ~/.cache/huggingface/hub fallback
    monkeypatch.delenv("HF_HOME", raising=False)
    assert is_whisper_model_cached() is False
    default_bin = (
        fake_home / ".cache" / "huggingface" / "hub" / "models--Systran--faster-whisper-base" / "snapshots" / "rev3" / "model.bin"
    )
    default_bin.parent.mkdir(parents=True)
    default_bin.write_bytes(b"cached")
    assert is_whisper_model_cached() is True

    # TORCH_HOME Demucs checkpoint detection (empty vs non-empty 955717e8*.th and *htdemucs*.th)
    torch_home = tmp_path / "torch_home"
    monkeypatch.setenv("TORCH_HOME", str(torch_home))
    ckpt_dir = torch_home / "hub" / "checkpoints"
    ckpt_dir.mkdir(parents=True)
    ckpt_file = ckpt_dir / "955717e8-8726e21a.th"
    ckpt_file.write_bytes(b"")
    assert is_demucs_model_cached() is False
    ckpt_file.write_bytes(b"demucs-weights")
    assert is_demucs_model_cached() is True

    ckpt_file.unlink()
    alt_ckpt = ckpt_dir / "custom_htdemucs_v4.th"
    alt_ckpt.write_bytes(b"demucs-alt")
    assert is_demucs_model_cached() is True

    # Verify VetterBatchManager.get_state().capabilities exposes both booleans
    db_path = tmp_path / "caps.db"
    init_db(db_path)
    mgr = VetterBatchManager(db_path=db_path)
    caps = mgr.get_state()["capabilities"]
    assert caps["whisper_model_cached"] is True
    assert caps["demucs_model_cached"] is True

    alt_ckpt.unlink()
    default_bin.unlink()
    caps_after = mgr.get_state()["capabilities"]
    assert caps_after["whisper_model_cached"] is False
    assert caps_after["demucs_model_cached"] is False


def test_transcribe_speed_params_stage_callbacks_cpu_threads_and_demucs_shifts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    # 1. Verify _get_whisper_model cpu_threads bounds: min(6, max(4, (cpu_count or 4) - 2))
    init_calls: List[Dict[str, Any]] = []

    class FakeWhisperModel:
        def __init__(self, model_name: str, **kwargs: Any) -> None:
            init_calls.append({"model_name": model_name, **kwargs})

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)

    expected_threads = [
        (8, 6),
        (16, 6),
        (4, 4),
        (2, 4),
        (None, 4),
    ]
    for cpu_val, expected in expected_threads:
        monkeypatch.setattr(audio_vetter, "_WHISPER_MODEL", None)
        monkeypatch.setattr(audio_vetter, "_WHISPER_MODEL_NAME", None)
        monkeypatch.setattr(os, "cpu_count", lambda v=cpu_val: v)
        _model = audio_vetter._get_whisper_model("base")
        assert init_calls[-1]["cpu_threads"] == expected
        assert init_calls[-1]["device"] == "cpu"
        assert init_calls[-1]["compute_type"] == "int8"

    # 2. Verify transcribe_audio_file stage_callback and speed kwargs across deep, fast, and afconvert fallback
    transcribe_calls: List[Dict[str, Any]] = []

    class FakeModelInstance:
        def __init__(self, fail_first: bool = False) -> None:
            self.fail_first = fail_first
            self.calls = 0

        def transcribe(self, audio_path: str, **kwargs: Any) -> Tuple[List[Any], None]:
            self.calls += 1
            transcribe_calls.append({"audio_path": audio_path, **kwargs})
            if self.fail_first and self.calls == 1:
                raise RuntimeError("Simulated PyAV decode failure")
            seg = _make_segment("clean vocals", 0.0, 1.0, [_make_word("clean", 0.0, 0.4, 0.98)])
            return [seg], None

    mp3_path, _ = _create_synthetic_mp3(tmp_path / "speed_test.mp3", title="Speed Test")

    # Deep mode
    deep_stages: List[str] = []
    fake_model_deep = FakeModelInstance()
    monkeypatch.setattr(audio_vetter, "_get_whisper_model", lambda _name="base": fake_model_deep)

    def fake_isolate(_src: Path, dst_wav: Path) -> str:
        assert deep_stages == ["isolating_vocals"]
        dst_wav.write_bytes(b"RIFF" + b"\x00" * 64)
        return "demucs"

    monkeypatch.setattr(audio_vetter, "isolate_vocals_to_wav", fake_isolate)
    segs_deep, eng_deep = transcribe_audio_file(mp3_path, mode="deep", stage_callback=deep_stages.append)
    assert len(segs_deep) == 1
    assert eng_deep == "deep_demucs"
    assert deep_stages == ["isolating_vocals", "transcribing"]
    assert transcribe_calls[-1]["condition_on_previous_text"] is False
    assert transcribe_calls[-1]["temperature"] == 0.0
    assert transcribe_calls[-1]["beam_size"] == 1
    assert transcribe_calls[-1]["vad_filter"] is True
    assert transcribe_calls[-1]["word_timestamps"] is True

    # Fast mode
    fast_stages: List[str] = []
    fake_model_fast = FakeModelInstance()
    monkeypatch.setattr(audio_vetter, "_get_whisper_model", lambda _name="base": fake_model_fast)
    segs_fast, eng_fast = transcribe_audio_file(mp3_path, mode="fast", stage_callback=fast_stages.append)
    assert len(segs_fast) == 1
    assert eng_fast == "fast_whisper"
    assert fast_stages == ["transcribing"]
    assert transcribe_calls[-1]["condition_on_previous_text"] is False
    assert transcribe_calls[-1]["temperature"] == 0.0

    # Fast mode afconvert fallback
    fallback_stages: List[str] = []
    fake_model_fb = FakeModelInstance(fail_first=True)
    monkeypatch.setattr(audio_vetter, "_get_whisper_model", lambda _name="base": fake_model_fb)
    monkeypatch.setattr(
        audio_vetter,
        "_decode_with_afconvert",
        lambda _src, dst_wav, sample_rate=16000, channels=1: dst_wav.write_bytes(b"RIFF" + b"\x00" * 64),
    )
    segs_fb, eng_fb = transcribe_audio_file(mp3_path, mode="fast", stage_callback=fallback_stages.append)
    assert len(segs_fb) == 1
    assert eng_fb == "fast_whisper_afconvert"
    assert fallback_stages == ["transcribing"]
    assert transcribe_calls[-1]["condition_on_previous_text"] is False
    assert transcribe_calls[-1]["temperature"] == 0.0

    # 3. Verify _isolate_vocals_demucs passes shifts=0 to demucs.apply.apply_model
    import torch

    apply_kwargs: List[Dict[str, Any]] = []

    class FakeDemucsModel:
        samplerate = 44100
        audio_channels = 2
        sources = ["drums", "bass", "other", "vocals"]

        def to(self, _dev: str) -> "FakeDemucsModel":
            return self

    def fake_apply_model(_model: Any, mix: Any, **kwargs: Any) -> torch.Tensor:
        apply_kwargs.append(dict(kwargs))
        return torch.zeros((1, 4, 2, mix.shape[-1]), dtype=torch.float32)

    fake_demucs_apply = types.ModuleType("demucs.apply")
    fake_demucs_apply.apply_model = fake_apply_model  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "demucs.apply", fake_demucs_apply)
    monkeypatch.setattr(audio_vetter, "_get_demucs_model", lambda: FakeDemucsModel())
    monkeypatch.setattr(
        audio_vetter,
        "_decode_audio_to_numpy",
        lambda _fp, target_sr, channels=2: np.zeros((channels, 4096), dtype=np.float32),
    )

    demucs_wav = tmp_path / "demucs_out.wav"
    audio_vetter._isolate_vocals_demucs(mp3_path, demucs_wav)
    assert demucs_wav.is_file()
    assert apply_kwargs[0]["shifts"] == 0


def test_worker_warmup_stages_and_duration_excludes_warmup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "warmup.db"
    serato_dir = tmp_path / "WarmupSerato"
    init_db(db_path)

    mp3_fast, _ = _create_synthetic_mp3(tmp_path / "Warmup_Fast.mp3", title="Warmup Fast")
    mp3_deep, _ = _create_synthetic_mp3(tmp_path / "Warmup_Deep.mp3", title="Warmup Deep")

    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "empty_hf"))
    monkeypatch.setenv("TORCH_HOME", str(tmp_path / "empty_torch"))
    monkeypatch.setattr(audio_vetter, "_WHISPER_MODEL", None)
    monkeypatch.setattr(audio_vetter, "_WHISPER_MODEL_NAME", None)
    monkeypatch.setattr(audio_vetter, "_DEMUCS_MODEL", None)

    observed_stages: List[Optional[str]] = []
    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=serato_dir,
        transcribe_fn=None,
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )

    def fake_get_whisper(_name: str = "base") -> Any:
        observed_stages.append(mgr.get_state()["runner"]["current_stage"])
        time.sleep(0.25)
        audio_vetter._WHISPER_MODEL = object()
        return audio_vetter._WHISPER_MODEL

    def fake_get_demucs() -> Any:
        observed_stages.append(mgr.get_state()["runner"]["current_stage"])
        time.sleep(0.20)
        audio_vetter._DEMUCS_MODEL = object()
        return audio_vetter._DEMUCS_MODEL

    def fake_transcribe(
        _fp: Path,
        mode: str = "fast",
        model_name: str = "base",
        stage_callback: Any = None,
    ) -> Tuple[List[Any], str]:
        if mode == "deep" and stage_callback:
            stage_callback("isolating_vocals")
            observed_stages.append(mgr.get_state()["runner"]["current_stage"])
        if stage_callback:
            stage_callback("transcribing")
            observed_stages.append(mgr.get_state()["runner"]["current_stage"])
        return (
            [
                _make_segment(
                    "super clean vocal",
                    start=0.5,
                    end=2.0,
                    words=[
                        _make_word("super", 0.5, 0.9, 0.97),
                        _make_word("clean", 1.0, 1.4, 0.97),
                        _make_word("vocal", 1.5, 1.9, 0.97),
                    ],
                    avg_logprob=math.log(0.96),
                )
            ],
            f"{mode}_mock",
        )

    monkeypatch.setattr(audio_vetter, "_get_whisper_model", fake_get_whisper)
    monkeypatch.setattr(audio_vetter, "_get_demucs_model", fake_get_demucs)
    monkeypatch.setattr(audio_vetter, "transcribe_audio_file", fake_transcribe)

    # 1. Fast mode uncached -> downloading_model warmup excluded from duration_ms / avg_track_seconds
    mgr.update_settings({"prevent_sleep": False, "processing_mode": "fast"})
    mgr.enqueue(filepaths=[str(mp3_fast)])
    mgr.start()
    st_fast = _wait_until_idle(mgr)

    assert observed_stages[:2] == ["downloading_model", "transcribing"]
    fast_item = st_fast["queue"][0]
    assert fast_item["status"] == "done"
    assert fast_item["result_tag"] == "[Clean]"
    assert fast_item["duration_ms"] is not None
    assert fast_item["duration_ms"] < 150
    assert st_fast["runner"]["avg_track_seconds"] is not None
    assert st_fast["runner"]["avg_track_seconds"] < 0.15

    # 2. Deep mode with cached whisper + uncached demucs -> loading_model / downloading_demucs excluded too
    observed_stages.clear()
    audio_vetter._WHISPER_MODEL = None
    audio_vetter._DEMUCS_MODEL = None
    cached_bin = (
        tmp_path
        / "empty_hf"
        / "models--Systran--faster-whisper-base"
        / "snapshots"
        / "snap1"
        / "model.bin"
    )
    cached_bin.parent.mkdir(parents=True)
    cached_bin.write_bytes(b"cached-weights")

    mgr.update_settings({"processing_mode": "deep"})
    mgr.enqueue(filepaths=[str(mp3_deep)])
    mgr.start()
    st_deep = _wait_until_idle(mgr)

    assert observed_stages == [
        "loading_model",
        "downloading_demucs",
        "isolating_vocals",
        "transcribing",
    ]
    deep_item = next(q for q in st_deep["queue"] if q["filename"] == "Warmup_Deep.mp3")
    assert deep_item["status"] == "done"
    assert deep_item["result_tag"] == "[Clean]"
    assert deep_item["duration_ms"] is not None
    assert deep_item["duration_ms"] < 150
    assert st_deep["runner"]["avg_track_seconds"] is not None
    assert st_deep["runner"]["avg_track_seconds"] < 0.15


def test_auto_escalate_deep_setting_default_and_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "waterfall_settings.db"
    init_db(db_path)
    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=tmp_path / "Serato",
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    assert mgr.get_state()["settings"]["auto_escalate_deep"] is True

    mgr.update_settings({"auto_escalate_deep": False})
    assert mgr.get_state()["settings"]["auto_escalate_deep"] is False

    mgr_reloaded = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=tmp_path / "Serato",
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    assert mgr_reloaded.get_state()["settings"]["auto_escalate_deep"] is False


def test_waterfall_tier1_dirty_short_circuits(tmp_path: Path) -> None:
    db_path = tmp_path / "wf_t1.db"
    init_db(db_path)
    mp3_path, _ = _create_synthetic_mp3(tmp_path / "Tier1_Hit.mp3", title="Tier1 Hit")

    calls: List[Tuple[str, bool]] = []

    def mock_transcribe(_fp: Path, mode: str, vad_filter: bool = True) -> Tuple[List[Any], str]:
        calls.append((mode, vad_filter))
        return (
            [
                _make_segment(
                    "fuck this club",
                    start=1.0,
                    end=3.0,
                    words=[
                        _make_word("fuck", 1.0, 1.3, 0.96),
                        _make_word("this", 1.4, 1.6, 0.96),
                        _make_word("club", 1.7, 2.0, 0.96),
                    ],
                    avg_logprob=math.log(0.96),
                )
            ],
            "mock",
        )

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=tmp_path / "Serato",
        transcribe_fn=mock_transcribe,
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    mgr.update_settings({"prevent_sleep": False, "processing_mode": "fast", "auto_escalate_deep": True})
    mgr.enqueue(filepaths=[str(mp3_path)])
    mgr.start()
    st = _wait_until_idle(mgr)

    assert calls == [("fast", True)]
    item = st["queue"][0]
    assert item["result_tag"] == "[Dirty]"
    assert item["processing_mode"] == "fast"


def test_waterfall_tier2_recovers_zero_vocals_without_vad(tmp_path: Path) -> None:
    db_path = tmp_path / "wf_t2_zero.db"
    init_db(db_path)
    mp3_path, _ = _create_synthetic_mp3(tmp_path / "Tier2_Bass.mp3", title="Tier2 Bass")

    calls: List[Tuple[str, bool]] = []

    def mock_transcribe(_fp: Path, mode: str, vad_filter: bool = True) -> Tuple[List[Any], str]:
        calls.append((mode, vad_filter))
        if mode == "fast" and vad_filter:
            return [], "fast_whisper"
        if mode == "fast" and not vad_filter:
            return (
                [
                    _make_segment(
                        "real niggas bounce",
                        start=40.0,
                        end=42.5,
                        words=[
                            _make_word("real", 40.0, 40.4, 0.72),
                            _make_word("niggas", 40.5, 41.1, 0.78),
                            _make_word("bounce", 41.2, 41.8, 0.75),
                        ],
                        avg_logprob=math.log(0.75),
                    )
                ],
                "fast_whisper_no_vad",
            )
        raise AssertionError(f"Unexpected deep call: {mode}, {vad_filter}")

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=tmp_path / "Serato",
        transcribe_fn=mock_transcribe,
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    mgr.update_settings({"prevent_sleep": False, "processing_mode": "fast", "auto_escalate_deep": True})
    mgr.enqueue(filepaths=[str(mp3_path)])
    mgr.start()
    st = _wait_until_idle(mgr)

    assert calls == [("fast", True), ("fast", False)]
    item = st["queue"][0]
    assert item["result_tag"] == "[Dirty]"
    assert item["processing_mode"] == "fast_no_vad"
    assert [m["word"] for m in item["matched_words"]] == ["niggas"]


def test_waterfall_tier2_recovers_sparse_vocals_on_long_track(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "wf_t2_sparse.db"
    init_db(db_path)
    mp3_path, _ = _create_synthetic_mp3(tmp_path / "Tier2_Sparse.mp3", title="Tier2 Sparse")
    monkeypatch.setattr(audio_vetter, "_get_audio_duration_seconds", lambda _fp: 155.0)

    calls: List[Tuple[str, bool]] = []

    def mock_transcribe(_fp: Path, mode: str, vad_filter: bool = True) -> Tuple[List[Any], str]:
        calls.append((mode, vad_filter))
        if mode == "fast" and vad_filter:
            return (
                [
                    _make_segment(
                        "yeah okay",
                        start=10.0,
                        end=11.5,
                        words=[
                            _make_word("yeah", 10.0, 10.4, 0.70),
                            _make_word("okay", 10.5, 11.0, 0.72),
                        ],
                        avg_logprob=math.log(0.70),
                    )
                ],
                "fast_whisper",
            )
        if mode == "fast" and not vad_filter:
            return (
                [
                    _make_segment(
                        "move bitch get out the way",
                        start=58.0,
                        end=61.0,
                        words=[
                            _make_word("move", 58.0, 58.3, 0.85),
                            _make_word("bitch", 58.4, 58.9, 0.94),
                            _make_word("get", 59.0, 59.2, 0.88),
                            _make_word("out", 59.3, 59.5, 0.88),
                            _make_word("the", 59.6, 59.8, 0.90),
                            _make_word("way", 59.9, 60.2, 0.91),
                        ],
                        avg_logprob=math.log(0.88),
                    )
                ],
                "fast_whisper_no_vad",
            )
        raise AssertionError(f"Unexpected call: {mode}, {vad_filter}")

    mgr = VetterBatchManager(
        db_path=db_path,
        serato_library_dir=tmp_path / "Serato",
        transcribe_fn=mock_transcribe,
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    mgr.update_settings({"prevent_sleep": False, "processing_mode": "fast", "auto_escalate_deep": True})
    mgr.enqueue(filepaths=[str(mp3_path)])
    mgr.start()
    st = _wait_until_idle(mgr)

    assert calls == [("fast", True), ("fast", False)]
    item = st["queue"][0]
    assert item["result_tag"] == "[Dirty]"
    assert item["processing_mode"] == "fast_no_vad"
    assert [m["word"] for m in item["matched_words"]] == ["bitch"]


def test_waterfall_tier3_auto_escalate_deep_on_and_off(tmp_path: Path) -> None:
    db_on = tmp_path / "wf_t3_on.db"
    init_db(db_on)
    mp3_on, _ = _create_synthetic_mp3(tmp_path / "Tier3_On.mp3", title="Tier3 On")

    calls_on: List[Tuple[str, bool]] = []

    def mock_transcribe_on(_fp: Path, mode: str, vad_filter: bool = True) -> Tuple[List[Any], str]:
        calls_on.append((mode, vad_filter))
        if mode == "fast":
            return [], "fast"
        return (
            [
                _make_segment(
                    "bad bitch anthem",
                    start=32.0,
                    end=34.5,
                    words=[
                        _make_word("bad", 32.0, 32.3, 0.92),
                        _make_word("bitch", 32.4, 32.9, 0.96),
                        _make_word("anthem", 33.0, 33.6, 0.91),
                    ],
                    avg_logprob=math.log(0.92),
                )
            ],
            "deep_demucs",
        )

    mgr_on = VetterBatchManager(
        db_path=db_on,
        serato_library_dir=tmp_path / "SeratoOn",
        transcribe_fn=mock_transcribe_on,
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    mgr_on.update_settings({"prevent_sleep": False, "processing_mode": "fast", "auto_escalate_deep": True})
    mgr_on.enqueue(filepaths=[str(mp3_on)])
    mgr_on.start()
    st_on = _wait_until_idle(mgr_on)

    assert calls_on == [("fast", True), ("fast", False), ("deep", True)]
    item_on = st_on["queue"][0]
    assert item_on["result_tag"] == "[Dirty]"
    assert item_on["processing_mode"] == "deep_auto"

    # When auto_escalate_deep=False, stop after Tier 2 and leave [Unverified]
    db_off = tmp_path / "wf_t3_off.db"
    init_db(db_off)
    mp3_off, _ = _create_synthetic_mp3(tmp_path / "Tier3_Off.mp3", title="Tier3 Off")

    calls_off: List[Tuple[str, bool]] = []

    def mock_transcribe_off(_fp: Path, mode: str, vad_filter: bool = True) -> Tuple[List[Any], str]:
        calls_off.append((mode, vad_filter))
        return [], "mock"

    mgr_off = VetterBatchManager(
        db_path=db_off,
        serato_library_dir=tmp_path / "SeratoOff",
        transcribe_fn=mock_transcribe_off,
        caffeinate_factory=lambda cmd: _FakeCaffeinateProc(cmd),
    )
    mgr_off.update_settings({"prevent_sleep": False, "processing_mode": "fast", "auto_escalate_deep": False})
    mgr_off.enqueue(filepaths=[str(mp3_off)])
    mgr_off.start()
    st_off = _wait_until_idle(mgr_off)

    assert calls_off == [("fast", True), ("fast", False)]
    item_off = st_off["queue"][0]
    assert item_off["result_tag"] == "[Unverified]"
    assert item_off["processing_mode"] == "fast"
