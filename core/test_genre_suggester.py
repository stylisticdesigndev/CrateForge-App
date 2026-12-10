"""Unit and integration tests for core.genre_suggester and bridge suggest endpoints."""

import math
import sqlite3
import struct
import tempfile
import wave
from pathlib import Path

from core.genre_suggester import (
    _score_local_track_vibe_candidates,
    analyze_audio_vibe,
    suggest_genres_batch,
    suggest_genres_for_track,
)
from core.taxonomy import CANONICAL_GENRE_TAXONOMY
from db.database import init_db, upsert_track
from engine.bridge import dispatch_action


def _write_synthetic_wav(path: Path, bpm: float, mode: str, sr: int = 11025, seconds: float = 12.0) -> None:
    """Create a synthetic PCM WAV file with distinct rhythmic signatures."""
    total = int(sr * seconds)
    beat_period = 60.0 / bpm
    samples = []
    for i in range(total):
        t = i / float(sr)
        val = 0.0
        if mode == "4x4_club":
            phase = (t % beat_period) / beat_period
            if phase < 0.14:
                val += 0.78 * math.sin(2.0 * math.pi * 55.0 * t) * math.exp(-phase * 20.0)
            off = ((t - beat_period * 0.5) % beat_period) / beat_period
            if 0.0 <= off < 0.05:
                val += 0.28 * math.sin(2.0 * math.pi * 3200.0 * t)
        elif mode == "acoustic_sparse":
            val += 0.35 * math.sin(2.0 * math.pi * 440.0 * t) + 0.25 * math.sin(2.0 * math.pi * 660.0 * t)
        elif mode == "halftime_808":
            bar_period = beat_period * 4.0
            phase = (t % bar_period) / bar_period
            if phase < 0.18:
                val += 0.85 * math.sin(2.0 * math.pi * 45.0 * t) * math.exp(-phase * 10.0)
        val = max(-0.98, min(0.98, val))
        samples.append(int(val * 32767))

    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def test_analyze_audio_vibe_discriminates_grooves() -> None:
    with tempfile.TemporaryDirectory() as td:
        club_wav = Path(td) / "club.wav"
        acoustic_wav = Path(td) / "acoustic.wav"
        _write_synthetic_wav(club_wav, bpm=124.0, mode="4x4_club")
        _write_synthetic_wav(acoustic_wav, bpm=92.0, mode="acoustic_sparse")

        club_vibe = analyze_audio_vibe(club_wav, known_bpm=124.0)
        acoustic_vibe = analyze_audio_vibe(acoustic_wav, known_bpm=92.0)

        assert club_vibe["analyzed"] is True
        assert club_vibe["groove_style"] == "four_on_the_floor"
        assert club_vibe["four_on_floor_score"] >= 0.6

        assert acoustic_vibe["analyzed"] is True
        assert acoustic_vibe["groove_style"] == "organic_acoustic"
        assert acoustic_vibe["sub_bass_ratio"] < 0.30
        assert acoustic_vibe["mid_warmth_ratio"] > 0.60


def test_same_artist_different_vibes_are_never_lumped() -> None:
    """Verify multi-genre tracks by the same artist get track-specific suggestions."""
    taxonomy = {
        "House": ["Deep House", "Tech House", "Soulful House"],
        "Hip-Hop": ["Boom Bap", "Trap"],
        "Afro": ["Afrobeats", "Afro House", "Amapiano"],
        "R&B": ["90s R&B", "Nu-Soul", "Contemporary R&B"],
    }

    # Simulated recording-tag + groove dossiers for two different Drake tracks
    dancehall_track = _score_local_track_vibe_candidates(
        artist="Drake",
        title="One Dance",
        bpm=104.0,
        musical_key="Bbm",
        audio_vibe={
            "analyzed": True,
            "groove_style": "four_on_the_floor",
            "four_on_floor_score": 0.92,
            "syncopation_score": 0.14,
            "sub_bass_ratio": 0.72,
            "mid_warmth_ratio": 0.38,
            "brightness_ratio": 0.10,
            "vibe_descriptors": ["Four-on-the-Floor Club Pulse"],
        },
        serato_clues={"playlists": []},
        mb_data={"tags": [{"name": "dancehall", "count": 4}, {"name": "uk funky", "count": 2}, {"name": "hip hop", "count": 2}]},
        neighbors=[],
        taxonomy=taxonomy,
    )
    assert dancehall_track[0]["genre"] == "Dancehall"
    assert dancehall_track[0]["subgenre"] == "Modern Dancehall & Bashment"
    assert dancehall_track[0]["in_taxonomy"] is False
    assert dancehall_track[0]["is_fusion"] is True

    trap_track = _score_local_track_vibe_candidates(
        artist="Drake",
        title="Knife Talk (with 21 Savage ft. Project Pat)",
        bpm=146.0,
        musical_key="Fm",
        audio_vibe={
            "analyzed": True,
            "groove_style": "halftime_pocket",
            "four_on_floor_score": 0.0,
            "syncopation_score": 0.12,
            "sub_bass_ratio": 0.90,
            "mid_warmth_ratio": 0.22,
            "brightness_ratio": 0.05,
            "vibe_descriptors": ["Halftime / Deep Sub Pocket", "Heavy Sub / 808 Low-End"],
        },
        serato_clues={"playlists": []},
        mb_data={"tags": [{"name": "trap", "count": 3}]},
        neighbors=[],
        taxonomy=taxonomy,
    )
    assert trap_track[0]["genre"] == "Hip-Hop"
    assert trap_track[0]["subgenre"] == "Trap"
    assert trap_track[0]["in_taxonomy"] is True


def test_real_local_audio_and_bridge_dispatch() -> None:
    with tempfile.TemporaryDirectory() as td:
        disco_wav = Path(td) / "03 How You Gonna (Jay Vegas Remix).wav"
        _write_synthetic_wav(disco_wav, bpm=123.0, mode="4x4_club")
        db_p = Path(td) / "test.db"
        init_db(db_p)
        upsert_track(
            filepath=str(disco_wav),
            title="How You Gonna (Jay Vegas Remix)",
            artist="Hatiras, Bishop, Jay Vegas",
            bpm=123.0,
            musical_key="Em",
            genre="",
            subgenre="",
            source_type="local",
            db_path=db_p,
        )
        conn = sqlite3.connect(db_p)
        tid = conn.execute("SELECT id FROM tracks LIMIT 1").fetchone()[0]
        conn.close()

        res = suggest_genres_for_track(
            track_id=tid,
            taxonomy=CANONICAL_GENRE_TAXONOMY,
            allow_network=False,
            db_path=db_p,
        )
        assert res["ok"] is True
        assert res["audio_profile"]["analyzed"] is True
        assert res["suggestions"][0]["genre"] == "Disco"
        assert res["suggestions"][0]["subgenre"] == "Nu-Disco"

        batch_res = suggest_genres_batch(
            tracks_payload=[{"track_id": tid}],
            taxonomy=CANONICAL_GENRE_TAXONOMY,
            allow_network=False,
            db_path=db_p,
        )
        assert batch_res["ok"] is True
        assert len(batch_res["results"]) == 1

    # Verify HTTP RPC dispatch actions
    rpc_res = dispatch_action(
        "suggest_genre",
        {
            "artist": "Disclosure",
            "title": "You & Me (Rivo Extended Afro Mix)",
            "bpm": 123.0,
            "allow_network": False,
        },
    )
    assert rpc_res["ok"] is True
    assert rpc_res["suggestions"][0]["subgenre"] == "Afro House"


def test_dark_syncopated_and_halftime_rnb_not_misclassified() -> None:
    """Guard against dark 115 BPM Future Soul getting Dancehall/Afro and halftime R&B getting House."""
    taxonomy = {
        "House": ["Deep House", "Tech House", "Soulful House"],
        "R&B": ["90s R&B", "Nu-Soul", "Contemporary R&B"],
        "Hip-Hop": ["Boom Bap", "Trap"],
        "Afro": ["Afrobeats", "Afro House", "Amapiano"],
        "Blues": ["Delta Blues"],
    }

    # Sampha - Cumulus / Memory style (115 BPM moody dark sub, low brightness)
    sampha_cands = _score_local_track_vibe_candidates(
        artist="Sampha",
        title="Cumulus / Memory",
        bpm=115.2,
        musical_key="Gm",
        audio_vibe={
            "analyzed": True,
            "groove_style": "syncopated_bounce",
            "four_on_floor_score": 0.34,
            "syncopation_score": 0.47,
            "sub_bass_ratio": 0.76,
            "mid_warmth_ratio": 0.35,
            "brightness_ratio": 0.05,
        },
        serato_clues={"playlists": []},
        mb_data={"tags": [], "artist_genres": ["electronic", "alternative r&b", "neo soul"]},
        neighbors=[],
        taxonomy=taxonomy,
    )
    assert sampha_cands[0]["genre"] in {"R&B", "Electronic"}
    assert all(c["genre"] != "Caribbean" for c in sampha_cands)

    # Leon Thomas - Crash & Burn style (doubled 152 BPM -> halftime 76 BPM R&B/Soul)
    leon_cands = _score_local_track_vibe_candidates(
        artist="Leon Thomas",
        title="Crash & Burn",
        bpm=76.0,
        musical_key=None,
        audio_vibe={
            "analyzed": True,
            "groove_style": "halftime_pocket",
            "halftime_feel": True,
            "four_on_floor_score": 0.0,
            "syncopation_score": 0.37,
            "sub_bass_ratio": 0.72,
            "mid_warmth_ratio": 0.43,
            "brightness_ratio": 0.12,
        },
        serato_clues={"playlists": []},
        mb_data={"tags": [], "artist_genres": ["r&b", "soul"]},
        neighbors=[],
        taxonomy=taxonomy,
    )
    assert leon_cands[0]["genre"] == "R&B"
    assert all(c["genre"] != "House" for c in leon_cands)

    # Slow 83 BPM R&B ballad on an EP tagged Afropop/Afro-fusion should still stay R&B
    trying_cands = _score_local_track_vibe_candidates(
        artist="Odeal",
        title="Trying Things",
        bpm=83.0,
        musical_key="4A",
        audio_vibe={
            "analyzed": True,
            "groove_style": "halftime_pocket",
            "halftime_feel": False,
            "four_on_floor_score": 0.0,
            "syncopation_score": 0.0,
            "sub_bass_ratio": 0.60,
            "mid_warmth_ratio": 0.51,
            "brightness_ratio": 0.11,
        },
        serato_clues={"playlists": []},
        mb_data={"tags": [], "album_genres": ["afro-fusion", "afropop", "r&b"]},
        neighbors=[],
        taxonomy=taxonomy,
    )
    assert trying_cands[0]["genre"] == "R&B"
