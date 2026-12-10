#!/usr/bin/env python3
"""
CrateForge Native Serato Crate Builder (`core/serato_crate.py`).

Implements big-endian TLV (Tag-Length-Value) binary serialization and parsing
for Serato DJ Pro `.crate` files:
- `vrsn` header (`81.0/Serato ScratchLive Crate` in UTF-16BE)
- `otrk` -> `ptrk` track entry containers (POSIX path relative to `/` in UTF-16BE)
- Non-destructive merging & deduplication when updating existing `.crate` files
- Dual crate generation:
  1. `~/Music/_Serato_/Subcrates/[Primary Genre].crate`
  2. `~/Music/_Serato_/Subcrates/[Primary Genre]%%[Sub-Genre].crate`
"""

from __future__ import annotations

import argparse
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from core.file_router import sanitize_folder_name

DEFAULT_SERATO_SUBCRATES_DIR = Path("~/Music/_Serato_/Subcrates").expanduser()
SERATO_CRATE_VERSION = "1.0/Serato ScratchLive Crate"
SERATO_NESTED_DELIMITER = "%%"

# Default column headers matching native Serato DJ Pro crates (song, artist, bpm, key, album, length, comment)
DEFAULT_SERATO_COLUMNS: List[Tuple[str, str]] = [
    ("song", "250"),
    ("artist", "250"),
    ("bpm", "30"),
    ("key", "30"),
    ("album", "250"),
    ("length", "250"),
    ("comment", "250"),
]


@dataclass
class ParsedCrate:
    """Decoded representation of a binary Serato `.crate` file."""

    version: str
    tracks: List[str] = field(default_factory=list)
    preserved_tlv_blocks: List[Tuple[bytes, bytes]] = field(default_factory=list)


@dataclass
class CrateBuildResult:
    """Output summary from `update_genre_crates`."""

    parent_crate_path: Path
    subgenre_crate_path: Path
    encoded_track_path: str
    parent_track_count: int
    subgenre_track_count: int


def pack_tlv(tag: str | bytes, payload: bytes) -> bytes:
    """
    Pack a single 4-byte ASCII tag, 4-byte big-endian uint32 length, and raw payload.
    """
    tag_bytes = tag.encode("ascii") if isinstance(tag, str) else tag
    if len(tag_bytes) != 4:
        raise ValueError(f"TLV tag must be exactly 4 ASCII bytes, got {tag_bytes!r}")
    return tag_bytes + struct.pack(">I", len(payload)) + payload


def encode_utf16be(text: str) -> bytes:
    """Encode string as big-endian UTF-16 without byte-order mark (BOM)."""
    return text.encode("utf-16-be")


def decode_utf16be(data: bytes) -> str:
    """Decode big-endian UTF-16 bytes into a Python string."""
    return data.decode("utf-16-be")


def normalize_serato_track_path(filepath: str | Path) -> str:
    """
    Format a track path according to Serato DJ Pro macOS conventions:
    - Local POSIX paths are stored relative to root `/` (leading `/` stripped).
    - Streaming identifiers (e.g. `tidal://...` or `beatport://...`) are preserved intact.
    """
    raw = str(filepath)
    if "://" in raw:
        return raw
    path_obj = Path(filepath).expanduser()
    # Keep symlink path if it's a symlink inside the DJ Library; otherwise resolve
    abs_str = str(path_obj.absolute())
    return abs_str.lstrip("/")


def build_default_column_blocks() -> List[Tuple[bytes, bytes]]:
    """
    Build standard Serato column configuration (`ovct` containing `tvcn` and `tvcw`)
    so newly created crates open with clean column widths in Serato DJ Pro.
    """
    blocks: List[Tuple[bytes, bytes]] = []
    for col_name, col_width in DEFAULT_SERATO_COLUMNS:
        inner = pack_tlv("tvcn", encode_utf16be(col_name)) + pack_tlv("tvcw", encode_utf16be(col_width))
        blocks.append((b"ovct", inner))
    return blocks


def build_otrk_frame(serato_track_path: str) -> bytes:
    """
    Construct a binary `otrk` TLV container wrapping a `ptrk` TLV frame.
    """
    ptrk_tlv = pack_tlv("ptrk", encode_utf16be(serato_track_path))
    return pack_tlv("otrk", ptrk_tlv)


def parse_tlv_stream(data: bytes) -> List[Tuple[bytes, bytes]]:
    """
    Parse a contiguous sequence of big-endian TLV records.
    Raises ValueError if the binary stream is truncated or malformed.
    """
    records: List[Tuple[bytes, bytes]] = []
    offset = 0
    total_len = len(data)

    while offset < total_len:
        if offset + 8 > total_len:
            raise ValueError(
                f"Malformed Serato .crate TLV header at byte offset {offset} (total {total_len})."
            )
        tag = data[offset : offset + 4]
        (length,) = struct.unpack(">I", data[offset + 4 : offset + 8])
        offset += 8
        if offset + length > total_len:
            raise ValueError(
                f"Truncated Serato .crate TLV payload for tag {tag!r}: expected {length} bytes, "
                f"only {total_len - offset} bytes remaining."
            )
        payload = data[offset : offset + length]
        offset += length
        records.append((tag, payload))

    return records


def read_crate_file(crate_path: str | Path) -> ParsedCrate:
    """
    Read and decode a binary Serato `.crate` file.
    Extracts the `vrsn` string, preserves non-track TLV blocks (such as `osrt` / `ovct`),
    and extracts all `otrk` -> `ptrk` track paths in order.
    """
    path = Path(crate_path).expanduser()
    raw_bytes = path.read_bytes()
    if not raw_bytes:
        return ParsedCrate(
            version=SERATO_CRATE_VERSION,
            tracks=[],
            preserved_tlv_blocks=build_default_column_blocks(),
        )
    top_records = parse_tlv_stream(raw_bytes)

    version = SERATO_CRATE_VERSION
    tracks: List[str] = []
    preserved_blocks: List[Tuple[bytes, bytes]] = []

    for tag, payload in top_records:
        if tag == b"vrsn":
            version = decode_utf16be(payload)
        elif tag == b"otrk":
            inner_records = parse_tlv_stream(payload)
            for inner_tag, inner_payload in inner_records:
                if inner_tag == b"ptrk":
                    tracks.append(decode_utf16be(inner_payload))
        else:
            preserved_blocks.append((tag, payload))

    return ParsedCrate(
        version=version,
        tracks=tracks,
        preserved_tlv_blocks=preserved_blocks,
    )


def write_crate_file(
    crate_path: str | Path,
    tracks: List[str],
    version: str = SERATO_CRATE_VERSION,
    preserved_tlv_blocks: Optional[List[Tuple[bytes, bytes]]] = None,
) -> Path:
    """
    Serialize and atomically write a binary Serato `.crate` file.
    """
    path = Path(crate_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)

    chunks: List[bytes] = []
    # 1. Version header (`vrsn`)
    chunks.append(pack_tlv("vrsn", encode_utf16be(version)))

    # 2. Column / sort blocks (`osrt`, `ovct`, etc.)
    blocks = preserved_tlv_blocks if preserved_tlv_blocks is not None else build_default_column_blocks()
    for tag, payload in blocks:
        chunks.append(pack_tlv(tag, payload))

    # 3. Track blocks (`otrk` -> `ptrk`), deduplicated while preserving insertion order
    seen: set[str] = set()
    for track in tracks:
        if track not in seen:
            seen.add(track)
            chunks.append(build_otrk_frame(track))

    binary_payload = b"".join(chunks)

    # Atomic write via temporary sibling file
    tmp_path = path.with_suffix(".crate.tmp")
    tmp_path.write_bytes(binary_payload)
    tmp_path.replace(path)

    return path


def add_tracks_to_crate(
    crate_path: str | Path,
    track_paths: List[str | Path],
) -> Tuple[Path, int]:
    """
    Create or update a single Serato `.crate` file by appending one or more tracks
    (deduplicated) while preserving any existing tracks and crate metadata.

    Returns (resolved_crate_path, total_tracks_in_crate).
    """
    path = Path(crate_path).expanduser()
    if path.exists():
        parsed = read_crate_file(path)
        version = parsed.version
        existing_tracks = parsed.tracks
        preserved_blocks = parsed.preserved_tlv_blocks
    else:
        version = SERATO_CRATE_VERSION
        existing_tracks = []
        preserved_blocks = build_default_column_blocks()

    merged_tracks = list(existing_tracks)
    existing_set = set(existing_tracks)

    for tp in track_paths:
        norm_path = normalize_serato_track_path(tp)
        if norm_path not in existing_set:
            existing_set.add(norm_path)
            merged_tracks.append(norm_path)

    written_path = write_crate_file(
        crate_path=path,
        tracks=merged_tracks,
        version=version,
        preserved_tlv_blocks=preserved_blocks,
    )
    return written_path, len(merged_tracks)


def remove_track_from_crate(
    crate_path: str | Path,
    filepath: str | Path,
) -> Optional[int]:
    """
    Remove a track (by local POSIX path or streaming URI) from an existing `.crate` file.
    If the crate becomes empty, delete the file so obsolete empty crates don't clutter Serato.
    Returns the remaining track count, or None if the crate did not exist.
    """
    path = Path(crate_path).expanduser()
    if not path.is_file():
        return None
    try:
        parsed = read_crate_file(path)
        norm_old = normalize_serato_track_path(filepath)
        remaining = [t for t in parsed.tracks if t != norm_old and t != str(filepath)]
        if len(remaining) == len(parsed.tracks):
            return len(parsed.tracks)
        if remaining:
            write_crate_file(
                crate_path=path,
                tracks=remaining,
                version=parsed.version,
                preserved_tlv_blocks=parsed.preserved_tlv_blocks,
            )
            return len(remaining)
        else:
            path.unlink(missing_ok=True)
            return 0
    except Exception:
        return None


def update_genre_crates(
    filepath: str | Path,
    primary_genre: str,
    subgenre: str,
    subcrates_dir: str | Path = DEFAULT_SERATO_SUBCRATES_DIR,
) -> CrateBuildResult:
    """
    Generate or update both the Parent Genre crate and Nested Sub-Genre crate:
    - `[subcrates_dir]/[Primary Genre].crate`
    - `[subcrates_dir]/[Primary Genre]%%[Sub-Genre].crate`
    """
    if not primary_genre or not primary_genre.strip():
        return CrateBuildResult(
            parent_crate_path=Path(""),
            subgenre_crate_path=Path(""),
            encoded_track_path=normalize_serato_track_path(filepath),
            parent_track_count=0,
            subgenre_track_count=0,
        )

    safe_genre = sanitize_folder_name(primary_genre)
    safe_subgenre = sanitize_folder_name(subgenre) if subgenre and subgenre.strip() else ""
    target_dir = Path(subcrates_dir).expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    encoded_track_path = normalize_serato_track_path(filepath)

    parent_crate_path = target_dir / f"{safe_genre}.crate"
    parent_written, parent_count = add_tracks_to_crate(parent_crate_path, [filepath])

    if safe_subgenre:
        subgenre_crate_name = f"{safe_genre}{SERATO_NESTED_DELIMITER}{safe_subgenre}.crate"
        subgenre_crate_path = target_dir / subgenre_crate_name
        subgenre_written, subgenre_count = add_tracks_to_crate(subgenre_crate_path, [filepath])

        # Ensure this track is removed from any sibling subcrates of this primary genre
        for candidate in target_dir.glob(f"{safe_genre}{SERATO_NESTED_DELIMITER}*.crate"):
            if candidate.name != subgenre_crate_name:
                remove_track_from_crate(candidate, filepath)
    else:
        subgenre_written = parent_written
        subgenre_count = parent_count

    return CrateBuildResult(
        parent_crate_path=parent_written,
        subgenre_crate_path=subgenre_written,
        encoded_track_path=encoded_track_path,
        parent_track_count=parent_count,
        subgenre_track_count=subgenre_count,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CrateForge Serato Crate Builder — Build/update parent and %% nested .crate files."
    )
    parser.add_argument("filepath", help="Path to the routed audio file.")
    parser.add_argument("primary_genre", help="Primary Genre (e.g. 'House').")
    parser.add_argument("subgenre", help="Sub-Genre (e.g. 'Deep House').")
    parser.add_argument(
        "--subcrates-dir",
        default=str(DEFAULT_SERATO_SUBCRATES_DIR),
        help="Override target Serato Subcrates directory.",
    )
    args = parser.parse_args()

    res = update_genre_crates(
        filepath=args.filepath,
        primary_genre=args.primary_genre,
        subgenre=args.subgenre,
        subcrates_dir=args.subcrates_dir,
    )
    print(f"[CrateForge Serato Builder] Encoded Track: {res.encoded_track_path}")
    print(f"  Parent Crate  ({res.parent_track_count} tracks): {res.parent_crate_path}")
    print(f"  Subgenre Crate ({res.subgenre_track_count} tracks): {res.subgenre_crate_path}")


if __name__ == "__main__":
    main()
