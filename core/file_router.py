#!/usr/bin/env python3
"""
CrateForge Deterministic File System Router (`core/file_router.py`).

Responsibilities:
1. Route incoming audio files into `~/Music/DJ Library/[Primary Genre]/[Sub-Genre]/[Filename]`
   via atomic move, symlink, or copy without modifying audio stream bytes or Serato GEOB frames.
2. Read audio metadata non-destructively via `mutagen` (duration, title, artist, BPM, musical key).
3. Generate and idempotently update dual UTF-8 `.m3u8` playlists:
   - Primary Genre playlist: `~/Music/DJ Library/[Primary Genre]/[Primary Genre].m3u8`
   - Sub-Genre playlist: `~/Music/DJ Library/[Primary Genre]/[Sub-Genre]/[Sub-Genre].m3u8`
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional

import mutagen
from mutagen.id3 import ID3, ID3NoHeaderError, TBPM, TCON, TIT2

from core.taxonomy import format_serato_genre, parse_serato_genre

RoutingMode = Literal["move", "symlink", "copy"]

DEFAULT_LIBRARY_ROOT = Path("~/Music/DJ Library").expanduser()

# Optional indexing callback hook (prepared for Sprint 2 SQLite auto-indexing)
_post_route_hooks: List[Callable[["RouteResult"], None]] = []


def register_post_route_hook(hook: Callable[["RouteResult"], None]) -> None:
    """Register a callback invoked automatically whenever `route_audio_file` completes."""
    if hook not in _post_route_hooks:
        _post_route_hooks.append(hook)


@dataclass
class TrackMetadata:
    """Non-destructively extracted audio metadata used for M3U8 and DB indexing."""

    title: str
    artist: str
    genre: Optional[str] = None
    subgenre: Optional[str] = None
    bpm: Optional[float] = None
    musical_key: Optional[str] = None
    duration_seconds: int = -1
    serato_geob_frames: List[str] = field(default_factory=list)


@dataclass
class RouteResult:
    """Result record returned by `route_audio_file`."""

    source_path: Path
    target_path: Path
    primary_genre: str
    subgenre: str
    mode: RoutingMode
    primary_m3u8_path: Path
    subgenre_m3u8_path: Path
    metadata: TrackMetadata


def sanitize_folder_name(name: str) -> str:
    """
    Sanitize a genre or sub-genre name for macOS APFS/HFS+ directory creation.
    Replaces path separators ('/', '\\', ':') and control characters while preserving
    standard punctuation ('&', '-', '+', spaces).
    """
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Genre and Sub-Genre names cannot be empty.")
    # Replace forward/backward slashes and colons with a hyphen
    cleaned = re.sub(r"[/\\:]+", " - ", cleaned)
    # Collapse multiple spaces
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def write_id3_genre_tag(filepath: Path, primary_genre: str, subgenre: str) -> str:
    """
    Write `[Primary Genre] - [Subgenre]` into the audio file's ID3v2 `TCON` (Genre) frame
    via `mutagen` without touching audio stream bytes or Serato GEOB cue/beatgrid frames.
    If `primary_genre` is empty, removes any existing TCON frame so the track stays untagged.
    """
    if not primary_genre or not primary_genre.strip():
        try:
            try:
                id3 = ID3(str(filepath))
            except ID3NoHeaderError:
                id3 = None
            if id3 is not None and "TCON" in id3:
                id3.delall("TCON")
                id3.save(str(filepath))
        except Exception:
            pass
        return ""

    combined_genre = format_serato_genre(primary_genre, subgenre)

    try:
        try:
            id3 = ID3(str(filepath))
        except ID3NoHeaderError:
            id3 = ID3()
        id3.delall("TCON")
        id3.add(TCON(encoding=3, text=[combined_genre]))
        id3.save(str(filepath))
    except Exception:
        # Fallback for non-ID3 containers (e.g. FLAC / M4A) via mutagen.File easy/native tags
        audio = mutagen.File(str(filepath), easy=True)
        if audio is not None:
            audio["genre"] = [combined_genre]
            audio.save()
    return combined_genre


def write_id3_bpm_tag(filepath: Path | str, bpm: float | int | str) -> Optional[float]:
    """
    Write numeric BPM into the audio file's ID3v2 `TBPM` frame
    via `mutagen` without touching audio stream bytes or Serato GEOB cue/beatgrid frames.
    """
    path = Path(filepath).expanduser().resolve()
    if not path.is_file():
        return None
    try:
        val = float(bpm)
    except (ValueError, TypeError):
        return None

    bpm_val = round(val, 2)
    bpm_str = f"{bpm_val:.1f}" if (bpm_val % 1 != 0) else f"{int(bpm_val)}"

    try:
        try:
            id3 = ID3(str(path))
        except ID3NoHeaderError:
            id3 = ID3()
        id3.delall("TBPM")
        id3.add(TBPM(encoding=3, text=[bpm_str]))
        id3.save(str(path))
    except Exception:
        audio = mutagen.File(str(path), easy=True)
        if audio is not None:
            audio["bpm"] = [bpm_str]
            audio.save()

    return bpm_val


def write_id3_title_tag(filepath: Path | str, new_title: str) -> str:
    """
    Write `new_title` into the audio file's ID3v2 `TIT2` (Title) frame
    via `mutagen` without touching audio stream bytes or Serato GEOB/TCON/TBPM/TKEY/TPE1 frames.
    Falls back to `mutagen.File(..., easy=True)` for non-ID3 containers (FLAC/M4A/OGG).
    """
    path = Path(filepath).expanduser().resolve()
    clean_title = str(new_title or "").strip()
    if not path.is_file() or not clean_title:
        return ""

    ext = path.suffix.lower()
    if ext in {".flac", ".m4a", ".mp4", ".ogg", ".opus", ".aac"}:
        audio = mutagen.File(str(path), easy=True)
        if audio is not None:
            if getattr(audio, "tags", None) is None:
                try:
                    audio.add_tags()
                except Exception:
                    pass
            audio["title"] = [clean_title]
            audio.save()
        return clean_title

    if ext in {".wav", ".aif", ".aiff"}:
        try:
            audio_native = mutagen.File(str(path))
            if audio_native is not None:
                if getattr(audio_native, "tags", None) is None:
                    audio_native.add_tags()
                if isinstance(audio_native.tags, ID3):
                    audio_native.tags.delall("TIT2")
                    audio_native.tags.add(TIT2(encoding=3, text=[clean_title]))
                    audio_native.save()
                    return clean_title
        except Exception:
            pass

    try:
        try:
            id3 = ID3(str(path))
        except ID3NoHeaderError:
            id3 = ID3()
        id3.delall("TIT2")
        id3.add(TIT2(encoding=3, text=[clean_title]))
        id3.save(str(path))
    except Exception:
        audio = mutagen.File(str(path), easy=True)
        if audio is not None:
            if getattr(audio, "tags", None) is None:
                try:
                    audio.add_tags()
                except Exception:
                    pass
            audio["title"] = [clean_title]
            audio.save()

    return clean_title


def extract_track_metadata(filepath: Path) -> TrackMetadata:
    """
    Read ID3v2 / container tags non-destructively via `mutagen`.
    Never writes or alters the source file. Also inventories any Serato GEOB frames
    to verify marker/beatgrid preservation.
    """
    fallback_title = filepath.stem
    fallback_artist = "Unknown Artist"
    title = fallback_title
    artist = fallback_artist
    genre: Optional[str] = None
    subgenre: Optional[str] = None
    bpm: Optional[float] = None
    musical_key: Optional[str] = None
    duration_seconds: int = -1
    serato_geob_frames: List[str] = []

    try:
        audio = mutagen.File(str(filepath))
        if audio is not None and getattr(audio, "info", None) is not None:
            length = getattr(audio.info, "length", None)
            if length is not None and length > 0:
                duration_seconds = int(round(length))
    except Exception:
        audio = None

    # Inspect ID3v2 frames directly if present
    try:
        id3 = ID3(str(filepath))
        if "TIT2" in id3 and id3["TIT2"].text:
            title = str(id3["TIT2"].text[0]).strip() or fallback_title
        if "TPE1" in id3 and id3["TPE1"].text:
            artist = str(id3["TPE1"].text[0]).strip() or fallback_artist
        if "TCON" in id3 and id3["TCON"].text:
            raw_genre = str(id3["TCON"].text[0]).strip()
            if raw_genre:
                parsed_g, parsed_sub = parse_serato_genre(raw_genre)
                genre = parsed_g or None
                subgenre = parsed_sub or None
        if "TBPM" in id3 and id3["TBPM"].text:
            raw_bpm = str(id3["TBPM"].text[0]).strip()
            try:
                bpm = float(raw_bpm)
            except ValueError:
                bpm = None
        if "TKEY" in id3 and id3["TKEY"].text:
            musical_key = str(id3["TKEY"].text[0]).strip() or None

        for key in id3.keys():
            if key.startswith("GEOB:Serato"):
                serato_geob_frames.append(key)
    except (ID3NoHeaderError, Exception):
        # Fallback to generic mutagen easy-style tags if non-ID3 container (e.g., FLAC/MP4)
        if audio is not None and getattr(audio, "tags", None):
            tags = audio.tags
            if "title" in tags and tags["title"]:
                title = str(tags["title"][0]).strip() or fallback_title
            if "artist" in tags and tags["artist"]:
                artist = str(tags["artist"][0]).strip() or fallback_artist
            if not genre:
                if "genre" in tags and tags["genre"]:
                    raw_genre = str(tags["genre"][0]).strip()
                    if raw_genre:
                        parsed_g, parsed_sub = parse_serato_genre(raw_genre)
                        genre = parsed_g or None
                        subgenre = parsed_sub or None
                elif "\xa9gen" in tags and tags["\xa9gen"]:
                    raw_genre = str(tags["\xa9gen"][0]).strip()
                    if raw_genre:
                        parsed_g, parsed_sub = parse_serato_genre(raw_genre)
                        genre = parsed_g or None
                        subgenre = parsed_sub or None

    return TrackMetadata(
        title=title,
        artist=artist,
        genre=genre,
        subgenre=subgenre,
        bpm=bpm,
        musical_key=musical_key,
        duration_seconds=duration_seconds,
        serato_geob_frames=sorted(serato_geob_frames),
    )


def update_m3u8_playlist(
    playlist_path: Path,
    playlist_title: str,
    track_path: Path,
    metadata: TrackMetadata,
) -> Path:
    """
    Create or idempotently update an Extended M3U (`.m3u8`) UTF-8 playlist file.
    If `track_path` is already present in `playlist_path`, no duplicate entry is added.
    """
    playlist_path.parent.mkdir(parents=True, exist_ok=True)
    resolved_track_str = str(track_path.resolve() if not track_path.is_symlink() else track_path.absolute())

    existing_lines: List[str] = []
    existing_paths: set[str] = set()

    if playlist_path.exists():
        content = playlist_path.read_text(encoding="utf-8")
        existing_lines = [line.rstrip("\r\n") for line in content.splitlines()]
        for line in existing_lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                existing_paths.add(stripped)

    if not existing_lines:
        existing_lines = [
            "#EXTM3U",
            "#EXTENC:UTF-8",
            f"#PLAYLIST:{playlist_title}",
        ]

    if resolved_track_str not in existing_paths:
        extinf_line = f"#EXTINF:{metadata.duration_seconds},{metadata.artist} - {metadata.title}"
        existing_lines.append(extinf_line)
        existing_lines.append(resolved_track_str)
        playlist_path.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")

    return playlist_path


def route_audio_file(
    filepath: str | Path,
    primary_genre: str,
    subgenre: str,
    mode: RoutingMode = "move",
    library_root: str | Path = DEFAULT_LIBRARY_ROOT,
) -> RouteResult:
    """
    Route an audio file into `[library_root]/[Primary Genre]/[Sub-Genre]/[Filename]`
    and update both the Primary Genre and Sub-Genre `.m3u8` playlists.

    Parameters
    ----------
    filepath : str | Path
        Path to the source audio file.
    primary_genre : str
        Primary genre classification (e.g., "House").
    subgenre : str
        Sub-genre classification (e.g., "Deep House").
    mode : {"move", "symlink", "copy"}, default "move"
        File system operation to perform.
    library_root : str | Path, default `~/Music/DJ Library`
        Root directory for the organized DJ library.

    Returns
    -------
    RouteResult
        Structured record containing target paths and extracted metadata.
    """
    source_path = Path(filepath).expanduser().resolve()
    if not source_path.exists():
        raise FileNotFoundError(f"Source audio file does not exist: {source_path}")
    if not source_path.is_file():
        raise ValueError(f"Source path is not a regular file: {source_path}")
    if mode not in ("move", "symlink", "copy"):
        raise ValueError(f"Unsupported routing mode '{mode}'. Expected 'move', 'symlink', or 'copy'.")

    has_genre = bool(primary_genre and primary_genre.strip())
    safe_genre = sanitize_folder_name(primary_genre) if has_genre else ""
    safe_subgenre = sanitize_folder_name(subgenre) if (has_genre and subgenre and subgenre.strip()) else ""

    root_dir = Path(library_root).expanduser().resolve()
    if has_genre:
        genre_dir = root_dir / safe_genre
        subgenre_dir = (genre_dir / safe_subgenre) if safe_subgenre else genre_dir
        subgenre_dir.mkdir(parents=True, exist_ok=True)
        target_path = subgenre_dir / source_path.name
    else:
        unassigned_dir = root_dir / "_Unassigned"
        unassigned_dir.mkdir(parents=True, exist_ok=True)
        target_path = unassigned_dir / source_path.name

    # Extract metadata before moving so source path is guaranteed accessible
    metadata = extract_track_metadata(source_path)

    # Perform physical move, symlink, or copy if source != target
    if source_path != target_path:
        if target_path.exists() or target_path.is_symlink():
            target_path.unlink()

        if mode == "move":
            shutil.move(str(source_path), str(target_path))
        elif mode == "symlink":
            os.symlink(str(source_path), str(target_path))
        elif mode == "copy":
            shutil.copy2(str(source_path), str(target_path))

    # Update dual .m3u8 playlists (Primary Genre + Sub-Genre) only if track has genre
    if has_genre:
        primary_m3u8_path = genre_dir / f"{safe_genre}.m3u8"
        subgenre_m3u8_path = (subgenre_dir / f"{safe_subgenre}.m3u8") if safe_subgenre else primary_m3u8_path

        update_m3u8_playlist(
            playlist_path=primary_m3u8_path,
            playlist_title=safe_genre,
            track_path=target_path,
            metadata=metadata,
        )
        if safe_subgenre:
            update_m3u8_playlist(
                playlist_path=subgenre_m3u8_path,
                playlist_title=f"{safe_genre} - {safe_subgenre}",
                track_path=target_path,
                metadata=metadata,
            )
    else:
        primary_m3u8_path = Path("")
        subgenre_m3u8_path = Path("")

    result = RouteResult(
        source_path=source_path,
        target_path=target_path,
        primary_genre=safe_genre,
        subgenre=safe_subgenre,
        mode=mode,
        primary_m3u8_path=primary_m3u8_path,
        subgenre_m3u8_path=subgenre_m3u8_path,
        metadata=metadata,
    )

    for hook in _post_route_hooks:
        hook(result)

    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CrateForge File System Router — Route audio files and update dual .m3u8 playlists."
    )
    parser.add_argument("filepath", help="Path to the input audio file.")
    parser.add_argument("primary_genre", help="Primary Genre (e.g. 'House').")
    parser.add_argument("subgenre", help="Sub-Genre (e.g. 'Deep House').")
    parser.add_argument(
        "--mode",
        choices=["move", "symlink", "copy"],
        default="move",
        help="Routing operation mode (default: move).",
    )
    parser.add_argument(
        "--library-root",
        default=str(DEFAULT_LIBRARY_ROOT),
        help="Override target DJ Library root directory.",
    )
    args = parser.parse_args()

    res = route_audio_file(
        filepath=args.filepath,
        primary_genre=args.primary_genre,
        subgenre=args.subgenre,
        mode=args.mode,
        library_root=args.library_root,
    )
    print(f"[CrateForge Router] Routed ({res.mode}): {res.target_path}")
    print(f"  Primary M3U8 : {res.primary_m3u8_path}")
    print(f"  Subgenre M3U8: {res.subgenre_m3u8_path}")


if __name__ == "__main__":
    main()
