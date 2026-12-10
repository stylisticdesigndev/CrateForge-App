#!/usr/bin/env python3
"""
CrateForge Genre & Sub-Genre Classification Engine (`engine/serato_vetter.py`).

Inspects audio file ID3v2 tags (`TCON`, `TBPM`, `TKEY`, `TPE1`, `TIT2`) via `mutagen`
without altering audio streams or Serato GEOB markers, and returns a deterministic
`(primary_genre, subgenre)` classification.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Tuple, Union

from core.file_router import extract_track_metadata


def classify_track(filepath: Union[str, Path]) -> Dict[str, Union[str, float]]:
    """
    Classify an audio track into `(primary_genre, subgenre)`.
    If the track already has an embedded ID3v2/container Genre tag, preserves and extracts it.
    If the track has no existing genre tag, returns empty strings (`""`) so untagged files
    remain blank in Serato and CrateForge until the DJ explicitly categorizes them.
    """
    path = Path(filepath).expanduser()
    meta = extract_track_metadata(path) if path.exists() else None

    if meta and meta.genre and meta.genre.strip():
        return {
            "primary_genre": meta.genre.strip(),
            "subgenre": (meta.subgenre or "").strip(),
            "confidence": 1.0,
        }

    return {
        "primary_genre": "",
        "subgenre": "",
        "confidence": 0.0,
    }


def vet_track(filepath: Union[str, Path]) -> Tuple[str, str]:
    """Tuple-returning alias for `(primary_genre, subgenre)`."""
    res = classify_track(filepath)
    return str(res["primary_genre"]), str(res["subgenre"])
