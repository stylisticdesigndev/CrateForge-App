#!/usr/bin/env python3
"""
CrateForge Classification Engine Adapter (`engine/vetter_adapter.py`).

Wraps the user-supplied `engine/serato_vetter.py` classification engine without
reinventing its genre-tagging heuristics, and routes its output through:
1. `core.file_router.route_audio_file` (Folder relocation/symlink + dual .m3u8)
2. `core.serato_crate.update_genre_crates` (Parent & %% Sub-Genre binary .crate files)
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from core.file_router import (
    DEFAULT_LIBRARY_ROOT,
    RouteResult,
    RoutingMode,
    route_audio_file,
)
from core.serato_crate import (
    DEFAULT_SERATO_SUBCRATES_DIR,
    CrateBuildResult,
    update_genre_crates,
)

VETTER_SCRIPT_PATH = Path(__file__).resolve().parent / "serato_vetter.py"


@dataclass
class IngestionPipelineResult:
    """Combined result of routing + Serato crate generation for a single track."""

    route_result: RouteResult
    crate_result: CrateBuildResult


def load_serato_vetter_classifier() -> Optional[Callable[[ str | Path ], Tuple[str, str]]]:
    """
    Dynamically load `engine/serato_vetter.py` if present in `engine/` and expose
    its classification callable (`classify_track`, `vet_track`, or `classify`).
    """
    if not VETTER_SCRIPT_PATH.exists():
        return None

    spec = importlib.util.spec_from_file_location("serato_vetter", str(VETTER_SCRIPT_PATH))
    if spec is None or spec.loader is None:
        return None

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    for candidate_fn in ("classify_track", "vet_track", "classify", "get_genre_classification"):
        fn = getattr(module, candidate_fn, None)
        if callable(fn):
            return fn  # type: ignore[return-value]

    return None


def ingest_and_route_track(
    filepath: str | Path,
    primary_genre: Optional[str] = None,
    subgenre: Optional[str] = None,
    mode: RoutingMode = "move",
    library_root: str | Path = DEFAULT_LIBRARY_ROOT,
    subcrates_dir: str | Path = DEFAULT_SERATO_SUBCRATES_DIR,
) -> IngestionPipelineResult:
    """
    Execute the complete Sprint 1 ingestion pipeline for an audio track:
    1. If `primary_genre` or `subgenre` are omitted, invoke `engine/serato_vetter.py`.
    2. Route the audio file into `[library_root]/[Primary Genre]/[Sub-Genre]/[Filename]`
       and update dual `.m3u8` playlists.
    3. Build/update `[Primary Genre].crate` and `[Primary Genre]%%[Sub-Genre].crate`
       in `[subcrates_dir]`.
    """
    if primary_genre is None or subgenre is None:
        classifier = load_serato_vetter_classifier()
        if classifier is not None:
            raw_result: Any = classifier(filepath)
            if isinstance(raw_result, dict):
                primary_genre = primary_genre or raw_result.get("genre") or raw_result.get("primary_genre") or ""
                subgenre = subgenre or raw_result.get("subgenre") or raw_result.get("sub_genre") or ""
            elif isinstance(raw_result, (tuple, list)) and len(raw_result) >= 2:
                primary_genre = primary_genre or str(raw_result[0])
                subgenre = subgenre or str(raw_result[1])

    primary_genre = (primary_genre or "").strip()
    subgenre = (subgenre or "").strip()

    route_res = route_audio_file(
        filepath=filepath,
        primary_genre=primary_genre,
        subgenre=subgenre,
        mode=mode,
        library_root=library_root,
    )

    if route_res.primary_genre:
        crate_res = update_genre_crates(
            filepath=route_res.target_path,
            primary_genre=route_res.primary_genre,
            subgenre=route_res.subgenre,
            subcrates_dir=subcrates_dir,
        )
    else:
        crate_res = CrateBuildResult(
            parent_crate_path=Path(""),
            subgenre_crate_path=Path(""),
            encoded_track_path=str(route_res.target_path),
            parent_track_count=0,
            subgenre_track_count=0,
        )

    return IngestionPipelineResult(
        route_result=route_res,
        crate_result=crate_res,
    )
