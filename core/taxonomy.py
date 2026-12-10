#!/usr/bin/env python3
"""
Authoritative Two-Tier Genre & Subgenre Taxonomy, Legacy Normalization,
Serato Export Formatting, and Database/Crate Migration for CrateForge (`core/taxonomy.py`).
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


CANONICAL_PRIMARY_GENRES: List[str] = [
    "Afro",
    "Blues",
    "Country / Folk",
    "Dancehall",
    "Disco",
    "DJ Tools",
    "Downtempo / Lo-Fi",
    "Electronic",
    "Funk / Soul",
    "Gospel",
    "Hip-Hop",
    "House",
    "Jazz",
    "Latin",
    "Pop",
    "R&B",
    "Reggae",
    "Rock",
    "Soundtrack / Holiday",
    "Techno",
]


def _sort_unique(items: List[str]) -> List[str]:
    seen: set[str] = set()
    cleaned: List[str] = []
    for item in items:
        s = str(item or "").strip()
        if s and s not in seen:
            seen.add(s)
            cleaned.append(s)
    return sorted(cleaned, key=lambda v: v.casefold())


# Merged taxonomy: ALL preserved non-duplicate existing subgenres + ALL new Section 2 subgenres
_RAW_DEFAULT_GENRE_TAXONOMY: Dict[str, List[str]] = {
    "Afro": [
        "Afrobeats & Afro-Pop",
        "Amapiano & Log Drum Grooves",
        "Afro-House & Diaspora",
        "Baile Funk & Global Percussion",
        # Preserved existing subgenres
        "Afro House",
        "Afrobeats",
        "Amapiano",
        "General",
    ],
    "Blues": [
        "Classic Blues",
        "Electric & Soul Blues",
        # Preserved existing subgenres
        "Chicago Blues",
        "Delta Blues",
        "Electric Blues",
        "General",
    ],
    "Country / Folk": [
        "Country",
        "Folk & Acoustic",
        "Singer-Songwriter",
    ],
    "Dancehall": [
        "Classic & 90s Dancehall",
        "Modern Dancehall & Bashment",
        # Preserved existing subgenre in db
        "General",
    ],
    "Disco": [
        "70s Classic Disco",
        "80s Boogie & Post-Disco",
        "Nu-Disco & Edits",
        # Preserved existing subgenres
        "Boogie / Funk",
        "Classic Disco",
        "Nu-Disco",
    ],
    "DJ Tools": [
        "DJ Tools, Intros & Transitions",
        "Remixes, Blends & Club Edits",
        "Acapellas & Vocal Stems",
    ],
    "Downtempo / Lo-Fi": [
        "Trip-Hop, Lo-Fi & Chill Beats",
        "Instrumentals & Beat Tapes",
        "Soulection & Future Beats",
    ],
    "Electronic": [
        "EDM & Festival Mainstage",
        "Drum & Bass (Liquid, Jungle & Jump-Up)",
        "UK Garage & 2-Step",
        "Bmore, Jersey Club & Juke",
        "Electro, Dubstep & Future Bass",
        "Trance & Progressive",
        # Preserved from merged Drum & Bass / UK Garage
        "2-Step",
        "Bassline",
        "Drum & Bass",
        "Jungle",
        "Liquid",
        "Neurofunk",
        "Rollers",
        "Speed Garage",
        "UK Garage",
    ],
    "Funk / Soul": [
        "Classic Soul & 70s Funk",
        "Crate Digging: Funk & Drum Breaks",
        "Motown & Oldies",
        # Preserved existing subgenres
        "Classic Soul",
        "Soul",
    ],
    "Gospel": [
        "Traditional & Contemporary Gospel",
        "Christian & Inspirational",
    ],
    "Hip-Hop": [
        "Golden Era & 90s Hip-Hop",
        "Mainstream & Contemporary Rap",
        "Boom Bap, Jazz Rap & Lyricism",
        "Dirty South & Southern Anthems",
        "Twerk, Bounce & Freaknik",
        "West Coast Classics & G-Funk",
        "East Coast Foundation",
        # Preserved existing subgenres
        "90's / Golden Era",
        "Boom Bap",
        "Gangsta Rap",
        "General",
        "Lyrical Lounge",
        "Party / Club Rap",
        "R&B Edit",
        "Rap Caviar",
        "Trap / Club Rap",
    ],
    "House": [
        "Soulful, Deep & Jazzy House",
        "Progressive, Electro & Mainstage House",
        "Classic 80s/90s House & Club",
        # Preserved existing subgenres
        "Afro House",
        "Classic House",
        "Deep House",
        "Funk & Jazz House",
        "General",
        "Minimal",
        "Soulful / Jazz House",
        "Soulful House",
        "Tech House",
        "Tropical / UK Funky",
    ],
    "Jazz": [
        "Acoustic & Spiritual Jazz",
        "Jazz-Funk & Fusion",
        "Big Band & Swing",
        # Preserved existing subgenres
        "Fusion Jazz",
        "General",
        "Nu-Jazz",
    ],
    "Latin": [
        "Reggaeton & Urbano",
        "Moombahton & Latin Club",
        "Salsa, Bachata & Mambo",
        # Preserved existing subgenre
        "Reggaeton",
    ],
    "Pop": [
        "70s & 80s Pop Classics",
        "90s/00s Throwbacks & Top 40 Pop",
        "Modern Pop & Electropop",
        # Preserved existing subgenres
        "General",
        "Indie-Pop",
        "Mainstream Pop",
    ],
    "R&B": [
        "Contemporary & Mainstream R&B",
        "Neo-Soul & Modern Moods",
        "90s R&B & New Jack Swing",
        "Slow Jams & After Hours",
        # Preserved existing subgenres
        "2000s R&B",
        "80’s R&B",
        "90's R&B",
        "Contemporary R&B",
        "General",
        "Japanese R&B",
        "Mainstream R&B",
        "Neo-Soul",
        "New Jack Swing",
        "Nu-Soul",
        "Slow Jams / Bump n Grind",
    ],
    "Reggae": [
        "Roots Reggae & Dub",
        "Lovers Rock & Reggae Fusion",
    ],
    "Rock": [
        "Classic & Arena Rock",
        "Alternative & Alternative Rock",
        "Punk & Post-Punk",
        "Indie & Indie Rock",
        # Preserved from Rock & merged Indie/Alternative
        "Alternative",
        "Fusion Rock",
        "General",
        "Indie",
        "Indie Soul",
        "New Wave",
    ],
    "Soundtrack / Holiday": [
        "Holiday & Christmas",
        "Halloween & Party Themes",
        "Movie Soundtracks & TV Themes",
    ],
    "Techno": [
        "Detroit & Classic Techno",
        "Peak-Time & Melodic Techno",
        # Preserved existing subgenres
        "Acid",
        "Industrial",
        "Melodic Techno",
        "Minimal",
        "Peak Time",
    ],
}

CANONICAL_GENRE_TAXONOMY: Dict[str, List[str]] = {
    genre: _sort_unique(_RAW_DEFAULT_GENRE_TAXONOMY[genre])
    for genre in CANONICAL_PRIMARY_GENRES
}
DEFAULT_GENRE_TAXONOMY: Dict[str, List[str]] = {}

LEGACY_DUPLICATE_PRIMARY_GENRES: set[str] = {
    "afrobeats / amapiano",
    "afrobeats & amapiano",
    "afrobeats",
    "amapiano",
    "edm",
    "drum & bass",
    "drum and bass",
    "dnb",
    "uk garage",
    "ukg",
    "indie",
    "alternative",
    "alternative rock",
    "alternative/punk",
    "punk",
    "r&b / soul",
    "r&b/soul",
    "r&b & soul",
    "r&b - soul",
    "funk / soul / r&b",
    "funk - soul - r&b",
    "soul",
    "funk",
    "caribbean",
    "club",
    "jazz / soul",
    "jazz & soul",
    "country",
    "folk",
    "downtempo",
    "lo-fi",
    "lofi",
    "soundtrack",
    "holiday",
}

LEGACY_SUBGENRE_RENAME_ALIASES: Dict[Tuple[str, str], str] = {
    ("r&b", "90s r&b"): "90's R&B",
    ("hip-hop", "90s / golden era"): "90's / Golden Era",
}


def format_serato_genre(primary_genre: str, subgenre: str = "") -> str:
    """Format `[Primary Genre] - [Subgenre]` for Serato tags and CSV export."""
    pg = (primary_genre or "").strip()
    sg = (subgenre or "").strip()
    if pg and sg:
        return f"{pg} - {sg}"
    return pg


def _norm_token(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s&/'-]+", " ", (value or "").lower())).strip()


def _compact_alnum(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def parse_serato_genre(raw_genre: str, raw_subgenre: str = "") -> Tuple[str, str]:
    """Split combined Serato genre strings (`[Primary] - [Subgenre]` or `[Primary] / [Subgenre]`)."""
    g = (raw_genre or "").strip()
    sg = (raw_subgenre or "").strip()
    if not g or sg:
        return g, sg

    known_slash_primaries = [
        "Country / Folk",
        "Downtempo / Lo-Fi",
        "Funk / Soul / R&B",
        "Funk / Soul",
        "Soundtrack / Holiday",
        "Afrobeats / Amapiano",
        "R&B / Soul",
        "Jazz / Soul",
    ]
    g_low = g.lower()
    for kp in known_slash_primaries:
        kp_low = kp.lower()
        for sep in (" - ", " / "):
            prefix = kp_low + sep
            if g_low.startswith(prefix):
                return g[: len(kp)], g[len(prefix) :].strip()

    if " - " in g:
        head, tail = g.split(" - ", 1)
        return head.strip(), tail.strip()
    if " / " in g:
        head, tail = g.split(" / ", 1)
        # Avoid splitting standalone canonical primary genres like "Country / Folk"
        if g_low not in {kp.lower() for kp in known_slash_primaries}:
            return head.strip(), tail.strip()
    return g, ""


def _pick_subgenre_in_parent(
    parent: str,
    desired_candidates: List[str],
    taxonomy: Dict[str, List[str]],
) -> str:
    allowed = taxonomy.get(parent) or CANONICAL_GENRE_TAXONOMY.get(parent) or []
    if not allowed:
        return desired_candidates[0] if desired_candidates else "General"

    exact_map = {s.lower(): s for s in allowed}
    compact_map = {_compact_alnum(s): s for s in allowed}

    for cand in desired_candidates:
        if not cand:
            continue
        clow = cand.strip().lower()
        if clow in exact_map:
            return exact_map[clow]
        ccomp = _compact_alnum(cand)
        if ccomp in compact_map:
            return compact_map[ccomp]

    for cand in desired_candidates:
        ccomp = _compact_alnum(cand)
        if not ccomp:
            continue
        for s in allowed:
            scomp = _compact_alnum(s)
            if ccomp in scomp or scomp in ccomp:
                return s

    return allowed[0]


def normalize_genre_and_subgenre(
    raw_genre: str,
    raw_subgenre: str = "",
    taxonomy: Optional[Dict[str, List[str]]] = None,
    aliases: Optional[List[Dict[str, Any]]] = None,
    db_path: Optional[Path] = None,
) -> Tuple[str, str]:
    """
    Normalize any incoming Primary Genre / Subgenre / legacy tag into the active
    taxonomy while resolving persisted `genre_aliases` before and after rules so
    merged source tags never reappear.
    """
    from db.database import list_genre_aliases, resolve_genre_alias

    target_tax = taxonomy if (taxonomy and len(taxonomy) > 0) else CANONICAL_GENRE_TAXONOMY
    parsed_g, parsed_sg = parse_serato_genre(raw_genre, raw_subgenre)
    g_raw = parsed_g.strip()
    sg_raw = parsed_sg.strip()

    if not g_raw and not sg_raw:
        return "", ""

    effective_aliases: List[Dict[str, Any]]
    if aliases is not None:
        effective_aliases = aliases
    elif db_path is not None:
        effective_aliases = list_genre_aliases(db_path=db_path)
    else:
        effective_aliases = []

    canonical_by_low = {k.lower(): k for k in target_tax.keys()}

    def _align_casing(cand_g: str, cand_sg: str) -> Tuple[str, str]:
        parent = canonical_by_low.get(cand_g.lower(), cand_g)
        subs = target_tax.get(parent) or []
        sub_by_low = {s.lower(): s for s in subs}
        if cand_sg:
            matched_sub = sub_by_low.get(cand_sg.lower())
            return parent, matched_sub or cand_sg
        return parent, ""

    if effective_aliases:
        alias_g, alias_sg = resolve_genre_alias(g_raw, sg_raw, aliases=effective_aliases)
        if (alias_g.lower(), alias_sg.lower()) != (g_raw.lower(), sg_raw.lower()):
            aligned_g, aligned_sg = _align_casing(alias_g, alias_sg)
            if aligned_sg and (
                aligned_sg.lower() != sg_raw.lower()
                or (
                    aligned_g in target_tax
                    and aligned_sg.lower() in {s.lower() for s in target_tax[aligned_g]}
                )
            ):
                return aligned_g, aligned_sg
            g_raw, sg_raw = aligned_g, aligned_sg

    out_g, out_sg = _normalize_genre_and_subgenre_core(g_raw, sg_raw, target_tax)

    if effective_aliases and out_g:
        post_g, post_sg = resolve_genre_alias(out_g, out_sg, aliases=effective_aliases)
        if (post_g.lower(), post_sg.lower()) != (out_g.lower(), out_sg.lower()):
            aligned_g, aligned_sg = _align_casing(post_g, post_sg)
            if not aligned_sg and aligned_g in target_tax:
                aligned_sg = _pick_subgenre_in_parent(aligned_g, list(target_tax[aligned_g]), target_tax)
            return aligned_g, aligned_sg

    return out_g, out_sg


def _normalize_genre_and_subgenre_core(
    g_raw: str,
    sg_raw: str,
    target_tax: Dict[str, List[str]],
) -> Tuple[str, str]:
    """Core rule-based normalization into canonical/active taxonomy."""
    if not g_raw and not sg_raw:
        return "", ""

    g_low = g_raw.lower()
    sg_low = sg_raw.lower()
    g_comp = _compact_alnum(g_raw)
    sg_comp = _compact_alnum(sg_raw)
    combined_low = f"{g_low} {sg_low}".strip()

    # Exact canonical primary match first
    canonical_by_low = {k.lower(): k for k in target_tax.keys()}
    if g_low in canonical_by_low:
        parent = canonical_by_low[g_low]
        renamed_alias = LEGACY_SUBGENRE_RENAME_ALIASES.get((parent.lower(), sg_low))
        candidates = [c for c in (renamed_alias, sg_raw) if c]
        if not candidates:
            candidates = list(target_tax[parent])
        return parent, _pick_subgenre_in_parent(parent, candidates, target_tax)

    # Legacy primary genres & incoming freeform tags
    # 1. Afro family (Afrobeats / Amapiano, Amapiano, Afrobeats, Afro-House, Baile Funk)
    if g_comp in {"amapiano", "log drum"}:
        return "Afro", _pick_subgenre_in_parent("Afro", ["Amapiano & Log Drum Grooves", "Amapiano"], target_tax)
    if g_comp in {"afrobeats", "afropop", "afro pop", "afro fusion"}:
        return "Afro", _pick_subgenre_in_parent("Afro", ["Afrobeats & Afro-Pop", "Afrobeats"], target_tax)
    if g_comp in {"afrobeats amapiano", "afro"}:
        if "amapiano" in sg_low:
            cands = ["Amapiano", "Amapiano & Log Drum Grooves"] if sg_low == "amapiano" and g_comp == "afrobeats amapiano" else [sg_raw, "Amapiano & Log Drum Grooves"]
        elif "afrobeat" in sg_low or "afro-pop" in sg_low or "afro pop" in sg_low:
            cands = ["Afrobeats", "Afrobeats & Afro-Pop"] if sg_low == "afrobeats" else [sg_raw, "Afrobeats & Afro-Pop"]
        elif "afro" in sg_low and "house" in sg_low:
            cands = [sg_raw, "Afro-House & Diaspora", "Afro House"]
        elif "baile" in sg_low:
            cands = [sg_raw, "Baile Funk & Global Percussion"]
        else:
            cands = [sg_raw, "Afrobeats & Afro-Pop"]
        return "Afro", _pick_subgenre_in_parent("Afro", cands, target_tax)
    if "afro" in g_low and "house" in g_low:
        return "Afro", _pick_subgenre_in_parent("Afro", ["Afro-House & Diaspora", "Afro House"], target_tax)
    if "baile funk" in g_low or "baile funk" in sg_low:
        return "Afro", _pick_subgenre_in_parent("Afro", ["Baile Funk & Global Percussion"], target_tax)

    # 2. Electronic family (EDM, Drum & Bass, UK Garage, Jersey Club, Dubstep, Trance)
    if g_comp in {"edm", "festival", "mainstage edm"} or (g_low == "edm" and sg_low == "general"):
        if sg_low in {"general", ""}:
            cands = ["EDM & Festival Mainstage"]
        else:
            cands = [sg_raw, "EDM & Festival Mainstage"]
        return "Electronic", _pick_subgenre_in_parent("Electronic", cands, target_tax)
    if g_comp in {"drum bass", "drum and bass", "dnb"}:
        if sg_low in {"liquid", "neurofunk", "jungle", "rollers"}:
            cands = [sg_raw, "Drum & Bass (Liquid, Jungle & Jump-Up)"]
        elif sg_low:
            cands = [sg_raw, "Drum & Bass (Liquid, Jungle & Jump-Up)"]
        else:
            cands = ["Drum & Bass (Liquid, Jungle & Jump-Up)", "Drum & Bass"]
        return "Electronic", _pick_subgenre_in_parent("Electronic", cands, target_tax)
    if g_comp in {"uk garage", "ukg", "2 step", "2step", "bassline", "speed garage"}:
        if sg_low in {"2-step", "bassline", "speed garage"}:
            cands = [sg_raw, "UK Garage & 2-Step"]
        elif g_comp in {"2 step", "2step"}:
            cands = ["UK Garage & 2-Step", "2-Step"]
        else:
            cands = [sg_raw, "UK Garage & 2-Step", "UK Garage"]
        return "Electronic", _pick_subgenre_in_parent("Electronic", cands, target_tax)
    if g_comp in {"club", "jersey club", "baltimore club", "bmore", "juke"} or "jersey club" in sg_low:
        return "Electronic", _pick_subgenre_in_parent("Electronic", ["Bmore, Jersey Club & Juke"], target_tax)
    if any(tok in g_comp for tok in ("dubstep", "future bass", "electro", "future garage")) and "house" not in g_comp:
        return "Electronic", _pick_subgenre_in_parent("Electronic", [sg_raw, "Electro, Dubstep & Future Bass"], target_tax)
    if "trance" in g_comp:
        return "Electronic", _pick_subgenre_in_parent("Electronic", [sg_raw, "Trance & Progressive"], target_tax)

    # 3. Rock family (Indie, Alternative, Alternative/Punk, Punk, Classic Rock)
    if "alternative" in g_low and "punk" in g_low:
        return "Rock", _pick_subgenre_in_parent("Rock", ["Punk & Post-Punk", "Alternative & Alternative Rock"], target_tax)
    if g_comp in {"alternative", "alt rock", "alternative rock"}:
        if "punk" in sg_low:
            cands = ["Punk & Post-Punk"]
        else:
            cands = ["Alternative & Alternative Rock", sg_raw]
        return "Rock", _pick_subgenre_in_parent("Rock", cands, target_tax)
    if g_comp in {"punk", "post punk"}:
        return "Rock", _pick_subgenre_in_parent("Rock", ["Punk & Post-Punk"], target_tax)
    if g_comp in {"indie", "indie rock"}:
        if sg_low == "indie soul":
            cands = ["Indie Soul"]
        elif sg_low == "new wave":
            cands = ["New Wave"]
        elif sg_low in {"general", ""}:
            cands = ["Indie & Indie Rock", "Indie"]
        else:
            cands = [sg_raw, "Indie & Indie Rock"]
        return "Rock", _pick_subgenre_in_parent("Rock", cands, target_tax)

    # 4. R&B & Funk / Soul consolidation
    if g_comp in {"r b soul", "rnb soul", "r b and soul", "funk soul r b", "funk soul"} or g_low in {
        "r&b / soul",
        "r&b/soul",
        "r&b & soul",
        "r&b - soul",
        "funk / soul / r&b",
        "funk - soul - r&b",
        "funk / soul",
    }:
        if sg_low == "soul":
            return "Funk / Soul", _pick_subgenre_in_parent("Funk / Soul", ["Soul", "Classic Soul & 70s Funk"], target_tax)
        if any(w in sg_low for w in ("funk", "classic soul", "motown", "oldies", "break")):
            if any(w in sg_low for w in ("motown", "oldies")):
                return "Funk / Soul", _pick_subgenre_in_parent("Funk / Soul", ["Motown & Oldies"], target_tax)
            if "break" in sg_low:
                return "Funk / Soul", _pick_subgenre_in_parent("Funk / Soul", ["Crate Digging: Funk & Drum Breaks"], target_tax)
            return "Funk / Soul", _pick_subgenre_in_parent("Funk / Soul", [sg_raw, "Classic Soul & 70s Funk", "Classic Soul"], target_tax)
        if "neo" in sg_low or "nu" in sg_low:
            cands = ["Neo-Soul", "Neo-Soul & Modern Moods"] if sg_low == "neo-soul" else [sg_raw, "Neo-Soul & Modern Moods"]
            return "R&B", _pick_subgenre_in_parent("R&B", cands, target_tax)
        if "90" in sg_low or "new jack" in sg_low:
            return "R&B", _pick_subgenre_in_parent("R&B", ["90s R&B & New Jack Swing", "90's R&B"], target_tax)
        if "slow" in sg_low:
            return "R&B", _pick_subgenre_in_parent("R&B", ["Slow Jams & After Hours"], target_tax)
        return "R&B", _pick_subgenre_in_parent("R&B", [sg_raw, "Contemporary & Mainstream R&B", "Contemporary R&B"], target_tax)

    if g_comp in {"soul", "classic soul", "funk", "motown", "oldies"}:
        if any(w in combined_low for w in ("motown", "oldies")):
            return "Funk / Soul", _pick_subgenre_in_parent("Funk / Soul", ["Motown & Oldies"], target_tax)
        if "break" in combined_low or "dig" in combined_low:
            return "Funk / Soul", _pick_subgenre_in_parent("Funk / Soul", ["Crate Digging: Funk & Drum Breaks"], target_tax)
        return "Funk / Soul", _pick_subgenre_in_parent("Funk / Soul", [sg_raw, "Classic Soul & 70s Funk", "Soul"], target_tax)

    if g_comp in {"rnb", "r b", "neo soul", "nu soul", "new jack swing", "slow jams"}:
        if "neo" in combined_low or "nu soul" in combined_low or "nu-soul" in combined_low:
            return "R&B", _pick_subgenre_in_parent("R&B", ["Neo-Soul & Modern Moods", "Neo-Soul"], target_tax)
        if "90" in combined_low or "new jack" in combined_low:
            return "R&B", _pick_subgenre_in_parent("R&B", ["90s R&B & New Jack Swing", "90's R&B"], target_tax)
        if "slow" in combined_low:
            return "R&B", _pick_subgenre_in_parent("R&B", ["Slow Jams & After Hours"], target_tax)
        return "R&B", _pick_subgenre_in_parent("R&B", [sg_raw, "Contemporary & Mainstream R&B", "Contemporary R&B"], target_tax)

    # 5. Caribbean -> Dancehall / Reggae
    if g_comp in {"caribbean", "bashment", "riddim", "dancehall"}:
        if "reggae" in sg_low or "roots" in sg_low or "dub" in sg_low or "lovers" in sg_low:
            cands = ["Lovers Rock & Reggae Fusion"] if "lovers" in sg_low else ["Roots Reggae & Dub"]
            return "Reggae", _pick_subgenre_in_parent("Reggae", cands, target_tax)
        cands = ["Classic & 90s Dancehall"] if "90" in combined_low or "classic" in combined_low else ["Modern Dancehall & Bashment"]
        return "Dancehall", _pick_subgenre_in_parent("Dancehall", cands, target_tax)

    if "reggae" in g_low or "lovers rock" in g_low or "dub" == g_comp:
        cands = ["Lovers Rock & Reggae Fusion"] if "lovers" in combined_low else ["Roots Reggae & Dub"]
        return "Reggae", _pick_subgenre_in_parent("Reggae", cands, target_tax)

    # 6. Country / Folk, DJ Tools, Downtempo / Lo-Fi, Gospel, Soundtrack / Holiday
    if any(w in g_comp for w in ("country", "folk", "acoustic", "singer songwriter")):
        if "singer" in combined_low:
            cands = ["Singer-Songwriter"]
        elif "folk" in combined_low or "acoustic" in combined_low:
            cands = ["Folk & Acoustic"]
        else:
            cands = ["Country"]
        return "Country / Folk", _pick_subgenre_in_parent("Country / Folk", cands, target_tax)

    if any(w in g_comp for w in ("dj tool", "acapella", "intro", "transition", "remix", "blend", "stem")):
        if any(w in combined_low for w in ("acapella", "stem", "vocal")):
            cands = ["Acapellas & Vocal Stems"]
        elif any(w in combined_low for w in ("remix", "blend", "edit")):
            cands = ["Remixes, Blends & Club Edits"]
        else:
            cands = ["DJ Tools, Intros & Transitions"]
        return "DJ Tools", _pick_subgenre_in_parent("DJ Tools", cands, target_tax)

    if any(w in g_comp for w in ("downtempo", "lo fi", "lofi", "trip hop", "chill beat", "beat tape", "soulection", "future beat")):
        if any(w in combined_low for w in ("soulection", "future beat")):
            cands = ["Soulection & Future Beats"]
        elif any(w in combined_low for w in ("instrumental", "beat tape")):
            cands = ["Instrumentals & Beat Tapes"]
        else:
            cands = ["Trip-Hop, Lo-Fi & Chill Beats"]
        return "Downtempo / Lo-Fi", _pick_subgenre_in_parent("Downtempo / Lo-Fi", cands, target_tax)

    if any(w in g_comp for w in ("gospel", "christian", "inspirational")):
        cands = ["Christian & Inspirational"] if any(w in combined_low for w in ("christian", "inspirational")) else ["Traditional & Contemporary Gospel"]
        return "Gospel", _pick_subgenre_in_parent("Gospel", cands, target_tax)

    if any(w in g_comp for w in ("soundtrack", "holiday", "christmas", "halloween", "movie", "tv theme", "score")):
        if any(w in combined_low for w in ("holiday", "christmas", "xmas")):
            cands = ["Holiday & Christmas"]
        elif any(w in combined_low for w in ("halloween", "party theme")):
            cands = ["Halloween & Party Themes"]
        else:
            cands = ["Movie Soundtracks & TV Themes"]
        return "Soundtrack / Holiday", _pick_subgenre_in_parent("Soundtrack / Holiday", cands, target_tax)

    # 7. Latin, Jazz, Hip-Hop, House, Techno, Disco, Blues, Pop fallback matching
    if any(w in g_comp for w in ("latin", "reggaeton", "salsa", "bachata", "mambo", "moombahton", "urbano")):
        if any(w in combined_low for w in ("salsa", "bachata", "mambo")):
            cands = ["Salsa, Bachata & Mambo"]
        elif "moombahton" in combined_low:
            cands = ["Moombahton & Latin Club"]
        else:
            cands = ["Reggaeton & Urbano", "Reggaeton"]
        return "Latin", _pick_subgenre_in_parent("Latin", cands, target_tax)

    if any(w in g_comp for w in ("jazz", "swing", "big band")):
        if "fusion" in combined_low or "funk" in combined_low:
            cands = ["Jazz-Funk & Fusion", "Fusion Jazz"]
        elif "big band" in combined_low or "swing" in combined_low:
            cands = ["Big Band & Swing"]
        else:
            cands = ["Acoustic & Spiritual Jazz", sg_raw]
        return "Jazz", _pick_subgenre_in_parent("Jazz", cands, target_tax)

    if any(w in g_comp for w in ("hip hop", "rap", "trap", "boom bap", "drill")):
        return "Hip-Hop", _pick_subgenre_in_parent("Hip-Hop", [sg_raw, g_raw, "Mainstream & Contemporary Rap"], target_tax)

    if "house" in g_comp:
        return "House", _pick_subgenre_in_parent("House", [sg_raw, g_raw, "Soulful, Deep & Jazzy House"], target_tax)

    if "techno" in g_comp:
        return "Techno", _pick_subgenre_in_parent("Techno", [sg_raw, g_raw, "Peak-Time & Melodic Techno"], target_tax)

    if "disco" in g_comp or "boogie" in g_comp:
        return "Disco", _pick_subgenre_in_parent("Disco", [sg_raw, g_raw, "Nu-Disco & Edits"], target_tax)

    if "blues" in g_comp:
        return "Blues", _pick_subgenre_in_parent("Blues", [sg_raw, g_raw, "Classic Blues"], target_tax)

    if "pop" in g_comp:
        return "Pop", _pick_subgenre_in_parent("Pop", [sg_raw, g_raw, "Modern Pop & Electropop"], target_tax)

    # Check if raw tag matches any canonical subgenre directly
    for parent, subs in target_tax.items():
        for s in subs:
            if _compact_alnum(s) == g_comp or (sg_comp and _compact_alnum(s) == sg_comp):
                return parent, s

    # Strict fallback inside closed vocabulary
    fallback_parent = "Pop" if "Pop" in target_tax else (next(iter(target_tax.keys()), None) or g_raw or "Pop")
    fallback_sub = _pick_subgenre_in_parent(fallback_parent, [sg_raw, g_raw], target_tax)
    return fallback_parent, fallback_sub


def _sort_unique_ci(items: List[str]) -> List[str]:
    seen: set[str] = set()
    cleaned: List[str] = []
    for item in items:
        s = str(item or "").strip()
        low = s.casefold()
        if s and low not in seen:
            seen.add(low)
            cleaned.append(s)
    return sorted(cleaned, key=lambda v: v.casefold())


def prune_aliased_taxonomy(
    taxonomy: Dict[str, List[str]],
    aliases: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, List[str]]:
    """
    Remove retired source primary genres and source subgenres present in `genre_aliases`,
    migrating child subgenres when primary->primary aliases exist and ensuring alias targets exist.
    """
    from db.database import resolve_genre_alias

    working: Dict[str, List[str]] = {}
    key_by_low: Dict[str, str] = {}
    for raw_g, raw_subs in (taxonomy or {}).items():
        clean_g = str(raw_g or "").strip()
        if not clean_g:
            continue
        low = clean_g.lower()
        canonical_g = key_by_low.setdefault(low, clean_g)
        existing = working.setdefault(canonical_g, [])
        if isinstance(raw_subs, list):
            existing.extend(str(s or "").strip() for s in raw_subs if str(s or "").strip())

    eff_aliases = aliases or []
    for row in eff_aliases:
        src_g = str(row.get("source_genre") or "").strip()
        src_sg = str(row.get("source_subgenre") or "").strip()
        tgt_g = str(row.get("target_genre") or "").strip()
        tgt_sg = str(row.get("target_subgenre") or "").strip()
        if not src_g or not tgt_g:
            continue

        eff_tgt_g, eff_tgt_sg = resolve_genre_alias(tgt_g, tgt_sg, aliases=eff_aliases)
        eff_tgt_g = eff_tgt_g or tgt_g
        eff_tgt_sg = eff_tgt_sg or tgt_sg

        tgt_key = key_by_low.get(eff_tgt_g.lower(), eff_tgt_g)
        key_by_low.setdefault(eff_tgt_g.lower(), tgt_key)

        if not src_sg:
            src_key = key_by_low.get(src_g.lower())
            if src_key and src_key.lower() == tgt_key.lower():
                continue
            target_subs = working.setdefault(tgt_key, [])
            if src_key and src_key in working:
                old_subs = working.pop(src_key)
                key_by_low.pop(src_g.lower(), None)
                if not eff_tgt_sg:
                    target_subs.extend(old_subs)
            if eff_tgt_sg and eff_tgt_sg.lower() not in {s.lower() for s in target_subs}:
                target_subs.append(eff_tgt_sg)
        else:
            src_key = key_by_low.get(src_g.lower())
            if src_key and src_key in working:
                working[src_key] = [
                    s for s in working[src_key]
                    if s.lower() != src_sg.lower() or (src_key.lower() == tgt_key.lower() and s.lower() == eff_tgt_sg.lower())
                ]
                if not working[src_key]:
                    working[src_key] = ["General"]
            target_subs = working.setdefault(tgt_key, [])
            if eff_tgt_sg and eff_tgt_sg.lower() not in {s.lower() for s in target_subs}:
                target_subs.append(eff_tgt_sg)

    out: Dict[str, List[str]] = {}
    for g in sorted(working.keys(), key=lambda v: v.casefold()):
        subs = _sort_unique_ci(working[g])
        out[g] = subs if subs else ["General"]
    return out


def clean_active_taxonomy(
    raw_tax: Optional[Dict[str, List[str]]],
    aliases: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, List[str]]:
    """
    Clean and sort the user's active taxonomy WITHOUT re-injecting deleted or merged
    default genres/subgenres, while enforcing alias pruning and case-insensitive dedup.
    """
    if not isinstance(raw_tax, dict) or len(raw_tax) == 0:
        base = {g: list(subs) for g, subs in DEFAULT_GENRE_TAXONOMY.items()}
        return prune_aliased_taxonomy(base, aliases=aliases)

    cleaned: Dict[str, List[str]] = {}
    key_by_low: Dict[str, str] = {}
    for raw_g, raw_subs in raw_tax.items():
        clean_g = str(raw_g or "").strip()
        if not clean_g:
            continue
        canonical_g = key_by_low.setdefault(clean_g.lower(), clean_g)
        subs_list = raw_subs if isinstance(raw_subs, list) else []
        bucket = cleaned.setdefault(canonical_g, [])
        bucket.extend(str(s or "").strip() for s in subs_list if str(s or "").strip())

    for g in list(cleaned.keys()):
        deduped = _sort_unique_ci(cleaned[g])
        cleaned[g] = deduped if deduped else ["General"]

    if not cleaned:
        cleaned = {g: list(subs) for g, subs in DEFAULT_GENRE_TAXONOMY.items()}

    return prune_aliased_taxonomy(cleaned, aliases=aliases)


def normalize_taxonomy_dict(
    raw_tax: Optional[Dict[str, List[str]]],
    aliases: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, List[str]]:
    """
    Merge existing custom subgenres into the 20 canonical Primary Genres while
    preserving all non-duplicate subgenres, folding legacy duplicate keys,
    and enforcing the deduplicated 20-genre primary structure.
    """
    merged: Dict[str, List[str]] = {
        g: list(subs) for g, subs in CANONICAL_GENRE_TAXONOMY.items()
    }
    if not isinstance(raw_tax, dict):
        return prune_aliased_taxonomy(merged, aliases=aliases) if aliases else merged

    for raw_g, raw_subs in raw_tax.items():
        clean_g = str(raw_g or "").strip()
        if not clean_g:
            continue
        subs_iter = raw_subs if isinstance(raw_subs, list) else []
        for raw_sub in subs_iter:
            clean_sub = str(raw_sub or "").strip()
            if not clean_sub:
                continue
            target_g, target_sub = _map_legacy_taxonomy_entry(clean_g, clean_sub)
            if target_g in merged and target_sub not in merged[target_g]:
                merged[target_g].append(target_sub)

        if not subs_iter:
            target_g, _ = _map_legacy_taxonomy_entry(clean_g, "")
            # Primary genre guaranteed present in merged

    normalized = {genre: _sort_unique(merged[genre]) for genre in CANONICAL_PRIMARY_GENRES}
    if aliases:
        return prune_aliased_taxonomy(normalized, aliases=aliases)
    return normalized


def _map_legacy_taxonomy_entry(raw_g: str, raw_sub: str) -> Tuple[str, str]:
    """Map an existing taxonomy `(genre, subgenre)` entry while preserving custom subgenres."""
    g_low = raw_g.strip().lower()
    sub_clean = raw_sub.strip()
    sub_low = sub_clean.lower()

    canonical_by_low = {k.lower(): k for k in CANONICAL_PRIMARY_GENRES}
    if g_low in canonical_by_low:
        parent = canonical_by_low[g_low]
        renamed = LEGACY_SUBGENRE_RENAME_ALIASES.get((parent.lower(), sub_low))
        return parent, renamed or sub_clean

    # Legacy duplicate parent genres folded cleanly
    if g_low == "afrobeats / amapiano":
        return "Afro", sub_clean or "Afrobeats & Afro-Pop"
    if g_low in {"edm", "drum & bass", "uk garage"}:
        if sub_low in {"general", ""}:
            default_map = {
                "edm": "EDM & Festival Mainstage",
                "drum & bass": "Drum & Bass (Liquid, Jungle & Jump-Up)",
                "uk garage": "UK Garage & 2-Step",
            }
            return "Electronic", default_map[g_low]
        return "Electronic", sub_clean
    if g_low in {"indie", "alternative", "alternative/punk"}:
        if sub_low in {"general", ""}:
            if g_low == "alternative":
                return "Rock", "Alternative & Alternative Rock"
            if g_low == "alternative/punk":
                return "Rock", "Punk & Post-Punk"
            return "Rock", "Indie & Indie Rock"
        return "Rock", sub_clean
    if g_low in {"r&b / soul", "funk / soul / r&b", "funk - soul - r&b", "r&b - soul"}:
        if sub_low in {"soul", "classic soul", "funk", "motown"}:
            return "Funk / Soul", sub_clean
        renamed = LEGACY_SUBGENRE_RENAME_ALIASES.get(("r&b", sub_low))
        return "R&B", renamed or sub_clean or "Contemporary & Mainstream R&B"

    return normalize_genre_and_subgenre(raw_g, sub_clean)


def migrate_track_classification(raw_genre: str, raw_subgenre: str) -> Tuple[str, str]:
    """
    Migrate an existing DB track's `(genre, subgenre)`:
    - Keeps valid canonical primary genres & preserved subgenres untouched.
    - Migrates tracks in removed legacy primary genres into canonical targets.
    """
    g_clean = (raw_genre or "").strip()
    sub_clean = (raw_subgenre or "").strip()
    if not g_clean:
        return "", ""

    g_low = g_clean.lower()
    sub_low = sub_clean.lower()
    canonical_by_low = {k.lower(): k for k in CANONICAL_PRIMARY_GENRES}

    if g_low in canonical_by_low:
        parent = canonical_by_low[g_low]
        renamed = LEGACY_SUBGENRE_RENAME_ALIASES.get((parent.lower(), sub_low))
        eff_sub = renamed or sub_clean
        if eff_sub in CANONICAL_GENRE_TAXONOMY[parent]:
            return parent, eff_sub
        return parent, _pick_subgenre_in_parent(parent, [eff_sub], CANONICAL_GENRE_TAXONOMY)

    # Exact legacy migration rules preserving specific non-duplicate subgenres
    if g_low == "edm":
        if sub_low in {"", "general"}:
            return "Electronic", "EDM & Festival Mainstage"
        return "Electronic", _pick_subgenre_in_parent("Electronic", [sub_clean, "EDM & Festival Mainstage"], CANONICAL_GENRE_TAXONOMY)
    if g_low in {"drum & bass", "drum and bass", "dnb"}:
        if sub_low in {"liquid", "neurofunk", "jungle", "rollers"}:
            return "Electronic", _pick_subgenre_in_parent("Electronic", [sub_clean], CANONICAL_GENRE_TAXONOMY)
        return "Electronic", "Drum & Bass (Liquid, Jungle & Jump-Up)"
    if g_low in {"uk garage", "ukg"}:
        if sub_low in {"2-step", "bassline", "speed garage"}:
            return "Electronic", _pick_subgenre_in_parent("Electronic", [sub_clean], CANONICAL_GENRE_TAXONOMY)
        return "Electronic", "UK Garage & 2-Step"
    if g_low == "afrobeats / amapiano":
        if sub_clean in CANONICAL_GENRE_TAXONOMY["Afro"]:
            return "Afro", sub_clean
        return "Afro", "Amapiano & Log Drum Grooves" if "amapiano" in sub_low else "Afrobeats & Afro-Pop"
    if g_low == "indie":
        if sub_low in {"indie soul", "new wave"}:
            return "Rock", _pick_subgenre_in_parent("Rock", [sub_clean], CANONICAL_GENRE_TAXONOMY)
        if sub_low in {"", "general"}:
            return "Rock", "Indie & Indie Rock"
        return "Rock", _pick_subgenre_in_parent("Rock", [sub_clean, "Indie & Indie Rock"], CANONICAL_GENRE_TAXONOMY)
    if g_low in {"alternative", "alternative/punk"}:
        if "punk" in g_low or "punk" in sub_low:
            return "Rock", "Punk & Post-Punk"
        return "Rock", "Alternative & Alternative Rock"
    if g_low in {"funk / soul / r&b", "funk - soul - r&b", "r&b / soul", "r&b - soul"}:
        if sub_low == "soul":
            return "Funk / Soul", "Soul"
        if any(w in sub_low for w in ("classic soul", "funk", "motown", "oldies")):
            return "Funk / Soul", _pick_subgenre_in_parent("Funk / Soul", [sub_clean, "Classic Soul & 70s Funk"], CANONICAL_GENRE_TAXONOMY)
        if sub_low in {"neo-soul", "90's r&b", "new jack swing", "contemporary r&b", "nu-soul"}:
            return "R&B", _pick_subgenre_in_parent("R&B", [sub_clean], CANONICAL_GENRE_TAXONOMY)
        return "R&B", _pick_subgenre_in_parent("R&B", [sub_clean, "Contemporary & Mainstream R&B"], CANONICAL_GENRE_TAXONOMY)

    return normalize_genre_and_subgenre(g_clean, sub_clean, CANONICAL_GENRE_TAXONOMY)


def export_serato_csv(db_path: Optional[Path] = None) -> str:
    """Export all indexed tracks as Serato-compatible CSV with `[Primary Genre] - [Subgenre]`."""
    from db.database import DEFAULT_DB_PATH, list_all_tracks

    target_db = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    tracks = list_all_tracks(db_path=target_db)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Title", "Artist", "Genre", "BPM", "Key", "Filepath", "Source"])
    for tr in tracks:
        genre_col = format_serato_genre(tr.genre or "", tr.subgenre or "")
        bpm_str = f"{tr.bpm:.1f}" if tr.bpm else ""
        writer.writerow([
            tr.title,
            tr.artist,
            genre_col,
            bpm_str,
            tr.camelot_code or tr.musical_key or "",
            tr.filepath,
            tr.source_type,
        ])
    return buf.getvalue()


def import_serato_csv(
    csv_text: str,
    db_path: Optional[Path] = None,
    sync_serato: bool = False,
    taxonomy: Optional[Dict[str, List[str]]] = None,
) -> Dict[str, Any]:
    """
    Import tracks or tag updates from Serato CSV, resolving `genre_aliases` and
    normalizing incoming legacy genres onto the active taxonomy.
    """
    from core.backup_manager import load_backup_config
    from core.file_router import write_id3_genre_tag
    from core.serato_sync import sync_track_to_serato
    from db.database import DEFAULT_DB_PATH, list_all_tracks, list_genre_aliases, upsert_track

    target_db = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    aliases = list_genre_aliases(db_path=target_db)
    if taxonomy and len(taxonomy) > 0:
        active_tax = prune_aliased_taxonomy(taxonomy, aliases=aliases)
    elif target_db.resolve() == DEFAULT_DB_PATH.resolve():
        cfg_tax = load_backup_config().get("taxonomy") or DEFAULT_GENRE_TAXONOMY
        active_tax = clean_active_taxonomy(cfg_tax, aliases=aliases)
    else:
        active_tax = prune_aliased_taxonomy(DEFAULT_GENRE_TAXONOMY, aliases=aliases)

    existing = list_all_tracks(db_path=target_db)
    by_filepath = {t.filepath: t for t in existing}
    by_artist_title = {
        (_compact_alnum(t.artist), _compact_alnum(t.title)): t for t in existing
    }

    reader = csv.DictReader(io.StringIO(csv_text or ""))
    imported_count = 0
    updated_count = 0
    normalized_tracks: List[Dict[str, Any]] = []

    for row in reader:
        norm_row = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
        title = norm_row.get("title") or norm_row.get("name") or norm_row.get("song") or ""
        artist = norm_row.get("artist") or "Unknown Artist"
        raw_g = norm_row.get("primary genre") or norm_row.get("primary_genre") or norm_row.get("genre") or ""
        raw_sg = norm_row.get("subgenre") or norm_row.get("sub-genre") or norm_row.get("sub_genre") or ""
        norm_g, norm_sg = normalize_genre_and_subgenre(
            raw_g,
            raw_sg,
            active_tax,
            aliases=aliases,
        )

        raw_bpm = norm_row.get("bpm") or ""
        bpm_val: Optional[float] = None
        if raw_bpm:
            try:
                parsed_b = float(raw_bpm)
                if parsed_b > 0:
                    bpm_val = round(parsed_b, 2)
            except ValueError:
                bpm_val = None

        musical_key = norm_row.get("key") or norm_row.get("musical_key") or None
        filepath = norm_row.get("filepath") or norm_row.get("location") or norm_row.get("file") or ""
        src_type = norm_row.get("source") or norm_row.get("source_type") or ""
        match = by_filepath.get(filepath) or by_artist_title.get((_compact_alnum(artist), _compact_alnum(title)))

        if match:
            target_fp = match.filepath
            eff_source = "streaming" if match.source_type == "streaming" else "local"
            old_g, old_sg = match.genre, match.subgenre
            eff_bpm = bpm_val if bpm_val is not None else match.bpm
            eff_key = musical_key or match.musical_key
            updated = upsert_track(
                filepath=target_fp,
                title=title or match.title,
                artist=artist if artist != "Unknown Artist" else match.artist,
                genre=norm_g or match.genre,
                subgenre=norm_sg or match.subgenre,
                bpm=eff_bpm,
                musical_key=eff_key,
                source_type=eff_source,  # type: ignore[arg-type]
                cloud_id=match.cloud_id,
                db_path=target_db,
            )
            updated_count += 1
            if sync_serato and norm_g:
                if eff_source == "local" and Path(target_fp).is_file():
                    write_id3_genre_tag(Path(target_fp), norm_g, norm_sg)
                sync_track_to_serato(
                    filepath=target_fp,
                    primary_genre=norm_g,
                    subgenre=norm_sg,
                    old_filepath=target_fp,
                    old_genre=old_g,
                    old_subgenre=old_sg,
                    source_type=eff_source,
                )
            normalized_tracks.append(updated.to_dict())
        elif filepath or (title and norm_g):
            eff_fp = filepath or f"streaming://csv/{_compact_alnum(artist)}_{_compact_alnum(title)}"
            eff_source = "streaming" if (src_type == "streaming" or "://" in eff_fp) else "local"
            cloud_id = None
            if eff_source == "streaming" and "://" in eff_fp:
                prov = eff_fp.split("://", 1)[1].split("/", 1)[0]
                tid = eff_fp.rstrip("/").split("/")[-1]
                cloud_id = f"{prov}:{tid}"
            inserted = upsert_track(
                filepath=eff_fp,
                title=title or Path(eff_fp).stem,
                artist=artist,
                genre=norm_g,
                subgenre=norm_sg,
                bpm=bpm_val,
                musical_key=musical_key,
                source_type=eff_source,  # type: ignore[arg-type]
                cloud_id=cloud_id,
                db_path=target_db,
            )
            imported_count += 1
            if sync_serato and norm_g:
                if eff_source == "local" and Path(eff_fp).is_file():
                    write_id3_genre_tag(Path(eff_fp), norm_g, norm_sg)
                sync_track_to_serato(
                    filepath=eff_fp,
                    primary_genre=norm_g,
                    subgenre=norm_sg,
                    source_type=eff_source,
                )
            normalized_tracks.append(inserted.to_dict())

    return {
        "ok": True,
        "imported_count": imported_count,
        "updated_count": updated_count,
        "tracks": normalized_tracks,
    }


def migrate_legacy_database_and_crates(
    db_path: Optional[Path] = None,
    subcrates_dir: Optional[Path] = None,
    library_root: Optional[Path] = None,
    config_path: Optional[Path] = None,
    sync_serato: bool = True,
) -> Dict[str, Any]:
    """
    Idempotently migrate all existing tracks, backup_config taxonomy, crate_exports,
    and binary `.crate` files from legacy duplicate genres onto the canonical
    20 Primary Genres while preserving all custom subgenres and audio/cue integrity.
    """
    from core.backup_manager import DEFAULT_BACKUP_CONFIG_PATH, load_backup_config, save_backup_config
    from core.file_router import DEFAULT_LIBRARY_ROOT, route_audio_file, sanitize_folder_name, write_id3_genre_tag
    from core.serato_crate import (
        DEFAULT_SERATO_SUBCRATES_DIR,
        SERATO_NESTED_DELIMITER,
        add_tracks_to_crate,
        read_crate_file,
        update_genre_crates,
    )
    from core.serato_sync import sync_track_to_serato
    from db.database import DEFAULT_DB_PATH, get_connection, list_all_tracks, upsert_track

    target_db = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    crates_dir = Path(subcrates_dir).expanduser() if subcrates_dir is not None else DEFAULT_SERATO_SUBCRATES_DIR
    lib_root = Path(library_root).expanduser() if library_root is not None else DEFAULT_LIBRARY_ROOT
    cfg_path = Path(config_path) if config_path is not None else DEFAULT_BACKUP_CONFIG_PATH

    tracks = list_all_tracks(db_path=target_db)
    migrated_tracks = 0
    removed_crate_files: List[str] = []

    for tr in tracks:
        if not tr.genre or not tr.genre.strip():
            continue
        new_g, new_sg = migrate_track_classification(tr.genre, tr.subgenre or "")
        if (new_g, new_sg) == (tr.genre, tr.subgenre):
            continue

        old_g, old_sg = tr.genre, tr.subgenre
        old_fp = tr.filepath
        target_fp = old_fp

        if tr.source_type == "local" and "://" not in old_fp and Path(old_fp).is_file():
            route_res = route_audio_file(
                filepath=old_fp,
                primary_genre=new_g,
                subgenre=new_sg,
                mode="move",
                library_root=lib_root,
            )
            target_fp = str(route_res.target_path)
            write_id3_genre_tag(Path(target_fp), new_g, new_sg)
            if target_fp != old_fp:
                with get_connection(target_db) as conn:
                    conn.execute("DELETE FROM tracks WHERE filepath = ?", (old_fp,))

        upsert_track(
            filepath=target_fp,
            title=tr.title,
            artist=tr.artist,
            genre=new_g,
            subgenre=new_sg,
            bpm=tr.bpm,
            musical_key=tr.musical_key,
            source_type="streaming" if tr.source_type == "streaming" else "local",
            cloud_id=tr.cloud_id,
            db_path=target_db,
        )

        if crates_dir.is_dir():
            update_genre_crates(
                filepath=target_fp,
                primary_genre=new_g,
                subgenre=new_sg,
                subcrates_dir=crates_dir,
            )
        if sync_serato:
            sync_track_to_serato(
                filepath=target_fp,
                primary_genre=new_g,
                subgenre=new_sg,
                old_filepath=old_fp,
                old_genre=old_g,
                old_subgenre=old_sg,
                source_type=tr.source_type,
                subcrates_dir=crates_dir,
            )
        migrated_tracks += 1

    # Merge & clean up any remaining legacy binary .crate files and crate_exports
    legacy_crate_prefixes: List[Tuple[str, str]] = [
        ("Afrobeats - Amapiano", "Afro"),
        ("EDM", "Electronic"),
        ("Drum & Bass", "Electronic"),
        ("UK Garage", "Electronic"),
        ("Indie", "Rock"),
        ("Alternative", "Rock"),
        ("Funk - Soul - R&B", "Funk / Soul"),
        ("R&B - Soul", "R&B"),
    ]
    if crates_dir.is_dir():
        for old_safe_p, canon_g in legacy_crate_prefixes:
            canon_safe_p = sanitize_folder_name(canon_g)
            old_parent_c = crates_dir / f"{old_safe_p}.crate"
            if old_parent_c.is_file():
                parsed_p = read_crate_file(old_parent_c)
                if parsed_p.tracks:
                    add_tracks_to_crate(crates_dir / f"{canon_safe_p}.crate", parsed_p.tracks)
                old_parent_c.unlink(missing_ok=True)
                removed_crate_files.append(old_parent_c.name)

            for old_sub_c in list(crates_dir.glob(f"{old_safe_p}{SERATO_NESTED_DELIMITER}*.crate")):
                sub_stem = old_sub_c.stem.split(SERATO_NESTED_DELIMITER, 1)[1]
                mapped_g, mapped_sg = migrate_track_classification(old_safe_p, sub_stem)
                dest_sub_c = crates_dir / f"{sanitize_folder_name(mapped_g)}{SERATO_NESTED_DELIMITER}{sanitize_folder_name(mapped_sg)}.crate"
                parsed_s = read_crate_file(old_sub_c)
                if parsed_s.tracks:
                    add_tracks_to_crate(crates_dir / f"{sanitize_folder_name(mapped_g)}.crate", parsed_s.tracks)
                    add_tracks_to_crate(dest_sub_c, parsed_s.tracks)
                old_sub_c.unlink(missing_ok=True)
                removed_crate_files.append(old_sub_c.name)

    # Clean stale legacy crate_exports entries
    with get_connection(target_db) as conn:
        legacy_crate_names = [
            "Afrobeats / Amapiano",
            "EDM",
            "Drum & Bass",
            "UK Garage",
            "Indie",
            "Alternative",
            "Funk / Soul / R&B",
            "R&B / Soul",
        ]
        for lg in legacy_crate_names:
            conn.execute("DELETE FROM crate_exports WHERE crate_name = ? OR crate_name LIKE ?", (lg, f"{lg} / %"))

    # Normalize backup_config taxonomy without resurrecting merged/deleted tags
    if cfg_path.is_file():
        from db.database import list_genre_aliases

        cfg = load_backup_config(config_path=cfg_path)
        aliases = list_genre_aliases(db_path=target_db)
        existing_tax = cfg.get("taxonomy") or {}
        has_legacy_keys = any(
            str(k or "").strip().lower() in LEGACY_DUPLICATE_PRIMARY_GENRES
            for k in existing_tax.keys()
        )
        if has_legacy_keys:
            norm_tax = normalize_taxonomy_dict(existing_tax, aliases=aliases)
        else:
            norm_tax = clean_active_taxonomy(existing_tax, aliases=aliases)
        save_backup_config(
            {"taxonomy": norm_tax, "legacy_taxonomy_migrated": True},
            config_path=cfg_path,
        )

    return {
        "ok": True,
        "migrated_tracks": migrated_tracks,
        "removed_crates": removed_crate_files,
    }
