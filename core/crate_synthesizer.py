#!/usr/bin/env python3
"""
CrateForge Conversational Crate Builder (`core/crate_synthesizer.py`).

Parses natural-language DJ prompts into structured + multi-modal vector queries,
orders candidate tracks along a smooth harmonic Camelot & BPM energy curve,
and exports native binary `.crate` files directly to `~/Music/_Serato_/Subcrates/`.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.file_router import sanitize_folder_name
from core.serato_crate import (
    DEFAULT_SERATO_SUBCRATES_DIR,
    SERATO_NESTED_DELIMITER,
    add_tracks_to_crate,
    normalize_serato_track_path,
    write_crate_file,
)
from core.taxonomy import CANONICAL_GENRE_TAXONOMY, CANONICAL_PRIMARY_GENRES
from db.database import (
    DEFAULT_DB_PATH,
    IndexedTrack,
    hybrid_vector_search,
    list_all_tracks,
    log_crate_export,
)
from db.vector_memory import (
    get_harmonic_neighbors,
    normalize_camelot_key,
    parse_camelot_components,
)


@dataclass
class ParsedCratePrompt:
    """Structured constraints parsed from a natural-language DJ crate request."""

    raw_prompt: str
    suggested_crate_name: str
    bpm_min: Optional[float] = None
    bpm_max: Optional[float] = None
    target_bpm: Optional[float] = None
    target_key: Optional[str] = None
    genre_filter: Optional[str] = None
    subgenre_filter: Optional[str] = None
    source_filter: Optional[str] = None
    energy_arc: str = "progressive"  # "progressive" | "peak" | "warmup"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SequencedSetTrack:
    """A track positioned inside a synthesized DJ set with harmonic transition metadata."""

    position: int
    track: Dict[str, Any]
    transition_from_prev: str
    harmonic_compatibility: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SynthesizedCrateResult:
    """Complete output of `synthesize_conversational_crate`."""

    parsed_prompt: ParsedCratePrompt
    crate_name: str
    crate_path: Optional[str]
    tracks: List[SequencedSetTrack] = field(default_factory=list)
    narrative_summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "parsed_prompt": self.parsed_prompt.to_dict(),
            "crate_name": self.crate_name,
            "crate_path": self.crate_path,
            "tracks": [t.to_dict() for t in self.tracks],
            "narrative_summary": self.narrative_summary,
        }


KNOWN_SUBGENRES = sorted(
    {sg for subs in CANONICAL_GENRE_TAXONOMY.values() for sg in subs if sg.lower() != "general"}
    | {"Chicago House", "Funk House", "Jazz House"},
    key=len,
    reverse=True,
)

KNOWN_GENRES = list(CANONICAL_PRIMARY_GENRES) + [
    "Hip Hop",
    "Drum & Bass",
    "UK Garage",
]


def parse_natural_language_prompt(prompt: str) -> ParsedCratePrompt:
    """
    Extract BPM ranges, Camelot/musical keys, genre/subgenre hints, source filters,
    and an automatic crate name from a natural-language DJ prompt.
    """
    text = prompt.strip()
    lower = text.lower()

    bpm_min: Optional[float] = None
    bpm_max: Optional[float] = None
    target_bpm: Optional[float] = None

    # 1. BPM range: e.g. "120-126 bpm" or "120 to 126 bpm"
    range_match = re.search(r"\b(\d{2,3}(?:\.\d+)?)\s*(?:-|–|to)\s*(\d{2,3}(?:\.\d+)?)\s*(?:bpm)?\b", lower)
    if range_match:
        low_v = float(range_match.group(1))
        high_v = float(range_match.group(2))
        if 50 <= low_v <= 220 and 50 <= high_v <= 220:
            bpm_min = min(low_v, high_v)
            bpm_max = max(low_v, high_v)
            target_bpm = round((bpm_min + bpm_max) / 2.0, 1)

    # 2. Minimum BPM: e.g. "135+ bpm" or "over 135 bpm"
    if bpm_min is None:
        plus_match = re.search(r"\b(?:over\s+|above\s+)?(\d{2,3}(?:\.\d+)?)\s*\+\s*(?:bpm)?\b", lower)
        if plus_match:
            val = float(plus_match.group(1))
            if 50 <= val <= 220:
                bpm_min = val
                target_bpm = val + 4.0

    # 3. Single target BPM: e.g. "around 124 bpm" or "124 bpm"
    if target_bpm is None:
        single_bpm = re.search(r"\b(\d{2,3}(?:\.\d+)?)\s*bpm\b", lower)
        if single_bpm:
            val = float(single_bpm.group(1))
            if 50 <= val <= 220:
                target_bpm = val
                bpm_min = val - 4.0
                bpm_max = val + 4.0

    # 4. Camelot Key extraction: e.g. "5A", "12B", "in 8A"
    target_key: Optional[str] = None
    camelot_match = re.search(r"\b(1[0-2]|[1-9])([abAB])\b", text)
    if camelot_match:
        target_key = f"{camelot_match.group(1)}{camelot_match.group(2).upper()}"
    else:
        key_phrase = re.search(r"\bkey\s+of\s+([A-Ga-g][#b]?\s*(?:m|min|minor|maj|major)?)\b", text)
        if key_phrase:
            target_key = normalize_camelot_key(key_phrase.group(1))

    # 5. Sub-genre & Genre detection (only apply hard filter if single subgenre/genre requested)
    matched_subgenres = [
        sg for sg in KNOWN_SUBGENRES if re.search(rf"(?<!\w){re.escape(sg.lower())}(?!\w)", lower)
    ]
    matched_genres = [
        g for g in KNOWN_GENRES if re.search(rf"(?<!\w){re.escape(g.lower())}(?!\w)", lower)
    ]

    # Legacy alias normalization inside prompt parsing
    if "Drum & Bass" in matched_genres and "Electronic" not in matched_genres:
        matched_genres = ["Electronic" if g == "Drum & Bass" else g for g in matched_genres]
    if "UK Garage" in matched_genres and "Electronic" not in matched_genres:
        matched_genres = ["Electronic" if g == "UK Garage" else g for g in matched_genres]
    if "Hip Hop" in matched_genres and "Hip-Hop" not in matched_genres:
        matched_genres = ["Hip-Hop" if g == "Hip Hop" else g for g in matched_genres]
    matched_genres = list(dict.fromkeys(matched_genres))

    subgenre_filter = matched_subgenres[0] if len(matched_subgenres) == 1 and len(matched_genres) <= 1 else None
    genre_filter = matched_genres[0] if len(matched_genres) == 1 and not matched_subgenres else None

    # 6. Source type detection
    source_filter: Optional[str] = None
    if ("streaming only" in lower or "tidal only" in lower or "beatport only" in lower) and "hybrid" not in lower:
        source_filter = "streaming"
    elif "local only" in lower:
        source_filter = "local"

    # 7. Energy arc detection
    energy_arc = "progressive"
    if any(w in lower for w in ("peak", "warehouse", "rave", "banger", "hard", "relentless")):
        energy_arc = "peak"
    elif any(w in lower for w in ("warm", "sunset", "opener", "lounge", "chill", "early")):
        energy_arc = "warmup"

    # 8. Synthesize a crisp Crate Name
    name_parts: List[str] = []
    if energy_arc == "warmup":
        name_parts.append("Sunset & Warmup")
    elif energy_arc == "peak":
        name_parts.append("Peak Hour")

    if matched_subgenres:
        name_parts.append(" & ".join(matched_subgenres[:2]))
    elif matched_genres:
        name_parts.append(" & ".join(matched_genres[:2]))
    else:
        name_parts.append("AI Select")

    if target_key:
        name_parts.append(f"[{target_key}]")
    elif target_bpm:
        name_parts.append(f"[{int(target_bpm)} BPM]")

    suggested_crate_name = sanitize_folder_name(" ".join(name_parts))

    return ParsedCratePrompt(
        raw_prompt=prompt,
        suggested_crate_name=suggested_crate_name,
        bpm_min=bpm_min,
        bpm_max=bpm_max,
        target_bpm=target_bpm,
        target_key=target_key,
        genre_filter=genre_filter,
        subgenre_filter=subgenre_filter,
        source_filter=source_filter,
        energy_arc=energy_arc,
    )


def describe_harmonic_transition(prev_key: Optional[str], curr_key: Optional[str]) -> Tuple[str, str]:
    """
    Compute the Camelot harmonic relationship between two adjacent tracks in a set.
    Returns `(transition_label, compatibility_tier)`.
    """
    p = parse_camelot_components(prev_key)
    c = parse_camelot_components(curr_key)
    if not p or not c:
        return ("Tempo / Groove Blend", "neutral")

    p_hr, p_let = p
    c_hr, c_let = c

    if p_hr == c_hr and p_let == c_let:
        return (f"Exact Harmonic Lock ({p_hr}{p_let} → {c_hr}{c_let})", "perfect")
    if p_hr == c_hr and p_let != c_let:
        return (f"Relative Major/Minor Modulation ({p_hr}{p_let} → {c_hr}{c_let})", "harmonic")
    if p_let == c_let and ((c_hr - p_hr) % 12 == 1):
        return (f"+1 Fifth Energy Lift ({p_hr}{p_let} → {c_hr}{c_let})", "harmonic")
    if p_let == c_let and ((p_hr - c_hr) % 12 == 1):
        return (f"-1 Fifth Deepening Step ({p_hr}{p_let} → {c_hr}{c_let})", "harmonic")
    if p_let == c_let and ((c_hr - p_hr) % 12 == 2):
        return (f"+2 Whole-Tone Energy Boost ({p_hr}{p_let} → {c_hr}{c_let})", "boost")
    return (f"Cross-Key Transition ({p_hr}{p_let} → {c_hr}{c_let})", "contrast")


def sequence_tracks_harmonically(
    candidates: List[IndexedTrack],
    energy_arc: str = "progressive",
) -> List[SequencedSetTrack]:
    """
    Order candidate tracks into a cohesive DJ set flow optimizing for smooth
    BPM progression and harmonic Camelot compatibility between adjacent tracks.
    """
    if not candidates:
        return []

    # Deduplicate candidates by normalized (artist, title) so a set never repeats the same song
    unique_candidates: List[IndexedTrack] = []
    seen_song_keys: set[Tuple[str, str]] = set()
    for cand in candidates:
        song_key = (cand.artist.strip().lower(), cand.title.strip().lower())
        if song_key not in seen_song_keys:
            seen_song_keys.add(song_key)
            unique_candidates.append(cand)

    remaining = list(unique_candidates)
    # Pick starting track based on energy_arc
    if energy_arc == "peak":
        remaining.sort(key=lambda t: (t.similarity_score, t.energy_score), reverse=True)
    else:
        # Start with high relevance and moderate BPM/energy for smooth build
        remaining.sort(key=lambda t: (-round(t.similarity_score, 1), t.bpm or 124.0, t.energy_score))

    ordered: List[IndexedTrack] = [remaining.pop(0)]

    while remaining:
        last = ordered[-1]
        last_neighbors = set(get_harmonic_neighbors(last.camelot_code))
        best_idx = 0
        best_score = -1e9

        for idx, cand in enumerate(remaining):
            score = cand.similarity_score * 2.0
            # Harmonic continuity bonus
            if cand.camelot_code and last.camelot_code:
                if cand.camelot_code == last.camelot_code:
                    score += 0.45
                elif cand.camelot_code in last_neighbors:
                    score += 0.35
            # Smooth BPM delta bonus
            if cand.bpm and last.bpm:
                bpm_diff = abs(cand.bpm - last.bpm)
                score -= min(0.5, bpm_diff * 0.03)
                if energy_arc in ("progressive", "warmup") and cand.bpm >= last.bpm:
                    score += 0.08
            if score > best_score:
                best_score = score
                best_idx = idx

        ordered.append(remaining.pop(best_idx))

    sequenced: List[SequencedSetTrack] = []
    for i, tr in enumerate(ordered):
        if i == 0:
            trans_label = f"Set Opener ({tr.camelot_code or 'Open Key'} | {tr.bpm or 0:.0f} BPM)"
            compat = "opener"
        else:
            prev_tr = ordered[i - 1]
            trans_label, compat = describe_harmonic_transition(prev_tr.camelot_code, tr.camelot_code)
        sequenced.append(
            SequencedSetTrack(
                position=i + 1,
                track=tr.to_dict(),
                transition_from_prev=trans_label,
                harmonic_compatibility=compat,
            )
        )
    return sequenced


def query_byom_llm_curator(
    prompt: str,
    tracks: List[IndexedTrack],
    max_tracks: int,
    ai_provider: str,
    ai_model: str,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Optional[Tuple[List[IndexedTrack], Optional[str], Optional[str]]]:
    """
    Bring-Your-Own-Model (BYOM) conversational DJ curator supporting:
    - 'openai': OpenAI Chat Completions (e.g., gpt-4o, gpt-4o-mini)
    - 'gemini': Google Gemini GenerateContent API (e.g., gemini-2.5-flash, gemini-2.5-pro)
    - 'anthropic': Anthropic Messages API (e.g., claude-3-7-sonnet-latest)
    - 'ollama': Local Ollama server (http://127.0.0.1:11434/api/chat, e.g., llama3.2)
    - 'custom': Any OpenAI-compatible endpoint (OpenRouter, Groq, LM Studio)
    """
    if not tracks or ai_provider == "local":
        return None

    catalog_lines = []
    track_map: Dict[int, IndexedTrack] = {}
    for t in tracks[:150]:
        track_map[t.id] = t
        catalog_lines.append(
            f"ID:{t.id} | {t.artist} - {t.title} | Genre:{t.genre}/{t.subgenre} | "
            f"BPM:{t.bpm or 'Unknown'} | Key:{t.camelot_code or t.musical_key or 'Open'}"
        )

    system_msg = (
        "You are CrateForge AI, an expert club and private-event DJ music director. "
        "Given the user's conversational party/event description and their available track catalog, "
        f"select up to {max_tracks} tracks that best fit the crowd demographic, event vibe, and multi-genre blend. "
        "Respond ONLY with valid JSON in this exact format: "
        '{"track_ids": [1, 2], "suggested_crate_name": "House Party Blend", "summary": "1-sentence explanation"}'
    )
    user_msg = f"DJ Request: {prompt}\n\nAvailable Library Catalog:\n" + "\n".join(catalog_lines)

    raw_text = ""
    if ai_provider in ("openai", "custom"):
        key = (api_key or os.environ.get("OPENAI_API_KEY") or "").strip()
        if not key and ai_provider == "openai":
            raise ValueError("Please enter your OpenAI API key in the AI Model settings.")
        endpoint = (base_url or "https://api.openai.com/v1/chat/completions").strip()
        if endpoint.endswith("/v1"):
            endpoint += "/chat/completions"
        req_body = json.dumps(
            {
                "model": ai_model or "gpt-4o-mini",
                "messages": [
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_msg},
                ],
                "temperature": 0.3,
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(endpoint, data=req_body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            raw_text = data["choices"][0]["message"]["content"]

    elif ai_provider == "gemini":
        key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
        if not key:
            raise ValueError("Please enter your Google Gemini API key in the AI Model settings.")
        model_id = ai_model or "gemini-2.5-flash"
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={key}"
        req_body = json.dumps(
            {
                "systemInstruction": {"parts": [{"text": system_msg}]},
                "contents": [{"role": "user", "parts": [{"text": user_msg}]}],
                "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint, data=req_body, headers={"Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            raw_text = data["candidates"][0]["content"]["parts"][0]["text"]

    elif ai_provider == "anthropic":
        key = (api_key or os.environ.get("ANTHROPIC_API_KEY") or "").strip()
        if not key:
            raise ValueError("Please enter your Anthropic API key in the AI Model settings.")
        endpoint = "https://api.anthropic.com/v1/messages"
        req_body = json.dumps(
            {
                "model": ai_model or "claude-3-7-sonnet-latest",
                "max_tokens": 1024,
                "system": system_msg,
                "messages": [{"role": "user", "content": user_msg}],
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=req_body,
            headers={
                "Content-Type": "application/json",
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            raw_text = data["content"][0]["text"]

    elif ai_provider == "ollama":
        endpoint = (base_url or "http://127.0.0.1:11434/api/chat").strip()
        req_body = json.dumps(
            {
                "model": ai_model or "llama3.2",
                "stream": False,
                "format": "json",
                "messages": [
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_msg},
                ],
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint, data=req_body, headers={"Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            raw_text = data["message"]["content"]

    if not raw_text:
        return None

    json_match = re.search(r"\{.*\}", raw_text, re.DOTALL)
    parsed_json = json.loads(json_match.group(0) if json_match else raw_text)
    selected_ids = parsed_json.get("track_ids") or []
    picked = [track_map[int(tid)] for tid in selected_ids if int(tid) in track_map]
    if not picked:
        return None
    return (
        picked,
        parsed_json.get("suggested_crate_name"),
        parsed_json.get("summary"),
    )


def synthesize_conversational_crate(
    prompt: str,
    custom_crate_name: Optional[str] = None,
    max_tracks: int = 8,
    export_to_serato: bool = True,
    parent_crate_prefix: str = "",
    subcrates_dir: str | Path = DEFAULT_SERATO_SUBCRATES_DIR,
    db_path: str | Path = DEFAULT_DB_PATH,
    ai_provider: str = "local",
    ai_model: str = "local-80d-harmonic",
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> SynthesizedCrateResult:
    """
    End-to-end Conversational Crate Builder:
    1. Parse natural-language prompt into BPM, Camelot key, genre, and energy constraints.
    2. Retrieve candidate tracks via hybrid semantic + acoustic vector search.
    3. If strict key/BPM filter yields fewer than 2 tracks, gracefully relax hard constraints
       while maintaining vector ranking so the DJ always gets an actionable set.
    4. Sequence tracks harmonically and optionally export binary `.crate` to Serato.
    """
    parsed = parse_natural_language_prompt(prompt)
    crate_label = sanitize_folder_name(custom_crate_name or parsed.suggested_crate_name)
    llm_summary: Optional[str] = None

    all_tracks = list_all_tracks(db_path=db_path)
    llm_picked: Optional[List[IndexedTrack]] = None
    if ai_provider and ai_provider != "local":
        llm_res = query_byom_llm_curator(
            prompt=prompt,
            tracks=all_tracks,
            max_tracks=max_tracks,
            ai_provider=ai_provider,
            ai_model=ai_model,
            api_key=api_key,
            base_url=base_url,
        )
        if llm_res is not None:
            llm_picked, llm_crate_name, llm_summary = llm_res
            if not custom_crate_name and llm_crate_name:
                crate_label = sanitize_folder_name(llm_crate_name)

    if llm_picked:
        candidates = llm_picked
    else:
        candidates = hybrid_vector_search(
            query_text=prompt,
            bpm_min=parsed.bpm_min,
            bpm_max=parsed.bpm_max,
            target_bpm=parsed.target_bpm,
            target_key=parsed.target_key,
            harmonic_match=True,
            genre_filter=parsed.genre_filter,
            subgenre_filter=parsed.subgenre_filter,
            source_type=parsed.source_filter,
            top_k=max_tracks,
            db_path=db_path,
        )

    # Graceful fallback if strict BPM/key intersection is too narrow for current library size
    if len(candidates) < 2:
        candidates = hybrid_vector_search(
            query_text=prompt,
            bpm_min=parsed.bpm_min,
            bpm_max=parsed.bpm_max,
            target_bpm=parsed.target_bpm,
            target_key=None,
            harmonic_match=True,
            genre_filter=None,
            subgenre_filter=None,
            source_type=parsed.source_filter,
            top_k=max_tracks,
            db_path=db_path,
        )
    if not candidates:
        candidates = hybrid_vector_search(
            query_text=prompt,
            top_k=max_tracks,
            db_path=db_path,
        )

    sequenced = sequence_tracks_harmonically(candidates, energy_arc=parsed.energy_arc)

    exported_crate_path: Optional[str] = None
    if export_to_serato and sequenced:
        target_dir = Path(subcrates_dir).expanduser().resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        full_crate_filename = (
            f"{sanitize_folder_name(parent_crate_prefix)}{SERATO_NESTED_DELIMITER}{crate_label}.crate"
            if parent_crate_prefix
            else f"{crate_label}.crate"
        )
        crate_file = target_dir / full_crate_filename
        track_paths = [normalize_serato_track_path(item.track["filepath"]) for item in sequenced]
        # Also ensure parent crate exists so Serato shows collapsible tree
        if parent_crate_prefix:
            parent_file = target_dir / f"{sanitize_folder_name(parent_crate_prefix)}.crate"
            add_tracks_to_crate(parent_file, [item.track["filepath"] for item in sequenced])

        written = write_crate_file(crate_file, track_paths)
        exported_crate_path = str(written)
        log_crate_export(
            crate_name=f"{parent_crate_prefix} %% {crate_label}" if parent_crate_prefix else crate_label,
            crate_path=written,
            query_prompt=prompt,
            track_count=len(sequenced),
            db_path=db_path,
        )

    local_cnt = sum(1 for s in sequenced if s.track.get("source_type") == "local")
    stream_cnt = sum(1 for s in sequenced if s.track.get("source_type") == "streaming")
    bpms = [s.track["bpm"] for s in sequenced if s.track.get("bpm")]
    bpm_span = f"{min(bpms):.0f}–{max(bpms):.0f} BPM" if bpms else "Open Tempo"

    narrative = (
        f"[{ai_provider.upper()}: {ai_model}] {llm_summary}"
        if llm_summary
        else (
            f"Synthesized '{crate_label}' ({len(sequenced)} tracks: {local_cnt} local, "
            f"{stream_cnt} streaming | {bpm_span}) sequenced for {parsed.energy_arc} harmonic flow."
        )
    )

    return SynthesizedCrateResult(
        parsed_prompt=parsed,
        crate_name=crate_label,
        crate_path=exported_crate_path,
        tracks=sequenced,
        narrative_summary=narrative,
    )
