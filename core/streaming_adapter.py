#!/usr/bin/env python3
"""
CrateForge Streaming Adapter — Tidal, Beatport, Beatsource & SoundCloud (`core/streaming_adapter.py`).

Responsibilities:
1. Directly read the user's real Serato DJ Pro streaming databases on macOS:
   - `~/Library/Application Support/Serato/Library/tidal.sqlite`
   - `~/Library/Application Support/Serato/Library/beatport.sqlite`
   - `~/Library/Application Support/Serato/Library/beatsource.sqlite`
   - `~/Library/Application Support/Serato/Library/soundcloud.sqlite`
   and Serato's analyzed track XML files in `~/Music/_Serato_/Metadata/<Provider>/*.xml`.
2. Classify & update `Genre / Sub-Genre` for streaming tracks across:
   - CrateForge's `db/library.db` (with 80-D acoustic + semantic vector embeddings for AI Set Builder)
   - Serato's `<provider>.sqlite` (`asset.genre = "[Primary Genre] / [Sub-Genre]"`)
   - Serato's `~/Music/_Serato_/Metadata/<Provider>/<track_id>.xml` (`<Genre>[Primary Genre] / [Sub-Genre]</Genre>`)
3. Build & sync Parent Crates and Nested Subcrates in BOTH:
   - Serato's `<provider>.sqlite` (`container` + `space_asset` + `container_asset` under `Serato Library root`)
   - `~/Music/_Serato_/Subcrates/[Genre].crate` and `[Genre]%%[Sub-Genre].crate`
"""

from __future__ import annotations

import re
import sqlite3
import subprocess
import time
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from core.file_router import sanitize_folder_name
from core.taxonomy import (
    CANONICAL_GENRE_TAXONOMY,
    DEFAULT_GENRE_TAXONOMY,
    format_serato_genre,
    normalize_genre_and_subgenre,
    prune_aliased_taxonomy,
)
from core.serato_crate import (
    DEFAULT_SERATO_SUBCRATES_DIR,
    SERATO_NESTED_DELIMITER,
    add_tracks_to_crate,
    remove_track_from_crate,
    update_genre_crates,
)
from db.database import (
    DEFAULT_DB_PATH,
    IndexedTrack,
    get_connection,
    list_all_tracks,
    list_genre_aliases,
    log_crate_export,
    resolve_genre_alias,
    upsert_track,
)
from db.vector_memory import normalize_camelot_key

StreamingProvider = Literal["tidal", "apple_music", "beatport", "beatsource", "soundcloud"]

SERATO_APP_SUPPORT_LIBRARY_DIR = (
    Path.home() / "Library" / "Application Support" / "Serato" / "Library"
)
SERATO_METADATA_DIR = Path.home() / "Music" / "_Serato_" / "Metadata"

PROVIDER_CONFIG: Dict[str, Dict[str, str]] = {
    "tidal": {
        "label": "TIDAL",
        "sqlite": "tidal.sqlite",
        "metadata_folder": "Tidal",
        "scheme": "streaming://tidal",
    },
    "apple_music": {
        "label": "Apple Music",
        "sqlite": "apple_music.sqlite",
        "metadata_folder": "AppleMusic",
        "scheme": "streaming://apple_music",
    },
    "beatport": {
        "label": "Beatport",
        "sqlite": "beatport.sqlite",
        "metadata_folder": "Beatport",
        "scheme": "streaming://beatport",
    },
    "beatsource": {
        "label": "Beatsource",
        "sqlite": "beatsource.sqlite",
        "metadata_folder": "Beatsource",
        "scheme": "streaming://beatsource",
    },
    "soundcloud": {
        "label": "SoundCloud",
        "sqlite": "soundcloud.sqlite",
        "metadata_folder": "SoundCloud",
        "scheme": "streaming://soundcloud",
    },
}

# Canonical Default Genre Taxonomy imported from core.taxonomy (20 primary genres)


def get_known_cf_genre_names(db_path: Path = DEFAULT_DB_PATH) -> set[str]:
    """Return all known CrateForge primary genre and sub-genre names for crate management."""
    names: set[str] = set()
    for g, subs in DEFAULT_GENRE_TAXONOMY.items():
        names.add(g.lower())
        names.add(sanitize_folder_name(g).lower())
        for s in subs:
            names.add(s.lower())
            names.add(sanitize_folder_name(s).lower())
    try:
        with get_connection(db_path) as conn:
            for row in conn.execute("SELECT DISTINCT genre, subgenre FROM tracks").fetchall():
                if row["genre"]:
                    names.add(row["genre"].lower())
                    names.add(sanitize_folder_name(row["genre"]).lower())
                if row["subgenre"]:
                    names.add(row["subgenre"].lower())
                    names.add(sanitize_folder_name(row["subgenre"]).lower())
            for row in conn.execute("SELECT DISTINCT crate_name FROM crate_exports").fetchall():
                cn = str(row["crate_name"])
                if " / " in cn:
                    p, s = cn.split(" / ", 1)
                    names.add(p.strip().lower())
                    names.add(s.strip().lower())
                    names.add(sanitize_folder_name(p).lower())
                    names.add(sanitize_folder_name(s).lower())
                else:
                    names.add(cn.strip().lower())
                    names.add(sanitize_folder_name(cn).lower())
    except Exception:
        pass
    return names


CURATED_STREAMING_CATALOG: List[Dict[str, Any]] = [
    {
        "provider": "beatport",
        "cloud_id": "beatport:19844210",
        "title": "Losing Control (Extended Club Mix)",
        "artist": "Odd Mob & OMNOM",
        "bpm": 128.0,
        "musical_key": "5A",
        "genre": "House",
        "subgenre": "Tech House",
    },
    {
        "provider": "tidal",
        "cloud_id": "tidal:341908211",
        "title": "7 Seconds (Keinemusik Kloud Edit)",
        "artist": "&ME, Rampa, Adam Port",
        "bpm": 122.0,
        "musical_key": "5A",
        "genre": "House",
        "subgenre": "Afro House",
    },
]


@dataclass
class StreamingIngestionReport:
    """Summary returned after ingesting streaming tracks and syncing hybrid crates."""

    ingested_count: int
    providers: List[str]
    synced_crates: List[str]
    tracks: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def clean_serato_display_name(raw_name: str) -> str:
    """
    Strip Serato's private-use trailing icon glyphs (e.g. `\\U00105e8a1`) from playlist names.
    """
    if not raw_name:
        return ""
    cleaned_chars: List[str] = []
    for ch in raw_name:
        code = ord(ch)
        if code >= 0xF0000 or unicodedata.category(ch) in ("Co", "Cn", "Cc"):
            continue
        cleaned_chars.append(ch)
    result = "".join(cleaned_chars).strip()
    # If Serato suffixed a trailing '1' directly after the private-use glyph, strip it cleanly
    if raw_name and any(ord(c) >= 0xF0000 for c in raw_name) and result.endswith("1"):
        result = result[:-1].strip()
    return result or raw_name.strip()


def extract_numeric_track_id(portable_id_or_cloud_id: str) -> str:
    """Extract the provider's raw track ID from `streaming://tidal/71931180` or `tidal:71931180`."""
    raw = str(portable_id_or_cloud_id).strip()
    if "/" in raw:
        raw = raw.rstrip("/").split("/")[-1]
    if ":" in raw:
        raw = raw.split(":")[-1]
    return raw.strip()


def format_streaming_uri(provider: str, cloud_id: str) -> str:
    """
    Construct a canonical Serato streaming identifier URI from provider + cloud_id.
    Supports both `streaming://tidal/<id>` (Serato 3.x native portable_id) and `<provider>://<id>`.
    """
    raw = str(cloud_id).strip()
    if raw.startswith("streaming://"):
        return raw
    clean_provider = provider.strip().lower()
    track_id = extract_numeric_track_id(raw)
    return f"streaming://{clean_provider}/{track_id}"


def classify_streaming_track(
    artist: str,
    title: str,
    existing_genre: str = "",
    bpm: Optional[float] = None,
    playlist_name: str = "",
    aliases: Optional[List[Dict[str, Any]]] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[str, str]:
    """
    Classify a streaming track into canonical `(primary_genre, subgenre)` within the
    active taxonomy using artist, title, existing genre tag, playlist context, BPM, and `genre_aliases`.
    """
    eff_aliases = aliases if aliases is not None else (list_genre_aliases(db_path=db_path) if db_path is not None else [])
    g, sg = _classify_streaming_track_core(
        artist=artist,
        title=title,
        existing_genre=existing_genre,
        bpm=bpm,
        playlist_name=playlist_name,
        aliases=eff_aliases,
    )
    if eff_aliases:
        g, sg = resolve_genre_alias(g, sg, aliases=eff_aliases)
    return g, sg


def _classify_streaming_track_core(
    artist: str,
    title: str,
    existing_genre: str = "",
    bpm: Optional[float] = None,
    playlist_name: str = "",
    aliases: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, str]:
    raw_existing = (existing_genre or "").strip()
    if raw_existing and ("/" in raw_existing or " - " in raw_existing):
        first_low = re.split(r"\s*(?:/|-)\s*", raw_existing, maxsplit=1)[0].strip().lower()
        if first_low not in {"oldies soul", "140", "trap"}:
            return normalize_genre_and_subgenre(raw_existing, "", CANONICAL_GENRE_TAXONOMY, aliases=aliases)

    combined = f"{artist} {title} {existing_genre} {playlist_name}".lower()
    b = bpm or 0.0

    # 1. Afro (Amapiano, Afrobeats, Afro-House, Baile Funk)
    if any(
        k in combined
        for k in (
            "amapiano",
            "kelvin momo",
            "kabza",
            "maphorisa",
            "tyla",
            "skroef28",
            "acutedose",
            "soweto",
        )
    ):
        return "Afro", "Amapiano & Log Drum Grooves"
    if any(
        k in combined
        for k in ("afrobeats", "afro-pop", "afropop", "burna boy", "wizkid", "davido", "rema", "asake", "tems", "ayra")
    ):
        return "Afro", "Afrobeats & Afro-Pop"
    if any(k in combined for k in ("baile funk", "funk carioca")):
        return "Afro", "Baile Funk & Global Percussion"

    # 2. Electronic (Drum & Bass, UK Garage, Jersey Club, EDM, Dubstep, Trance)
    if any(k in combined for k in ("dnb", "drum & bass", "drum and bass", "jungle", "chase & status", "calibre")) or b >= 160:
        if "jungle" in combined:
            return "Electronic", "Jungle"
        if "liquid" in combined:
            return "Electronic", "Liquid"
        return "Electronic", "Drum & Bass (Liquid, Jungle & Jump-Up)"
    if any(k in combined for k in ("uk garage", "2-step", "2 step", "bassline", "speed garage")):
        return "Electronic", "UK Garage & 2-Step"
    if any(k in combined for k in ("jersey club", "baltimore club", "bmore", "juke", "footwork")):
        return "Electronic", "Bmore, Jersey Club & Juke"
    if any(k in combined for k in ("dubstep", "future bass", "electro")):
        return "Electronic", "Electro, Dubstep & Future Bass"
    if any(k in combined for k in ("trance", "progressive trance", "anjunabeats")):
        return "Electronic", "Trance & Progressive"
    if any(k in combined for k in ("edm", "festival", "mainstage")):
        return "Electronic", "EDM & Festival Mainstage"

    # 3. Techno
    if any(k in combined for k in ("detroit techno", "classic techno", "underground resistance", "juan atkins", "derrick may")):
        return "Techno", "Detroit & Classic Techno"
    if any(k in combined for k in ("melodic techno", "afterlife", "anyma", "tale of us")):
        return "Techno", "Peak-Time & Melodic Techno"
    if any(k in combined for k in ("acid techno", "303", "charlotte de witte")):
        return "Techno", "Acid"
    if "techno" in combined:
        return "Techno", "Peak-Time & Melodic Techno"

    # 4. Disco
    if any(
        k in combined
        for k in (
            "nu-disco",
            "nu disco",
            "jay vegas",
            "purple disco",
            "dave lee",
            "joey negro",
            "chromeo",
        )
    ):
        return "Disco", "Nu-Disco & Edits"
    if any(k in combined for k in ("boogie", "post-disco")):
        return "Disco", "80s Boogie & Post-Disco"
    if "disco" in combined:
        return "Disco", "70s Classic Disco"

    # 5. Funk / Soul
    if any(
        k in combined
        for k in (
            "oldies soul",
            "motown",
            "oldies",
            "temptations",
            "four tops",
            "supremes",
            "marvin gaye",
            "stevie wonder",
        )
    ):
        return "Funk / Soul", "Motown & Oldies"
    if any(
        k in combined
        for k in (
            "classic soul",
            "funkadelic",
            "kool & the gang",
            "earth, wind",
            "chaka khan",
            "chic",
            "sister sledge",
            "al green",
            "aretha",
            "isley brothers",
            "luther vandross",
            "anita baker",
        )
    ):
        return "Funk / Soul", "Classic Soul & 70s Funk"

    # 6. Dancehall / Reggae / Latin
    if any(k in combined for k in ("dancehall", "bashment", "vybz kartel", "popcaan", "shabba", "bounty killer")):
        if "90s" in combined or "classic" in combined or "shabba" in combined:
            return "Dancehall", "Classic & 90s Dancehall"
        return "Dancehall", "Modern Dancehall & Bashment"
    if any(k in combined for k in ("reggae", "roots", "lovers rock", "bob marley", "berenice", "beres hammond")):
        if "lovers" in combined or "beres" in combined:
            return "Reggae", "Lovers Rock & Reggae Fusion"
        return "Reggae", "Roots Reggae & Dub"
    if any(k in combined for k in ("reggaeton", "bad bunny", "daddy yankee", "salsa", "bachata", "mambo", "moombahton")):
        if any(k in combined for k in ("salsa", "bachata", "mambo")):
            return "Latin", "Salsa, Bachata & Mambo"
        if "moombahton" in combined:
            return "Latin", "Moombahton & Latin Club"
        return "Latin", "Reggaeton & Urbano"

    # 7. House & Sub-Genres
    if any(
        k in combined
        for k in (
            "afro house",
            "keinemusik",
            "&me",
            "rampa",
            "adam port",
            "black coffee",
            "caiiro",
            "enoo napa",
        )
    ):
        return "Afro", "Afro House"
    if any(
        k in combined
        for k in (
            "soulful house",
            "louie vega",
            "masters at work",
            "kerri chandler",
            "defected",
            "glitterbox",
            "jazz house",
            "funk house",
            "st germain",
            "chaos in the cbd",
            "berlioz",
        )
    ):
        return "House", "Soulful, Deep & Jazzy House"
    if any(
        k in combined
        for k in ("classic house", "chicago house", "frankie knuckles", "larry heard", "marshall jefferson", "robin s", "crystal waters")
    ):
        return "House", "Classic 80s/90s House & Club"
    if any(
        k in combined
        for k in ("tech house", "dom dolla", "john summit", "fisher", "odd mob", "chris lake", "mk")
    ):
        return "House", "Tech House"
    if "house" in combined or "kaytranada" in combined or (118 <= b <= 130 and any(k in combined for k in ("club", "extended", "dub", "edit", "remix"))):
        return "House", "Deep House"

    # 8. R&B
    if any(
        k in combined
        for k in (
            "neo-soul",
            "neo soul",
            "cleo sol",
            "erykah badu",
            "d'angelo",
            "d’angelo",
            "jill scott",
            "lauryn hill",
            "sault",
            "musiq soulchild",
            "india.arie",
            "maxwell",
        )
    ):
        return "R&B", "Neo-Soul & Modern Moods"
    if any(
        k in combined
        for k in (
            "90s r&b",
            "1990's r&b",
            "r&b classics",
            "new jack swing",
            "tlc",
            "jodeci",
            "swv",
            "boyz ii men",
            "aaliyah",
            "mary j",
            "brandy",
            "monica",
            "tony! toni!",
            "usher",
            "112",
            "faith evans",
        )
    ):
        return "R&B", "90s R&B & New Jack Swing"
    if any(
        k in combined
        for k in (
            "r&b",
            "rnb",
            "sza",
            "summer walker",
            "brent faiyaz",
            "h.e.r.",
            "daniel caesar",
            "snoh aalegra",
            "givēon",
            "giveon",
            "chris brown",
            "kehlani",
            "wine after work",
            "cafe vibes",
        )
    ):
        return "R&B", "Contemporary & Mainstream R&B"

    # 9. Hip-Hop
    if any(
        k in combined
        for k in (
            "hip-hop classics",
            "90s hip-hop",
            "notorious b.i.g",
            "tupac",
            "2pac",
            "nas",
            "jay-z",
            "wu-tang",
            "a tribe called quest",
            "outkast",
            "dmx",
            "snoop dogg",
            "dr. dre",
            "mobb deep",
            "ll cool j",
        )
    ):
        return "Hip-Hop", "Golden Era & 90s Hip-Hop"
    if any(
        k in combined
        for k in (
            "hip-hop",
            "hip hop",
            "rap",
            "trap",
            "drake",
            "kendrick",
            "j. cole",
            "future",
            "travis scott",
            "50 cent",
            "lil wayne",
            "kanye",
            "larry june",
            "gunna",
            "kodak black",
            "doechii",
        )
    ):
        if b > 0 and b < 98:
            return "Hip-Hop", "Trap / Club Rap"
        return "Hip-Hop", "Mainstream & Contemporary Rap"

    # 10. Pop / Open Format / Defaults by BPM
    if 118 <= b <= 130:
        return "House", "Deep House"
    if 100 <= b < 118:
        return "Disco", "Nu-Disco & Edits"
    if 60 <= b < 100:
        return "R&B", "Contemporary & Mainstream R&B"

    return "House", "Deep House"


def read_serato_xml_metadata(provider: str, track_id: str) -> Dict[str, Any]:
    """Read `<BPM>`, `<Key>`, and `<Genre>` from `~/Music/_Serato_/Metadata/<Provider>/<id>.xml`."""
    cfg = PROVIDER_CONFIG.get(provider.lower())
    if not cfg:
        return {}
    xml_path = SERATO_METADATA_DIR / cfg["metadata_folder"] / f"{track_id}.xml"
    if not xml_path.is_file():
        return {}
    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()
        out: Dict[str, Any] = {}
        bpm_el = root.find("BPM")
        if bpm_el is not None and bpm_el.text:
            try:
                out["bpm"] = round(float(bpm_el.text.strip()), 1)
            except ValueError:
                pass
        key_el = root.find("Key")
        if key_el is not None and key_el.text:
            out["key"] = key_el.text.strip()
        genre_el = root.find("Genre")
        if genre_el is not None and genre_el.text:
            out["genre"] = genre_el.text.strip()
        return out
    except Exception:
        return {}


def write_serato_streaming_xml_genre(
    provider: str,
    track_id_or_uri: str,
    primary_genre: str,
    subgenre: str,
) -> Optional[Path]:
    """
    Write `<Genre>[Primary Genre] / [Sub-Genre]</Genre>` into
    `~/Music/_Serato_/Metadata/<Provider>/<track_id>.xml` while preserving all
    other Serato tags (`<BPM>`, `<BeatGrid>`, `<Markers>`, `<AutoGain>`, `<Key>`).
    """
    cfg = PROVIDER_CONFIG.get(provider.lower())
    if not cfg:
        return None
    track_id = extract_numeric_track_id(track_id_or_uri)
    if not track_id:
        return None

    folder = SERATO_METADATA_DIR / cfg["metadata_folder"]
    folder.mkdir(parents=True, exist_ok=True)
    xml_path = folder / f"{track_id}.xml"
    combined_genre = format_serato_genre(primary_genre, subgenre)

    if xml_path.is_file():
        raw_text = xml_path.read_text(encoding="utf-8", errors="ignore")
        if "<Genre/>" in raw_text:
            updated = raw_text.replace("<Genre/>", f"<Genre>{combined_genre}</Genre>", 1)
        elif "<Genre>" in raw_text and "</Genre>" in raw_text:
            updated = re.sub(
                r"<Genre>.*?</Genre>",
                f"<Genre>{combined_genre}</Genre>",
                raw_text,
                count=1,
                flags=re.DOTALL,
            )
        elif "</SSLMetadata>" in raw_text:
            updated = raw_text.replace(
                "</SSLMetadata>",
                f"    <Genre>{combined_genre}</Genre>\n</SSLMetadata>",
                1,
            )
        else:
            updated = raw_text
        xml_path.write_text(updated, encoding="utf-8")
    else:
        xml_content = f"<SSLMetadata>\n    <Genre>{combined_genre}</Genre>\n</SSLMetadata>\n"
        xml_path.write_text(xml_content, encoding="utf-8")

    return xml_path


def connect_serato_sqlite(path: Path, timeout: float = 10.0) -> sqlite3.Connection:
    """Open a Serato SQLite database with FK cascading and Serato trigger UDFs enabled."""
    conn = sqlite3.connect(str(path), timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.create_function("serato_str_norm", 1, lambda s: s.lower() if s else "")
    conn.create_function("serato_raw_key_string_to_key_type", 1, lambda k: 0)
    return conn


def sync_track_to_serato_provider_sqlite(
    provider: str,
    portable_id: str,
    primary_genre: str,
    subgenre: str,
) -> bool:
    """
    Update `<provider>.sqlite` in `~/Library/Application Support/Serato/Library/`:
    1. Sets `asset.genre = "[Primary Genre] / [Sub-Genre]"` for `portable_id`.
    2. Ensures the Parent Crate (`[Primary Genre]`) and Nested Subcrate (`[Sub-Genre]`
       under `[Primary Genre]`) exist under `Serato Library root` (`space_id = 3`).
    3. Adds the streaming track into both the Parent Crate and Nested Subcrate in
       `container_asset` so Serato DJ Pro immediately displays the updated genre and
       nested crate membership.
    """
    cfg = PROVIDER_CONFIG.get(provider.lower())
    if not cfg:
        return False
    sqlite_path = SERATO_APP_SUPPORT_LIBRARY_DIR / cfg["sqlite"]
    if not sqlite_path.is_file():
        return False

    combined_genre = format_serato_genre(primary_genre, subgenre)
    safe_parent = sanitize_folder_name(primary_genre)
    safe_sub = sanitize_folder_name(subgenre)
    now_ts = int(time.time())

    try:
        conn = connect_serato_sqlite(sqlite_path, timeout=5.0)
        with conn:
            conn.execute("UPDATE serato SET revision = revision + 1")
            rev_row = conn.execute("SELECT revision FROM serato").fetchone()
            rev = int(rev_row["revision"]) if rev_row else 1

            asset_row = conn.execute(
                "SELECT id FROM asset WHERE portable_id = ? LIMIT 1",
                (portable_id,),
            ).fetchone()
            if not asset_row:
                return False
            asset_id = int(asset_row["id"])

            # 1. Update asset.genre in <provider>.sqlite
            conn.execute(
                "UPDATE asset SET genre = ?, revision = ?, time_modified = ? WHERE id = ?",
                (combined_genre, rev, now_ts, asset_id),
            )

            # 2. Locate 'Serato Library root' container (space_id = 3)
            root_row = conn.execute(
                "SELECT id, space_id FROM container WHERE name = 'Serato Library root' AND parent_id = 0 LIMIT 1"
            ).fetchone()
            if not root_row:
                return True
            lib_root_id = int(root_row["id"])
            lib_space_id = int(root_row["space_id"] or 3)

            # 3. Ensure Parent Crate container exists under Serato Library root
            parent_row = conn.execute(
                "SELECT id FROM container WHERE parent_id = ? AND LOWER(name) = LOWER(?) AND type = 1 LIMIT 1",
                (lib_root_id, safe_parent),
            ).fetchone()
            if parent_row:
                parent_cid = int(parent_row["id"])
                conn.execute(
                    "UPDATE container SET expanded = 1, revision = ? WHERE id = ?",
                    (rev, parent_cid),
                )
            else:
                max_order = (
                    conn.execute(
                        "SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = ?",
                        (lib_root_id,),
                    ).fetchone()[0]
                    or 0
                )
                cur = conn.execute(
                    """
                    INSERT INTO container (revision, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                    VALUES (?, ?, ?, 1, ?, ?, ?, 1, '')
                    """,
                    (rev, lib_root_id, safe_parent, int(max_order) + 1, lib_space_id, now_ts),
                )
                parent_cid = int(cur.lastrowid)

            # 4. Ensure Nested Subcrate container exists under Parent Crate
            sub_row = conn.execute(
                "SELECT id FROM container WHERE parent_id = ? AND LOWER(name) = LOWER(?) AND type = 1 LIMIT 1",
                (parent_cid, safe_sub),
            ).fetchone()
            if sub_row:
                sub_cid = int(sub_row["id"])
            else:
                max_sub_order = (
                    conn.execute(
                        "SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = ?",
                        (parent_cid,),
                    ).fetchone()[0]
                    or 0
                )
                cur = conn.execute(
                    """
                    INSERT INTO container (revision, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                    VALUES (?, ?, ?, 1, ?, ?, ?, 0, '')
                    """,
                    (rev, parent_cid, safe_sub, int(max_sub_order) + 1, lib_space_id, now_ts),
                )
                sub_cid = int(cur.lastrowid)

            # 5. Ensure space_asset exists for (asset_id, lib_space_id)
            sa_row = conn.execute(
                "SELECT id FROM space_asset WHERE asset_id = ? AND space_id = ? LIMIT 1",
                (asset_id, lib_space_id),
            ).fetchone()
            if sa_row:
                sa_id = int(sa_row["id"])
            else:
                cur = conn.execute(
                    "INSERT INTO space_asset (asset_id, space_id, revision) VALUES (?, ?, ?)",
                    (asset_id, lib_space_id, rev),
                )
                sa_id = int(cur.lastrowid)

            # 6. Clean stale container_asset links so this track is never in multiple subcrates!
            # (a) Remove sa_id from any sibling subcrates under parent_cid (id != sub_cid)
            conn.execute(
                """
                DELETE FROM container_asset 
                WHERE space_asset_id = ? 
                  AND container_id IN (
                      SELECT id FROM container WHERE parent_id = ? AND id != ?
                  )
                """,
                (sa_id, parent_cid, sub_cid),
            )

            # (b) Remove sa_id from any other CrateForge parent crates and their subcrates under Serato Library root
            cf_names = get_known_cf_genre_names()
            other_parent_rows = conn.execute(
                "SELECT id, name FROM container WHERE parent_id = ? AND id != ? AND type = 1",
                (lib_root_id, parent_cid),
            ).fetchall()
            other_cf_parents = [
                int(r["id"])
                for r in other_parent_rows
                if r["name"]
                and (
                    r["name"].strip().lower() in cf_names
                    or sanitize_folder_name(r["name"]).lower() in cf_names
                )
            ]
            if other_cf_parents:
                p_holders = ",".join("?" * len(other_cf_parents))
                conn.execute(
                    f"""
                    DELETE FROM container_asset 
                    WHERE space_asset_id = ? 
                      AND (
                          container_id IN ({p_holders})
                          OR container_id IN (
                              SELECT id FROM container WHERE parent_id IN ({p_holders})
                          )
                      )
                    """,
                    [sa_id] + other_cf_parents + other_cf_parents,
                )

            # (c) Prune any empty sibling subcrates under parent_cid that now have 0 tracks
            conn.execute(
                """
                DELETE FROM container 
                WHERE parent_id = ? 
                  AND id != ? 
                  AND id NOT IN (SELECT DISTINCT container_id FROM container_asset)
                  AND id NOT IN (SELECT DISTINCT parent_id FROM container WHERE parent_id IS NOT NULL AND parent_id != 0)
                """,
                (parent_cid, sub_cid),
            )
            # Prune empty parent crates under lib_root_id that have 0 tracks and 0 child subcrates
            if other_cf_parents:
                conn.execute(
                    f"""
                    DELETE FROM container 
                    WHERE id IN ({p_holders})
                      AND id NOT IN (SELECT DISTINCT container_id FROM container_asset)
                      AND id NOT IN (SELECT DISTINCT parent_id FROM container WHERE parent_id IS NOT NULL AND parent_id != 0)
                    """,
                    other_cf_parents,
                )

            # 7. Link space_asset into both Parent Crate and Nested Subcrate
            ext_ca_map: Dict[int, int] = {}
            for target_cid in (parent_cid, sub_cid):
                existing_link = conn.execute(
                    "SELECT id FROM container_asset WHERE container_id = ? AND space_asset_id = ? LIMIT 1",
                    (target_cid, sa_id),
                ).fetchone()
                if not existing_link:
                    next_order = (
                        conn.execute(
                            "SELECT COALESCE(MAX(list_order), 0) FROM container_asset WHERE container_id = ?",
                            (target_cid,),
                        ).fetchone()[0]
                        or 0
                    )
                    cur_ca = conn.execute(
                        """
                        INSERT INTO container_asset (revision, container_id, space_asset_id, list_order, time_added)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (rev, target_cid, sa_id, int(next_order) + 1, now_ts),
                    )
                    ext_ca_map[target_cid] = int(cur_ca.lastrowid)
                else:
                    ext_ca_map[target_cid] = int(existing_link["id"])
        conn.close()

        # Update Serato DJ Pro's primary library database (master.sqlite)
        sync_streaming_track_to_serato_master(
            portable_id=portable_id,
            primary_genre=primary_genre,
            subgenre=subgenre,
            ext_parent_cid=parent_cid,
            ext_sub_cid=sub_cid,
            ext_parent_ca_id=ext_ca_map.get(parent_cid),
            ext_sub_ca_id=ext_ca_map.get(sub_cid),
        )

        return True
    except Exception as e:
        print(f"[streaming_adapter] provider sync failed: {e}")
        return False


def sync_streaming_track_to_serato_master(
    portable_id: str,
    primary_genre: str,
    subgenre: str,
    ext_parent_cid: Optional[int] = None,
    ext_sub_cid: Optional[int] = None,
    ext_parent_ca_id: Optional[int] = None,
    ext_sub_ca_id: Optional[int] = None,
) -> bool:
    """
    Ensure the streaming track is linked into Serato DJ Pro's primary library
    database (`~/Library/Application Support/Serato/Library/master.sqlite`) under:
      - Parent crate: `[Primary Genre]`
      - Nested subcrate: `[Sub-Genre]`
    This allows Serato DJ Pro to display local tracks AND streaming tracks
    side-by-side in the same crate!
    """
    master_sqlite = SERATO_APP_SUPPORT_LIBRARY_DIR / "master.sqlite"
    if not master_sqlite.is_file():
        return False

    safe_parent = sanitize_folder_name(primary_genre)
    safe_sub = sanitize_folder_name(subgenre)
    combined_genre = format_serato_genre(primary_genre, subgenre)
    now_ts = int(time.time())

    try:
        mconn = connect_serato_sqlite(master_sqlite, timeout=5.0)

        with mconn:
            # Clean any invalid 0 external container mapping and ensure Tidal root points to container 8
            mconn.execute("DELETE FROM location_container WHERE external_container_id = 0")
            mconn.execute("UPDATE location_container SET container_id = 8 WHERE location_id = 5 AND external_container_id = 98")

            # 1. Locate asset in master.sqlite
            a_row = mconn.execute(
                "SELECT id, location_id FROM asset WHERE portable_id = ? OR file_name = ? LIMIT 1",
                (portable_id, portable_id),
            ).fetchone()
            if not a_row:
                mconn.close()
                return False

            asset_id = int(a_row["id"])
            location_id = int(a_row["location_id"] or 5)

            # Update asset genre and timestamp in master.sqlite
            mconn.execute(
                "UPDATE asset SET genre = ?, time_modified = ? WHERE id = ?",
                (combined_genre, now_ts, asset_id),
            )

            # 2. Locate or create parent and subcrate in master.sqlite container table
            master_root_id = 8

            # (a) Parent container
            p_row = mconn.execute(
                "SELECT id FROM container WHERE parent_id = ? AND LOWER(name) = LOWER(?) AND type = 1 LIMIT 1",
                (master_root_id, safe_parent),
            ).fetchone()
            if p_row:
                master_parent_cid = int(p_row["id"])
                mconn.execute("UPDATE container SET expanded = 1 WHERE id = ?", (master_parent_cid,))
            else:
                max_order = (
                    mconn.execute(
                        "SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = ?",
                        (master_root_id,),
                    ).fetchone()[0]
                    or 0
                )
                cur = mconn.execute(
                    """
                    INSERT INTO container (parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                    VALUES (?, ?, 1, ?, 8, ?, 1, '')
                    """,
                    (master_root_id, safe_parent, int(max_order) + 1, now_ts),
                )
                master_parent_cid = int(cur.lastrowid)

            # (b) Sub-genre container
            s_row = mconn.execute(
                "SELECT id FROM container WHERE parent_id = ? AND LOWER(name) = LOWER(?) AND type = 1 LIMIT 1",
                (master_parent_cid, safe_sub),
            ).fetchone()
            if s_row:
                master_sub_cid = int(s_row["id"])
                mconn.execute("UPDATE container SET expanded = 1 WHERE id = ?", (master_sub_cid,))
            else:
                max_sub_order = (
                    mconn.execute(
                        "SELECT COALESCE(MAX(list_order), 0) FROM container WHERE parent_id = ?",
                        (master_parent_cid,),
                    ).fetchone()[0]
                    or 0
                )
                cur = mconn.execute(
                    """
                    INSERT INTO container (parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                    VALUES (?, ?, 1, ?, 8, ?, 1, '')
                    """,
                    (master_parent_cid, safe_sub, int(max_sub_order) + 1, now_ts),
                )
                master_sub_cid = int(cur.lastrowid)

            # 3. Ensure space_asset exists (space_id = 8 for library space)
            sa_row = mconn.execute(
                "SELECT id FROM space_asset WHERE asset_id = ? AND space_id = 8 LIMIT 1",
                (asset_id,),
            ).fetchone()
            if sa_row:
                master_sa_id = int(sa_row["id"])
            else:
                cur = mconn.execute(
                    "INSERT INTO space_asset (asset_id, space_id) VALUES (?, 8)",
                    (asset_id,),
                )
                master_sa_id = int(cur.lastrowid)

            # 4. Ensure location_container exists for both parent and sub container
            targets = [
                (master_parent_cid, ext_parent_cid, ext_parent_ca_id),
                (master_sub_cid, ext_sub_cid, ext_sub_ca_id),
            ]
            target_lcs: List[Tuple[int, Optional[int]]] = []
            for cid, ext_cid, ext_ca_id in targets:
                lc_row = mconn.execute(
                    "SELECT id, external_container_id FROM location_container WHERE container_id = ? AND location_id = ? LIMIT 1",
                    (cid, location_id),
                ).fetchone()
                if not lc_row and ext_cid is not None:
                    # Guard against UNIQUE(external_container_id, location_id) when a container was recreated or merged
                    ext_row = mconn.execute(
                        "SELECT id, container_id, external_container_id FROM location_container WHERE location_id = ? AND external_container_id = ? LIMIT 1",
                        (location_id, ext_cid),
                    ).fetchone()
                    if ext_row:
                        mconn.execute(
                            "UPDATE location_container SET container_id = ? WHERE id = ?",
                            (cid, int(ext_row["id"])),
                        )
                        lc_row = ext_row
                if lc_row:
                    lc_id = int(lc_row["id"])
                    if ext_cid and lc_row["external_container_id"] != ext_cid:
                        conflict = mconn.execute(
                            "SELECT id FROM location_container WHERE location_id = ? AND external_container_id = ? AND id != ? LIMIT 1",
                            (location_id, ext_cid, lc_id),
                        ).fetchone()
                        if not conflict:
                            mconn.execute("UPDATE location_container SET external_container_id = ? WHERE id = ?", (ext_cid, lc_id))
                    target_lcs.append((lc_id, ext_ca_id))
                else:
                    cur = mconn.execute(
                        "INSERT INTO location_container (container_id, location_id, external_container_id) VALUES (?, ?, ?)",
                        (cid, location_id, ext_cid),
                    )
                    target_lcs.append((int(cur.lastrowid), ext_ca_id))

            # 5. Clean up any stale container_asset links from other CrateForge subcrates in master.sqlite
            other_sub_lcs = [
                int(r["id"])
                for r in mconn.execute(
                    """
                    SELECT lc.id FROM location_container lc
                    JOIN container c ON c.id = lc.container_id
                    WHERE c.parent_id = ? AND c.id != ?
                    """,
                    (master_parent_cid, master_sub_cid),
                ).fetchall()
            ]
            if other_sub_lcs:
                placeholders = ",".join("?" * len(other_sub_lcs))
                mconn.execute(
                    f"DELETE FROM container_asset WHERE asset_id = ? AND location_container_id IN ({placeholders})",
                    [asset_id] + other_sub_lcs,
                )

            # 6. Insert container_asset links into both parent and sub location_containers
            for lc_id, ext_ca_id in target_lcs:
                existing = mconn.execute(
                    "SELECT id FROM container_asset WHERE asset_id = ? AND location_container_id = ? LIMIT 1",
                    (asset_id, lc_id),
                ).fetchone()
                if not existing:
                    next_order = (
                        mconn.execute(
                            "SELECT COALESCE(MAX(list_order), 0) FROM container_asset WHERE location_container_id = ?",
                            (lc_id,),
                        ).fetchone()[0]
                        or 0
                    )
                    mconn.execute(
                        """
                        INSERT INTO container_asset (asset_id, location_container_id, space_asset_id, external_container_asset_id, list_order, time_added)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (asset_id, lc_id, master_sa_id, ext_ca_id, int(next_order) + 1, now_ts),
                    )

            # 7. Notify Serato of container updates
            mconn.execute("INSERT OR IGNORE INTO updated_container (container_id) VALUES (?)", (master_parent_cid,))
            mconn.execute("INSERT OR IGNORE INTO updated_container (container_id) VALUES (?)", (master_sub_cid,))
            mconn.execute("UPDATE location SET revision = revision + 1 WHERE id = ?", (location_id,))

        mconn.close()
        return True
    except Exception as e:
        print(f"[streaming_adapter] master sync failed: {e}")
        return False


def list_serato_streaming_services() -> List[Dict[str, Any]]:
    """
    Inspect `~/Library/Application Support/Serato/Library/` for all connected
    streaming services (`tidal`, `apple_music`, `beatport`, `beatsource`, `soundcloud`).
    Strictly reads Serato's native streaming SQLite catalogs, never local audio caches.
    """
    services: List[Dict[str, Any]] = []
    for key, cfg in PROVIDER_CONFIG.items():
        sqlite_path = SERATO_APP_SUPPORT_LIBRARY_DIR / cfg["sqlite"]
        track_count = 0
        playlist_count = 0
        connected = sqlite_path.is_file()
        if connected:
            try:
                conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
                track_count = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM asset WHERE portable_id LIKE 'streaming://%'"
                    ).fetchone()[0]
                    or 0
                )
                playlist_count = int(
                    conn.execute(
                        """
                        SELECT COUNT(*) FROM container c
                        WHERE c.name NOT IN ('root', 'Serato Library root', 'Prepare root', 'Tidal root', 'Apple Music root', 'Beatport root', 'Beatsource root', 'SoundCloud root')
                        AND EXISTS (SELECT 1 FROM container_asset ca WHERE ca.container_id = c.id)
                        """
                    ).fetchone()[0]
                    or 0
                )
                conn.close()
            except Exception:
                pass

        services.append(
            {
                "provider": key,
                "label": cfg["label"],
                "connected": connected and track_count > 0,
                "track_count": track_count,
                "playlist_count": playlist_count,
                "sqlite_path": str(sqlite_path),
            }
        )
    return services


def list_serato_streaming_playlists(provider: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    List all existing playlists and saved crates from the user's Serato streaming databases
    (`tidal.sqlite`, `apple_music.sqlite`, `beatport.sqlite`, `beatsource.sqlite`, `soundcloud.sqlite`).
    Strictly reads Serato's native streaming databases.
    """
    providers = (
        [provider.lower()]
        if provider and provider.lower() in PROVIDER_CONFIG
        else list(PROVIDER_CONFIG.keys())
    )
    playlists: List[Dict[str, Any]] = []

    for prov in providers:
        cfg = PROVIDER_CONFIG[prov]
        sqlite_path = SERATO_APP_SUPPORT_LIBRARY_DIR / cfg["sqlite"]
        if not sqlite_path.is_file():
            continue
        try:
            conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT
                    c.id,
                    c.name,
                    c.portable_id,
                    c.space_id,
                    COUNT(ca.id) AS track_count
                FROM container c
                JOIN container_asset ca ON ca.container_id = c.id
                WHERE c.name NOT IN ('root', 'Serato Library root', 'Prepare root', 'Tidal root', 'Apple Music root', 'Beatport root', 'Beatsource root', 'SoundCloud root')
                GROUP BY c.id
                HAVING track_count > 0
                ORDER BY
                    CASE WHEN c.portable_id LIKE '%user_playlist%' OR c.portable_id LIKE '%favorite%' THEN 0 ELSE 1 END,
                    track_count DESC,
                    c.name ASC
                """
            ).fetchall()
            for r in rows:
                clean_name = clean_serato_display_name(r["name"] or "Untitled Playlist")
                pid = r["portable_id"] or ""
                is_user_playlist = (
                    "user_playlist" in pid
                    or "favorite" in pid
                    or pid == ""
                )
                playlists.append(
                    {
                        "provider": prov,
                        "provider_label": cfg["label"],
                        "container_id": int(r["id"]),
                        "name": clean_name,
                        "portable_id": pid,
                        "track_count": int(r["track_count"]),
                        "is_user_playlist": is_user_playlist,
                    }
                )
            conn.close()
        except Exception:
            continue

    return playlists


def fetch_serato_streaming_tracks(
    provider: str = "tidal",
    container_id: Optional[int] = None,
    search_query: Optional[str] = None,
    genre_filter: Optional[str] = None,
    status_filter: Optional[str] = None,
    limit: int = 15000,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> List[Dict[str, Any]]:
    """
    Fetch saved streaming tracks from `<provider>.sqlite` (for a specific playlist
    `container_id` or across all saved tracks for that provider), enrich with
    Serato XML metadata (`BPM`, `Key`), and compute CrateForge's proposed
    `Primary Genre / Sub-Genre` classification.
    Only queries Serato's native streaming catalog databases.
    """
    prov = provider.lower()
    cfg = PROVIDER_CONFIG.get(prov)
    if not cfg:
        return []

    # Check which streaming tracks are already imported into CrateForge's library.db
    existing_in_crateforge: Dict[str, IndexedTrack] = {}
    for t in list_all_tracks(db_path=db_path, source_type="streaming"):
        existing_in_crateforge[t.filepath] = t
    aliases = list_genre_aliases(db_path=db_path)

    sqlite_path = SERATO_APP_SUPPORT_LIBRARY_DIR / cfg["sqlite"]
    if not sqlite_path.is_file():
        return []

    playlist_name = ""
    tracks_out: List[Dict[str, Any]] = []

    try:
        conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row

        if container_id is not None:
            pl_row = conn.execute(
                "SELECT name FROM container WHERE id = ?", (int(container_id),)
            ).fetchone()
            if pl_row:
                playlist_name = clean_serato_display_name(pl_row["name"] or "")

        params: List[Any] = []
        search_clause = ""
        if search_query and search_query.strip():
            q = f"%{search_query.strip()}%"
            search_clause = "AND (a.artist LIKE ? OR a.name LIKE ? OR a.album LIKE ? OR a.genre LIKE ?)"
            params.extend([q, q, q, q])

        if container_id is not None:
            sql = f"""
                SELECT
                    a.id AS asset_id,
                    a.portable_id,
                    a.artist,
                    a.name AS title,
                    a.album,
                    a.genre,
                    a.bpm,
                    a.key,
                    a.year,
                    a.length_sec
                FROM container_asset ca
                JOIN space_asset sa ON sa.id = ca.space_asset_id
                JOIN asset a ON a.id = sa.asset_id
                WHERE ca.container_id = ?
                AND a.portable_id LIKE 'streaming://%'
                {search_clause}
                ORDER BY ca.list_order ASC, ca.id ASC
                LIMIT ?
            """
            query_params = [int(container_id), *params, int(limit)]
        else:
            sql = f"""
                SELECT
                    a.id AS asset_id,
                    a.portable_id,
                    a.artist,
                    a.name AS title,
                    a.album,
                    a.genre,
                    a.bpm,
                    a.key,
                    a.year,
                    a.length_sec
                FROM asset a
                WHERE a.portable_id LIKE 'streaming://%'
                AND a.name != ''
                {search_clause}
                ORDER BY a.time_added DESC, a.id DESC
                LIMIT ?
            """
            query_params = [*params, int(limit)]

        rows = conn.execute(sql, query_params).fetchall()
        conn.close()

        xml_reads_remaining = 40
        for r in rows:
            portable_id = str(r["portable_id"] or "")
            track_id = extract_numeric_track_id(portable_id)
            artist = str(r["artist"] or "Unknown Artist").strip()
            title = str(r["title"] or "Untitled").strip()
            album = str(r["album"] or "").strip()
            raw_genre = str(r["genre"] or "").strip()
            bpm = round(float(r["bpm"]), 1) if r["bpm"] else None
            key_val = str(r["key"] or "").strip() or None

            # Enrich from ~/Music/_Serato_/Metadata/<Provider>/<id>.xml if BPM is missing
            if bpm is None and xml_reads_remaining > 0:
                xml_reads_remaining -= 1
                xml_meta = read_serato_xml_metadata(prov, track_id)
                if xml_meta.get("bpm"):
                    bpm = xml_meta["bpm"]
                if key_val is None and xml_meta.get("key"):
                    key_val = xml_meta["key"]
                if not raw_genre and xml_meta.get("genre"):
                    raw_genre = xml_meta["genre"]

            camelot = normalize_camelot_key(key_val) or key_val

            indexed_tr = None
            if portable_id in existing_in_crateforge:
                indexed_tr = existing_in_crateforge[portable_id]
                prop_genre = indexed_tr.genre
                prop_subgenre = indexed_tr.subgenre
                already_imported = True
                crateforge_id = indexed_tr.id
            else:
                prop_genre, prop_subgenre = classify_streaming_track(
                    artist=artist,
                    title=title,
                    existing_genre=raw_genre,
                    bpm=bpm,
                    playlist_name=playlist_name,
                    aliases=aliases,
                )
                already_imported = False
                crateforge_id = None

            if status_filter == "labeled" and not already_imported:
                continue
            if status_filter == "unlabeled" and already_imported:
                continue
            if genre_filter and genre_filter != "ALL":
                g_match = (
                    prop_genre.lower() == genre_filter.lower()
                    or raw_genre.lower() == genre_filter.lower()
                    or (indexed_tr is not None and indexed_tr.genre.lower() == genre_filter.lower())
                )
                if not g_match:
                    continue

            tracks_out.append(
                {
                    "provider": prov,
                    "provider_label": cfg["label"],
                    "asset_id": int(r["asset_id"]),
                    "track_id": track_id,
                    "portable_id": portable_id,
                    "cloud_id": f"{prov}:{track_id}",
                    "artist": artist,
                    "title": title,
                    "album": album,
                    "bpm": bpm,
                    "musical_key": key_val,
                    "camelot_code": camelot,
                    "current_serato_genre": raw_genre,
                    "proposed_genre": prop_genre,
                    "proposed_subgenre": prop_subgenre,
                    "playlist_name": playlist_name,
                    "already_imported": already_imported,
                    "crateforge_track_id": crateforge_id,
                }
            )
    except Exception:
        return []

    return tracks_out

    try:
        conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row

        if container_id is not None:
            pl_row = conn.execute(
                "SELECT name FROM container WHERE id = ?", (int(container_id),)
            ).fetchone()
            if pl_row:
                playlist_name = clean_serato_display_name(pl_row["name"] or "")

        params: List[Any] = []
        search_clause = ""
        if search_query and search_query.strip():
            q = f"%{search_query.strip()}%"
            search_clause = "AND (a.artist LIKE ? OR a.name LIKE ? OR a.album LIKE ? OR a.genre LIKE ?)"
            params.extend([q, q, q, q])

        if container_id is not None:
            sql = f"""
                SELECT
                    a.id AS asset_id,
                    a.portable_id,
                    a.artist,
                    a.name AS title,
                    a.album,
                    a.genre,
                    a.bpm,
                    a.key,
                    a.year,
                    a.length_sec
                FROM container_asset ca
                JOIN space_asset sa ON sa.id = ca.space_asset_id
                JOIN asset a ON a.id = sa.asset_id
                WHERE ca.container_id = ?
                AND a.portable_id LIKE 'streaming://%'
                {search_clause}
                ORDER BY ca.list_order ASC, ca.id ASC
                LIMIT ?
            """
            query_params = [int(container_id), *params, int(limit)]
        else:
            sql = f"""
                SELECT
                    a.id AS asset_id,
                    a.portable_id,
                    a.artist,
                    a.name AS title,
                    a.album,
                    a.genre,
                    a.bpm,
                    a.key,
                    a.year,
                    a.length_sec
                FROM asset a
                WHERE a.portable_id LIKE 'streaming://%'
                AND a.name != ''
                {search_clause}
                ORDER BY a.time_added DESC, a.id DESC
                LIMIT ?
            """
            query_params = [*params, int(limit)]

        rows = conn.execute(sql, query_params).fetchall()
        conn.close()

        xml_reads_remaining = 40
        for r in rows:
            portable_id = str(r["portable_id"] or "")
            track_id = extract_numeric_track_id(portable_id)
            artist = str(r["artist"] or "Unknown Artist").strip()
            title = str(r["title"] or "Untitled").strip()
            album = str(r["album"] or "").strip()
            raw_genre = str(r["genre"] or "").strip()
            bpm = round(float(r["bpm"]), 1) if r["bpm"] else None
            key_val = str(r["key"] or "").strip() or None

            # Enrich from ~/Music/_Serato_/Metadata/<Provider>/<id>.xml if BPM is missing
            if bpm is None and xml_reads_remaining > 0:
                xml_reads_remaining -= 1
                xml_meta = read_serato_xml_metadata(prov, track_id)
                if xml_meta.get("bpm"):
                    bpm = xml_meta["bpm"]
                if key_val is None and xml_meta.get("key"):
                    key_val = xml_meta["key"]
                if not raw_genre and xml_meta.get("genre"):
                    raw_genre = xml_meta["genre"]

            camelot = normalize_camelot_key(key_val) or key_val

            indexed_tr = None
            if portable_id in existing_in_crateforge:
                indexed_tr = existing_in_crateforge[portable_id]
                prop_genre = indexed_tr.genre
                prop_subgenre = indexed_tr.subgenre
                already_imported = True
                crateforge_id = indexed_tr.id
            else:
                prop_genre, prop_subgenre = classify_streaming_track(
                    artist=artist,
                    title=title,
                    existing_genre=raw_genre,
                    bpm=bpm,
                    playlist_name=playlist_name,
                    aliases=aliases,
                )
                already_imported = False
                crateforge_id = None

            if status_filter == "labeled" and not already_imported:
                continue
            if status_filter == "unlabeled" and already_imported:
                continue
            if genre_filter and genre_filter != "ALL":
                g_match = (
                    prop_genre.lower() == genre_filter.lower()
                    or raw_genre.lower() == genre_filter.lower()
                    or (indexed_tr is not None and indexed_tr.genre.lower() == genre_filter.lower())
                )
                if not g_match:
                    continue

            tracks_out.append(
                {
                    "provider": prov,
                    "provider_label": cfg["label"],
                    "asset_id": int(r["asset_id"]),
                    "track_id": track_id,
                    "portable_id": portable_id,
                    "cloud_id": f"{prov}:{track_id}",
                    "artist": artist,
                    "title": title,
                    "album": album,
                    "bpm": bpm,
                    "musical_key": key_val,
                    "camelot_code": camelot,
                    "current_serato_genre": raw_genre,
                    "proposed_genre": prop_genre,
                    "proposed_subgenre": prop_subgenre,
                    "playlist_name": playlist_name,
                    "already_imported": already_imported,
                    "crateforge_track_id": crateforge_id,
                }
            )
    except Exception:
        return []

    return tracks_out


def ingest_streaming_track(
    provider: StreamingProvider,
    cloud_id: str,
    title: str,
    artist: str,
    genre: str,
    subgenre: str,
    bpm: Optional[float] = None,
    musical_key: Optional[str] = None,
    subcrates_dir: str | Path = DEFAULT_SERATO_SUBCRATES_DIR,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> Tuple[IndexedTrack, List[Path]]:
    """
    Ingest a single streaming track from Tidal, Beatport, Beatsource, or SoundCloud:
    1. Index into `db/library.db` with `source_type='streaming'` and `cloud_id`.
    2. Write `<Genre>[Primary Genre] / [Sub-Genre]</Genre>` into Serato's XML metadata
       and update `<provider>.sqlite` (`asset.genre` + `container` / `container_asset` crates).
    3. Append its streaming URI into `[Primary Genre].crate` and `[Primary Genre]%%[Sub-Genre].crate`
       and log both crates in `crate_exports`.
    """
    prov = provider.strip().lower()
    streaming_uri = format_streaming_uri(prov, cloud_id)
    track_id = extract_numeric_track_id(cloud_id)
    normalized_cloud_id = f"{prov}:{track_id}"

    # Check if this track previously existed in library.db with a different classification
    old_genre = None
    old_subgenre = None
    try:
        with get_connection(db_path) as conn:
            old_row = conn.execute(
                "SELECT genre, subgenre FROM tracks WHERE filepath = ? OR cloud_id = ?",
                (streaming_uri, normalized_cloud_id),
            ).fetchone()
            if old_row:
                old_genre = old_row["genre"]
                old_subgenre = old_row["subgenre"]
    except Exception:
        pass

    indexed = upsert_track(
        filepath=streaming_uri,
        title=title,
        artist=artist,
        genre=genre,
        subgenre=subgenre,
        bpm=bpm,
        musical_key=musical_key,
        source_type="streaming",
        cloud_id=normalized_cloud_id,
        db_path=db_path,
    )

    # Clean up from old crates if re-classified
    if old_genre and old_subgenre and (old_genre, old_subgenre) != (genre, subgenre):
        old_safe_g = sanitize_folder_name(old_genre)
        old_safe_sub = sanitize_folder_name(old_subgenre)
        new_safe_g = sanitize_folder_name(genre)
        new_safe_sub = sanitize_folder_name(subgenre)
        crates_dir_path = Path(subcrates_dir).expanduser().resolve()
        if old_safe_g != new_safe_g:
            c_path = crates_dir_path / f"{old_safe_g}.crate"
            rem = remove_track_from_crate(c_path, streaming_uri)
            if rem == 0:
                with get_connection(db_path) as conn:
                    conn.execute("DELETE FROM crate_exports WHERE crate_path = ?", (str(c_path),))
        if (old_safe_g, old_safe_sub) != (new_safe_g, new_safe_sub):
            c_path = crates_dir_path / f"{old_safe_g}{SERATO_NESTED_DELIMITER}{old_safe_sub}.crate"
            rem = remove_track_from_crate(c_path, streaming_uri)
            if rem == 0:
                with get_connection(db_path) as conn:
                    conn.execute("DELETE FROM crate_exports WHERE crate_path = ?", (str(c_path),))

    # Update Serato's XML metadata and <provider>.sqlite + master.sqlite only when writing to default real library
    if Path(db_path).resolve() == DEFAULT_DB_PATH.resolve():
        write_serato_streaming_xml_genre(prov, streaming_uri, genre, subgenre)
        sync_track_to_serato_provider_sqlite(prov, streaming_uri, genre, subgenre)
        sync_streaming_track_to_serato_master(streaming_uri, genre, subgenre)

    crate_res = update_genre_crates(
        filepath=streaming_uri,
        primary_genre=genre,
        subgenre=subgenre,
        subcrates_dir=subcrates_dir,
    )

    log_crate_export(
        crate_name=genre,
        crate_path=crate_res.parent_crate_path,
        query_prompt=f"Streaming Genre Crate: {genre}",
        track_count=crate_res.parent_track_count,
        db_path=db_path,
    )
    log_crate_export(
        crate_name=f"{genre} / {subgenre}",
        crate_path=crate_res.subgenre_crate_path,
        query_prompt=f"Streaming Sub-Genre Crate: {genre} / {subgenre}",
        track_count=crate_res.subgenre_track_count,
        db_path=db_path,
    )

    return indexed, [crate_res.parent_crate_path, crate_res.subgenre_crate_path]


def sync_streaming_catalog(
    catalog_entries: Optional[List[Dict[str, Any]]] = None,
    provider_filter: Optional[str] = None,
    subcrates_dir: str | Path = DEFAULT_SERATO_SUBCRATES_DIR,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> StreamingIngestionReport:
    """
    Batch-ingest a list of Tidal/Beatport/Beatsource catalog tracks into `db/library.db`,
    update Serato's streaming `Genre / Sub-Genre` tags, and synchronize Serato crates.
    """
    entries = catalog_entries if catalog_entries is not None else CURATED_STREAMING_CATALOG
    if provider_filter and provider_filter.lower() in PROVIDER_CONFIG:
        entries = [e for e in entries if e.get("provider", "").lower() == provider_filter.lower()]

    ingested_tracks: List[Dict[str, Any]] = []
    crates_touched: set[str] = set()
    providers_used: set[str] = set()
    aliases = list_genre_aliases(db_path=db_path)
    active_tax = prune_aliased_taxonomy(CANONICAL_GENRE_TAXONOMY, aliases=aliases) if aliases else CANONICAL_GENRE_TAXONOMY

    for item in entries:
        prov = item.get("provider", "tidal").lower()
        providers_used.add(prov)
        raw_genre_val = str(item.get("genre") or item.get("proposed_genre") or "House")
        raw_subgenre_val = str(item.get("subgenre") or item.get("proposed_subgenre") or "Deep House")
        genre_val, subgenre_val = normalize_genre_and_subgenre(
            raw_genre_val,
            raw_subgenre_val,
            active_tax,
            aliases=aliases,
        )
        cid = str(item.get("portable_id") or item.get("cloud_id") or "")
        indexed, crate_paths = ingest_streaming_track(
            provider=prov,  # type: ignore[arg-type]
            cloud_id=cid,
            title=str(item["title"]),
            artist=str(item["artist"]),
            genre=genre_val,
            subgenre=subgenre_val,
            bpm=float(item["bpm"]) if item.get("bpm") is not None else None,
            musical_key=item.get("musical_key"),
            subcrates_dir=subcrates_dir,
            db_path=db_path,
        )
        ingested_tracks.append(indexed.to_dict())
        for cp in crate_paths:
            crates_touched.add(str(cp))

    return StreamingIngestionReport(
        ingested_count=len(ingested_tracks),
        providers=sorted(providers_used),
        synced_crates=sorted(crates_touched),
        tracks=ingested_tracks,
    )


def build_unified_hybrid_crate(
    crate_name: str,
    genre_filter: Optional[str] = None,
    subcrates_dir: str | Path = DEFAULT_SERATO_SUBCRATES_DIR,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """
    Build a unified Hybrid Serato `.crate` combining both `local` files
    and `streaming` tracks matching `genre_filter` (or all genres).
    """
    all_tracks = list_all_tracks(db_path=db_path, genre=genre_filter)
    local_tracks = [t for t in all_tracks if t.source_type == "local"]
    streaming_tracks = [t for t in all_tracks if t.source_type == "streaming"]

    target_dir = Path(subcrates_dir).expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_folder_name(crate_name)
    hybrid_crate_path = target_dir / f"CrateForge Hybrid{SERATO_NESTED_DELIMITER}{safe_name}.crate"

    combined_paths = [t.filepath for t in all_tracks]
    written_path, count = add_tracks_to_crate(hybrid_crate_path, combined_paths)

    log_crate_export(
        crate_name=f"CrateForge Hybrid %% {safe_name}",
        crate_path=written_path,
        query_prompt=f"Unified Hybrid Crate ({len(local_tracks)} local + {len(streaming_tracks)} streaming)",
        track_count=count,
        db_path=db_path,
    )

    return {
        "crate_name": f"CrateForge Hybrid %% {safe_name}",
        "crate_path": str(written_path),
        "total_tracks": count,
        "local_count": len(local_tracks),
        "streaming_count": len(streaming_tracks),
        "tracks": [t.to_dict() for t in all_tracks],
    }
