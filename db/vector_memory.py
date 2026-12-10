#!/usr/bin/env python3
"""
CrateForge Acoustic & Textual Vector Memory Engine (`db/vector_memory.py`).

Provides deterministic, offline-capable multi-modal embeddings for DJ tracks:
1. Acoustic & Harmonic Embedding (16-D L2-normalized float vector):
   - Camelot Wheel circular harmonic coordinates (`cos(2πk/12)`, `sin(2πk/12)`, mode A/B)
   - Tempo linear & octave-invariant cyclic BPM features
   - Genre/Sub-Genre energy, warmth, sub-bass weight, percussion density, and peak-hour profile
2. Textual Semantic Embedding (64-D L2-normalized float vector):
   - Domain-aware DJ concept projection + hashed n-gram representation across artist,
     title, genre, sub-genre, mood descriptors, and harmonic/tempo tier tags.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Dict, List, Optional, Tuple

# Mapping from standard musical keys to Camelot codes
MUSICAL_KEY_TO_CAMELOT: Dict[str, str] = {
    "ABM": "1A", "G#M": "1A", "B": "1B", "CB": "1B",
    "EBM": "2A", "D#M": "2A", "F#": "2B", "GB": "2B",
    "BBM": "3A", "A#M": "3A", "DB": "3B", "C#": "3B",
    "FM": "4A", "AB": "4B", "G#": "4B",
    "CM": "5A", "EB": "5B", "D#": "5B",
    "GM": "6A", "BB": "6B", "A#": "6B",
    "DM": "7A", "F": "7B",
    "AM": "8A", "C": "8B",
    "EM": "9A", "G": "9B",
    "BM": "10A", "D": "10B",
    "F#M": "11A", "GBM": "11A", "A": "11B",
    "C#M": "12A", "DBM": "12A", "E": "12B",
}

# Curated acoustic & mood profiles per genre / sub-genre keyword
GENRE_ACOUSTIC_PROFILES: Dict[str, Tuple[float, float, float, float, str]] = {
    # keyword: (energy, warmth, bass_weight, percussion_density, mood_descriptors)
    "deep house": (0.58, 0.90, 0.78, 0.62, "warm late-night hypnotic soulful groove lounge sunset"),
    "soulful, deep & jazzy house": (0.62, 0.92, 0.76, 0.66, "warm rhodes jazzy soulful deep house groove"),
    "classic 80s/90s house & club": (0.72, 0.88, 0.74, 0.72, "classic chicago piano diva club house"),
    "progressive, electro & mainstage house": (0.86, 0.55, 0.86, 0.86, "mainstage progressive festival uplifting house"),
    "classic house": (0.70, 0.88, 0.72, 0.70, "classic chicago vocal piano uplifting soulful dancefloor"),
    "tech house": (0.82, 0.55, 0.86, 0.88, "rolling bassline club punchy percussive groove peak"),
    "afro house": (0.76, 0.85, 0.80, 0.92, "organic tribal polyrhythmic percussion spiritual sunset"),
    "afro-house & diaspora": (0.76, 0.85, 0.80, 0.92, "organic afro house diaspora tribal percussion sunset"),
    "afrobeats & afro-pop": (0.72, 0.82, 0.80, 0.84, "afrobeats afro-pop syncopated bounce groove"),
    "amapiano & log drum grooves": (0.74, 0.78, 0.92, 0.88, "amapiano log drum deep south african piano groove"),
    "baile funk & global percussion": (0.86, 0.58, 0.92, 0.92, "baile funk global percussion syncopated bounce"),
    "afro": (0.74, 0.82, 0.82, 0.88, "afrobeats amapiano afro house syncopated global percussion"),
    "house": (0.68, 0.80, 0.75, 0.72, "four-on-the-floor dance club groove vocal house"),
    "detroit & classic techno": (0.84, 0.55, 0.86, 0.88, "detroit classic analog underground techno"),
    "peak-time & melodic techno": (0.90, 0.45, 0.90, 0.92, "peak-time warehouse melodic dark driving techno"),
    "peak time": (0.94, 0.35, 0.92, 0.95, "warehouse relentless driving peak-time industrial dark energy"),
    "melodic techno": (0.80, 0.65, 0.82, 0.78, "arpeggio atmospheric progressive emotional synth afterhours"),
    "minimal": (0.64, 0.50, 0.76, 0.74, "stripped microhouse hypnotic dubby late-night underground"),
    "acid": (0.88, 0.45, 0.88, 0.86, "squelchy 303 resonant rave warehouse acid"),
    "techno": (0.88, 0.40, 0.90, 0.90, "driving industrial detroit underground warehouse dark"),
    "liquid": (0.74, 0.84, 0.82, 0.86, "rolling breakbeat atmospheric soulful liquid melodic fast"),
    "neurofunk": (0.96, 0.25, 0.96, 0.96, "aggressive reese bass technical dark heavy dnb"),
    "drum & bass": (0.86, 0.55, 0.90, 0.94, "breakbeat jungle fast high-energy bassline"),
    "edm & festival mainstage": (0.92, 0.48, 0.90, 0.90, "edm festival mainstage big room drop anthem"),
    "uk garage & 2-step": (0.75, 0.78, 0.82, 0.84, "2-step shuffled skippy vocal uk garage bassline"),
    "bmore, jersey club & juke": (0.90, 0.52, 0.92, 0.94, "jersey club bmore juke triplet kick bounce"),
    "electro, dubstep & future bass": (0.84, 0.55, 0.92, 0.82, "electro dubstep future bass sub wobble synth"),
    "trance & progressive": (0.86, 0.62, 0.82, 0.86, "trance progressive euphoric arpeggio anthem"),
    "electronic": (0.84, 0.58, 0.88, 0.86, "electronic club bass dnb ukg jersey edm trance"),
    "uk garage": (0.75, 0.78, 0.82, 0.84, "2-step shuffled skippy vocal london bassline"),
    "disco": (0.76, 0.94, 0.68, 0.72, "funky boogie strings nu-disco uplifting joyful"),
    "funk / soul": (0.66, 0.95, 0.72, 0.68, "classic soul 70s funk motown oldies drum breaks horn"),
    "gospel": (0.64, 0.95, 0.65, 0.60, "gospel choir inspirational organ uplifting vocal"),
    "hip-hop": (0.66, 0.75, 0.88, 0.68, "boom-bap trap 808 lyrical bounce rap hip hop"),
    "hip hop": (0.66, 0.75, 0.88, 0.68, "boom-bap trap 808 lyrical bounce"),
    "r&b": (0.52, 0.92, 0.74, 0.55, "smooth soulful vocal slow-jam neo-soul 90s r&b warm"),
    "dancehall": (0.78, 0.72, 0.88, 0.86, "dancehall bashment riddim syncopated bounce"),
    "reggae": (0.54, 0.90, 0.82, 0.64, "roots reggae dub lovers rock offbeat skank"),
    "latin": (0.80, 0.78, 0.86, 0.88, "reggaeton urbano moombahton salsa bachata mambo dembow"),
    "jazz": (0.48, 0.94, 0.56, 0.54, "acoustic spiritual jazz funk fusion swing warm horns"),
    "blues": (0.42, 0.92, 0.52, 0.44, "classic delta electric soul blues raw guitar vocal"),
    "country / folk": (0.46, 0.90, 0.45, 0.48, "country folk acoustic singer songwriter warm story"),
    "downtempo / lo-fi": (0.38, 0.92, 0.68, 0.52, "trip-hop lo-fi chill beats instrumental soulection warm"),
    "dj tools": (0.78, 0.65, 0.80, 0.84, "dj tools intro transition remix edit acapella stem"),
    "pop": (0.74, 0.82, 0.72, 0.74, "pop classic throwback top 40 electropop vocal hook"),
    "rock": (0.78, 0.74, 0.68, 0.78, "classic arena rock alternative punk indie guitar"),
    "soundtrack / holiday": (0.52, 0.85, 0.62, 0.54, "holiday christmas halloween soundtrack movie theme"),
}

# Semantic concept anchors for the first 24 dimensions of the 64-D textual vector
SEMANTIC_CONCEPT_ANCHORS: List[Tuple[str, List[str]]] = [
    ("house", ["house", "four-on-the-floor", "chicago", "defected"]),
    ("deep", ["deep", "submerged", "dub", "hypnotic", "lounge", "warm"]),
    ("classic", ["classic", "vintage", "retro", "90s", "80s", "vocal", "piano", "organ"]),
    ("techno", ["techno", "detroit", "industrial", "warehouse", "berlin", "bells"]),
    ("peak_time", ["peak", "prime", "mainroom", "banger", "driving", "relentless", "hard"]),
    ("melodic", ["melodic", "arpeggio", "progressive", "emotional", "ethereal", " euphoria"]),
    ("soulful", ["soulful", "soul", "gospel", "jazzy", "organic", "warmth", "rhodes"]),
    ("dnb_breaks", ["drum", "bass", "dnb", "liquid", "jungle", "breakbeat", "calibre"]),
    ("minimal_dub", ["minimal", "dub", "micro", "stripped", "chord", "atmosphere"]),
    ("afro_tribal", ["afro", "tribal", "percussion", "conga", "shaker", "poly"]),
    ("disco_funk", ["disco", "funk", "boogie", "groove", "synth", "nu-disco"]),
    ("late_night", ["late-night", "afterhours", "underground", "dark", "shadow", "tunnel"]),
    ("sunset_warmup", ["sunset", "rooftop", "opener", "warm-up", "warmup", "chill", "lounge"]),
    ("vocal_anthem", ["vocal", "anthem", "singalong", "diva", "chorus", "lyrics", "feel"]),
    ("bass_heavy", ["bass", "sub", "808", "reese", "low-end", "heavy", "gritty"]),
    ("fast_tempo", ["fast", "135", "138", "140", "170", "174", "high-speed", "energetic"]),
    ("mid_tempo", ["120", "122", "124", "125", "126", "128", "steady", "groovy"]),
    ("slow_tempo", ["slow", "downtempo", "90", "100", "105", "110", "laid-back"]),
    ("minor_key", ["minor", "1a", "2a", "3a", "4a", "5a", "6a", "7a", "8a", "9a", "10a", "11a", "12a", "moody"]),
    ("major_key", ["major", "1b", "2b", "3b", "4b", "5b", "6b", "7b", "8b", "9b", "10b", "11b", "12b", "bright"]),
    ("streaming", ["streaming", "tidal", "beatport", "cloud"]),
    ("local", ["local", "mp3", "aiff", "wav", "flac", "vinyl"]),
    ("edit_remix", ["edit", "remix", "dub", "vip", "rework", "bootleg", "mix"]),
    ("harmonic_camelot", ["camelot", "harmonic", "key", "transition", "blend"]),
]


def normalize_camelot_key(raw_key: Optional[str]) -> Optional[str]:
    """
    Convert any standard musical key or Camelot string into canonical Camelot format
    (`1A`..`12A` or `1B`..`12B`).
    """
    if not raw_key:
        return None
    cleaned = raw_key.strip().upper().replace(" ", "")
    # Direct Camelot match (e.g., "5A", "12B", or "4A_5A")
    m = re.match(r"^(1[0-2]|[1-9])([AB])", cleaned)
    if m:
        return f"{m.group(1)}{m.group(2)}"

    # Musical key lookup
    cleaned_musical = cleaned.replace("MINOR", "M").replace("MIN", "M").replace("MAJOR", "").replace("MAJ", "")
    return MUSICAL_KEY_TO_CAMELOT.get(cleaned_musical)


def parse_camelot_components(camelot: Optional[str]) -> Optional[Tuple[int, str]]:
    """Return `(hour_1_to_12, letter_A_or_B)` from a normalized Camelot string."""
    norm = normalize_camelot_key(camelot)
    if not norm:
        return None
    return int(norm[:-1]), norm[-1]


def get_harmonic_neighbors(camelot: Optional[str]) -> List[str]:
    """
    Return all harmonically compatible Camelot keys on the Circle of Fifths:
    - Exact match (`5A`)
    - -1 and +1 hour steps (`4A`, `6A`)
    - Relative Major/Minor (`5B`)
    """
    parsed = parse_camelot_components(camelot)
    if not parsed:
        return []
    hour, letter = parsed
    prev_hour = 12 if hour == 1 else hour - 1
    next_hour = 1 if hour == 12 else hour + 1
    alt_letter = "B" if letter == "A" else "A"
    return [
        f"{hour}{letter}",
        f"{prev_hour}{letter}",
        f"{next_hour}{letter}",
        f"{hour}{alt_letter}",
    ]


def l2_normalize(vec: List[float]) -> List[float]:
    """L2-normalize a float vector so cosine similarity equals dot product."""
    norm = math.sqrt(sum(x * x for x in vec))
    if norm < 1e-12:
        return [0.0 for _ in vec]
    return [round(x / norm, 6) for x in vec]


def infer_energy_and_profile(
    genre: str,
    subgenre: str,
    bpm: Optional[float],
) -> Tuple[float, float, float, float, str]:
    """
    Infer `(energy, warmth, bass_weight, percussion_density, mood_keywords)`
    from genre, sub-genre, and BPM.
    """
    combined = f"{genre} {subgenre}".lower()
    energy, warmth, bass, perc, moods = (0.70, 0.70, 0.75, 0.75, "club dance electronic dj")

    # Match most specific sub-genre first
    for key, profile in GENRE_ACOUSTIC_PROFILES.items():
        if key in subgenre.lower():
            energy, warmth, bass, perc, moods = profile
            break
    else:
        for key, profile in GENRE_ACOUSTIC_PROFILES.items():
            if key in combined:
                energy, warmth, bass, perc, moods = profile
                break

    if bpm is not None and bpm > 0:
        # Adjust energy slightly by BPM deviation from 124 BPM baseline
        bpm_factor = max(-0.15, min(0.15, (bpm - 124.0) / 100.0))
        energy = max(0.1, min(0.99, energy + bpm_factor))

    return round(energy, 4), round(warmth, 4), round(bass, 4), round(perc, 4), moods


def compute_acoustic_embedding(
    bpm: Optional[float],
    musical_key: Optional[str],
    genre: str,
    subgenre: str,
) -> List[float]:
    """
    Compute a 16-dimensional L2-normalized acoustic & harmonic feature vector:
    [0..2]  : Camelot harmonic circle coordinates (cos θ, sin θ, mode A=-0.5 / B=+0.5)
    [3..6]  : BPM tempo features (normalized linear BPM, cyclic octave cos/sin, tempo tier)
    [7..10] : Acoustic energy, warmth, sub-bass weight, percussion density
    [11..15]: Genre family coordinates (House, Techno, Bass/DnB, Disco/Soul, HipHop/OpenFormat)
    """
    parsed_key = parse_camelot_components(musical_key)
    if parsed_key is not None:
        hour, letter = parsed_key
        angle = 2.0 * math.pi * ((hour - 1) / 12.0)
        key_cos = math.cos(angle)
        key_sin = math.sin(angle)
        key_mode = 0.5 if letter == "B" else -0.5
    else:
        key_cos, key_sin, key_mode = 0.0, 0.0, 0.0

    effective_bpm = bpm if (bpm is not None and bpm > 0) else 124.0
    norm_bpm = max(0.0, min(1.5, (effective_bpm - 70.0) / 110.0))
    # Octave-invariant tempo angle (so 87 BPM and 174 BPM align harmonically)
    bpm_angle = 2.0 * math.pi * (math.log2(max(effective_bpm, 40.0) / 60.0) % 1.0)
    bpm_cos = math.cos(bpm_angle)
    bpm_sin = math.sin(bpm_angle)
    tempo_tier = 1.0 if effective_bpm >= 132.0 else (0.6 if effective_bpm >= 118.0 else 0.3)

    energy, warmth, bass, perc, _ = infer_energy_and_profile(genre, subgenre, bpm)

    g_low = f"{genre} {subgenre}".lower()
    fam_house = 1.0 if "house" in g_low else 0.1
    fam_techno = 1.0 if ("techno" in g_low or "peak" in g_low or "minimal" in g_low or "acid" in g_low) else 0.1
    fam_bass = 1.0 if ("drum" in g_low or "bass" in g_low or "liquid" in g_low or "garage" in g_low) else 0.1
    fam_soul = 1.0 if ("disco" in g_low or "soul" in g_low or "classic" in g_low or "deep" in g_low) else 0.1
    fam_open = 1.0 if ("hip" in g_low or "r&b" in g_low or "pop" in g_low) else 0.1

    raw_vec = [
        key_cos,
        key_sin,
        key_mode,
        norm_bpm,
        bpm_cos * 0.5,
        bpm_sin * 0.5,
        tempo_tier,
        energy,
        warmth,
        bass,
        perc,
        fam_house,
        fam_techno,
        fam_bass,
        fam_soul,
        fam_open,
    ]
    return l2_normalize(raw_vec)


def build_textual_summary(
    title: str,
    artist: str,
    bpm: Optional[float],
    musical_key: Optional[str],
    genre: str,
    subgenre: str,
    source_type: str = "local",
) -> str:
    """
    Synthesize a rich natural-language descriptor string for a track used by both
    the semantic embedding engine and conversational crate retrieval.
    """
    camelot = normalize_camelot_key(musical_key) or (musical_key or "Unknown Key")
    neighbors = get_harmonic_neighbors(camelot)
    energy, warmth, _, _, moods = infer_energy_and_profile(genre, subgenre, bpm)
    bpm_str = f"{bpm:.1f} BPM" if bpm else "Unknown BPM"
    energy_label = (
        "Peak-Hour High Energy"
        if energy >= 0.85
        else ("Mid-Set Driving Groove" if energy >= 0.65 else "Warm-Up / Late-Night Deep Vibe")
    )
    neighbor_str = f" (Harmonic matches: {', '.join(neighbors)})" if neighbors else ""

    return (
        f"{artist} - {title} | Genre: {genre} / {subgenre} | Tempo: {bpm_str} | "
        f"Key: {camelot}{neighbor_str} | Profile: {energy_label} (Energy {energy:.2f}, Warmth {warmth:.2f}) | "
        f"Vibe: {moods} | Source: {source_type}"
    )


def compute_textual_embedding(text: str) -> List[float]:
    """
    Compute a 64-dimensional L2-normalized semantic vector from text:
    - Dimensions [0..23] : Curated DJ domain concept anchor activations
    - Dimensions [24..63]: Deterministic signed feature hashing over word & character n-grams
    """
    lowered = text.lower()
    tokens = re.findall(r"[a-z0-9#&+-]+", lowered)
    token_set = set(tokens)

    vec = [0.0] * 64

    # 1. Concept Anchor Activations (Dims 0..23)
    for idx, (_, keywords) in enumerate(SEMANTIC_CONCEPT_ANCHORS):
        score = 0.0
        for kw in keywords:
            if kw in token_set:
                score += 1.0
            elif kw in lowered:
                score += 0.6
        vec[idx] = min(2.0, score)

    # 2. Signed Feature Hashing over unigrams, bigrams, and char trigrams (Dims 24..63)
    features: List[Tuple[str, float]] = []
    for tok in tokens:
        features.append((f"w:{tok}", 1.0))
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                features.append((f"c:{tok[i:i+3]}", 0.35))
    for i in range(len(tokens) - 1):
        features.append((f"b:{tokens[i]}_{tokens[i+1]}", 0.8))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=4).digest()
        bucket = 24 + (digest[0] % 40)
        sign = 1.0 if (digest[1] & 1) == 0 else -1.0
        vec[bucket] += sign * weight

    return l2_normalize(vec)


def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    """Compute cosine similarity between two L2-normalized vectors."""
    if len(vec_a) != len(vec_b) or not vec_a:
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    return round(max(-1.0, min(1.0, dot)), 4)
