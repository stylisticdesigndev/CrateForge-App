"""
Knowledge-based & Audio-Vibe Genre / Sub-Genre Suggestion Engine for CrateForge.

Designed specifically to avoid naive artist-level labeling (e.g. labeling Drake's
*One Dance* as Hip-Hop simply because the artist primarily makes Hip-Hop).
Instead, every suggestion synthesizes five track-specific evidence layers:
  1. Audio DSP Feel & Groove Analysis (via `/usr/bin/afconvert` -> pure Python PCM analysis)
     - Sub-bass weight, midrange vocal/chord warmth, high-end shaker/hat air
     - Four-on-the-floor kick pulse vs syncopated 3-3-2 / dembow bounce vs halftime / acoustic
  2. Serato Library & Streaming Playlist Context
     - Curated playlists, ID3/Serato remixers, album/label/grouping/comments
  3. Recording-Level Knowledge Tags (disk-cached MusicBrainz recording query)
     - Filters out overly broad artist defaults when track-level style tags exist
  4. Sonic & Remix Neighbor Consensus in CrateForge's library
     - Matches similar BPM/groove/remix DNA rather than blindly copying artist tags
  5. Optional Grounded BYOM LLM Musicology Curator (Gemini/OpenAI/Anthropic/Ollama/Custom)
"""

import json
import math
import os
import re
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from array import array
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.streaming_adapter import PROVIDER_CONFIG, SERATO_APP_SUPPORT_LIBRARY_DIR
from core.taxonomy import CANONICAL_GENRE_TAXONOMY, normalize_genre_and_subgenre, prune_aliased_taxonomy
from db.database import (
    DEFAULT_DB_PATH,
    IndexedTrack,
    get_track_by_id,
    list_all_tracks,
    list_genre_aliases,
    resolve_genre_alias,
)


def _extract_json_block(text: str) -> Any:
    """Safely extract the first JSON object from an LLM response string."""
    raw = (text or "").strip()
    if not raw:
        return None
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I | re.S).strip()
    try:
        return json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, flags=re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
        return None

MB_CACHE_PATH = Path(tempfile.gettempdir()) / "crateforge_knowledge_v2.json"
DSP_CACHE_PATH = Path(tempfile.gettempdir()) / "crateforge_audio_vibe_v2.json"
_LAST_MB_CALL_TS = 0.0
WIKI_USER_AGENT = "CrateForgeDJ/1.0 (https://github.com/crateforge; desktop-audio-curator)"

GENERIC_BROAD_TAGS = {
    "pop",
    "pop music",
    "hip hop",
    "hip-hop",
    "hip-hop/rap",
    "rap",
    "pop rap",
    "r&b/soul",
    "music",
    "electronic",
    "dance",
    "urban",
    "mainstream",
    "charts",
}

SPECIFIC_STYLE_RULES: List[Tuple[str, str, str, Tuple[str, ...]]] = [
    # (pattern, canonical_genre, canonical_subgenre, vibe_tags)
    (r"\bdancehall\b|\bbashment\b|\briddim\b", "Dancehall", "Modern Dancehall & Bashment", ("Syncopated Dembow / Riddim", "Caribbean Bounce")),
    (r"\blovers rock\b", "Reggae", "Lovers Rock & Reggae Fusion", ("Warm Offbeat Skank", "Lovers Rock Groove")),
    (r"\breggae\b|\broots\b|\bdubwise\b", "Reggae", "Roots Reggae & Dub", ("Offbeat Skank", "Warm Dub Bass")),
    (r"\bsoca\b|\bcalypso\b", "Dancehall", "Modern Dancehall & Bashment", ("Carnival Brass & Drive", "High-Energy Caribbean")),
    (r"\bamapiano\b|\blog drum\b", "Afro", "Amapiano & Log Drum Grooves", ("Log-Drum Bounce", "Deep South African Groove")),
    (r"\bafro[\s\-]?house\b|\bafro\s*(?:extended\s*)?(?:mix|edit|dub|version)\b|\brivo\b|\bkeinemusik\b|\bkloud\b|\bblack coffee\b|\brampa\b|\b&me\b", "Afro", "Afro House", ("Tribal Four-on-the-Floor", "Organic Percussion")),
    (r"\bafro[\s\-]?beats?\b|\bafro[\s\-]?pop\b|\bafro[\s\-]?fusion\b|\balte\b|\balté\b", "Afro", "Afrobeats & Afro-Pop", ("Syncopated West African Bounce", "Warm Melodic Groove")),
    (r"\bbaile funk\b|\bfunk carioca\b", "Afro", "Baile Funk & Global Percussion", ("Tamborzão Syncopation", "Heavy Rio Sub")),
    (r"\buk funky\b|\btropical house\b", "House", "Tropical / UK Funky", ("Marimba / Steelpan Warmth", "Island House Bounce")),
    (r"\bnu[\s\-]?disco\b|\bjay vegas\b|\bdisco house\b", "Disco", "Nu-Disco", ("Funky Bassline", "Four-on-the-Floor Disco Groove")),
    (r"\bboogie\b|\bsynth[\s\-]?funk\b|\bpost[\s\-]?disco\b", "Disco", "80s Boogie & Post-Disco", ("Analog Synth Bass", "80s Boogie Pocket")),
    (r"\bdisco\b", "Disco", "70s Classic Disco", ("Four-on-the-Floor Strings", "Classic Disco Groove")),
    (r"\btech house\b", "House", "Tech House", ("Driving Tech Kick", "Rolling Club Bassline")),
    (r"\bsoulful house\b|\bjazz house\b", "House", "Soulful House", ("Warm Fender Rhodes / Brass", "Four-on-the-Floor")),
    (r"\bdeep house\b|\bmatt max\b", "House", "Deep House", ("Warm Sub Chords", "Hypnotic 4/4 Groove")),
    (r"\bmelodic house\b|\borganic house\b|\bprogressive house\b", "House", "Progressive, Electro & Mainstage House", ("Atmospheric Synth Pads", "Rolling 4/4")),
    (r"\bpiano house\b|\bclassic house\b|\bchicago house\b", "House", "Classic House", ("Uplifting Piano Chords", "90s Club 4/4")),
    (r"\bdetroit techno\b|\bclassic techno\b", "Techno", "Detroit & Classic Techno", ("Classic Detroit Synth", "Driving 4/4")),
    (r"\bmelodic techno\b|\bpeak[\s\-]?time\b|\btechno\b", "Techno", "Peak-Time & Melodic Techno", ("Driving Kick & Synth", "Warehouse 4/4")),
    (r"\bfuture garage\b|\bpost[\s\-]?dubstep\b|\bdubstep\b|\bfuture bass\b", "Electronic", "Electro, Dubstep & Future Bass", ("Atmospheric Sub", "Heavy Bass Design")),
    (r"\buk garage\b|\b2[\s\-]?step\b|\bbassline\b", "Electronic", "UK Garage & 2-Step", ("Shuffled 2-Step Hi-Hats", "Warm Sub Bounce")),
    (r"\bdrum and bass\b|\bdrum & bass\b|\bdnb\b|\bjungle\b|\bliquid funk\b", "Electronic", "Drum & Bass (Liquid, Jungle & Jump-Up)", ("Fast Breakbeats (~170+ BPM)", "Rolling Sub")),
    (r"\bjersey club\b|\bbaltimore club\b|\bbmore\b|\bjuke\b", "Electronic", "Bmore, Jersey Club & Juke", ("Bed-Squeak & Triplet Kick (~138 BPM)", "Chopped Vocal Stabs")),
    (r"\btrance\b", "Electronic", "Trance & Progressive", ("Arpeggiated Lead", "Hands-Up Euphoric Build")),
    (r"\bedm\b|\bfestival\b|\bbig room\b", "Electronic", "EDM & Festival Mainstage", ("High-Energy Drop", "Mainstage Synth")),
    (r"\bmoot?own\b|\bmotown\b|\boldies\b", "Funk / Soul", "Motown & Oldies", ("Vintage Horn & Bass Pocket", "Classic Motown Groove")),
    (r"\bdrum break\b|\bfunk\b|\bclassic soul\b", "Funk / Soul", "Classic Soul & 70s Funk", ("Syncopated Live Drum Break", "Warm Brass & Bass")),
    (r"\bsalsa\b|\bbachata\b|\bmambo\b", "Latin", "Salsa, Bachata & Mambo", ("Classic Latin Percussion", "Montuno & Brass")),
    (r"\bmoombahton\b", "Latin", "Moombahton & Latin Club", ("Heavy 108 BPM Dembow", "Latin Club Bass")),
    (r"\breggaeton\b|\bperreo\b|\bdembow\b|\blatin urban\b|\burbano\b", "Latin", "Reggaeton & Urbano", ("Classic Dembow Boom-Ch-Boom-Chick", "Club Bounce")),
    (r"\bsynth[\s\-]?pop\b|\bsynthwave\b|\belectropop\b", "Pop", "Modern Pop & Electropop", ("Polished Synth Hook", "Steady Driving Pulse")),
    (r"\bgospel\b|\bchristian\b", "Gospel", "Traditional & Contemporary Gospel", ("Uplifting Choir Harmony", "Organ & Soul Groove")),
    (r"\bcountry\b|\bfolk\b|\bsinger[\s\-]?songwriter\b", "Country / Folk", "Folk & Acoustic", ("Acoustic Strumming", "Warm Storytelling")),
    (r"\blo[\s\-]?fi\b|\btrip[\s\-]?hop\b|\bsoulection\b|\bchill beat\b|\bbeat tape\b", "Downtempo / Lo-Fi", "Trip-Hop, Lo-Fi & Chill Beats", ("Dusty Swung Drums", "Warm Downtempo Rhodes")),
    (r"\bacapella\b|\bstem\b|\bintro\b|\btransition\b|\bdj tool\b", "DJ Tools", "DJ Tools, Intros & Transitions", ("DJ Utility Structure", "Clean 8-Bar Intro")),
    (r"\bholiday\b|\bchristmas\b|\bhalloween\b|\bsoundtrack\b", "Soundtrack / Holiday", "Movie Soundtracks & TV Themes", ("Thematic Cue", "Cinematic Atmosphere")),
    (r"\bjazz[\s\-]?funk\b|\bfusion jazz\b|\bnu[\s\-]?jazz\b|\bjazz\b", "Jazz", "Jazz-Funk & Fusion", ("Warm Rhodes & Horns", "Complex Jazz Harmony")),
    (r"\bpunk\b|\bpost[\s\-]?punk\b", "Rock", "Punk & Post-Punk", ("Fast Driving Guitars", "Raw Energetic Attitude")),
    (r"\balternative\b|\balt[\s\-]?rock\b", "Rock", "Alternative & Alternative Rock", ("Textured Electric Guitars", "Alt-Rock Backbeat")),
    (r"\bindie\b|\bnew wave\b", "Rock", "Indie & Indie Rock", ("Chorus Guitar shimmer", "Indie Drum Pocket")),
    (r"\brock\b", "Rock", "Classic & Arena Rock", ("Overdriven Guitar Riffs", "Punchy Live Snare")),
    (r"\bjapanese r&b\b|\bj[\s\-]?r&b\b|\bcity pop\b|\bakemi kakihara\b|\butada hikaru\b|\bhikaru utada\b", "R&B", "Japanese R&B", ("Silky Chord Voicings", "Tokyo Soul / City Groove")),
    (r"\bj[\s\-]?pop\b|\bjapanese pop\b", "R&B", "Japanese R&B", ("Tokyo Soul / J-Pop Crossover", "Lush Chord Voicings")),
    (r"\bneo[\s\-]?soul\b|\bnu[\s\-]?soul\b", "R&B", "Nu-Soul", ("Warm Rhodes & Pocket Bass", "Laid-Back Neo-Soul")),
    (r"\b90s r&b\b|\bnew jack swing\b", "R&B", "90s R&B & New Jack Swing", ("Swung Snare Pocket", "Classic 90s R&B")),
    (r"\bslow jam\b", "R&B", "Slow Jams & After Hours", ("Silky Vocal Ballad", "Warm Late-Night Pocket")),
    (r"\balt[\s\-]?r&b\b|\balternative r&b\b|\btrap soul\b|\bpbr&b\b", "R&B", "Neo-Soul & Modern Moods", ("Moody Pads", "Filtered 808 Pocket")),
    (r"\bcontemporary r&b\b|\br&b\b|\brnb\b|\bsoul\b", "R&B", "Contemporary R&B", ("Lush Vocal Harmony", "Modern R&B Pocket")),
    (r"\bdelta blues\b|\bacoustic blues\b|\bblues\b", "Blues", "Delta Blues", ("Raw Acoustic Resonance", "Organic Blues Feel")),
    (r"\buk drill\b|\bny drill\b|\bdrill\b", "Hip-Hop", "Mainstream & Contemporary Rap", ("Sliding 808 Sub", "Syncopated Snare (~140 BPM)")),
    (r"\bmemphis rap\b|\btrap\b|\bplugg\b|\brage\b", "Hip-Hop", "Trap / Club Rap", ("Halftime 808 Sub", "Crisp Hi-Hat Rolls")),
    (r"\bdirty south\b|\bsouthern\b|\bcrunk\b", "Hip-Hop", "Dirty South & Southern Anthems", ("Heavy 808 Brass & Sub", "Bounce Pocket")),
    (r"\bg[\s\-]?funk\b|\bwest coast\b", "Hip-Hop", "West Coast Classics & G-Funk", ("Whining Analog Moog Synth", "Laid-Back West Coast Bounce")),
    (r"\bjazz[\s\-]?rap\b|\bsoulful.*hip[\s\-]?hop\b|\bjazzy hip[\s\-]?hop\b|\blo[\s\-]?fi hip hop\b", "Hip-Hop", "Boom Bap, Jazz Rap & Lyricism", ("Dusty Jazz Chords", "Mellow Boom-Bap")),
    (r"\bboom bap\b|\bconscious hip hop\b|\beast coast\b", "Hip-Hop", "Boom Bap", ("Swung Kick-Snare (~90 BPM)", "Sampled Soul Chops")),
]


def _normalize_text(val: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s&\-]", " ", (val or "").lower())).strip()


def _load_json_cache(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_json_cache(path: Path, cache: Dict[str, Any]) -> None:
    try:
        if len(cache) > 500:
            # Keep newest 350 entries cleanly
            keys = list(cache.keys())[-350:]
            cache = {k: cache[k] for k in keys}
        path.write_text(json.dumps(cache), encoding="utf-8")
    except Exception:
        pass


def analyze_audio_vibe(
    audio_path: Optional[Path],
    known_bpm: Optional[float] = None,
) -> Dict[str, Any]:
    """Extract sonic texture & rhythmic groove feel from a local file or streaming preview.

    Converts the file (or 25s representative segment) to 11,025 Hz mono PCM WAV using
    macOS `/usr/bin/afconvert` (fast, zero external DSP dependencies) and evaluates:
      - sub_bass_ratio (<= 120 Hz)
      - low_punch_ratio (<= 220 Hz)
      - mid_warmth_ratio (220 - 1800 Hz)
      - brightness_ratio (> 1800 Hz)
      - four_on_floor_score (beat-aligned low-band kick periodicity)
      - syncopation_score (dotted-eighth / 3-3-2 tresillo / dembow offbeat strength)
      - estimated_bpm & groove_style & human-readable vibe_descriptors
    """
    empty: Dict[str, Any] = {
        "analyzed": False,
        "groove_style": "unknown",
        "vibe_descriptors": [],
    }
    if not audio_path or not Path(audio_path).exists():
        return empty

    p = Path(audio_path)
    try:
        stat = p.stat()
        cache_key = f"{p.resolve()}|{stat.st_size}|{int(stat.st_mtime)}|{known_bpm or 0:.1f}"
    except Exception:
        cache_key = f"{p}|{known_bpm or 0:.1f}"

    cache = _load_json_cache(DSP_CACHE_PATH)
    if cache_key in cache and isinstance(cache[cache_key], dict):
        return cache[cache_key]

    try:
        with tempfile.TemporaryDirectory() as td:
            wav_path = Path(td) / "vibe_clip.wav"
            if p.suffix.lower() == ".wav":
                src_wav = p
            else:
                res = subprocess.run(
                    [
                        "/usr/bin/afconvert",
                        "-f",
                        "WAVE",
                        "-d",
                        "LEI16@11025",
                        "-c",
                        "1",
                        str(p),
                        str(wav_path),
                    ],
                    capture_output=True,
                    timeout=12.0,
                )
                if res.returncode != 0 or not wav_path.exists():
                    return empty
                src_wav = wav_path

            with wave.open(str(src_wav), "rb") as w:
                sr = w.getframerate() or 11025
                nframes = w.getnframes()
                nchan = w.getnchannels() or 1
                sampwidth = w.getsampwidth()
                if sampwidth != 2 or nframes < sr * 3:
                    return empty
                dur = nframes / float(sr)
                # Take up to 28s from middle of full tracks so we analyze the main groove drop
                take = min(nframes, int(28 * sr))
                start_pos = max(0, (nframes - take) // 2) if dur > 42 else 0
                w.setpos(start_pos)
                raw_bytes = w.readframes(take)
    except Exception:
        return empty

    samples = array("h")
    samples.frombytes(raw_bytes)
    if nchan > 1:
        samples = samples[::nchan]

    if len(samples) < 2048:
        return empty

    # Single-pole crossover energy extraction at ~23 ms frames
    a_sub = math.exp(-2.0 * math.pi * 120.0 / sr)
    a_low = math.exp(-2.0 * math.pi * 220.0 / sr)
    a_mid = math.exp(-2.0 * math.pi * 1800.0 / sr)
    lp_sub = lp_low = lp_mid = 0.0
    hop = max(128, int(round(sr * 256 / 11025)))
    frames_sub: List[float] = []
    frames_low: List[float] = []
    frames_mid: List[float] = []
    frames_high: List[float] = []
    frames_tot: List[float] = []
    e_sub = e_low = e_mid = e_high = e_tot = 0.0
    count = 0

    for s in samples:
        x = s / 32768.0
        lp_sub = a_sub * lp_sub + (1.0 - a_sub) * x
        lp_low = a_low * lp_low + (1.0 - a_low) * x
        lp_mid = a_mid * lp_mid + (1.0 - a_mid) * x
        b_mid = lp_mid - lp_low
        b_high = x - lp_mid
        e_sub += lp_sub * lp_sub
        e_low += lp_low * lp_low
        e_mid += b_mid * b_mid
        e_high += b_high * b_high
        e_tot += x * x
        count += 1
        if count == hop:
            frames_sub.append(math.sqrt(e_sub / hop))
            frames_low.append(math.sqrt(e_low / hop))
            frames_mid.append(math.sqrt(e_mid / hop))
            frames_high.append(math.sqrt(e_high / hop))
            frames_tot.append(math.sqrt(e_tot / hop))
            e_sub = e_low = e_mid = e_high = e_tot = 0.0
            count = 0

    if len(frames_tot) < 40:
        return empty

    tot_sum = sum(frames_tot) + 1e-9
    sub_ratio = round(sum(frames_sub) / tot_sum, 3)
    low_ratio = round(sum(frames_low) / tot_sum, 3)
    mid_ratio = round(sum(frames_mid) / tot_sum, 3)
    high_ratio = round(sum(frames_high) / tot_sum, 3)

    # Low-frequency kick/bass onset flux and total transient flux
    low_flux = [max(0.0, frames_low[i] - frames_low[i - 1]) for i in range(1, len(frames_low))]
    tot_flux = [max(0.0, frames_tot[i] - frames_tot[i - 1]) for i in range(1, len(frames_tot))]
    fps = sr / float(hop)

    mean_tf = sum(tot_flux) / len(tot_flux)
    tc = [v - mean_tf for v in tot_flux]
    t_denom = sum(v * v for v in tc) + 1e-9

    mean_lf = sum(low_flux) / len(low_flux)
    lc = [v - mean_lf for v in low_flux]
    l_denom = sum(v * v for v in lc) + 1e-9

    def _autocorr(vec: List[float], denom: float, lag: int) -> float:
        if lag <= 0 or lag >= len(vec):
            return 0.0
        return sum(vec[i] * vec[i - lag] for i in range(lag, len(vec))) / denom

    best_bpm = 0.0
    best_corr = -1.0
    min_lag = max(8, int(fps * 60.0 / 168.0))
    max_lag = min(len(tc) // 3, int(fps * 60.0 / 68.0))
    for lag in range(min_lag, max_lag + 1):
        c = _autocorr(tc, t_denom, lag)
        if c > best_corr:
            best_corr = c
            best_bpm = 60.0 * fps / lag

    anchor_bpm = float(known_bpm) if known_bpm and 55.0 <= known_bpm <= 190.0 else best_bpm
    if anchor_bpm > 150.0:
        beat_lag = max(8, int(round(60.0 * fps / (anchor_bpm / 2.0))))
    else:
        beat_lag = max(8, int(round(60.0 * fps / max(60.0, anchor_bpm))))

    c_beat = _autocorr(lc, l_denom, beat_lag)
    c_two_beat = _autocorr(lc, l_denom, beat_lag * 2)
    c_half_beat = _autocorr(lc, l_denom, max(2, beat_lag // 2))
    c_three_quarter = _autocorr(lc, l_denom, max(2, int(round(beat_lag * 0.75))))
    c_one_half = _autocorr(lc, l_denom, max(2, int(round(beat_lag * 1.5))))
    c_sync = max(c_three_quarter, c_one_half)

    # Rhythmic shape scores
    four_on_floor_score = round(max(0.0, min(1.0, (c_beat + 0.6 * c_two_beat) / 1.1)), 3)
    syncopation_score = round(
        max(0.0, min(1.0, (max(0.0, c_sync) * 1.8) + max(0.0, c_half_beat - c_beat) * 0.5)),
        3,
    )
    percussive_stability = round(max(0.0, min(1.0, best_corr)), 3)

    halftime_likely = False
    if four_on_floor_score >= 0.45 and c_beat > c_sync + 0.12:
        groove_style = "four_on_the_floor"
    elif (percussive_stability < 0.16 and sub_ratio < 0.40) or (sub_ratio < 0.35 and mid_ratio >= 0.56 and four_on_floor_score < 0.45):
        groove_style = "organic_acoustic"
    elif four_on_floor_score < 0.20 and sub_ratio >= 0.54 and (percussive_stability < 0.18 or c_beat < 0.22):
        groove_style = "halftime_pocket"
        if not known_bpm and best_bpm >= 130.0:
            halftime_likely = True
    elif c_sync >= 0.16 or (anchor_bpm and 88 <= anchor_bpm <= 116 and four_on_floor_score < 0.40 and sub_ratio >= 0.48 and high_ratio >= 0.08):
        groove_style = "syncopated_bounce"
    elif c_beat < 0.25 and sub_ratio >= 0.54:
        groove_style = "halftime_pocket"
        if not known_bpm and best_bpm >= 130.0:
            halftime_likely = True
    else:
        groove_style = "midtempo_pocket"

    vibe_descriptors: List[str] = []
    if groove_style == "four_on_the_floor":
        vibe_descriptors.append("Four-on-the-Floor Club Pulse")
    elif groove_style == "syncopated_bounce":
        vibe_descriptors.append("Syncopated Bounce / 3-3-2 Feel")
    elif groove_style == "halftime_pocket":
        vibe_descriptors.append("Halftime / Deep Sub Pocket")
    elif groove_style == "organic_acoustic":
        vibe_descriptors.append("Organic / Unquantized Live Feel")
    else:
        vibe_descriptors.append("Swung Mid-Tempo Pocket")

    if sub_ratio >= 0.60:
        vibe_descriptors.append("Heavy Sub / 808 Low-End")
    elif sub_ratio <= 0.36:
        vibe_descriptors.append("Light Sub / Acoustic Bottom")

    if mid_ratio >= 0.50:
        vibe_descriptors.append("Warm Vocal & Chord Midrange")
    if high_ratio >= 0.20:
        vibe_descriptors.append("Crisp Percussion & Shakers")

    reported_bpm = round(best_bpm / 2.0, 1) if halftime_likely and best_bpm >= 130.0 else (round(best_bpm, 1) if best_bpm > 0 else None)

    result = {
        "analyzed": True,
        "estimated_bpm": reported_bpm,
        "halftime_feel": halftime_likely,
        "sub_bass_ratio": sub_ratio,
        "low_punch_ratio": low_ratio,
        "mid_warmth_ratio": mid_ratio,
        "brightness_ratio": high_ratio,
        "four_on_floor_score": four_on_floor_score,
        "syncopation_score": syncopation_score,
        "percussive_stability": percussive_stability,
        "groove_style": groove_style,
        "vibe_descriptors": vibe_descriptors,
    }
    cache[cache_key] = result
    _save_json_cache(DSP_CACHE_PATH, cache)
    return result


def extract_serato_context_clues(
    artist: str,
    title: str,
    cloud_id: Optional[str] = None,
    filepath: Optional[str] = None,
) -> Dict[str, Any]:
    """Query Serato streaming & master SQLites for curated playlist memberships and extra metadata."""
    clues: Dict[str, Any] = {
        "playlists": [],
        "serato_bpm": None,
        "serato_key": None,
        "remixer": "",
        "album": "",
        "label": "",
        "comments": "",
        "grouping": "",
        "year": None,
        "raw_serato_genre": "",
    }
    if not SERATO_APP_SUPPORT_LIBRARY_DIR.exists():
        return clues

    ext_id = ""
    if cloud_id:
        ext_id = str(cloud_id).strip()
    elif filepath and filepath.startswith("streaming://"):
        parts = filepath[len("streaming://") :].split("/", 1)
        if len(parts) == 2:
            ext_id = parts[1].strip()

    norm_artist = _normalize_text(artist)
    norm_title = _normalize_text(title)
    seen_playlists = set()

    for key, cfg in PROVIDER_CONFIG.items():
        db_path = SERATO_APP_SUPPORT_LIBRARY_DIR / cfg["sqlite"]
        if not db_path.exists():
            continue
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.5)
            conn.row_factory = sqlite3.Row
            asset_rows = []
            if ext_id:
                asset_rows = conn.execute(
                    """
                    SELECT a.* FROM asset a
                    LEFT JOIN dj_asset_metadata m ON m.asset_id = a.id
                    WHERE m.external_id = ? OR a.portable_id LIKE ?
                    LIMIT 3
                    """,
                    (ext_id, f"%{ext_id}%"),
                ).fetchall()
            if not asset_rows and norm_title:
                asset_rows = conn.execute(
                    "SELECT * FROM asset WHERE lower(name) = ? LIMIT 5",
                    (title.strip().lower(),),
                ).fetchall()
                asset_rows = [
                    r for r in asset_rows if not norm_artist or norm_artist in _normalize_text(r["artist"] or "")
                ]

            for a in asset_rows:
                asset_id = a["id"]
                if not clues["serato_bpm"] and a["bpm"] and float(a["bpm"]) > 0:
                    clues["serato_bpm"] = round(float(a["bpm"]), 1)
                if not clues["serato_key"] and a["key"]:
                    clues["serato_key"] = str(a["key"]).strip()
                for fld in ("remixer", "album", "label", "comments", "grouping"):
                    if not clues[fld] and a[fld]:
                        clues[fld] = str(a[fld]).strip()
                if not clues["year"] and a["year"]:
                    clues["year"] = str(a["year"]).strip()
                if not clues["raw_serato_genre"] and a["genre"]:
                    clues["raw_serato_genre"] = str(a["genre"]).strip()

                plist_rows = conn.execute(
                    """
                    SELECT c.name, c.type FROM container c
                    JOIN container_asset ca ON ca.container_id = c.id
                    JOIN space_asset sa ON sa.id = ca.space_asset_id
                    WHERE sa.asset_id = ?
                    """,
                    (asset_id,),
                ).fetchall()
                for pr in plist_rows:
                    pname = re.sub(r"[\U00100000-\U0010ffff]+.*$", "", str(pr["name"] or "")).strip()
                    if not pname or pname.lower() in {"tracks", "albums", "playlists", "root", "all music"}:
                        continue
                    if re.match(r"^\d+-\d+$", pname):
                        continue
                    # Skip circular CrateForge self-exported crates when container_type == 1 mirrors asset.genre
                    existing_parts = {
                        p.strip().lower()
                        for p in re.split(r"[/\\|]+", str(clues["raw_serato_genre"] or ""))
                        if p.strip()
                    }
                    if int(pr["type"] or 0) == 1 and pname.lower() in existing_parts:
                        continue
                    if pname not in seen_playlists:
                        seen_playlists.add(pname)
                        clues["playlists"].append(pname)
            conn.close()
        except Exception:
            continue

    return clues


def _clean_search_title(title: str) -> str:
    """Clean parenthetical mix tags, slashes, and leading symbols (@, #) for metadata lookup."""
    raw = re.sub(r"\s*[\(\[].*?[\)\]]", " ", title or "").strip()
    raw = re.sub(r"^\s*[@#*~•]+\s*", "", raw).strip()
    if "/" in raw and len(raw) > 8:
        first_part = raw.split("/", 1)[0].strip()
        if len(first_part) >= 3:
            raw = first_part
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw or (title or "").strip()


def _fetch_itunes_song_info(artist: str, title: str) -> Dict[str, str]:
    """Fetch track-level album & primaryGenreName from Apple iTunes Search API."""
    clean_artist = re.split(
        r"\s*[,&/]\s*|\s+(?:feat\.?|ft\.?|with)\s+",
        artist or "",
        maxsplit=1,
        flags=re.I,
    )[0].strip()
    clean_title = _clean_search_title(title)
    if not clean_artist or not clean_title:
        return {}

    norm_artist = _normalize_text(clean_artist)
    norm_title = _normalize_text(clean_title)
    for query in (f"{clean_artist} {clean_title}", clean_title):
        try:
            qs = urllib.parse.urlencode({"term": query, "entity": "song", "limit": 5})
            req = urllib.request.Request(
                f"https://itunes.apple.com/search?{qs}",
                headers={"User-Agent": WIKI_USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=3.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            results = data.get("results") or []
            best = None
            best_score = -1
            for item in results:
                it_artist = _normalize_text(str(item.get("artistName") or ""))
                it_title = _normalize_text(str(item.get("trackName") or ""))
                score = 0
                if norm_artist and (norm_artist in it_artist or it_artist in norm_artist):
                    score += 2
                if norm_title and (norm_title in it_title or it_title in norm_title):
                    score += 2
                if score > best_score:
                    best_score = score
                    best = item
            if best and best_score >= 2:
                return {
                    "genre": str(best.get("primaryGenreName") or "").strip(),
                    "album": str(best.get("collectionName") or "").strip(),
                    "country": str(best.get("country") or "").strip(),
                }
        except Exception:
            continue
    return {}


def _fetch_wikipedia_music_genres(
    artist: str,
    title: str,
    album: str = "",
) -> Dict[str, Any]:
    """Query Wikipedia Song -> Album -> Artist infobox genres with polite rate limits."""
    primary_artist = re.split(
        r"\s*[,&/]\s*|\s+(?:feat\.?|ft\.?|with)\s+",
        artist or "",
        maxsplit=1,
        flags=re.I,
    )[0].strip()
    clean_title = _clean_search_title(title)
    if not primary_artist or not clean_title:
        return {"song_genres": [], "album_genres": [], "artist_genres": []}

    queries = [
        (f'"{clean_title}" {primary_artist} song', "song_genres"),
        (f'{primary_artist} "{album}"' if album and album.lower() != clean_title.lower() else "", "album_genres"),
        (f"{primary_artist} musician", "artist_genres"),
    ]
    out: Dict[str, List[str]] = {"song_genres": [], "album_genres": [], "artist_genres": []}
    seen_titles = set()

    for q, bucket in queries:
        if not q.strip():
            continue
        # Stop once we have track-level or album-level genres
        if bucket == "artist_genres" and (out["song_genres"] or out["album_genres"]):
            break
        try:
            u = (
                "https://en.wikipedia.org/w/api.php?action=query&list=search"
                f"&srsearch={urllib.parse.quote(q)}&format=json&srlimit=3"
            )
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": WIKI_USER_AGENT}), timeout=3.5) as resp:
                hits = json.loads(resp.read().decode("utf-8")).get("query", {}).get("search", [])
        except Exception:
            continue

        for h in hits:
            ptitle = str(h.get("title") or "")
            if not ptitle or ptitle in seen_titles or "discography" in ptitle.lower():
                continue
            seen_titles.add(ptitle)
            snippet_low = f"{ptitle} {h.get('snippet', '')}".lower()
            if primary_artist.lower() not in snippet_low:
                continue
            try:
                u2 = (
                    "https://en.wikipedia.org/w/api.php?action=query&prop=revisions"
                    f"&rvprop=content&rvslots=main&titles={urllib.parse.quote(ptitle)}&format=json"
                )
                with urllib.request.urlopen(urllib.request.Request(u2, headers={"User-Agent": WIKI_USER_AGENT}), timeout=3.5) as r2:
                    pages = json.loads(r2.read().decode("utf-8")).get("query", {}).get("pages", {})
                p = next(iter(pages.values()), {})
                wt = (((p.get("revisions") or [{}])[0].get("slots") or {}).get("main") or {}).get("*") or ""
                m = re.search(
                    r"\|\s*genre\s*=\s*(.*?)(?:\n\s*\|\s*[a-z_]+\s*=|\n\}\})",
                    wt,
                    re.I | re.S,
                )
                if not m:
                    continue
                raw_g = m.group(1)
                links = re.findall(r"\[\[(?:[^|\]]+\|)?([^\]]+)\]\]", raw_g)
                if not links:
                    # Fallback plain comma/bullet separated lines inside flatlist
                    plain = re.sub(r"\{\{|\}\}|<ref[^>]*>.*?</ref>|<ref[^/]*/>", " ", raw_g, flags=re.S)
                    links = [seg.strip("*• \t\r\n") for seg in re.split(r"[\n,|/]+", plain)]
                cleaned = [
                    re.sub(r"\s+", " ", g.replace("music", "").strip().lower()).strip()
                    for g in links
                    if g.strip()
                    and not any(bad in g.lower() for bad in ("http", "flatlist", "hlist", "cite", "ref"))
                    and len(g.strip()) <= 36
                ]
                if cleaned:
                    # Upgrade to song_genres only if this page actually mentions the track title cleanly
                    target_bucket = bucket
                    if bucket == "song_genres" and clean_title.lower() not in ptitle.lower() and clean_title.lower() not in wt[:1800].lower():
                        target_bucket = "album_genres" if album and album.lower() in wt[:1800].lower() else "artist_genres"
                    for cg in cleaned:
                        if cg not in out[target_bucket]:
                            out[target_bucket].append(cg)
                    break
            except Exception:
                continue

    return out


def fetch_recording_knowledge_tags(
    artist: str,
    title: str,
    album: str = "",
    allow_network: bool = True,
) -> Dict[str, Any]:
    """Lookup track-specific community & musicology tags (MusicBrainz + Wikipedia).

    Queries recording tags first (strongest song-level signal), supplemented by
    Wikipedia song/album/artist genre infoboxes so rare/newer releases still carry
    accurate style & feel context without artist-blanket distortion.
    """
    global _LAST_MB_CALL_TS
    clean_artist = re.split(
        r"\s*[,&/]\s*|\s+(?:feat\.?|ft\.?|with)\s+",
        artist or "",
        maxsplit=1,
        flags=re.I,
    )[0].strip()
    clean_title = _clean_search_title(title)
    if not clean_title or not clean_artist:
        return {"tags": [], "releases": [], "song_genres": [], "album_genres": [], "artist_genres": [], "itunes_genre": ""}

    cache_key = f"v3|{clean_artist.lower()}|{clean_title.lower()}|{album.lower().strip()}"
    cache = _load_json_cache(MB_CACHE_PATH)
    if cache_key in cache:
        return cache[cache_key]

    if not allow_network:
        return {"tags": [], "releases": [], "song_genres": [], "album_genres": [], "artist_genres": [], "itunes_genre": ""}

    # Respect 1 req/s MusicBrainz guideline gently
    elapsed = time.time() - _LAST_MB_CALL_TS
    if elapsed < 1.05:
        time.sleep(1.05 - elapsed)

    tag_counts: Dict[str, int] = {}
    releases: List[str] = []
    try:
        q = urllib.parse.quote(f'recording:"{clean_title}" AND artist:"{clean_artist}"')
        url = f"https://musicbrainz.org/ws/2/recording/?query={q}&fmt=json&limit=3"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": WIKI_USER_AGENT},
        )
        _LAST_MB_CALL_TS = time.time()
        with urllib.request.urlopen(req, timeout=2.8) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        for rec in (data.get("recordings") or [])[:3]:
            for t in rec.get("tags") or []:
                tname = str(t.get("name") or "").strip().lower()
                if not tname:
                    continue
                tag_counts[tname] = tag_counts.get(tname, 0) + max(1, int(t.get("count") or 1))
            for rel in (rec.get("releases") or [])[:2]:
                rtitle = str(rel.get("title") or "").strip()
                if rtitle and rtitle not in releases:
                    releases.append(rtitle)
    except Exception:
        pass

    itunes_info = _fetch_itunes_song_info(clean_artist, clean_title)
    eff_album = album or itunes_info.get("album") or (releases[0] if releases else "")
    wiki_info = _fetch_wikipedia_music_genres(
        artist=clean_artist,
        title=clean_title,
        album=eff_album,
    )

    sorted_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)
    out = {
        "tags": [{"name": k, "count": v} for k, v in sorted_tags[:12]],
        "releases": releases[:4],
        "song_genres": wiki_info.get("song_genres", []),
        "album_genres": wiki_info.get("album_genres", []),
        "artist_genres": wiki_info.get("artist_genres", []),
        "itunes_genre": itunes_info.get("genre", ""),
    }
    if out["tags"] or out["song_genres"] or out["album_genres"] or out["artist_genres"] or out["itunes_genre"]:
        cache[cache_key] = out
        _save_json_cache(MB_CACHE_PATH, cache)
    return out


def find_library_neighbors(
    artist: str,
    title: str,
    bpm: Optional[float],
    audio_vibe: Dict[str, Any],
    remixer: str = "",
    track_id: Optional[int] = None,
    db_path: Path = DEFAULT_DB_PATH,
) -> List[Dict[str, Any]]:
    """Find already-labeled tracks with matching sonic/remix DNA (NOT blind artist match)."""
    try:
        all_tracks = list_all_tracks(db_path=db_path)
    except Exception:
        return []

    target_norm_artist = _normalize_text(artist)
    target_norm_title = _normalize_text(title)
    remixer_norm = _normalize_text(remixer)
    if not remixer_norm:
        m = re.search(r"\(([^)]*(?:remix|edit|mix|refix|dub)[^)]*)\)", title or "", re.I)
        if m:
            remixer_norm = _normalize_text(m.group(1))

    scored: List[Tuple[float, IndexedTrack, str]] = []
    for t in all_tracks:
        if track_id and t.id == track_id:
            continue
        if target_norm_title and _normalize_text(t.title) == target_norm_title and (
            not target_norm_artist or target_norm_artist in _normalize_text(t.artist)
        ):
            continue
        if not t.genre or not t.subgenre:
            continue

        sim = 0.0
        reasons: List[str] = []

        # Remixer / edit signature match (strong track-production clue)
        if remixer_norm and remixer_norm in _normalize_text(t.title):
            sim += 0.55
            reasons.append("shared remix/edit style")

        # BPM proximity (critical so e.g. Odeal 121 BPM matches 121 BPM Afro House, not 83 BPM R&B!)
        groove = audio_vibe.get("groove_style", "")
        is_club_4x4 = groove == "four_on_the_floor" and float(audio_vibe.get("four_on_floor_score", 0.0)) >= 0.55
        is_acoustic = groove == "organic_acoustic"
        t_genre_low = (t.genre or "").lower()
        t_sub_low = (t.subgenre or "").lower()

        if bpm and t.bpm and bpm > 0 and t.bpm > 0:
            diff = abs(bpm - t.bpm)
            if is_club_4x4 and "hip-hop" in t_genre_low and "house" not in t_sub_low:
                sim -= 0.15
            elif is_acoustic and t_genre_low in {"hip-hop", "electronic", "house", "techno"}:
                sim -= 0.25
            elif diff <= 3.0:
                sim += 0.18
                reasons.append(f"matching ~{t.bpm:.0f} BPM pocket")
            elif diff <= 7.0:
                sim += 0.12
                reasons.append("similar tempo band")
            elif diff > 14.0:
                sim -= 0.25

        # Same artist ONLY helps if BPM is also close (multi-genre guard!)
        if target_norm_artist and target_norm_artist in _normalize_text(t.artist):
            if bpm and t.bpm and abs(bpm - t.bpm) <= 6.0 and _normalize_text(t.title) != target_norm_title:
                sim += 0.22
                reasons.append("same artist within matching tempo groove")

        # Require either remix match or same-artist + BPM match (never match random unrelated tracks on BPM alone!)
        if sim >= 0.32 and len(reasons) >= 2:
            scored.append((sim, t, ", ".join(reasons) or "sonic profile match"))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        {
            "id": t.id,
            "artist": t.artist,
            "title": t.title,
            "bpm": t.bpm,
            "genre": t.genre,
            "subgenre": t.subgenre,
            "similarity": round(score, 2),
            "reason": why,
        }
        for score, t, why in scored[:4]
    ]


def _resolve_to_user_taxonomy(
    candidate_genre: str,
    candidate_subgenre: str,
    taxonomy: Optional[Dict[str, List[str]]],
    aliases: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, str, bool]:
    """Map a canonical suggestion cleanly onto the user's custom genreTaxonomy when compatible."""
    eff_taxonomy = taxonomy if (taxonomy and len(taxonomy) > 0) else CANONICAL_GENRE_TAXONOMY

    if aliases:
        candidate_genre, candidate_subgenre = resolve_genre_alias(
            candidate_genre,
            candidate_subgenre,
            aliases=aliases,
        )

    def _match_in_taxonomy(cand_g: str, cand_sg: str) -> Tuple[str, str, bool]:
        cg_norm = _normalize_text(cand_g)
        cs_norm = _normalize_text(cand_sg)

        genre_aliases = {
            "afro": {"afro", "afrobeats", "afro house", "amapiano", "afrobeats amapiano"},
            "r b": {"r b", "r b soul", "rnb"},
            "funk soul": {"funk soul", "funk soul r b", "soul", "funk"},
            "hip hop": {"hip hop", "hip hop rap", "rap"},
            "disco": {"disco", "nu disco", "funk disco"},
            "house": {"house"},
            "electronic": {"electronic", "edm", "dance", "uk garage", "drum bass", "club"},
            "blues": {"blues"},
            "dancehall": {"dancehall", "caribbean"},
            "reggae": {"reggae"},
            "latin": {"latin", "reggaeton"},
            "pop": {"pop", "dance pop"},
            "rock": {"rock", "indie", "alternative", "punk"},
            "jazz": {"jazz", "jazz soul"},
            "country folk": {"country folk", "country", "folk"},
            "downtempo lo fi": {"downtempo lo fi", "downtempo", "lo fi"},
            "dj tools": {"dj tools"},
            "gospel": {"gospel"},
            "soundtrack holiday": {"soundtrack holiday", "soundtrack", "holiday"},
            "techno": {"techno"},
        }
        matched_parent: Optional[str] = None
        for g in eff_taxonomy.keys():
            g_norm = _normalize_text(g)
            if g_norm == cg_norm:
                matched_parent = g
                break
            for group_words in genre_aliases.values():
                if cg_norm in group_words and any(w in g_norm for w in group_words):
                    matched_parent = g
                    break
            if matched_parent:
                break

        if matched_parent:
            for s in eff_taxonomy[matched_parent]:
                if _normalize_text(s) == cs_norm:
                    return matched_parent, s, True
            for s in eff_taxonomy[matched_parent]:
                s_norm = _normalize_text(s)
                if s_norm in cs_norm or cs_norm in s_norm:
                    return matched_parent, s, True
            return matched_parent, eff_taxonomy[matched_parent][0] if eff_taxonomy[matched_parent] else cand_sg, False

        for g, subs in eff_taxonomy.items():
            for s in subs:
                if _normalize_text(s) == cs_norm:
                    return g, s, True

        return cand_g, cand_sg, False

    res_g, res_sg, in_tax = _match_in_taxonomy(candidate_genre, candidate_subgenre)
    if aliases:
        final_g, final_sg = resolve_genre_alias(res_g, res_sg, aliases=aliases)
        if (final_g.lower(), final_sg.lower()) != (res_g.lower(), res_sg.lower()):
            parent_match = next((g for g in eff_taxonomy if g.lower() == final_g.lower()), None)
            if parent_match:
                sub_match = next((s for s in eff_taxonomy[parent_match] if s.lower() == final_sg.lower()), None)
                return parent_match, sub_match or final_sg, bool(sub_match or not final_sg)
            return final_g, final_sg, False

    return res_g, res_sg, in_tax


def _score_local_track_vibe_candidates(
    artist: str,
    title: str,
    bpm: Optional[float],
    musical_key: Optional[str],
    audio_vibe: Dict[str, Any],
    serato_clues: Dict[str, Any],
    mb_data: Dict[str, Any],
    neighbors: List[Dict[str, Any]],
    taxonomy: Optional[Dict[str, List[str]]],
    aliases: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Compute ranked Genre + Sub-Genre suggestions purely from track-level clues & sonic DSP."""
    scores: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def _add(
        genre: str,
        subgenre: str,
        pts: float,
        reason_part: str,
        vibe_tags: Tuple[str, ...] = (),
        is_fusion: bool = False,
        source: str = "audio+knowledge",
    ) -> None:
        key = (genre, subgenre)
        entry = scores.setdefault(
            key,
            {
                "genre": genre,
                "subgenre": subgenre,
                "score": 0.0,
                "reasons": [],
                "vibe_tags": [],
                "is_fusion": is_fusion,
                "source": source,
            },
        )
        entry["score"] += pts
        if is_fusion:
            entry["is_fusion"] = True
        if reason_part and reason_part not in entry["reasons"]:
            entry["reasons"].append(reason_part)
        for vt in vibe_tags:
            if vt and vt not in entry["vibe_tags"]:
                entry["vibe_tags"].append(vt)

    eff_bpm = bpm or serato_clues.get("serato_bpm") or audio_vibe.get("estimated_bpm")
    remixer = serato_clues.get("remixer") or ""
    comments = serato_clues.get("comments") or ""
    grouping = serato_clues.get("grouping") or ""
    album = serato_clues.get("album") or ""
    label = serato_clues.get("label") or ""
    playlists = serato_clues.get("playlists") or []

    # 1. Collaborators / Title / Remix / Playlist explicit track context
    # Ignore artist's sole primary name to avoid artist stereotyping, EXCEPT featuring artists / collaborators!
    feat_match = re.findall(r"(?:feat\.?|ft\.?|with)\s+([^\)\]]+)", f"{title} {artist}", re.I)
    collab_text = " ".join(feat_match)
    track_cue_text = " | ".join(
        [title, collab_text, remixer, comments, grouping, label, " ".join(playlists)]
    ).lower()

    for pattern, g, sg, vtags in SPECIFIC_STYLE_RULES:
        if re.search(pattern, track_cue_text, re.I):
            # Playlists/remix tags get strong boost
            is_playlist = any(re.search(pattern, pl, re.I) for pl in playlists)
            remix_parts = [remixer] + re.findall(r"[\(\[]([^\)\]]*(?:remix|mix|edit|dub|refix|vip)[^\)\]]*)[\)\]]", title, re.I)
            remix_text = " ".join(p for p in remix_parts if p).strip()
            is_remix = bool(remix_text and re.search(pattern, remix_text, re.I))
            pts = 0.56 if is_remix else (0.50 if is_playlist else 0.44)
            why = (
                f"Remix/edit cue in '{remixer or title}'"
                if is_remix
                else ("Curated Serato playlist context" if is_playlist else "Track title/collaborator style cue")
            )
            _add(g, sg, pts, why, vtags, source="context+vibe")

    # Notable multi-genre collaborator / scene markers (track-level featured artist & producer feel)
    collab_rules = [
        (r"\bpopcaan\b|\bvybz\b|\bbeenie\b|\bbusy signal\b|\bskillibeng\b|\bkranium\b|\bshenseea\b|\bkoffee\b|\bchronixx\b", "Dancehall", "Modern Dancehall & Bashment", ("Caribbean / Dancehall Guest Vocal",)),
        (r"\bwizkid\b|\bburna boy\b|\btem[sz]\b|\basake\b|\bckay\b|\bomah lay\b|\bdavido\b|\brema\b", "Afro", "Afrobeats & Afro-Pop", ("Afro-Fusion Collaborator Bounce",)),
        (r"\bblack coffee\b|\bkeinemusik\b|\brampa\b|\badam port\b|\b&me\b", "Afro", "Afro House", ("Keinemusik / Afro House Percussive Pulse",)),
        (r"\bkaytranada\b|\bgoldlink\b|\bdisclosure\b", "Electronic", "Electro, Dubstep & Future Bass", ("Swung Electronic / Soul Bounce",), True),
        (r"\bsummer walker\b|\bsza\b|\bgiveon\b|\bbrent faiyaz\b|\bsnoh\b|\bcle[o ]sol\b|\bjorja smith\b", "R&B", "Nu-Soul", ("Silky Vocal & Contemporary Soul Pocket",)),
        (r"\b21 savage\b|\bfuture\b|\bplayboi\b|\blil baby\b|\byoung thug\b|\bmetro boomin\b", "Hip-Hop", "Trap / Club Rap", ("Halftime Trap 808 Energy",)),
    ]
    for item in collab_rules:
        pat, g, sg, vtags = item[:4]
        fus = item[4] if len(item) > 4 else False
        if re.search(pat, f"{artist} {title} {album}", re.I):
            _add(g, sg, 0.34, "Collaborator / producer sonic signature on this track", vtags, is_fusion=fus)

    # 2. Recording-level MusicBrainz + Song/Album/Artist Musicology Tags
    mb_tags = mb_data.get("tags") or []
    broad_crossover = GENERIC_BROAD_TAGS | {"contemporary r&b", "r&b", "party", "awesome", "electronic"}
    distinct_mb = [t for t in mb_tags if t["name"] not in broad_crossover]
    mb_pool = [t for t in mb_tags if t["name"] not in GENERIC_BROAD_TAGS] or mb_tags
    max_mb_cnt = max((t["count"] for t in mb_pool), default=1)
    for t in mb_pool:
        tname = t["name"]
        is_distinct = tname not in broad_crossover
        base_w = (0.36 + 0.34 * (t["count"] / max(1, max_mb_cnt))) if is_distinct else (0.14 + 0.18 * (t["count"] / max(1, max_mb_cnt)))
        matched = False
        for pattern, g, sg, vtags in SPECIFIC_STYLE_RULES:
            if re.search(pattern, tname, re.I):
                _add(g, sg, base_w, f"Track recording tag '{tname}'", vtags, is_fusion=len(distinct_mb) >= 1)
                matched = True
                break
        if not matched and tname in {"hip hop", "hip-hop", "rap"} and not distinct_mb:
            hip_sub = "Trap" if (eff_bpm and (eff_bpm >= 128 or eff_bpm <= 82)) else "Boom Bap"
            _add("Hip-Hop", hip_sub, base_w * 0.55, f"Recording tag '{tname}'", ("Hip-Hop Beat",))

    # Catalog track-level iTunes genre clue (lighter than MusicBrainz/Wikipedia song musicology so fusion subgenres still win)
    has_specific_song_tag = bool(mb_data.get("song_genres") or distinct_mb)
    itunes_g = str(mb_data.get("itunes_genre") or "").strip().lower()
    if itunes_g:
        matched_it = False
        for pattern, g, sg, vtags in SPECIFIC_STYLE_RULES:
            if re.search(pattern, itunes_g, re.I):
                it_pts = 0.40 if "j-pop" in itunes_g or "japanese" in itunes_g else 0.24
                _add(g, sg, it_pts, f"Catalog track genre: '{itunes_g}'", vtags, source="context+vibe")
                matched_it = True
                break
        if not matched_it and any(w in itunes_g for w in ("hip-hop", "hip hop", "rap")):
            hip_sub = "Trap" if (eff_bpm and (eff_bpm >= 128 or eff_bpm <= 82)) else "Boom Bap"
            it_hip_pts = 0.14 if has_specific_song_tag else 0.24
            _add("Hip-Hop", hip_sub, it_hip_pts, f"Catalog track genre: '{itunes_g}'", ("Hip-Hop Beat",), source="context+vibe")

    # Add Wikipedia song -> album -> artist musicology tags (capped per level & guarded against DSP/tempo conflict!)
    is_club_4x4 = audio_vibe.get("analyzed") and audio_vibe.get("groove_style") == "four_on_the_floor" and float(audio_vibe.get("four_on_floor_score", 0.0)) >= 0.55 and (eff_bpm or 0) >= 116
    is_slow_ballad = audio_vibe.get("analyzed") and ((eff_bpm or 0) < 90 or (audio_vibe.get("halftime_feel") and (eff_bpm or 0) / 2.0 < 90))
    for level_key, lvl_w, lvl_label in (
        ("song_genres", 0.52, "Track musicology"),
        ("album_genres", 0.34, "Album style context"),
        ("artist_genres", 0.28, "Artist style baseline"),
    ):
        seen_level_pairs = set()
        for wg in mb_data.get(level_key) or []:
            # Multi-genre safeguard: never let an artist/album home genre override a conflicting club 4/4 tempo (>=116 BPM)
            if level_key == "artist_genres" and is_club_4x4 and re.search(r"\bhip[\s\-]?hop\b|\brap\b", wg, re.I):
                continue
            matched_wg = False
            for pattern, g, sg, vtags in SPECIFIC_STYLE_RULES:
                if re.search(pattern, wg, re.I):
                    if (g, sg) in seen_level_pairs:
                        matched_wg = True
                        break
                    if g == "Blues" and level_key in {"artist_genres", "album_genres"} and audio_vibe.get("sub_bass_ratio", 0) >= 0.55:
                        matched_wg = True
                        break
                    eff_lvl_w = lvl_w
                    if level_key in {"artist_genres", "album_genres"} and is_slow_ballad and g in {"Afro", "House", "Disco"}:
                        eff_lvl_w = lvl_w * 0.45
                    seen_level_pairs.add((g, sg))
                    _add(g, sg, eff_lvl_w, f"{lvl_label}: '{wg}'", vtags, is_fusion=(level_key == "song_genres" and len(mb_data.get(level_key, [])) >= 2))
                    matched_wg = True
                    break
            if not matched_wg and re.search(r"\bhip[\s\-]?hop\b|\brap\b", wg, re.I):
                if ("Hip-Hop", "Boom Bap") not in seen_level_pairs and ("Hip-Hop", "Trap") not in seen_level_pairs:
                    hip_sub = "Trap" if (eff_bpm and (eff_bpm >= 128 or eff_bpm <= 82)) else "Boom Bap"
                    seen_level_pairs.add(("Hip-Hop", hip_sub))
                    w_hip = lvl_w * (0.45 if (level_key != "song_genres" and has_specific_song_tag) else 0.90)
                    _add("Hip-Hop", hip_sub, w_hip, f"{lvl_label}: '{wg}'", ("Hip-Hop Beat",))

    known_non_blues = any(
        k[0] in {"R&B", "Hip-Hop", "Electronic", "Afro", "Pop", "Dancehall", "Reggae"}
        for k in scores.keys()
    )
    has_knowledge_hiphop_rnb = any(k[0] in {"Hip-Hop", "R&B"} for k in scores.keys())
    has_island_or_afro_cue = any(k[0] in {"Dancehall", "Reggae", "Afro", "Latin"} for k in scores.keys())

    # 3. Audio DSP Feel, Groove & Tempo Intelligence
    if audio_vibe.get("analyzed"):
        groove = audio_vibe.get("groove_style", "unknown")
        fof = float(audio_vibe.get("four_on_floor_score", 0.0))
        sync = float(audio_vibe.get("syncopation_score", 0.0))
        sub = float(audio_vibe.get("sub_bass_ratio", 0.0))
        mid = float(audio_vibe.get("mid_warmth_ratio", 0.0))
        bright = float(audio_vibe.get("brightness_ratio", 0.0))
        b = eff_bpm or 0.0
        halftime_b = (b / 2.0) if (b >= 130.0 and audio_vibe.get("halftime_feel")) else b

        if groove == "four_on_the_floor":
            if 98 <= b < 115:
                if has_knowledge_hiphop_rnb and not has_island_or_afro_cue and fof < 0.72:
                    _add("Hip-Hop", "Boom Bap", 0.24, f"Quantized {b:.0f} BPM punchy hip-hop/R&B pocket", ("Punchy Mid-Tempo Groove",))
                    _add("House", "Tropical / UK Funky", 0.16, f"Subtle {b:.0f} BPM crossover bounce", ("Warm Mid-Tempo 4/4",), is_fusion=True)
                else:
                    _add("Dancehall", "Modern Dancehall & Bashment", 0.34, f"100-114 BPM 4/4 UK Funky / Dancehall crossover pulse ({b:.0f} BPM)", ("Island 4/4 Pulse", "UK Funky / Dancehall Groove"), is_fusion=True)
                    _add("House", "Tropical / UK Funky", 0.36, f"Mid-tempo {b:.0f} BPM 4/4 tropical/UK Funky pocket", ("Warm Mid-Tempo 4/4", "Island/Club Crossover"), is_fusion=True)
                    if 108 <= b < 115 and sub >= 0.58:
                        _add("Afro", "Amapiano & Log Drum Grooves", 0.33, f"Sub-heavy {b:.0f} BPM 4/4 log-drum club groove", ("Heavy Sub Pulse", "Amapiano Tempo"))
            elif 116 <= b <= 125 and bright >= 0.16 and sub >= 0.52:
                _add("Afro", "Afro House", 0.42, f"Steady 4/4 kick ({b:.0f} BPM, crisp high percussion & deep pulse)", ("Four-on-the-Floor", "Organic Club Percussion"))
                _add("House", "Deep House", 0.34, f"Warm sub-heavy 4/4 groove ({b:.0f} BPM)", ("Four-on-the-Floor", "Warm Sub Chords"))
            elif 125 < b <= 134:
                _add("House", "Tech House", 0.44, f"Driving {b:.0f} BPM 4/4 club kick & crisp tops", ("Four-on-the-Floor", "Club Energy"))
            elif 115 <= b <= 127 and mid >= 0.44:
                _add("Disco", "Nu-Disco", 0.36, f"Groovy {b:.0f} BPM 4/4 with warm midrange instrumentation", ("Four-on-the-Floor", "Warm Groove Pocket"))
                _add("House", "Soulful House", 0.35, f"Midrange-rich {b:.0f} BPM 4/4 pulse", ("Four-on-the-Floor", "Vocal / Chord Warmth"))
            elif 115 <= b <= 127:
                _add("House", "Deep House", 0.38, f"Steady {b:.0f} BPM 4/4 club kick & deep bassline", ("Four-on-the-Floor", "Deep Club Groove"))
            else:
                _add("R&B" if (b < 100 and mid >= 0.45) else "House", "Nu-Soul" if (b < 100 and mid >= 0.45) else "Deep House", 0.30, f"Steady pulse around {b:.0f} BPM", ("Warm Mid-Tempo Pulse",))

        elif groove == "syncopated_bounce":
            if 92 <= b <= 116:
                if bright < 0.085 and sub >= 0.65:
                    # Dark, moody, minimal-brightness syncopated sub track (e.g. Sampha / Future Garage / Alt-R&B)
                    _add("R&B", "Nu-Soul", 0.32, f"Sub-heavy swung {b:.0f} BPM Alt-R&B / Future Soul feel", ("Warm Atmospheric Sub", "Leftfield Soul"))
                    _add("Electronic", "Electro, Dubstep & Future Bass", 0.30, f"Moody syncopated sub pocket at {b:.0f} BPM with dark atmospheric top-end", ("Atmospheric Sub", "Dark Syncopated Perc"), is_fusion=True)
                    _add("R&B", "Neo-Soul & Modern Moods", 0.30, f"Deep moody {b:.0f} BPM R&B crossover bounce", ("Moody Pads", "Sub Pocket"), is_fusion=True)
                elif has_knowledge_hiphop_rnb and not has_island_or_afro_cue:
                    _add("Hip-Hop", "Boom Bap", 0.24, f"Swung syncopated {b:.0f} BPM pocket", ("Swung Drum Pocket",))
                    _add("Afro", "Afrobeats & Afro-Pop", 0.18, f"Syncopated {b:.0f} BPM crossover bounce", ("Syncopated Bounce",), is_fusion=True)
                    _add("Dancehall", "Modern Dancehall & Bashment", 0.16, f"Syncopated 3-3-2 groove at {b:.0f} BPM", ("3-3-2 Bounce",), is_fusion=True)
                else:
                    _add("Afro", "Afrobeats & Afro-Pop", 0.38, f"Syncopated {b:.0f} BPM bounce with bright percussive pocket", ("Syncopated Bounce", "Warm Island/Afro Groove"), is_fusion=True)
                    _add("Dancehall", "Modern Dancehall & Bashment", 0.36, f"Syncopated 3-3-2 / dembow groove at {b:.0f} BPM", ("3-3-2 Dembow Bounce", "Island Club Feel"), is_fusion=True)
                    if sub >= 0.56 and 107 <= b <= 117:
                        _add("Afro", "Amapiano & Log Drum Grooves", 0.34, f"Heavy low-end log-drum pocket at {b:.0f} BPM", ("Log-Drum Sub", "Syncopated Bounce"), is_fusion=True)
            elif 80 <= b < 98:
                _add("R&B", "Nu-Soul", 0.32, f"Swung {b:.0f} BPM low-end R&B / Soul pocket", ("Warm Mid-Tempo Pocket",))
                _add("Latin", "Reggaeton & Urbano", 0.28, f"Syncopated dembow pulse at {b:.0f} BPM", ("Dembow Bounce",))
            else:
                _add("R&B", "Nu-Soul", 0.28, f"Warm syncopated {halftime_b:.0f} BPM pocket", ("Swung Vocal/Chord Pocket",))

        elif groove == "organic_acoustic":
            if known_non_blues:
                if "hip" in " ".join(playlists).lower() or any(k[0] == "Hip-Hop" for k in scores):
                    _add("Hip-Hop", "Boom Bap, Jazz Rap & Lyricism", 0.34, "Acoustic warm midrange with organic live instrumentation", ("Acoustic Live Feel", "Warm Chords"))
                else:
                    _add("R&B", "Nu-Soul", 0.34, "Warm organic vocal/piano midrange with live acoustic feel", ("Organic Live Soul", "Warm Midrange"))
            else:
                _add("Blues", "Delta Blues", 0.46, "Organic acoustic midrange with light sub-bass & unquantized feel", ("Acoustic Resonance", "Raw Organic Timing"))
                _add("Jazz", "Acoustic & Spiritual Jazz", 0.28, "Live acoustic vocal/instrument warmth", ("Acoustic Midrange",))

        elif groove == "halftime_pocket":
            hb = halftime_b
            if (62 <= hb <= 84) or (128 <= b <= 165 and not audio_vibe.get("halftime_feel")):
                if mid >= 0.38:
                    _add("R&B", "Nu-Soul", 0.36, f"Warm halftime {hb:.0f} BPM R&B/Soul sub & chord pocket", ("Warm Low-End", "Slow Soul Pocket"))
                    _add("R&B", "Neo-Soul & Modern Moods", 0.34, f"Lush sub-heavy halftime groove ({hb:.0f} BPM)", ("808 R&B Blend", "Warm Chords"), is_fusion=True)
                    _add("Hip-Hop", "Trap / Club Rap", 0.30, f"Heavy sub weight ({sub:.2f}) in halftime pocket", ("Heavy 808 Sub", "Halftime Pocket"))
                else:
                    _add("Hip-Hop", "Trap / Club Rap", 0.40, f"Heavy 808 sub weight ({sub:.2f}) in halftime {b:.0f} BPM pocket", ("Heavy 808 Sub", "Halftime Pocket"))
                    _add("R&B", "Neo-Soul & Modern Moods", 0.35, f"Moody sub-heavy halftime groove ({b:.0f} BPM)", ("808 R&B Blend", "Warm Chords"), is_fusion=True)
            elif 84 < hb <= 105:
                _add("R&B", "Nu-Soul", 0.34, f"Deep warm bass & vocal pocket at {hb:.0f} BPM", ("Warm Neo-Soul Low-End",))
                _add("Hip-Hop", "Boom Bap", 0.32, f"Heavy low-end kick pocket around {hb:.0f} BPM", ("90s Swing Pocket",))

        else:  # midtempo_pocket
            if 72 <= halftime_b <= 112 and mid >= 0.42:
                _add("R&B", "Nu-Soul", 0.36, f"Warm vocal/chord midrange at {halftime_b:.0f} BPM", ("Warm Midrange", "Laid-Back Groove"))
            elif 86 <= b <= 99:
                _add("Hip-Hop", "Boom Bap", 0.30, f"Classic {b:.0f} BPM swung mid-tempo pocket", ("Boom-Bap Tempo",))
            elif b >= 116 and fof >= 0.35:
                _add("House", "Deep House", 0.28, f"Upbeat {b:.0f} BPM groove", ("Club Tempo",))

        # Fusion enhancer: if both four-on-floor AND syncopation are moderately high
        if fof >= 0.30 and sync >= 0.16 and 106 <= (b or 0) <= 122:
            _add("House", "Tropical / UK Funky", 0.34, "Hybrid 4/4 kick + syncopated island/Afro percussion feel", ("4/4 + Syncopated Crossover", "Fusion Groove"), is_fusion=True)

    elif eff_bpm:
        # BPM-only fallback if no local file or preview audio could be downloaded
        b = eff_bpm
        if 118 <= b <= 126:
            _add("House", "Deep House", 0.22, f"{b:.0f} BPM club tempo")
        elif 106 <= b < 118:
            _add("Afro", "Afrobeats & Afro-Pop", 0.20, f"{b:.0f} BPM Afro/Island groove tempo")
        elif 85 <= b <= 98:
            _add("Hip-Hop", "Boom Bap", 0.18, f"{b:.0f} BPM classic hip-hop/R&B pocket")
        elif 68 <= b < 85:
            _add("R&B", "Nu-Soul", 0.20, f"{b:.0f} BPM downtempo R&B/Soul tempo")

    # 4. Library Sonic & Remix Neighbors (subtle tie-breaker; skip generic bucket names)
    for nb in neighbors:
        nb_sg = str(nb.get("subgenre") or "").strip()
        if nb_sg.lower() in {"general", "rap caviar", "hits", "favorites"}:
            continue
        _add(
            nb["genre"],
            nb_sg,
            0.22 * float(nb.get("similarity") or 0.5),
            f"Matches library track '{nb['title']}' ({nb['reason']})",
            source="library_neighbor",
        )

    # Collapse onto user's custom taxonomy while keeping clean scores
    merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for (_, _), item in scores.items():
        res_g, res_sg, in_tax = _resolve_to_user_taxonomy(
            item["genre"], item["subgenre"], taxonomy, aliases=aliases
        )
        mkey = (res_g, res_sg)
        existing = merged.setdefault(
            mkey,
            {
                "genre": res_g,
                "subgenre": res_sg,
                "in_taxonomy": in_tax,
                "score": 0.0,
                "reasons": [],
                "vibe_tags": [],
                "is_fusion": False,
                "source": item["source"],
            },
        )
        existing["score"] += item["score"]
        existing["in_taxonomy"] = existing["in_taxonomy"] or in_tax
        existing["is_fusion"] = existing["is_fusion"] or item["is_fusion"]
        for r in item["reasons"]:
            if r not in existing["reasons"]:
                existing["reasons"].append(r)
        for vt in item["vibe_tags"]:
            if vt not in existing["vibe_tags"]:
                existing["vibe_tags"].append(vt)

    ranked = sorted(merged.values(), key=lambda x: x["score"], reverse=True)
    if not ranked:
        if eff_bpm and 116 <= eff_bpm <= 130 and audio_vibe.get("four_on_floor_score", 0) >= 0.35:
            fg, fsg, fin = _resolve_to_user_taxonomy("House", "Deep House", taxonomy, aliases=aliases)
        else:
            fg, fsg, fin = _resolve_to_user_taxonomy("R&B", "Contemporary R&B", taxonomy, aliases=aliases)
        return [
            {
                "genre": fg,
                "subgenre": fsg,
                "confidence": 0.38,
                "in_taxonomy": fin,
                "is_fusion": False,
                "vibe_tags": audio_vibe.get("vibe_descriptors", []) or ["Needs Manual Review"],
                "reason": "Limited audio/metadata cues available; listen to preview to confirm feel.",
                "source": "fallback",
            }
        ]

    top_score = max(0.35, ranked[0]["score"])
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(ranked[:3]):
        # Calibrate readable 0.42 - 0.96 confidence
        raw_conf = min(0.96, 0.44 + 0.50 * (item["score"] / max(0.85, top_score)))
        if idx > 0:
            raw_conf = min(raw_conf, round(0.89 - 0.08 * idx, 2))
        out.append(
            {
                "genre": item["genre"],
                "subgenre": item["subgenre"],
                "confidence": round(raw_conf, 2),
                "in_taxonomy": bool(item["in_taxonomy"]),
                "is_fusion": bool(item["is_fusion"]),
                "vibe_tags": item["vibe_tags"][:4] or audio_vibe.get("vibe_descriptors", [])[:3],
                "reason": " · ".join(item["reasons"][:2]),
                "source": item["source"],
            }
        )
    return out


def _query_llm_track_vibe_curator(
    artist: str,
    title: str,
    bpm: Optional[float],
    musical_key: Optional[str],
    audio_vibe: Dict[str, Any],
    serato_clues: Dict[str, Any],
    mb_data: Dict[str, Any],
    local_candidates: List[Dict[str, Any]],
    taxonomy: Optional[Dict[str, List[str]]],
    ai_config: Dict[str, Any],
    aliases: Optional[List[Dict[str, Any]]] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Query configured BYOM LLM with rich audio DSP + track context to rank genres/subgenres."""
    provider = str(ai_config.get("provider") or "local").strip().lower()
    if provider == "local":
        return None
    api_key = str(ai_config.get("api_key") or "").strip()
    if provider != "ollama" and not api_key:
        return None

    model = str(ai_config.get("model") or "").strip()
    base_url = str(ai_config.get("base_url") or "").strip()

    pruned_tax = prune_aliased_taxonomy(taxonomy, aliases=aliases) if taxonomy else {}
    tax_summary = (
        {g: subs[:12] for g, subs in list(pruned_tax.items())[:25]}
        if pruned_tax
        else {}
    )
    mb_tag_names = [f"{t['name']} ({t['count']})" for t in (mb_data.get("tags") or [])[:8]]

    system_prompt = (
        "You are an elite open-format, club, R&B, Afro, Caribbean, and Electronic DJ & musicologist.\n"
        "CRITICAL RULE 1 (Track-Specific Analysis): NEVER classify a track by its artist's stereotype or primary career genre. "
        "Many artists release tracks across completely different genres (e.g., Drake's 'One Dance' is Dancehall / Afro, "
        "'Passionfruit' is House / Tropical / UK Funky, 'Massive' is House / Classic House, 'Knife Talk' is Hip-Hop / Trap / Club Rap; "
        "Odeal's 'Trying Things' is R&B / Nu-Soul while 'Bluey Vitton' is Afro / Afro House).\n"
        "CRITICAL RULE 2 (Strict Closed Vocabulary): Choose ONLY from the exact Primary Genres and Subgenres present in "
        "dj_custom_taxonomy. Never invent new primary genres or legacy categories like 'EDM', 'Indie', 'Alternative', 'Caribbean', or 'Drum & Bass' as top-level genres.\n"
        "Analyze THIS SPECIFIC SONG's actual production, groove/rhythm, instrumentation, tempo pocket, fusion character, "
        "and the measured Audio DSP profile below.\n"
        "Return ONLY valid JSON with key 'suggestions' (an array of 2 to 3 objects ranked best-fit first). Each object:\n"
        "  - genre (string: exact Primary Genre from dj_custom_taxonomy)\n"
        "  - subgenre (string: exact matching Subgenre from dj_custom_taxonomy[genre])\n"
        "  - confidence (float 0.0 to 1.0)\n"
        "  - is_fusion (boolean)\n"
        "  - vibe_tags (array of 2-3 short sonic/feel phrases)\n"
        "  - reason (concise 1-sentence explanation grounded in the track's groove, sound, and feel)"
    )

    user_prompt = json.dumps(
        {
            "track": {
                "title": title,
                "artist": artist,
                "bpm": bpm or serato_clues.get("serato_bpm") or audio_vibe.get("estimated_bpm"),
                "key": musical_key or serato_clues.get("serato_key"),
                "album": serato_clues.get("album"),
                "remixer": serato_clues.get("remixer"),
                "label": serato_clues.get("label"),
                "year": serato_clues.get("year"),
            },
            "measured_audio_dsp": audio_vibe if audio_vibe.get("analyzed") else "unavailable",
            "serato_playlists": serato_clues.get("playlists") or [],
            "recording_community_tags": mb_tag_names,
            "local_vibe_pre_candidates": [
                {"genre": c["genre"], "subgenre": c["subgenre"], "reason": c["reason"]}
                for c in local_candidates[:3]
            ],
            "dj_custom_taxonomy": tax_summary,
        },
        ensure_ascii=False,
    )

    text_out = ""
    try:
        if provider == "gemini":
            chosen_model = model or "gemini-2.5-flash"
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/{chosen_model}:generateContent"
                f"?key={urllib.parse.quote(api_key)}"
            )
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
            }
            req = urllib.request.Request(
                url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=14.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text_out = data["candidates"][0]["content"]["parts"][0]["text"]

        elif provider == "anthropic":
            chosen_model = model or "claude-3-5-sonnet-latest"
            url = (base_url.rstrip("/") if base_url else "https://api.anthropic.com") + "/v1/messages"
            payload = {
                "model": chosen_model,
                "max_tokens": 700,
                "temperature": 0.2,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                },
            )
            with urllib.request.urlopen(req, timeout=14.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text_out = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")

        else:
            if provider == "ollama":
                url = (base_url.rstrip("/") if base_url else "http://localhost:11434/v1") + "/chat/completions"
                chosen_model = model or "llama3.1"
            elif provider == "custom":
                if not base_url:
                    return None
                url = base_url.rstrip("/") + "/chat/completions"
                chosen_model = model or "gpt-4o-mini"
            else:
                url = (base_url.rstrip("/") if base_url else "https://api.openai.com/v1") + "/chat/completions"
                chosen_model = model or "gpt-4o-mini"

            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            payload = {
                "model": chosen_model,
                "temperature": 0.2,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if provider == "openai":
                payload["response_format"] = {"type": "json_object"}
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
            with urllib.request.urlopen(req, timeout=14.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text_out = data["choices"][0]["message"]["content"]

        parsed = _extract_json_block(text_out)
        raw_list = parsed.get("suggestions") if isinstance(parsed, dict) else None
        if not isinstance(raw_list, list) or not raw_list:
            return None

        cleaned: List[Dict[str, Any]] = []
        eff_tax = taxonomy if (taxonomy and len(taxonomy) > 0) else CANONICAL_GENRE_TAXONOMY
        if aliases:
            eff_tax = prune_aliased_taxonomy(eff_tax, aliases=aliases)
        for item in raw_list[:3]:
            if not isinstance(item, dict):
                continue
            rg = str(item.get("genre") or "").strip()
            rsg = str(item.get("subgenre") or "").strip()
            if not rg or not rsg:
                continue
            ng, nsg = normalize_genre_and_subgenre(rg, rsg, eff_tax, aliases=aliases)
            mg, msg, in_tax = _resolve_to_user_taxonomy(ng, nsg, eff_tax, aliases=aliases)
            cleaned.append(
                {
                    "genre": mg,
                    "subgenre": msg,
                    "confidence": round(max(0.1, min(0.99, float(item.get("confidence") or 0.85))), 2),
                    "in_taxonomy": in_tax,
                    "is_fusion": bool(item.get("is_fusion", False)),
                    "vibe_tags": [str(v) for v in (item.get("vibe_tags") or [])[:4]],
                    "reason": str(item.get("reason") or "").strip(),
                    "source": f"ai_curator ({provider})",
                }
            )
        return cleaned or None
    except Exception:
        return None


def suggest_genres_for_track(
    track_id: Optional[int] = None,
    artist: str = "",
    title: str = "",
    filepath: str = "",
    cloud_id: Optional[str] = None,
    bpm: Optional[float] = None,
    musical_key: Optional[str] = None,
    taxonomy: Optional[Dict[str, List[str]]] = None,
    ai_config: Optional[Dict[str, Any]] = None,
    audio_resolver: Optional[Callable[[str, str], Optional[Path]]] = None,
    allow_network: bool = True,
    db_path: Path = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """Generate ranked track-specific Genre & Sub-Genre suggestions based on sound, vibe & knowledge."""
    db_track: Optional[IndexedTrack] = None
    if track_id is not None:
        db_track = get_track_by_id(int(track_id), db_path=db_path)

    if db_track:
        artist = artist or db_track.artist
        title = title or db_track.title
        filepath = filepath or db_track.filepath
        cloud_id = cloud_id or db_track.cloud_id
        bpm = bpm or db_track.bpm
        musical_key = musical_key or db_track.musical_key

    serato_clues = extract_serato_context_clues(
        artist=artist, title=title, cloud_id=cloud_id, filepath=filepath
    )
    eff_bpm = bpm or serato_clues.get("serato_bpm")

    # Resolve playable audio path: local file first, else cached 30s preview via audio_resolver
    audio_path: Optional[Path] = None
    if filepath and not filepath.startswith("streaming://"):
        candidate_p = Path(filepath)
        if candidate_p.exists() and candidate_p.is_file():
            audio_path = candidate_p
    if audio_path is None and audio_resolver and artist and title:
        try:
            audio_path = audio_resolver(artist, title)
        except Exception:
            audio_path = None

    audio_vibe = analyze_audio_vibe(audio_path, known_bpm=eff_bpm)
    if not eff_bpm and audio_vibe.get("estimated_bpm"):
        eff_bpm = audio_vibe["estimated_bpm"]

    mb_data = fetch_recording_knowledge_tags(
        artist=artist,
        title=title,
        album=serato_clues.get("album") or "",
        allow_network=allow_network,
    )
    neighbors = find_library_neighbors(
        artist=artist,
        title=title,
        bpm=eff_bpm,
        audio_vibe=audio_vibe,
        remixer=serato_clues.get("remixer") or "",
        track_id=track_id,
        db_path=db_path,
    )

    aliases = list_genre_aliases(db_path=db_path)
    base_tax = taxonomy if (taxonomy and len(taxonomy) > 0) else CANONICAL_GENRE_TAXONOMY
    eff_taxonomy = prune_aliased_taxonomy(base_tax, aliases=aliases) if aliases else base_tax
    local_suggestions = _score_local_track_vibe_candidates(
        artist=artist,
        title=title,
        bpm=eff_bpm,
        musical_key=musical_key,
        audio_vibe=audio_vibe,
        serato_clues=serato_clues,
        mb_data=mb_data,
        neighbors=neighbors,
        taxonomy=eff_taxonomy,
        aliases=aliases,
    )

    ai_suggestions = None
    if ai_config and allow_network:
        ai_suggestions = _query_llm_track_vibe_curator(
            artist=artist,
            title=title,
            bpm=eff_bpm,
            musical_key=musical_key,
            audio_vibe=audio_vibe,
            serato_clues=serato_clues,
            mb_data=mb_data,
            local_candidates=local_suggestions,
            taxonomy=eff_taxonomy,
            ai_config=ai_config,
            aliases=aliases,
        )

    final_suggestions = local_suggestions
    engine_used = "track_vibe_local"
    if ai_suggestions:
        # Merge AI musicology ranking first, followed by any distinct local runner-up
        seen_pairs = {(s["genre"], s["subgenre"]) for s in ai_suggestions}
        combined = list(ai_suggestions)
        for lc in local_suggestions:
            if (lc["genre"], lc["subgenre"]) not in seen_pairs and len(combined) < 3:
                combined.append(lc)
        final_suggestions = combined[:3]
        engine_used = final_suggestions[0]["source"]

    bpm_txt = f"{eff_bpm:.0f} BPM · " if eff_bpm else ""
    vibe_desc = ", ".join(audio_vibe.get("vibe_descriptors", [])[:2])
    if vibe_desc:
        summary = f"{bpm_txt}{vibe_desc}"
    elif serato_clues.get("playlists"):
        summary = f"{bpm_txt}Playlist context: {', '.join(serato_clues['playlists'][:2])}"
    else:
        summary = f"{bpm_txt}Metadata & sonic profile match"

    return {
        "ok": True,
        "track_id": track_id,
        "artist": artist,
        "title": title,
        "effective_bpm": eff_bpm,
        "engine": engine_used,
        "track_vibe_summary": summary,
        "audio_profile": audio_vibe,
        "context_clues": {
            "playlists": serato_clues.get("playlists", [])[:6],
            "remixer": serato_clues.get("remixer") or "",
            "recording_tags": [t["name"] for t in (mb_data.get("tags") or [])[:6]],
            "neighbors_count": len(neighbors),
        },
        "suggestions": final_suggestions,
    }


def suggest_genres_batch(
    tracks_payload: List[Dict[str, Any]],
    taxonomy: Optional[Dict[str, List[str]]] = None,
    ai_config: Optional[Dict[str, Any]] = None,
    audio_resolver: Optional[Callable[[str, str], Optional[Path]]] = None,
    allow_network: bool = True,
    db_path: Path = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """Run track-specific suggestions across a batch of tracks (each evaluated individually!)."""
    results: List[Dict[str, Any]] = []
    for item in tracks_payload[:30]:
        res = suggest_genres_for_track(
            track_id=item.get("track_id") or item.get("id"),
            artist=str(item.get("artist") or ""),
            title=str(item.get("title") or ""),
            filepath=str(item.get("filepath") or ""),
            cloud_id=item.get("cloud_id"),
            bpm=item.get("bpm"),
            musical_key=item.get("musical_key"),
            taxonomy=taxonomy,
            ai_config=ai_config,
            audio_resolver=audio_resolver,
            allow_network=allow_network,
            db_path=db_path,
        )
        results.append(res)
    return {"ok": True, "results": results}
